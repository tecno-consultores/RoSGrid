# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias de contrato para el Track w2-backend-workers-ws y Contrato 10 (Ola 2 / P1)."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import time
import uuid
from collections import OrderedDict
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import anyio
import httpx
import jwt
import pytest
from fastapi import WebSocketDisconnect

import src.api.v1.websockets as ws_api
import src.mikrotik.client as mt_client_mod
import src.services.telemetry_multiplexer as telem_mux
import src.workers.alert_dispatcher_worker as alert_worker
import src.workers.health_monitor_worker as health_worker
import src.workers.nightly_backup_worker as backup_worker
import src.workers.runner as runner_mod
import src.workers.session_lifecycle_worker as session_worker
import src.workers.subscriber_status_poller as sub_poller
import src.workers.syslog_collector as syslog_worker
from src.core.config import settings
from src.core.crypto import encrypt_aes_gcm
from src.db.session import _resolve_request_rls_state
from src.mikrotik.client import MikrotikAuthFailedError, MikrotikRestClient, MikrotikTimeoutError
from src.mikrotik.vault_client import create_client_from_vault
from src.models.core import SystemRoleEnum
from src.models.inventory import Router, RouterAdminStateEnum, RouterCredentialsVault, SSLTrustStatusEnum
from src.models.operations import AlertChannelTypeEnum, NotificationChannel, RouterBackup
from src.redis_layer.zero_metrics_monitor import (
    ALERT_ROUTER_UP,
    CPU_SEV_CRITICAL,
    STATUS_DEGRADED,
    STATUS_OFFLINE,
    STATUS_ONLINE,
    STATUS_SSL_MISMATCH,
    evaluate_router_monitoring_cycle,
    get_default_monitor_state,
    write_monitoring_state_pipeline,
)
from src.schemas.syslog import SyslogEvent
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


def _make_encrypted_router(
    *,
    api_base_url: str = "https://10.50.0.1:443",
    ros_version: str | None = "7.17",
    use_ssl: bool | None = None,
) -> Router:
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    router = Router(
        id=rid,
        tenant_id=tid,
        display_name="Edge-W2-01",
        api_base_url=api_base_url,
        api_port=443 if api_base_url.startswith("https") else 80,
        admin_state=RouterAdminStateEnum.PRODUCTION,
        ros_version=ros_version,
        ros_identity="Edge-W2-01",
        ssl_trust_status=SSLTrustStatusEnum.TRUSTED_PINNED,
        ssl_sha256_fingerprint="aa" * 32,
    )
    if use_ssl is not None:
        router.use_ssl = use_ssl  # type: ignore[attr-defined]
    aad = f"{tid}:{rid}".encode()
    ct, iv, tag = encrypt_aes_gcm(b"VaultSecret#2026", aad)
    router.vault = RouterCredentialsVault(
        router_id=rid,
        tenant_id=tid,
        api_username="rosgrid_api",
        current_password_ciphertext=ct,
        current_password_iv=iv,
        current_password_tag=tag,
    )
    return router


# ============================================================================
# 1. MikrotikRestClient TLS, LRU+TTL Pool & vault_client use_ssl
# ============================================================================


@pytest.mark.asyncio
async def test_rest_client_eliminates_triple_tls_handshake_and_evicts_lru_ttl() -> None:
    mt_client_mod._SHARED_CLIENT_POOL.clear()
    fake_fp = "ab" * 32
    seen_requests: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request.url.path)
        return httpx.Response(200, json={"name": "MikroTik"})

    mock_http = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    client = MikrotikRestClient("10.10.10.1", port=443, username="admin", password="pwd", use_ssl=True)

    with (
        patch("src.mikrotik.client.extract_peer_ssl_fingerprint", AsyncMock(return_value=fake_fp)) as mock_extract,
        patch("src.mikrotik.client.evaluate_ssl_fingerprint", return_value=(fake_fp, None, True)),
        patch.object(client, "_build_pooled_httpx_client", return_value=mock_http),
    ):
        await client.get("/system/identity")
        await client.get("/system/resource")
        await client.get("/system/health")
        assert mock_extract.await_count == 1
        assert len(seen_requests) == 3

    await mock_http.aclose()
    mt_client_mod._SHARED_CLIENT_POOL.clear()

    # Eviction LRU (max 256) y TTL con cierre limpio de clientes expulsados
    loop = asyncio.get_running_loop()
    evicted_candidates: list[httpx.AsyncClient] = []
    with patch.object(mt_client_mod, "_CLIENT_POOL_MAX_SIZE", 2):
        for idx in range(3):
            c_idx = httpx.AsyncClient()
            evicted_candidates.append(c_idx)
            cli = MikrotikRestClient(f"10.10.20.{idx + 1}", port=80, use_ssl=False)
            with patch.object(cli, "_build_pooled_httpx_client", return_value=c_idx):
                await cli._get_client_and_semaphore()
        assert len(mt_client_mod._SHARED_CLIENT_POOL) == 2
        assert evicted_candidates[0].is_closed is True
        assert evicted_candidates[1].is_closed is False
        assert evicted_candidates[2].is_closed is False

    # Expiración por TTL cierra el cliente vencido al adquirir
    first_key = next(iter(mt_client_mod._SHARED_CLIENT_POOL))
    mt_client_mod._SHARED_CLIENT_POOL[first_key].last_used_at = time.monotonic() - 999.0
    expired_http = mt_client_mod._SHARED_CLIENT_POOL[first_key].client
    assert mt_client_mod._SHARED_CLIENT_POOL[first_key].loop is loop
    fresh_http = httpx.AsyncClient()
    cli_fresh = MikrotikRestClient("10.10.30.1", port=80, use_ssl=False)
    with patch.object(cli_fresh, "_build_pooled_httpx_client", return_value=fresh_http):
        await cli_fresh._get_client_and_semaphore()
    assert expired_http.is_closed is True
    assert isinstance(mt_client_mod._SHARED_CLIENT_POOL, OrderedDict)
    await mt_client_mod.close_all_mikrotik_clients()
    mt_client_mod._SHARED_CLIENT_POOL.clear()


def test_vault_client_propagates_use_ssl() -> None:
    r_http = _make_encrypted_router(api_base_url="http://10.20.0.10:80")
    cli_http = create_client_from_vault(r_http, r_http.tenant_id)
    assert cli_http.use_ssl is False
    assert cli_http._get_base_url().startswith("http://")

    r_https = _make_encrypted_router(api_base_url="https://10.20.0.11:443")
    cli_https = create_client_from_vault(r_https, r_https.tenant_id)
    assert cli_https.use_ssl is True
    assert cli_https._get_base_url().startswith("https://")

    r_explicit = _make_encrypted_router(api_base_url="https://10.20.0.12:8080", use_ssl=False)
    cli_explicit = create_client_from_vault(r_explicit, r_explicit.tenant_id)
    assert cli_explicit.use_ssl is False


# ============================================================================
# 2. WebSockets STIG Idle Timeout, typ=="access", Keepalive Ping & Multiplexer
# ============================================================================


@pytest.mark.asyncio
async def test_websockets_access_typ_stig_idle_timeout_ping_and_cleanup(fake_redis: FakeAsyncRedis) -> None:
    tid = uuid.uuid4()
    sid = "ws-sess-1"
    uid = uuid.uuid4()

    # 1. Rechaza token refresh o sin typ=="access"
    ws = MagicMock()
    ws.close = AsyncMock()
    refresh_tok = jwt.encode(
        {"tid": str(tid), "sid": sid, "sub": str(uid), "rol": SystemRoleEnum.TENANT_ADMIN.value, "typ": "refresh"},
        settings.ROSGRID_JWT_SECRET_KEY,
        algorithm="HS256",
    )
    ws.cookies = {"__Host-rg_at": refresh_tok}
    with pytest.raises(WebSocketDisconnect) as exc_typ:
        await ws_api._extract_ws_claims(ws)
    assert exc_typ.value.code == 4401

    # 2. Sesión expirada por idle timeout STIG rechazada al conectar sin renovar actividad
    access_tok = jwt.encode(
        {"tid": str(tid), "sid": sid, "sub": str(uid), "rol": SystemRoleEnum.TENANT_ADMIN.value, "typ": "access"},
        settings.ROSGRID_JWT_SECRET_KEY,
        algorithm="HS256",
    )
    ws.cookies = {"__Host-rg_at": access_tok}
    stale_iso = (datetime.now(UTC) - timedelta(seconds=700)).strftime("%Y-%m-%dT%H:%M:%SZ")
    await fake_redis.hset(
        f"rg:{tid}:sess:{sid}",
        mapping={
            "session_id": sid,
            "user_id": str(uid),
            "role": SystemRoleEnum.TENANT_ADMIN.value,
            "last_activity_at": stale_iso,
            "idle_timeout_seconds": "600",
        },
    )
    with pytest.raises(WebSocketDisconnect) as exc_idle:
        await ws_api._extract_ws_claims(ws)
    assert exc_idle.value.code == 4401

    # 3. Sesión vigente NO renueva last_activity_at al conectar ni en _poll_ws_iteration, y renueva ws_subs TTL
    fresh_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    await fake_redis.hset(
        f"rg:{tid}:sess:{sid}",
        mapping={
            "session_id": sid,
            "user_id": str(uid),
            "role": SystemRoleEnum.TENANT_ADMIN.value,
            "last_activity_at": fresh_iso,
            "idle_timeout_seconds": "600",
        },
    )
    claims = await ws_api._extract_ws_claims(ws)
    assert claims["typ"] == "access"
    sess_after_conn = await fake_redis.hgetall(f"rg:{tid}:sess:{sid}")
    assert sess_after_conn["last_activity_at"] == fresh_iso

    rid = uuid.uuid4()
    subs_key = f"rg:{tid}:ws_subs:{rid}"
    await fake_redis.sadd(subs_key, "conn-1")
    await fake_redis.expire(subs_key, 10)
    alive_ok = await ws_api._poll_ws_iteration(
        ws, fake_redis, tid, sid, tick=25, role=SystemRoleEnum.TENANT_ADMIN.value, subs_key=subs_key
    )
    assert alive_ok is True
    assert fake_redis.expirations[subs_key] > time.monotonic() + 3000

    # Expira en loop -> cierra 4401
    await fake_redis.hset(f"rg:{tid}:sess:{sid}", "last_activity_at", stale_iso)
    alive_expired = await ws_api._poll_ws_iteration(
        ws, fake_redis, tid, sid, tick=25, role=SystemRoleEnum.TENANT_ADMIN.value, subs_key=subs_key
    )
    assert alive_expired is False

    # 4. Ping keepalive cada 30s en /ws/v1/tenant/events y Contrato 10 SESSION_KILLED
    ws_ping = MagicMock()
    ws_ping.send_text = AsyncMock()
    ok_ping, new_ts = await ws_api._maybe_send_ws_ping(ws_ping, time.monotonic() - 31.0)
    assert ok_ping is True and new_ts > 0
    ping_payload = json.loads(ws_ping.send_text.await_args.args[0])
    assert ping_payload["type"] == "PING"

    is_kill, is_target = ws_api._classify_session_kill_event(
        {"type": "SESSION_KILLED", "payload": {"target_session_id": sid}}, sid, str(uid)
    )
    assert (is_kill, is_target) == (True, True)

    # 5. Limpieza resiliente de conn_id aunque hdel falle
    broken_redis = AsyncMock()
    broken_redis.srem = AsyncMock()
    broken_redis.hdel = AsyncMock(side_effect=RuntimeError("hdel err"))
    broken_redis.scard = AsyncMock(return_value=0)
    with patch("src.api.v1.websockets.cancel_poller_task") as mock_cancel:
        await ws_api._cleanup_telemetry_subscription(broken_redis, subs_key, "sess_k", "conn-1", tid, rid)
        broken_redis.srem.assert_awaited_once_with(subs_key, "conn-1")
        mock_cancel.assert_called_once_with(tid, rid)


@pytest.mark.asyncio
async def test_router_live_telemetry_ws_cleans_up_before_4401_and_under_cancel_scope() -> None:
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    uid = uuid.uuid4()
    sid = "ws-kill-shield-sess"
    subs_key = f"rg:{tid}:ws_subs:{rid}"
    sess_key = f"rg:{tid}:sess:{sid}"
    claims = {"tid": str(tid), "sid": sid, "sub": str(uid), "rol": SystemRoleEnum.TENANT_ADMIN.value}

    # 1. Ante SESSION_KILLED limpia KeyDB, poller y pubsub ANTES de enviar ws.close(code=4401)
    order: list[str] = []

    class _FakePubSubKill:
        def __init__(self) -> None:
            self._delivered = False

        async def subscribe(self, *_channels: str) -> None:
            return None

        async def get_message(self, **_kwargs: Any) -> dict[str, Any] | None:
            if not self._delivered:
                self._delivered = True
                return {
                    "channel": f"rg:pubsub:events:{tid}",
                    "data": json.dumps({"type": "SESSION_KILLED", "payload": {"target_session_id": sid}}),
                }
            return None

        async def unsubscribe(self, *_channels: str) -> None:
            order.append("unsubscribe")

        async def aclose(self) -> None:
            order.append("aclose")

    class _FakeRedisKill:
        def __init__(self) -> None:
            self.pubsub_obj = _FakePubSubKill()

        async def hset(self, *_args: Any, **_kwargs: Any) -> int:
            return 1

        async def sadd(self, *_args: Any, **_kwargs: Any) -> int:
            return 1

        async def expire(self, *_args: Any, **_kwargs: Any) -> bool:
            return True

        async def srem(self, key: str, conn_id: str) -> int:
            order.append(f"srem:{key}:{bool(conn_id)}")
            return 1

        async def hdel(self, key: str, field: str) -> int:
            order.append(f"hdel:{key}:{field}")
            return 1

        async def scard(self, _key: str) -> int:
            return 0

        def pubsub(self) -> _FakePubSubKill:
            return self.pubsub_obj

    ws_kill = AsyncMock()

    async def _close_kill(*, code: int, reason: str) -> None:
        order.append(f"ws.close:{code}:{reason}")

    ws_kill.close = AsyncMock(side_effect=_close_kill)
    redis_kill = _FakeRedisKill()

    with (
        patch("src.api.v1.websockets._verify_ws_origin", AsyncMock()),
        patch("src.api.v1.websockets._extract_ws_claims", AsyncMock(return_value=claims)),
        patch("src.api.v1.websockets._verify_ws_router_permission", AsyncMock()),
        patch("src.api.v1.websockets.get_redis_client", return_value=redis_kill),
        patch("src.api.v1.websockets.ensure_poller_active"),
        patch(
            "src.api.v1.websockets.cancel_poller_task",
            side_effect=lambda t, r: order.append(f"cancel_poller:{t}:{r}"),
        ),
    ):
        await ws_api.router_live_telemetry_ws(ws_kill, rid)

    ws_kill.close.assert_awaited_once_with(code=4401, reason="Sesión revocada por Kill-Switch")
    srem_idx = next(i for i, item in enumerate(order) if item.startswith(f"srem:{subs_key}:True"))
    hdel_idx = order.index(f"hdel:{sess_key}:current_router_id")
    poller_idx = order.index(f"cancel_poller:{tid}:{rid}")
    aclose_idx = order.index("aclose")
    close_idx = next(i for i, item in enumerate(order) if item.startswith("ws.close:4401:"))
    assert srem_idx < hdel_idx < poller_idx < aclose_idx < close_idx

    # 2. Cancelación externa de anyio.CancelScope no interrumpe srem/hdel/cancel_poller_task ni pubsub
    shielded_done: list[str] = []
    outer_scope = anyio.CancelScope()

    class _FakePubSubCancel:
        async def subscribe(self, *_channels: str) -> None:
            return None

        async def get_message(self, **_kwargs: Any) -> None:
            outer_scope.cancel()
            await asyncio.sleep(0)
            return None

        async def unsubscribe(self, *_channels: str) -> None:
            await asyncio.sleep(0)
            shielded_done.append("unsubscribe")

        async def aclose(self) -> None:
            await asyncio.sleep(0)
            shielded_done.append("aclose")

    class _FakeRedisCancel:
        async def hset(self, *_args: Any, **_kwargs: Any) -> int:
            return 1

        async def sadd(self, *_args: Any, **_kwargs: Any) -> int:
            return 1

        async def expire(self, *_args: Any, **_kwargs: Any) -> bool:
            return True

        async def srem(self, key: str, _conn_id: str) -> int:
            await asyncio.sleep(0)
            shielded_done.append(f"srem:{key}")
            return 1

        async def hdel(self, key: str, field: str) -> int:
            await asyncio.sleep(0)
            shielded_done.append(f"hdel:{key}:{field}")
            return 1

        async def scard(self, _key: str) -> int:
            await asyncio.sleep(0)
            return 0

        def pubsub(self) -> _FakePubSubCancel:
            return _FakePubSubCancel()

    ws_cancel = AsyncMock()
    with (
        patch("src.api.v1.websockets._verify_ws_origin", AsyncMock()),
        patch("src.api.v1.websockets._extract_ws_claims", AsyncMock(return_value=claims)),
        patch("src.api.v1.websockets._verify_ws_router_permission", AsyncMock()),
        patch("src.api.v1.websockets.get_redis_client", return_value=_FakeRedisCancel()),
        patch("src.api.v1.websockets.ensure_poller_active"),
        patch(
            "src.api.v1.websockets.cancel_poller_task",
            side_effect=lambda t, r: shielded_done.append(f"cancel_poller:{t}:{r}"),
        ),
    ):
        with outer_scope:
            await ws_api.router_live_telemetry_ws(ws_cancel, rid)

    assert outer_scope.cancelled_caught is True
    assert f"srem:{subs_key}" in shielded_done
    assert f"hdel:{sess_key}:current_router_id" in shielded_done
    assert f"cancel_poller:{tid}:{rid}" in shielded_done
    assert "unsubscribe" in shielded_done
    assert "aclose" in shielded_done
    ws_cancel.close.assert_not_awaited()


@pytest.mark.asyncio
async def test_telemetry_multiplexer_error_frame_and_401_credential_reload() -> None:
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    channel = f"rg:pubsub:telemetry:{tid}:{rid}"

    # Frame sin total-memory no fabrica 100.0
    empty_frame = telem_mux._build_telemetry_frame(rid, {"cpu-load": 5}, {}, [])
    assert empty_frame["system"]["memory_used_pct"] == 0

    # 1. Ante error de sondeo emite frame {"status": "ERROR", "error": ...}
    fake_redis = AsyncMock()
    fake_redis.scard.side_effect = [1, 0]
    err_client = AsyncMock()
    err_client.get.side_effect = MikrotikTimeoutError("Timeout sondeo")
    err_client.close = AsyncMock()

    with (
        patch("src.services.telemetry_multiplexer.get_redis_client", return_value=fake_redis),
        patch("src.services.telemetry_multiplexer._resolve_router_client", AsyncMock(return_value=err_client)),
        patch("asyncio.sleep", AsyncMock()),
    ):
        await telem_mux._poll_loop(tid, rid)

    published_err = json.loads(fake_redis.publish.await_args.args[1])
    assert published_err["status"] == "ERROR"
    assert "Timeout" in published_err["error"]
    assert "memory_used_pct" not in published_err
    assert fake_redis.publish.await_args.args[0] == channel

    # 2. Ante 401 tras rotación Vault recarga credenciales y emite TELEMETRY_TICK válido
    fake_redis_401 = AsyncMock()
    fake_redis_401.scard.side_effect = [1, 0]
    stale_client = AsyncMock()
    stale_client.get.side_effect = MikrotikAuthFailedError("401 stale")
    stale_client.close = AsyncMock()

    fresh_client = AsyncMock()
    fresh_client.get.side_effect = [
        {"cpu-load": 18, "total-memory": 1000, "free-memory": 750, "uptime": "1h"},
        {"temperature": "41"},
        [],
    ]
    fresh_client.close = AsyncMock()

    with (
        patch("src.services.telemetry_multiplexer.get_redis_client", return_value=fake_redis_401),
        patch(
            "src.services.telemetry_multiplexer._resolve_router_client",
            AsyncMock(side_effect=[stale_client, fresh_client]),
        ),
        patch("asyncio.sleep", AsyncMock()),
    ):
        await telem_mux._poll_loop(tid, rid)

    stale_client.close.assert_awaited_once()
    fresh_client.close.assert_awaited_once()
    published_ok = json.loads(fake_redis_401.publish.await_args.args[1])
    assert published_ok["type"] == "TELEMETRY_TICK"
    assert published_ok["system"]["cpu_load_pct"] == 18
    assert published_ok["system"]["memory_used_pct"] == 25


# ============================================================================
# 3. zero_metrics_monitor: OFFLINE -> DEGRADED/CRITICAL + Fallback TTL
# ============================================================================


@pytest.mark.asyncio
async def test_zero_metrics_offline_recovery_with_high_cpu_and_fallback_ttl(fake_redis: FakeAsyncRedis) -> None:
    # Caso A: Regresa desde OFFLINE con CPU alta pero ciclos < umbral -> ONLINE + ALERT_ROUTER_UP (no queda OFFLINE)
    st_low_cycles = get_default_monitor_state(1000)
    st_low_cycles["operational_status"] = STATUS_OFFLINE
    st_low_cycles["consecutive_failures"] = "4"
    st_low_cycles["consecutive_high_cpu"] = "0"

    status_a, alert_a, next_a = evaluate_router_monitoring_cycle(
        st_low_cycles,
        is_reachable=True,
        cpu_load_pct=96,
        warning_cpu_pct=75,
        critical_cpu_pct=90,
        required_high_cpu_cycles=3,
        custom_epoch=1050,
    )
    assert status_a == STATUS_ONLINE
    assert alert_a == ALERT_ROUTER_UP
    assert next_a["cpu_severity"] == CPU_SEV_CRITICAL
    assert next_a["consecutive_high_cpu"] == "1"

    # Caso B: Regresa desde OFFLINE con CPU alta y ciclos >= umbral -> DEGRADED_HIGH_LOAD + ALERT_ROUTER_UP
    st_high_cycles = get_default_monitor_state(1000)
    st_high_cycles["operational_status"] = STATUS_OFFLINE
    st_high_cycles["consecutive_failures"] = "3"
    st_high_cycles["consecutive_high_cpu"] = "3"

    status_b, alert_b, next_b = evaluate_router_monitoring_cycle(
        st_high_cycles,
        is_reachable=True,
        cpu_load_pct=97,
        warning_cpu_pct=75,
        critical_cpu_pct=90,
        required_high_cpu_cycles=4,
        custom_epoch=1060,
    )
    assert status_b == STATUS_DEGRADED
    assert alert_b == ALERT_ROUTER_UP
    assert next_b["cpu_severity"] == CPU_SEV_CRITICAL

    # Caso C: SSL_MISMATCH recuperado con CPU alta -> sale de SSL_MISMATCH a ONLINE
    st_ssl = get_default_monitor_state(1000)
    st_ssl["operational_status"] = STATUS_SSL_MISMATCH
    status_c, _, _ = evaluate_router_monitoring_cycle(
        st_ssl, is_reachable=True, is_ssl_mismatch=False, cpu_load_pct=95, required_high_cpu_cycles=4, custom_epoch=1070
    )
    assert status_c == STATUS_ONLINE

    # Fallback sin pipeline fija TTL coherente en mon_state (86400s) y router:state (<=300s)
    no_pipe_redis = FakeAsyncRedis()
    no_pipe_redis.pipeline = MagicMock(return_value=None)  # type: ignore[method-assign]
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    await write_monitoring_state_pipeline(
        no_pipe_redis,
        tid,
        rid,
        {"operational_status": STATUS_ONLINE},
        ttl_seconds=3600,
        router_telemetry_state={"cpu_percent": "22.0"},
    )
    assert 3500 < await no_pipe_redis.ttl(f"rg:{tid}:mon_state:{rid}") <= 3600
    assert 0 < await no_pipe_redis.ttl(f"rg:{tid}:router:{rid}:state") <= 300


# ============================================================================
# 4. Workers: runner, alert_dispatcher, health_monitor, syslog, backup, poller, session_lifecycle
# ============================================================================


@pytest.mark.asyncio
async def test_runner_resets_failures_after_300s_healthy_run() -> None:
    stop_event = asyncio.Event()
    calls = 0

    async def _worker_factory() -> None:
        nonlocal calls
        calls += 1
        if calls <= 4:
            raise RuntimeError("transient fault after healthy run")
        stop_event.set()

    # Simulamos ejecución >= 300s entre arranque y fallo -> failures se reinicia a 0 cada vez
    mono_values = iter([0.0, 305.0, 400.0, 710.0, 800.0, 1110.0, 1200.0, 1510.0, 1600.0, 1601.0])
    with (
        patch("src.workers.runner.time.monotonic", side_effect=lambda: next(mono_values)),
        patch("src.workers.runner._wait_backoff_or_stop", AsyncMock(return_value=False)),
    ):
        await runner_mod._supervise_mandatory_worker("HealthyResetWorker", _worker_factory, stop_event)
    assert calls == 5


@pytest.mark.asyncio
async def test_alert_dispatcher_decrypt_isolation_cidr_tenant_flag_and_contrato10(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tid = uuid.uuid4()
    rid = uuid.uuid4()

    # Canal 1 corrupto no impide despacho del Canal 2
    bad_ch = NotificationChannel(
        id=uuid.uuid4(),
        tenant_id=tid,
        name="CorruptChannel",
        channel_type=AlertChannelTypeEnum.GENERIC_WEBHOOK,
        is_enabled=True,
        config_ciphertext=b"corrupt",
        config_iv=b"badiv1234567",
        config_tag=b"badtag1234567890",
        subscribed_events=["ROUTER_DOWN"],
    )
    good_ch_id = uuid.uuid4()
    wh_conf = {"webhook_url": "http://172.20.0.50:8095/hook", "secret": "s3cr3t"}
    ct, iv, tag = encrypt_aes_gcm(json.dumps(wh_conf).encode("utf-8"), f"{tid}:{good_ch_id}".encode())
    good_ch = NotificationChannel(
        id=good_ch_id,
        tenant_id=tid,
        name="ValidWebhook",
        channel_type=AlertChannelTypeEnum.GENERIC_WEBHOOK,
        is_enabled=True,
        config_ciphertext=ct,
        config_iv=iv,
        config_tag=tag,
        subscribed_events=["ROUTER_DOWN"],
    )

    monkeypatch.setattr(settings, "ROSGRID_OUTBOUND_ALLOWED_CIDRS", "172.20.0.0/16")
    assert alert_worker.is_safe_webhook_url("http://172.20.0.50:8095/hook") is True

    captured_sql: list[str] = []

    class _CapturingSession:
        async def __aenter__(self) -> "_CapturingSession":
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

        async def execute(self, stmt: Any) -> _FakeExecuteResult:
            captured_sql.append(str(stmt))
            return _FakeExecuteResult([bad_ch, good_ch])

    envelope = {
        "type": "ROUTER_DOWN",
        "tenant_id": str(tid),
        "router_id": str(rid),
        "payload": {"router_display_name": "Edge-01", "operational_status": "OFFLINE"},
        "timestamp": "2026-11-28T20:00:00Z",
    }
    mock_post = AsyncMock(return_value=MagicMock(status_code=200))
    mock_http_ctx = AsyncMock()
    mock_http_ctx.__aenter__.return_value = mock_http_ctx
    mock_http_ctx.__aexit__.return_value = None
    mock_http_ctx.post = mock_post

    with (
        patch("src.workers.alert_dispatcher_worker.async_session_maker", return_value=_CapturingSession()),
        patch("src.workers.alert_dispatcher_worker.httpx.AsyncClient", return_value=mock_http_ctx),
    ):
        await alert_worker._process_alert_payload(str(tid), json.dumps(envelope))

    assert "outbound_webhooks_enabled" in captured_sql[0]
    assert "tenants.status" in captured_sql[0]
    mock_post.assert_awaited_once()
    sent_body = json.loads(mock_post.await_args.kwargs["content"].decode("utf-8"))
    assert sent_body["type"] == "ROUTER_DOWN"
    assert sent_body["tenant_id"] == str(tid)
    assert sent_body["router_id"] == str(rid)
    assert sent_body["payload"]["router_display_name"] == "Edge-01"
    assert sent_body["timestamp"] == "2026-11-28T20:00:00Z"


@pytest.mark.asyncio
async def test_health_monitor_active_tenant_batch_commit_and_24h_discovery() -> None:
    r1 = _make_encrypted_router()
    r2 = _make_encrypted_router(api_base_url="https://10.50.0.2:443")
    r2.tenant_id = r1.tenant_id
    r1.last_discovery_sync_at = datetime.now(UTC) - timedelta(hours=25)
    r2.last_discovery_sync_at = datetime.now(UTC) - timedelta(hours=1)

    # 1. _sync_ssl_and_discovery re-sincroniza tras >=24h y omite si <24h
    cli_mock = AsyncMock()
    with patch("src.workers.health_monitor_worker.discover_hardware", AsyncMock()) as mock_disc:
        await health_worker._sync_ssl_and_discovery(cli_mock, r1)
        assert mock_disc.await_count == 1
        await health_worker._sync_ssl_and_discovery(cli_mock, r2)
        assert mock_disc.await_count == 1

    # 2. run_health_monitor_cycle filtra Tenant.status == ACTIVE y agrupa commits en lote
    executed_sql: list[str] = []
    commit_count = 0

    class _BatchSession:
        def __init__(self, idx: int) -> None:
            self.idx = idx

        async def __aenter__(self) -> "_BatchSession":
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

        async def execute(self, stmt: Any) -> _FakeExecuteResult:
            executed_sql.append(str(stmt))
            if self.idx == 0:
                return _FakeExecuteResult([r1, r2])
            return _FakeExecuteResult([r1, r2])

        async def commit(self) -> None:
            nonlocal commit_count
            commit_count += 1

    sessions_created = 0

    def _sess_factory() -> _BatchSession:
        nonlocal sessions_created
        s = _BatchSession(sessions_created)
        sessions_created += 1
        return s

    async def _mut_eval(_s: Any, _redis: Any, r_arg: Router, **_kw: Any) -> None:
        r_arg.is_reachable = not r_arg.is_reachable

    with (
        patch("src.workers.health_monitor_worker.get_redis_client", return_value=FakeAsyncRedis()),
        patch("src.workers.health_monitor_worker.async_session_maker", side_effect=_sess_factory),
        patch("src.workers.health_monitor_worker.purge_expired_maintenance_windows", AsyncMock()),
        patch("src.workers.health_monitor_worker._evaluate_single_router", side_effect=_mut_eval),
    ):
        await health_worker.run_health_monitor_cycle()

    assert "tenants.status" in executed_sql[0]
    assert sessions_created == 3
    assert commit_count == 2


@pytest.mark.asyncio
async def test_syslog_collector_nat_whitelist_real_name_and_stats_isolation(
    fake_redis: FakeAsyncRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    t1, r1 = uuid.uuid4(), uuid.uuid4()
    t2, r2 = uuid.uuid4(), uuid.uuid4()

    # En producción: 172.18.0.5 no autorizado si no está en whitelist NAT del tenant; sí autorizado si está en whitelist
    monkeypatch.setattr(settings, "ROSGRID_ENV", "production")
    proto = syslog_worker.SyslogUdpProtocol(
        ip_router_map={"10.10.0.1": (t1, r1)},
        name_router_map={"edge-t1": (t1, r1), "edge-t2": (t2, r2)},
        router_name_map={r1: "Edge-Tenant-1", r2: "Edge-Tenant-2"},
        tenant_nat_whitelist={t1: (ipaddress.ip_network("203.0.113.0/24"),)},
    )
    assert proto._resolve_target("172.18.0.5", "host=edge-t1 link down") is None
    assert proto._resolve_target("198.51.100.9", "host=edge-t1 link down") is None
    assert proto._resolve_target("203.0.113.42", "host=edge-t2 link down") is None
    assert proto._resolve_target("203.0.113.42", "host=edge-t1 link down") == (t1, r1)

    # Nombre real en alertas críticas + hash syslog_stats separado de state
    published: list[tuple[str, str]] = []
    orig_pipeline = fake_redis.pipeline

    class _PubPipe:
        def __init__(self) -> None:
            self._base = orig_pipeline()

        def __getattr__(self, name: str) -> Any:
            if name == "_base":
                raise AttributeError(name)
            return getattr(self._base, name)

        def publish(self, ch: str, msg: str) -> "_PubPipe":
            published.append((ch, msg))
            self._base.publish(ch, msg)
            return self

        async def execute(self) -> list[Any]:
            return await self._base.execute()

    monkeypatch.setattr(fake_redis, "pipeline", lambda: _PubPipe())
    ev = SyslogEvent(
        timestamp=datetime.now(UTC),
        facility="daemon",
        severity="critical",
        topics="system,critical",
        message="login failure",
        is_critical=True,
        raw="<130>Edge-Tenant-1 system,error,critical login failure",
    )
    await syslog_worker.push_event_to_ringbuffer(t1, r1, ev, router_display_name="Edge-Tenant-1")
    assert len(published) == 1
    alert_json = json.loads(published[0][1])
    assert alert_json["type"] == "SYSLOG_CRITICAL_EVENT"
    assert alert_json["router_display_name"] == "Edge-Tenant-1"
    assert await fake_redis.hget(f"rg:{t1}:router:{r1}:syslog_stats", "syslog_critical_events_total") == "1"
    assert await fake_redis.hgetall(f"rg:{t1}:router:{r1}:state") == {}


@pytest.mark.asyncio
async def test_nightly_backup_no_n_plus_1_diff_stats_and_startup_delay() -> None:
    r1 = _make_encrypted_router(ros_version=None)
    r2_id = uuid.uuid4()
    now_utc = datetime.now(UTC)

    # 1. _purge_expired_backups ejecuta solo 2 queries para múltiples routers
    b1_latest = RouterBackup(id=uuid.uuid4(), router_id=r1.id, created_at=now_utc - timedelta(days=31))
    b1_old = RouterBackup(id=uuid.uuid4(), router_id=r1.id, created_at=now_utc - timedelta(days=40))
    b2_old = RouterBackup(id=uuid.uuid4(), router_id=r2_id, created_at=now_utc - timedelta(days=35))

    purge_sess = AsyncMock()
    purge_sess.execute.side_effect = [
        _FakeExecuteResult([b1_latest, b1_old, b2_old]),
        _FakeExecuteResult(rows=[(r1.id, b1_latest.id), (r2_id, uuid.uuid4())]),
    ]
    purged = await backup_worker._purge_expired_backups(purge_sess)
    assert purged == 2
    assert purge_sess.execute.await_count == 2

    # 2. _backup_single_router calcula diff_lines_added/removed y usa "unknown" cuando ros_version es None
    aad = f"{r1.tenant_id}:{r1.id}".encode()
    old_ct, old_iv, old_tag = encrypt_aes_gcm(b"/ip address\nadd address=10.0.0.1/24\n", aad)
    prev_bk = RouterBackup(
        id=uuid.uuid4(),
        tenant_id=r1.tenant_id,
        router_id=r1.id,
        rsc_sha256_hash="0" * 64,
        rsc_ciphertext=old_ct,
        rsc_iv=old_iv,
        rsc_tag=old_tag,
    )
    bk_sess = AsyncMock()
    bk_sess.add = MagicMock()
    bk_sess.execute.return_value = _FakeExecuteResult([prev_bk])
    cli = AsyncMock()
    cli.close = AsyncMock()

    with (
        patch("src.workers.nightly_backup_worker._create_client_from_vault", return_value=cli),
        patch(
            "src.workers.nightly_backup_worker.export_router_rsc",
            AsyncMock(return_value="/ip address\nadd address=10.0.0.2/24\nadd address=10.0.0.3/24\n"),
        ),
    ):
        await backup_worker._backup_single_router(bk_sess, r1)

    added_bk: RouterBackup = bk_sess.add.call_args.args[0]
    assert added_bk.ros_version_at_backup == "unknown"
    assert added_bk.diff_lines_added == 2
    assert added_bk.diff_lines_removed == 1

    # 3. No ejecuta descarga masiva al segundo 0 de arranque
    delay = backup_worker._compute_initial_backup_delay_seconds(datetime(2026, 11, 28, 2, 0, 0, tzinfo=UTC))
    assert delay >= 86400.0


@pytest.mark.asyncio
async def test_subscriber_poller_parallel_tenants_and_removes_legacy_cb_key(
    fake_redis: FakeAsyncRedis,
) -> None:
    tid = uuid.uuid4()
    rid = uuid.uuid4()

    # No lee clave huérfana diag:circuit:router
    await fake_redis.set(f"rg:{tid}:diag:circuit:router:{rid}", "OPEN")
    assert await sub_poller._is_router_cb_open(fake_redis, tid, rid) is False
    await fake_redis.set(f"rg:{tid}:diag:cb:{rid}", "OPEN")
    assert await sub_poller._is_router_cb_open(fake_redis, tid, rid) is True

    # Contrato 10 en DEVICE_STATUS_CHANGED
    pub_redis = AsyncMock()
    dev = SimpleNamespace(id=uuid.uuid4(), endpoint_identifier="ont-1", last_seen_at=None)
    await sub_poller._publish_device_status_change(
        pub_redis,
        tid,
        rid,
        dev,
        "ONLINE",
        datetime.now(UTC),  # type: ignore[arg-type]
    )
    ev_json = json.loads(pub_redis.publish.await_args.args[1])
    assert ev_json["type"] == "DEVICE_STATUS_CHANGED"
    assert ev_json["tenant_id"] == str(tid)
    assert ev_json["router_id"] == str(rid)
    assert ev_json["payload"]["status"] == "ONLINE"
    assert "timestamp" in ev_json

    # Paralelismo entre tenants con Semaphore acotado
    t1 = SimpleNamespace(id=uuid.uuid4(), name="T1", isp_module_enabled=True)
    t2 = SimpleNamespace(id=uuid.uuid4(), name="T2", isp_module_enabled=False)
    active_count = 0
    max_seen = 0

    async def _slow_tenant_poll(_tid: uuid.UUID, _isp: bool) -> None:
        nonlocal active_count, max_seen
        active_count += 1
        max_seen = max(max_seen, active_count)
        await asyncio.sleep(0.01)
        active_count -= 1

    mock_sess = AsyncMock()
    mock_sess.__aenter__.return_value = mock_sess
    mock_sess.__aexit__.return_value = None
    mock_sess.execute.return_value = _FakeExecuteResult([t1, t2])
    with (
        patch("src.workers.subscriber_status_poller.async_session_maker", return_value=mock_sess),
        patch("src.workers.subscriber_status_poller.set_tenant_context", AsyncMock()),
        patch("src.workers.subscriber_status_poller.poll_tenant_subscribers_cycle", side_effect=_slow_tenant_poll),
    ):
        await sub_poller._run_single_poller_cycle()
    assert max_seen == 2


@pytest.mark.asyncio
async def test_session_lifecycle_worker_prunes_empty_tenants(fake_redis: FakeAsyncRedis) -> None:
    t_empty = str(uuid.uuid4())
    t_active = str(uuid.uuid4())
    await fake_redis.sadd("rg:closing_tenants_set", t_empty, t_active)
    await fake_redis.zadd(f"rg:{t_active}:closing_sessions_zset", {"s-still-closing": float(time.time() + 30)})

    with patch("src.workers.session_lifecycle_worker.sweep_expired_closing_sessions", AsyncMock(return_value=[])):
        await session_worker.sweep_all_tenants_closing_sessions()

    remaining = await fake_redis.smembers("rg:closing_tenants_set")
    assert t_empty not in remaining
    assert t_active in remaining


# ============================================================================
# 5. db/session.py: preservar app.is_superadmin_global cuando tid es None/vacío
# ============================================================================


def test_db_session_preserves_superadmin_when_tid_is_none_or_empty() -> None:
    """REQ-008: _resolve_request_rls_state lee solo request.state ya autenticado y nunca decodifica JWT crudos."""
    # 1. Request con request.state ya verificado como SUPERADMIN_GLOBAL y tid=None -> preserva is_superadmin=True
    req_sa_state = SimpleNamespace(
        state=SimpleNamespace(tenant_id=None, is_superadmin_global=True),
        cookies={},
        headers={},
    )
    tid_sa, is_sa = _resolve_request_rls_state(req_sa_state)  # type: ignore[arg-type]
    assert tid_sa is None
    assert is_sa is True

    # 2. JWT crudo SUPERADMIN_GLOBAL en cookie/Authorization SIN request.state verificado -> NO eleva RLS
    sa_tok_none = jwt.encode(
        {"sub": str(uuid.uuid4()), "rol": "SUPERADMIN_GLOBAL", "tid": None},
        settings.ROSGRID_JWT_SECRET_KEY,
        algorithm="HS256",
    )
    req1 = SimpleNamespace(
        state=SimpleNamespace(),
        cookies={"__Host-rg_at": sa_tok_none},
        headers={},
    )
    tid1, is_sa1 = _resolve_request_rls_state(req1)  # type: ignore[arg-type]
    assert tid1 is None
    assert is_sa1 is False
    assert getattr(req1.state, "is_superadmin_global", False) is False

    op_tok = jwt.encode(
        {"sub": str(uuid.uuid4()), "rol": "SUPPORT_L2", "tid": None},
        settings.ROSGRID_JWT_SECRET_KEY,
        algorithm="HS256",
    )
    req3 = SimpleNamespace(
        state=SimpleNamespace(),
        cookies={"rg_at": op_tok},
        headers={},
    )
    tid3, is_sa3 = _resolve_request_rls_state(req3)  # type: ignore[arg-type]
    assert tid3 is None
    assert is_sa3 is False
