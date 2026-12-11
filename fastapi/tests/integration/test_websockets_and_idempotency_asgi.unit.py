# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Suite de Integración Real ASGI: WebSockets (`4401` Kill-Switch) e `IdempotencyMiddleware`.

Se ejecuta bajo `@pytest.mark.integration` contra PG17 + KeyDB reales.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import uuid
from datetime import date

import pytest
import redis as sync_redis
import redis.asyncio as aioredis
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src.api.v1.auth import create_jwt_access_token
from src.core.crypto import hash_password
from src.core.csrf import generate_csrf_token
from src.db.session import set_tenant_context
from src.main import app
from src.models.core import SystemRoleEnum, Tenant, User
from src.models.inventory import Router
from src.redis_layer.sessions import create_session

pytestmark = pytest.mark.integration


def _db_url() -> str:
    return os.environ.get(
        "ROSGRID_DATABASE_URL",
        "postgresql+asyncpg://rosgrid_runtime:cambiar_en_entorno_local@rosgrid_db:5432/rosgrid",
    )


def _sync_redis_client() -> sync_redis.Redis:
    redis_url = os.environ.get("ROSGRID_REDIS_URL", "redis://:cambiar_en_entorno_local@rosgrid-redis:6379/0")
    return sync_redis.from_url(redis_url, decode_responses=True, socket_timeout=5.0)


async def _seed_tenant_user_router() -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, str]:
    engine = create_async_engine(_db_url(), echo=False)
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    tag = tid.hex[:8]
    slug = f"ws-{tag}"
    try:
        async with AsyncSession(engine, expire_on_commit=False) as s:
            async with s.begin():
                await set_tenant_context(s, tid, is_superadmin=True)
                s.add(Tenant(id=tid, slug=slug, name=f"WS Tenant {tag}"))
                await s.flush()
                s.add(
                    User(
                        id=uid,
                        tenant_id=tid,
                        username=f"ws_admin_{tag}",
                        email=f"ws_{tag}@test.local",
                        full_name="WS Admin",
                        password_hash=hash_password("WsPass2026!"),
                        role=SystemRoleEnum.TENANT_ADMIN,
                        is_active=True,
                        has_all_routers_access=True,
                    )
                )
                await s.flush()
                s.add(
                    Router(
                        id=rid,
                        tenant_id=tid,
                        display_name=f"WS-Router-{tag}",
                        api_base_url=f"https://ws-{tag}.local:443",
                        api_port=443,
                        network_role="CORE",
                        physical_location="Rack-WS",
                        online_since_date=date(2026, 1, 1),
                        serial_number=f"SN-WS-{tag}",
                        created_by=uid,
                    )
                )
    finally:
        await engine.dispose()
    return tid, uid, rid, slug


def test_websocket_live_telemetry_and_session_killed_4401() -> None:
    """Verifica `/ws/v1/routers/{id}/live-telemetry` real y expulsión `4401` ante `SESSION_KILLED`."""
    tid, uid, rid, slug = asyncio.run(_seed_tenant_user_router())
    sid, fid, _ = asyncio.run(
        create_session(
            tenant_id=str(tid),
            user_id=str(uid),
            username="ws_live_user",
            full_name="WS Live",
            role="TENANT_ADMIN",
            ip_address="127.0.0.1",
            user_agent="pytest-ws",
        )
    )
    token = create_jwt_access_token(
        user_id=str(uid),
        tenant_id=str(tid),
        tenant_slug=slug,
        session_id=sid,
        role="TENANT_ADMIN",
        all_routers=True,
        preferred_username="ws_live_user",
    )

    r_sync = _sync_redis_client()
    subs_key = f"rg:{tid}:ws_subs:{rid}"
    telem_ch = f"rg:pubsub:telemetry:{tid}:{rid}"
    event_ch = f"rg:pubsub:events:{tid}"
    poll_evt = threading.Event()

    try:
        with TestClient(app) as tc:
            with tc.websocket_connect(
                f"/ws/v1/routers/{rid}/live-telemetry",
                cookies={"rg_at": token},
            ) as ws:
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and r_sync.scard(subs_key) < 1:
                    poll_evt.wait(0.05)
                assert r_sync.scard(subs_key) >= 1

                frame = {"router_id": str(rid), "cpu_load_pct": 22, "memory_used_pct": 35.0}
                r_sync.publish(telem_ch, json.dumps(frame))
                received = ws.receive_json()
                assert received["router_id"] == str(rid)
                assert received["cpu_load_pct"] == 22

                # Expulsar la sesión vía Pub/Sub SESSION_KILLED mientras el loop WS escucha
                kill_ev = {
                    "event": "SESSION_KILLED",
                    "event_name": "SESSION_KILLED",
                    "target_session_id": sid,
                    "target_user_id": str(uid),
                    "reason": "Kill WS Test",
                    "payload": {
                        "target_session_id": sid,
                        "target_user_id": str(uid),
                        "reason": "Kill WS Test",
                    },
                }
                r_sync.publish(event_ch, json.dumps(kill_ev))
                with pytest.raises(WebSocketDisconnect) as exc_info:
                    ws.receive_text()
                assert exc_info.value.code == 4401

            # Verificar limpieza de suscripción al cerrar WS (con loop ASGI/TestClient aún activo)
            deadline_clean = time.monotonic() + 2.0
            while time.monotonic() < deadline_clean and r_sync.scard(subs_key) > 0:
                poll_evt.wait(0.05)
            assert r_sync.scard(subs_key) == 0
    finally:
        r_sync.delete(
            subs_key,
            f"rg:{tid}:sess:{sid}",
            f"rg:{tid}:rt_family:{fid}",
            f"rg:{tid}:user_sessions:{uid}",
            f"rg:{tid}:active_sessions",
            f"rg:sess_idx:{sid}",
        )
        r_sync.close()


def test_websocket_tenant_events_and_session_killed_4401() -> None:
    """Verifica `/ws/v1/tenant/events` real: entrega de eventos de tenant y cierre `4401` al matar sesión."""
    tid, uid, rid, slug = asyncio.run(_seed_tenant_user_router())
    sid, fid, _ = asyncio.run(
        create_session(
            tenant_id=str(tid),
            user_id=str(uid),
            username="ws_events_user",
            full_name="WS Events",
            role="TENANT_ADMIN",
            ip_address="127.0.0.1",
            user_agent="pytest-ws",
        )
    )
    token = create_jwt_access_token(
        user_id=str(uid),
        tenant_id=str(tid),
        tenant_slug=slug,
        session_id=sid,
        role="TENANT_ADMIN",
        all_routers=True,
        preferred_username="ws_events_user",
    )

    r_sync = _sync_redis_client()
    event_ch = f"rg:pubsub:events:{tid}"
    poll_evt = threading.Event()
    ev1_received = threading.Event()

    def _publish_after_connect() -> None:
        deadline_sub = time.monotonic() + 3.0
        while time.monotonic() < deadline_sub:
            sub_counts = r_sync.pubsub_numsub(event_ch)
            if sub_counts and int(sub_counts[0][1]) >= 1:
                break
            poll_evt.wait(0.02)
        r_sync.publish(
            event_ch,
            json.dumps(
                {
                    "type": "HIGH_CPU",
                    "event": "HIGH_CPU",
                    "tenant_id": str(tid),
                    "router_id": str(rid),
                    "payload": {"cpu_load_pct": 95},
                    "timestamp": "2026-11-28T23:40:00Z",
                }
            ),
        )
        ev1_received.wait(timeout=3.0)
        r_sync.publish(
            event_ch,
            json.dumps(
                {
                    "event": "SESSION_KILLED",
                    "event_name": "SESSION_KILLED",
                    "target_session_id": sid,
                    "target_user_id": str(uid),
                    "reason": "Revocado desde Kill-Switch",
                    "payload": {
                        "target_session_id": sid,
                        "target_user_id": str(uid),
                        "reason": "Revocado desde Kill-Switch",
                    },
                }
            ),
        )

    pub_thread = threading.Thread(target=_publish_after_connect, daemon=True)
    try:
        with TestClient(app) as tc:
            pub_thread.start()
            with tc.websocket_connect("/ws/v1/tenant/events", cookies={"rg_at": token}) as ws:
                ev1 = ws.receive_json()
                assert ev1["event"] == "HIGH_CPU"
                assert ev1["payload"]["cpu_load_pct"] == 95
                ev1_received.set()

                ev2 = ws.receive_json()
                assert ev2["event_name"] == "SESSION_KILLED"

                with pytest.raises(WebSocketDisconnect) as exc_info:
                    ws.receive_text()
                assert exc_info.value.code == 4401
        pub_thread.join(timeout=2.0)
    finally:
        r_sync.delete(
            f"rg:{tid}:sess:{sid}",
            f"rg:{tid}:rt_family:{fid}",
            f"rg:{tid}:user_sessions:{uid}",
            f"rg:{tid}:active_sessions",
            f"rg:sess_idx:{sid}",
        )
        r_sync.close()


@pytest.mark.asyncio
async def test_idempotency_middleware_asgi_204_exclusions_and_concurrent_race(fake_redis: aioredis.Redis) -> None:
    """Verifica `IdempotencyMiddleware` sobre ASGI real: replay 204, exclusiones y carrera 201+409."""
    tid, uid, rid, slug = await _seed_tenant_user_router()
    pending_uid = uuid.uuid4()
    engine = create_async_engine(_db_url(), echo=False)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as s:
            async with s.begin():
                await s.execute(text("SELECT set_config('app.is_superadmin_global', 'true', true)"))
                s.add(
                    User(
                        id=pending_uid,
                        tenant_id=tid,
                        username=f"pending_{pending_uid.hex[:8]}",
                        email=f"pending_{pending_uid.hex[:8]}@test.local",
                        full_name="Pending User",
                        password_hash=hash_password("PendPass2026!"),
                        role=SystemRoleEnum.SUPPORT_L1,
                        is_active=False,
                    )
                )
    finally:
        await engine.dispose()

    sid, fid, _ = await create_session(
        tenant_id=str(tid),
        user_id=str(uid),
        username=f"ws_admin_{tid.hex[:8]}",
        full_name="Idemp Admin",
        role="TENANT_ADMIN",
        ip_address="127.0.0.1",
        user_agent="pytest-idemp",
    )
    token = create_jwt_access_token(
        user_id=str(uid),
        tenant_id=str(tid),
        tenant_slug=slug,
        session_id=sid,
        role="TENANT_ADMIN",
        all_routers=True,
        preferred_username=f"ws_admin_{tid.hex[:8]}",
    )
    csrf_tok = generate_csrf_token(sid, str(tid))

    idemp_del = str(uuid.uuid4())
    idemp_race = str(uuid.uuid4())
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Replay 204 No Content sin fallo 500
            r_del1 = await client.delete(
                f"/api/v1/users/{pending_uid}/reject",
                cookies={"rg_at": token},
                headers={"X-CSRF-Token": csrf_tok, "Idempotency-Key": idemp_del},
            )
            assert r_del1.status_code == 204

            r_del2 = await client.delete(
                f"/api/v1/users/{pending_uid}/reject",
                cookies={"rg_at": token},
                headers={"X-CSRF-Token": csrf_tok, "Idempotency-Key": idemp_del},
            )
            assert r_del2.status_code == 204
            assert r_del2.headers.get("X-Idempotent-Replay") == "true"

            # 2. Exclusión de /vault/reveal y /mcp-token (no exige Idempotency-Key, no devuelve 400 de idempotencia)
            r_vault = await client.post(
                f"/api/v1/inventory/routers/{rid}/vault/reveal",
                cookies={"rg_at": token},
                headers={"X-CSRF-Token": csrf_tok},
                json={"totp_code": "000000", "reason": "Test exclusion"},
            )
            assert r_vault.status_code != 400 or "Idempotency-Key" not in r_vault.text

            r_mcp = await client.post(
                f"/api/v1/users/{uid}/mcp-token",
                cookies={"rg_at": token},
                headers={"X-CSRF-Token": csrf_tok},
                json={"totp_code": "000000"},
            )
            assert r_mcp.status_code != 400 or "Idempotency-Key" not in r_mcp.text

            # 3. Carrera concurrente con la misma Idempotency-Key -> exactamente 1x 201 + 1x 409
            vrf_payload = {"name": f"VRF-Race-{tid.hex[:6]}", "route_distinguisher": "65001:999"}
            r_a, r_b = await asyncio.gather(
                client.post(
                    "/api/v1/ipam/vrfs",
                    cookies={"rg_at": token},
                    headers={"X-CSRF-Token": csrf_tok, "Idempotency-Key": idemp_race},
                    json=vrf_payload,
                ),
                client.post(
                    "/api/v1/ipam/vrfs",
                    cookies={"rg_at": token},
                    headers={"X-CSRF-Token": csrf_tok, "Idempotency-Key": idemp_race},
                    json=vrf_payload,
                ),
            )
            statuses = sorted([r_a.status_code, r_b.status_code])
            assert statuses == [201, 409], f"Se esperaba [201, 409] en carrera de idempotencia, obtenido: {statuses}"
    finally:
        await fake_redis.delete(
            f"rg:{tid}:sess:{sid}",
            f"rg:{tid}:rt_family:{fid}",
            f"rg:{tid}:user_sessions:{uid}",
            f"rg:{tid}:active_sessions",
            f"rg:sess_idx:{sid}",
            f"rg:{tid}:idemp:{uid}:{idemp_del}",
            f"rg:{tid}:idemp:{uid}:{idemp_del}:lock",
            f"rg:{tid}:idemp:{uid}:{idemp_race}",
            f"rg:{tid}:idemp:{uid}:{idemp_race}:lock",
        )
