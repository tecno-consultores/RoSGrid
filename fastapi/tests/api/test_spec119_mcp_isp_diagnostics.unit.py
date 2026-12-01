# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Suite Unitaria y Adversarial Spec 119: MCP v2 (36 Tools, 12 Prompts, 4 Resources, Zero-Trust)."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

import src.api.v1.mcp as api_mcp
from src.api.v1.diagnostics_360 import _resolve_torch_interface
from src.core.audit import sanitize_sensitive_data
from src.core.config import settings
from src.models.core import SystemRoleEnum, Tenant, User
from src.models.inventory import MaintenanceWindow, Router
from src.models.ipam import (
    BandwidthProfile,
    CustomerServiceStatusEnum,
    CustomerServiceTypeEnum,
    IPAMAddress,
    IPAMPrefix,
    IPFamilyEnum,
    IPPrefixRoleEnum,
    IPPrefixStatusEnum,
    OpticalBox,
    SubscriberDevice,
)
from src.models.operations import (
    ApprovalRequest,
    ApprovalStatusEnum,
    AuditLog,
    CriticalActionTypeEnum,
    RouterBackup,
    SdwanSpokeTunnel,
    SlaProbeMetric,
)
from src.schemas.mcp import McpJsonRpcRequest
from src.schemas.syslog import SyslogEvent
from src.services.mcp_tools.helpers import (
    classify_optical_rx,
    filter_syslog_events,
    is_sfp_interface_entry,
    normalize_router_local_log,
    parse_bool_flag,
    parse_float_metric,
    parse_ros_rtt_ms,
    parse_sfp_monitor_entry,
    summarize_ping_results,
    summarize_traceroute_results,
)
from src.services.mcp_tools.prompts import MCP_PROMPTS_CATALOG, get_mcp_prompt, list_mcp_prompts
from src.services.mcp_tools.readonly_query import (
    HIGH_CARDINALITY_ROS_PATHS,
    MCP_FORBIDDEN_ROS_PATHS,
    build_ros_print_query,
    clamp_readonly_limit,
    execute_readonly_ros_query,
    sanitize_ros_readonly_payload,
    validate_mcp_readonly_ros_path,
    validate_proplist,
)
from src.services.mcp_tools.resources import (
    MCP_RESOURCES_CATALOG,
    RESOURCE_URI_INVENTORY,
    RESOURCE_URI_MAINTENANCE,
    RESOURCE_URI_SKILL,
    RESOURCE_URI_TOPOLOGY,
)
from src.services.mcp_tools.security import _resolve_mcp_rate_limit, check_mcp_rate_limit, verify_mcp_feature_flag
from src.services.mcp_tools.tier3_diagnostics import handle_query_historical_metrics
from tests.conftest import make_asserting_audit_mock


def _make_scalars_result(items: list[Any], scalar_one: Any = None) -> MagicMock:
    res = MagicMock()
    res.scalars.return_value.all.return_value = items
    res.scalar_one_or_none.return_value = scalar_one if scalar_one is not None else (items[0] if items else None)
    return res


@pytest.fixture
def spec119_ctx() -> dict[str, Any]:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    claims = {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.SERVICE_ACCOUNT.value,
        "preferred_username": "noc_ai_sa",
        "all_r": True,
    }
    router_obj = Router(
        id=rid,
        tenant_id=tid,
        display_name="BRAS-CORE-01",
        ros_identity="BRAS-CORE-01",
        model_name="CCR2216-1G-12XS-2XQ",
        ros_version="7.18.2",
        is_reachable=True,
        api_base_url="https://10.10.0.1:443",
        api_port=443,
    )
    user_obj = User(
        id=uid,
        tenant_id=tid,
        username="noc_ai_sa",
        email="noc-ai@rosgrid.local",
        full_name="NOC AI Service Account",
        password_hash="fakehash",
        role=SystemRoleEnum.SERVICE_ACCOUNT,
        allowed_cidr_list=["10.0.0.0/8", "127.0.0.1/32"],
        has_all_routers_access=True,
    )
    req = MagicMock()
    req.headers = {}
    req.client = MagicMock()
    req.client.host = "10.0.0.10"
    return {
        "tid": tid,
        "uid": uid,
        "rid": rid,
        "claims": claims,
        "router": router_obj,
        "user": user_obj,
        "request": req,
    }


# ============================================================================
# FASE 1: HELPERS PUROS, FIXES SFP/PING/TORCH/SYSLOG Y TOOLS #24-#27
# ============================================================================


def test_phase1_helpers_optical_rtt_ping_and_syslog_filters() -> None:
    assert classify_optical_rx(None) == "NO_SIGNAL_OR_UNSUPPORTED"
    assert classify_optical_rx(-27.1) == "CRITICAL_LOW_LIGHT"
    assert classify_optical_rx(-25.0) == "WARNING_LOW_LIGHT"
    assert classify_optical_rx(-18.0) == "OPTIMAL"
    assert classify_optical_rx(-2.5) == "WARNING_HIGH_POWER"

    assert parse_float_metric("43.5C", ("C",)) == 43.5
    assert parse_float_metric(True) is None
    assert parse_float_metric("bad") is None
    assert parse_bool_flag("yes") is True
    assert parse_bool_flag("no") is False
    assert parse_bool_flag("maybe") is None
    assert is_sfp_interface_entry({"name": "sfp-sfpplus1"}) is True
    assert is_sfp_interface_entry({"name": "ether1", "sfp-rate-select": "high"}) is True
    assert is_sfp_interface_entry({"name": "ether1"}) is False
    assert is_sfp_interface_entry("invalid") is False

    parsed_sfp = parse_sfp_monitor_entry(
        "sfp-sfpplus1",
        {
            "sfp-rx-power": "-28.4 dBm",
            "sfp-tx-power": "-2.1 dBm",
            "sfp-temperature": "48C",
            "sfp-supply-voltage": "3.29V",
            "sfp-tx-bias-current": "18mA",
            "sfp-wavelength": "1310nm",
            "status": "link-ok",
            "rate": "10Gbps",
            "sfp-module-present": "true",
            "sfp-rx-loss": "true",
            "sfp-tx-fault": "false",
        },
    )
    assert parsed_sfp["optical_status"] == "CRITICAL_LOW_LIGHT"
    assert parsed_sfp["sfp_temperature_c"] == 48.0
    assert parsed_sfp["sfp_voltage_v"] == 3.29
    assert parsed_sfp["sfp_rx_loss"] is True

    assert parse_ros_rtt_ms("2.5ms") == 2.5
    assert parse_ros_rtt_ms("500us") == 0.5
    assert parse_ros_rtt_ms("1.2s") == 1200.0
    assert parse_ros_rtt_ms("00:00:00.015") == 15.0
    assert parse_ros_rtt_ms(3.2) == 3.2
    assert parse_ros_rtt_ms("bad-rtt") is None

    ping_summary = summarize_ping_results(
        [
            {"time": "10ms", "status": "ok"},
            {"time": "14ms", "status": "ok"},
            {"status": "timeout"},
        ],
        sent_expected=3,
    )
    assert ping_summary["sent"] == 3
    assert ping_summary["received"] == 2
    assert ping_summary["packet_loss_pct"] == 33.33
    assert ping_summary["min_rtt_ms"] == 10.0
    assert ping_summary["max_rtt_ms"] == 14.0
    assert ping_summary["jitter_ms"] == 4.0

    tr_summary = summarize_traceroute_results([{"address": "10.0.0.1"}, {"address": "*"}, {"address": "8.8.8.8"}])
    assert tr_summary["total_hops"] == 3
    assert tr_summary["timeout_hops"] == 1
    assert tr_summary["last_hop_address"] == "8.8.8.8"

    now_iso = datetime.now(UTC).isoformat()
    old_iso = (datetime.now(UTC) - timedelta(hours=3)).isoformat()
    events = [
        {"timestamp": now_iso, "severity": "error", "topics": "bgp,error", "message": "BGP peer down"},
        {"timestamp": old_iso, "severity": "info", "topics": "system,info", "message": "user login"},
    ]
    filtered = filter_syslog_events(
        events, severity_min="warning", topic_contains="bgp", search_text="peer", since_minutes=60
    )
    assert len(filtered) == 1
    assert filtered[0]["topics"] == "bgp,error"

    with pytest.raises(HTTPException) as exc_sev:
        filter_syslog_events(events, severity_min="invalid_level")
    assert exc_sev.value.status_code == 422

    with pytest.raises(HTTPException) as exc_since:
        filter_syslog_events(events, since_minutes=0)
    assert exc_since.value.status_code == 422

    local_norm = normalize_router_local_log(
        [{"time": "10:00:00", "topics": "ppp,warning", "message": "peer disconnected"}], limit=10
    )
    assert len(local_norm) == 1
    assert local_norm[0]["severity"] == "warning"
    assert local_norm[0]["is_critical"] is True


@pytest.mark.asyncio
async def test_phase1_torch_dynamic_resolver_paths() -> None:
    client = AsyncMock()
    assert await _resolve_torch_interface(client, "10.0.0.5", "sfp-sfpplus1") == "sfp-sfpplus1"

    # PPPoE match
    client.get.return_value = [{"name": "juan.perez", "address": "10.10.1.50"}]
    assert await _resolve_torch_interface(client, "10.10.1.50", None) == "<pppoe-juan.perez>"

    # Route check match when not in PPPoE
    client.get.return_value = []
    client.post.return_value = [{"interface": "vlan200-clients"}]
    assert await _resolve_torch_interface(client, "10.10.1.51", None) == "vlan200-clients"

    # Running interface fallback when route check fails
    client.post.side_effect = RuntimeError("unsupported")
    client.get.side_effect = [
        [],
        [{"name": "lo", "running": "true"}, {"name": "bridge-wan", "running": "true", "disabled": "false"}],
    ]
    assert await _resolve_torch_interface(client, "10.10.1.52", None) == "bridge-wan"

    # Ultimate fallback ether1 when all calls raise
    client.get.side_effect = RuntimeError("boom")
    assert await _resolve_torch_interface(client, "10.10.1.53", None) == "ether1"


@pytest.mark.asyncio
async def test_phase1_sfp_autodiscovery_live_diag_vrf_and_syslog_local(spec119_ctx: dict[str, Any]) -> None:
    db = AsyncMock()
    tid, uid, rid, claims = spec119_ctx["tid"], spec119_ctx["uid"], spec119_ctx["rid"], spec119_ctx["claims"]
    client = AsyncMock()

    # SFP auto-discovery nominal + no SFP hardware
    client.get.return_value = [{"name": "ether1"}, {"name": "sfp-sfpplus1"}, {"name": "sfp-sfpplus2"}]
    client.post.side_effect = [
        [{"sfp-rx-power": "-15.0 dBm", "sfp-tx-power": "-2.0 dBm"}],
        [{"sfp-rx-power": None}],
    ]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        sfp_res = await api_mcp._handle_check_sfp(db, tid, uid, claims, {"router_id": str(rid)})
    assert sfp_res["auto_discovered"] is True
    assert sfp_res["total_sfp_interfaces"] == 2
    assert sfp_res["alerts_count"] == 1
    assert sfp_res["interfaces"][1]["optical_status"] == "NO_SIGNAL_OR_UNSUPPORTED"

    client.get.return_value = [{"name": "ether1"}]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        no_sfp = await api_mcp._handle_check_sfp(db, tid, uid, claims, {"router_id": str(rid)})
    assert no_sfp["status"] == "NO_SFP_INTERFACES_FOUND"

    # Live diagnostic with VRF, src_address, interface, size, DF, ip_version
    client.post.side_effect = None
    client.post.return_value = [{"time": "4ms", "status": "ok"}, {"time": "6ms", "status": "ok"}]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        ping_res = await api_mcp._handle_live_diagnostic(
            db,
            tid,
            uid,
            claims,
            {
                "router_id": str(rid),
                "tool": "ping",
                "target": "1.1.1.1",
                "count": 2,
                "vrf": "vrf-isp",
                "src_address": "10.0.0.1",
                "interface": "sfp-sfpplus1",
                "size": 1472,
                "do_not_fragment": True,
                "ip_version": "ipv4",
            },
        )
    assert ping_res["parameters"]["vrf"] == "vrf-isp"
    assert "routing-table" not in ping_res["parameters"]
    assert "ip-version" not in ping_res["parameters"]
    assert ping_res["parameters"]["do-not-fragment"] == "yes"
    assert ping_res["summary"]["received"] == 2

    with pytest.raises(HTTPException) as exc_sz:
        await api_mcp._handle_live_diagnostic(
            db, tid, uid, claims, {"router_id": str(rid), "tool": "ping", "target": "1.1.1.1", "size": 9999}
        )
    assert exc_sz.value.status_code == 422

    # Syslog with filters + include_router_local_log=True
    db.execute.return_value = _make_scalars_result([spec119_ctx["router"]], spec119_ctx["router"])
    client.get.return_value = [{"time": "12:00:00", "topics": "bgp,error", "message": "BGP session reset"}]
    ring_events = [
        SyslogEvent(
            timestamp=datetime.now(UTC),
            facility="daemon",
            severity="error",
            topics="bgp,error",
            message="BGP hold timer expired",
            is_critical=True,
            raw="raw",
        )
    ]
    with (
        patch("src.api.v1.mcp.get_router_syslog_events", AsyncMock(return_value=ring_events)),
        patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)),
    ):
        sys_res = await api_mcp._handle_get_recent_syslog(
            db,
            tid,
            uid,
            claims,
            {
                "router_id": str(rid),
                "severity_min": "warning",
                "topic_contains": "bgp",
                "include_router_local_log": True,
            },
        )
    assert sys_res["total_events"] == 1
    assert sys_res["router_local_events_count"] == 1


@pytest.mark.asyncio
async def test_phase1_tools_24_to_27_discovery_and_operational_context(spec119_ctx: dict[str, Any]) -> None:
    tid, uid, rid, claims = spec119_ctx["tid"], spec119_ctx["uid"], spec119_ctx["rid"], spec119_ctx["claims"]
    prof_id = uuid.uuid4()
    box_id = uuid.uuid4()
    sub_id = uuid.uuid4()

    profile = BandwidthProfile(
        id=prof_id, tenant_id=tid, name="Fibra 300M", rate_down_kbps=300000, rate_up_kbps=150000, priority=5
    )
    box = OpticalBox(
        id=box_id,
        tenant_id=tid,
        router_id=rid,
        box_code="NAP-NORTE-04",
        capacity_ports=16,
        splitter_ratio="1:16",
        latitude=Decimal("10.480600"),
        longitude=Decimal("-66.903600"),
    )
    ip_obj = IPAMAddress(
        id=uuid.uuid4(),
        tenant_id=tid,
        prefix_id=uuid.uuid4(),
        address="100.64.10.25/32",
        ip_family=IPFamilyEnum.IPv4,
    )
    sub = SubscriberDevice(
        id=sub_id,
        tenant_id=tid,
        router_id=rid,
        service_type=CustomerServiceTypeEnum.PPPOE,
        endpoint_identifier="juan.perez",
        device_serial="HWTC11223344",
        pon_port="gpon-0/1/2",
        optical_box="NAP-NORTE-04",
        optical_box_id=box_id,
        bandwidth_profile_id=prof_id,
        status=CustomerServiceStatusEnum.ACTIVE,
        last_reachability_status="OFFLINE",
        rx_optical_power_dbm=Decimal("-28.10"),
    )
    sub.ipv4_address = ip_obj
    sub.bandwidth_profile = profile
    sub.optical_box_rel = box

    # #24 rosgrid_search_subscribers
    db = AsyncMock()
    db.execute.return_value = _make_scalars_result([sub])
    res_sub = await api_mcp._handle_search_subscribers(
        db, tid, uid, claims, {"query": "juan.perez", "status": "ACTIVE", "reachability_status": "OFFLINE"}
    )
    assert res_sub["total"] == 1
    assert res_sub["subscribers"][0]["subscriber_device_id"] == str(sub_id)
    assert res_sub["subscribers"][0]["assigned_ipv4"] == "100.64.10.25"
    assert res_sub["subscribers"][0]["bandwidth_profile_name"] == "Fibra 300M"

    # #25 rosgrid_list_bandwidth_profiles
    db.execute.return_value = _make_scalars_result([profile])
    res_prof = await api_mcp._handle_list_bandwidth_profiles(db, tid, uid, claims, {"query": "300M"})
    assert res_prof["total"] == 1
    assert res_prof["profiles"][0]["bandwidth_profile_id"] == str(prof_id)

    # #26 rosgrid_list_router_backups
    bkp = RouterBackup(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        backup_type="AUTOMATIC_NIGHTLY",
        ros_version_at_backup="7.18.2",
        rsc_sha256_hash="a" * 64,
        rsc_size_bytes=4096,
        rsc_ciphertext=b"ct",
        rsc_iv=b"iv",
        rsc_tag=b"tag",
        created_at=datetime.now(UTC),
    )
    db.execute.side_effect = [
        _make_scalars_result([spec119_ctx["router"]], spec119_ctx["router"]),
        _make_scalars_result([bkp]),
    ]
    res_bkp = await api_mcp._handle_list_router_backups(db, tid, uid, claims, {"router_id": str(rid)})
    assert res_bkp["total"] == 1
    assert res_bkp["backups"][0]["rsc_size_bytes"] == 4096

    # #27 rosgrid_get_operational_context (sanitiza secretos en request_payload y after_state)
    now = datetime.now(UTC)
    app_req = ApprovalRequest(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        action_type=CriticalActionTypeEnum.ROUTING_BGP_OSPF_DEFAULT_CHANGE,
        status=ApprovalStatusEnum.PENDING,
        summary="BGP Filter",
        requester_justification="Fix",
        ros_rest_method="POST",
        ros_rest_path="/routing/bgp/connection",
        request_payload={"tcp-md5-key": "TOPSECRET_MD5", "name": "peer1"},
        requested_by=uid,
        expires_at=now + timedelta(hours=1),
        created_at=now,
    )
    mwin = MaintenanceWindow(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        title="Ventana Fibra",
        reason="Empalme",
        starts_at=now - timedelta(minutes=10),
        ends_at=now + timedelta(hours=2),
        suppress_alerts=True,
        is_cancelled=False,
        created_by=uid,
    )
    alog = AuditLog(
        id=uuid.uuid4(),
        tenant_id=tid,
        actor_username="ops_admin",
        actor_role=SystemRoleEnum.TENANT_ADMIN,
        actor_ip="10.0.0.2",
        event_category="MCP_AI_TOOL_CALL",
        event_action="rosgrid_router_triage_snapshot",
        router_id=rid,
        after_state={"passphrase": "LEAKED_PASS", "ok": True},
        status_code=200,
        prev_record_hash="0" * 64,
        record_sha256_hash="1" * 64,
        seq_num=42,
        created_at=now,
    )
    db.execute.side_effect = [
        _make_scalars_result([spec119_ctx["router"]], spec119_ctx["router"]),
        _make_scalars_result([app_req]),
        _make_scalars_result([mwin]),
        _make_scalars_result([alog]),
    ]
    ctx_res = await api_mcp._handle_get_operational_context(
        db, tid, uid, claims, {"router_id": str(rid), "status": "PENDING"}
    )
    assert ctx_res["approvals_count"] == 1
    assert ctx_res["approvals"][0]["request_payload"]["tcp-md5-key"] == "[REDACTED]"
    assert ctx_res["active_maintenance_count"] == 1
    assert ctx_res["recent_audit_events"][0]["after_state"]["passphrase"] == "[REDACTED]"


# ============================================================================
# FASE 2: READ-ONLY UNIVERSAL ZERO-TRUST, L1/L2, ANOMALÍAS Y ISP SERVICES (#28-#31)
# ============================================================================


def test_phase2_readonly_zero_trust_path_guard_and_redaction() -> None:
    # Rutas permitidas y normalización
    assert validate_mcp_readonly_ros_path("/ip/firewall/nat") == "ip/firewall/nat"
    assert validate_mcp_readonly_ros_path("ip/route/print") == "ip/route"

    # Denylist completa (403)
    for forbidden in MCP_FORBIDDEN_ROS_PATHS:
        with pytest.raises(HTTPException) as exc_f:
            validate_mcp_readonly_ros_path(f"/{forbidden}")
        assert exc_f.value.status_code == 403, f"No bloqueó {forbidden}"

    # Verbos mutantes (403)
    for mut_path in ("ip/firewall/filter/add", "queue/simple/remove", "ip/route/set", "ip/route/export"):
        with pytest.raises(HTTPException) as exc_m:
            validate_mcp_readonly_ros_path(mut_path)
        assert exc_m.value.status_code == 403

    # Traversal, encoding, NUL, homoglyphs, prefijo rest/ (400/422)
    for bad in ("../user", "%2e%2e/user", "rest/ip/route", "ip/route\x00", "ip/route?x=1", "ip/ROUTE", "ip\\route"):
        with pytest.raises(HTTPException) as exc_b:
            validate_mcp_readonly_ros_path(bad)
        assert exc_b.value.status_code in (400, 422), f"No rechazó {bad}"

    # Redacción completa de secretos RouterOS v7 (incluyendo audit.py)
    secret_payload = {
        "name": "peer-isp",
        "password": "p1",
        "passphrase": "p2",
        "secret": "p3",
        "private-key": "p4",
        "preshared-key": "p5",
        "pre-shared-key": "p6",
        "tcp-md5-key": "p7",
        "auth-key": "p8",
        "wpa-pre-shared-key": "p9",
        "wpa2-pre-shared-key": "p10",
        "community": "public-secret",
        "psk": "p11",
        "token": "p12",
        "nested": [{"api-key": "p13", "safe": "ok"}],
    }
    redacted = sanitize_ros_readonly_payload(secret_payload)
    for k in (
        "password",
        "passphrase",
        "secret",
        "private-key",
        "preshared-key",
        "pre-shared-key",
        "tcp-md5-key",
        "auth-key",
        "wpa-pre-shared-key",
        "wpa2-pre-shared-key",
        "community",
        "psk",
        "token",
    ):
        assert redacted[k] == "[REDACTED]", f"Fuga en clave {k}"
    assert redacted["nested"][0]["api-key"] == "[REDACTED]"
    assert redacted["nested"][0]["safe"] == "ok"

    # Paridad en core/audit.py para claves con guion
    audit_sanitized = sanitize_sensitive_data({"tcp-md5-key": "sec1", "passphrase": "sec2", "preshared-key": "sec3"})
    assert audit_sanitized == {"tcp-md5-key": "[REDACTED]", "passphrase": "[REDACTED]", "preshared-key": "[REDACTED]"}

    # Proplist & query builders (sintaxis REST RouterOS v7 sin prefijo '?')
    assert validate_proplist(["name", "dst-address"]) == ["name", "dst-address"]
    assert build_ros_print_query({"active": True, "routing-table": "main"}) == [
        "active=true",
        "routing-table=main",
        "#&",
    ]
    assert clamp_readonly_limit(None, default=50, maximum=100) == 50
    with pytest.raises(HTTPException):
        validate_proplist(["bad;token"])
    with pytest.raises(HTTPException):
        validate_proplist([123])
    with pytest.raises(HTTPException):
        clamp_readonly_limit(True, default=50, maximum=100)
    with pytest.raises(HTTPException):
        clamp_readonly_limit(500, default=50, maximum=100)


@pytest.mark.asyncio
async def test_phase2_tools_28_to_31_execution_and_negative_invariants(spec119_ctx: dict[str, Any]) -> None:
    tid, uid, rid, claims = spec119_ctx["tid"], spec119_ctx["uid"], spec119_ctx["rid"], spec119_ctx["claims"]
    db = AsyncMock()
    client = AsyncMock()

    # #28 High-cardinality guard (anti-OOM) + truncamiento + redacción
    assert "ip/route" in HIGH_CARDINALITY_ROS_PATHS
    client.post.return_value = [{"dst-address": f"10.0.{i}.0/24", "tcp-md5-key": "leak"} for i in range(12)]
    res_q = await execute_readonly_ros_query(client, "ip/route", limit=5)
    assert res_q["cardinal_guard_applied"] is True
    assert res_q["truncated"] is True
    assert res_q["total_returned"] == 5
    assert "warning" in res_q
    assert res_q["items"][0]["tcp-md5-key"] == "[REDACTED]"

    # #29 inspect_interfaces_and_l1
    client.get.side_effect = [
        [
            {
                "name": "sfp-sfpplus1",
                "type": "ether",
                "running": "true",
                "disabled": "false",
                "link-downs": "7",
                "rx-drop": "3",
            },
            {"name": "ether2", "type": "ether", "running": "false", "disabled": "false"},
        ],
        [
            {"name": "sfp-sfpplus1", "speed": "100Mbps", "rx-fcs-error": "12", "l2mtu": "1598"},
            {"name": "ether2", "speed": "1Gbps", "rx-fcs-error": "0"},
        ],
    ]
    client.post.return_value = [
        {"name": "sfp-sfpplus1", "rx-bits-per-second": "500000000", "tx-bits-per-second": "100000000"}
    ]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        l1_res = await api_mcp._handle_inspect_interfaces_and_l1(
            db, tid, uid, claims, {"router_id": str(rid), "only_anomalies": True}
        )
    assert l1_res["anomalies_count"] == 2
    sfp_flags = l1_res["interfaces"][0]["flags"]
    assert "CRC_ERRORS" in sfp_flags
    assert "SPEED_DEGRADED_100M" in sfp_flags
    assert "FLAPPING_HIGH_LINK_DOWNS" in sfp_flags
    assert l1_res["interfaces"][0]["traffic_sample"]["rx_bits_per_second"] == 500000000

    # #30 detect_traffic_anomalies + Conntrack CRITICAL
    client.get.side_effect = [
        [{"src-address": "198.51.100.77:12345", "protocol": "udp", "orig-rate": "2000"}] * 60,
        [{"address": "10.10.0.1/24"}],
        {"enabled": "yes", "total-entries": 95000, "max-entries": 100000},
    ]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        anom_res = await api_mcp._handle_detect_traffic_anomalies(
            db, tid, uid, claims, {"router_id": str(rid), "threshold_conns": 50, "threshold_pps": 100}
        )
    assert anom_res["anomalies_detected"] == 1
    assert anom_res["conntrack"]["status"] == "CRITICAL"
    assert anom_res["conntrack"]["utilization_pct"] == 95.0

    # #31 inspect_isp_services: negative invariants (dhcp-snooping=no -> 0 rogue alerts; CHR no wifi)
    tenant_ok = Tenant(
        id=tid,
        name="ISP",
        slug="isp",
        isp_module_enabled=True,
        sla_tracker_enabled=True,
        rogue_dhcp_enabled=True,
        sdwan_orchestrator_enabled=True,
        capsman_wifi_enabled=True,
    )
    db.execute.return_value = _make_scalars_result([tenant_ok], tenant_ok)

    # switching_rogue_dhcp with snooping=no (Factory Default)
    client.get.side_effect = [
        [{"name": "bridge1", "dhcp-snooping": "no"}],
        [{"bridge": "bridge1", "interface": "ether1", "trusted": "no"}],
        [{"interface": "ether2", "mac-address": "AA:BB:CC:DD:EE:FF"}],
    ]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        snoop_res = await api_mcp._handle_inspect_isp_services(
            db, tid, uid, claims, {"scope": "switching_rogue_dhcp", "router_id": str(rid)}
        )
    assert snoop_res["snooping_active"] is False
    assert snoop_res["rogue_alerts"] == []

    # wifi_rf on CHR without wireless chips -> NO_WIRELESS_INTERFACES
    client.get.side_effect = [[], [], []]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        wifi_res = await api_mcp._handle_inspect_isp_services(
            db, tid, uid, claims, {"scope": "wifi_rf", "router_id": str(rid)}
        )
    assert wifi_res["status"] == "NO_WIRELESS_INTERFACES"

    # ppp_bras + qos_queues + ipam_pools + sla_history + sdwan_tunnels + optical_boxes
    client.get.side_effect = [
        [{"name": "usr1", "address": "10.1.1.2"}],
        [{"service-name": "isp-pppoe"}],
        [{"name": "plan100", "password": "hidden"}],
    ]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        ppp_res = await api_mcp._handle_inspect_isp_services(
            db, tid, uid, claims, {"scope": "ppp_bras", "router_id": str(rid)}
        )
    assert ppp_res["active_sessions_total"] == 1
    assert ppp_res["ppp_profiles"][0]["password"] == "[REDACTED]"

    client.get.side_effect = [
        [{"name": "q-ok", "dropped": "0/0"}, {"name": "q-drop", "dropped": "15/20"}],
        [],
    ]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        qos_res = await api_mcp._handle_inspect_isp_services(
            db, tid, uid, claims, {"scope": "qos_queues", "router_id": str(rid)}
        )
    assert qos_res["simple_queues_with_drops"] == 1
    assert qos_res["simple_queues"][0]["name"] == "q-drop"

    # ipam_pools + optical_boxes + sla_history + sdwan_tunnels
    prefix_obj = IPAMPrefix(
        id=uuid.uuid4(),
        tenant_id=tid,
        vrf_id=uuid.uuid4(),
        prefix="100.64.0.0/22",
        ip_family=IPFamilyEnum.IPv4,
        role=IPPrefixRoleEnum.CGNAT,
        status=IPPrefixStatusEnum.ACTIVE,
        is_pool=True,
        utilization_pct=Decimal("82.50"),
    )
    db.execute.side_effect = [_make_scalars_result([tenant_ok], tenant_ok), _make_scalars_result([prefix_obj])]
    client.get.side_effect = [[{"name": "cgnat-pool"}], [{"pool": "cgnat-pool"}], [], []]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        ipam_res = await api_mcp._handle_inspect_isp_services(
            db, tid, uid, claims, {"scope": "ipam_pools", "router_id": str(rid)}
        )
    assert ipam_res["ipam_prefixes_count"] == 1
    assert ipam_res["ip_pools"][0]["used_count"] == 1

    sla_row = SlaProbeMetric(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        target_host="1.1.1.1",
        target_name="Cloudflare",
        uptime_percent=99.9,
        avg_latency_ms=12.4,
        p95_latency_ms=18.2,
        jitter_ms=1.5,
        packet_loss_pct=0.0,
        compliance_status="COMPLIANT",
        recorded_at=datetime.now(UTC),
    )
    db.execute.side_effect = [_make_scalars_result([tenant_ok], tenant_ok), _make_scalars_result([sla_row])]
    sla_res = await api_mcp._handle_inspect_isp_services(db, tid, uid, claims, {"scope": "sla_history"})
    assert sla_res["total_probes"] == 1

    tun = SdwanSpokeTunnel(
        id=uuid.uuid4(),
        tenant_id=tid,
        hub_router_id=rid,
        spoke_router_id=uuid.uuid4(),
        spoke_name="Branch-01",
        interface_name="wg0",
        allocated_subnet="10.200.0.0/30",
        hub_endpoint="198.51.100.1:51820",
        spoke_public_key="pub",
        routing_protocol="OSPF",
        status="ACTIVE",
    )
    db.execute.side_effect = [
        _make_scalars_result([tenant_ok], tenant_ok),
        _make_scalars_result([spec119_ctx["router"]], spec119_ctx["router"]),
        _make_scalars_result([tun]),
    ]
    client.get.side_effect = [[{"public-key": "pub", "preshared-key": "wg_psk"}], [{"remote-address": "1.2.3.4"}]]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        sdwan_res = await api_mcp._handle_inspect_isp_services(
            db, tid, uid, claims, {"scope": "sdwan_tunnels", "router_id": str(rid)}
        )
    assert sdwan_res["wireguard_peers"][0]["preshared-key"] == "[REDACTED]"

    nap = OpticalBox(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        box_code="NAP-01",
        capacity_ports=16,
        splitter_ratio="1:16",
        latitude=Decimal("10.0"),
        longitude=Decimal("-66.0"),
        status="ACTIVE",
    )
    nap.subscribers = [MagicMock(last_reachability_status="ONLINE"), MagicMock(last_reachability_status="OFFLINE")]
    db.execute.side_effect = [_make_scalars_result([tenant_ok], tenant_ok), _make_scalars_result([nap])]
    box_res = await api_mcp._handle_inspect_isp_services(db, tid, uid, claims, {"scope": "optical_boxes"})
    assert box_res["optical_boxes"][0]["subscribers_online"] == 1
    assert box_res["optical_boxes"][0]["subscribers_offline"] == 1

    # Scope inválido -> 422; feature flag deshabilitado -> 403
    with pytest.raises(HTTPException) as exc_sc:
        await api_mcp._handle_inspect_isp_services(db, tid, uid, claims, {"scope": "unknown_scope"})
    assert exc_sc.value.status_code == 422

    tenant_off = Tenant(id=tid, name="Off", slug="off", rogue_dhcp_enabled=False)
    db.execute.side_effect = [_make_scalars_result([tenant_off], tenant_off)]
    with pytest.raises(HTTPException) as exc_ff:
        await verify_mcp_feature_flag(db, tid, "rogue_dhcp_enabled")
    assert exc_ff.value.status_code == 403


# ============================================================================
# FASE 3: TIER-3 ISP PROFUNDO Y SNAPSHOTS COMPUESTOS (#32-#36)
# ============================================================================


@pytest.mark.asyncio
async def test_phase3_tools_32_33_34_performance_routing_and_triage(spec119_ctx: dict[str, Any]) -> None:
    tid, uid, rid, claims = spec119_ctx["tid"], spec119_ctx["uid"], spec119_ctx["rid"], spec119_ctx["claims"]
    db = AsyncMock()
    client = AsyncMock()

    # #32 Guarda automática CPU >= 95% omite /tool/profile
    client.get.side_effect = [
        {"cpu-load": 97, "cpu-count": 4, "total-memory": 1000, "free-memory": 200, "uptime": "10d"},
        [{"cpu": "cpu0", "load": 99, "irq": 60}, {"cpu": "cpu1", "load": 40, "irq": 5}],
        {"allow-fast-path": "true", "ipv4-fasttrack-active": "true"},
        [],
    ]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        perf_guarded = await api_mcp._handle_profile_router_performance(
            db, tid, uid, claims, {"router_id": str(rid), "force_on_high_cpu": False}
        )
    assert perf_guarded["single_core_saturation"] is True
    assert perf_guarded["profile_skipped_reason"] == "CPU_SATURATION_GUARD_ACTIVE"
    assert perf_guarded["l3_hw_offloading"]["supported"] is False
    client.post.assert_not_awaited()

    # #32 Con force_on_high_cpu=True ejecuta /tool/profile
    client.get.side_effect = [
        {"cpu-load": 96, "cpu-count": 4, "total-memory": 1000, "free-memory": 400},
        [{"cpu": "cpu0", "load": 96}],
        {"allow-fast-path": "true"},
        [{"name": "switch1", "l3-hw-offloading": "true"}],
    ]
    client.post.return_value = [{"name": "firewall", "usage": "62.5%"}, {"name": "routing", "usage": "12.0%"}]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        perf_forced = await api_mcp._handle_profile_router_performance(
            db, tid, uid, claims, {"router_id": str(rid), "force_on_high_cpu": True, "duration_seconds": 2}
        )
    assert perf_forced["profile_skipped_reason"] is None
    assert perf_forced["profile_top_consumers"][0]["name"] == "firewall"
    assert perf_forced["l3_hw_offloading"]["l3_hw_offloading_enabled"] is True

    # #33 inspect_routing_deep: redacta tcp-md5-key y radius secret, degrada sin MPLS, valida DNS RFC
    client.get.side_effect = [
        [{"name": "bfd1", "state": "up"}],
        [{"name": "bgp-upstream", "tcp-md5-key": "BGP_MD5_SECRET"}],
        [{"chain": "isp-in", "rule": "accept"}],
        RuntimeError("no mpls package"),
        [{"address": "10.0.0.50", "secret": "RADIUS_SHARED_SECRET", ".id": "*1"}],
    ]
    client.post.side_effect = [
        [{"dst-address": "192.0.2.0/24", "active": "false"}],
        [],
        [{"timeouts": "14", "bad-replies": "2"}],
        {"address": "1.1.1.1"},
    ]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        rdeep = await api_mcp._handle_inspect_routing_deep(
            db, tid, uid, claims, {"router_id": str(rid), "dns_test_domain": "one.one.one.one"}
        )
    assert rdeep["bgp_connections"][0]["tcp-md5-key"] == "[REDACTED]"
    assert rdeep["radius_health"]["servers"][0]["secret"] == "[REDACTED]"
    assert rdeep["radius_health"]["total_timeouts"] == 14
    assert rdeep["mpls_transport"]["mpls_package_installed"] is False
    assert rdeep["dns_probe"]["resolved"] is True

    with pytest.raises(HTTPException) as exc_dns:
        await api_mcp._handle_inspect_routing_deep(
            db, tid, uid, claims, {"router_id": str(rid), "dns_test_domain": "bad;rm -rf /"}
        )
    assert exc_dns.value.status_code == 422

    # #34 router_triage_snapshot
    client.get.side_effect = [
        {"cpu-load": 92, "free-memory": 104857600, "total-memory": 209715200, "uptime": "3d"},
        [{"name": "temperature", "value": 51.0}],
        [{"cpu": "cpu0", "load": 95}],
        [{"name": "sfp1", "running": "true", "disabled": "false"}],
        [{"name": "sfp1", "rx-fcs-error": "4"}],
        [{"name": "peer1", "state": "idle"}],
        [{"router-id": "10.0.0.2", "state": "Init"}],
        [{"name": "bfd1", "state": "down"}],
        {"total-entries": 85000, "max-entries": 100000},
        [{"name": "q-heavy", "dropped": "25/0"}],
        [],
    ]
    db.execute.side_effect = [_make_scalars_result([]), _make_scalars_result([]), _make_scalars_result([])]
    crit_ev = SyslogEvent(
        timestamp=datetime.now(UTC),
        facility="daemon",
        severity="critical",
        topics="bgp,critical",
        message="BGP peer1 down",
        is_critical=True,
        raw="raw",
    )
    with (
        patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)),
        patch("src.api.v1.mcp.get_router_syslog_events", AsyncMock(return_value=[crit_ev])),
    ):
        snap = await api_mcp._handle_router_triage_snapshot(db, tid, uid, claims, {"router_id": str(rid)})
    assert snap["triage_severity"] == "CRITICAL"
    assert len(snap["degraded_routing"]["bgp_down"]) == 1
    assert len(snap["top_queues_with_drops"]) == 1
    assert len(snap["critical_syslog_events"]) == 1


@pytest.mark.asyncio
async def test_phase3_tools_35_trace_subscriber_and_36_historical_metrics(spec119_ctx: dict[str, Any]) -> None:
    tid, uid, rid, claims = spec119_ctx["tid"], spec119_ctx["uid"], spec119_ctx["rid"], spec119_ctx["claims"]
    sub_id = uuid.uuid4()
    box_id = uuid.uuid4()
    ip_obj = IPAMAddress(
        id=uuid.uuid4(), tenant_id=tid, prefix_id=uuid.uuid4(), address="100.64.20.9/32", ip_family=IPFamilyEnum.IPv4
    )
    sub = SubscriberDevice(
        id=sub_id,
        tenant_id=tid,
        router_id=rid,
        endpoint_identifier="maria.lopez",
        device_serial="ZTEG998877",
        optical_box="NAP-SUR-02",
        optical_box_id=box_id,
        last_reachability_status="OFFLINE",
    )
    sub.ipv4_address = ip_obj
    peers = [
        sub,
        SubscriberDevice(id=uuid.uuid4(), tenant_id=tid, router_id=rid, last_reachability_status="OFFLINE"),
        SubscriberDevice(id=uuid.uuid4(), tenant_id=tid, router_id=rid, last_reachability_status="OFFLINE"),
    ]
    db = AsyncMock()
    db.execute.side_effect = [_make_scalars_result([sub], sub), _make_scalars_result(peers)]

    client = AsyncMock()
    client.post.side_effect = [
        [],  # ppp/active/print
        [],  # ip/dhcp-server/lease/print
        [],  # ip/arp/print
        [{"list": "AISLADOS_TECNICO", "address": "100.64.20.9"}],  # ip/firewall/address-list/print
        [{"name": "q-maria.lopez", "target": "100.64.20.9/32", "dropped": "10/0"}],  # queue/simple/print
    ]
    client.get.side_effect = [
        {"cpu-load": 25, "uptime": "20d"},
    ]
    syslog_ev = SyslogEvent(
        timestamp=datetime.now(UTC),
        facility="daemon",
        severity="warning",
        topics="ppp,info",
        message="maria.lopez disconnected: peer not responding",
        is_critical=True,
        raw="raw",
    )
    with (
        patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)),
        patch("src.api.v1.mcp.get_router_syslog_events", AsyncMock(return_value=[syslog_ev])),
    ):
        trace = await api_mcp._handle_trace_subscriber_path(db, tid, uid, claims, {"pppoe_username": "maria.lopez"})
    assert trace["nap_pon_correlation"]["classification"] == "POSSIBLE_NAP_OR_PON_OUTAGE"
    assert trace["bras_session"]["is_quarantined_aislados_tecnico"] is True
    assert trace["diagnosis_summary"]["status"] == "DEGRADED_OR_OFFLINE"
    assert len(trace["recent_syslog"]) == 1
    posted_paths = [call.args[0] for call in client.post.await_args_list]
    assert posted_paths == [
        "ppp/active/print",
        "ip/dhcp-server/lease/print",
        "ip/arp/print",
        "ip/firewall/address-list/print",
        "queue/simple/print",
    ]
    assert client.post.await_args_list[0].args[1] == {".query": ["name=maria.lopez", "address=100.64.20.9", "#|"]}
    assert client.post.await_args_list[3].args[1] == {
        ".query": ["list=AISLADOS_TECNICO", "address=100.64.20.9", "address=100.64.20.9/32", "#|", "#&"]
    }
    client.get.assert_awaited_once_with("system/resource")

    # #35 sin argumentos -> 422
    with pytest.raises(HTTPException) as exc_empty:
        await api_mcp._handle_trace_subscriber_path(db, tid, uid, claims, {})
    assert exc_empty.value.status_code == 422

    # #36 query_historical_metrics: PG + KeyDB + Prometheus SSRF blocked + Prometheus OK
    sla_row = SlaProbeMetric(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        target_host="8.8.8.8",
        target_name="Google",
        uptime_percent=99.5,
        avg_latency_ms=15.0,
        p95_latency_ms=22.0,
        jitter_ms=2.0,
        packet_loss_pct=0.5,
        compliance_status="COMPLIANT",
        recorded_at=datetime.now(UTC),
    )
    fake_redis = AsyncMock()
    fake_redis.hgetall.side_effect = [
        {b"operational_status": b"ONLINE", b"last_cpu_load_pct": b"42"},
        {"temperature": "44.0"},
    ]
    db.execute.side_effect = [
        _make_scalars_result([spec119_ctx["router"]], spec119_ctx["router"]),
        _make_scalars_result([sla_row]),
    ]
    with patch.object(settings, "ROSGRID_PROMETHEUS_QUERY_URL", "http://169.254.169.254:9090"):
        hist_ssrf = await handle_query_historical_metrics(
            db,
            tid,
            uid,
            claims,
            {"router_id": str(rid), "window": "1h", "metric": "cpu"},
            redis_factory=lambda: fake_redis,
        )
    assert hist_ssrf["sla_history"]["samples_count"] == 1
    assert hist_ssrf["keydb_current_state"]["monitoring_state"]["operational_status"] == "ONLINE"
    assert hist_ssrf["prometheus"]["status"] == "BLOCKED_BY_SSRF_POLICY"

    # Prometheus OK con plantilla PromQL cerrada
    fake_http_resp = MagicMock()
    fake_http_resp.status_code = 200
    fake_http_resp.json.return_value = {"data": {"result": [{"values": [[1700000000, "30"], [1700000060, "50"]]}]}}
    fake_http_cm = AsyncMock()
    fake_http_cm.__aenter__.return_value.get.return_value = fake_http_resp
    fake_redis.hgetall.side_effect = [{}, {}]
    db.execute.side_effect = [
        _make_scalars_result([spec119_ctx["router"]], spec119_ctx["router"]),
        _make_scalars_result([sla_row]),
    ]
    with (
        patch.object(settings, "ROSGRID_PROMETHEUS_QUERY_URL", "https://prom.example.net"),
        patch("src.services.mcp_tools.tier3_diagnostics.is_safe_outbound_url_async", AsyncMock(return_value=True)),
    ):
        hist_ok = await handle_query_historical_metrics(
            db,
            tid,
            uid,
            claims,
            {"router_id": str(rid), "window": "24h", "metric": "cpu"},
            redis_factory=lambda: fake_redis,
            http_client_factory=lambda: fake_http_cm,
        )
    assert hist_ok["prometheus"]["status"] == "OK"
    cpu_series = hist_ok["prometheus"]["series"]["rosgrid_router_cpu_percent"]
    assert cpu_series["min"] == 30.0
    assert cpu_series["max"] == 50.0
    assert cpu_series["avg"] == 40.0

    # Ventana o métrica inválida -> 422
    with pytest.raises(HTTPException) as exc_win:
        await handle_query_historical_metrics(db, tid, uid, claims, {"window": "365d"})
    assert exc_win.value.status_code == 422

    with pytest.raises(HTTPException) as exc_met:
        await handle_query_historical_metrics(db, tid, uid, claims, {"metric": "up{job='hack'}"})
    assert exc_met.value.status_code == 422


# ============================================================================
# FASE 4: PROTOCOLO MCP V2 (PROMPTS, RESOURCES, RATE LIMIT DIFERENCIADO)
# ============================================================================


@pytest.mark.asyncio
async def test_phase4_prompts_resources_audit_and_rate_limit(spec119_ctx: dict[str, Any]) -> None:
    tid, uid, rid, claims = spec119_ctx["tid"], spec119_ctx["uid"], spec119_ctx["rid"], spec119_ctx["claims"]
    assert len(list_mcp_prompts()) == 12
    assert len(MCP_PROMPTS_CATALOG) == 12
    assert len(MCP_RESOURCES_CATALOG) == 4
    assert get_mcp_prompt("inexistente") is None

    db = AsyncMock()
    db.execute.return_value = _make_scalars_result([spec119_ctx["user"]], spec119_ctx["user"])
    fake_redis = AsyncMock()
    fake_redis.incr.return_value = 1

    # 1. prompts/list
    with (
        patch.object(settings, "ROSGRID_MCP_ENABLED", True),
        patch("src.api.v1.mcp.get_redis_client", return_value=fake_redis),
    ):
        resp_pl = await api_mcp.mcp_endpoint(
            spec119_ctx["request"], McpJsonRpcRequest(id=101, method="prompts/list"), claims, db
        )
    assert resp_pl.result is not None
    assert len(resp_pl.result["prompts"]) == 12

    # 2. prompts/get válido + auditoría WORM real (make_asserting_audit_mock)
    with (
        patch.object(settings, "ROSGRID_MCP_ENABLED", True),
        patch("src.api.v1.mcp.get_redis_client", return_value=fake_redis),
        patch("src.api.v1.mcp.write_audit_log", make_asserting_audit_mock()) as mock_audit_p,
    ):
        resp_pg = await api_mcp.mcp_endpoint(
            spec119_ctx["request"],
            McpJsonRpcRequest(
                id=102,
                method="prompts/get",
                params={"name": "sop_cpu_saturation_triage", "arguments": {"router_id": str(rid)}},
            ),
            claims,
            db,
        )
    assert resp_pg.result is not None
    assert str(rid) in resp_pg.result["messages"][0]["content"]["text"]
    mock_audit_p.assert_awaited_once()

    # 3. prompts/get inexistente -> -32602
    with (
        patch.object(settings, "ROSGRID_MCP_ENABLED", True),
        patch("src.api.v1.mcp.get_redis_client", return_value=fake_redis),
    ):
        resp_pbad = await api_mcp.mcp_endpoint(
            spec119_ctx["request"],
            McpJsonRpcRequest(id=103, method="prompts/get", params={"name": "no_such_sop"}),
            claims,
            db,
        )
    assert resp_pbad.error is not None
    assert resp_pbad.error.code == -32602

    # 4. resources/list
    with (
        patch.object(settings, "ROSGRID_MCP_ENABLED", True),
        patch("src.api.v1.mcp.get_redis_client", return_value=fake_redis),
    ):
        resp_rl = await api_mcp.mcp_endpoint(
            spec119_ctx["request"], McpJsonRpcRequest(id=104, method="resources/list"), claims, db
        )
    assert resp_rl.result is not None
    assert {r["uri"] for r in resp_rl.result["resources"]} == {
        RESOURCE_URI_SKILL,
        RESOURCE_URI_INVENTORY,
        RESOURCE_URI_TOPOLOGY,
        RESOURCE_URI_MAINTENANCE,
    }

    # 5. resources/read para las 4 URIs + desconocida (-32602)
    with (
        patch.object(settings, "ROSGRID_MCP_ENABLED", True),
        patch("src.api.v1.mcp.get_redis_client", return_value=fake_redis),
        patch("src.api.v1.mcp.write_audit_log", make_asserting_audit_mock()) as mock_audit_r,
    ):
        resp_rs = await api_mcp.mcp_endpoint(
            spec119_ctx["request"],
            McpJsonRpcRequest(id=105, method="resources/read", params={"uri": RESOURCE_URI_SKILL}),
            claims,
            db,
        )
    assert resp_rs.result is not None
    assert "rosgrid-noc-operator" in resp_rs.result["contents"][0]["text"]
    mock_audit_r.assert_awaited_once()

    def _route_db_execute(stmt: Any, *_args: Any, **_kwargs: Any) -> MagicMock:
        stmt_text = str(stmt)
        if "FROM routers" in stmt_text:
            return _make_scalars_result([spec119_ctx["router"]])
        if "FROM maintenance_windows" in stmt_text:
            return _make_scalars_result([])
        if "FROM tenants" in stmt_text:
            tenant_enabled = Tenant(id=tid, name="ISP", slug="isp", l2_topology_enabled=True)
            return _make_scalars_result([tenant_enabled], tenant_enabled)
        return _make_scalars_result([spec119_ctx["user"]], spec119_ctx["user"])

    db.execute.side_effect = _route_db_execute
    with (
        patch.object(settings, "ROSGRID_MCP_ENABLED", True),
        patch("src.api.v1.mcp.get_redis_client", return_value=fake_redis),
        patch("src.api.v1.mcp.write_audit_log", make_asserting_audit_mock()) as mock_audit_ri,
    ):
        resp_ri = await api_mcp.mcp_endpoint(
            spec119_ctx["request"],
            McpJsonRpcRequest(id=106, method="resources/read", params={"uri": RESOURCE_URI_INVENTORY}),
            claims,
            db,
        )
    assert resp_ri.result is not None
    inv_json = json.loads(resp_ri.result["contents"][0]["text"])
    assert inv_json["total"] == 1
    mock_audit_ri.assert_awaited_once()
    assert mock_audit_ri.call_args.kwargs["event_action"] == f"resources/read:{RESOURCE_URI_INVENTORY}"
    assert mock_audit_ri.call_args.kwargs["actor_username"] == "noc_ai_sa"

    with (
        patch.object(settings, "ROSGRID_MCP_ENABLED", True),
        patch("src.api.v1.mcp.get_redis_client", return_value=fake_redis),
        patch(
            "src.api.v1.mcp._handle_get_l2_topology",
            AsyncMock(return_value={"total_nodes": 1, "total_edges": 0, "nodes": [], "edges": []}),
        ),
        patch("src.api.v1.mcp.write_audit_log", make_asserting_audit_mock()) as mock_audit_rt,
    ):
        resp_rt = await api_mcp.mcp_endpoint(
            spec119_ctx["request"],
            McpJsonRpcRequest(id=107, method="resources/read", params={"uri": RESOURCE_URI_TOPOLOGY}),
            claims,
            db,
        )
    assert resp_rt.result is not None
    assert json.loads(resp_rt.result["contents"][0]["text"])["total_nodes"] == 1
    mock_audit_rt.assert_awaited_once()
    assert mock_audit_rt.call_args.kwargs["event_action"] == f"resources/read:{RESOURCE_URI_TOPOLOGY}"
    assert mock_audit_rt.call_args.kwargs["actor_username"] == "noc_ai_sa"

    with (
        patch.object(settings, "ROSGRID_MCP_ENABLED", True),
        patch("src.api.v1.mcp.get_redis_client", return_value=fake_redis),
        patch("src.api.v1.mcp.write_audit_log", make_asserting_audit_mock()) as mock_audit_rm,
    ):
        resp_rm = await api_mcp.mcp_endpoint(
            spec119_ctx["request"],
            McpJsonRpcRequest(id=108, method="resources/read", params={"uri": RESOURCE_URI_MAINTENANCE}),
            claims,
            db,
        )
    assert resp_rm.result is not None
    assert json.loads(resp_rm.result["contents"][0]["text"])["total"] == 0
    mock_audit_rm.assert_awaited_once()
    assert mock_audit_rm.call_args.kwargs["event_action"] == f"resources/read:{RESOURCE_URI_MAINTENANCE}"
    assert mock_audit_rm.call_args.kwargs["actor_username"] == "noc_ai_sa"

    db.execute.side_effect = None
    db.execute.return_value = _make_scalars_result([spec119_ctx["user"]], spec119_ctx["user"])
    with (
        patch.object(settings, "ROSGRID_MCP_ENABLED", True),
        patch("src.api.v1.mcp.get_redis_client", return_value=fake_redis),
    ):
        resp_rbad = await api_mcp.mcp_endpoint(
            spec119_ctx["request"],
            McpJsonRpcRequest(id=109, method="resources/read", params={"uri": "rosgrid://secret/vault"}),
            claims,
            db,
        )
    assert resp_rbad.error is not None
    assert resp_rbad.error.code == -32602

    # 6. Rate limit diferenciado + retrocompatibilidad con ROSGRID_MCP_RATE_LIMIT_PER_MIN
    assert _resolve_mcp_rate_limit(is_mutation=False) == 60
    assert _resolve_mcp_rate_limit(is_mutation=True) == 15
    with patch.object(settings, "ROSGRID_MCP_RATE_LIMIT_PER_MIN", 10):
        assert _resolve_mcp_rate_limit(is_mutation=False) == 10
        assert _resolve_mcp_rate_limit(is_mutation=True) == 10
    with (
        patch.object(settings, "ROSGRID_MCP_READ_RATE_LIMIT_PER_MIN", 80),
        patch.object(settings, "ROSGRID_MCP_MUTATION_RATE_LIMIT_PER_MIN", 20),
    ):
        assert _resolve_mcp_rate_limit(is_mutation=False) == 80
        assert _resolve_mcp_rate_limit(is_mutation=True) == 20

    seen_keys: list[str] = []

    async def _capture_incr(key: str) -> int:
        seen_keys.append(key)
        return 1

    r_mock = AsyncMock()
    r_mock.incr.side_effect = _capture_incr
    await check_mcp_rate_limit(tid, uid, redis_factory=lambda: r_mock, is_mutation=False)
    await check_mcp_rate_limit(tid, uid, redis_factory=lambda: r_mock, is_mutation=True)
    assert seen_keys[0].startswith("mcp:ratelimit:read:")
    assert seen_keys[1].startswith("mcp:ratelimit:mut:")


@pytest.mark.asyncio
async def test_spec119_additional_edge_and_rls_branches(spec119_ctx: dict[str, Any]) -> None:
    """Cubre ramas defensivas, permisos all_r=False, errores de validación y degradación elegante."""
    tid, uid, rid = spec119_ctx["tid"], spec119_ctx["uid"], spec119_ctx["rid"]
    restricted_claims = {**spec119_ctx["claims"], "all_r": False}
    db = AsyncMock()

    # Discovery con all_r=False y filtros inválidos
    db.execute.return_value = _make_scalars_result([], MagicMock())
    sub_restricted = await api_mcp._handle_search_subscribers(
        db, tid, uid, restricted_claims, {"router_id": str(rid), "optical_box": "NAP-1"}
    )
    assert sub_restricted["total"] == 0

    with pytest.raises(HTTPException) as exc_bad_status:
        await api_mcp._handle_search_subscribers(db, tid, uid, restricted_claims, {"status": "INVALID_ENUM"})
    assert exc_bad_status.value.status_code == 422

    with pytest.raises(HTTPException) as exc_bad_app:
        await api_mcp._handle_get_operational_context(db, tid, uid, restricted_claims, {"status": "NOT_A_STATUS"})
    assert exc_bad_app.value.status_code == 422

    db.execute.side_effect = [
        _make_scalars_result([spec119_ctx["router"]], spec119_ctx["router"]),
        _make_scalars_result([MagicMock()], MagicMock()),
        _make_scalars_result([]),
        _make_scalars_result([]),
        _make_scalars_result([]),
    ]
    ctx_restricted = await api_mcp._handle_get_operational_context(
        db, tid, uid, restricted_claims, {"router_id": str(rid), "approval_request_id": str(uuid.uuid4())}
    )
    assert ctx_restricted["approvals_count"] == 0

    # Readonly query edge cases: dict singleton, empty scalar, non-list proplist, >30 proplist, >12 filters, invalid filter
    client = AsyncMock()
    client.get.return_value = {"identity": "R1"}
    singleton_res = await execute_readonly_ros_query(client, "system/identity")
    assert singleton_res["total_returned"] == 1
    client.get.return_value = None
    none_res = await execute_readonly_ros_query(client, "system/clock")
    assert none_res["total_returned"] == 0

    for bad_call in (
        lambda: validate_proplist("not-a-list"),
        lambda: validate_proplist([f"f{i}" for i in range(35)]),
        lambda: build_ros_print_query("not-a-dict"),
        lambda: build_ros_print_query({f"k{i}": "v" for i in range(15)}),
        lambda: build_ros_print_query({"bad key!": "v"}),
        lambda: build_ros_print_query({"name": "bad\x00val"}),
        lambda: clamp_readonly_limit("not-int"),
    ):
        with pytest.raises(HTTPException) as exc_v:
            bad_call()
        assert exc_v.value.status_code == 422

    # Tool #28 wrapper via api_mcp
    client.get.return_value = [{"chain": "srcnat", "action": "masquerade"}]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        q_res = await api_mcp._handle_query_routeros_readonly(
            db, tid, uid, spec119_ctx["claims"], {"router_id": str(rid), "ros_path": "ip/firewall/nat"}
        )
    assert q_res["total_returned"] == 1

    # ISP diagnostics edge cases: missing router_id, threshold validation, restricted sla/optical_boxes
    with pytest.raises(HTTPException) as exc_req_rid:
        await api_mcp._handle_inspect_isp_services(db, tid, uid, spec119_ctx["claims"], {"scope": "qos_queues"})
    assert exc_req_rid.value.status_code == 422

    with pytest.raises(HTTPException) as exc_pps:
        await api_mcp._handle_detect_traffic_anomalies(
            db, tid, uid, spec119_ctx["claims"], {"router_id": str(rid), "threshold_pps": 10}
        )
    assert exc_pps.value.status_code == 422

    with pytest.raises(HTTPException) as exc_conns:
        await api_mcp._handle_detect_traffic_anomalies(
            db, tid, uid, spec119_ctx["claims"], {"router_id": str(rid), "threshold_conns": 10}
        )
    assert exc_conns.value.status_code == 422

    tenant_ok = Tenant(id=tid, name="ISP", slug="isp", sla_tracker_enabled=True, isp_module_enabled=True)
    db.execute.side_effect = [_make_scalars_result([tenant_ok], tenant_ok), _make_scalars_result([])]
    sla_empty = await api_mcp._handle_inspect_isp_services(db, tid, uid, restricted_claims, {"scope": "sla_history"})
    assert sla_empty["total_probes"] == 0

    db.execute.side_effect = [_make_scalars_result([tenant_ok], tenant_ok), _make_scalars_result([])]
    box_empty = await api_mcp._handle_inspect_isp_services(db, tid, uid, restricted_claims, {"scope": "optical_boxes"})
    assert box_empty["total_boxes"] == 0

    # Tier 3 edge cases: MPLS installed, profile disabled, trace by subscriber_id/IP & 404, Prometheus unavailable & NOT_CONFIGURED
    client.get.side_effect = [
        {"cpu-load": 20, "cpu-count": 2, "total-memory": 1000, "free-memory": 500},
        [{"cpu": "cpu0", "load": 20}],
        {"allow-fast-path": "true"},
        [],
    ]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        perf_off = await api_mcp._handle_profile_router_performance(
            db, tid, uid, spec119_ctx["claims"], {"router_id": str(rid), "include_profile": False}
        )
    assert perf_off["profile_skipped_reason"] == "DISABLED_BY_CALLER"

    client.get.side_effect = [
        [],
        [],
        [],
        [{"transport": "10.0.0.2"}],  # mpls/ldp/neighbor
        [{"name": "vpls1"}],  # interface/vpls
        [],
    ]
    client.post.side_effect = [[], []]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        rdeep_mpls = await api_mcp._handle_inspect_routing_deep(
            db, tid, uid, spec119_ctx["claims"], {"router_id": str(rid)}
        )
    assert rdeep_mpls["mpls_transport"]["mpls_package_installed"] is True

    db.execute.side_effect = [_make_scalars_result([], None)]
    with pytest.raises(HTTPException) as exc_nf:
        await api_mcp._handle_trace_subscriber_path(db, tid, uid, spec119_ctx["claims"], {"target_ip": "100.64.99.99"})
    assert exc_nf.value.status_code == 404

    # Historical metrics: NOT_CONFIGURED, SLA-only skip, UNAVAILABLE fallback, restricted claims without router_id
    db.execute.side_effect = None
    db.execute.return_value = _make_scalars_result([])
    with patch.object(settings, "ROSGRID_PROMETHEUS_QUERY_URL", ""):
        hist_nc = await handle_query_historical_metrics(
            db, tid, uid, restricted_claims, {"window": "15m", "metric": "sla"}
        )
    assert hist_nc["prometheus"]["status"] == "NOT_CONFIGURED"

    bad_http = AsyncMock()
    bad_http.__aenter__.side_effect = RuntimeError("conn refused")
    with (
        patch.object(settings, "ROSGRID_PROMETHEUS_QUERY_URL", "https://prom.example.net"),
        patch("src.services.mcp_tools.tier3_diagnostics.is_safe_outbound_url_async", AsyncMock(return_value=True)),
    ):
        hist_unavail = await handle_query_historical_metrics(
            db,
            tid,
            uid,
            spec119_ctx["claims"],
            {"window": "6h", "metric": "cpu"},
            http_client_factory=lambda: bad_http,
        )
    assert hist_unavail["prometheus"]["status"] == "UNAVAILABLE"

    # Live diagnostic traceroute + max_hops + invalid tool/ip_version
    client.post.side_effect = None
    client.post.return_value = [{"address": "10.0.0.1"}, {"address": "8.8.8.8"}]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        tr_res = await api_mcp._handle_live_diagnostic(
            db,
            tid,
            uid,
            spec119_ctx["claims"],
            {"router_id": str(rid), "tool": "traceroute", "target": "8.8.8.8", "max_hops": 15, "ip_version": "ipv4"},
        )
    assert tr_res["summary"]["responding_hops"] == 2

    with pytest.raises(HTTPException) as exc_tool:
        await api_mcp._handle_live_diagnostic(
            db, tid, uid, spec119_ctx["claims"], {"router_id": str(rid), "tool": "nmap", "target": "8.8.8.8"}
        )
    assert exc_tool.value.status_code == 422

    # Resources read con all_r=False
    from src.services.mcp_tools.resources import read_mcp_resource

    db.execute.return_value = _make_scalars_result([spec119_ctx["router"]])
    inv_res = await read_mcp_resource(RESOURCE_URI_INVENTORY, db, tid, uid, restricted_claims)
    assert inv_res is not None
    topo_default = await read_mcp_resource(RESOURCE_URI_TOPOLOGY, db, tid, uid, restricted_claims)
    assert topo_default is not None


@pytest.mark.asyncio
async def test_spec119_review_regressions_ros7_security_and_rbac(spec119_ctx: dict[str, Any]) -> None:
    """Regresiones críticas de auditoría: REST .query/.proplist, vrf v7, RTT compuesto, RBAC y anti-fugas."""
    tid, uid, rid = spec119_ctx["tid"], spec119_ctx["uid"], spec119_ctx["rid"]
    restricted_claims = {**spec119_ctx["claims"], "all_r": False}

    # 1. Catálogo compacto en wire JSON (Re-plan if #3: ~13.9 KB vs 23.3 KB previos)
    catalog_wire_bytes = len(
        json.dumps(api_mcp.MCP_TOOLS_CATALOG, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    )
    assert len(api_mcp.MCP_TOOLS_CATALOG) == 36
    assert catalog_wire_bytes < 14500, f"Catálogo MCP excede presupuesto compacto wire JSON: {catalog_wire_bytes} B"

    # 2. RouterOS v7 REST .query sin '?' y .proplist realmente enviados en execute_readonly_ros_query
    client = AsyncMock()
    client.post.return_value = [
        {"name": "nat1", "chain": "dstnat", "pre_shared_key": "sec", "wpa2_pre_shared_key": "s2"}
    ]
    q_res = await execute_readonly_ros_query(
        client,
        "ip/firewall/nat",
        filters={"chain": "dstnat", "action": "accept"},
        proplist=["name", "chain"],
        limit=10,
    )
    client.post.assert_awaited_once_with(
        "ip/firewall/nat/print",
        {".query": ["chain=dstnat", "action=accept", "#&"], ".proplist": ["name", "chain"]},
    )
    assert q_res["items"][0]["pre_shared_key"] == "[REDACTED]"
    assert q_res["items"][0]["wpa2_pre_shared_key"] == "[REDACTED]"

    # 3. Denylist ampliada (secret stores / DoS tools / multi-print / verbos mutantes) + NFKC/double-encoding
    for forbidden_path in (
        "snmp/community",
        "container/envs",
        "ip/ipsec/key",
        "tool/user-manager",
        "tool/sms",
        "tool/bandwidth-test",
        "tool/flood-ping",
        "tool/traffic-generator",
        "ip/firewall/filter/add/print/print",
        "ip/firewall/filter/reset-counters",
        "ip/dhcp-server/lease/make-static",
        "ip/dns/cache/flush",
        "\uff55\uff53\uff45\uff52",  # fullwidth 'user'
    ):
        with pytest.raises(HTTPException) as exc_forb:
            validate_mcp_readonly_ros_path(forbidden_path)
        assert exc_forb.value.status_code == 403, f"No bloqueó {forbidden_path}"

    for bad_enc in ("%252e%252e/user", ""):
        with pytest.raises(HTTPException) as exc_enc:
            validate_mcp_readonly_ros_path(bad_enc)
        assert exc_enc.value.status_code in (400, 422)

    # Paridad audit.py con community, psk y guiones bajos
    audit_redacted = sanitize_sensitive_data(
        {"community": "secret-ro", "psk": "abc", "tcp_md5_key": "k1", "pre_shared_key": "k2"}
    )
    assert audit_redacted == {
        "community": "[REDACTED]",
        "psk": "[REDACTED]",
        "tcp_md5_key": "[REDACTED]",
        "pre_shared_key": "[REDACTED]",
    }

    # 4. RTT compuesto RouterOS v7 ('1ms234us', '<1ms', '1s250ms') + pings acumulativos con fallos y NaN óptico
    assert parse_ros_rtt_ms("1ms234us") == 1.234
    assert parse_ros_rtt_ms("12ms450us") == 12.45
    assert parse_ros_rtt_ms("1s250ms") == 1250.0
    assert parse_ros_rtt_ms("<1ms") == 1.0
    assert parse_ros_rtt_ms(float("nan")) is None
    assert parse_ros_rtt_ms(float("inf")) is None
    assert classify_optical_rx(float("nan")) == "NO_SIGNAL_OR_UNSUPPORTED"
    assert classify_optical_rx(float("inf")) == "NO_SIGNAL_OR_UNSUPPORTED"
    assert parse_sfp_monitor_entry("sfp1", {"sfp-rx-power": "NaN", "sfp-temperature": "inf"})["optical_status"] == (
        "NO_SIGNAL_OR_UNSUPPORTED"
    )

    real_ros7_ping = [
        {"seq": "0", "time": "12ms345us", "sent": "1", "received": "1", "avg-rtt": "12ms345us"},
        {"seq": "1", "status": "timeout", "sent": "2", "received": "1", "avg-rtt": "12ms345us"},
        {"seq": "2", "status": "fragmentation needed and DF set", "sent": "3", "received": "1", "avg-rtt": "12ms345us"},
    ]
    ping_sum = summarize_ping_results(real_ros7_ping, sent_expected=3)
    assert ping_sum["sent"] == 3
    assert ping_sum["received"] == 1
    assert ping_sum["packet_loss_pct"] == 66.67
    assert ping_sum["min_rtt_ms"] == 12.345
    assert ping_sum["avg_rtt_ms"] == 12.345
    assert ping_sum["max_rtt_ms"] == 12.345

    # SFP alerts_count detecta sfp_rx_loss=True aunque optical_status sea OPTIMAL
    db = AsyncMock()
    client.get.return_value = [{"name": "sfp1"}]
    client.post.side_effect = [[{"sfp-rx-power": "-15.0 dBm", "sfp-rx-loss": "true"}]]
    with patch("src.api.v1.mcp.get_router_and_client", return_value=(spec119_ctx["router"], client)):
        sfp_los = await api_mcp._handle_check_sfp(db, tid, uid, spec119_ctx["claims"], {"router_id": str(rid)})
    assert sfp_los["alerts_count"] == 1

    # 5. Live diagnostic validaciones: src_address inválido, vrf CRLF, mismatch ipv4/ipv6, bool size
    for bad_diag in (
        {"router_id": str(rid), "tool": "ping", "target": "1.1.1.1", "src_address": "not-an-ip"},
        {"router_id": str(rid), "tool": "ping", "target": "1.1.1.1", "vrf": "vrf bad\n"},
        {"router_id": str(rid), "tool": "ping", "target": "1.1.1.1", "ip_version": "ipv6"},
        {"router_id": str(rid), "tool": "ping", "target": "1.1.1.1", "size": True},
        {"router_id": str(rid), "tool": "traceroute", "target": "1.1.1.1", "max_hops": True},
    ):
        with pytest.raises(HTTPException) as exc_ld:
            await api_mcp._handle_live_diagnostic(db, tid, uid, spec119_ctx["claims"], bad_diag)
        assert exc_ld.value.status_code == 422

    # 6. Syslog con include_router_local_log=True degrada limpiamente si router está caído
    db.execute.return_value = _make_scalars_result([spec119_ctx["router"]], spec119_ctx["router"])
    ring_ev = SyslogEvent(
        timestamp=datetime.now(UTC),
        facility="daemon",
        severity="error",
        topics="bgp,error",
        message="BGP peer lost",
        is_critical=True,
        raw="raw",
    )
    with (
        patch("src.api.v1.mcp.get_router_syslog_events", AsyncMock(return_value=[ring_ev])),
        patch("src.api.v1.mcp.get_router_and_client", AsyncMock(side_effect=RuntimeError("router offline"))),
    ):
        sys_deg = await api_mcp._handle_get_recent_syslog(
            db, tid, uid, spec119_ctx["claims"], {"router_id": str(rid), "include_router_local_log": True}
        )
    assert sys_deg["total_events"] == 1
    assert sys_deg["router_local_events"] == []
    assert "router_local_log_error" in sys_deg

    # 7. Resource rosgrid://tenant/topology/l2 exige l2_topology_enabled (403 si deshabilitado)
    tenant_no_l2 = Tenant(id=tid, name="NoL2", slug="nol2", l2_topology_enabled=False)
    db.execute.return_value = _make_scalars_result([tenant_no_l2], tenant_no_l2)
    with pytest.raises(HTTPException) as exc_l2_res:
        await api_mcp._load_resource_l2_topology(db, tid, uid, spec119_ctx["claims"])
    assert exc_l2_res.value.status_code == 403

    # 8. SD-WAN scope con all_r=False y router_id=None aplica filtro UserRouterPermission en SQL
    executed_sql: list[str] = []

    async def _capture_exec(stmt: Any, *_a: Any, **_kw: Any) -> MagicMock:
        executed_sql.append(str(stmt))
        if "FROM tenants" in str(stmt):
            t_ok = Tenant(id=tid, name="ISP", slug="isp", sdwan_orchestrator_enabled=True)
            return _make_scalars_result([t_ok], t_ok)
        return _make_scalars_result([])

    db.execute.side_effect = _capture_exec
    await api_mcp._handle_inspect_isp_services(db, tid, uid, restricted_claims, {"scope": "sdwan_tunnels"})
    assert any("user_router_permissions" in sql for sql in executed_sql)

    # 9. #35 Queue matching exacto (10.0.0.1 NO debe coincidir con 10.0.0.100/32 ni q-juan.perez)
    from src.services.mcp_tools.tier3_diagnostics import _match_subscriber_bras_artifacts

    sub_exact = SubscriberDevice(id=uuid.uuid4(), tenant_id=tid, router_id=rid, endpoint_identifier="juan")
    sub_exact.assigned_ipv4 = "10.0.0.1"
    bras_exact = _match_subscriber_bras_artifacts(
        sub_exact,
        ppp_active=[],
        dhcp_leases=[],
        arp_entries=[],
        addr_list=[],
        queues=[
            {"name": "q-juan.perez", "target": "10.0.0.100/32", "dropped": "99/0"},
            {"name": "q-juan", "target": "10.0.0.1/32", "dropped": "0/0"},
        ],
    )
    assert bras_exact["qos_queue"] is not None
    assert bras_exact["qos_queue"]["name"] == "q-juan"

    # #35 target_ip inválido -> 422
    with pytest.raises(HTTPException) as exc_bad_ip:
        await api_mcp._handle_trace_subscriber_path(db, tid, uid, spec119_ctx["claims"], {"target_ip": "not-an-ip"})
    assert exc_bad_ip.value.status_code == 422

    # 10. #36 Prometheus con all_r=False y router_id=None filtra por router_id=~"..." o NO_AUTHORIZED_ROUTERS
    captured_prom_queries: list[str] = []
    fake_prom_resp = MagicMock()
    fake_prom_resp.status_code = 200
    fake_prom_resp.json.return_value = {"data": {"result": [{"values": [[1700000000, "25"]]}]}}

    async def _prom_get(_url: str, *, params: dict[str, Any], headers: dict[str, str]) -> MagicMock:
        captured_prom_queries.append(str(params["query"]))
        assert headers.get("Authorization") == "Bearer prom-tok-123"
        return fake_prom_resp

    fake_prom_cm = AsyncMock()
    fake_prom_cm.__aenter__.return_value.get.side_effect = _prom_get

    db.execute.side_effect = [_make_scalars_result([]), _make_scalars_result([rid])]
    with (
        patch.object(settings, "ROSGRID_PROMETHEUS_QUERY_URL", "https://prom.example.net"),
        patch.object(settings, "ROSGRID_PROMETHEUS_QUERY_TOKEN", "prom-tok-123"),
        patch("src.services.mcp_tools.tier3_diagnostics.is_safe_outbound_url_async", AsyncMock(return_value=True)),
    ):
        hist_scoped = await handle_query_historical_metrics(
            db,
            tid,
            uid,
            restricted_claims,
            {"window": "1h", "metric": "cpu"},
            http_client_factory=lambda: fake_prom_cm,
        )
    assert hist_scoped["prometheus"]["status"] == "OK"
    assert f'router_id=~"{rid}"' in captured_prom_queries[0]

    # Sin routers autorizados -> NO_AUTHORIZED_ROUTERS sin invocar Prometheus
    db.execute.side_effect = [_make_scalars_result([]), _make_scalars_result([])]
    with (
        patch.object(settings, "ROSGRID_PROMETHEUS_QUERY_URL", "https://prom.example.net"),
        patch("src.services.mcp_tools.tier3_diagnostics.is_safe_outbound_url_async", AsyncMock(return_value=True)),
    ):
        hist_none = await handle_query_historical_metrics(
            db, tid, uid, restricted_claims, {"window": "1h", "metric": "cpu"}
        )
    assert hist_none["prometheus"]["status"] == "NO_AUTHORIZED_ROUTERS"


@pytest.mark.asyncio
async def test_spec119_tier3_degradation_and_branch_coverage(spec119_ctx: dict[str, Any]) -> None:
    """Cubre ramas defensivas y degradaciones parciales de tier3_diagnostics.py."""
    from src.services.mcp_tools.tier3_diagnostics import (
        _build_subscriber_diagnosis,
        _collect_triage_findings,
        _correlate_nap_pon_neighbors,
        _decode_redis_hash,
        _fetch_inactive_routes,
        _fetch_keydb_current_state,
        _fetch_radius_health,
        _parse_cpu_cores,
        _parse_profile_usage,
        _run_bounded_tool_profile,
        _run_optional_dns_lookup,
        _summarize_prom_series,
    )

    tid, rid = spec119_ctx["tid"], spec119_ctx["rid"]

    cores, max_c, sat = _parse_cpu_cores(["bad", {"cpu": "cpu0", "load": 45, "irq": 3}])
    assert len(cores) == 1 and max_c == 45 and sat is False
    assert _parse_profile_usage({"usage": "not-a-float"}) == 0.0

    bad_client = AsyncMock()
    bad_client.post.side_effect = RuntimeError("ros err")
    top, reason = await _run_bounded_tool_profile(
        bad_client, cpu_load=20, include_profile=True, duration_seconds=2, force_on_high_cpu=False
    )
    assert top == [] and reason == "TOOL_PROFILE_UNAVAILABLE"

    assert await _fetch_inactive_routes(bad_client, "ip/route", 10) == []
    bad_client.post.side_effect = None
    bad_client.post.return_value = {"unexpected": "dict"}
    assert await _fetch_inactive_routes(bad_client, "ip/route", 10) == []

    # _fetch_inactive_routes envía ".query": ["active=false"] (sin '?')
    bad_client.post.return_value = [{"dst-address": "0.0.0.0/0", "active": "false"}]
    inact = await _fetch_inactive_routes(bad_client, "ip/route", 10)
    assert len(inact) == 1
    assert bad_client.post.call_args.args[1][".query"] == ["active=false"]

    # RADIUS monitor dict + excepción
    rad_client = AsyncMock()
    rad_client.get.return_value = [{".id": "*1", "secret": "s"}]
    rad_client.post.return_value = {"timeouts": "3", "bad-replies": "1"}
    r_dict = await _fetch_radius_health(rad_client)
    assert r_dict["total_timeouts"] == 3 and r_dict["total_bad_replies"] == 1
    rad_client.post.side_effect = RuntimeError("no monitor")
    r_err = await _fetch_radius_health(rad_client)
    assert r_err["monitor_stats"] == []

    # DNS lookup error y dominio inválido
    dns_err = await _run_optional_dns_lookup(rad_client, "example.com")
    assert dns_err is not None and dns_err["resolved"] is False
    with pytest.raises(HTTPException):
        await _run_optional_dns_lookup(rad_client, "bad domain!")

    # _collect_triage_findings WARNING y CRITICAL branches
    sev_cpu_w, f_w = _collect_triage_findings(
        80,
        False,
        [],
        {"bgp_down": [], "ospf_degraded": [], "bfd_down": []},
        {"status": "OPTIMAL", "utilization_pct": 10},
        [],
    )
    assert sev_cpu_w == "WARNING" and f_w
    sev_ct_c, _ = _collect_triage_findings(
        20,
        False,
        [],
        {"bgp_down": [], "ospf_degraded": [], "bfd_down": []},
        {"status": "CRITICAL", "utilization_pct": 95},
        [],
    )
    assert sev_ct_c == "CRITICAL"
    sev_ct_w, _ = _collect_triage_findings(
        20,
        False,
        [{"name": "e1"}],
        {"bgp_down": [], "ospf_degraded": [], "bfd_down": []},
        {"status": "WARNING", "utilization_pct": 80},
        [{"name": "q1"}],
    )
    assert sev_ct_w == "WARNING"
    sev_q_w, _ = _collect_triage_findings(
        20,
        False,
        [],
        {"bgp_down": [], "ospf_degraded": [], "bfd_down": []},
        {"status": "OPTIMAL", "utilization_pct": 10},
        [{"name": "q1"}],
    )
    assert sev_q_w == "WARNING"

    # _correlate_nap_pon_neighbors ramas optical_box str, pon_port y NONE
    db = AsyncMock()
    db.execute.return_value = _make_scalars_result(
        [SubscriberDevice(id=uuid.uuid4(), tenant_id=tid, router_id=rid, last_reachability_status="ONLINE")]
    )
    sub_box_str = SubscriberDevice(
        id=uuid.uuid4(), tenant_id=tid, router_id=rid, optical_box="NAP-STR", last_reachability_status="ONLINE"
    )
    c_box = await _correlate_nap_pon_neighbors(db, tid, sub_box_str)
    assert c_box["correlation_scope"] == "optical_box:NAP-STR"
    sub_pon = SubscriberDevice(
        id=uuid.uuid4(), tenant_id=tid, router_id=rid, pon_port="gpon-1/1", last_reachability_status="ONLINE"
    )
    c_pon = await _correlate_nap_pon_neighbors(db, tid, sub_pon)
    assert c_pon["correlation_scope"] == "pon_port:gpon-1/1"
    sub_none = SubscriberDevice(id=uuid.uuid4(), tenant_id=tid, router_id=rid, last_reachability_status="ONLINE")
    c_none = await _correlate_nap_pon_neighbors(db, tid, sub_none)
    assert c_none["correlation_scope"] == "NONE"

    diag_ok = _build_subscriber_diagnosis(
        sub_none,
        {"classification": "ISOLATED_SUBSCRIBER"},
        {"is_quarantined_aislados_tecnico": False, "ppp_session": {"name": "u"}, "dhcp_lease": None, "qos_queue": None},
    )
    assert diag_ok["status"] == "ONLINE_NOMINAL"

    # KeyDB & Prometheus helpers edge cases
    assert _decode_redis_hash("not-a-dict") == {}
    bad_redis = AsyncMock()
    bad_redis.hgetall.side_effect = RuntimeError("redis down")
    assert await _fetch_keydb_current_state(tid, rid, lambda: bad_redis) == {}
    assert _summarize_prom_series([])["points_count"] == 0
    assert _summarize_prom_series(["not-dict", {"values": [[1, "bad"]]}])["points_count"] == 0

    # SLA-only skip cuando Prometheus está configurado
    db.execute.return_value = _make_scalars_result([])
    with (
        patch.object(settings, "ROSGRID_PROMETHEUS_QUERY_URL", "https://prom.example.net"),
        patch("src.services.mcp_tools.tier3_diagnostics.is_safe_outbound_url_async", AsyncMock(return_value=True)),
    ):
        hist_sla = await handle_query_historical_metrics(
            db, tid, spec119_ctx["uid"], spec119_ctx["claims"], {"window": "1h", "metric": "sla"}
        )
    assert hist_sla["prometheus"]["status"] == "SKIPPED_FOR_SLA_ONLY"


@pytest.mark.asyncio
async def test_spec119_followup_ownership_bools_dns_fallback_bras_query_and_sop_parity(
    spec119_ctx: dict[str, Any],
) -> None:
    """Cubre ownership 404 en #24/#31, rechazo bool 422 en mcp.py, fallback DNS cache, .query BRAS y paridad SOP."""
    from pathlib import Path

    from src.services.mcp_tools.helpers import parse_poe_upgrade_args
    from src.services.mcp_tools.tier3_diagnostics import (
        _clean_query_token,
        _fetch_subscriber_bras_tables,
        _run_optional_dns_lookup,
    )

    tid, uid, rid, claims = spec119_ctx["tid"], spec119_ctx["uid"], spec119_ctx["rid"], spec119_ctx["claims"]
    other_tid = uuid.uuid4()
    foreign_rid = uuid.uuid4()
    foreign_router = Router(
        id=foreign_rid,
        tenant_id=other_tid,
        display_name="Other-Tenant-R1",
        api_base_url="https://10.99.0.1:443",
        api_port=443,
    )
    tenant_ok = Tenant(id=tid, name="ISP", slug="isp", isp_module_enabled=True, sla_tracker_enabled=True)

    # 1. Ownership multi-tenant (404 con all_r=True ante router inexistente o ajeno) en #24, #31 sla_history y optical_boxes
    db = AsyncMock()
    for bad_router_res in (_make_scalars_result([], None), _make_scalars_result([foreign_router], foreign_router)):
        db.execute.side_effect = [bad_router_res]
        with pytest.raises(HTTPException) as exc_sub_404:
            await api_mcp._handle_search_subscribers(db, tid, uid, claims, {"router_id": str(foreign_rid)})
        assert exc_sub_404.value.status_code == 404

        for scope in ("sla_history", "optical_boxes"):
            db.execute.side_effect = [_make_scalars_result([tenant_ok], tenant_ok), bad_router_res]
            with pytest.raises(HTTPException) as exc_isp_404:
                await api_mcp._handle_inspect_isp_services(
                    db, tid, uid, claims, {"scope": scope, "router_id": str(foreign_rid)}
                )
            assert exc_isp_404.value.status_code == 404

    # 2. Rechazo estricto 422 para bool (y no enteros) en parámetros numéricos de mcp.py y helpers.py
    for bad_count in (True, False, "not-an-int"):
        with pytest.raises(HTTPException) as exc_cnt:
            await api_mcp._handle_live_diagnostic(
                db, tid, uid, claims, {"router_id": str(rid), "tool": "ping", "target": "1.1.1.1", "count": bad_count}
            )
        assert exc_cnt.value.status_code == 422

    for bad_thresh in (True, False, 0, -2, "abc"):
        with pytest.raises(HTTPException) as exc_th:
            await api_mcp._handle_detect_mass_outage(db, tid, uid, claims, {"threshold_onus": bad_thresh})
        assert exc_th.value.status_code == 422

    for bad_syslog_args in (
        {"router_id": str(rid), "limit": True},
        {"router_id": str(rid), "limit": False},
        {"router_id": str(rid), "since_minutes": True},
        {"router_id": str(rid), "since_minutes": False},
        {"router_id": str(rid), "since_minutes": 0},
        {"router_id": str(rid), "since_minutes": 99999},
    ):
        with pytest.raises(HTTPException) as exc_sys:
            await api_mcp._handle_get_recent_syslog(db, tid, uid, claims, bad_syslog_args)
        assert exc_sys.value.status_code == 422

    with pytest.raises(HTTPException) as exc_plat:
        await api_mcp._handle_get_platform_diagnostics(db, tid, uid, claims, {"max_events": True})
    assert exc_plat.value.status_code == 422

    with pytest.raises(HTTPException) as exc_flt:
        filter_syslog_events([], since_minutes=True)
    assert exc_flt.value.status_code == 422

    with pytest.raises(HTTPException) as exc_poe:
        parse_poe_upgrade_args({"router_ids": [str(rid)], "safety_stop_threshold_percent": True})
    assert exc_poe.value.status_code == 422

    # 3. #33 Fallback DNS a POST ip/dns/cache/print (.query: ["name=..."]) cuando /tool/dns-lookup falla
    dns_client = AsyncMock()
    dns_client.post.side_effect = [
        RuntimeError("400 Bad Request: tool/dns-lookup unsupported"),
        [{"name": "example.com", "type": "A", "data": "93.184.216.34", "ttl": "5m"}],
    ]
    dns_cached = await _run_optional_dns_lookup(dns_client, "Example.COM")
    assert dns_cached is not None
    assert dns_cached["resolved"] is True
    assert dns_cached["source"] == "ip/dns/cache"
    assert dns_cached["result"][0]["data"] == "93.184.216.34"
    dns_client.post.assert_any_await("ip/dns/cache/print", {".query": ["name=example.com"]})

    dns_client.post.side_effect = [RuntimeError("unsupported"), {"name": "example.net", "data": "93.184.216.34"}]
    dns_dict = await _run_optional_dns_lookup(dns_client, "example.net")
    assert dns_dict is not None and dns_dict["resolved"] is True and dns_dict["source"] == "ip/dns/cache"

    dns_client.post.side_effect = [RuntimeError("unsupported"), []]
    dns_miss = await _run_optional_dns_lookup(dns_client, "missing.example.org")
    assert dns_miss is not None and dns_miss["resolved"] is False and dns_miss["source"] == "ip/dns/cache"

    # 4. #35 Fallback seguro a GET cuando POST .../print falla + omisión de consultas sin ip_addr/uname
    fb_client = AsyncMock()
    fb_client.post.side_effect = RuntimeError("print unsupported")
    fb_client.get.side_effect = [
        [{"name": "ana.gomez", "address": "100.64.30.1"}],
        [],
        [{"address": "100.64.30.1", "mac-address": "AA:BB:CC:DD:EE:FF"}],
        [],
        [{"name": "q-ana.gomez", "target": "100.64.30.1/32", "dropped": "0/0"}],
    ]
    sub_fb = SubscriberDevice(id=uuid.uuid4(), tenant_id=tid, router_id=rid, endpoint_identifier="ana.gomez")
    sub_fb.assigned_ipv4 = "100.64.30.1"
    ppp_r, dhcp_r, arp_r, al_r, q_r = await _fetch_subscriber_bras_tables(fb_client, sub_fb)
    assert len(ppp_r) == 1 and len(arp_r) == 1 and len(q_r) == 1
    assert dhcp_r == [] and al_r == []
    assert fb_client.get.await_count == 5

    empty_client = AsyncMock()
    sub_empty = SubscriberDevice(id=uuid.uuid4(), tenant_id=tid, router_id=rid, endpoint_identifier="bad\nuser")
    assert _clean_query_token("bad\nuser") == ""
    tables_empty = await _fetch_subscriber_bras_tables(empty_client, sub_empty)
    assert tables_empty == ([], [], [], [], [])
    empty_client.post.assert_not_awaited()
    empty_client.get.assert_not_awaited()

    # 5. Paridad byte a byte entre ambos SKILL.md y alineación SOP-5/SOP-6/SOP-7 con prompts.py
    api_skill = Path(__file__).resolve().parents[2] / "src" / "api" / "v1" / "SKILL.md"
    api_skill_bytes = api_skill.read_bytes()
    api_skill_text = api_skill_bytes.decode("utf-8")
    prompt_names = {p["name"] for p in MCP_PROMPTS_CATALOG}
    assert {
        "sop_governed_remediation_maker_checker",
        "sop_topology_l2_and_poe_upgrade",
        "sop_cve_and_syslog_incident_response",
    } <= prompt_names
    assert (
        "### SOP-5: Governed Remediation & Maker-Checker Proposals (`sop_governed_remediation_maker_checker`)"
        in api_skill_text
    )
    assert (
        "### SOP-6: L2 Topology Inspection & PoE-Aware Upgrades (`sop_topology_l2_and_poe_upgrade`)" in api_skill_text
    )
    assert (
        "### SOP-7: Fleet CVE Assessment & Syslog/AuditLog Incident Response (`sop_cve_and_syslog_incident_response`)"
        in api_skill_text
    )
    for candidate_root in (Path("/workspace"), Path(__file__).resolve().parents[3]):
        agents_skill = candidate_root / ".agents" / "skills" / "rosgrid-noc-operator" / "SKILL.md"
        if agents_skill.is_file():
            assert agents_skill.read_bytes() == api_skill_bytes
            break


@pytest.mark.asyncio
async def test_spec119_adversarial_validation_ownership_dns_and_dynamic_pppoe_regressions() -> None:
    """Regresiones adversariales: NaN/Inf/float/bool-string, ownership #17/#18, DNS vacío y PPPoE dinámico."""
    import importlib.util
    from pathlib import Path
    from unittest.mock import patch

    import src.api.v1.mcp as api_mcp
    from src.services.mcp_tools.docs_tools import (
        handle_get_mikrotik_doc_topic,
        handle_get_mikrotik_doc_topic_async,
        handle_search_mikrotik_docs,
        handle_search_mikrotik_docs_async,
    )
    from src.services.mcp_tools.helpers import parse_bool_arg, parse_int_arg, parse_poe_upgrade_args
    from src.services.mcp_tools.readonly_query import clamp_readonly_limit
    from src.services.mcp_tools.tier3_diagnostics import (
        _fetch_subscriber_bras_tables,
        _is_valid_dns_payload,
        _match_subscriber_bras_artifacts,
        _run_optional_dns_lookup,
        handle_profile_router_performance,
        handle_trace_subscriber_path,
    )

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    claims_all = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SERVICE_ACCOUNT.value, "all_r": True}
    claims_ltd = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SERVICE_ACCOUNT.value, "all_r": False}

    # 1. parse_poe_upgrade_args rechaza NaN, Inf, no-numéricos y valida booleanos string ('false' -> False)
    for bad_thresh in ("NaN", float("nan"), "inf", float("inf"), "not-a-number"):
        with pytest.raises(HTTPException) as exc_nan:
            parse_poe_upgrade_args({"router_ids": [str(rid)], "safety_stop_threshold_percent": bad_thresh})
        assert exc_nan.value.status_code == 422
    parsed_poe = parse_poe_upgrade_args(
        {
            "router_ids": [str(rid)],
            "safety_stop_threshold_percent": None,
            "poe_aware": "false",
            "auto_upgrade_firmware": "no",
        }
    )
    assert parsed_poe[3] is False and parsed_poe[4] is False and parsed_poe[5] == 1.0

    # 2. parse_int_arg / clamp_readonly_limit rechazan float y float('inf') con 422 (nunca OverflowError 500)
    for bad_int in (True, False, 2.9, float("inf"), float("nan"), "abc"):
        with pytest.raises(HTTPException) as exc_i:
            parse_int_arg(bad_int, "count", 4)
        assert exc_i.value.status_code == 422
        with pytest.raises(HTTPException) as exc_lim:
            clamp_readonly_limit(bad_int, field_name="duration_seconds")
        assert exc_lim.value.status_code == 422

    # 3. docs_tools (#21/#22) rechaza bool/float y respeta None como default
    for bad_num in (True, False, 3.5, "abc"):
        with pytest.raises(HTTPException) as exc_d1:
            handle_search_mikrotik_docs({"query": "bgp", "max_results": bad_num})
        assert exc_d1.value.status_code == 422
        with pytest.raises(HTTPException) as exc_d2:
            handle_get_mikrotik_doc_topic(
                {"doc_path_or_url": "/docs/cli-reference/rest-api.md", "max_characters": bad_num}
            )
        assert exc_d2.value.status_code == 422
        with pytest.raises(HTTPException) as exc_d3:
            await handle_search_mikrotik_docs_async({"query": "bgp", "max_results": bad_num})
        assert exc_d3.value.status_code == 422
        with pytest.raises(HTTPException) as exc_d4:
            await handle_get_mikrotik_doc_topic_async(
                {"doc_path_or_url": "/docs/cli-reference/rest-api.md", "max_characters": bad_num}
            )
        assert exc_d4.value.status_code == 422
    assert handle_search_mikrotik_docs({"query": "bgp", "max_results": None})["total_matches"] >= 1
    assert (
        len(
            handle_get_mikrotik_doc_topic(
                {"doc_path_or_url": "/docs/cli-reference/rest-api.md", "max_characters": None}
            )["content_markdown"]
        )
        > 10
    )

    # 4. parse_bool_arg impide que force_on_high_cpu="false" evada la guarda CPU>=95% en #32
    assert parse_bool_arg("false", "flag", True) is False
    assert parse_bool_arg("true", "flag", False) is True
    with pytest.raises(HTTPException) as exc_bool:
        parse_bool_arg("maybe", "force_on_high_cpu", False)
    assert exc_bool.value.status_code == 422

    prof_client = AsyncMock()
    prof_client.get.side_effect = [
        {"cpu-load": "98", "total-memory": "1048576", "free-memory": "524288"},
        [],
        {},
        [],
    ]
    prof_res = await handle_profile_router_performance(
        AsyncMock(),
        tid,
        uid,
        claims_all,
        {"router_id": str(rid), "force_on_high_cpu": "false", "include_profile": "true"},
        get_router_and_client_fn=AsyncMock(return_value=(MagicMock(), prof_client)),
    )
    assert prof_res["profile_skipped_reason"] == "CPU_SATURATION_GUARD_ACTIVE"
    prof_client.post.assert_not_awaited()

    # 5. Ownership multi-tenant 404 en #17 rosgrid_get_l2_topology (all_r=True) y orden 404->403 en #18
    db_missing = AsyncMock()
    db_missing.execute.return_value = MagicMock(scalar_one_or_none=MagicMock(return_value=None))
    with pytest.raises(HTTPException) as exc_l2_404:
        await api_mcp._handle_get_l2_topology(db_missing, tid, uid, claims_all, {"router_id": str(rid)})
    assert exc_l2_404.value.status_code == 404
    with pytest.raises(HTTPException) as exc_cve_404:
        await api_mcp._handle_check_fleet_cves(db_missing, tid, uid, claims_ltd, {"router_id": str(rid)})
    assert exc_cve_404.value.status_code == 404

    # 6. #33 DNS: respuesta vacía [] o dict de error de /tool/dns-lookup dispara fallback a ip/dns/cache/print
    assert _is_valid_dns_payload([]) is False
    assert _is_valid_dns_payload({"error": 400, "message": "Bad Request"}) is False
    assert _is_valid_dns_payload("93.184.216.34") is True
    assert _is_valid_dns_payload(None) is False

    dns_c = AsyncMock()
    dns_c.post.side_effect = [[], [{"name": "example.com", "type": "A", "data": "93.184.216.34"}]]
    dns_from_empty = await _run_optional_dns_lookup(dns_c, "example.com")
    assert dns_from_empty is not None
    assert dns_from_empty["resolved"] is True and dns_from_empty["source"] == "ip/dns/cache"

    dns_c2 = AsyncMock()
    dns_c2.post.side_effect = [
        {"error": 400, "detail": "no such command"},
        {"error": 400, "message": "Bad Request"},
    ]
    dns_both_err = await _run_optional_dns_lookup(dns_c2, "example.org")
    assert dns_both_err is not None
    assert dns_both_err["resolved"] is False and dns_both_err["source"] == "ip/dns/cache"
    assert "no such command" in dns_both_err["error"]

    # 7. #35 PPPoE dinámico sin assigned_ipv4 en DB: aprende IP viva de ppp/active y detecta AISLADOS_TECNICO + QoS
    dyn_sub = SubscriberDevice(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        endpoint_identifier="dyn.pppoe",
        status=CustomerServiceStatusEnum.ACTIVE,
        last_reachability_status="ONLINE",
    )
    dyn_client = AsyncMock()
    dyn_client.post.side_effect = [
        [{"name": "dyn.pppoe", "address": "100.64.99.5"}],
        [],
        [{"address": "100.64.99.5", "mac-address": "00:11:22:33:44:55"}],
        [{"list": "AISLADOS_TECNICO", "address": "100.64.99.5"}],
        [{"name": "q-ip-only", "target": "100.64.99.5/32", "dropped": "2/1"}],
    ]
    ppp_d, dhcp_d, arp_d, al_d, q_d = await _fetch_subscriber_bras_tables(dyn_client, dyn_sub)
    assert dyn_client.post.await_count == 5
    dyn_client.post.assert_any_await(
        "ip/firewall/address-list/print",
        {".query": ["list=AISLADOS_TECNICO", "address=100.64.99.5", "address=100.64.99.5/32", "#|", "#&"]},
    )
    bras_dyn = _match_subscriber_bras_artifacts(dyn_sub, ppp_d, dhcp_d, arp_d, al_d, q_d)
    assert bras_dyn["is_quarantined_aislados_tecnico"] is True
    assert bras_dyn["arp_entry"] is not None
    assert bras_dyn["qos_queue"] is not None and bras_dyn["qos_queue"]["name"] == "q-ip-only"

    # Traza completa con PPPoE dinámico correlacionando syslog por la IP viva
    db_dyn = AsyncMock()
    db_dyn.execute.side_effect = [
        MagicMock(scalar_one_or_none=MagicMock(return_value=dyn_sub)),
        MagicMock(scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=[dyn_sub])))),
    ]
    dyn_client2 = AsyncMock()
    dyn_client2.post.side_effect = [
        [{"name": "dyn.pppoe", "address": "100.64.99.5"}],
        [],
        [],
        [{"list": "AISLADOS_TECNICO", "address": "100.64.99.5"}],
        [],
    ]
    dyn_client2.get.return_value = {"cpu-load": "15", "uptime": "3d"}
    trace_dyn = await handle_trace_subscriber_path(
        db_dyn,
        tid,
        uid,
        claims_all,
        {"pppoe_username": "dyn.pppoe"},
        get_router_and_client_fn=AsyncMock(return_value=(MagicMock(display_name="BRAS-DYN"), dyn_client2)),
        get_syslog_fn=AsyncMock(return_value=[{"message": "blocked 100.64.99.5 in AISLADOS_TECNICO"}]),
    )
    assert trace_dyn["bras_session"]["is_quarantined_aislados_tecnico"] is True
    assert len(trace_dyn["recent_syslog"]) == 1

    # 8. Evaluador RPN real de mikrotik_mock_server.py cuando el árbol raíz está montado
    for candidate_root in (Path("/workspace"), Path(__file__).resolve().parents[3]):
        mock_path = candidate_root / "scripts" / "e2e" / "mikrotik_mock_server.py"
        if mock_path.is_file():
            spec = importlib.util.spec_from_file_location("mikrotik_mock_server_rpn_test", mock_path)
            assert spec is not None and spec.loader is not None
            mod = importlib.util.module_from_spec(spec)
            with patch.dict("os.environ", {"E2E_SHARED_DIR": "/tmp"}):
                spec.loader.exec_module(mod)
            q_addr = ["list=AISLADOS_TECNICO", "address=100.64.20.9", "address=100.64.20.9/32", "#|", "#&"]
            assert mod._match_query_tokens({"list": "AISLADOS_TECNICO", "address": "100.64.20.9"}, q_addr) is True
            assert mod._match_query_tokens({"list": "AISLADOS_TECNICO", "address": "100.64.20.9/32"}, q_addr) is True
            assert mod._match_query_tokens({"list": "OTHER_LIST", "address": "100.64.20.9"}, q_addr) is False
            assert mod._match_query_tokens({"list": "AISLADOS_TECNICO", "address": "100.64.20.99"}, q_addr) is False
            assert mod._match_query_tokens({"chain": "forward"}, ["chain=dstnat", "chain=srcnat", "#|!"]) is True
            assert mod._match_query_tokens({"chain": "dstnat"}, ["chain=dstnat", "chain=srcnat", "#|!"]) is False
            break
