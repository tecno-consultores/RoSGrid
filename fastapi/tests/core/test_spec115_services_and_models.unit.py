# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias integrales del Hito 30.43 / Spec 115 para core, mikrotik, servicios, modelos y migración 0019."""

from __future__ import annotations

import asyncio
import importlib.util
import ipaddress
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from src.core.config import Settings
from src.core.crypto import encrypt_aes_gcm
from src.core.ssrf import (
    _is_ip_allowed_by_cidrs,
    _is_ip_safe,
    is_safe_outbound_url_async,
    is_safe_smtp_target_async,
    verify_router_host_ssrf,
    verify_router_host_ssrf_async,
)
from src.main import _is_dev_environment, _verify_metrics_scrape_token, create_app
from src.mikrotik.client import MikrotikRestClient, _TOFUStreamWrapper
from src.mikrotik.ssl_tofu import (
    MikrotikClientError,
    MikrotikSSLFingerprintMismatchError,
    compute_der_sha256_fingerprint,
    extract_peer_ssl_fingerprint,
)
from src.mikrotik.vault_client import MissingRouterVaultError, create_client_from_vault
from src.models import (
    ApprovalStatusEnum,
    BandwidthProfile,
    Router,
    RouterCredentialsVault,
    SubscriberDevice,
    TenantCustomRole,
    TenantRbacRoleOverride,
)
from src.models.ipam import FiberCutIncident, IPAMAddress, IPAMPrefix, IPAMVrf, OpticalBox
from src.redis_layer.zero_metrics_monitor import write_monitoring_state_pipeline
from src.schemas.cve import CveItem
from src.schemas.diagnostics_siem import DiagnosticBundleRequest, SiemForwarderConfigUpdateRequest
from src.schemas.inventory import validate_router_target_url
from src.services.cve_matcher import (
    _merge_single_nvd_cve,
    _parse_mikrotik_rss,
    _parse_nvd_item,
    is_version_affected,
    load_cve_catalog,
    parse_ros_version,
    sync_cve_catalog,
)
from src.services.diagnostic_governor import DiagnosticGovernor
from src.services.diagnostics_and_siem import (
    _BACKEND_LOG_RING_BUFFER,
    _collect_sanitized_Artifacts,
    _dispatch_syslog,
    _load_raw_siem_config,
    _validate_siem_socket_ssrf,
    append_diagnostic_log_line,
    update_siem_forwarder_config,
)
from src.services.topology_l2 import process_topology_graph
from tests.conftest import FakeAsyncRedis


def test_config_trusted_proxies_and_vault_key_validation() -> None:
    """Valida defaults acotados de ROSGRID_TRUSTED_PROXIES y validación Base64-32B solo fuera de dev/test."""
    s_default = Settings(ROSGRID_ENV="qa_test")
    assert s_default.ROSGRID_TRUSTED_PROXIES == ["127.0.0.0/8", "::1/128", "172.16.0.0/12"]

    s_test_synthetic = Settings(
        ROSGRID_ENV="test",
        ROSGRID_MASTER_VAULT_KEY="synthetic-non-base64-key-for-unit-tests",
    )
    assert s_test_synthetic.ROSGRID_ENV == "test"

    with pytest.raises(ValueError, match="ROSGRID_MASTER_VAULT_KEY"):
        Settings(
            ROSGRID_ENV="staging",
            ROSGRID_MASTER_VAULT_KEY="not-base64-key",
            ROSGRID_JWT_SECRET_KEY="x" * 40,
            ROSGRID_CSRF_HMAC_SECRET="y" * 40,
        )


def test_main_dev_detection_and_metrics_scrape_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica deshabilitación de OpenAPI en producción y protección de /metrics por Bearer token."""
    assert _is_dev_environment("development") is True
    assert _is_dev_environment("qa_unit") is True
    assert _is_dev_environment("production") is False

    from src import main as main_mod

    monkeypatch.setattr(main_mod.settings, "ROSGRID_ENV", "production")
    monkeypatch.setattr(main_mod.settings, "ROSGRID_PROMETHEUS_SCRAPE_TOKEN", None)
    prod_app = create_app()
    assert prod_app.docs_url is None
    assert prod_app.redoc_url is None
    assert prod_app.openapi_url is None

    with pytest.raises(HTTPException) as exc_missing:
        _verify_metrics_scrape_token(None)
    assert exc_missing.value.status_code == 401

    monkeypatch.setattr(main_mod.settings, "ROSGRID_PROMETHEUS_SCRAPE_TOKEN", "scrape-secret-123")
    with pytest.raises(HTTPException) as exc_bad:
        _verify_metrics_scrape_token("Bearer wrong-token")
    assert exc_bad.value.status_code == 401
    _verify_metrics_scrape_token("Bearer scrape-secret-123")


@pytest.mark.asyncio
async def test_ssrf_tunnels_fail_closed_and_router_host_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Valida desencapsulación IPv6, fail-closed en DNS fuera de test/qa y SMTP/router anti-SSRF."""
    assert _is_ip_allowed_by_cidrs(ipaddress.ip_address("10.0.0.1"), ["invalid-cidr", None]) is False  # type: ignore[list-item]
    assert _is_ip_safe(ipaddress.ip_address("::ffff:127.0.0.1"), allow_private_cidrs=[]) is False
    assert _is_ip_safe(ipaddress.ip_address("2002:7f00:0001::1"), allow_private_cidrs=[]) is False
    # Teredo para 127.0.0.1 (~0x7f000001 = 0x80fffffe)
    assert _is_ip_safe(ipaddress.ip_address("2001:0000:0808:0808:0000:0000:80ff:fffe"), allow_private_cidrs=[]) is False

    from src.core import ssrf as ssrf_mod

    monkeypatch.setattr(ssrf_mod.settings, "ROSGRID_ENV", "production")
    with patch("socket.getaddrinfo", side_effect=OSError("DNS unreachable")):
        assert await is_safe_outbound_url_async("https://unreachable.example.com/feed") is False

    loop = asyncio.get_running_loop()
    with patch.object(loop, "getaddrinfo", AsyncMock(return_value=[(2, 1, 6, "", ("93.184.216.34", 587))])):
        assert await is_safe_smtp_target_async("smtp.example.com", 587) is True

    with pytest.raises(ValueError, match="infraestructura interna"):
        verify_router_host_ssrf("rosgrid-db")
    with pytest.raises(ValueError, match="loopback"):
        verify_router_host_ssrf("[64:ff9b::127.0.0.1]", resolve_dns=False)
    assert await is_safe_outbound_url_async("https://[64:ff9b::1]/hook", allow_private_cidrs=[]) is False
    verify_router_host_ssrf("10.20.30.40", resolve_dns=False)

    # Regresión Challenger 2: túneles IPv6 embebidos y 0.0.0.0/8 bloqueados como destino router
    blocked_router_targets = [
        "[64:ff9b:1::127.0.0.1]",
        "[::ffff:0:127.0.0.1]",
        "[64:ff9b::1]",
        "0.0.0.1",
        "[::127.0.0.1]",
        "[::169.254.169.254]",
    ]
    for target_host in blocked_router_targets:
        with pytest.raises(ValueError, match="no permitid"):
            verify_router_host_ssrf(target_host, resolve_dns=False)
        with pytest.raises(ValueError, match="no permitid"):
            await verify_router_host_ssrf_async(target_host, resolve_dns=False)
        with pytest.raises(ValueError, match="no permitid"):
            validate_router_target_url(f"https://{target_host}:443")

    # IPs privadas, CGNAT y túneles IPv6 hacia RFC1918/CGNAT siguen permitidos para routers
    allowed_router_targets = [
        "10.0.0.1",
        "192.168.88.1",
        "172.16.0.1",
        "100.64.0.1",
        "[64:ff9b::10.0.0.1]",
        "[64:ff9b:1::10.0.0.1]",
        "[::ffff:0:10.0.0.1]",
        "[64:ff9b::100.64.0.1]",
    ]
    for allowed_host in allowed_router_targets:
        verify_router_host_ssrf(allowed_host, resolve_dns=False)
        await verify_router_host_ssrf_async(allowed_host, resolve_dns=False)

    # Saliente estricto: allowlist de prefijos de traducción nunca habilita loopback/0.0.0.0/8 ni privadas por defecto
    broad_tunnel_cidrs = ["64:ff9b::/96", "64:ff9b:1::/48", "::ffff:0:0:0/96", "0.0.0.0/8"]
    for blocked_url in (
        "https://[64:ff9b:1::127.0.0.1]/hook",
        "https://[::ffff:0:127.0.0.1]/hook",
        "https://[64:ff9b::1]/hook",
        "https://0.0.0.1/hook",
    ):
        assert await is_safe_outbound_url_async(blocked_url, allow_private_cidrs=broad_tunnel_cidrs) is False
    assert await is_safe_outbound_url_async("https://10.0.0.1/hook", allow_private_cidrs=[]) is False
    assert await is_safe_outbound_url_async("https://100.64.0.1/hook", allow_private_cidrs=[]) is False


@pytest.mark.asyncio
async def test_ssl_tofu_exception_hierarchy_wait_closed_and_preauth_stream() -> None:
    """Valida herencia de MikrotikClientError, timeout wait_closed y verificación DER previa a auth."""
    mismatch = MikrotikSSLFingerprintMismatchError("expected", "observed")
    assert isinstance(mismatch, MikrotikClientError)

    fake_ssl_obj = MagicMock()
    fake_ssl_obj.getpeercert.return_value = b"fake-der-cert"
    fake_writer = MagicMock()
    fake_writer.get_extra_info.return_value = fake_ssl_obj
    fake_writer.close = MagicMock()
    fake_writer.wait_closed = AsyncMock(side_effect=TimeoutError("close stalled"))

    with patch("asyncio.open_connection", AsyncMock(return_value=(MagicMock(), fake_writer))):
        fp = await extract_peer_ssl_fingerprint("198.51.100.10", 443)
    assert fp == compute_der_sha256_fingerprint(b"fake-der-cert")

    inner_tls = MagicMock()
    bad_ssl = MagicMock()
    bad_ssl.getpeercert.return_value = b"attacker-der-cert"
    inner_tls.get_extra_info.return_value = bad_ssl
    inner_tls.aclose = AsyncMock()

    inner_tcp = MagicMock()
    inner_tcp.start_tls = AsyncMock(return_value=inner_tls)

    client = MikrotikRestClient(
        host="10.0.0.5",
        port=443,
        username="admin",
        password="secret",
        ssl_pinned_fingerprint="00" * 32,
    )
    wrapper = _TOFUStreamWrapper(inner_tcp, client._verify_der_bytes)
    with pytest.raises(MikrotikSSLFingerprintMismatchError):
        await wrapper.start_tls()
    inner_tls.aclose.assert_awaited_once()


def test_vault_client_factory_and_missing_vault() -> None:
    """create_client_from_vault lanza MissingRouterVaultError sin bóveda y descifra credenciales válidas."""
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    router_no_vault = Router(
        id=rid,
        tenant_id=tid,
        display_name="R-Sin-Vault",
        api_base_url="https://10.10.0.1:443",
        api_port=443,
    )
    router_no_vault.vault = None
    with pytest.raises(MissingRouterVaultError):
        create_client_from_vault(router_no_vault, tid)

    aad = f"{tid}:{rid}".encode()
    ct, iv, tag = encrypt_aes_gcm(b"super-secret-pass", aad)
    vault = RouterCredentialsVault(
        router_id=rid,
        tenant_id=tid,
        api_username="noc-api",
        current_password_ciphertext=ct,
        current_password_iv=iv,
        current_password_tag=tag,
    )
    router_no_vault.vault = vault
    client = create_client_from_vault(router_no_vault, tid)
    assert client.password == "super-secret-pass"
    assert client.username == "noc-api"


@pytest.mark.asyncio
async def test_diagnostic_governor_release_never_goes_negative(fake_redis: FakeAsyncRedis) -> None:
    """_release_inflight_slot jamás decrementa por debajo de 0 ante clave expirada o ausente."""
    key = "rg:t1:diag:inflight:r1"
    await DiagnosticGovernor._release_inflight_slot(fake_redis, key)
    assert await fake_redis.get(key) is None

    await fake_redis.set(key, "1")
    await DiagnosticGovernor._release_inflight_slot(fake_redis, key)
    assert await fake_redis.get(key) is None

    script_mock = AsyncMock(return_value=1)
    lua_cls = type(
        "FakeRedisClient",
        (),
        {"__module__": "redis.asyncio.client", "register_script": lambda _self, _lua: script_mock},
    )
    await DiagnosticGovernor._release_inflight_slot(lua_cls(), key)
    script_mock.assert_awaited_once()


def test_topology_l2_preserves_poe_direction_regardless_of_order() -> None:
    """process_topology_graph conserva estado y potencia PoE aunque el receptor aparezca antes que el PSE."""
    r_non_pse = Router(
        id=uuid.uuid4(),
        display_name="AP-Client",
        ros_identity="AP-Client",
        is_reachable=True,
        api_base_url="https://10.20.0.2:443",
    )
    r_pse = Router(
        id=uuid.uuid4(),
        display_name="SW-PoE",
        ros_identity="SW-PoE",
        is_reachable=True,
        api_base_url="https://10.20.0.1:443",
    )
    neighbors = {
        r_non_pse.id: [
            {"interface": "ether1", "identity": "SW-PoE", "interface-name": "ether5", "discovered-by": "lldp"}
        ],
        r_pse.id: [
            {"interface": "ether5", "identity": "AP-Client", "interface-name": "ether1", "discovered-by": "lldp"}
        ],
    }
    poe_map = {r_pse.id: {"ether5": {"poe-out-status": "delivering-power", "poe-out-power": "14.2"}}}

    topo = process_topology_graph([r_non_pse, r_pse], neighbors, poe_map)
    assert topo.total_edges == 1
    assert topo.edges[0].is_poe_delivering is True
    assert topo.edges[0].poe_power_watts == 14.2


@pytest.mark.asyncio
async def test_cve_matcher_prerelease_catalog_atomicity_and_ssrf(tmp_path: Path, fake_redis: FakeAsyncRedis) -> None:
    """Valida ranking alpha/beta/rc/stable, limpieza de catálogo, NVD bounds sin fallback 7.24.2 y escritura atómica."""
    assert parse_ros_version("7.13alpha1") < parse_ros_version("7.13beta1")  # type: ignore[operator]
    assert parse_ros_version("7.13beta2") < parse_ros_version("7.13rc2")  # type: ignore[operator]
    assert parse_ros_version("7.13rc2") < parse_ros_version("7.13.0")  # type: ignore[operator]
    assert is_version_affected("7.13rc2", ">=7.0.0,<7.13") is True
    assert is_version_affected("7.13", ">=7.0.0,<7.13") is False

    catalog = {c.cve_id: c for c in load_cve_catalog(force_reload=True)}
    for removed in ("CVE-2023-54126", "CVE-2024-27686", "CVE-2026-48695", "CVE-2026-108108", "CVE-2026-98489"):
        assert removed not in catalog
    assert catalog["CVE-2026-89035"].fixed_in_version == "7.24.6"
    assert catalog["CVE-2026-89035"].affected_versions_expr == ">=7.0.0,<7.24.6"

    # RSS sin versión explícita no fabrica 7.24.2
    rss_no_ver = "<rss><channel><item><title>CVE-2026-55555</title><description>Issue in RouterOS v7</description></item></channel></rss>"
    assert all(x.cve_id != "CVE-2026-55555" for x in _parse_mikrotik_rss(rss_no_ver, []))

    # NVD versionStartExcluding usa '>' y sin versión final no fabrica 7.24.2
    nvd_item = _parse_nvd_item(
        {
            "id": "CVE-2026-77701",
            "descriptions": [{"lang": "en", "value": "Issue in RouterOS v7"}],
            "metrics": {"cvssMetricV31": [{"cvssData": {"baseScore": 7.5, "baseSeverity": "HIGH"}}]},
            "configurations": [
                {
                    "nodes": [
                        {
                            "cpeMatch": [
                                {
                                    "criteria": "cpe:2.3:o:mikrotik:routeros:*:*:*:*:*:*:*:*",
                                    "versionStartExcluding": "7.14",
                                    "versionEndExcluding": "7.16",
                                }
                            ]
                        }
                    ]
                }
            ],
            "published": "2026-02-01T00:00:00.000",
        }
    )
    assert nvd_item is not None
    assert nvd_item.affected_versions_expr == ">7.14,<7.16"

    assert (
        _parse_nvd_item(
            {
                "id": "CVE-2026-77702",
                "descriptions": [{"lang": "en", "value": "RouterOS v7 unfixed bulletin"}],
                "configurations": [],
            }
        )
        is None
    )

    merged = _merge_single_nvd_cve(
        CveItem(
            cve_id="CVE-2024-54772",
            title="Aviso de seguridad MikroTik (CVE-2024-54772)",
            cvss_score=5.3,
            severity="MEDIUM",
            affected_versions_expr=">=7.0.0,<7.24.2",
            fixed_in_version="7.24.2",
            description_es="Base",
            remediation="Update",
            published_date="2025-01-01",
            source="MIKROTIK",
        ),
        nvd_item,
    )
    assert merged.fixed_in_version == "7.16"

    # Persistencia en KeyDB (sin escribir src/data/) + lectura vía to_thread + bloqueo SSRF en sync_cve_catalog
    from src.services import cve_matcher as cve_mod
    from src.services.cve_matcher import CVE_CATALOG_REDIS_KEY, _persist_catalog_keydb, load_cve_catalog_async

    try:
        await _persist_catalog_keydb([nvd_item])
        assert await fake_redis.get(CVE_CATALOG_REDIS_KEY) is not None
        loaded_async = await load_cve_catalog_async(force_reload=True)
        assert any(item.cve_id == nvd_item.cve_id for item in loaded_async)
    finally:
        cve_mod._CACHED_CATALOG = None

    ssrf_res = await sync_cve_catalog(feed_url="http://169.254.169.254/latest/meta-data")
    assert ssrf_res.success is False


@pytest.mark.asyncio
async def test_diagnostics_siem_tenant_isolation_ssrf_crlf_and_aes_gcm(fake_redis: FakeAsyncRedis) -> None:
    """Valida aislamiento por tenant en logs, SSRF en sockets SIEM, anti-CRLF syslog y cifrado AES-GCM."""
    t1 = str(uuid.uuid4())
    t2 = str(uuid.uuid4())
    _BACKEND_LOG_RING_BUFFER.clear()
    append_diagnostic_log_line("ERROR", "worker", f"tenant={t1} ok error")
    append_diagnostic_log_line("ERROR", "worker", f"tenant={t2} SECRET_OTHER_TENANT")

    with patch("src.services.diagnostics_and_siem.get_redis_client", return_value=fake_redis):
        cfg_resp = await update_siem_forwarder_config(
            t1,
            SiemForwarderConfigUpdateRequest(
                enabled=True,
                protocol="SYSLOG_TCP",
                host="siem.example.com",
                port=5514,
                auth_token="super-siem-secret-token",  # qa-secret-fixture-ok
            ),
        )
        assert cfg_resp.has_auth_token is True
        raw_stored = json.loads(str(await fake_redis.get(f"rg:siem:config:{t1}")))
        assert raw_stored["auth_token"] == ""
        assert "auth_token_enc" in raw_stored
        loaded = await _load_raw_siem_config(t1)
        assert loaded["auth_token"] == "super-siem-secret-token"

    req_bundle = DiagnosticBundleRequest(log_lines_limit=50)
    files_map, _ = _collect_sanitized_Artifacts(t1, "TENANT_ADMIN", req_bundle, [], cfg_resp)
    backend_logs = files_map["backend/application_logs.log"]
    assert t1 in backend_logs
    assert "SECRET_OTHER_TENANT" not in backend_logs

    with pytest.raises(ValueError, match="Anti-SSRF"):
        await _validate_siem_socket_ssrf("127.0.0.1", 12201)

    sent_payloads: list[bytes] = []
    with (
        patch("src.services.diagnostics_and_siem._validate_siem_socket_ssrf", AsyncMock()),
        patch(
            "src.services.diagnostics_and_siem._send_tcp_syslog_frame",
            side_effect=lambda _h, _p, data, _use_tls=False: sent_payloads.append(data),
        ),
    ):
        await _dispatch_syslog("SYSLOG_TCP", "siem.example.com", 5514, "stream\r\nx", "ERROR", "api", "msg\n\x00y")
    assert len(sent_payloads) == 1
    assert b"\r" not in sent_payloads[0] and b"\n" not in sent_payloads[0] and b"\x00" not in sent_payloads[0]


@pytest.mark.asyncio
async def test_models_exports_utc_onupdate_zero_metrics_and_migration_0019(fake_redis: FakeAsyncRedis) -> None:
    """Certifica exports de modelos, onupdate UTC-aware, métricas router:state y migración 0019."""
    assert TenantCustomRole.__tablename__ == "tenant_custom_roles"
    assert TenantRbacRoleOverride.__tablename__ == "tenant_rbac_role_overrides"
    assert BandwidthProfile.__tablename__ == "bandwidth_profiles"
    assert SubscriberDevice.__tablename__ == "subscriber_devices"
    assert ApprovalStatusEnum.EXECUTING.value == "EXECUTING"

    for model_cls in (
        IPAMVrf,
        IPAMPrefix,
        IPAMAddress,
        BandwidthProfile,
        OpticalBox,
        SubscriberDevice,
        FiberCutIncident,
    ):
        col = model_cls.__table__.c.updated_at
        assert col.onupdate is not None and callable(col.onupdate.arg)
        dt = col.onupdate.arg(None)
        assert isinstance(dt, datetime) and dt.tzinfo == UTC

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    await write_monitoring_state_pipeline(
        fake_redis,
        tid,
        rid,
        {"operational_status": "ONLINE"},
        router_telemetry_state={"cpu_load_pct": "12", "status": "ONLINE"},
    )
    telem = await fake_redis.hgetall(f"rg:{tid}:router:{rid}:state")
    assert telem["cpu_load_pct"] == "12"
    assert 0 < await fake_redis.ttl(f"rg:{tid}:router:{rid}:state") <= 300

    mig_path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0019_fk_indexes_and_role_grants.py"
    assert mig_path.exists()
    spec = importlib.util.spec_from_file_location("mig_0019", mig_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert len(mod.revision) <= 32
    assert mod.down_revision == "0018_harden_rls_and_worm_seq"
    assert len(mod._FK_INDEXES) >= 25
    src_text = mig_path.read_text(encoding="utf-8")
    assert "REVOKE DELETE ON TABLE tenants FROM rosgrid_app" in src_text
    assert "REVOKE INSERT, DELETE ON TABLE tenants FROM rosgrid_app" not in src_text
    assert "GRANT rosgrid_app TO" in src_text
