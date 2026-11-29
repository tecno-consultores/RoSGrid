# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias de endurecimiento Hito 30.43 / Spec 115 para workers asíncronos."""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from src.mikrotik.ssl_tofu import MikrotikSSLFingerprintMismatchError
from src.models.inventory import Router, RouterAdminStateEnum, SSLTrustStatusEnum
from src.models.operations import AlertChannelTypeEnum, NotificationChannel
from src.workers.alert_dispatcher_worker import (
    _dispatch_telegram,
    _dispatch_to_channel,
    alert_dispatcher_worker_loop,
)
from src.workers.health_monitor_worker import (
    _check_router_in_maintenance,
    _evaluate_single_router,
    run_health_monitor_cycle,
)
from src.workers.subscriber_status_poller import _is_router_cb_open, poll_tenant_subscribers_cycle
from src.workers.syslog_collector import (
    _SYSLOG_MAX_CONCURRENT_TASKS,
    SyslogUdpProtocol,
    load_router_syslog_maps,
    push_event_to_ringbuffer,
)
from src.workers.vault_rotation_worker import _rotate_single_vault, run_vault_rotation_cycle
from tests.conftest import FakeAsyncRedis


class _FakeExecuteResult:
    def __init__(self, items: list[Any] | None = None, rows: list[Any] | None = None) -> None:
        self._items = items or []
        self._rows = rows if rows is not None else self._items

    def scalars(self) -> Any:
        items = self._items

        class _Scalars:
            def all(self) -> list[Any]:
                return items

        return _Scalars()

    def scalar_one_or_none(self) -> Any:
        return self._items[0] if self._items else None

    def all(self) -> list[Any]:
        return self._rows


@pytest.mark.asyncio
async def test_vault_rotation_reverts_router_password_on_commit_failure_and_isolates_sessions() -> None:
    """Si falla session.commit() tras cambiar clave en RouterOS, intenta revertir a old_password y aísla sesiones."""
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    router = Router(
        id=rid,
        tenant_id=tid,
        display_name="R-Vault-Revert",
        api_base_url="https://10.1.1.1:443",
        api_port=443,
    )
    vault = MagicMock()
    vault.router_id = rid
    vault.tenant_id = tid
    vault.api_username = "noc-api"
    vault.rotation_interval_days = 30
    vault.current_password_ciphertext = b"old-ct"
    vault.current_password_iv = b"old-iv-12b!!"
    vault.current_password_tag = b"old-tag-16bytes!"
    vault.router = router

    fake_client = AsyncMock()
    fake_client.password = "old-secure-pass"
    fake_client.close = AsyncMock()

    session = AsyncMock()
    session.add = MagicMock()
    session.execute.return_value = _FakeExecuteResult([vault])
    session.commit.side_effect = [None, RuntimeError("DB commit failure"), None]

    with (
        patch("src.workers.vault_rotation_worker._create_client_from_vault", return_value=fake_client),
        patch("src.workers.vault_rotation_worker.write_audit_log", AsyncMock()) as mock_vault_audit,
    ):
        await _rotate_single_vault(session, vault, router)

    mock_vault_audit.assert_awaited_once()
    audit_kwargs = mock_vault_audit.await_args.kwargs
    assert audit_kwargs["tenant_id"] == tid
    assert audit_kwargs["router_display_name"] == "R-Vault-Revert"
    assert audit_kwargs["event_action"] == "VAULT_ROTATION_AUTOMATED"
    assert vault.last_rotation_status == "FAILED"
    assert isinstance(vault.previous_password_ciphertext, bytes)
    assert vault.next_rotation_due_at is not None
    assert fake_client.patch.await_count == 2
    second_call = fake_client.patch.await_args_list[1]
    assert second_call.args[0] == "user/noc-api"
    assert second_call.args[1]["password"] == "old-secure-pass"

    opened_sessions: list[AsyncMock] = []
    outer_session = AsyncMock()
    outer_session.execute.return_value = _FakeExecuteResult([vault])

    @asynccontextmanager
    async def _session_factory() -> Any:
        if not opened_sessions:
            s = outer_session
        else:
            s = AsyncMock()
            s.execute.return_value = _FakeExecuteResult([])
        opened_sessions.append(s)
        yield s

    with (
        patch("src.workers.vault_rotation_worker.async_session_maker", side_effect=_session_factory),
        patch("src.workers.vault_rotation_worker._rotate_single_vault", AsyncMock()) as mock_rot,
    ):
        await run_vault_rotation_cycle()
    assert len(opened_sessions) == 2
    mock_rot.assert_awaited_once()
    assert mock_rot.await_args.args[0] is opened_sessions[1]


@pytest.mark.asyncio
async def test_health_monitor_ssl_mismatch_maintenance_and_session_isolation(fake_redis: FakeAsyncRedis) -> None:
    """Valida SSL mismatch en health_monitor, filtros MaintenanceWindow y aislamiento de AsyncSession."""
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    router = Router(
        id=rid,
        tenant_id=tid,
        display_name="R-Health",
        api_base_url="https://10.2.2.2:443",
        api_port=443,
        admin_state=RouterAdminStateEnum.PRODUCTION,
        ssl_trust_status=SSLTrustStatusEnum.TRUSTED_PINNED,
    )
    router.vault = MagicMock()

    # 1. MaintenanceWindow solo suprime alertas si suppress_alerts != False
    sess_maint = AsyncMock()
    sess_maint.execute.return_value = _FakeExecuteResult([MagicMock(suppress_alerts=False)])
    assert await _check_router_in_maintenance(sess_maint, tid, rid) is False
    sess_maint.execute.return_value = _FakeExecuteResult([MagicMock(suppress_alerts=True)])
    assert await _check_router_in_maintenance(sess_maint, tid, rid) is True

    # 2. SSL Mismatch fuerza is_reachable=False y publica evento crítico
    bad_client = AsyncMock()
    bad_client.get.side_effect = MikrotikSSLFingerprintMismatchError("exp", "obs")
    bad_client.close = AsyncMock()
    sess_eval = AsyncMock()
    sess_eval.execute.return_value = _FakeExecuteResult([])

    with (
        patch("src.workers.health_monitor_worker._create_client_from_vault", return_value=bad_client),
        patch("src.workers.health_monitor_worker._publish_alert_and_event", AsyncMock()) as mock_pub,
    ):
        await _evaluate_single_router(sess_eval, fake_redis, router)

    assert router.is_reachable is False
    assert router.ssl_trust_status == SSLTrustStatusEnum.FINGERPRINT_MISMATCH
    mock_pub.assert_awaited_once()
    assert mock_pub.await_args.args[4] == "SSL_MISMATCH"

    # 3. run_health_monitor_cycle cierra la sesión de lectura ANTES de I/O HTTP y abre sesión corta para el delta
    opened: list[AsyncMock] = []
    active_sessions = 0
    sessions_active_during_io: list[int] = []
    list_sess = AsyncMock()
    list_sess.execute.return_value = _FakeExecuteResult([router])

    @asynccontextmanager
    async def _hm_session_factory() -> Any:
        nonlocal active_sessions
        if not opened:
            s = list_sess
        else:
            s = AsyncMock()
            s.execute.return_value = _FakeExecuteResult([])
        opened.append(s)
        active_sessions += 1
        try:
            yield s
        finally:
            active_sessions -= 1

    async def _mutating_eval(_session: Any, _redis: Any, r_arg: Router, **_kwargs: Any) -> None:
        sessions_active_during_io.append(active_sessions)
        r_arg.is_reachable = True

    with (
        patch("src.workers.health_monitor_worker.get_redis_client", return_value=fake_redis),
        patch("src.workers.health_monitor_worker.async_session_maker", side_effect=_hm_session_factory),
        patch("src.workers.health_monitor_worker.purge_expired_maintenance_windows", AsyncMock()),
        patch("src.workers.health_monitor_worker._evaluate_single_router", side_effect=_mutating_eval) as mock_eval,
    ):
        await run_health_monitor_cycle()

    assert len(opened) == 3
    assert sessions_active_during_io == [0]
    assert mock_eval.await_args.args[0] is None
    opened[2].commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_subscriber_poller_cb_keys_and_per_router_session(fake_redis: FakeAsyncRedis) -> None:
    """_is_router_cb_open detecta clave estándar y legacy; el ciclo abre sesión corta por router."""
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    await fake_redis.set(f"rg:{tid}:diag:cb:{rid}", "OPEN")
    assert await _is_router_cb_open(fake_redis, tid, rid) is True

    r1 = Router(id=rid, tenant_id=tid, display_name="R-Poll-1", api_base_url="https://10.3.3.3:443")
    opened: list[AsyncMock] = []
    list_sess = AsyncMock()
    list_sess.execute.return_value = _FakeExecuteResult([r1])

    @asynccontextmanager
    async def _poll_session_factory() -> Any:
        s = list_sess if not opened else AsyncMock()
        opened.append(s)
        yield s

    with (
        patch("src.workers.subscriber_status_poller.async_session_maker", side_effect=_poll_session_factory),
        patch("src.workers.subscriber_status_poller.set_tenant_context", AsyncMock()),
        patch("src.workers.subscriber_status_poller._poll_single_router_sessions", AsyncMock()) as mock_poll,
        patch("src.workers.subscriber_status_poller.asyncio.sleep", AsyncMock()),
    ):
        await poll_tenant_subscribers_cycle(tid, is_isp_mode=True)

    assert len(opened) == 1
    assert mock_poll.await_args.kwargs["session"] is None


@pytest.mark.asyncio
async def test_syslog_collector_cross_tenant_exclusion_cap_and_critical_counter(fake_redis: FakeAsyncRedis) -> None:
    """Excluye IPs compartidas entre tenants, respeta tope de tareas UDP e incrementa contador crítico."""
    t1, t2 = uuid.uuid4(), uuid.uuid4()
    r1, r2, r3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    sess = AsyncMock()
    sess.execute.return_value = _FakeExecuteResult(
        rows=[
            (r1, t1, "https://192.168.88.1:443", "R-Shared-1", "ID-1"),
            (r2, t2, "https://192.168.88.1:443", "R-Shared-2", "ID-2"),
            (r3, t1, "https://10.90.0.5:443", "R-Unique", "ID-3"),
        ]
    )

    @asynccontextmanager
    async def _ctx() -> Any:
        yield sess

    with patch("src.db.session.async_session_maker", side_effect=_ctx):
        ip_map, name_map = await load_router_syslog_maps()

    assert "192.168.88.1" not in ip_map
    assert ip_map["10.90.0.5"] == (t1, r3)
    assert "r-unique" in name_map

    # Saturación de tareas UDP: descarta sin programar si ya alcanzó _SYSLOG_MAX_CONCURRENT_TASKS
    proto = SyslogUdpProtocol(ip_router_map={"10.90.0.5": (t1, r3)})
    proto._bg_tasks = {MagicMock() for _ in range(_SYSLOG_MAX_CONCURRENT_TASKS)}
    with patch("asyncio.create_task") as mock_ct:
        proto.datagram_received(b"<131>system,error,critical login failure", ("10.90.0.5", 514))
        mock_ct.assert_not_called()

    # Incremento de métrica crítica en rg:{tid}:router:{rid}:syslog_stats (separado de router:state)
    from src.schemas.syslog import SyslogEvent

    ev = SyslogEvent(
        timestamp="2026-11-19T00:00:00Z",
        severity="critical",
        facility="system",
        topics="system,critical",
        message="login failure",
        raw="<131>system,error,critical login failure",
        is_critical=True,
    )
    with patch("src.workers.syslog_collector.get_redis_client", return_value=fake_redis):
        await push_event_to_ringbuffer(t1, r3, ev)
    syslog_stats = await fake_redis.hgetall(f"rg:{t1}:router:{r3}:syslog_stats")
    assert syslog_stats["syslog_critical_events_total"] == "1"
    assert await fake_redis.hgetall(f"rg:{t1}:router:{r3}:state") == {}


@pytest.mark.asyncio
async def test_alert_dispatcher_redacts_telegram_token_and_reconnects_pubsub(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Enmascara bot_token en excepciones/logs y reconecta el loop Pub/Sub tras fallo transitorio."""
    secret_token = "99887766:AAFakeSecretTokenXYZ"
    req = httpx.Request("POST", f"https://api.telegram.org/bot{secret_token}/sendMessage")
    resp = httpx.Response(status_code=500, request=req)
    mock_http = AsyncMock()
    mock_http.post.return_value = resp
    mock_http.__aenter__.return_value = mock_http
    mock_http.__aexit__.return_value = None

    with patch("src.workers.alert_dispatcher_worker.httpx.AsyncClient", return_value=mock_http):
        with pytest.raises(RuntimeError) as exc_info:
            await _dispatch_telegram({"bot_token": secret_token, "chat_id": "123"}, {"event_name": "TEST"})
    assert secret_token not in str(exc_info.value)
    assert "bot***" in str(exc_info.value)

    ch = MagicMock(spec=NotificationChannel)
    ch.id = uuid.uuid4()
    ch.name = "NOC-Telegram"
    ch.channel_type = AlertChannelTypeEnum.TELEGRAM_BOT
    ch.subscribed_events = ["ROUTER_OFFLINE"]

    with (
        caplog.at_level(logging.ERROR, logger="src.workers.alert_dispatcher_worker"),
        patch("src.workers.alert_dispatcher_worker._decrypt_config", return_value={"bot_token": secret_token}),
        patch(
            "src.workers.alert_dispatcher_worker._dispatch_telegram",
            side_effect=RuntimeError(f"boom https://api.telegram.org/bot{secret_token}/sendMessage"),
        ),
    ):
        await _dispatch_to_channel(uuid.uuid4(), ch, {"event_name": "ROUTER_OFFLINE"})
    assert secret_token not in caplog.text
    assert "bot***" in caplog.text

    # Reconexión Pub/Sub: primer cliente falla con ConnectionError, segundo procesa mensaje y cancela
    ps_fail = AsyncMock()
    ps_fail.psubscribe.side_effect = ConnectionError("redis down")
    ps_ok = AsyncMock()
    ps_ok.get_message.side_effect = [
        {"channel": b"rg:pubsub:alerts:11111111-1111-1111-1111-111111111111", "data": b'{"event_name": "OK"}'},
        asyncio.CancelledError(),
    ]
    redis_fail = MagicMock()
    redis_fail.pubsub.return_value = ps_fail
    redis_ok = MagicMock()
    redis_ok.pubsub.return_value = ps_ok

    with (
        patch("src.workers.alert_dispatcher_worker.get_redis_client", side_effect=[redis_fail, redis_ok]),
        patch("src.workers.alert_dispatcher_worker._process_alert_payload", AsyncMock()) as mock_proc,
        patch("src.workers.alert_dispatcher_worker.asyncio.sleep", AsyncMock()),
    ):
        await alert_dispatcher_worker_loop()
    mock_proc.assert_awaited_once()
    ps_ok.punsubscribe.assert_awaited_once()
