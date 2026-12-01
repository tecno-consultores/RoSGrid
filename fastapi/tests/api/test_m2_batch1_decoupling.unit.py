# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias M2 Batch 1: desacoplamiento workers/mcp/compliance y Polish #2-#5."""

import ast
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from scripts.generar_token_mcp import _resolve_or_provision_service_account
from src.api.v1 import backups as api_backups
from src.api.v1 import compliance as api_compliance
from src.api.v1 import field_ops as api_field_ops
from src.mikrotik.discovery import discover_hardware, inspect_router_syslog_config
from src.mikrotik.rsc_export import RouterExportError
from src.mikrotik.rsc_export import export_router_rsc as svc_export_router_rsc
from src.models.core import SystemRoleEnum, Tenant, User
from src.models.inventory import Router
from src.schemas.enterprise import CisPolicyRule
from src.schemas.field_ops import FieldCertifyOrderRequest
from src.schemas.mcp import McpJsonRpcRequest
from src.services.compliance.baselines import compute_config_drift_diff, normalize_rsc_content
from src.services.compliance.cis_evaluator import compute_cis_score_and_grade, evaluate_cis_rules
from src.services.compliance.cis_hardening import (
    CisHardenSecrets,
    apply_cis_hardening_directives,
    resolve_harden_secrets,
)
from src.services.compliance.cis_probes import CisRouterTelemetryState, collect_cis_router_state
from src.services.compliance.drift_revert import (
    apply_revert_baseline,
    parse_cli_directive,
    strip_cli_selectors,
    strip_cli_selectors_raw,
)
from src.services.maintenance import is_window_expired, purge_expired_maintenance_windows
from src.services.mcp_tools.approvals import handle_propose_network_change
from src.services.mcp_tools.catalog import MCP_MUTATION_TOOLS, MCP_TOOLS_CATALOG
from src.services.mcp_tools.protocol import dispatch_mcp_method, execute_tool_call
from src.services.mcp_tools.security import verify_mcp_tenant_enabled
from tests.conftest import make_asserting_audit_mock


def _collect_imports(py_file: Path) -> list[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"))
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            modules.append(node.module)
        elif isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
    return modules


def test_architectural_layer_boundaries_zero_api_imports() -> None:
    """Verifica que workers, services/mcp_tools, services/compliance, maintenance y mikrotik no importen src.api."""
    src_root = Path(__file__).resolve().parents[2] / "src"
    target_paths = [
        *list((src_root / "workers").glob("*.py")),
        *list((src_root / "services" / "mcp_tools").glob("*.py")),
        *list((src_root / "services" / "compliance").glob("*.py")),
        src_root / "services" / "maintenance.py",
        src_root / "mikrotik" / "discovery.py",
        src_root / "mikrotik" / "rsc_export.py",
    ]
    for py_path in target_paths:
        imports = _collect_imports(py_path)
        bad = [mod for mod in imports if mod.startswith("src.api")]
        assert not bad, f"{py_path.name} tiene imports prohibidos hacia src.api: {bad}"


@pytest.mark.asyncio
async def test_mikrotik_discovery_and_syslog_inspection() -> None:
    """Cubre discover_hardware y inspect_router_syslog_config en src/mikrotik/discovery.py."""
    r = Router(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        display_name="Old-Name",
        ros_identity="Old-Id",
        api_base_url="https://10.0.0.1:443",
        serial_number="UNKNOWN",
    )
    client = AsyncMock()
    client.get.side_effect = [
        {"name": "New-Id"},
        {"version": "7.18", "board-name": "CCR2004", "architecture-name": "arm64"},
        {"model": "CCR2004-16G-2S+", "current-firmware": "7.18", "upgrade-firmware": "7.18", "serial-number": "SN-999"},
    ]
    await discover_hardware(client, r)
    assert r.ros_identity == "New-Id"
    assert r.display_name == "New-Id"
    assert r.ros_version == "7.18"
    assert r.serial_number == "SN-999"

    assert (
        inspect_router_syslog_config(
            [{"name": "rosgridsyslog", "target": "remote", "remote": "10.0.0.10"}],
            [{"action": "rosgridsyslog", "disabled": "false"}],
        )
        is True
    )
    assert inspect_router_syslog_config(None, []) is False


@pytest.mark.asyncio
async def test_services_maintenance_purge_expired() -> None:
    """Cubre is_window_expired y purge_expired_maintenance_windows en src/services/maintenance.py."""
    tid = uuid.uuid4()
    now_utc = datetime.now(UTC)
    expired = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=tid,
        title="Ventana Expirada",
        reason="Test",
        router_id=uuid.uuid4(),
        created_by=uuid.uuid4(),
        target_tag=None,
        starts_at=now_utc - timedelta(hours=2),
        ends_at=now_utc - timedelta(minutes=5),
    )
    assert is_window_expired(expired, now_utc) is True
    assert is_window_expired(SimpleNamespace(ends_at="invalid"), now_utc) is False

    sess = AsyncMock()
    scalars_mock = MagicMock()
    scalars_mock.all.return_value = [expired]
    res_mock = MagicMock()
    res_mock.scalars.return_value = scalars_mock
    sess.execute.return_value = res_mock

    audit_mock = make_asserting_audit_mock()
    purged = await purge_expired_maintenance_windows(sess, tenant_id=tid, commit=True, audit_writer=audit_mock)
    assert purged == 1
    audit_mock.assert_awaited_once()
    sess.delete.assert_awaited_once_with(expired)
    sess.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_rsc_export_raises_router_export_error_and_api_translates_to_502() -> None:
    """RouterExportError en mikrotik/rsc_export se traduce a HTTP 502 en api/v1/backups.py."""
    client = AsyncMock()
    client.post.side_effect = Exception("timeout")
    client.get.return_value = []

    with pytest.raises(RouterExportError) as domain_exc:
        await svc_export_router_rsc(client)
    assert domain_exc.value.status_code == 502

    with pytest.raises(HTTPException) as http_exc:
        await api_backups.export_router_rsc(client)
    assert http_exc.value.status_code == 502


def test_polish_2_queue_matches_target_ip_empty_whitespace_and_cidr() -> None:
    """Polish #2: target_ip en blanco o '/32' jamás debe hacer match con entradas vacías."""
    assert api_field_ops._queue_matches_target_ip("10.0.0.1,", "   ") is False
    assert api_field_ops._queue_matches_target_ip("", "/32") is False
    assert api_field_ops._queue_matches_target_ip("10.0.0.1,", "/32") is False
    assert api_field_ops._queue_matches_target_ip(None, "   ") is False
    assert api_field_ops._queue_matches_target_ip("10.0.0.1/32,10.0.0.2/32", "10.0.0.1/32") is True
    assert api_field_ops._queue_matches_target_ip("10.0.0.10/32", "10.0.0.1") is False


def test_polish_3_strip_cli_selectors_quoted_closing_bracket() -> None:
    """Polish #3: un ']' dentro de comillas en [ find ... ] no debe filtrarse a targets ni romper parseo."""
    cmd = '/interface bridge set [ find comment="a ] b" ] dhcp-snooping=yes'
    assert "comment=" not in strip_cli_selectors_raw(cmd)
    menu, verb, targets, kv = parse_cli_directive(cmd)
    assert (menu, verb, targets, kv) == ("/interface/bridge", "set", [], {"dhcp-snooping": "yes"})

    cmd_preserve = '/ip firewall filter add chain=input comment="keep [brackets] safe"'
    m2, v2, t2, kv2 = parse_cli_directive(cmd_preserve)
    assert (m2, v2, t2, kv2) == (
        "/ip/firewall/filter",
        "add",
        [],
        {"chain": "input", "comment": "keep [brackets] safe"},
    )

    assert strip_cli_selectors(["[", "find", 'comment="a ] b"', "]", "bridge1"]) == ["bridge1"]
    assert api_compliance._strip_cli_selectors(["[", "find", 'comment="a ] b"', "]", "ether1"]) == ["ether1"]


@pytest.mark.asyncio
async def test_polish_4_generar_token_mcp_initializes_password_history() -> None:
    """Polish #4: generar_token_mcp inicializa password_history_hashes=[pwd_hash] en ambos caminos."""
    tid = uuid.uuid4()
    tenant = Tenant(id=tid, name="ISP Test", slug="isp-test")

    # Camino 1: usuario nuevo SERVICE_ACCOUNT
    sess_new = AsyncMock()
    res_none = MagicMock()
    res_none.scalar_one_or_none.return_value = None
    res_tenant = MagicMock()
    res_tenant.scalar_one_or_none.return_value = tenant
    sess_new.execute.side_effect = [res_none, res_tenant]
    sess_new.add = MagicMock()

    user_new, _ = await _resolve_or_provision_service_account(sess_new, "hermes-bot", "isp-test", None)
    assert user_new.role == SystemRoleEnum.SERVICE_ACCOUNT
    assert user_new.password_history_hashes == [user_new.password_hash]

    # Camino 2: usuario existente humano -> crea fallback <username>_mcp
    human_user = User(
        id=uuid.uuid4(),
        tenant_id=tid,
        username="op1",
        email="op1@isp-test.local",
        full_name="Op 1",
        password_hash="h1",
        password_history_hashes=["h1"],
        role=SystemRoleEnum.TENANT_ADMIN,
    )
    sess_fb = AsyncMock()
    res_human = MagicMock()
    res_human.scalar_one_or_none.return_value = human_user
    res_t2 = MagicMock()
    res_t2.scalar_one_or_none.return_value = tenant
    res_no_mcp = MagicMock()
    res_no_mcp.scalar_one_or_none.return_value = None
    sess_fb.execute.side_effect = [res_human, res_t2, res_no_mcp]
    sess_fb.add = MagicMock()

    user_fb, _ = await _resolve_or_provision_service_account(sess_fb, "op1", "isp-test", None)
    assert user_fb.username == "op1_mcp"
    assert user_fb.password_history_hashes == [user_fb.password_hash]


@pytest.mark.asyncio
async def test_polish_5_certify_installation_decomposed_paths() -> None:
    """Polish #5: certify_installation crea orden si no existe, actualiza servicio y publica GPS."""
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    svc_id = uuid.uuid4()
    rid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.FIELD_TECH.value, "preferred_username": "tech1"}
    req = MagicMock(client=MagicMock(host="10.0.0.5"), headers={})

    svc_obj = SimpleNamespace(
        id=svc_id,
        tenant_id=tid,
        router_id=rid,
        endpoint_identifier="EP-1",
        status=None,
        onu_serial_number=None,
        onu_mac_address=None,
        latitude=None,
        longitude=None,
    )
    db = AsyncMock()
    db.add = MagicMock()
    res_empty = MagicMock()
    res_empty.scalars.return_value.all.return_value = []
    res_svc = MagicMock()
    res_svc.scalar_one_or_none.return_value = svc_obj
    db.execute.side_effect = [res_empty, res_svc, res_svc]

    async def _fake_refresh(obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()

    db.refresh.side_effect = _fake_refresh

    payload = FieldCertifyOrderRequest(
        customer_service_id=svc_id,
        onu_scanned_serial="HWTC123456",
        onu_scanned_mac="AA:BB:CC:DD:EE:FF",
        tech_latitude=Decimal("10.4806"),
        tech_longitude=Decimal("-66.9036"),
        customer_signature_svg="<svg/>",
        notes="Instalado OK",
    )

    with (
        patch("src.api.v1.field_ops.write_audit_log", make_asserting_audit_mock()) as mock_audit,
        patch("src.api.v1.field_ops.publish_network_service_event", AsyncMock()) as mock_pub,
    ):
        order = await api_field_ops.certify_installation(payload=payload, request=req, db=db, claims=claims)
        assert order.onu_scanned_serial == "HWTC123456"
        assert svc_obj.onu_serial_number == "HWTC123456"
        mock_audit.assert_awaited_once()
        mock_pub.assert_awaited_once()


@pytest.mark.asyncio
async def test_mcp_tools_services_protocol_and_catalog_parity() -> None:
    """Cubre catálogo, seguridad tenant, Maker-Checker y protocolo en src/services/mcp_tools."""
    assert len(MCP_TOOLS_CATALOG) == 36
    assert len(MCP_MUTATION_TOOLS) == 7

    db = AsyncMock()
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SERVICE_ACCOUNT.value}

    # Tenant con ai_mcp_integration_enabled=False -> 403
    tenant_disabled = Tenant(id=tid, name="Disabled", slug="dis", ai_mcp_integration_enabled=False)
    res_t = MagicMock()
    res_t.scalar_one_or_none.return_value = tenant_disabled
    db.execute.return_value = res_t
    with pytest.raises(HTTPException) as exc_dis:
        await verify_mcp_tenant_enabled(db, tid)
    assert exc_dis.value.status_code == 403

    # Invariante Maker-Checker violado en mutation tool -> 500
    async def _bad_mut(_db: object, _t: object, _u: object, _c: object, _a: object) -> dict[str, str]:
        return {"status": "EXECUTED_WITHOUT_APPROVAL"}

    with pytest.raises(HTTPException) as exc_inv:
        await execute_tool_call(
            McpJsonRpcRequest(
                id=1, method="tools/call", params={"name": "rosgrid_isolate_subscriber", "arguments": {}}
            ),
            db,
            tid,
            uid,
            claims,
            "127.0.0.1",
            handlers_map={"rosgrid_isolate_subscriber": _bad_mut},
            feature_verifier=AsyncMock(),
        )
    assert exc_inv.value.status_code == 500

    # Propose network change rechaza rutas prohibidas
    router_obj = Router(id=uuid.uuid4(), tenant_id=tid, display_name="R1", api_base_url="https://10.0.0.1:443")
    res_r = MagicMock()
    res_r.scalar_one_or_none.return_value = router_obj
    db.execute.return_value = res_r
    with pytest.raises(HTTPException) as exc_forb:
        await handle_propose_network_change(
            db,
            tid,
            uid,
            {**claims, "all_r": True},
            {
                "router_id": str(router_obj.id),
                "ros_path": "/user/add",
                "http_method": "POST",
                "payload": {},
            },
        )
    assert exc_forb.value.status_code == 403

    # dispatch_mcp_method ping
    pong = await dispatch_mcp_method(
        McpJsonRpcRequest(id=9, method="ping"),
        db,
        tid,
        uid,
        claims,
        "127.0.0.1",
        handlers_map={},
    )
    assert pong.result == {}


@pytest.mark.asyncio
async def test_compliance_services_probes_evaluator_hardening_and_drift() -> None:
    """Cubre los módulos extraídos en src/services/compliance/."""
    assert normalize_rsc_content("# jan/01/2026 by RouterOS\n/ip dns set\n") == ["/ip dns set"]
    drift, added, removed, _ = compute_config_drift_diff("/ip dns set", "/ip dns set\n/ip proxy set", "base", "R1")
    assert drift is True
    assert added == ["/ip proxy set"]
    assert removed == []

    # apply_revert_baseline con comando soportado y no soportado
    cli = AsyncMock()
    cli.post = AsyncMock(return_value={})
    revert_res = await apply_revert_baseline(cli, "/ip dns set allow-remote-requests=no\n/system identity set name=R1")
    assert revert_res["applied_commands"] == 1
    assert revert_res["unsupported_commands"] == ["/system identity set name=R1"]

    # collect_cis_router_state + evaluate_cis_rules + compute_cis_score_and_grade
    cis_cli = AsyncMock()

    async def _mock_cis_get(path: str) -> list[dict[str, Any]]:
        if path == "/ip/service":
            return [
                {"name": "telnet", "disabled": True},
                {"name": "ftp", "disabled": True},
                {"name": "www", "disabled": True},
                {"name": "api", "disabled": True},
            ]
        return []

    cis_cli.get.side_effect = _mock_cis_get
    state = await collect_cis_router_state(cis_cli, uuid.uuid4())
    assert isinstance(state, CisRouterTelemetryState)

    rule = CisPolicyRule(
        code="CIS-1.1",
        title="Disable insecure",
        category="CONTROL_PLANE",
        weight=15,
        severity="HIGH",
        enabled=True,
        remediation_cmd="/ip service set telnet disabled=yes",
        profile_target="ALL",
    )
    res_list, earned, active_w, passed_c, total_c = evaluate_cis_rules([rule], {"CIS-1.1"}, state)
    assert len(res_list) == 1 and res_list[0].passed is True
    assert (earned, active_w, passed_c, total_c) == (15, 15, 1, 1)
    assert compute_cis_score_and_grade(earned, active_w) == (100, "A")

    # resolve_harden_secrets & apply_cis_hardening_directives
    sec_cfg = resolve_harden_secrets(["CIS-ISP-6", "CIS-CORP-8"], None, None)
    assert sec_cfg.backup_password and sec_cfg.ospf_auth_key
    harden_res = await apply_cis_hardening_directives(AsyncMock(), ["CIS-ISP-7"], CisHardenSecrets())
    assert harden_res["status"] == "ok"
    assert harden_res["applied_codes"] == ["CIS-ISP-7"]
    assert harden_res["failed_codes"] == []
