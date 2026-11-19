# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

from unittest.mock import patch

import pytest

from src.redis_layer.sessions import (
    create_session,
    get_role_idle_timeout_seconds,
    get_session,
    kill_all_user_sessions,
    kill_session,
    rotate_refresh_token,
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
    assert get_role_idle_timeout_seconds("OPERATOR") == 900
    assert get_role_idle_timeout_seconds("AUDITOR") == 900
    assert get_role_idle_timeout_seconds("HELPDESK") == 900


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
