# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Suite de Integración Real de Endpoints críticos bajo PostgreSQL 17 `FORCE RLS` + WORM + KeyDB.

Cubre: `logout`, `reject_user` (rollback + soft-delete ante FK WORM), `sessions` Kill-Switch
anti-escalada, `ipam/next-available` vs `reserve-next`, y `vault_rotation_worker`.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
import redis.asyncio as aioredis
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.api.v1.auth import create_jwt_access_token
from src.core.crypto import encrypt_aes_gcm, hash_password
from src.core.csrf import generate_csrf_token
from src.db.session import set_tenant_context
from src.main import app
from src.models.core import SystemRoleEnum, Tenant, TenantStatusEnum, User
from src.models.inventory import (
    MaintenanceWindow,
    Router,
    RouterAdminStateEnum,
    RouterCredentialsVault,
)
from src.models.ipam import (
    IPAddressStatusEnum,
    IPAMAddress,
    IPAMPrefix,
    IPAMVrf,
    IPFamilyEnum,
    IPPrefixRoleEnum,
    IPPrefixStatusEnum,
)
from src.redis_layer.sessions import create_session, get_session
from src.workers import vault_rotation_worker

pytestmark = pytest.mark.integration


def _db_url() -> str:
    return os.environ.get(
        "ROSGRID_DATABASE_URL",
        "postgresql+asyncpg://rosgrid_runtime:cambiar_en_entorno_local@rosgrid_db:5432/rosgrid",
    )


async def _seed_tenant_and_admin(
    role: SystemRoleEnum = SystemRoleEnum.TENANT_ADMIN,
) -> tuple[uuid.UUID, uuid.UUID, str]:
    engine = create_async_engine(_db_url(), echo=False)
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    tag = tid.hex[:8]
    slug = f"ep-{tag}"
    username = f"adm_{tag}"
    try:
        async with AsyncSession(engine, expire_on_commit=False) as s:
            async with s.begin():
                await set_tenant_context(s, tid, is_superadmin=True)
                s.add(Tenant(id=tid, slug=slug, name=f"Endpoint Tenant {tag}", status=TenantStatusEnum.ACTIVE))
                s.add(
                    User(
                        id=uid,
                        tenant_id=tid,
                        username=username,
                        email=f"{username}@ep.test",
                        full_name="Admin Endpoint",
                        password_hash=hash_password("EpPass2026!"),
                        role=role,
                        is_active=True,
                        has_all_routers_access=True,
                    )
                )
    finally:
        await engine.dispose()
    return tid, uid, slug


@pytest.mark.asyncio
async def test_logout_sets_rls_context_writes_worm_audit_and_deletes_session(fake_redis: aioredis.Redis) -> None:
    """Verifica que `POST /api/v1/auth/logout` establezca contexto RLS, audite USER_LOGOUT y mate la sesión."""
    tid, uid, slug = await _seed_tenant_and_admin()
    username = f"adm_{tid.hex[:8]}"
    sid, fid, _ = await create_session(
        tenant_id=str(tid),
        user_id=str(uid),
        username=username,
        full_name="Logout Admin",
        role="TENANT_ADMIN",
        ip_address="127.0.0.1",
        user_agent="pytest-logout",
    )
    token = create_jwt_access_token(
        user_id=str(uid),
        tenant_id=str(tid),
        tenant_slug=slug,
        session_id=sid,
        role="TENANT_ADMIN",
        all_routers=True,
        preferred_username=username,
    )
    csrf_tok = generate_csrf_token(sid, str(tid))

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/auth/logout",
            cookies={"rg_at": token},
            headers={"X-CSRF-Token": csrf_tok, "Idempotency-Key": str(uuid.uuid4())},
        )
    assert resp.status_code == 204
    assert await get_session(str(tid), sid) is None

    engine = create_async_engine(_db_url(), echo=False)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "SELECT set_config('app.current_tenant_id', :tid, true), "
                    "set_config('app.is_superadmin_global', 'false', true)"
                ),
                {"tid": str(tid)},
            )
            cnt = (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM audit_logs "
                        "WHERE tenant_id = :tid AND event_action = 'USER_LOGOUT' AND actor_user_id = :uid"
                    ),
                    {"tid": tid, "uid": uid},
                )
            ).scalar()
            assert cnt == 1
    finally:
        await fake_redis.delete(f"rg:{tid}:rt_family:{fid}", f"rg:{tid}:user_sessions:{uid}")
        await engine.dispose()


@pytest.mark.asyncio
async def test_reject_user_with_fk_constraint_recovers_rls_and_soft_deletes(fake_redis: aioredis.Redis) -> None:
    """Verifica `reject_user` bajo PG17 FORCE RLS: rollback ante FK RESTRICT + set_tenant_context + soft-delete."""
    tid, admin_uid, slug = await _seed_tenant_and_admin()
    admin_name = f"adm_{tid.hex[:8]}"
    target_uid = uuid.uuid4()
    mw_id = uuid.uuid4()

    engine = create_async_engine(_db_url(), echo=False)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as s:
            async with s.begin():
                await set_tenant_context(s, tid, is_superadmin=False)
                s.add(
                    User(
                        id=target_uid,
                        tenant_id=tid,
                        username=f"fk_user_{target_uid.hex[:8]}",
                        email=f"fk_{target_uid.hex[:8]}@ep.test",
                        full_name="FK Target",
                        password_hash=hash_password("FkPass2026!"),
                        role=SystemRoleEnum.SUPPORT_L2,
                        is_active=True,
                    )
                )
                await s.flush()
                # MaintenanceWindow.created_by tiene FK ON DELETE RESTRICT hacia users.id
                now = datetime.now(UTC)
                s.add(
                    MaintenanceWindow(
                        id=mw_id,
                        tenant_id=tid,
                        title="FK Blocker",
                        reason="Prevent hard delete",
                        target_tag="core-fk-test",
                        starts_at=now + timedelta(hours=1),
                        ends_at=now + timedelta(hours=2),
                        created_by=target_uid,
                    )
                )
    finally:
        await engine.dispose()

    sid, fid, _ = await create_session(
        tenant_id=str(tid),
        user_id=str(admin_uid),
        username=admin_name,
        full_name="Admin Reject",
        role="TENANT_ADMIN",
        ip_address="127.0.0.1",
        user_agent="pytest-reject",
    )
    token = create_jwt_access_token(
        user_id=str(admin_uid),
        tenant_id=str(tid),
        tenant_slug=slug,
        session_id=sid,
        role="TENANT_ADMIN",
        all_routers=True,
        preferred_username=admin_name,
    )
    csrf_tok = generate_csrf_token(sid, str(tid))

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.delete(
                f"/api/v1/users/{target_uid}/reject",
                cookies={"rg_at": token},
                headers={"X-CSRF-Token": csrf_tok, "Idempotency-Key": str(uuid.uuid4())},
            )
        assert resp.status_code == 204

        engine_chk = create_async_engine(_db_url(), echo=False)
        try:
            async with engine_chk.begin() as conn:
                await conn.execute(
                    text(
                        "SELECT set_config('app.current_tenant_id', :tid, true), "
                        "set_config('app.is_superadmin_global', 'false', true)"
                    ),
                    {"tid": str(tid)},
                )
                row = (
                    await conn.execute(
                        text("SELECT is_active, is_locked FROM users WHERE id = :uid"),
                        {"uid": target_uid},
                    )
                ).fetchone()
                assert row is not None, "Usuario con FK RESTRICT debía preservarse mediante soft-delete"
                assert row[0] is False and row[1] is True

                audit_cnt = (
                    await conn.execute(
                        text(
                            "SELECT count(*) FROM audit_logs WHERE tenant_id = :tid AND event_action = 'USER_REJECTED'"
                        ),
                        {"tid": tid},
                    )
                ).scalar()
                assert audit_cnt >= 1
        finally:
            await engine_chk.dispose()
    finally:
        await fake_redis.delete(
            f"rg:{tid}:sess:{sid}",
            f"rg:{tid}:rt_family:{fid}",
            f"rg:{tid}:user_sessions:{admin_uid}",
            f"rg:{tid}:active_sessions",
            f"rg:sess_idx:{sid}",
        )


@pytest.mark.asyncio
async def test_tenant_admin_cannot_kill_superadmin_session(fake_redis: aioredis.Redis) -> None:
    """Verifica bajo PG17 + KeyDB que TENANT_ADMIN recibe 403 al intentar matar sesión de SUPERADMIN_GLOBAL."""
    tid, tadmin_uid, slug = await _seed_tenant_and_admin(SystemRoleEnum.TENANT_ADMIN)
    tadmin_name = f"adm_{tid.hex[:8]}"

    sa_uid = uuid.uuid4()
    sa_name = f"sa_{sa_uid.hex[:8]}"
    engine = create_async_engine(_db_url(), echo=False)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as s:
            async with s.begin():
                await set_tenant_context(s, tid, is_superadmin=False)
                s.add(
                    User(
                        id=sa_uid,
                        tenant_id=tid,
                        username=sa_name,
                        email=f"{sa_name}@ep.test",
                        full_name="SuperAdmin Target",
                        password_hash=hash_password("SaPass2026!"),
                        role=SystemRoleEnum.SUPERADMIN_GLOBAL,
                        is_active=True,
                        has_all_routers_access=True,
                    )
                )
    finally:
        await engine.dispose()

    ta_sid, ta_fid, _ = await create_session(
        tenant_id=str(tid),
        user_id=str(tadmin_uid),
        username=tadmin_name,
        full_name="Tenant Admin",
        role="TENANT_ADMIN",
        ip_address="127.0.0.1",
        user_agent="pytest-ta",
    )
    sa_sid, sa_fid, _ = await create_session(
        tenant_id=str(tid),
        user_id=str(sa_uid),
        username=sa_name,
        full_name="SuperAdmin",
        role="SUPERADMIN_GLOBAL",
        ip_address="127.0.0.1",
        user_agent="pytest-sa",
    )
    ta_token = create_jwt_access_token(
        user_id=str(tadmin_uid),
        tenant_id=str(tid),
        tenant_slug=slug,
        session_id=ta_sid,
        role="TENANT_ADMIN",
        all_routers=True,
        preferred_username=tadmin_name,
    )
    ta_csrf = generate_csrf_token(ta_sid, str(tid))

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            r1 = await client.delete(
                f"/api/v1/sessions/{sa_sid}?reason=EscalationAttempt",
                cookies={"rg_at": ta_token},
                headers={"X-CSRF-Token": ta_csrf, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert r1.status_code == 403

            r2 = await client.delete(
                f"/api/v1/sessions/user/{sa_uid}/all?reason=EscalationAttemptAll",
                cookies={"rg_at": ta_token},
                headers={"X-CSRF-Token": ta_csrf, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert r2.status_code == 403

        assert await get_session(str(tid), sa_sid) is not None
    finally:
        await fake_redis.delete(
            f"rg:{tid}:sess:{ta_sid}",
            f"rg:{tid}:rt_family:{ta_fid}",
            f"rg:{tid}:user_sessions:{tadmin_uid}",
            f"rg:{tid}:sess:{sa_sid}",
            f"rg:{tid}:rt_family:{sa_fid}",
            f"rg:{tid}:user_sessions:{sa_uid}",
            f"rg:{tid}:active_sessions",
            f"rg:sess_idx:{ta_sid}",
            f"rg:sess_idx:{sa_sid}",
        )


@pytest.mark.asyncio
async def test_ipam_next_available_readonly_vs_reserve_next_pg17(fake_redis: aioredis.Redis) -> None:
    """Verifica D6 en PG17 real: `next-available` es solo lectura y `reserve-next` purga expirados y reserva."""
    tid, uid, slug = await _seed_tenant_and_admin()
    username = f"adm_{tid.hex[:8]}"
    vrf_id = uuid.uuid4()
    pfx_id = uuid.uuid4()
    expired_ip_id = uuid.uuid4()

    engine = create_async_engine(_db_url(), echo=False)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as s:
            async with s.begin():
                await set_tenant_context(s, tid, is_superadmin=False)
                s.add(IPAMVrf(id=vrf_id, tenant_id=tid, name=f"VRF-D6-{tid.hex[:6]}"))
                await s.flush()
                s.add(
                    IPAMPrefix(
                        id=pfx_id,
                        tenant_id=tid,
                        vrf_id=vrf_id,
                        prefix="100.64.20.0/29",
                        ip_family=IPFamilyEnum.IPv4,
                        role=IPPrefixRoleEnum.CGNAT,
                        status=IPPrefixStatusEnum.ACTIVE,
                    )
                )
                await s.flush()
                # Sembrar SOFT_LOCKED expirado en 100.64.20.1
                s.add(
                    IPAMAddress(
                        id=expired_ip_id,
                        tenant_id=tid,
                        prefix_id=pfx_id,
                        address="100.64.20.1/32",
                        ip_family=IPFamilyEnum.IPv4,
                        status=IPAddressStatusEnum.SOFT_LOCKED,
                        soft_lock_until=datetime.now(UTC) - timedelta(minutes=5),
                    )
                )
    finally:
        await engine.dispose()

    sid, fid, _ = await create_session(
        tenant_id=str(tid),
        user_id=str(uid),
        username=username,
        full_name="IPAM Admin",
        role="TENANT_ADMIN",
        ip_address="127.0.0.1",
        user_agent="pytest-ipam",
    )
    token = create_jwt_access_token(
        user_id=str(uid),
        tenant_id=str(tid),
        tenant_slug=slug,
        session_id=sid,
        role="TENANT_ADMIN",
        all_routers=True,
        preferred_username=username,
    )
    csrf_tok = generate_csrf_token(sid, str(tid))

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. GET next-available devuelve .1 (ignorando soft-lock expirado) SIN modificar BD
            r_get1 = await client.get(
                f"/api/v1/ipam/prefixes/{pfx_id}/next-available",
                cookies={"rg_at": token},
            )
            assert r_get1.status_code == 200
            assert r_get1.json()["next_available"] == "100.64.20.1"

            engine_chk = create_async_engine(_db_url(), echo=False)
            try:
                async with engine_chk.begin() as conn:
                    await conn.execute(
                        text(
                            "SELECT set_config('app.current_tenant_id', :tid, true), "
                            "set_config('app.is_superadmin_global', 'false', true)"
                        ),
                        {"tid": str(tid)},
                    )
                    cnt_after_get = (
                        await conn.execute(
                            text("SELECT count(*) FROM ipam_ip_addresses WHERE prefix_id = :pid"),
                            {"pid": pfx_id},
                        )
                    ).scalar()
                    # Sigue existiendo únicamente la fila expirada previa (0 escrituras en GET)
                    assert cnt_after_get == 1
            finally:
                await engine_chk.dispose()

            # 2. POST reserve-next purga la fila expirada e inserta reserva SOFT_LOCKED vigente por 5 min
            r_res = await client.post(
                f"/api/v1/ipam/prefixes/{pfx_id}/reserve-next",
                cookies={"rg_at": token},
                headers={"X-CSRF-Token": csrf_tok, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert r_res.status_code == 200
            assert r_res.json()["next_available"] == "100.64.20.1"

            # 3. GET next-available ahora omite .1 (bloqueada) y propone .2
            r_get2 = await client.get(
                f"/api/v1/ipam/prefixes/{pfx_id}/next-available",
                cookies={"rg_at": token},
            )
            assert r_get2.status_code == 200
            assert r_get2.json()["next_available"] == "100.64.20.2"
    finally:
        await fake_redis.delete(
            f"rg:{tid}:sess:{sid}",
            f"rg:{tid}:rt_family:{fid}",
            f"rg:{tid}:user_sessions:{uid}",
            f"rg:{tid}:active_sessions",
            f"rg:sess_idx:{sid}",
        )


@pytest.mark.asyncio
async def test_vault_rotation_worker_rollback_rls_and_success_pg17(
    fake_redis: aioredis.Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifica `vault_rotation_worker` bajo PG17 FORCE RLS: recuperación post-rollback y rotación exitosa."""
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    tag = tid.hex[:8]
    orig_secret = b"OrigVaultPass2026!"
    ct, iv, auth_tag = encrypt_aes_gcm(orig_secret, f"{tid}:{rid}".encode())

    engine = create_async_engine(_db_url(), echo=False)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as s:
            async with s.begin():
                await set_tenant_context(s, tid, is_superadmin=True)
                s.add(Tenant(id=tid, slug=f"vlt-{tag}", name=f"Vault {tag}", status=TenantStatusEnum.ACTIVE))
                await s.flush()
                s.add(
                    Router(
                        id=rid,
                        tenant_id=tid,
                        display_name=f"Vlt-R-{tag}",
                        api_base_url=f"https://vlt-{tag}.local:443",
                        api_port=443,
                        network_role="CORE",
                        admin_state=RouterAdminStateEnum.PRODUCTION,
                        physical_location="Rack-V",
                        online_since_date=date(2026, 1, 1),
                        serial_number=f"SN-VLT-{tag}",
                    )
                )
                await s.flush()
                s.add(
                    RouterCredentialsVault(
                        router_id=rid,
                        tenant_id=tid,
                        api_username="rosgrid-api",
                        current_password_ciphertext=ct,
                        current_password_iv=iv,
                        current_password_tag=auth_tag,
                        auto_rotate_enabled=True,
                        rotation_interval_days=30,
                        next_rotation_due_at=datetime.now(UTC) - timedelta(hours=1),
                        last_rotation_status="SUCCESS",
                    )
                )
    finally:
        await engine.dispose()

    # 1. Fallo en dispositivo -> rollback + set_tenant_context(is_superadmin=True) + estado FAILED sin tocar previous_password
    failing_client = AsyncMock()
    failing_client.password = orig_secret.decode("utf-8")
    failing_client.patch = AsyncMock(side_effect=RuntimeError("Simulated MikroTik timeout"))
    failing_client.close = AsyncMock()
    monkeypatch.setattr(vault_rotation_worker, "_create_client_from_vault", lambda _r, _t: failing_client)

    await vault_rotation_worker.run_vault_rotation_cycle()

    engine_chk1 = create_async_engine(_db_url(), echo=False)
    try:
        async with AsyncSession(engine_chk1, expire_on_commit=False) as s:
            await set_tenant_context(s, tid, is_superadmin=False)
            v1 = (
                await s.execute(select(RouterCredentialsVault).where(RouterCredentialsVault.router_id == rid))
            ).scalar_one()
            assert v1.last_rotation_status == "FAILED"
            assert v1.current_password_ciphertext == ct
            assert v1.previous_password_ciphertext is None
            assert v1.next_rotation_due_at is not None and v1.next_rotation_due_at > datetime.now(UTC)
            # Reprogramar vencimiento inmediato para probar ruta exitosa
            v1.next_rotation_due_at = datetime.now(UTC) - timedelta(minutes=5)
            await s.commit()
    finally:
        await engine_chk1.dispose()

    # 2. Rotación exitosa -> current rotado, previous conserva orig_secret, audit_logs registra VAULT_ROTATION_AUTOMATED
    ok_client = AsyncMock()
    ok_client.password = orig_secret.decode("utf-8")
    ok_client.patch = AsyncMock(return_value={})
    ok_client.close = AsyncMock()
    monkeypatch.setattr(vault_rotation_worker, "_create_client_from_vault", lambda _r, _t: ok_client)

    await vault_rotation_worker.run_vault_rotation_cycle()

    engine_chk2 = create_async_engine(_db_url(), echo=False)
    try:
        async with AsyncSession(engine_chk2, expire_on_commit=False) as s:
            await set_tenant_context(s, tid, is_superadmin=False)
            v2 = (
                await s.execute(select(RouterCredentialsVault).where(RouterCredentialsVault.router_id == rid))
            ).scalar_one()
            assert v2.last_rotation_status == "SUCCESS"
            assert v2.current_password_ciphertext != ct
            assert v2.previous_password_ciphertext == ct
            audit_cnt = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM audit_logs "
                        "WHERE tenant_id = :tid AND event_action = 'VAULT_ROTATION_AUTOMATED' AND router_id = :rid"
                    ),
                    {"tid": tid, "rid": rid},
                )
            ).scalar()
            assert audit_cnt == 1
    finally:
        await fake_redis.delete(
            f"rg:{tid}:vault_rot_failures:{rid}",
            f"rg:{tid}:vault_rot_pending:{rid}",
        )
        await engine_chk2.dispose()
