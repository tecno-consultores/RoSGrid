# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.redis_layer.sessions import (
    SESSION_TTL_SECONDS,
    _handle_token_reuse,
    _parse_closing_deadline,
    _rotate_rt_with_lua,
    _should_evict_active_session,
    compute_token_hash,
    create_session,
    get_role_idle_timeout_seconds,
    get_session,
    is_session_closing,
    kill_all_user_sessions,
    kill_session,
    mark_session_closing,
    rotate_refresh_token,
    sweep_expired_closing_sessions,
)
from tests.conftest import FakeAsyncRedis


@pytest.mark.asyncio
async def test_create_and_get_session(fake_redis: FakeAsyncRedis) -> None:
    with patch("src.redis_layer.sessions.get_redis_client", return_value=fake_redis):
        session_id, family_id, rt = await create_session(
            tenant_id="tenant-1",
            user_id="user-1",
            username="admin",
            full_name="Admin User",
            role="SUPERADMIN_GLOBAL",
            ip_address="192.168.1.100",
            user_agent="Mozilla/5.0",
        )

        assert len(session_id) == 32
        assert len(family_id) == 32
        assert len(rt) > 20

        sess_data = await get_session("tenant-1", session_id)
        assert sess_data is not None
        assert sess_data["user_id"] == "user-1"
        assert sess_data["username"] == "admin"
        assert sess_data["role"] == "SUPERADMIN_GLOBAL"
        assert sess_data["refresh_family_id"] == family_id
        assert sess_data["idle_timeout_seconds"] == "600"


def test_role_idle_timeout_stig_and_operator() -> None:
    # DISA STIG V-222390: 600s (10 min) para administradores
    assert get_role_idle_timeout_seconds("SUPERADMIN_GLOBAL") == 600
    assert get_role_idle_timeout_seconds("TENANT_ADMIN") == 600
    assert get_role_idle_timeout_seconds("SUPERVISOR") == 600
    # DISA STIG V-222389: 900s (15 min) para roles estándar y operadores
    assert get_role_idle_timeout_seconds("SUPPORT_L2") == 900
    assert get_role_idle_timeout_seconds("AUDITOR") == 900
    assert get_role_idle_timeout_seconds("SUPPORT_L1") == 900
    assert get_role_idle_timeout_seconds("FIELD_TECH") == 900
    assert get_role_idle_timeout_seconds("NOC_MONITOR") == 900


@pytest.mark.asyncio
async def test_kill_session_and_pubsub_event(fake_redis: FakeAsyncRedis) -> None:
    with patch("src.redis_layer.sessions.get_redis_client", return_value=fake_redis):
        session_id, _family_id, _ = await create_session(
            tenant_id="tenant-1",
            user_id="user-1",
            username="admin",
            full_name="Admin User",
            role="SUPERADMIN_GLOBAL",
            ip_address="192.168.1.100",
            user_agent="Mozilla/5.0",
        )

        # Matar sesión
        killed = await kill_session("tenant-1", session_id, killed_by="SOC_OPERATOR", reason="Compromiso sospechoso")
        assert killed is True

        # Sesión ya no debe existir
        sess_data = await get_session("tenant-1", session_id)
        assert sess_data is None

        # Re-intentar matar sesión ya destruida -> False
        killed_again = await kill_session("tenant-1", session_id)
        assert killed_again is False


@pytest.mark.asyncio
async def test_kill_session_silent_mode_no_ws_notify(fake_redis: FakeAsyncRedis) -> None:
    """Verifica que kill_session con notify_ws=False destruye la sesión sin publicar en Pub/Sub."""
    with patch("src.redis_layer.sessions.get_redis_client", return_value=fake_redis):
        session_id, _family_id, _ = await create_session(
            tenant_id="tenant-silence",
            user_id="user-silence",
            username="superadmin",
            full_name="Super Admin",
            role="SUPERADMIN_GLOBAL",
            ip_address="10.0.0.1",
            user_agent="AgentSwitch",
        )

        killed = await kill_session(
            "tenant-silence",
            session_id,
            killed_by="SUPERADMIN_TENANT_SWITCH",
            reason="Conmutación de tenant",
            notify_ws=False,
        )
        assert killed is True
        assert await get_session("tenant-silence", session_id) is None


@pytest.mark.asyncio
async def test_kill_all_user_sessions(fake_redis: FakeAsyncRedis) -> None:
    with patch("src.redis_layer.sessions.get_redis_client", return_value=fake_redis):
        # Crear 2 sesiones para el mismo usuario
        s1, _, _ = await create_session(
            tenant_id="tenant-1",
            user_id="user-42",
            username="analyst",
            full_name="Network Analyst",
            role="OPERATIONS_ANALYST",
            ip_address="10.0.0.1",
            user_agent="Agent1",
        )
        s2, _, _ = await create_session(
            tenant_id="tenant-1",
            user_id="user-42",
            username="analyst",
            full_name="Network Analyst",
            role="OPERATIONS_ANALYST",
            ip_address="10.0.0.2",
            user_agent="Agent2",
        )

        count = await kill_all_user_sessions("tenant-1", "user-42")
        assert count == 2

        assert await get_session("tenant-1", s1) is None
        assert await get_session("tenant-1", s2) is None


@pytest.mark.asyncio
async def test_rotate_refresh_token_lifecycle(fake_redis: FakeAsyncRedis) -> None:
    with patch("src.redis_layer.sessions.get_redis_client", return_value=fake_redis):
        session_id, family_id, initial_rt = await create_session(
            tenant_id="tenant-1",
            user_id="user-1",
            username="admin",
            full_name="Admin User",
            role="SUPERADMIN_GLOBAL",
            ip_address="192.168.1.100",
            user_agent="Mozilla/5.0",
        )

        # 1. Rotación válida 1
        success, err, new_rt_1 = await rotate_refresh_token("tenant-1", family_id, initial_rt)
        assert success is True
        assert err is None
        assert new_rt_1 is not None
        assert new_rt_1 != initial_rt

        # 2. Rotación con token incorrecto (hash mismatch)
        success, err, _ = await rotate_refresh_token("tenant-1", family_id, "wrong_token_value")
        assert success is False
        assert err == "HASH_MISMATCH"

        # 3. Detección de reúso de refresh token (Token Reuse Attack fuera de grace period)
        # Intentar volver a usar initial_rt que ya fue utilizado en el paso 1
        success, err, _ = await rotate_refresh_token("tenant-1", family_id, initial_rt, grace_period_seconds=0)
        assert success is False
        assert err == "REUSE_DETECTED"

        # La sesión debe haber sido liquidada por el Kill Switch
        assert await get_session("tenant-1", session_id) is None


@pytest.mark.asyncio
async def test_rotate_refresh_token_grace_period_success(fake_redis: FakeAsyncRedis) -> None:
    with patch("src.redis_layer.sessions.get_redis_client", return_value=fake_redis):
        session_id, family_id, initial_rt = await create_session(
            tenant_id="tenant-1",
            user_id="user-1",
            username="admin",
            full_name="Admin User",
            role="SUPERADMIN_GLOBAL",
            ip_address="192.168.1.100",
            user_agent="Mozilla/5.0",
        )

        # Rotación 1
        success, err, new_rt = await rotate_refresh_token("tenant-1", family_id, initial_rt, grace_period_seconds=10)
        assert success is True
        assert new_rt is not None

        # Reintento concurrente con initial_rt dentro de los 10s de gracia
        success2, err2, replayed_rt = await rotate_refresh_token(
            "tenant-1", family_id, initial_rt, grace_period_seconds=10
        )
        assert success2 is True
        assert err2 is None
        assert replayed_rt is not None and replayed_rt != initial_rt

        # No debe almacenarse last_issued_rt en texto claro en KeyDB
        fam_data = await fake_redis.hgetall(f"rg:tenant-1:rt_family:{family_id}")
        assert "last_issued_rt" not in fam_data
        assert "last_issued_rt_hash" in fam_data

        # La sesión NO debe haber sido liquidada
        sess = await get_session("tenant-1", session_id)
        assert sess is not None


@pytest.mark.asyncio
async def test_rotate_rt_prunes_history_ttl_and_closing_sweep(fake_redis: FakeAsyncRedis) -> None:
    """Valida poda a 16 hashes, TTL de active_sessions y sweep por closing_deadline_epoch."""
    import json
    import time

    from src.redis_layer.sessions import (
        cancel_session_closing,
        mark_session_closing,
        sweep_expired_closing_sessions,
    )

    with patch("src.redis_layer.sessions.get_redis_client", return_value=fake_redis):
        session_id, family_id, cur_rt = await create_session(
            tenant_id="tenant-1",
            user_id="user-1",
            username="admin",
            full_name="Admin User",
            role="SUPERADMIN_GLOBAL",
            ip_address="192.168.1.100",
            user_agent="Mozilla/5.0",
        )
        assert "rg:tenant-1:active_sessions" in fake_redis.expirations

        for _ in range(20):
            ok, err, nxt = await rotate_refresh_token("tenant-1", family_id, cur_rt)
            assert ok is True and err is None and nxt is not None
            cur_rt = nxt

        fam_data = await fake_redis.hgetall(f"rg:tenant-1:rt_family:{family_id}")
        assert len(json.loads(fam_data["used_rt_hashes"])) == 16
        assert len(json.loads(fam_data["used_rt_hashes_timed"])) <= 16

        # Marcar en cierre -> cancelar -> sweep NO debe matar la sesión si el deadline venció tras cancelar
        await mark_session_closing("tenant-1", session_id, grace_seconds=1)
        await cancel_session_closing("tenant-1", session_id)
        await fake_redis.zadd("rg:tenant-1:closing_sessions_zset", {session_id: float(int(time.time()) - 5)})
        killed = await sweep_expired_closing_sessions("tenant-1")
        assert killed == []
        assert await get_session("tenant-1", session_id) is not None

        # Marcar en cierre sin cancelar y con deadline expirado -> sweep SÍ debe liquidar sesión
        await mark_session_closing("tenant-1", session_id, grace_seconds=1)
        await fake_redis.hset(f"rg:tenant-1:sess:{session_id}", "closing_deadline_epoch", str(int(time.time()) - 5))
        await fake_redis.zadd("rg:tenant-1:closing_sessions_zset", {session_id: float(int(time.time()) - 5)})
        killed2 = await sweep_expired_closing_sessions("tenant-1")
        assert killed2 == [session_id]
        assert await get_session("tenant-1", session_id) is None


@pytest.mark.asyncio
async def test_rotate_refresh_token_expired_family(fake_redis: FakeAsyncRedis) -> None:
    with patch("src.redis_layer.sessions.get_redis_client", return_value=fake_redis):
        success, err, _ = await rotate_refresh_token("tenant-1", "non-existent-family", "token")
        assert success is False
        assert err == "EXPIRED_FAMILY"


@pytest.mark.asyncio
async def test_mark_session_closing_sets_positive_deadline_ttl_and_tenants_set(fake_redis: FakeAsyncRedis) -> None:
    """Verifica expires_at = now + grace, valor '1', TTL ex=grace_seconds y rg:closing_tenants_set."""
    with patch("src.redis_layer.sessions.get_redis_client", return_value=fake_redis):
        assert await mark_session_closing("tenant-1", "missing-sid", grace_seconds=35) is False

        sid, _fid, _rt = await create_session(
            tenant_id="tenant-1",
            user_id="user-1",
            username="admin",
            full_name="Admin",
            role="TENANT_ADMIN",
            ip_address="10.0.0.1",
            user_agent="UA",
        )
        with patch("src.redis_layer.sessions.time.time", return_value=1_700_000_000):
            marked = await mark_session_closing("tenant-1", sid, grace_seconds=35)
        assert marked is True
        assert await is_session_closing("tenant-1", sid) is True

        closing_key = f"rg:tenant-1:sess_closing:{sid}"
        assert await fake_redis.get(closing_key) == "1"
        assert closing_key in fake_redis.expirations
        assert await fake_redis.ttl(closing_key) in (34, 35)

        sess_data = await get_session("tenant-1", sid)
        assert sess_data is not None
        assert sess_data["closing_deadline_epoch"] == "1700000035"
        assert fake_redis.zsets["rg:tenant-1:closing_sessions_zset"][sid] == 1700000035.0
        assert "tenant-1" in await fake_redis.smembers("rg:closing_tenants_set")
        assert "rg:closing_tenants_set" in fake_redis.expirations


@pytest.mark.asyncio
async def test_handle_token_reuse_grace_boundary_one_second_and_missing_sid(fake_redis: FakeAsyncRedis) -> None:
    """Cubre frontera exacta grace_period_seconds=1 / now-rot==1, pipe.expire y reuse sin session_id."""
    with patch("src.redis_layer.sessions.get_redis_client", return_value=fake_redis):
        sid, fid, rt0 = await create_session(
            tenant_id="tenant-g",
            user_id="user-g",
            username="op",
            full_name="Op",
            role="SUPPORT_L1",
            ip_address="10.0.0.2",
            user_agent="UA",
        )
        rt_key = f"rg:tenant-g:rt_family:{fid}"
        h0 = compute_token_hash(rt0)
        h1 = compute_token_hash("next-rt")
        await fake_redis.hset(rt_key, mapping={"last_issued_rt_hash": h1})
        fake_redis.expirations.pop(rt_key, None)

        # grace_period_seconds=1 y now - rotation_ts == 1 (límite exacto > 0 y <= grace)
        with patch("src.redis_layer.sessions.time.time", return_value=1_700_000_010):
            ok, err, grace_tok = await _handle_token_reuse(
                tenant_id="tenant-g",
                family_id=fid,
                family_data={"session_id": sid, "last_issued_rt_hash": h1},
                received_hash=h0,
                used_hashes_timed={h0: 1_700_000_009},
                grace_period_seconds=1,
            )
        assert ok is True
        assert err is None
        assert grace_tok is not None
        assert rt_key in fake_redis.expirations

        # Reuse fuera de gracia con family_data sin session_id: usa fallback "" y metadata SECURITY_ROBOT
        with patch("src.redis_layer.sessions.kill_session", AsyncMock(return_value=False)) as mock_kill:
            ok2, err2, tok2 = await _handle_token_reuse(
                tenant_id="tenant-g",
                family_id=fid,
                family_data={},
                received_hash=h0,
                used_hashes_timed={h0: 1_700_000_000},
                grace_period_seconds=0,
            )
        assert (ok2, err2, tok2) == (False, "REUSE_DETECTED", None)
        mock_kill.assert_awaited_once_with(
            "tenant-g",
            "",
            killed_by="SECURITY_ROBOT",
            reason="Reúso de Refresh Token detectado",
        )


@pytest.mark.asyncio
async def test_sweep_expired_closing_sessions_bytes_boundary_and_continue() -> None:
    """Cubre bytes UTF-8 en zrangebyscore, frontera deadline==now, continue ante None y zrem final."""
    assert _parse_closing_deadline({}) is None

    mock_redis = MagicMock()
    mock_redis.zrangebyscore = AsyncMock(return_value=[b"sid-orphan", b"sid-boundary"])
    mock_redis.hgetall = AsyncMock(
        side_effect=[
            {},  # sid-orphan -> deadline_epoch is None -> zrem + continue
            {"closing_deadline_epoch": "1700000100"},  # sid-boundary -> deadline_epoch == now_epoch
        ]
    )
    mock_redis.exists = AsyncMock(return_value=1)  # is_still_closing=True -> fuerza evaluar deadline_epoch <= now
    mock_redis.zrem = AsyncMock(return_value=1)

    with (
        patch("src.redis_layer.sessions.get_redis_client", return_value=mock_redis),
        patch("src.redis_layer.sessions.time.time", return_value=1_700_000_100),
        patch("src.redis_layer.sessions.kill_session", AsyncMock(return_value=True)) as mock_kill,
    ):
        closed = await sweep_expired_closing_sessions("tenant-sw")

    assert closed == ["sid-boundary"]
    mock_redis.zrangebyscore.assert_awaited_once_with("rg:tenant-sw:closing_sessions_zset", min="-inf", max=1700000100)
    mock_redis.exists.assert_awaited_once_with("rg:tenant-sw:sess_closing:sid-boundary")
    mock_kill.assert_awaited_once_with(
        "tenant-sw",
        "sid-boundary",
        killed_by="SESSION_LIFECYCLE_WORKER",
        reason="Liberación automática por cierre de pestaña/navegador (Gracia 35s expirada)",
    )
    assert mock_redis.zrem.await_count == 2
    mock_redis.zrem.assert_any_await("rg:tenant-sw:closing_sessions_zset", "sid-orphan")
    mock_redis.zrem.assert_any_await("rg:tenant-sw:closing_sessions_zset", "sid-boundary")


@pytest.mark.asyncio
async def test_should_evict_active_session_hgetall_and_exists_fallback() -> None:
    """Verifica preservación de SERVICE_ACCOUNT y fallback a exists() cuando falta hgetall()."""

    class RedisWithHgetall:
        def __init__(self, payload: dict[str, str]) -> None:
            self._payload = payload

        async def hgetall(self, key: str) -> dict[str, str]:
            assert key == "rg:t1:sess:s1"
            return self._payload

    assert await _should_evict_active_session(RedisWithHgetall({"role": "SERVICE_ACCOUNT"}), "t1", "s1") is False
    assert await _should_evict_active_session(RedisWithHgetall({"role": "SUPPORT_L1"}), "t1", "s1") is True
    assert await _should_evict_active_session(RedisWithHgetall({}), "t1", "s1") is True

    class RedisOnlyExists:
        def __init__(self, exists_val: int) -> None:
            self._exists_val = exists_val
            self.seen_key: str | None = None

        async def exists(self, key: str) -> int:
            self.seen_key = key
            return self._exists_val

    r_exists = RedisOnlyExists(1)
    assert await _should_evict_active_session(r_exists, "t1", "s1") is False
    assert r_exists.seen_key == "rg:t1:sess:s1"

    r_missing = RedisOnlyExists(0)
    assert await _should_evict_active_session(r_missing, "t1", "s1") is True


@pytest.mark.asyncio
async def test_rotate_rt_with_lua_ok_grace_and_reuse_detection() -> None:
    """Verifica ejecución Lua atomica (_rotate_rt_with_lua) con args exactos y ramas OK/GRACE/REUSE."""
    captured: dict[str, Any] = {}

    class FakeLuaRedis:
        __module__ = "redis.asyncio.client"

        def register_script(self, script: str) -> Any:
            captured["script"] = script

            async def _run(*, keys: list[str], args: list[Any]) -> list[bytes]:
                captured["keys"] = keys
                captured["args"] = args
                return captured["response"]

            return _run

    redis = FakeLuaRedis()
    rt_key = "rg:t-lua:rt_family:fam-1"

    captured["response"] = [b"OK", b"OK"]
    with patch("src.redis_layer.sessions.time.time", return_value=1_700_000_500):
        ok, err, tok = await _rotate_rt_with_lua(redis, "t-lua", rt_key, "h-recv", 15)
    assert ok is True and err is None and tok is not None
    assert "HGET" in captured["script"]
    assert captured["keys"] == [rt_key]
    assert captured["args"][0] == "h-recv"
    assert captured["args"][1] == compute_token_hash(tok)
    assert len(captured["args"][2]) == 64
    assert captured["args"][3:] == [1700000500, 15, SESSION_TTL_SECONDS, 16]

    captured["response"] = [b"GRACE", b"OK"]
    ok_g, err_g, tok_g = await _rotate_rt_with_lua(redis, "t-lua", rt_key, "h-old", 15)
    assert ok_g is True and err_g is None and tok_g is not None

    captured["response"] = [b"ERR", b"REUSE_DETECTED", b"sess-compromised"]
    with patch("src.redis_layer.sessions.kill_session", AsyncMock(return_value=True)) as mock_kill:
        ok_r, err_r, tok_r = await _rotate_rt_with_lua(redis, "t-lua", rt_key, "h-reused", 0)
    assert (ok_r, err_r, tok_r) == (False, "REUSE_DETECTED", None)
    mock_kill.assert_awaited_once_with(
        "t-lua",
        "sess-compromised",
        killed_by="SECURITY_ROBOT",
        reason="Reúso de Refresh Token detectado",
    )

    captured["response"] = []
    ok_empty, err_empty, tok_empty = await _rotate_rt_with_lua(redis, "t-lua", rt_key, "h-x", 0)
    assert (ok_empty, err_empty, tok_empty) == (False, "ERROR", None)
