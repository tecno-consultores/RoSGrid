# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Suite de Integración Real contra KeyDB (Lua scripts, TTL STIG, concurrencia y Pub/Sub).

Se ejecuta bajo `@pytest.mark.integration` contra `rosgrid-redis` (`eqalpha/keydb`).
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid

import pytest
import redis.asyncio as aioredis
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient

from src.api.v1.auth import _consume_preauth_challenge, create_jwt_access_token
from src.main import app
from src.redis_layer.sessions import (
    compute_token_hash,
    create_session,
    get_session,
    kill_session,
    rotate_refresh_token,
)
from src.services.diagnostic_governor import DiagnosticGovernor

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_keydb_rotate_refresh_token_lua_grace_and_reuse_kill_switch(fake_redis: aioredis.Redis) -> None:
    """Verifica `_ROTATE_RT_LUA` real: concurrencia dentro de gracia (<=5s) y Kill-Switch fuera de gracia."""
    tid = str(uuid.uuid4())
    uid = str(uuid.uuid4())
    sid, fid, initial_rt = await create_session(
        tenant_id=tid,
        user_id=uid,
        username="lua_rot_user",
        full_name="Lua Rotation",
        role="TENANT_ADMIN",
        ip_address="127.0.0.1",
        user_agent="pytest-keydb",
    )

    try:
        # 1. Dos rotaciones concurrentes con el mismo RT inicial dentro de ventana de gracia (5s)
        res1, res2 = await asyncio.gather(
            rotate_refresh_token(tid, fid, initial_rt, grace_period_seconds=5),
            rotate_refresh_token(tid, fid, initial_rt, grace_period_seconds=5),
        )
        assert res1[0] is True and res1[1] is None and res1[2] is not None
        assert res2[0] is True and res2[1] is None and res2[2] is not None
        assert res1[2] != res2[2]
        assert await get_session(tid, sid) is not None

        # 2. Envejecer la marca de tiempo de `initial_rt` > 5s para simular reúso malicioso fuera de gracia
        rt_key = f"rg:{tid}:rt_family:{fid}"
        raw_timed = await fake_redis.hget(rt_key, "used_rt_hashes_timed")
        timed_map = json.loads(raw_timed or "{}")
        initial_hash = compute_token_hash(initial_rt)
        assert initial_hash in timed_map
        timed_map[initial_hash] = int(time.time()) - 15
        await fake_redis.hset(rt_key, "used_rt_hashes_timed", json.dumps(timed_map))

        ok, err_code, new_rt = await rotate_refresh_token(tid, fid, initial_rt, grace_period_seconds=5)
        assert ok is False
        assert err_code == "REUSE_DETECTED"
        assert new_rt is None

        # La sesión y la familia deben haber sido destruidas por Kill-Switch
        assert await get_session(tid, sid) is None
        assert await fake_redis.exists(rt_key) == 0
        assert await fake_redis.exists(f"rg:sess_idx:{sid}") == 0
    finally:
        await fake_redis.delete(
            f"rg:{tid}:sess:{sid}",
            f"rg:{tid}:rt_family:{fid}",
            f"rg:{tid}:user_sessions:{uid}",
            f"rg:{tid}:active_sessions",
            f"rg:sess_idx:{sid}",
        )


@pytest.mark.asyncio
async def test_keydb_preauth_consume_lua_atomic_single_winner(fake_redis: aioredis.Redis) -> None:
    """Verifica `_PREAUTH_CONSUME_LUA` real: solo 1 de 5 intentos concurrentes consume el desafío 2FA."""
    tid = str(uuid.uuid4())
    cid = f"chal-{uuid.uuid4().hex}"
    preauth_key = f"rg:{tid}:preauth:{cid}"
    idx_key = f"rg:preauth_idx:{cid}"
    att_key = f"rg:preauth_attempts:{cid}"

    await fake_redis.hset(preauth_key, mapping={"user_id": str(uuid.uuid4()), "tenant_id": tid})
    await fake_redis.expire(preauth_key, 180)
    await fake_redis.set(idx_key, preauth_key, ex=180)
    await fake_redis.set(att_key, "0", ex=180)

    results = await asyncio.gather(
        *[_consume_preauth_challenge(fake_redis, preauth_key, cid) for _ in range(5)],
        return_exceptions=True,
    )
    successes = [r for r in results if r is None]
    auth_errors = [r for r in results if isinstance(r, HTTPException) and r.status_code == 401]
    assert len(successes) == 1
    assert len(auth_errors) == 4
    assert await fake_redis.exists(preauth_key, idx_key, att_key) == 0


@pytest.mark.asyncio
async def test_keydb_diagnostic_governor_incr_expire_and_release_lua(fake_redis: aioredis.Redis) -> None:
    """Verifica `_INCR_EXPIRE_LUA` y `lua_release` en KeyDB real sin contadores negativos."""
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    rate_key = f"rg:{tid}:diag:rate:test:{rid}"
    inflight_key = f"rg:{tid}:diag:inflight:{rid}"

    try:
        counts = await asyncio.gather(
            *[DiagnosticGovernor._atomic_incr_with_ttl(fake_redis, rate_key, 60) for _ in range(4)]
        )
        assert sorted(counts) == [1, 2, 3, 4]
        ttl_val = await fake_redis.ttl(rate_key)
        assert 1 <= ttl_val <= 60

        for i in range(1, 4):
            val = await DiagnosticGovernor._atomic_incr_with_ttl(fake_redis, inflight_key, 30)
            assert val == i

        await DiagnosticGovernor._release_inflight_slot(fake_redis, inflight_key)
        assert await fake_redis.get(inflight_key) == "2"

        await DiagnosticGovernor._release_inflight_slot(fake_redis, inflight_key)
        assert await fake_redis.get(inflight_key) == "1"

        await DiagnosticGovernor._release_inflight_slot(fake_redis, inflight_key)
        assert await fake_redis.exists(inflight_key) == 0

        # Liberación extra sobre clave ya inexistente nunca debe producir valores negativos
        await DiagnosticGovernor._release_inflight_slot(fake_redis, inflight_key)
        assert await fake_redis.exists(inflight_key) == 0
    finally:
        await fake_redis.delete(rate_key, inflight_key)


@pytest.mark.asyncio
async def test_keydb_stig_idle_timeout_and_passive_poll_header(fake_redis: aioredis.Redis) -> None:
    """Verifica `X-RoSGrid-Passive-Poll: 1` sin refrescar `last_activity_at` y expiración real 401."""
    tid = str(uuid.uuid4())
    uid = str(uuid.uuid4())
    sid, fid, _ = await create_session(
        tenant_id=tid,
        user_id=uid,
        username="stig_idle_user",
        full_name="STIG Idle",
        role="TENANT_ADMIN",
        ip_address="127.0.0.1",
        user_agent="pytest-stig",
    )
    sess_key = f"rg:{tid}:sess:{sid}"
    access_token = create_jwt_access_token(
        user_id=uid,
        tenant_id=tid,
        tenant_slug="stig-test",
        session_id=sid,
        role="TENANT_ADMIN",
        all_routers=True,
        preferred_username="stig_idle_user",
    )

    try:
        stale_but_valid = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(time.time()) - 3))
        await fake_redis.hset(sess_key, mapping={"last_activity_at": stale_but_valid, "idle_timeout_seconds": "10"})

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Polling pasivo: pasa autenticación pero NO refresca last_activity_at
            r_passive = await client.get(
                "/api/v1/sessions/active",
                cookies={"rg_at": access_token},
                headers={"X-RoSGrid-Passive-Poll": "1"},
            )
            assert r_passive.status_code == 200
            after_passive = await fake_redis.hget(sess_key, "last_activity_at")
            assert after_passive == stale_but_valid

            # 2. Actividad humana normal: SÍ refresca last_activity_at
            r_active = await client.get(
                "/api/v1/sessions/active",
                cookies={"rg_at": access_token},
            )
            assert r_active.status_code == 200
            after_active = await fake_redis.hget(sess_key, "last_activity_at")
            assert after_active != stale_but_valid

            # 3. Exceder idle_timeout_seconds (2s): polling pasivo también debe rechazar con 401 y matar sesión
            expired_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(time.time()) - 5))
            await fake_redis.hset(sess_key, mapping={"last_activity_at": expired_iso, "idle_timeout_seconds": "2"})

            r_expired = await client.get(
                "/api/v1/sessions/active",
                cookies={"rg_at": access_token},
                headers={"X-RoSGrid-Passive-Poll": "1"},
            )
            assert r_expired.status_code == 401
            assert await fake_redis.exists(sess_key) == 0
    finally:
        await fake_redis.delete(
            sess_key,
            f"rg:{tid}:rt_family:{fid}",
            f"rg:{tid}:user_sessions:{uid}",
            f"rg:{tid}:active_sessions",
            f"rg:sess_idx:{sid}",
        )


@pytest.mark.asyncio
async def test_keydb_pubsub_session_killed_event(fake_redis: aioredis.Redis) -> None:
    """Verifica publicación real del evento `SESSION_KILLED` en `rg:pubsub:events:{tid}` al revocar sesión."""
    tid = str(uuid.uuid4())
    uid = str(uuid.uuid4())
    sid, fid, _ = await create_session(
        tenant_id=tid,
        user_id=uid,
        username="pubsub_user",
        full_name="PubSub User",
        role="SUPPORT_L2",
        ip_address="127.0.0.1",
        user_agent="pytest-pubsub",
    )
    channel = f"rg:pubsub:events:{tid}"
    pubsub = fake_redis.pubsub()

    try:
        await pubsub.subscribe(channel)
        killed = await kill_session(tid, sid, killed_by="ADMIN_E2E", reason="Kill PubSub Test")
        assert killed is True

        received: dict[str, object] | None = None
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.5)
            if msg and msg.get("data"):
                raw = msg["data"]
                received = json.loads(raw if isinstance(raw, str) else raw.decode("utf-8"))
                break

        assert received is not None, "No se recibió evento SESSION_KILLED por KeyDB Pub/Sub"
        assert received.get("event_name") == "SESSION_KILLED"
        assert received.get("target_session_id") == sid
        assert received.get("reason") == "Kill PubSub Test"
    finally:
        await pubsub.unsubscribe(channel)
        await pubsub.aclose()
        await fake_redis.delete(
            f"rg:{tid}:sess:{sid}",
            f"rg:{tid}:rt_family:{fid}",
            f"rg:{tid}:user_sessions:{uid}",
            f"rg:{tid}:active_sessions",
            f"rg:sess_idx:{sid}",
        )
