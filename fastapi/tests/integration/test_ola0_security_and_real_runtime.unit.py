# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Suite de Integración Real de Ola 0 (`REQ-004`, `REQ-005`, `REQ-006`, `REQ-007`, `REQ-008`, `REQ-009`, `REQ-010`, `REQ-011`, `REQ-012`, `REQ-014`).

Se ejecuta contra PostgreSQL 17 real (conectado como `rosgrid_runtime` `NOSUPERUSER NOBYPASSRLS`),
KeyDB real, sockets TLS/UDP locales efímeros reales y ASGI FastAPI sin mocks de DB ni caché.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import socket
import ssl
import tempfile
import threading
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import jwt
import pyotp
import pytest
import redis.asyncio as aioredis
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.api.deps import _read_db_feature
from src.api.v1.auth import create_jwt_access_token
from src.api.v1.webfig_common import _resolve_tenant_governance_flag
from src.core.config import settings
from src.core.crypto import encrypt_aes_gcm, hash_password
from src.core.csrf import generate_csrf_token
from src.db.session import set_tenant_context
from src.main import app
from src.mikrotik.client import MikrotikRestClient
from src.mikrotik.rsc_export import _emit_rsc_worm_event
from src.mikrotik.ssl_tofu import MikrotikSSLFingerprintMismatchError
from src.models.core import SystemRoleEnum, Tenant, TenantStatusEnum, User
from src.models.inventory import Router, RouterAdminStateEnum, RouterCredentialsVault
from src.redis_layer.sessions import create_session, kill_all_user_sessions
from src.schemas.cve import CveItem, UnanalyzedCveItem
from src.schemas.diagnostics_siem import SiemForwarderConfigUpdateRequest
from src.services.compliance.cis_catalog import (
    build_default_cis_rules,
    get_tenant_cis_policies,
)
from src.services.cve_matcher import (
    CVE_CATALOG_REDIS_KEY,
    _upsert_cve_rows_pg,
    load_cve_catalog_async,
    load_unanalyzed_cves_async,
)
from src.services.diagnostics_and_siem import (
    _siem_config_redis_key,
    get_siem_forwarder_config,
    update_siem_forwarder_config,
)
from src.workers import vault_rotation_worker
from src.workers.syslog_collector import (
    SYSLOG_MAX_DATAGRAM_BYTES,
    SyslogUdpProtocol,
)

pytestmark = pytest.mark.integration


def _db_url() -> str:
    return os.environ.get(
        "ROSGRID_DATABASE_URL",
        "postgresql+asyncpg://rosgrid_runtime:cambiar_en_entorno_local@rosgrid_db:5432/rosgrid",
    )


async def _seed_tenant_user_with_totp() -> dict[str, Any]:
    engine = create_async_engine(_db_url(), echo=False)
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    tag = tid.hex[:8]
    slug = f"ola0-{tag}"
    username = f"sec16_{tag}"
    password = f"Ola0Sec16!{tag}Aa"
    totp_secret = pyotp.random_base32()
    ct, iv, auth_tag = encrypt_aes_gcm(totp_secret.encode("utf-8"), f"{tid}:{uid}".encode())

    try:
        async with AsyncSession(engine, expire_on_commit=False) as s:
            async with s.begin():
                await set_tenant_context(s, tid, is_superadmin=True)
                s.add(
                    Tenant(
                        id=tid,
                        slug=slug,
                        name=f"Ola0 Real Tenant {tag}",
                        status=TenantStatusEnum.ACTIVE,
                        isp_module_enabled=True,
                        enforce_maker_checker=True,
                        public_registration_enabled=True,
                    )
                )
                await s.flush()
                s.add(
                    User(
                        id=uid,
                        tenant_id=tid,
                        username=username,
                        email=f"{username}@ola0.test",
                        full_name="Ola0 Real Admin",
                        password_hash=hash_password(password),
                        role=SystemRoleEnum.TENANT_ADMIN,
                        is_active=True,
                        has_all_routers_access=True,
                        totp_enabled=True,
                        totp_secret_ciphertext=ct,
                        totp_secret_iv=iv,
                        totp_secret_tag=auth_tag,
                    )
                )
    finally:
        await engine.dispose()
    return {
        "tid": tid,
        "uid": uid,
        "slug": slug,
        "username": username,
        "password": password,
        "totp_secret": totp_secret,
    }


def _generate_ephemeral_self_signed_cert(cert_path: str, key_path: str) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(hours=1))
        .sign(key, hashes.SHA256())
    )
    with open(key_path, "wb") as kf:
        kf.write(
            key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.TraditionalOpenSSL,
                encryption_algorithm=serialization.NoEncryption(),
            )
        )
    with open(cert_path, "wb") as cf:
        cf.write(cert.public_bytes(serialization.Encoding.PEM))


@pytest.mark.asyncio
async def test_req009_runtime_role_tenants_rls_helpers_and_rsc_worm(fake_redis: aioredis.Redis) -> None:
    """REQ-009: Verifica `rosgrid_runtime` sin BYPASSRLS, RLS real en `tenants`, helpers y WORM de `rsc_export`."""
    fx_a = await _seed_tenant_user_with_totp()
    fx_b = await _seed_tenant_user_with_totp()
    tid_a: uuid.UUID = fx_a["tid"]
    tid_b: uuid.UUID = fx_b["tid"]
    rid_a = uuid.uuid4()

    engine = create_async_engine(_db_url(), echo=False)
    try:
        async with engine.begin() as conn:
            role_row = (
                await conn.execute(
                    text("SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
                )
            ).fetchone()
            assert role_row == ("rosgrid_runtime", False, False)

            await conn.execute(
                text(
                    "SELECT set_config('app.current_tenant_id', :ta, true), "
                    "set_config('app.is_superadmin_global', 'false', true)"
                ),
                {"ta": str(tid_a)},
            )
            own_t = (await conn.execute(text("SELECT count(*) FROM tenants WHERE id = :ta"), {"ta": tid_a})).scalar()
            other_t = (await conn.execute(text("SELECT count(*) FROM tenants WHERE id = :tb"), {"tb": tid_b})).scalar()
            assert own_t == 1
            assert other_t == 0

            with pytest.raises((ProgrammingError, DBAPIError)):
                async with conn.begin_nested():
                    await conn.execute(text("DELETE FROM tenants WHERE id = :ta"), {"ta": tid_a})

        # Sembrar router para probar _emit_rsc_worm_event con SERVICE_ACCOUNT + FORCE RLS
        async with AsyncSession(engine, expire_on_commit=False) as s:
            async with s.begin():
                await set_tenant_context(s, tid_a, is_superadmin=False)
                s.add(
                    Router(
                        id=rid_a,
                        tenant_id=tid_a,
                        display_name=f"RSC-{tid_a.hex[:6]}",
                        api_base_url=f"https://10.251.1.{int(tid_a.hex[:2], 16) % 250 + 1}:443",
                        api_port=443,
                        network_role="CORE",
                        physical_location="Rack-RSC",
                        online_since_date=date(2026, 1, 1),
                        serial_number=f"SNRSC-{tid_a.hex[:8]}",
                    )
                )
    finally:
        await engine.dispose()

    # Helpers críticos bajo FORCE RLS en `tenants`
    assert await _read_db_feature(tid_a, "isp_module_enabled") is True
    assert await _resolve_tenant_governance_flag(tid_a, "enforce_maker_checker") is True

    # WORM real de rsc_export bajo rosgrid_runtime
    fake_cli = SimpleNamespace(tenant_id=tid_a, router_id=rid_a, username="rsc_bot")
    await _emit_rsc_worm_event(
        fake_cli,  # type: ignore[arg-type]
        event_action="RSC_FTPS_EXPORT_TEST",
        error_message="FTPS test WORM audit",
        router_id=rid_a,
    )
    engine_chk = create_async_engine(_db_url(), echo=False)
    try:
        async with engine_chk.begin() as conn:
            await conn.execute(
                text(
                    "SELECT set_config('app.current_tenant_id', :ta, true), "
                    "set_config('app.is_superadmin_global', 'false', true)"
                ),
                {"ta": str(tid_a)},
            )
            row = (
                await conn.execute(
                    text(
                        "SELECT actor_role FROM audit_logs "
                        "WHERE tenant_id = :ta AND router_id = :rid AND event_action = 'RSC_FTPS_EXPORT_TEST'"
                    ),
                    {"ta": tid_a, "rid": rid_a},
                )
            ).fetchone()
            assert row is not None and row[0] == SystemRoleEnum.SERVICE_ACCOUNT.value
    finally:
        await engine_chk.dispose()


@pytest.mark.asyncio
async def test_req005_keydb_wipe_durability_rehydrates_from_pg17(fake_redis: aioredis.Redis) -> None:
    """REQ-005: Persiste SIEM, políticas CIS y catálogo CVE en PG17, borra KeyDB y verifica rehidratación real."""
    fx = await _seed_tenant_user_with_totp()
    tid: uuid.UUID = fx["tid"]
    tid_str = str(tid)
    cis_key = f"rg:{tid}:cis_policies_config"
    engine = create_async_engine(_db_url(), echo=False)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as s:
            await set_tenant_context(s, tid, is_superadmin=False)
            await update_siem_forwarder_config(
                tid_str,
                SiemForwarderConfigUpdateRequest(
                    enabled=True,
                    protocol="LOKI_HTTP",
                    host="loki.example.com",
                    port=3100,
                    endpoint_path="/loki/api/v1/push",
                    use_tls=True,
                    auth_token="placeholder-loki-token-2026",
                    min_level="WARNING",
                    include_frontend_errors=True,
                    include_audit_events=True,
                    custom_stream_label="rosgrid-ola0",
                ),
                db=s,
            )
            # Persistir política CIS personalizada en Tenant.cis_policies_config_json
            rules = [r.model_dump() for r in build_default_cis_rules("CORPORATE")]
            for r in rules:
                if r["code"] == "CIS-1.1":
                    r["weight"] = 20
            tenant_row = (await s.execute(select(Tenant).where(Tenant.id == tid))).scalar_one()
            tenant_row.cis_policies_config_json = {
                "profile": "CORPORATE",
                "updated_at": datetime.now(UTC).isoformat(),
                "rules": rules,
            }
            await s.commit()

        # Persistir catálogo CVE en PG17 (SystemCveCatalog singleton id=1)
        cve_item = CveItem(
            cve_id="CVE-2026-99999",
            title="Prueba durabilidad PG17 CVE",
            cvss_score=9.8,
            severity="CRITICAL",
            affected_versions_expr=">=7.0.0,<7.19.99",
            fixed_in_version="7.20.0",
            description_es="Prueba durabilidad PG17 CVE",
            remediation="Actualizar RouterOS",
            published_date="2026-01-15",
            source="NIST_NVD",
        )
        unan_item = UnanalyzedCveItem(
            cve_id="CVE-2026-88888",
            vuln_status="Awaiting Analysis",
            published_date="2026-01-16",
            description_es="CVE sin CPE estructurado",
            nvd_url="https://nvd.nist.gov/vuln/detail/CVE-2026-88888",
        )
        await _upsert_cve_rows_pg(
            catalog_dicts=[cve_item.model_dump()],
            unanalyzed_dicts=[unan_item.model_dump()],
            source_url="https://nvd.nist.gov/test",
        )

        # Purgar por completo todas las claves KeyDB L2 para simular reinicio/evicción KeyDB
        await fake_redis.delete(_siem_config_redis_key(tid_str), cis_key, CVE_CATALOG_REDIS_KEY)
        assert await fake_redis.get(_siem_config_redis_key(tid_str)) is None
        assert await fake_redis.get(cis_key) is None
        assert await fake_redis.get(CVE_CATALOG_REDIS_KEY) is None

        # Verificar rehidratación transparente desde PostgreSQL 17 y recarga en KeyDB con TTL positivo
        async with AsyncSession(engine, expire_on_commit=False) as s_read:
            await set_tenant_context(s_read, tid, is_superadmin=False)
            siem_rehydrated = await get_siem_forwarder_config(tid_str, db=s_read)
            assert siem_rehydrated.enabled is True
            assert siem_rehydrated.protocol == "LOKI_HTTP"
            assert siem_rehydrated.has_auth_token is True

            cis_rehydrated = await get_tenant_cis_policies(tid, db=s_read)
            cis_11 = next(r for r in cis_rehydrated.rules if r.code == "CIS-1.1")
            assert cis_11.weight == 20

        cve_rehydrated = await load_cve_catalog_async(force_reload=True)
        unan_rehydrated = await load_unanalyzed_cves_async(force_reload=True)
        assert any(c.cve_id == "CVE-2026-99999" for c in cve_rehydrated)
        assert any(u.cve_id == "CVE-2026-88888" for u in unan_rehydrated)
        assert (await fake_redis.ttl(_siem_config_redis_key(tid_str))) > 0
        assert (await fake_redis.ttl(cis_key)) > 0
        assert (await fake_redis.ttl(CVE_CATALOG_REDIS_KEY)) > 0
    finally:
        await fake_redis.delete(_siem_config_redis_key(tid_str), cis_key, CVE_CATALOG_REDIS_KEY)
        await engine.dispose()


@pytest.mark.asyncio
async def test_req006_live_vault_rotation_lock_and_pending_reconciliation(
    fake_redis: aioredis.Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-006: Verifica lock distribuido en KeyDB real y reconciliación tras caída en medio de rotación."""
    fx = await _seed_tenant_user_with_totp()
    tid: uuid.UUID = fx["tid"]
    rid = uuid.uuid4()
    orig_secret = b"OrigLivePass2026!"
    pend_secret = b"PendingCrashPass2026!"
    ct_orig, iv_orig, tag_orig = encrypt_aes_gcm(orig_secret, f"{tid}:{rid}".encode())
    ct_pend, iv_pend, tag_pend = encrypt_aes_gcm(pend_secret, f"{tid}:{rid}".encode())

    # 1. Contención real de lock distribuido Lua en KeyDB
    tok1 = await vault_rotation_worker.acquire_vault_rotation_lock(tid, rid)
    assert tok1 is not None
    tok2 = await vault_rotation_worker.acquire_vault_rotation_lock(tid, rid)
    assert tok2 is None, "Segundo worker no debe adquirir lock mientras el primero lo retiene"
    await vault_rotation_worker.release_vault_rotation_lock(tid, rid, tok1)
    tok3 = await vault_rotation_worker.acquire_vault_rotation_lock(tid, rid)
    assert tok3 is not None, "El lock debía quedar libre tras release_vault_rotation_lock"
    await vault_rotation_worker.release_vault_rotation_lock(tid, rid, tok3)

    # 2. Sembrar estado de crash (pending_password_* poblado hace 10 minutos)
    engine = create_async_engine(_db_url(), echo=False)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as s:
            async with s.begin():
                await set_tenant_context(s, tid, is_superadmin=False)
                s.add(
                    Router(
                        id=rid,
                        tenant_id=tid,
                        display_name=f"VaultCrash-{tid.hex[:6]}",
                        api_base_url=f"https://10.252.2.{int(tid.hex[:2], 16) % 250 + 1}:443",
                        api_port=443,
                        network_role="CORE",
                        admin_state=RouterAdminStateEnum.PRODUCTION,
                        physical_location="Rack-VCrash",
                        online_since_date=date(2026, 1, 1),
                        serial_number=f"SNVC-{tid.hex[:8]}",
                    )
                )
                await s.flush()
                s.add(
                    RouterCredentialsVault(
                        router_id=rid,
                        tenant_id=tid,
                        api_username="rosgrid-api",
                        current_password_ciphertext=ct_orig,
                        current_password_iv=iv_orig,
                        current_password_tag=tag_orig,
                        pending_password_ciphertext=ct_pend,
                        pending_password_iv=iv_pend,
                        pending_password_tag=tag_pend,
                        pending_rotation_started_at=datetime.now(UTC) - timedelta(minutes=10),
                        last_rotation_status="PENDING",
                        auto_rotate_enabled=True,
                        rotation_interval_days=30,
                    )
                )
    finally:
        await engine.dispose()

    # Simular que el router SÍ aceptó pend_secret antes del crash -> reconciliación debe promover pending -> current
    async def _probe_secret(_router: Any, _username: str, candidate_pwd: str) -> bool:
        return candidate_pwd == pend_secret.decode("utf-8")

    monkeypatch.setattr(vault_rotation_worker, "_probe_password_on_router", _probe_secret)
    reconciled = await vault_rotation_worker.reconcile_pending_vault_rotations()
    assert reconciled >= 1

    engine_chk = create_async_engine(_db_url(), echo=False)
    try:
        async with AsyncSession(engine_chk, expire_on_commit=False) as s:
            await set_tenant_context(s, tid, is_superadmin=False)
            vault_row = (
                await s.execute(select(RouterCredentialsVault).where(RouterCredentialsVault.router_id == rid))
            ).scalar_one()
            assert vault_row.current_password_ciphertext == ct_pend
            assert vault_row.previous_password_ciphertext == ct_orig
            assert vault_row.pending_password_ciphertext is None
            assert vault_row.last_rotation_status == "SUCCESS"
    finally:
        await engine_chk.dispose()


@pytest.mark.asyncio
async def test_req007_req008_idempotency_post_killswitch_and_401_without_db_elevation(
    fake_redis: aioredis.Redis,
) -> None:
    """REQ-007 / REQ-008: Replay bloqueado tras Kill-Switch (`401`), `typ=refresh` rechazado y 401 sin elevar RLS."""
    fx = await _seed_tenant_user_with_totp()
    tid: uuid.UUID = fx["tid"]
    uid: uuid.UUID = fx["uid"]
    sid, fid, _ = await create_session(
        tenant_id=str(tid),
        user_id=str(uid),
        username=fx["username"],
        full_name="Idemp Security",
        role="TENANT_ADMIN",
        ip_address="127.0.0.1",
        user_agent="pytest-ola0",
    )
    access_tok = create_jwt_access_token(
        user_id=str(uid),
        tenant_id=str(tid),
        tenant_slug=fx["slug"],
        session_id=sid,
        role="TENANT_ADMIN",
        all_routers=True,
        preferred_username=fx["username"],
    )
    csrf_tok = generate_csrf_token(sid, str(tid))
    idemp_key = str(uuid.uuid4())
    idemp_redis_key = f"rg:{tid}:idemp:{uid}:{idemp_key}"

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Crear VRF bajo idempotencia válida -> 201 y cacheada
            r1 = await client.post(
                "/api/v1/ipam/vrfs",
                cookies={"rg_at": access_tok},
                headers={"X-CSRF-Token": csrf_tok, "Idempotency-Key": idemp_key},
                json={"name": f"VRF-KS-{tid.hex[:6]}", "route_distinguisher": "65001:777"},
            )
            assert r1.status_code == 201
            assert await fake_redis.exists(idemp_redis_key) == 1

            # 2. Kill-Switch purga sesión Y claves idemp del usuario -> replay inmediato devuelve 401
            await kill_all_user_sessions(str(tid), str(uid), killed_by="TEST_KS", reason="Revocation test")
            assert await fake_redis.exists(idemp_redis_key) == 0

            r_after_ks = await client.post(
                "/api/v1/ipam/vrfs",
                cookies={"rg_at": access_tok},
                headers={"X-CSRF-Token": csrf_tok, "Idempotency-Key": idemp_key},
                json={"name": f"VRF-KS-{tid.hex[:6]}", "route_distinguisher": "65001:777"},
            )
            assert r_after_ks.status_code == 401
            assert r_after_ks.headers.get("X-Idempotent-Replay") is None

            # 3. Token JWT con typ="refresh" enviado como acceso en ruta mutante -> 401 sin escribir idemp en KeyDB
            refresh_idemp_key = str(uuid.uuid4())
            refresh_jwt = jwt.encode(
                {
                    "sub": str(uid),
                    "tid": str(tid),
                    "tslug": fx["slug"],
                    "sid": sid,
                    "rol": "TENANT_ADMIN",
                    "all_r": True,
                    "typ": "refresh",
                    "iat": int(time.time()),
                    "exp": int(time.time()) + 600,
                },
                settings.ROSGRID_JWT_SECRET_KEY,
                algorithm="HS256",
            )
            r_ref_tok = await client.post(
                "/api/v1/ipam/vrfs",
                cookies={"rg_at": refresh_jwt},
                headers={"X-CSRF-Token": csrf_tok, "Idempotency-Key": refresh_idemp_key},
                json={"name": f"VRF-REF-{tid.hex[:6]}", "route_distinguisher": "65001:778"},
            )
            assert r_ref_tok.status_code == 401
            assert await fake_redis.exists(f"rg:{tid}:idemp:{uid}:{refresh_idemp_key}") == 0

            # 4. Token sin sesión / forjado en ruta protegida -> 401 antes de checkout DB/RLS
            r_unauth = await client.get("/api/v1/inventory/routers", cookies={"rg_at": "invalid.jwt.token"})
            assert r_unauth.status_code == 401
    finally:
        await fake_redis.delete(
            f"rg:{tid}:rt_family:{fid}",
            f"rg:{tid}:user_sessions:{uid}",
            idemp_redis_key,
        )


@pytest.mark.asyncio
async def test_req004_real_tls_socket_tofu_aborts_before_sending_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQ-004: Socket TLS real efímero prueba que TOFU aborta el handshake ANTES de enviar Authorization Basic."""
    monkeypatch.setattr("src.mikrotik.client.verify_router_host_ssrf_async", AsyncMock())
    received_chunks: list[bytes] = []
    ready_evt = threading.Event()
    server_port_holder: list[int] = []

    with tempfile.TemporaryDirectory() as tmpdir:
        cert_path = os.path.join(tmpdir, "srv.crt")
        key_path = os.path.join(tmpdir, "srv.key")
        _generate_ephemeral_self_signed_cert(cert_path, key_path)

        ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ssl_ctx.load_cert_chain(certfile=cert_path, keyfile=key_path)

        def _tls_server() -> None:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as raw_sock:
                raw_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                raw_sock.bind(("127.0.0.1", 0))
                server_port_holder.append(raw_sock.getsockname()[1])
                raw_sock.listen(1)
                raw_sock.settimeout(5.0)
                ready_evt.set()
                try:
                    conn, _ = raw_sock.accept()
                except TimeoutError:
                    return
                with conn:
                    conn.settimeout(2.0)
                    try:
                        with ssl_ctx.wrap_socket(conn, server_side=True) as tls_conn:
                            data = tls_conn.recv(4096)
                            if data:
                                received_chunks.append(data)
                    except (ssl.SSLError, OSError):
                        pass

        srv_thread = threading.Thread(target=_tls_server, daemon=True)
        srv_thread.start()
        assert ready_evt.wait(timeout=3.0)
        port = server_port_holder[0]

        client = MikrotikRestClient(
            host="127.0.0.1",
            port=port,
            username="secret_noc_user",
            password="placeholder_not_sent_tofu_test_pass",
            ssl_pinned_fingerprint="0" * 64,  # Fingerprint deliberadamente erróneo
            use_ssl=True,
        )
        try:
            with pytest.raises(MikrotikSSLFingerprintMismatchError):
                await client.get("/system/identity")
        finally:
            await client.close()
        srv_thread.join(timeout=3.0)

    # CERO bytes HTTP/Authorization transmitidos tras rechazo TOFU
    raw_received = b"".join(received_chunks)
    assert raw_received == b"", f"Se filtraron datos antes de abortar TOFU: {raw_received!r}"


@pytest.mark.asyncio
async def test_req012_req011_full_live_http_sec16_and_xff_spoofing_protection(fake_redis: aioredis.Redis) -> None:
    """REQ-011 / REQ-012: Flujo HTTP real login -> 2FA -> me -> refresh -> logout + rechazo XFF desde 10.0.0.5."""
    fx = await _seed_tenant_user_with_totp()
    tid: uuid.UUID = fx["tid"]
    uid: uuid.UUID = fx["uid"]

    # 1. Ejecutar login completo simulando peer RFC 1918 no confiable (10.0.0.5) con XFF forjado
    transport_untrusted = ASGITransport(app=app, client=("10.0.0.5", 50001))
    async with AsyncClient(transport=transport_untrusted, base_url="http://testserver") as client:
        r_login = await client.post(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": "198.51.100.77"},
            json={
                "tenant_slug": fx["slug"],
                "username_or_email": fx["username"],
                "password": fx["password"],
            },
        )
        assert r_login.status_code == 200, r_login.text
        login_data = r_login.json()
        assert login_data["next_step"] == "VERIFY_2FA_TOTP"
        challenge_id = login_data["challenge_id"]

        totp_code = pyotp.TOTP(fx["totp_secret"]).now()
        r_2fa = await client.post(
            "/api/v1/auth/2fa/verify",
            headers={"X-Forwarded-For": "198.51.100.77"},
            json={"challenge_id": challenge_id, "totp_code": totp_code},
        )
        assert r_2fa.status_code == 200, r_2fa.text
        csrf_tok = r_2fa.json()["csrf_token"]
        assert "rg_at" in r_2fa.cookies and "rg_rt" in r_2fa.cookies

        r_me = await client.get("/api/v1/auth/me")
        assert r_me.status_code == 200, r_me.text
        assert r_me.json()["username"] == fx["username"]

        r_ref = await client.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": csrf_tok})
        assert r_ref.status_code == 200, r_ref.text
        new_csrf = r_ref.json()["csrf_token"]

        r_out = await client.post(
            "/api/v1/auth/logout",
            headers={"X-CSRF-Token": new_csrf, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert r_out.status_code == 204

    # Verificar en PG17 que audit_logs registró la IP real del peer (10.0.0.5) y NO el XFF forjado (198.51.100.77)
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
            ip_row = (
                await conn.execute(
                    text(
                        "SELECT host(actor_ip) FROM audit_logs "
                        "WHERE tenant_id = :tid AND actor_user_id = :uid AND event_action = 'LOGIN_SUCCESSFUL' "
                        "ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"tid": tid, "uid": uid},
                )
            ).fetchone()
            assert ip_row is not None
            assert ip_row[0] == "10.0.0.5", f"XFF forjado no fue bloqueado: se registró {ip_row[0]}"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_req010_req012_req014_live_syslog_udp_socket_truncation_and_keydb_ttl(
    fake_redis: aioredis.Redis,
) -> None:
    """REQ-010 / REQ-012 / REQ-014: Socket UDP Syslog real recibe 4096B -> trunca <= 2048B en KeyDB con TTL."""
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    ring_key = f"rg:{tid}:router:{rid}:syslog:ring"
    active_key = f"rg:{tid}:router:{rid}:syslog:active"
    conf_key = f"rg:{tid}:router:{rid}:syslog:configured"
    hb_key = f"rg:{tid}:router:{rid}:syslog:heartbeat"

    loop = asyncio.get_running_loop()
    ip_map = {"127.0.0.1": (tid, rid)}
    name_map: dict[str, tuple[uuid.UUID, uuid.UUID]] = {}
    router_names = {rid: "r-udp-live"}

    transport, protocol = await loop.create_datagram_endpoint(
        lambda: SyslogUdpProtocol(ip_map, name_map, router_name_map=router_names),
        local_addr=("127.0.0.1", 0),
    )
    try:
        bound_port = transport.get_extra_info("sockname")[1]
        oversized_payload = (b"<134>system,info r-udp-live " + (b"A" * 4096))[:4096]
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.sendto(oversized_payload, ("127.0.0.1", bound_port))

        # Esperar a que las tareas de ingesta asíncrona escriban en KeyDB real
        for _ in range(40):
            if await fake_redis.llen(ring_key) >= 1:
                break
            await asyncio.sleep(0.05)

        stored_raw = await fake_redis.lindex(ring_key, 0)
        assert stored_raw is not None, "El datagrama UDP real no ingresó al RingBuffer de KeyDB"
        # JSON serializa tanto `raw` como `message` (ambos acotados <= SYSLOG_MAX_DATAGRAM_BYTES)
        parsed_ev = json.loads(stored_raw)
        assert len(parsed_ev["raw"]) <= SYSLOG_MAX_DATAGRAM_BYTES
        assert len(parsed_ev["message"]) <= SYSLOG_MAX_DATAGRAM_BYTES
        assert len(stored_raw.encode("utf-8")) <= (2 * SYSLOG_MAX_DATAGRAM_BYTES) + 512
        # Verificar TTL positivo en KeyDB volatile-lru (REQ-014)
        ttl_sec = await fake_redis.ttl(ring_key)
        assert ttl_sec > 0, f"RingBuffer Syslog sin TTL en KeyDB volatile-lru: ttl={ttl_sec}"
    finally:
        transport.close()
        pending = list(getattr(protocol, "_bg_tasks", set()))
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        await fake_redis.delete(ring_key, active_key, conf_key, hb_key)
