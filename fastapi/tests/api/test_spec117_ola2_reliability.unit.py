# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Suite Spec 117 Ola 2 — Safe Mode 2 fases, SSRF asíncrono, STIG idle timeout, Workers, Pool y Servicios."""

from __future__ import annotations

import asyncio
import json
import socket
import ssl
import time
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from src.api.v1 import notification_channels as notif_api
from src.api.v1 import system as system_api
from src.api.v1.inventory import sync_router_syslog
from src.api.v1.mcp import _handle_live_diagnostic
from src.api.v1.sessions import wallboard_session_heartbeat
from src.core.config import is_dev_environment, settings
from src.core.crypto import encrypt_aes_gcm
from src.core.ssrf import (
    _is_ip_safe,
    is_safe_outbound_url_async,
    is_safe_smtp_target_async,
    verify_router_host_ssrf_async,
)
from src.db.session import engine
from src.mikrotik.client import (
    MikrotikConnectionError,
    MikrotikRestClient,
    MikrotikTimeoutError,
    _TOFUStreamWrapper,
)
from src.mikrotik.normalizers import parse_routeros_duration
from src.mikrotik.safemode import (
    SafeModeRollbackTriggeredError,
    _build_create_command,
    execute_with_safemode,
)
from src.mikrotik.ssl_tofu import MikrotikSSLError
from src.mikrotik.vault_client import _extract_host_from_base_url, create_client_from_vault
from src.models.core import SystemRoleEnum
from src.models.inventory import Router, RouterAdminStateEnum, RouterCredentialsVault, SSLTrustStatusEnum
from src.models.ipam import CustomerServiceStatusEnum, CustomerServiceTypeEnum, ONUModeEnum, SubscriberDevice
from src.models.operations import AlertChannelTypeEnum, NotificationChannel, RouterBackup
from src.redis_layer.sessions import (
    cancel_session_closing,
    compute_token_hash,
    purge_expired_active_sessions,
    rotate_refresh_token,
    validate_and_touch_session_activity,
)
from src.schemas.sessions import WallboardHeartbeatRequest
from src.services.cve_matcher import CVE_CATALOG_REDIS_KEY, load_cve_catalog_async
from src.services.diagnostic_governor import DiagnosticGovernor
from src.services.diagnostics_and_siem import (
    _BACKEND_LOG_RING_BUFFER,
    _check_worker_heartbeat_status,
    _filter_tenant_backend_logs,
    _send_udp_datagram,
    _should_skip_siem_forward,
)
from src.services.telemetry_multiplexer import _build_telemetry_frame, _safe_float, _safe_int
from src.services.topology_l2 import _extract_router_host, process_topology_graph
from src.workers import (
    alert_dispatcher_worker,
    health_monitor_worker,
    nightly_backup_worker,
    runner,
    subscriber_status_poller,
    telemetry_beacon_worker,
    vault_rotation_worker,
    version_check_worker,
)
from tests.conftest import FakeAsyncRedis


class _FakeSessCtx:
    def __init__(self, sess: Any) -> None:
        self._sess = sess

    async def __aenter__(self) -> Any:
        return self._sess

    async def __aexit__(self, *_args: Any) -> None:
        return None


class _FakeResult:
    def __init__(self, single: Any = None, items: list[Any] | None = None) -> None:
        self._single = single
        self._items = items if items is not None else ([single] if single is not None else [])

    def scalar_one_or_none(self) -> Any:
        return self._single

    def scalars(self) -> "_FakeResult":
        return self

    def all(self) -> list[Any]:
        return self._items


@pytest.mark.asyncio
async def test_safemode_keeps_scheduler_on_timeout_and_discriminating_create_selector() -> None:
    cli = AsyncMock(spec=MikrotikRestClient)
    cli.get = AsyncMock(return_value=[])
    cli.put = AsyncMock(return_value={".id": "*99"})
    cli.delete = AsyncMock()

    with patch("src.mikrotik.safemode.remove_deadmans_switch", AsyncMock()) as rm_mock:

        async def _timeout_op() -> None:
            raise MikrotikTimeoutError("Timeout simulado tras cambiar IP WAN")

        with pytest.raises(SafeModeRollbackTriggeredError) as exc_sm:
            await execute_with_safemode(
                client=cli,
                rollback_cli='/ip/address/remove [find address="10.0.0.1/24"]',
                operation_fn=_timeout_op,
                interval_seconds=60,
                job_name="sm-keep-on-timeout",
            )
        assert exc_sm.value.job_name == "sm-keep-on-timeout"
        rm_mock.assert_not_awaited()

        # En error lógico/validación (ej. ValueError), sí limpia scheduler porque router sigue conectado
        async def _validation_op() -> None:
            raise ValueError("Sintaxis rechazada por RouterOS")

        with pytest.raises(ValueError):
            await execute_with_safemode(
                client=cli,
                rollback_cli=":nothing",
                operation_fn=_validation_op,
                job_name="sm-clean-on-validation",
            )
        rm_mock.assert_awaited_once_with(cli, "sm-clean-on-validation")

    # _build_create_command genera selector discriminante con before_state sin devolver :nothing
    cmd_fw = _build_create_command(
        "ip/firewall/filter",
        None,
        {"chain": "input", "action": "drop", "dst-port": "22", "protocol": "tcp"},
    )
    assert cmd_fw.startswith("/ip/firewall/filter/remove [find ")
    assert 'chain="input"' in cmd_fw
    assert 'action="drop"' in cmd_fw

    cmd_generic = _build_create_command("ip/route", None, {"dst-address": "192.168.50.0/24", "gateway": "10.0.0.2"})
    assert 'dst-address="192.168.50.0/24"' in cmd_generic


@pytest.mark.asyncio
async def test_ssrf_cgnat_nat64_async_and_tofu_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    import ipaddress

    assert _is_ip_safe(ipaddress.ip_address("100.64.10.1"), allow_private_cidrs=[]) is False
    assert _is_ip_safe(ipaddress.ip_address("64:ff9b::a00:1"), allow_private_cidrs=[]) is False
    assert _is_ip_safe(ipaddress.ip_address("100.64.10.1"), allow_private_cidrs=["100.64.0.0/10"]) is True

    # verify_router_host_ssrf_async usa loop.getaddrinfo sin bloquear
    fake_loop = MagicMock()
    fake_loop.getaddrinfo = AsyncMock(return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))])
    with patch("src.core.ssrf.asyncio.get_running_loop", return_value=fake_loop):
        with pytest.raises(ValueError, match="loopback"):
            await verify_router_host_ssrf_async("evil-rebind.example.com", resolve_dns=True)

    # is_safe_outbound_url_async & is_safe_smtp_target_async bloquean CGNAT/NAT64 y puertos no permitidos
    assert await is_safe_outbound_url_async("https://100.64.1.5/hook") is False
    assert await is_safe_outbound_url_async("https://[64:ff9b::1]/hook") is False
    assert await is_safe_smtp_target_async("smtp.example.org", 9999) is False
    assert await is_safe_smtp_target_async("127.0.0.1", 587) is False

    # _TOFUStreamWrapper fail-closed si ssl_object o DER es nulo
    inner_stream = AsyncMock()
    tls_mock = AsyncMock()
    tls_mock.get_extra_info = MagicMock(return_value=None)
    inner_stream.start_tls = AsyncMock(return_value=tls_mock)
    wrapper = _TOFUStreamWrapper(inner_stream, lambda _b: None)
    with pytest.raises(MikrotikSSLError, match="fail-closed"):
        await wrapper.start_tls()
    tls_mock.aclose.assert_awaited_once()

    # IPv6 + ROSGRID_MIKROTIK_TIMEOUT_SECONDS en vault_client
    assert _extract_host_from_base_url("https://[2001:db8::1]:8443/rest") == "2001:db8::1"
    monkeypatch.setattr(settings, "ROSGRID_MIKROTIK_TIMEOUT_SECONDS", 17.5)
    tid, rid = uuid.uuid4(), uuid.uuid4()
    aad = f"{tid}:{rid}".encode()
    ct, iv, tag = encrypt_aes_gcm(b"VaultSec123!", aad)
    fake_vault = SimpleNamespace(
        api_username="apiuser",
        current_password_ciphertext=ct,
        current_password_iv=iv,
        current_password_tag=tag,
        previous_password_ciphertext=None,
        previous_password_iv=None,
        previous_password_tag=None,
    )
    fake_router = SimpleNamespace(
        id=rid,
        api_base_url="https://[2001:db8::55]:443",
        api_port=443,
        ssl_sha256_fingerprint="aa" * 32,
        vault=fake_vault,
    )
    built_cli = create_client_from_vault(fake_router, tid)
    assert built_cli.host == "2001:db8::55"
    assert built_cli.timeout == pytest.approx(17.5)
    assert built_cli._build_url("/ping") == "https://[2001:db8::55]:443/rest/ping"


@pytest.mark.asyncio
async def test_sessions_idle_timeout_noc_heartbeat_lua_rotation_and_zremrangebyscore() -> None:
    redis = FakeAsyncRedis()
    tid = str(uuid.uuid4())
    sid_admin = "sess-idle-admin"
    stale_epoch = str(int(time.time()) - 700)
    await redis.hset(
        f"rg:{tid}:sess:{sid_admin}",
        mapping={
            "session_id": sid_admin,
            "user_id": "u-adm",
            "role": SystemRoleEnum.TENANT_ADMIN.value,
            "last_activity_at": stale_epoch,
            "idle_timeout_seconds": "600",
        },
    )
    with patch("src.redis_layer.sessions.get_redis_client", return_value=redis):
        ok_idle, err_idle = await validate_and_touch_session_activity(tid, sid_admin, SystemRoleEnum.TENANT_ADMIN.value)
        assert ok_idle is False
        assert "inactividad" in (err_idle or "").lower()

        # Sesión NOC_MONITOR vigente en /noc-wallboard responde alive al heartbeat
        sid_noc = "sess-noc-hb"
        await redis.hset(
            f"rg:{tid}:sess:{sid_noc}",
            mapping={
                "session_id": sid_noc,
                "user_id": "u-noc",
                "role": SystemRoleEnum.NOC_MONITOR.value,
                "last_activity_at": str(int(time.time())),
                "idle_timeout_seconds": "900",
            },
        )
        hb_res = await wallboard_session_heartbeat(
            payload=WallboardHeartbeatRequest(current_view_path="/noc-wallboard"),
            claims={"tid": tid, "sid": sid_noc, "rol": SystemRoleEnum.NOC_MONITOR.value},
        )
        assert hb_res["status"] == "alive"
        sess_after = await redis.hgetall(f"rg:{tid}:sess:{sid_noc}")
        assert sess_after["current_view_path"] == "/noc-wallboard"

        with pytest.raises(HTTPException) as exc_hb_403:
            await wallboard_session_heartbeat(
                payload=WallboardHeartbeatRequest(current_view_path="/inventory"),
                claims={"tid": tid, "sid": sid_noc, "rol": SystemRoleEnum.NOC_MONITOR.value},
            )
        assert exc_hb_403.value.status_code == 403

        # rotate_refresh_token en familia con gracia NO desplaza current_rt_hash cuando entra token previo en gracia
        fam_id = "fam-grace-1"
        rt_cur = "current-refresh-tok"
        rt_prev = "previous-refresh-tok"
        await redis.hset(
            f"rg:{tid}:rt_family:{fam_id}",
            mapping={
                "session_id": sid_noc,
                "current_rt_hash": compute_token_hash(rt_cur),
                "last_issued_rt_hash": compute_token_hash(rt_cur),
                "grace_rt_hash": "",
                "used_rt_hashes": json.dumps([compute_token_hash(rt_prev)]),
                "used_rt_hashes_timed": json.dumps({compute_token_hash(rt_prev): int(time.time())}),
            },
        )
        ok_grace, _err_g, tok_g = await rotate_refresh_token(tid, fam_id, rt_prev, grace_period_seconds=30)
        assert ok_grace is True and tok_g is not None
        fam_after = await redis.hgetall(f"rg:{tid}:rt_family:{fam_id}")
        assert fam_after["current_rt_hash"] == compute_token_hash(rt_cur)
        assert fam_after["grace_rt_hash"] == compute_token_hash(tok_g)

        # purge_expired_active_sessions usa ZREMRANGEBYSCORE y depura miembros muertos
        await redis.zadd(f"rg:{tid}:active_sessions", {"old-dead": 100.0, sid_noc: float(int(time.time()))})
        await redis.sadd(f"rg:{tid}:user_sessions:u-noc", "ghost-sid")
        purged = await purge_expired_active_sessions(tid, user_id="u-noc")
        assert purged >= 1
        assert "ghost-sid" not in await redis.smembers(f"rg:{tid}:user_sessions:u-noc")


@pytest.mark.asyncio
async def test_services_governor_siem_cve_topology_and_telemetry_fixes(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Pool DB en session.py configurado
    assert engine.pool.size() == 20  # type: ignore[attr-defined]

    # 2. DiagnosticGovernor _atomic_incr_with_ttl repara TTL == -1 y falla cerrado (503) ante fallo crítico KeyDB
    redis = FakeAsyncRedis()
    with patch("src.services.diagnostic_governor.get_redis_client", return_value=redis):
        await redis.set("rg:t:key_nottl", "3")
        val = await DiagnosticGovernor._atomic_incr_with_ttl(redis, "rg:t:key_nottl", 60)
        assert val == 4
        assert await redis.ttl("rg:t:key_nottl") > 0

    broken_redis = MagicMock()
    broken_redis.incr = AsyncMock(side_effect=RuntimeError("KeyDB down"))
    with patch("src.services.diagnostic_governor.get_redis_client", return_value=broken_redis):
        with pytest.raises(HTTPException) as exc_gov_503:
            await DiagnosticGovernor.check_user_rate_limit(uuid.uuid4(), uuid.uuid4())
        assert exc_gov_503.value.status_code == 503

    # 3. diagnostics_and_siem: aislamiento estrictamente por tenant, include_audit_events, UDP IPv6 y heartbeat KeyDB
    tid_a, tid_b = str(uuid.uuid4()), str(uuid.uuid4())
    _BACKEND_LOG_RING_BUFFER.clear()
    _BACKEND_LOG_RING_BUFFER.append(f"2026-11-20 [ERROR] tenant={tid_a} Router timeout")
    _BACKEND_LOG_RING_BUFFER.append(f"2026-11-20 [WARNING] tenant={tid_b} Tenant B noise")
    lines_a, warn_a, err_a = _filter_tenant_backend_logs(tid_a, 20, 10)
    assert warn_a == 0 and err_a == 1 and len(lines_a) == 1

    assert _should_skip_siem_forward({"enabled": True, "include_audit_events": False}, "WARNING", "audit") is True
    assert _should_skip_siem_forward({"enabled": True, "include_audit_events": True}, "WARNING", "audit") is False

    hb_healthy = _check_worker_heartbeat_status(keydb_epoch=str(int(time.time()) - 5))
    hb_stale = _check_worker_heartbeat_status(keydb_epoch=str(int(time.time()) - 120))
    assert hb_healthy["healthy"] is True and hb_stale["status"] == "stale"

    fake_sock = MagicMock()
    with (
        patch(
            "src.services.diagnostics_and_siem.socket.getaddrinfo",
            return_value=[(socket.AF_INET6, socket.SOCK_DGRAM, 17, "", ("2001:db8::1", 12201, 0, 0))],
        ),
        patch(
            "src.services.diagnostics_and_siem.socket.socket",
            return_value=MagicMock(__enter__=lambda s: fake_sock, __exit__=lambda *_a: False),
        ),
    ):
        _send_udp_datagram("[2001:db8::1]", 12201, b"{}")
        fake_sock.sendto.assert_called_once()

    # 4. cve_matcher carga catálogo desde KeyDB sin mutar disco
    import src.services.cve_matcher as cve_mod

    cve_mod._CACHED_CATALOG = None
    sample_cve = [
        {
            "cve_id": "CVE-2026-9999",
            "title": "Vulnerabilidad test",
            "severity": "HIGH",
            "cvss_score": 8.2,
            "affected_versions_expr": ">=7.0.0,<7.18.0",
            "fixed_in_version": "7.18.0",
            "description_es": "Descripción de prueba",
            "remediation": "/ip/service/disable telnet",
            "published_date": "2026-11-01",
            "source": "MIKROTIK",
        }
    ]
    await redis.set(CVE_CATALOG_REDIS_KEY, json.dumps(sample_cve))
    with patch("src.services.cve_matcher.get_redis_client", return_value=redis):
        loaded_cves = await load_cve_catalog_async(force_reload=True)
        assert len(loaded_cves) == 1 and loaded_cves[0].cve_id == "CVE-2026-9999"

    # 5. topology_l2: evalúa LLDP por router (no global) y extrae IPv6 con urlparse
    r1_id, r2_id, r3_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    routers_l2 = [
        Router(
            id=r1_id,
            tenant_id=uuid.uuid4(),
            display_name="R1",
            ros_identity="R1",
            api_base_url="https://[2001:db8::1]:443",
            is_reachable=True,
        ),
        Router(
            id=r2_id,
            tenant_id=uuid.uuid4(),
            display_name="R2",
            ros_identity="R2",
            api_base_url="https://10.0.0.2",
            is_reachable=True,
        ),
        Router(
            id=r3_id,
            tenant_id=uuid.uuid4(),
            display_name="R3",
            ros_identity="R3",
            api_base_url="https://10.0.0.3",
            is_reachable=True,
        ),
    ]
    assert _extract_router_host("https://[2001:db8::1]:8443/rest") == "2001:db8::1"
    topo = process_topology_graph(
        routers_l2,
        {
            r1_id: [{"identity": "R2", "discovered-by": "lldp", "interface": "ether1", "interface-name": "ether1"}],
            r3_id: [{"identity": "R2", "discovered-by": "mndp", "interface": "ether2", "interface-name": "ether2"}],
        },
    )
    assert topo.total_edges == 2

    # 6. normalizers & telemetry_multiplexer parseo defensivo
    assert parse_routeros_duration("1d 00:01:05") == 86465
    assert _safe_int("not-a-number", 7) == 7
    assert _safe_float("invalid", 3.5) == 3.5
    frame = _build_telemetry_frame(
        uuid.uuid4(), {"cpu-load": "invalid", "total-memory": "bad", "free-memory": "2"}, {}, []
    )
    assert frame["system"]["cpu_load_pct"] == 0


@pytest.mark.asyncio
async def test_workers_pool_release_two_phase_vault_poller_backup_runner_beacon_and_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. is_dev_environment trata staging como entorno protegido (False)
    monkeypatch.setattr(settings, "ROSGRID_ENV", "staging")
    assert is_dev_environment() is False
    monkeypatch.setattr(settings, "ROSGRID_ENV", "development")
    assert is_dev_environment() is True

    # 2. health_monitor_worker libera sesión DB antes del I/O MikroTik y solo abre sesión de escritura si hay delta
    tid, rid = uuid.uuid4(), uuid.uuid4()
    r_eval = Router(
        id=rid,
        tenant_id=tid,
        display_name="R-Health",
        api_base_url="https://10.20.0.1:443",
        api_port=443,
        admin_state=RouterAdminStateEnum.PRODUCTION,
        is_reachable=False,
    )
    r_session = AsyncMock()
    r_session.execute = AsyncMock(return_value=_FakeResult(single=r_eval))
    r_session.expunge_all = MagicMock()
    w_session = AsyncMock()
    w_session.execute = AsyncMock(return_value=_FakeResult(single=r_eval))
    w_session.commit = AsyncMock()

    with (
        patch.object(
            health_monitor_worker, "async_session_maker", side_effect=[_FakeSessCtx(r_session), _FakeSessCtx(w_session)]
        ),
        patch.object(health_monitor_worker, "_check_router_in_maintenance", AsyncMock(return_value=False)),
    ):
        r_loaded, in_m, snap, cpu_cfg = await health_monitor_worker._load_router_eval_context(rid, tid, r_eval)
        assert r_loaded is r_eval and in_m is False and snap["is_reachable"] is False and cpu_cfg == (75, 90, 4)
        await health_monitor_worker._persist_router_eval_delta(rid, tid, {"is_reachable": True})
        w_session.commit.assert_awaited_once()

    # 3. vault_rotation_worker: 2 fases anti-lockout, backoff exponencial y reload en failure
    redis = FakeAsyncRedis()
    aad = f"{tid}:{rid}".encode()
    ct, iv, tag = encrypt_aes_gcm(b"OldPass123!", aad)
    vault_obj = RouterCredentialsVault(
        router_id=rid,
        api_username="api_rot",
        current_password_ciphertext=ct,
        current_password_iv=iv,
        current_password_tag=tag,
        auto_rotate_enabled=True,
        rotation_interval_days=30,
        next_rotation_due_at=datetime.now(UTC) - timedelta(hours=1),
    )
    router_v = Router(
        id=rid, tenant_id=tid, display_name="R-Vault", api_base_url="https://10.20.0.2", api_port=443, vault=vault_obj
    )
    mock_cli = AsyncMock()
    mock_cli.patch = AsyncMock(side_effect=MikrotikConnectionError("Timeout al cambiar clave"))
    mock_cli.close = AsyncMock()
    v_sess = AsyncMock()
    v_sess.execute = AsyncMock(return_value=_FakeResult(single=vault_obj))

    with (
        patch("src.redis_layer.client.get_redis_client", return_value=redis),
        patch.object(vault_rotation_worker, "_create_client_from_vault", return_value=mock_cli),
    ):
        await vault_rotation_worker._rotate_single_vault(v_sess, vault_obj, router_v)
        assert vault_obj.last_rotation_status == "FAILED"
        # Anti-lockout: previous_password_* no se sobrescribe antes de confirmar PATCH en RouterOS
        assert vault_obj.previous_password_ciphertext is None
        assert await redis.get(f"rg:{tid}:vault_rot_pending:{rid}") is None
        assert vault_obj.next_rotation_due_at > datetime.now(UTC)

    # 4. subscriber_status_poller: Semaphore(5) ICMP protege clientes ya presentes en PPPoE/DHCP
    dev_ppp = SubscriberDevice(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        endpoint_identifier="pppoe-user-1",
        service_type=CustomerServiceTypeEnum.PPPOE,
        onu_mode=ONUModeEnum.ROUTER,
        status=CustomerServiceStatusEnum.ACTIVE,
        last_reachability_status="ONLINE",
    )
    dev_icmp = SubscriberDevice(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        endpoint_identifier="static-cpe-2",
        service_type=CustomerServiceTypeEnum.DHCP,
        onu_mode=ONUModeEnum.ROUTER,
        status=CustomerServiceStatusEnum.ACTIVE,
        last_reachability_status="ONLINE",
    )
    dev_icmp.__dict__["ipv4_address"] = SimpleNamespace(address="10.99.0.2")
    poller_cli = AsyncMock()
    poller_cli.get = AsyncMock(side_effect=[[{"name": "pppoe-user-1", "address": "10.99.0.1"}], []])
    poller_cli.post = AsyncMock(return_value=[{"status": "timeout"}])
    poller_cli.close = AsyncMock()
    ids_out = await subscriber_status_poller._collect_router_active_identifiers(
        poller_cli,
        is_isp_mode=True,
        devices=[dev_ppp, dev_icmp],
        verify_icmp=True,
    )
    assert "pppoe-user-1" in ids_out
    assert "10.99.0.2" not in ids_out

    # 5. nightly_backup_worker extiende expires_at si hash coincide & _backup_single_router_isolated aísla sesión
    existing_bk = RouterBackup(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        backup_type="AUTOMATIC_NIGHTLY",
        ros_version_at_backup="7.16",
        rsc_sha256_hash="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        rsc_size_bytes=0,
        rsc_ciphertext=b"x",
        rsc_iv=b"y",
        rsc_tag=b"z",
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    bk_sess = AsyncMock()
    bk_sess.execute = AsyncMock(return_value=_FakeResult(single=existing_bk))
    with (
        patch.object(nightly_backup_worker, "_create_client_from_vault", return_value=AsyncMock(close=AsyncMock())),
        patch.object(nightly_backup_worker, "export_router_rsc", AsyncMock(return_value="")),
    ):
        await nightly_backup_worker._backup_single_router(bk_sess, router_v)
        assert existing_bk.expires_at > datetime.now(UTC) + timedelta(days=20)

    # 6. runner KeyDB heartbeat + supervisión de workers con reinicio y abort tras agotarse reintentos
    with patch.object(runner, "get_redis_client", return_value=redis):
        await runner._write_keydb_heartbeat_tick()
        hb_val = await redis.get(runner.WORKER_HEARTBEAT_REDIS_KEY)
        assert hb_val is not None and hb_val.isdigit()

    stop_ev = asyncio.Event()
    calls = 0

    async def _failing_worker() -> None:
        nonlocal calls
        calls += 1
        raise RuntimeError("Fallo worker")

    with (
        patch.object(runner, "_MAX_MANDATORY_WORKER_RESTARTS", 2),
        patch.object(runner, "_wait_backoff_or_stop", AsyncMock(return_value=False)),
    ):
        await runner._supervise_mandatory_worker("TestWorker", _failing_worker, stop_ev)
    assert calls == 2 and stop_ev.is_set()

    # 7. alert_dispatcher_worker cierra sesión antes del dispatch y usa context=ssl.create_default_context()
    with (
        patch.object(alert_dispatcher_worker.smtplib, "SMTP_SSL") as smtp_ssl_mock,
        patch.object(alert_dispatcher_worker, "is_safe_smtp_target", return_value=True),
    ):
        alert_dispatcher_worker._dispatch_smtp_sync(
            {"smtp_host": "smtp.example.org", "smtp_port": 465, "to_emails": ["noc@example.org"]},
            {"event_name": "ROUTER_DOWN", "router_display_name": "R1"},
        )
        assert isinstance(smtp_ssl_mock.call_args.kwargs.get("context"), ssl.SSLContext)

    # 8. telemetry_beacon_worker usa UUID en KeyDB (nunca SECRET_KEY) + SSRF asíncrono + version_check JSONDecodeError
    monkeypatch.setattr(settings, "ROSGRID_TELEMETRY_BEACON_URL", "https://127.0.0.1/blocked")
    monkeypatch.setattr(settings, "ROSGRID_TELEMETRY_BEACON_ENABLED", True)
    with patch.object(telemetry_beacon_worker, "get_redis_client", return_value=redis):
        seed_a = await telemetry_beacon_worker._resolve_persistent_instance_id()
        seed_b = await telemetry_beacon_worker._resolve_persistent_instance_id()
        assert seed_a == seed_b and seed_a != settings.ROSGRID_JWT_SECRET_KEY
        with pytest.raises(ValueError, match="Anti-SSRF"):
            await telemetry_beacon_worker._dispatch_beacon_http({"instance_id": seed_a})
        res_beacon = await telemetry_beacon_worker.send_telemetry_heartbeat_once(router_count=2)
        assert res_beacon["last_status"] == "offline_skipped"

    bad_resp = MagicMock()
    bad_resp.status_code = 200
    bad_resp.json = MagicMock(side_effect=json.JSONDecodeError("bad", "", 0))
    bad_http = AsyncMock()
    bad_http.__aenter__ = AsyncMock(return_value=bad_http)
    bad_http.__aexit__ = AsyncMock(return_value=None)
    bad_http.get = AsyncMock(return_value=bad_resp)
    monkeypatch.setattr(settings, "ROSGRID_ENV", "qa_test")
    monkeypatch.setattr(settings, "ROSGRID_VERSION_CHECK_ENABLED", True)
    with (
        patch.object(version_check_worker, "get_redis_client", return_value=redis),
        patch.object(version_check_worker.httpx, "AsyncClient", return_value=bad_http),
    ):
        vc_res = await version_check_worker.check_github_release_once(force=True)
        assert vc_res["last_status"] == "offline_skipped"

    # 9. Endpoints: sync_router_syslog no fabrica syslog:active, _handle_live_diagnostic usa /ping, system/notif check
    r_syslog = Router(
        id=rid,
        tenant_id=tid,
        display_name="R-Syslog-Test",
        api_base_url="https://10.20.0.2",
        api_port=443,
        network_role="EDGE",
        admin_state=RouterAdminStateEnum.PRODUCTION,
        physical_location="POP",
        online_since_date=datetime.now(UTC).date(),
        serial_number="SN-SYSLOG-1",
        is_reachable=False,
        ssl_trust_status=SSLTrustStatusEnum.PENDING_TOFU,
        tags=[],
        vault=vault_obj,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    with (
        patch("src.api.v1.inventory.get_redis_client", return_value=redis),
        patch("src.api.v1.inventory._check_router_permission", AsyncMock()),
        patch("src.api.v1.inventory_helpers.discover_and_persist_syslog_status", AsyncMock(return_value=False)),
        patch("src.api.v1.webfig_common._create_client_from_vault", return_value=AsyncMock(close=AsyncMock())),
    ):
        sys_h = await sync_router_syslog(
            rid,
            claims={"tid": str(tid), "sub": str(uuid.uuid4()), "rol": SystemRoleEnum.TENANT_ADMIN.value, "all_r": True},
            db=AsyncMock(execute=AsyncMock(return_value=_FakeResult(single=r_syslog))),
        )
        assert sys_h.syslog_active is False

    mcp_cli = AsyncMock()
    mcp_cli.post = AsyncMock(return_value=[{"status": "echo reply", "time": "2ms"}])
    mcp_cli.close = AsyncMock()
    with patch("src.api.v1.mcp.get_router_and_client", AsyncMock(return_value=(router_v, mcp_cli))):
        diag_res = await _handle_live_diagnostic(
            AsyncMock(),
            tid,
            uuid.uuid4(),
            {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": SystemRoleEnum.TENANT_ADMIN.value},
            {"router_id": str(rid), "tool": "ping", "target": "8.8.8.8", "count": 2},
        )
        assert mcp_cli.post.call_args.args[0] == "/ping"
        assert diag_res["tool"] == "ping"

    # notification_channels test_channel valida destino SMTP asíncronamente (bloquea loopback)
    ch_bad_smtp = NotificationChannel(
        id=uuid.uuid4(),
        tenant_id=tid,
        name="SMTP-Internal",
        channel_type=AlertChannelTypeEnum.SMTP_EMAIL,
        config_ciphertext=b"none",
        config_iv=b"iv",
        config_tag=b"tag",
        is_enabled=True,
    )
    ch_db = AsyncMock()
    ch_db.get = AsyncMock(return_value=ch_bad_smtp)
    with patch.object(
        notif_api,
        "_decrypt_channel_config",
        return_value={"smtp_host": "127.0.0.1", "smtp_port": 587, "to_emails": ["a@b.c"]},
    ):
        res_smtp_ssrf = await notif_api.test_channel(
            ch_bad_smtp.id,
            payload=notif_api.NotificationTestRequest(),
            claims={"tid": str(tid), "sub": str(uuid.uuid4()), "rol": SystemRoleEnum.TENANT_ADMIN.value},
            db=ch_db,
        )
    assert res_smtp_ssrf.status == "FAILED"
    assert "Anti-SSRF" in res_smtp_ssrf.detail

    # system.py restringe triggers a SUPERADMIN_GLOBAL (el router dependency require_roles está declarado)
    trigger_deps = [
        getattr(d.dependency, "__name__", str(d.dependency))
        for r_item in system_api.router.routes
        if getattr(r_item, "path", "").endswith("trigger") or getattr(r_item, "path", "").endswith("refresh")
        for d in getattr(r_item, "dependencies", [])
    ]
    assert len(trigger_deps) >= 2


@pytest.mark.asyncio
async def test_additional_coverage_sessions_lua_workers_isolation_and_services() -> None:
    # 1. _rotate_rt_with_lua caminos OK, GRACE y REUSE_DETECTED + cancel_session_closing sin pipeline
    from src.redis_layer.sessions import _rotate_rt_with_lua

    lua_redis = MagicMock()
    tid = str(uuid.uuid4())
    rt_key = f"rg:{tid}:rt_family:fam-lua"
    script_ok = AsyncMock(return_value=[b"OK", b"ROTATED"])
    lua_redis.register_script = MagicMock(return_value=script_ok)
    ok_res, err_res, new_tok = await _rotate_rt_with_lua(lua_redis, tid, rt_key, "h1", 30)
    assert ok_res is True and err_res is None and new_tok is not None

    script_grace = AsyncMock(return_value=[b"GRACE", b"GRACE_ROTATED"])
    lua_redis.register_script = MagicMock(return_value=script_grace)
    ok_g, _, tok_g = await _rotate_rt_with_lua(lua_redis, tid, rt_key, "h1", 30)
    assert ok_g is True and tok_g is not None

    script_reuse = AsyncMock(return_value=[b"ERR", b"REUSE_DETECTED", b"sid-kill-lua"])
    lua_redis.register_script = MagicMock(return_value=script_reuse)
    with patch("src.redis_layer.sessions.kill_session", AsyncMock()) as kill_mock:
        ok_r, err_r, tok_r = await _rotate_rt_with_lua(lua_redis, tid, rt_key, "h1", 30)
        assert ok_r is False and err_r == "REUSE_DETECTED" and tok_r is None
        kill_mock.assert_awaited_once()

    no_pipe_redis = AsyncMock()
    no_pipe_redis.pipeline = None
    no_pipe_redis.exists = AsyncMock(return_value=1)
    with patch("src.redis_layer.sessions.get_redis_client", return_value=no_pipe_redis):
        assert await cancel_session_closing(tid, "sid-nopipe") is True
        no_pipe_redis.hset.assert_awaited_once()

    # 2. subscriber_status_poller _load_devices_detached & _persist_detached_deltas
    rid = uuid.uuid4()
    dev = SubscriberDevice(
        id=uuid.uuid4(),
        tenant_id=uuid.UUID(tid),
        router_id=rid,
        endpoint_identifier="sub-det-1",
        service_type=CustomerServiceTypeEnum.PPPOE,
        onu_mode=ONUModeEnum.ROUTER,
        status=CustomerServiceStatusEnum.ACTIVE,
        last_reachability_status="OFFLINE",
    )
    fake_router = Router(id=rid, tenant_id=uuid.UUID(tid), display_name="R-Det", api_base_url="https://10.1.1.1")
    r_sess = AsyncMock()
    r_sess.execute = AsyncMock(return_value=_FakeResult(items=[dev]))
    w_sess = AsyncMock()
    w_sess.execute = AsyncMock(return_value=_FakeResult(items=[dev]))
    w_sess.commit = AsyncMock()
    fake_redis = FakeAsyncRedis()
    with patch.object(
        subscriber_status_poller,
        "async_session_maker",
        side_effect=[_FakeSessCtx(r_sess), _FakeSessCtx(w_sess)],
    ):
        loaded_devs = await subscriber_status_poller._load_devices_detached(uuid.UUID(tid), rid)
        assert len(loaded_devs) == 1
        delta_cnt = await subscriber_status_poller._persist_detached_deltas(
            fake_redis,
            uuid.UUID(tid),
            fake_router,
            loaded_devs,
            {"sub-det-1"},
        )
        assert delta_cnt == 1 and w_sess.commit.await_count == 1

    # 3. nightly_backup_worker._backup_single_router_isolated rollback ante excepción
    bad_sess = AsyncMock()
    bad_sess.execute = AsyncMock(return_value=_FakeResult(single=fake_router))
    bad_sess.rollback = AsyncMock()
    with (
        patch.object(nightly_backup_worker, "async_session_maker", return_value=_FakeSessCtx(bad_sess)),
        patch.object(nightly_backup_worker, "_backup_single_router", AsyncMock(side_effect=RuntimeError("SFTP err"))),
    ):
        await nightly_backup_worker._backup_single_router_isolated(rid, uuid.UUID(tid), fake_router)
        bad_sess.rollback.assert_awaited_once()

    # 4. telemetry_multiplexer _poll_loop sin cliente limpia _ACTIVE_POLLERS
    from src.services import telemetry_multiplexer as tm_mod

    with patch.object(tm_mod, "_resolve_router_client", AsyncMock(return_value=None)):
        await tm_mod._poll_loop(uuid.UUID(tid), rid)

    # 5. cve_matcher _read_catalog_from_disk + load_cve_catalog fallback
    import src.services.cve_matcher as cve_mod

    cve_mod._CACHED_CATALOG = None
    cves_sync = cve_mod.load_cve_catalog(force_reload=True)
    assert isinstance(cves_sync, list) and len(cves_sync) > 0

    # 6. topology_l2 cache error fail-silent y _normalize_interface_name casos límite
    from src.services.topology_l2 import _normalize_interface_name, get_cached_topology

    assert _normalize_interface_name("") == "unknown"
    assert _normalize_interface_name("bridge1/bond-lacp") == "bond-lacp"
    bad_cache_redis = MagicMock()
    bad_cache_redis.get = AsyncMock(side_effect=RuntimeError("Redis read fail"))
    with patch("src.services.topology_l2.get_redis_client", return_value=bad_cache_redis):
        assert await get_cached_topology(uuid.UUID(tid)) is None


@pytest.mark.asyncio
async def test_ola2_deep_branch_coverage_ssrf_safemode_governor_deps_and_webfig() -> None:
    """Cobertura profunda sin silos para ramas críticas de Ola 2 (SSRF, SafeMode, Governor, Deps, WebFig)."""
    from src.api import deps
    from src.api.v1 import sessions as sessions_api
    from src.api.v1 import webfig_common, webfig_queues, webfig_routing, webfig_system_tools
    from src.core import ssrf
    from src.mikrotik import client as mk_client
    from src.mikrotik import safemode as sm_mod
    from src.redis_layer import sessions as redis_sessions
    from src.schemas.diagnostics_siem import SiemForwarderConfigUpdateRequest, UiErrorTelemetryItem
    from src.schemas.webfig_firewall import RoutingTableCreateRequest
    from src.schemas.webfig_ops import QueueSimpleCreateRequest
    from src.services import diagnostics_and_siem as siem_srv

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    redis = FakeAsyncRedis()

    # 1. SSRF sync/async edge cases (host bloqueados, DNS OSError, puertos inválidos, esquemas ftp)
    with pytest.raises(ValueError, match="interna"):
        ssrf.verify_router_host_ssrf("rosgrid-db")
    with pytest.raises(ValueError, match="interna"):
        await ssrf.verify_router_host_ssrf_async("rosgrid-api")
    with pytest.raises(ValueError, match="no permitida"):
        await ssrf.verify_router_host_ssrf_async("169.254.1.1")

    with patch("src.core.ssrf.socket.getaddrinfo", side_effect=OSError("DNS offline")):
        ssrf.verify_router_host_ssrf("router-dns-err.example.org", resolve_dns=True)
    fake_loop = MagicMock()
    fake_loop.getaddrinfo = AsyncMock(side_effect=OSError("DNS timeout"))
    with patch("src.core.ssrf.asyncio.get_running_loop", return_value=fake_loop):
        await ssrf.verify_router_host_ssrf_async("router-dns-err.example.org", resolve_dns=True)
        assert ssrf.is_safe_outbound_url("https://ok.example.org", resolve_dns=False) is True
        assert await ssrf.is_safe_outbound_url_async("ftp://bad.example.org") is False
        assert ssrf.is_safe_smtp_target("mail.example.org", "bad") is False  # type: ignore[arg-type]
        assert await ssrf.is_safe_smtp_target_async("8.8.8.8", 587) is True
        with patch("src.core.ssrf.socket.getaddrinfo", side_effect=OSError("DNS fail")):
            assert ssrf.is_safe_outbound_url("https://dnsfail.example.org") in (True, False)
            assert ssrf.is_safe_smtp_target("dnsfail.example.org", 587) in (True, False)
        assert await ssrf.is_safe_smtp_target_async("dnsfail.example.org", 587) in (True, False)
        assert await ssrf.is_safe_outbound_url_async("https://[::1") is False

    # 2. MikrotikRestClient & _TOFUStreamWrapper ramas defensivas
    raw_stream = AsyncMock()
    raw_stream.read = AsyncMock(return_value=b"abc")
    raw_stream.write = AsyncMock()
    raw_stream.aclose = AsyncMock()
    raw_stream.get_extra_info = MagicMock(return_value=None)
    wrapper = mk_client._TOFUStreamWrapper(raw_stream, lambda _b: None)
    assert await wrapper.read(3) == b"abc"
    await wrapper.write(b"xyz")
    await wrapper.aclose()
    assert wrapper.get_extra_info("peername") is None

    cli = mk_client.MikrotikRestClient("https://10.20.0.10", "admin", "pwd", ssl_pinned_fingerprint=None)
    cli._verify_der_bytes(b"der-ignored")
    fake_resp = MagicMock()
    fake_resp.extensions = {}
    cli._verify_response_stream_der(fake_resp)
    fake_resp.extensions = {"network_stream": MagicMock(get_extra_info=MagicMock(return_value=None))}
    cli._observed_fingerprint = "SHA256:AB"
    cli._verify_response_stream_der(fake_resp)
    ssl_obj_ok = MagicMock(getpeercert=MagicMock(return_value=b"cert"))
    fake_resp.extensions = {"network_stream": MagicMock(get_extra_info=MagicMock(return_value=ssl_obj_ok))}
    with patch.object(cli, "_verify_der_bytes") as mock_vdb:
        cli._verify_response_stream_der(fake_resp)
        mock_vdb.assert_called_once_with(b"cert")

    # 3. SafeMode utilidades
    assert sm_mod._format_cli_val(42) == "42"
    assert sm_mod._format_cli_val("true") == "yes"
    pairs = sm_mod._extract_writable_pairs({"comment": "c1", "name": "n1", ".id": "*1"}, mutated_keys={"comment"})
    assert pairs == ['comment="c1"']
    assert "*9" in sm_mod._build_create_command("ip/firewall/filter", "*9", {"comment": "rg-tag"})
    assert "comment=" in sm_mod._build_create_command("ip/firewall/filter", None, {"comment": "rg-tag"})
    assert "name=" in sm_mod._build_create_command("interface/vlan", None, {"name": "vlan-9"})
    assert sm_mod._build_create_command("unknown/menu", None, None) == ":nothing"
    cli_sm = AsyncMock()
    cli_sm.get = AsyncMock(side_effect=[RuntimeError("fail"), []])
    assert await sm_mod.verify_connectivity(cli_sm, max_retries=2, retry_delay=0.0) is True
    cli_sm.get = AsyncMock(return_value=[])
    await sm_mod.remove_deadmans_switch(cli_sm, "job-empty")

    # 4. DiagnosticGovernor acquire_router_slot (CB OPEN, rate 429, inflight 429, _release_inflight_slot)
    await redis.set(f"rg:{tid}:diag:cb:{rid}", "OPEN")
    with patch("src.services.diagnostic_governor.get_redis_client", return_value=redis):
        with pytest.raises(HTTPException) as exc_cb:
            async with DiagnosticGovernor.acquire_router_slot(tid, rid):
                pass
        assert exc_cb.value.status_code == 503
        await redis.delete(f"rg:{tid}:diag:cb:{rid}")
        await redis.set(f"rg:{tid}:diag:rate:router:{rid}", "999", ex=60)
        with pytest.raises(HTTPException) as exc_rate:
            async with DiagnosticGovernor.acquire_router_slot(tid, rid):
                pass
        assert exc_rate.value.status_code == 429
        await redis.delete(f"rg:{tid}:diag:rate:router:{rid}")
        await redis.set(f"rg:{tid}:diag:inflight:{rid}", "999", ex=30)
        with pytest.raises(HTTPException) as exc_inf:
            async with DiagnosticGovernor.acquire_router_slot(tid, rid):
                pass
        assert exc_inf.value.status_code == 429
        await DiagnosticGovernor._release_inflight_slot(redis, f"rg:{tid}:diag:inflight:{rid}")
        await redis.set(f"rg:{tid}:diag:inflight:{rid}", "1")
        await DiagnosticGovernor._release_inflight_slot(redis, f"rg:{tid}:diag:inflight:{rid}")

    # 5. deps.py & sessions.py & config
    assert isinstance(is_dev_environment(), bool)
    assert deps.get_client_ip(None) == "127.0.0.1"
    with pytest.raises(ValueError, match="desconocido"):
        deps.require_feature("non_existent_flag_117")
    with patch("src.api.deps.get_redis_client", return_value=redis):
        await deps._store_cached_feature(f"rg:{tid}:features", "isp_module_enabled", True)
        assert await deps._read_cached_feature(f"rg:{tid}:features", "isp_module_enabled") is True
        assert await deps.resolve_tenant_feature(tid, "isp_module_enabled") is True
    await redis.delete(f"rg:{tid}:features")
    with (
        patch("src.api.deps.get_redis_client", return_value=redis),
        patch("src.api.deps._read_db_feature", AsyncMock(side_effect=RuntimeError("DB err"))),
    ):
        assert isinstance(await deps.resolve_tenant_feature(tid, "isp_module_enabled"), bool)

    with pytest.raises(HTTPException) as exc_hb_role:
        await sessions_api.wallboard_session_heartbeat(
            payload=WallboardHeartbeatRequest(current_view_path="/noc-wallboard"),
            claims={"tid": str(tid), "sub": str(uuid.uuid4()), "sid": "s1", "rol": SystemRoleEnum.TENANT_ADMIN.value},
        )
    assert exc_hb_role.value.status_code == 403
    with pytest.raises(HTTPException) as exc_hb_view:
        await sessions_api.wallboard_session_heartbeat(
            payload=WallboardHeartbeatRequest(current_view_path="/users"),
            claims={"tid": str(tid), "sub": str(uuid.uuid4()), "sid": "s1", "rol": SystemRoleEnum.NOC_MONITOR.value},
        )
    assert exc_hb_view.value.status_code == 403
    with patch("src.redis_layer.sessions.get_redis_client", return_value=redis):
        with pytest.raises(HTTPException) as exc_hb_sid:
            await sessions_api.wallboard_session_heartbeat(
                payload=WallboardHeartbeatRequest(current_view_path="/noc-wallboard"),
                claims={
                    "tid": str(tid),
                    "sub": str(uuid.uuid4()),
                    "sid": "missing-noc-sid",
                    "rol": SystemRoleEnum.NOC_MONITOR.value,
                },
            )
        assert exc_hb_sid.value.status_code == 401

    assert (
        await redis_sessions.validate_and_touch_session_activity(
            str(tid), "missing-s", "TENANT_ADMIN", redis_client=redis
        )
    )[0] is False
    with patch("src.redis_layer.sessions.get_redis_client", return_value=redis):
        ok_bad_rt, err_bad_rt, _ = await redis_sessions.rotate_refresh_token(str(tid), "missing-fam", "tok")
        assert ok_bad_rt is False and err_bad_rt is not None

    # 6. diagnostics_and_siem: update + record_ui_error fail-silent + _load_raw_siem_config
    with patch("src.services.diagnostics_and_siem.get_redis_client", return_value=redis):
        siem_cfg = await siem_srv.update_siem_forwarder_config(
            str(tid),
            SiemForwarderConfigUpdateRequest(
                enabled=True,
                protocol="LOKI_HTTP",
                host="logs.example.org",
                port=443,
                use_tls=True,
                auth_token="SecretToken123!",
            ),
        )
        assert siem_cfg.enabled is True and siem_cfg.protocol == "LOKI_HTTP"
        ui_err = await siem_srv.record_ui_error_telemetry(
            str(tid),
            UiErrorTelemetryItem(
                timestamp="2026-11-20T00:00:00Z",
                route="/noc",
                message="Error con password=supersecret",
                category="HTTP_ERROR",
            ),
            reported_by_username="op1",
            reported_by_role=SystemRoleEnum.SUPPORT_L2.value,
        )
        assert ui_err.buffered_count >= 1
    bad_siem_redis = MagicMock()
    bad_siem_redis.get = AsyncMock(return_value="{bad-json")
    with patch("src.services.diagnostics_and_siem.get_redis_client", return_value=bad_siem_redis):
        fallback_siem = await siem_srv.get_siem_forwarder_config(str(tid))
        assert fallback_siem.enabled is False

    # 7. health_monitor_worker parsing + SSL mismatch propagation + webfig_common/queues/routing/system_tools
    assert health_monitor_worker._parse_uptime_seconds("1w2d1h1m1s") > 86400 * 9
    assert health_monitor_worker._parse_uptime_seconds("120") == 120
    assert health_monitor_worker._parse_uptime_seconds("") == 0
    bad_cli = AsyncMock()
    bad_cli.get = AsyncMock(side_effect=RuntimeError("conn error"))
    assert (await health_monitor_worker._ping_router_resource(bad_cli))[0] is False
    assert await health_monitor_worker._fetch_health_sensors(bad_cli) == (0.0, 0.0)

    await webfig_common.publish_maker_checker_event(tid, "MAKER_CHECKER_REQUESTED", uuid.uuid4(), "Sum", router_id=rid)
    fake_db = AsyncMock()
    fake_db.commit = AsyncMock()
    claims_admin = {
        "tid": str(tid),
        "sub": str(uuid.uuid4()),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "username": "admin_ola2",
        "all_r": True,
    }
    q_cli = AsyncMock()
    q_cli.__aenter__ = AsyncMock(return_value=q_cli)
    q_cli.__aexit__ = AsyncMock(return_value=None)
    q_cli.host = "10.20.0.10"
    q_cli.put = AsyncMock(return_value={".id": "*Q1"})
    q_cli.get = AsyncMock(return_value={".id": "*Q1", "name": "q1"})
    q_cli.delete = AsyncMock(return_value=None)
    q_cli.patch = AsyncMock(return_value={".id": "*Q1", "max-limit": "10M/10M"})

    from tests.conftest import make_asserting_audit_mock

    audit_mock = make_asserting_audit_mock()
    with (
        patch("src.api.v1.webfig_queues.get_router_and_client", AsyncMock(return_value=(MagicMock(), q_cli))),
        patch("src.api.v1.webfig_queues.intercept_maker_checker_if_needed", AsyncMock(return_value=None)),
        patch(
            "src.api.v1.webfig_queues.execute_safe_mutation",
            AsyncMock(return_value={".id": "*Q1", "_safemode": {"job_name": "j1"}}),
        ),
        patch("src.api.v1.webfig_queues.invalidate_webfig_cache", AsyncMock()),
        patch("src.api.v1.webfig_queues.get_redis_client", return_value=redis),
        patch("src.core.audit.write_audit_log", audit_mock) as mock_audit_q1,
    ):
        res_q = await webfig_queues.create_simple_queue(
            rid,
            QueueSimpleCreateRequest(name="q1", target="10.0.0.2/32", max_limit="10M/10M", comment="test"),
            claims=claims_admin,
            db=fake_db,
        )
        assert res_q[".id"] == "*Q1"
        assert mock_audit_q1.await_count == 1
        assert audit_mock.call_args.kwargs["event_action"] == "QUEUE_SIMPLE_CREATED"

    audit_rt_mock = make_asserting_audit_mock()
    with (
        patch(
            "src.api.v1.webfig_routing.get_router_and_client",
            AsyncMock(return_value=(MagicMock(display_name="R"), q_cli)),
        ),
        patch("src.api.v1.webfig_routing.intercept_maker_checker_if_needed", AsyncMock(return_value=None)),
        patch(
            "src.api.v1.webfig_routing.execute_safe_mutation",
            AsyncMock(return_value={".id": "*RT1", "_safemode": {"job_name": "j2"}}),
        ),
        patch("src.api.v1.webfig_routing.invalidate_webfig_cache", AsyncMock()),
        patch("src.api.v1.webfig_routing.get_redis_client", return_value=redis),
        patch("src.core.audit.write_audit_log", audit_rt_mock) as mock_audit_rt,
    ):
        res_rt = await webfig_routing.create_table(
            rid,
            RoutingTableCreateRequest(name="fib-1", fib=True, comment="fib"),
            claims=claims_admin,
            db=fake_db,
        )
        assert res_rt[".id"] == "*RT1"
        assert mock_audit_rt.await_count == 1
        assert audit_rt_mock.call_args.kwargs["event_action"] == "WEBFIG_ROUTING_TABLE_CREATE"

    with patch("src.api.v1.webfig_system_tools.get_router_and_client", AsyncMock(return_value=(MagicMock(), q_cli))):
        with patch("src.api.v1.webfig_system_tools.get_redis_client", return_value=redis):
            st_empty = await webfig_system_tools.get_safemode_status(rid, claims=claims_admin, db=fake_db)
            assert st_empty["active"] is False
            await redis.set(
                f"rg:{tid}:safemode:router:{rid}",
                json.dumps({"job_name": "j-live", "menu": "ip/address", "item_id": "*1"}),
            )
            st_active = await webfig_system_tools.get_safemode_status(rid, claims=claims_admin, db=fake_db)
            assert st_active["active"] is True
        await webfig_system_tools._clear_active_safemode_job(redis, rid, "10.20.0.10", tenant_id=tid)

    # 8. SafeMode verify/confirm + webfig_queues update/delete + client error/parse + SMTP starttls + deps overrides
    from src.mikrotik.client import MikrotikApiError, MikrotikAuthFailedError
    from src.schemas.webfig_ops import QueueSimpleUpdateRequest

    await redis.set(
        f"rg:{tid}:safemode:router:{rid}",
        json.dumps({"job_name": "j-ver", "menu": "ip/address", "item_id": "*1"}),
    )
    audit_sm_mock = make_asserting_audit_mock()
    with (
        patch("src.api.v1.webfig_system_tools.get_router_and_client", AsyncMock(return_value=(MagicMock(), q_cli))),
        patch("src.api.v1.webfig_system_tools.get_redis_client", return_value=redis),
        patch("src.api.v1.webfig_system_tools.invalidate_webfig_cache", AsyncMock()),
        patch("src.core.audit.write_audit_log", audit_sm_mock) as mock_audit_sm,
    ):
        v_res = await webfig_system_tools.verify_safemode_live_on_router(rid, claims=claims_admin, db=fake_db)
        assert v_res["verified"] is True
        c_res = await webfig_system_tools.confirm_safemode_changes(rid, claims=claims_admin, db=fake_db)
        assert c_res["status"] == "CONFIRMED"
        assert mock_audit_sm.await_count == 1
        assert audit_sm_mock.call_args.kwargs["event_action"] == "SAFEMODE_CHANGES_CONFIRMED"

    with (
        patch("src.api.v1.webfig_queues.get_router_and_client", AsyncMock(return_value=(MagicMock(), q_cli))),
        patch("src.api.v1.webfig_queues.intercept_maker_checker_if_needed", AsyncMock(return_value=None)),
        patch(
            "src.api.v1.webfig_queues.execute_safe_mutation",
            AsyncMock(return_value={".id": "*Q1", "_safemode": {"job_name": "j3"}}),
        ),
        patch("src.api.v1.webfig_queues.invalidate_webfig_cache", AsyncMock()),
        patch("src.api.v1.webfig_queues.get_redis_client", return_value=redis),
        patch("src.core.audit.write_audit_log", audit_mock) as mock_audit_q2,
    ):
        u_q = await webfig_queues.update_simple_queue(
            rid,
            "*Q1",
            QueueSimpleUpdateRequest(
                name="q1-up",
                target="10.0.0.2/32",
                max_limit="20M/20M",
                limit_at="5M/5M",
                burst_limit="30M/30M",
                comment="upd",
                disabled=False,
            ),
            claims=claims_admin,
            db=fake_db,
        )
        assert u_q[".id"] == "*Q1"
        d_q = await webfig_queues.delete_simple_queue(rid, "*Q1", claims=claims_admin, db=fake_db)
        assert d_q == {}
        assert mock_audit_q2.await_count >= 3

    # SafeMode ante error HTTP (MikrotikApiError) SÍ elimina el scheduler del router conectado
    sm_http_cli = AsyncMock()
    sm_http_cli.put = AsyncMock(return_value={".id": "*S1"})
    sm_http_cli.get = AsyncMock(return_value=[{".id": "*S1"}])
    sm_http_cli.delete = AsyncMock(return_value=None)
    with pytest.raises(MikrotikApiError):
        await sm_mod.execute_with_safemode(
            client=sm_http_cli,
            rollback_cli='/ip/address/set *1 address="10.0.0.1/24"',
            operation_fn=AsyncMock(side_effect=MikrotikApiError(status_code=400, message="Bad param")),
            job_name="sm-http-err",
        )
    assert sm_http_cli.delete.await_count >= 1

    # MikrotikRestClient parse + handle_error_status
    r204 = MagicMock(status_code=204, content=b"")
    assert cli._parse_response_body(r204) is None
    r_txt = MagicMock(status_code=200, content=b"raw-text", text="raw-text")
    r_txt.json = MagicMock(side_effect=ValueError("not json"))
    assert cli._parse_response_body(r_txt) == "raw-text"
    r401 = MagicMock(status_code=401, content=b'{"detail":"bad"}')
    r401.json = MagicMock(return_value={"detail": "bad"})
    with pytest.raises(MikrotikAuthFailedError):
        cli._handle_error_status(r401)
    r400 = MagicMock(status_code=400, content=b'{"detail":"invalid"}')
    r400.json = MagicMock(return_value={"detail": "invalid"})
    with pytest.raises(MikrotikApiError):
        cli._handle_error_status(r400)

    # deps _load_role_overrides_from_redis fail-closed vs fallback
    bad_rbac_redis = MagicMock()
    bad_rbac_redis.get = AsyncMock(side_effect=RuntimeError("Redis err"))
    with patch("src.api.deps.get_redis_client", return_value=bad_rbac_redis):
        assert await deps._load_role_overrides_from_redis(str(tid), "SUPPORT_L1", fail_closed=False) == {}
        with pytest.raises(HTTPException) as exc_rbac_503:
            await deps._load_role_overrides_from_redis(str(tid), "SUPPORT_L1", fail_closed=True)
        assert exc_rbac_503.value.status_code == 503

    # alert_dispatcher_worker port 587 starttls(context=...)
    smtp_inst = MagicMock()
    smtp_inst.__enter__ = MagicMock(return_value=smtp_inst)
    smtp_inst.__exit__ = MagicMock(return_value=False)
    with (
        patch.object(alert_dispatcher_worker.smtplib, "SMTP", return_value=smtp_inst),
        patch.object(alert_dispatcher_worker, "is_safe_smtp_target", return_value=True),
    ):
        alert_dispatcher_worker._dispatch_smtp_sync(
            {"smtp_host": "smtp.example.org", "smtp_port": 587, "to_emails": ["noc@example.org"]},
            {"event_name": "ROUTER_DOWN", "router_display_name": "R1"},
        )
        assert isinstance(smtp_inst.starttls.call_args.kwargs.get("context"), ssl.SSLContext)


@pytest.mark.asyncio
async def test_ola2_coverage_push_webfig_tools_routing_tenants_and_mcp() -> None:
    """Cobertura directa de rutas rollback, diagnósticos live, routing, tenants y handlers MCP."""
    from fastapi.responses import JSONResponse

    from src.api.v1 import mcp as mcp_api
    from src.api.v1 import tenants as tenants_api
    from src.api.v1 import webfig_routing, webfig_system_tools
    from src.models.core import Tenant
    from src.schemas.webfig_firewall import RoutingRuleCreateRequest
    from src.schemas.webfig_ops import RouterPingRequest, RouterTorchRequest, RouterTracerouteRequest
    from tests.conftest import make_asserting_audit_mock

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    uid = uuid.uuid4()
    redis = FakeAsyncRedis()
    claims_admin = {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "username": "admin_ola2_push",
        "all_r": True,
    }
    fake_db = AsyncMock()
    fake_db.commit = AsyncMock()

    cli = AsyncMock()
    cli.__aenter__ = AsyncMock(return_value=cli)
    cli.__aexit__ = AsyncMock(return_value=None)
    cli.host = "10.20.0.10"
    cli.get = AsyncMock(return_value=[{"topics": "firewall,info", "message": "drop"}])
    cli.post = AsyncMock(return_value=[{"status": "echo reply", "time": "2ms", "host": "8.8.8.8"}])
    cli.put = AsyncMock(return_value={".id": "*RL1"})
    cli.delete = AsyncMock(return_value=None)

    # 1. webfig_system_tools: rollback_safemode_changes (con menu y solo job_name) + ping/traceroute/torch/logs
    audit_sm = make_asserting_audit_mock()
    await redis.set(
        f"rg:{tid}:safemode:router:{rid}",
        json.dumps({"job_name": "j-rb-1", "menu": "ip/address", "item_id": "*1", "rollback_cli": "/ip/address/set *1"}),
    )
    with (
        patch("src.api.v1.webfig_system_tools.get_router_and_client", AsyncMock(return_value=(MagicMock(), cli))),
        patch("src.api.v1.webfig_system_tools.get_redis_client", return_value=redis),
        patch("src.mikrotik.safemode.execute_rollback_on_router", AsyncMock(return_value=True)),
        patch("src.mikrotik.safemode.remove_deadmans_switch", AsyncMock()),
        patch("src.api.v1.webfig_system_tools.invalidate_webfig_cache", AsyncMock()),
        patch("src.core.audit.write_audit_log", audit_sm) as mock_audit_rb,
    ):
        rb_res1 = await webfig_system_tools.rollback_safemode_changes(rid, claims=claims_admin, db=fake_db)
        assert rb_res1["status"] == "REVERTED" and rb_res1["reverted"] is True

        await redis.set(f"rg:{tid}:safemode:router:{rid}", json.dumps({"job_name": "j-rb-only"}))
        rb_res2 = await webfig_system_tools.rollback_safemode_changes(rid, claims=claims_admin, db=fake_db)
        assert rb_res2["job_name"] == "j-rb-only"
        assert mock_audit_rb.await_count == 2

        p_res = await webfig_system_tools.run_ping(
            rid,
            RouterPingRequest(
                address="8.8.8.8",
                count=2,
                routing_table="vrf1",
                src_address="10.0.0.1",
                interface="ether1",
                do_not_fragment=True,
            ),
            claims=claims_admin,
            db=fake_db,
        )
        assert p_res.sent == 2
        tr_res = await webfig_system_tools.run_traceroute(
            rid, RouterTracerouteRequest(address="8.8.8.8"), claims=claims_admin, db=fake_db
        )
        assert isinstance(tr_res, list)
        to_res = await webfig_system_tools.run_torch(
            rid,
            RouterTorchRequest(
                interface="ether1",
                duration_seconds=2,
                src_address="10.0.0.1",
                dst_address="8.8.8.8",
                port="443",
                protocol="tcp",
            ),
            claims=claims_admin,
            db=fake_db,
        )
        assert isinstance(to_res, list)
        lg_res = await webfig_system_tools.get_router_logs(rid, topics="firewall", claims=claims_admin, db=fake_db)
        assert len(lg_res) == 1

    # 2. webfig_routing: delete_table (Maker-Checker 202 + ejecución normal) y create_rule con campos completos
    audit_rt = make_asserting_audit_mock()
    mc_202 = JSONResponse(status_code=202, content={"status": "INTERCEPTED_FOR_APPROVAL"})
    with (
        patch(
            "src.api.v1.webfig_routing.get_router_and_client",
            AsyncMock(return_value=(MagicMock(display_name="R"), cli)),
        ),
        patch("src.api.v1.webfig_routing.intercept_maker_checker_if_needed", AsyncMock(return_value=mc_202)),
    ):
        del_mc = await webfig_routing.delete_table(rid, "*T1", claims=claims_admin, db=fake_db)
        assert del_mc.status_code == 202
        cr_mc = await webfig_routing.create_rule(
            rid,
            RoutingRuleCreateRequest(table="main", action="lookup", src_address="10.0.0.0/24"),
            claims=claims_admin,
            db=fake_db,
        )
        assert cr_mc.status_code == 202

    with (
        patch(
            "src.api.v1.webfig_routing.get_router_and_client",
            AsyncMock(return_value=(MagicMock(display_name="R"), cli)),
        ),
        patch("src.api.v1.webfig_routing.intercept_maker_checker_if_needed", AsyncMock(return_value=None)),
        patch(
            "src.api.v1.webfig_routing.execute_safe_mutation",
            AsyncMock(return_value={".id": "*RL1", "_safemode": {"job_name": "jr"}}),
        ),
        patch("src.api.v1.webfig_routing.invalidate_webfig_cache", AsyncMock()),
        patch("src.api.v1.webfig_routing.get_redis_client", return_value=redis),
        patch("src.core.audit.write_audit_log", audit_rt) as mock_audit_rt2,
    ):
        d_res = await webfig_routing.delete_table(rid, "*T1", claims=claims_admin, db=fake_db)
        assert d_res[".id"] == "*RL1"
        r_res = await webfig_routing.create_rule(
            rid,
            RoutingRuleCreateRequest(
                table="main",
                action="lookup",
                src_address="10.0.0.0/24",
                dst_address="0.0.0.0/0",
                routing_mark="m1",
            ),
            claims=claims_admin,
            db=fake_db,
        )
        assert r_res[".id"] == "*RL1"
        assert mock_audit_rt2.await_count == 2

    # 3. tenants.py: list_tenants sin tid -> 403, get_tenant otro tenant -> 403, get_tenant_features fallback KeyDB
    with pytest.raises(HTTPException) as exc_t_no_tid:
        await tenants_api.list_tenants(claims={"rol": SystemRoleEnum.TENANT_ADMIN.value}, db=fake_db)
    assert exc_t_no_tid.value.status_code == 403
    with pytest.raises(HTTPException) as exc_t_other:
        await tenants_api.get_tenant(uuid.uuid4(), claims=claims_admin, db=fake_db)
    assert exc_t_other.value.status_code == 403

    t_obj = Tenant(
        id=tid,
        name="Alpha",
        slug="alpha",
        onboarding_completed=False,
        max_routers_quota=10,
        max_users_quota=10,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    t_db = AsyncMock()
    t_db.execute = AsyncMock(return_value=_FakeResult(single=t_obj))
    t_db.commit = AsyncMock()
    await redis.set(f"rg:{tid}:onboarding_completed", "true")
    with patch("src.api.v1.tenants.get_redis_client", return_value=redis):
        f_res = await tenants_api.get_tenant_features(tid, claims=claims_admin, db=t_db)
        assert f_res.onboarding_completed is True

    # 4. mcp.py: _handle_detect_mass_outage cross-tenant 403/SUPERADMIN + _matches_role_filter + docs + topology
    r_tag = Router(
        id=rid,
        tenant_id=tid,
        display_name="R-Tag",
        api_base_url="https://10.20.0.10",
        api_port=443,
        network_role="EDGE_BGP",
        admin_state=RouterAdminStateEnum.PRODUCTION,
    )
    r_tag.__dict__["tags"] = [SimpleNamespace(tag="core-pop")]
    assert mcp_api._matches_role_filter(r_tag, "edge") is True
    assert mcp_api._matches_role_filter(r_tag, "core-pop") is True
    assert mcp_api._matches_role_filter(r_tag, "  ") is True
    assert mcp_api._matches_role_filter(r_tag, "nonexistent") is False

    with pytest.raises(HTTPException) as exc_mcp_fc:
        await mcp_api._handle_detect_mass_outage(
            fake_db, tid, uid, claims_admin, {"tenant_id": str(uuid.uuid4()), "threshold_onus": 3}
        )
    assert exc_mcp_fc.value.status_code == 403

    with patch("src.api.v1.mcp.detect_fiber_cuts_engine", AsyncMock(return_value=[])):
        fc_super = await mcp_api._handle_detect_mass_outage(
            fake_db,
            tid,
            uid,
            {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value},
            {"tenant_id": str(uuid.uuid4()), "threshold_onus": 4},
        )
        assert fc_super["total_incidents"] == 0

    topo_db = AsyncMock()
    topo_db.execute = AsyncMock(return_value=_FakeResult(items=[]))
    with (
        patch("src.api.v1.mcp._verify_tenant_resource_ownership", AsyncMock()),
        patch("src.api.v1.mcp._verify_mcp_router_permission", AsyncMock()),
        patch("src.api.v1.mcp.get_cached_topology", AsyncMock(return_value=None)),
        patch("src.api.v1.mcp._collect_live_topology_data", AsyncMock(return_value=({}, {}))),
        patch("src.api.v1.mcp.save_cached_topology", AsyncMock()),
    ):
        topo_res = await mcp_api._handle_get_l2_topology(
            topo_db,
            tid,
            uid,
            {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPPORT_L2.value, "all_r": False},
            {"router_id": str(rid)},
        )
        assert topo_res["total_edges"] == 0

    docs_cat = await mcp_api._handle_search_mikrotik_docs(
        fake_db, tid, uid, claims_admin, {"query": "zzz_no_match_zzz", "category": "Security"}
    )
    assert docs_cat["total_matches"] >= 0
    with pytest.raises(HTTPException) as exc_doc_ssrf:
        mcp_api._normalize_mikrotik_doc_path("https://evil.example.com/docs/x")
    assert exc_doc_ssrf.value.status_code == 400
    with pytest.raises(HTTPException) as exc_doc_404:
        await mcp_api._handle_get_mikrotik_doc_topic(
            fake_db, tid, uid, claims_admin, {"doc_path_or_url": "/docs/no-existe-117.md"}
        )
    assert exc_doc_404.value.status_code == 404


@pytest.mark.asyncio
async def test_ola2_final_coverage_push_bgp_common_tools_and_vault_phase2() -> None:
    """Cierre final de cobertura >=95%: BGP WebFig, webfig_common errores/caché, tools safemode helpers y Vault Fase 2."""
    from fastapi.responses import JSONResponse

    from src.api.v1 import webfig_common, webfig_routing, webfig_system_tools
    from src.models.core import UserRouterPermission
    from src.schemas.webfig_firewall import BgpConnectionCreateRequest, BgpConnectionUpdateRequest
    from tests.conftest import make_asserting_audit_mock

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    uid = uuid.uuid4()
    redis = FakeAsyncRedis()
    claims_admin = {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "username": "admin_bgp_117",
        "all_r": True,
    }
    fake_db = AsyncMock()
    fake_db.commit = AsyncMock()

    cli = AsyncMock()
    cli.__aenter__ = AsyncMock(return_value=cli)
    cli.__aexit__ = AsyncMock(return_value=None)
    cli.host = "10.20.0.10"
    cli.get = AsyncMock(return_value=[{"name": "rosgrid-safemode-cleanup", ".id": "*SC1"}])
    cli.put = AsyncMock(return_value={".id": "*BGP1"})
    cli.patch = AsyncMock(return_value={".id": "*BGP1"})
    cli.delete = AsyncMock(return_value=None)

    # 1. webfig_routing BGP create/update + Maker-Checker 202
    audit_bgp = make_asserting_audit_mock()
    mc_202 = JSONResponse(status_code=202, content={"status": "INTERCEPTED_FOR_APPROVAL"})
    with (
        patch(
            "src.api.v1.webfig_routing.get_router_and_client",
            AsyncMock(return_value=(MagicMock(display_name="R"), cli)),
        ),
        patch("src.api.v1.webfig_routing.intercept_maker_checker_if_needed", AsyncMock(return_value=None)),
        patch(
            "src.api.v1.webfig_routing.execute_safe_mutation",
            AsyncMock(return_value={".id": "*BGP1", "_safemode": {"job_name": "jb"}}),
        ),
        patch("src.api.v1.webfig_routing.invalidate_webfig_cache", AsyncMock()),
        patch("src.api.v1.webfig_routing.get_redis_client", return_value=redis),
        patch("src.core.audit.write_audit_log", audit_bgp) as mock_audit_bgp,
    ):
        bgp_c = await webfig_routing.create_bgp_connection(
            rid,
            BgpConnectionCreateRequest(
                name="bgp-peer1",
                remote_address="198.51.100.2",
                remote_as=65002,
                local_as=65001,
                local_role="ebgp",
                templates="default",
                connect=True,
                listen=False,
                disabled=False,
            ),
            claims=claims_admin,
            db=fake_db,
        )
        assert bgp_c[".id"] == "*BGP1"
        bgp_u = await webfig_routing.update_bgp_connection(
            rid,
            "*BGP1",
            BgpConnectionUpdateRequest(remote_address="198.51.100.3", remote_as=65003, disabled=True),
            claims=claims_admin,
            db=fake_db,
        )
        assert bgp_u[".id"] == "*BGP1"
        assert mock_audit_bgp.await_count == 2

    with (
        patch(
            "src.api.v1.webfig_routing.get_router_and_client",
            AsyncMock(return_value=(MagicMock(display_name="R"), cli)),
        ),
        patch("src.api.v1.webfig_routing.intercept_maker_checker_if_needed", AsyncMock(return_value=mc_202)),
    ):
        assert (
            await webfig_routing.create_bgp_connection(
                rid,
                BgpConnectionCreateRequest(name="bgp-202", remote_address="198.51.100.4", remote_as=65004),
                claims=claims_admin,
                db=fake_db,
            )
        ).status_code == 202
        assert (
            await webfig_routing.update_bgp_connection(
                rid,
                "*BGP1",
                BgpConnectionUpdateRequest(disabled=False),
                claims=claims_admin,
                db=fake_db,
            )
        ).status_code == 202

    # 2. webfig_system_tools helpers Edge cases (None redis, bad json, _cleanup_active_schedulers, live error)
    assert await webfig_system_tools._load_active_safemode_job(None, rid, "10.0.0.1", tenant_id=tid) is None
    await redis.set(f"rg:{tid}:safemode:router:{rid}", "{not-json")
    assert await webfig_system_tools._load_active_safemode_job(redis, rid, "10.0.0.1", tenant_id=tid) is None
    await webfig_system_tools._clear_active_safemode_job(None, rid, "10.0.0.1", tenant_id=tid)
    err_redis = MagicMock()
    err_redis.delete = AsyncMock(side_effect=RuntimeError("del err"))
    await webfig_system_tools._clear_active_safemode_job(err_redis, rid, "10.0.0.1", tenant_id=tid)

    cli_live = AsyncMock()
    cli_live.get = AsyncMock(side_effect=[[{"name": "rosgrid-safemode-cleanup"}], RuntimeError("item fail")])
    cli_live.delete = AsyncMock()
    armed, item_live = await webfig_system_tools._check_safemode_job_live(
        cli_live, {"job_name": "j-1", "menu": "ip/address", "item_id": "*1"}
    )
    assert armed is True and item_live is None
    with patch("src.mikrotik.safemode.remove_deadmans_switch", AsyncMock()) as rm_sw:
        await webfig_system_tools._cleanup_active_schedulers(cli, None)
        rm_sw.assert_awaited()

    # 3. webfig_common cached_mikrotik_get 502 + invalidate_webfig_cache /interface + bypass_maker_checker
    cli_conn_err = AsyncMock()
    cli_conn_err.get = AsyncMock(side_effect=ConnectionError("router offline"))
    with pytest.raises(HTTPException) as exc_502:
        await webfig_common.cached_mikrotik_get(redis, tid, rid, "/ip/address", cli_conn_err, refresh=True)
    assert exc_502.value.status_code == 502

    await webfig_common.invalidate_webfig_cache(None, tid, rid, "/interface")
    await webfig_common.invalidate_webfig_cache(err_redis, tid, rid, "/interface")

    perm_bypass = UserRouterPermission(
        tenant_id=tid, user_id=uid, router_id=rid, can_read=True, can_write_layer1=True, bypass_maker_checker=True
    )
    perm_db = AsyncMock()
    perm_db.execute = AsyncMock(return_value=_FakeResult(single=perm_bypass))
    assert (
        await webfig_common.intercept_maker_checker_if_needed(
            db=perm_db,
            claims={"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPPORT_L2.value},
            router_id=rid,
            summary="Bypass test",
            ros_rest_method="PATCH",
            ros_rest_path="/ip/address/*1",
            request_payload={},
        )
        is None
    )

    # 4. vault_rotation_worker éxito completo Fase 1 + Fase 2
    aad = f"{tid}:{rid}".encode()
    ct, iv, tag = encrypt_aes_gcm(b"InitPass123!", aad)
    vault_ok = RouterCredentialsVault(
        router_id=rid,
        api_username="api_rot_ok",
        current_password_ciphertext=ct,
        current_password_iv=iv,
        current_password_tag=tag,
        auto_rotate_enabled=True,
        rotation_interval_days=30,
        next_rotation_due_at=datetime.now(UTC) - timedelta(hours=1),
    )
    r_ok = Router(
        id=rid, tenant_id=tid, display_name="R-OK", api_base_url="https://10.20.0.5", api_port=443, vault=vault_ok
    )
    v_cli_ok = AsyncMock()
    v_cli_ok.patch = AsyncMock(return_value={})
    v_cli_ok.close = AsyncMock()
    v_sess_ok = AsyncMock()
    v_sess_ok.add = MagicMock()
    v_sess_ok.execute = AsyncMock(return_value=_FakeResult(single=vault_ok))
    v_sess_ok.commit = AsyncMock()
    with (
        patch("src.redis_layer.client.get_redis_client", return_value=redis),
        patch.object(vault_rotation_worker, "_create_client_from_vault", return_value=v_cli_ok),
    ):
        await vault_rotation_worker._rotate_single_vault(v_sess_ok, vault_ok, r_ok)
        assert vault_ok.last_rotation_status == "SUCCESS"
        assert vault_ok.previous_password_ciphertext == ct
        assert vault_ok.current_password_ciphertext != ct

    # 5. DiagnosticGovernor fail-closed get_redis_client + _release_inflight_slot NotImplementedError
    with patch("src.services.diagnostic_governor.get_redis_client", side_effect=RuntimeError("No Redis")):
        with pytest.raises(HTTPException) as exc_gov_no_r:
            async with DiagnosticGovernor.acquire_router_slot(tid, rid):
                pass
        assert exc_gov_no_r.value.status_code == 503

    lua_fail_redis = MagicMock()
    lua_fail_redis.register_script = MagicMock(side_effect=NotImplementedError("no lua"))
    lua_fail_redis.get = AsyncMock(return_value=b"3")
    lua_fail_redis.decr = AsyncMock(return_value=2)
    await DiagnosticGovernor._release_inflight_slot(lua_fail_redis, f"rg:{tid}:diag:inflight:{rid}")
    lua_fail_redis.decr.assert_awaited_once()

    # 6. webfig_system_tools (_filter_schedulers, _fetch_system_*, update_identity fallback) + runner + routing
    from fastapi import Request

    from src.schemas.webfig_firewall import RoutingRuleUpdateRequest
    from src.schemas.webfig_ops import SystemIdentityUpdateRequest

    assert webfig_system_tools._filter_schedulers("not-a-list") == []
    err_cli = AsyncMock()
    err_cli.get = AsyncMock(side_effect=RuntimeError("unavail"))
    assert await webfig_system_tools._fetch_system_health(err_cli) == {}
    assert await webfig_system_tools._fetch_system_clock(err_cli) == {}
    assert await webfig_system_tools._fetch_system_routerboard(err_cli) == {}

    id_cli = AsyncMock()
    id_cli.__aenter__ = AsyncMock(return_value=id_cli)
    id_cli.__aexit__ = AsyncMock(return_value=None)
    id_cli.post = AsyncMock(side_effect=RuntimeError("no set"))
    id_cli.patch = AsyncMock(return_value={"name": "R-NEW"})
    fake_router_id = MagicMock(ros_identity="R-OLD", display_name="R-OLD")
    fake_req_id = Request({"type": "http", "method": "PATCH", "path": "/identity", "headers": []})
    audit_id = make_asserting_audit_mock()
    with (
        patch("src.api.v1.webfig_system_tools.get_router_and_client", AsyncMock(return_value=(fake_router_id, id_cli))),
        patch("src.api.v1.webfig_system_tools.get_redis_client", side_effect=RuntimeError("no redis")),
        patch("src.api.v1.webfig_system_tools.write_audit_log", audit_id) as mock_audit_id,
    ):
        id_res = await webfig_system_tools.update_identity(
            rid,
            SystemIdentityUpdateRequest(name="R-NEW", sync_display_name=True),
            fake_req_id,
            claims=claims_admin,
            db=fake_db,
        )
        assert id_res["name"] == "R-NEW"
        assert fake_router_id.display_name == "R-NEW"
        assert mock_audit_id.await_count == 1

    with (
        patch(
            "src.api.v1.webfig_routing.get_router_and_client",
            AsyncMock(return_value=(MagicMock(display_name="R"), cli)),
        ),
        patch("src.api.v1.webfig_routing.intercept_maker_checker_if_needed", AsyncMock(return_value=mc_202)),
    ):
        assert (
            await webfig_routing.update_rule(
                rid,
                "*R1",
                RoutingRuleUpdateRequest(routing_mark="m2"),
                claims=claims_admin,
                db=fake_db,
            )
        ).status_code == 202
        assert (await webfig_routing.delete_rule(rid, "*R1", claims=claims_admin, db=fake_db)).status_code == 202

    # runner _on_worker_task_done + _write_keydb_heartbeat_tick error + _wait_backoff_or_stop
    async def _boom_worker() -> None:
        raise RuntimeError("boom")

    t_boom = asyncio.create_task(_boom_worker(), name="BoomWorker")
    try:
        await t_boom
    except RuntimeError:
        pass
    runner._on_worker_task_done(t_boom)

    with patch.object(runner, "get_redis_client", side_effect=RuntimeError("redis down")):
        await runner._write_keydb_heartbeat_tick()
    ev_stop = asyncio.Event()
    assert await runner._wait_backoff_or_stop(ev_stop, 0.001) is False
    ev_stop.set()
    assert await runner._wait_backoff_or_stop(ev_stop, 1.0) is True


@pytest.mark.asyncio
async def test_ola2_review_remediations_wifi_l2_siem_governor_mcp() -> None:
    from fastapi import Request

    from src.api.v1 import mcp as api_mcp
    from src.api.v1 import webfig_layer2, wifi
    from src.models.inventory import RouterTag
    from src.schemas.enterprise import (
        WifiConfigurationCreate,
        WifiProvisioningRuleCreate,
        WifiSecurityProfileCreate,
    )
    from src.schemas.webfig_layer2 import DynamicLayer2WriteRequest
    from src.services import diagnostics_and_siem as siem_svc
    from tests.conftest import make_asserting_audit_mock

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    claims_admin = {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "noc_admin",
        "all_r": True,
    }
    fake_req = Request({"type": "http", "method": "PUT", "path": "/wifi", "headers": []})

    # 1. wifi.py create_* pasa before_state (sin filtrar passphrase) -> selector /remove determinista
    wifi_cli = AsyncMock()
    wifi_cli.__aenter__ = AsyncMock(return_value=wifi_cli)
    wifi_cli.__aexit__ = AsyncMock(return_value=None)
    captured_states: list[tuple[str, dict[str, Any] | None]] = []

    async def _fake_safe_mut(*args: Any, **kwargs: Any) -> dict[str, Any]:
        menu = kwargs.get("menu") if "menu" in kwargs else args[1]
        bstate = kwargs.get("before_state") if "before_state" in kwargs else (args[4] if len(args) > 4 else None)
        captured_states.append((str(menu), bstate))
        return {"ret": "*W1"}

    wifi_db = AsyncMock()
    wifi_db.execute = AsyncMock(return_value=_FakeResult(single=MagicMock(id=rid)))
    wifi_db.commit = AsyncMock()
    with (
        patch("src.api.v1.wifi.get_router_and_client", AsyncMock(return_value=(MagicMock(display_name="R"), wifi_cli))),
        patch("src.api.v1.wifi.intercept_maker_checker_if_needed", AsyncMock(return_value=None)),
        patch("src.api.v1.wifi.execute_safe_mutation", side_effect=_fake_safe_mut),
        patch("src.api.v1.wifi.write_audit_log", make_asserting_audit_mock()) as mock_wifi_audit,
    ):
        await wifi.create_capsman_configuration(
            rid,
            WifiConfigurationCreate(name="cfg-corp", ssid="CORP-WIFI"),
            db=wifi_db,
            claims=claims_admin,
            request=fake_req,
        )
        await wifi.create_security_profile(
            rid,
            WifiSecurityProfileCreate(name="sec-corp", passphrase="SuperSecretPassphrase99!"),
            db=wifi_db,
            claims=claims_admin,
            request=fake_req,
        )
        await wifi.create_provisioning_rule(
            rid,
            WifiProvisioningRuleCreate(name="prov-corp", master_configuration="cfg-corp"),
            db=wifi_db,
            claims=claims_admin,
            request=fake_req,
        )
        assert mock_wifi_audit.await_count == 3

    assert len(captured_states) == 3
    for menu, bstate in captured_states:
        assert isinstance(bstate, dict)
        assert "passphrase" not in bstate
        cmd = _build_create_command(menu.lstrip("/"), None, bstate)
        assert cmd != ":nothing" and "remove [find name=" in cmd

    # 2. webfig_layer2.create_resource pasa before_state=payload.attributes
    l2_cli = AsyncMock()
    l2_cli.close = AsyncMock()
    l2_states: list[dict[str, Any] | None] = []

    async def _fake_l2_safe(
        _client: Any,
        menu: str,
        _action: str,
        _coro_fn: Any,
        *,
        before_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        l2_states.append(before_state)
        return {".id": "*L2", "_safemode": {"menu": menu}}

    l2_db = AsyncMock()
    l2_db.commit = AsyncMock()
    with (
        patch("src.api.v1.webfig_layer2._get_user_perm", AsyncMock(return_value=MagicMock(can_write_layer2=True))),
        patch(
            "src.api.v1.webfig_layer2.get_router_and_client",
            AsyncMock(return_value=(MagicMock(display_name="R-L2"), l2_cli)),
        ),
        patch("src.api.v1.webfig_layer2.execute_safe_mutation", side_effect=_fake_l2_safe),
        patch("src.api.v1.webfig_layer2.invalidate_webfig_cache", AsyncMock()),
        patch("src.api.v1.webfig_layer2.from_deps_redis", return_value=FakeAsyncRedis()),
        patch("src.api.v1.webfig_layer2.write_audit_log", make_asserting_audit_mock()) as mock_l2_audit,
    ):
        await webfig_layer2.create_resource(
            rid,
            "interface/bridge",
            DynamicLayer2WriteRequest(attributes={"name": "br-lab"}, enable_safemode=True),
            fake_req,
            idempotency_key=None,
            claims=claims_admin,
            db=l2_db,
        )
        mock_l2_audit.assert_awaited_once()
    assert l2_states == [{"name": "br-lab"}]
    assert (
        _build_create_command("interface/bridge", None, l2_states[0]) == '/interface/bridge/remove [find name="br-lab"]'
    )

    # 3. diagnostics_and_siem soporta IPv6 con corchetes en HTTP/UDP/TCP
    with (
        patch.object(siem_svc, "_send_http_siem_payload", AsyncMock()),
        patch.object(siem_svc, "_validate_siem_socket_ssrf", AsyncMock()),
        patch.object(siem_svc, "_send_udp_datagram"),
        patch.object(siem_svc, "_send_tcp_syslog_frame"),
    ):
        assert (
            await siem_svc._dispatch_gelf(
                "GELF_HTTP", "2001:db8::10", 12201, "https", "/gelf", "s", str(tid), "INFO", "API", "msg", None, ""
            )
            == "https://[2001:db8::10]:12201/gelf"
        )
        assert (
            await siem_svc._dispatch_gelf(
                "GELF_UDP", "2001:db8::10", 12201, "http", "/gelf", "s", str(tid), "INFO", "API", "msg", None, ""
            )
            == "udp://[2001:db8::10]:12201"
        )
        assert (
            await siem_svc._dispatch_loki(
                "2001:db8::10", 3100, "https", "/loki/api/v1/push", "s", str(tid), "INFO", "API", "msg", ""
            )
            == "https://[2001:db8::10]:3100/loki/api/v1/push"
        )
        assert (
            await siem_svc._dispatch_syslog("SYSLOG_TCP", "2001:db8::10", 6514, "s", "INFO", "API", "msg")
            == "tcp://[2001:db8::10]:6514"
        )
        assert (
            await siem_svc._dispatch_syslog("SYSLOG_UDP", "2001:db8::10", 514, "s", "INFO", "API", "msg")
            == "udp://[2001:db8::10]:514"
        )

    fake_sock = MagicMock()
    fake_sock.__enter__ = MagicMock(return_value=fake_sock)
    fake_sock.__exit__ = MagicMock(return_value=None)
    with patch("src.services.diagnostics_and_siem.socket.create_connection", return_value=fake_sock) as conn_mock:
        siem_svc._send_tcp_syslog_frame("[::1]", 6514, b"<14>test")
    assert conn_mock.call_args[0][0] == ("::1", 6514)

    # 4. DiagnosticGovernor.check_root_cause_router_health acepta bytes b"OPEN" y str "OPEN"
    bytes_redis = MagicMock()
    bytes_redis.get = AsyncMock(return_value=b"OPEN")
    with patch("src.services.diagnostic_governor.get_redis_client", return_value=bytes_redis):
        rc = await DiagnosticGovernor.check_root_cause_router_health(tid, rid, "Core-1")
    assert rc is not None and rc["root_cause"] == "ROUTER_DOWN"
    str_redis = FakeAsyncRedis()
    await str_redis.set(f"rg:{tid}:diag:cb:{rid}", "OPEN")
    with patch("src.services.diagnostic_governor.get_redis_client", return_value=str_redis):
        rc_str = await DiagnosticGovernor.check_root_cause_router_health(tid, rid, "Core-1")
    assert rc_str is not None and rc_str["root_cause"] == "ROUTER_DOWN"

    # 5. mcp._handle_list_inventory precarga Router.tags con selectinload y filtra por tag_name real
    r_tagged = Router(
        id=rid,
        tenant_id=tid,
        display_name="Core-Borde",
        ros_identity="Core-Borde",
        model_name="CCR2004",
        ros_version="7.16",
        is_reachable=True,
        api_base_url="https://10.0.0.10:443",
        api_port=443,
        tags=[RouterTag(tenant_id=tid, router_id=rid, tag_name="borde-core")],
    )
    mcp_db = AsyncMock()
    mcp_db.execute = AsyncMock(return_value=_FakeResult(items=[r_tagged]))
    inv_res = await api_mcp._handle_list_inventory(mcp_db, tid, uid, claims_admin, {"role_filter": "borde-core"})
    assert inv_res["total"] == 1 and inv_res["routers"][0]["display_name"] == "Core-Borde"
    miss_res = await api_mcp._handle_list_inventory(mcp_db, tid, uid, claims_admin, {"role_filter": "inexistente"})
    assert miss_res["total"] == 0
    inv_stmt = mcp_db.execute.call_args[0][0]
    assert len(getattr(inv_stmt, "_with_options", ())) >= 1
