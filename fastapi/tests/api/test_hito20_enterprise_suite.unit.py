# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias para Hito 20: Suite Corporativa de Gestión de Flota y Cumplimiento Normativo.

Cubre Sub-tareas 20.1 a 20.6 / docs/specs/33:
- 20.1: Config Drift & Auto-Revert a Golden Templates
- 20.2: Orquestador SD-WAN WireGuard Hub & Spoke y Failover Multi-WAN
- 20.3: Auditoría Automatizada CIS Benchmark y Auto-Hardening
- 20.4: Conmutación Segura, DHCP Snooping y Mitigación de Rogue DHCP
- 20.5: Telemetría de SLA en Tiempo Real y Exportación de Informes
- 20.6: Gestión Centralizada de Wi-Fi CAPsMAN / WiFiWave2
"""

import uuid
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.api.v1.compliance import (
    auto_harden_router,
    check_config_drift,
    create_golden_template,
    list_golden_templates,
    revert_config_drift,
    run_cis_audit,
)
from src.api.v1.sdwan import (
    configure_multi_wan_failover,
    get_sdwan_topology,
    provision_spoke_tunnel,
)
from src.api.v1.sla import (
    _parse_ros7_ping_time_ms,
    export_sla_report,
    get_sla_discovered_targets,
    get_sla_metrics,
    run_sla_probe,
)
from src.api.v1.switching import (
    enable_dhcp_snooping,
    get_dhcp_snooping_state,
    isolate_rogue_port,
    list_rogue_dhcp_alerts,
)
from src.api.v1.wifi import (
    create_capsman_ssid,
    get_capsman_overview,
    list_capsman_ssids,
    list_wifi_clients,
)
from src.models.core import SystemRoleEnum
from src.models.inventory import Router, RouterNetworkRoleEnum
from src.models.operations import GoldenConfigTemplate, SdwanSpokeTunnel, SlaProbeMetric
from src.schemas.enterprise import (
    CisAutoHardenRequest,
    ConfigDriftRevertRequest,
    DhcpSnoopingEnableRequest,
    GoldenTemplateCreateRequest,
    RogueDhcpIsolatePortRequest,
    SdwanMultiWanFailoverRequest,
    SdwanProvisionSpokeRequest,
    SlaProbeRunRequest,
    WifiSsidProfile,
)
from tests.conftest import make_asserting_audit_mock


class MockDbResult:
    def __init__(self, items: list[object] | None = None) -> None:
        self._items = items or []

    def scalar_one_or_none(self) -> object | None:
        return self._items[0] if self._items else None

    def scalars(self) -> "MockDbResult":
        return self

    def all(self) -> list[object]:
        return self._items


@pytest.fixture
def sample_tenant_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def sample_claims(sample_tenant_id: uuid.UUID) -> dict[str, str]:
    return {
        "sub": str(uuid.uuid4()),
        "tid": str(sample_tenant_id),
        "username": "admin_audit",
        "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value,
    }


@pytest.fixture
def mock_request() -> MagicMock:
    req = MagicMock()
    req.client.host = "192.168.1.100"
    req.headers = {"user-agent": "RoSGrid-QA-Browser/1.0"}
    return req


# ============================================================================
# Sub-tarea 20.1 & 20.3: Config Drift, Golden Templates & CIS Benchmark
# ============================================================================


@pytest.mark.asyncio
async def test_golden_templates_listing_and_creation(
    sample_tenant_id: uuid.UUID, sample_claims: dict[str, str]
) -> None:
    db = AsyncMock()
    db.add = MagicMock()
    # List when empty returns canonical default baselines
    db.execute.return_value = MockDbResult([])
    defaults = await list_golden_templates(db=db, claims=sample_claims)
    assert len(defaults) == 4
    assert any(t.network_role == "BRANCH" for t in defaults)

    # Creation of customized template
    payload = GoldenTemplateCreateRequest(
        name="Baseline-Core-Strict",
        network_role="CORE",
        baseline_rsc_content="/ip service set telnet disabled=yes\n/system ntp client set enabled=yes",
        enforce_strict_firewall=True,
        enforce_ntp_dns=True,
    )
    res = await create_golden_template(payload=payload, db=db, claims=sample_claims)
    assert res.name == "Baseline-Core-Strict"
    assert res.network_role == "CORE"
    added_objs = [c.args[0] for c in db.add.call_args_list]
    assert len(added_objs) == 2
    assert isinstance(added_objs[0], GoldenConfigTemplate)
    assert getattr(added_objs[1], "event_action", None) == "GOLDEN_TEMPLATE_CREATED"
    assert db.commit.await_count >= 1


@pytest.mark.asyncio
async def test_check_config_drift_identifies_unauthorized_changes(
    sample_tenant_id: uuid.UUID, sample_claims: dict[str, str]
) -> None:
    db = AsyncMock()
    router_id = uuid.uuid4()
    mock_router = Router(
        id=router_id,
        tenant_id=sample_tenant_id,
        display_name="Edge-Router-01",
        network_role=RouterNetworkRoleEnum.EDGE_BGP,
        api_base_url="https://10.0.0.1:443",
    )
    tpl = GoldenConfigTemplate(
        id=uuid.uuid4(),
        tenant_id=sample_tenant_id,
        name="Baseline-EDGE-Default",
        network_role="EDGE",
        baseline_rsc_content="/ip service set telnet disabled=yes\n/ip service set ftp disabled=yes",
    )

    db.execute.side_effect = [
        MockDbResult([mock_router]),
        MockDbResult([tpl]),
    ]

    mock_client = AsyncMock()
    # Simulate active config with unauthorized telnet enabled via RouterOS v7 POST /export
    mock_client.get.return_value = []
    mock_client.post.return_value = {
        "ret": "/ip service set telnet disabled=no\n/ip service set ftp disabled=yes\n/ip firewall filter add chain=input action=accept"
    }

    with (
        patch("src.api.v1.compliance.get_router_and_client", return_value=(mock_router, mock_client)),
        patch("src.mikrotik.rsc_export.asyncio.sleep", AsyncMock()),
    ):
        res = await check_config_drift(router_id=router_id, db=db, claims=sample_claims)
        assert res.drift_detected is True
        assert res.router_name == "Edge-Router-01"
        assert res.total_drift_lines > 0


@pytest.mark.asyncio
async def test_revert_config_drift_executes_safemode_and_worm_audit(
    sample_tenant_id: uuid.UUID, sample_claims: dict[str, str], mock_request: MagicMock
) -> None:
    db = AsyncMock()
    router_id = uuid.uuid4()
    mock_router = Router(
        id=router_id,
        tenant_id=sample_tenant_id,
        display_name="Branch-Router-01",
        network_role=RouterNetworkRoleEnum.CORPORATE_CPE,
        api_base_url="https://10.0.0.2:443",
    )
    db.execute.return_value = MockDbResult([mock_router])

    mock_client = AsyncMock()
    mock_audit_entry = MagicMock()
    mock_audit_entry.id = uuid.uuid4()

    with (
        patch("src.api.v1.compliance.get_router_and_client", return_value=(mock_router, mock_client)),
        patch("src.api.v1.compliance.execute_safe_mutation", AsyncMock(return_value={"applied": 5})) as mock_safe,
        patch(
            "src.api.v1.compliance.write_audit_log", make_asserting_audit_mock(return_value=mock_audit_entry)
        ) as mock_audit,
    ):
        payload = ConfigDriftRevertRequest(router_id=router_id)
        res = await revert_config_drift(payload=payload, request=mock_request, db=db, claims=sample_claims)
        assert res.status == "REVERTED_SUCCESSFULLY"
        assert res.executed_safemode is True
        mock_safe.assert_called_once()
        mock_audit.assert_called_once()


@pytest.mark.asyncio
async def test_audit_router_cis_benchmark_score_and_auto_hardening(
    sample_tenant_id: uuid.UUID, sample_claims: dict[str, str], mock_request: MagicMock
) -> None:
    db = AsyncMock()
    router_id = uuid.uuid4()
    mock_router = Router(
        id=router_id,
        tenant_id=sample_tenant_id,
        display_name="Core-Switch-01",
        network_role=RouterNetworkRoleEnum.CORE,
        api_base_url="https://10.0.0.3:443",
    )
    db.execute.return_value = MockDbResult([mock_router])

    mock_client = AsyncMock()
    mock_client.get.return_value = [
        {"name": "telnet", "disabled": True},
        {"name": "ftp", "disabled": True},
        {"name": "www", "disabled": True},
        {"name": "api", "disabled": True},
    ]

    with patch("src.api.v1.compliance.get_router_and_client", return_value=(mock_router, mock_client)):
        audit_res = await run_cis_audit(router_id=router_id, db=db, claims=sample_claims)
        assert audit_res.router_name == "Core-Switch-01"
        assert audit_res.security_score >= 0
        assert len(audit_res.directives) == 36

    # Auto-Hardening
    mock_audit_entry = MagicMock()
    mock_audit_entry.id = uuid.uuid4()
    with (
        patch("src.api.v1.compliance.get_router_and_client", return_value=(mock_router, mock_client)),
        patch("src.api.v1.compliance.execute_safe_mutation", AsyncMock(return_value={"status": "ok"})) as mock_safe,
        patch(
            "src.api.v1.compliance.write_audit_log", make_asserting_audit_mock(return_value=mock_audit_entry)
        ) as mock_audit,
    ):
        harden_payload = CisAutoHardenRequest(router_id=router_id, directive_codes_to_apply=["CIS-1.1", "CIS-1.3"])
        harden_res = await auto_harden_router(
            router_id=router_id, payload=harden_payload, request=mock_request, db=db, claims=sample_claims
        )
        assert harden_res.new_security_score > 0
        assert harden_res.applied_directives_count == 2
        assert harden_res.executed_under_safemode is True
        mock_safe.assert_called_once()
        mock_audit.assert_called_once()

        # Hardening global completo (score real desde re-auditoría CIS, sin score fabricado)
        full_payload = CisAutoHardenRequest(router_id=router_id)
        full_res = await auto_harden_router(
            router_id=router_id, payload=full_payload, request=mock_request, db=db, claims=sample_claims
        )
        expected_audit = await run_cis_audit(router_id=router_id, db=db, claims=sample_claims)
        assert full_res.new_security_score == expected_audit.security_score
        assert full_res.applied_directives_count == 23


# ============================================================================
# Sub-tarea 20.2: SD-WAN WireGuard Hub & Spoke & Failover
# ============================================================================


@pytest.mark.asyncio
async def test_provision_sdwan_spoke_and_topology(
    sample_tenant_id: uuid.UUID, sample_claims: dict[str, str], mock_request: MagicMock
) -> None:
    db = AsyncMock()
    db.add = MagicMock()
    hub_id = uuid.uuid4()
    spoke_id = uuid.uuid4()

    hub_router = Router(
        id=hub_id,
        tenant_id=sample_tenant_id,
        display_name="Hub-Central",
        network_role=RouterNetworkRoleEnum.CORE,
        api_base_url="https://200.1.1.1:443",
    )
    spoke_router = Router(
        id=spoke_id,
        tenant_id=sample_tenant_id,
        display_name="Spoke-Sucursal-Maracaibo",
        network_role=RouterNetworkRoleEnum.CORPORATE_CPE,
        api_base_url="https://190.2.2.2:443",
    )

    db.execute.side_effect = [
        MockDbResult([hub_router]),
        MockDbResult([spoke_router]),
        MockDbResult([]),  # No existing tunnel
    ]

    mock_audit_entry = MagicMock()
    mock_audit_entry.id = uuid.uuid4()

    hub_client = AsyncMock()
    hub_client.get.side_effect = [
        [],  # /interface/wireguard (missing -> PUT creates)
        [],  # /ip/address
        [],  # /interface/wireguard/peers
    ]
    hub_client.put.return_value = {".id": "*W1", "public-key": "HubWgRealPubKey111111111111111111111111111="}
    hub_client.close = AsyncMock()

    spoke_client = AsyncMock()
    spoke_client.get.side_effect = [
        [],  # /interface/wireguard
        [],  # /ip/address
        [],  # /interface/wireguard/peers
    ]
    spoke_client.put.return_value = {".id": "*W2", "public-key": "SpokeWgRealPubKey2222222222222222222222222="}
    spoke_client.close = AsyncMock()

    async def _fake_router_client(rid: uuid.UUID, *args: Any, **kwargs: Any) -> tuple[Router, AsyncMock]:
        if rid == hub_id:
            return hub_router, hub_client
        return spoke_router, spoke_client

    async def _run_coro(client: Any, menu: str, action: str, coro_fn: Any, **kw: Any) -> Any:
        return await coro_fn()

    with (
        patch("src.api.v1.sdwan.get_router_and_client", side_effect=_fake_router_client),
        patch("src.api.v1.sdwan.execute_safe_mutation", AsyncMock(side_effect=_run_coro)),
        patch(
            "src.api.v1.sdwan.write_audit_log", make_asserting_audit_mock(return_value=mock_audit_entry)
        ) as mock_sdwan_audit1,
    ):
        req = SdwanProvisionSpokeRequest(
            hub_router_id=hub_id,
            spoke_router_id=spoke_id,
            spoke_name="Maracaibo-Branch",
            routing_protocol="BGP",
            multi_wan_failover_enabled=True,
        )
        tunnel_res = await provision_spoke_tunnel(payload=req, request=mock_request, db=db, claims=sample_claims)
        assert tunnel_res.spoke_name == "Maracaibo-Branch"
        assert tunnel_res.status == "ACTIVE"
        assert tunnel_res.routing_protocol == "BGP"
        assert tunnel_res.spoke_public_key == "SpokeWgRealPubKey2222222222222222222222222="
        assert tunnel_res.rx_bytes == 0
        assert tunnel_res.tx_bytes == 0
        assert tunnel_res.latency_ms == 0.0
        db.add.assert_called_once()
        mock_sdwan_audit1.assert_awaited_once()
        hub_client.close.assert_awaited_once()
        spoke_client.close.assert_awaited_once()

    # Topology query with live WireGuard peers & ICMP ping
    tunnel_obj = SdwanSpokeTunnel(
        id=uuid.uuid4(),
        tenant_id=sample_tenant_id,
        hub_router_id=hub_id,
        spoke_router_id=spoke_id,
        spoke_name="Maracaibo-Branch",
        interface_name="wg-sdwan0",
        allocated_subnet="10.250.0.0/31",
        hub_endpoint="200.1.1.1:51820",
        spoke_public_key="SpokeWgRealPubKey2222222222222222222222222=",
        routing_protocol="BGP",
        multi_wan_failover_enabled=True,
        status="ACTIVE",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db.execute.side_effect = [
        MockDbResult([tunnel_obj]),
        MockDbResult([hub_router]),
    ]
    topo_hub_client = AsyncMock()
    topo_hub_client.get.return_value = [
        {
            ".id": "*P1",
            "interface": "wg-sdwan0",
            "public-key": "SpokeWgRealPubKey2222222222222222222222222=",
            "rx": "987654",
            "tx": "1234567",
            "last-handshake": "15s",
        }
    ]
    topo_hub_client.post.return_value = [{"time": "6ms400us", "packet-loss": "0"}]
    topo_hub_client.close = AsyncMock()
    with patch("src.api.v1.sdwan.get_router_and_client", AsyncMock(return_value=(hub_router, topo_hub_client))):
        topo = await get_sdwan_topology(tenant_id=sample_tenant_id, db=db, claims=sample_claims)
    assert topo.total_spokes == 1
    assert topo.active_spokes == 1
    assert len(topo.tunnels) == 1
    assert topo.tunnels[0].rx_bytes == 987654
    assert topo.tunnels[0].tx_bytes == 1234567
    assert topo.tunnels[0].latency_ms == 6.4
    topo_hub_client.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_deploy_multi_wan_failover_policy(
    sample_tenant_id: uuid.UUID, sample_claims: dict[str, str], mock_request: MagicMock
) -> None:
    db = AsyncMock()
    router_id = uuid.uuid4()
    mock_router = Router(
        id=router_id,
        tenant_id=sample_tenant_id,
        display_name="DualWAN-Branch",
        network_role=RouterNetworkRoleEnum.CORPORATE_CPE,
        api_base_url="https://10.0.0.10:443",
    )
    db.execute.return_value = MockDbResult([mock_router])

    mock_client = AsyncMock()
    with (
        patch("src.api.v1.sdwan.get_router_and_client", return_value=(mock_router, mock_client)),
        patch("src.api.v1.sdwan.execute_safe_mutation", AsyncMock(return_value={"status": "deployed"})),
        patch("src.api.v1.sdwan.write_audit_log", make_asserting_audit_mock()) as mock_sdwan_audit2,
    ):
        failover_req = SdwanMultiWanFailoverRequest(
            router_id=router_id,
            primary_wan_interface="ether1-fiber",
            backup_wan_interface="lte1",
            check_host="1.1.1.1",
            failover_threshold_ms=80.0,
        )
        res = await configure_multi_wan_failover(
            payload=failover_req, request=mock_request, db=db, claims=sample_claims
        )
        assert res.failover_policy_deployed is True
        assert res.deployed_under_safemode is True
        mock_sdwan_audit2.assert_awaited_once()


# ============================================================================
# Sub-tarea 20.4: Switching & Rogue DHCP Isolation
# ============================================================================


@pytest.mark.asyncio
async def test_dhcp_snooping_state_and_enable(
    sample_tenant_id: uuid.UUID, sample_claims: dict[str, str], mock_request: MagicMock
) -> None:
    db = AsyncMock()
    router_id = uuid.uuid4()
    mock_router = Router(
        id=router_id,
        tenant_id=sample_tenant_id,
        display_name="CRS328-Switch",
        network_role=RouterNetworkRoleEnum.DISTRIBUTION_SWITCH,
        api_base_url="https://10.0.0.20:443",
    )
    db.execute.return_value = MockDbResult([mock_router])

    mock_client = AsyncMock()
    mock_client.get.side_effect = [
        [{"name": "bridge1", "dhcp-snooping": "true"}],
        [{"bridge": "bridge1", "interface": "sfp-sfpplus1", "trusted": "true"}],
    ]

    with patch("src.api.v1.switching.get_router_and_client", return_value=(mock_router, mock_client)):
        state_res = await get_dhcp_snooping_state(router_id=router_id, db=db, claims=sample_claims)
        assert len(state_res) == 1
        assert state_res[0].bridge_name == "bridge1"
        assert state_res[0].dhcp_snooping_enabled is True
        assert "sfp-sfpplus1" in state_res[0].trusted_ports

    # Enable DHCP Snooping with trusted and untrusted ports + Option 82 (Hito 28.4)
    with (
        patch("src.api.v1.switching.get_router_and_client", return_value=(mock_router, mock_client)),
        patch("src.api.v1.switching.execute_safe_mutation", AsyncMock(return_value={"status": "ok"})),
        patch("src.api.v1.switching.write_audit_log", make_asserting_audit_mock()) as mock_sw_audit1,
    ):
        enable_req = DhcpSnoopingEnableRequest(
            router_id=router_id,
            bridge_name="bridge1",
            enabled=True,
            add_dhcp_option82=True,
            trusted_ports=["sfp-sfpplus1", "ether1"],
            untrusted_ports=["ether2", "ether3"],
        )
        en_res = await enable_dhcp_snooping(payload=enable_req, request=mock_request, db=db, claims=sample_claims)
        assert en_res.dhcp_snooping_enabled is True
        assert en_res.add_dhcp_option82 is True
        assert "ether1" in en_res.trusted_ports

        # Disable DHCP Snooping
        disable_req = DhcpSnoopingEnableRequest(
            router_id=router_id,
            bridge_name="bridge1",
            enabled=False,
            add_dhcp_option82=False,
            trusted_ports=[],
        )
        dis_res = await enable_dhcp_snooping(payload=disable_req, request=mock_request, db=db, claims=sample_claims)
        assert dis_res.dhcp_snooping_enabled is False
        assert mock_sw_audit1.await_count == 2
        assert db.commit.await_count >= 2


@pytest.mark.asyncio
async def test_mutate_bridge_snooping_on_ros_tolerant_to_option82_error() -> None:
    """Verifica que _mutate_bridge_snooping_on_ros ejecuta dhcp-snooping de forma aislada

    y no se aborta si RouterOS v7 arroja error ante 'add-dhcp-option82' (Spec 90 / Hito 30.13).
    """
    from src.api.v1.switching import _mutate_bridge_snooping_on_ros

    mock_client = AsyncMock()

    async def _mock_post(endpoint: str, json_data: dict[str, Any] | None = None) -> dict[str, Any]:
        if endpoint == "/interface/bridge/set" and "add-dhcp-option82" in (json_data or {}):
            raise RuntimeError("RouterOS REST API Error [400]: unknown parameter add-dhcp-option82")
        return {"status": "ok"}

    mock_client.post.side_effect = _mock_post

    req = DhcpSnoopingEnableRequest(
        router_id=uuid.uuid4(),
        bridge_name="bridge11",
        enabled=True,
        add_dhcp_option82=True,
        trusted_ports=["ether1"],
        untrusted_ports=["ether2"],
    )

    # Debe ejecutarse sin elevar excepción a pesar del fallo tolerante en add-dhcp-option82
    await _mutate_bridge_snooping_on_ros(mock_client, req, ["ether1"])

    # Se debió llamar /interface/bridge/set primero con solo dhcp-snooping
    assert mock_client.post.await_count >= 3
    first_call = mock_client.post.call_args_list[0]
    assert first_call.args[0] == "/interface/bridge/set"
    assert first_call.kwargs["json_data"] == {"numbers": "bridge11", "dhcp-snooping": "yes"}
    # La segunda llamada intentó add-dhcp-option82
    second_call = mock_client.post.call_args_list[1]
    assert second_call.args[0] == "/interface/bridge/set"
    assert second_call.kwargs["json_data"] == {"numbers": "bridge11", "add-dhcp-option82": "yes"}
    # La tercera llamada configuró puertos trusted
    third_call = mock_client.post.call_args_list[2]
    assert third_call.args[0] == "/interface/bridge/port/set"
    assert third_call.kwargs["json_data"] == {"numbers": "ether1", "trusted": "yes"}


@pytest.mark.asyncio
async def test_rogue_dhcp_detection_and_port_isolation(
    sample_tenant_id: uuid.UUID, sample_claims: dict[str, str], mock_request: MagicMock
) -> None:
    db = AsyncMock()
    router_id = uuid.uuid4()
    mock_router = Router(
        id=router_id,
        tenant_id=sample_tenant_id,
        display_name="Edge-Access-01",
        network_role=RouterNetworkRoleEnum.CORPORATE_CPE,
        api_base_url="https://10.0.0.30:443",
    )
    db.execute.return_value = MockDbResult([mock_router])

    mock_client = AsyncMock()
    mock_client.get.return_value = []
    with patch("src.api.v1.switching.get_router_and_client", return_value=(mock_router, mock_client)):
        alerts_empty = await list_rogue_dhcp_alerts(router_id=router_id, db=db, claims=sample_claims)
        assert len(alerts_empty) == 0

    mock_client.get.return_value = [
        {
            ".id": "*1",
            "interface": "ether14",
            "unknown-server": "B8:69:F4:11:22:33",
            "valid-server": "192.168.1.1",
        }
    ]
    with patch("src.api.v1.switching.get_router_and_client", return_value=(mock_router, mock_client)):
        alerts = await list_rogue_dhcp_alerts(router_id=router_id, db=db, claims=sample_claims)
        assert len(alerts) == 1
        assert alerts[0].rogue_server_mac == "B8:69:F4:11:22:33"
        assert alerts[0].interface_name == "ether14"

    # Isolate port
    mock_audit = MagicMock()
    mock_audit.id = uuid.uuid4()

    with (
        patch("src.api.v1.switching.get_router_and_client", return_value=(mock_router, mock_client)),
        patch("src.api.v1.switching.execute_safe_mutation", AsyncMock(return_value={"isolated": True})),
        patch(
            "src.api.v1.switching.write_audit_log", make_asserting_audit_mock(return_value=mock_audit)
        ) as mock_sw_audit2,
    ):
        iso_req = RogueDhcpIsolatePortRequest(
            router_id=router_id,
            interface_name="ether4",
            reason="Unauthorized DHCP server offering 192.168.1.0/24 leases",
        )
        iso_res = await isolate_rogue_port(payload=iso_req, request=mock_request, db=db, claims=sample_claims)
        assert iso_res.isolated is True
        assert iso_res.interface_name == "ether4"
        assert iso_res.executed_under_safemode is True
        mock_sw_audit2.assert_awaited_once()


# ============================================================================
# Sub-tarea 20.5: SLA Tracker & Exportación de Reportes
# ============================================================================


@pytest.mark.asyncio
async def test_sla_metrics_query_and_probe_trigger(sample_tenant_id: uuid.UUID, sample_claims: dict[str, str]) -> None:
    db = AsyncMock()
    db.add = MagicMock()
    router_id = uuid.uuid4()
    mock_router = Router(
        id=router_id,
        tenant_id=sample_tenant_id,
        display_name="SLA-Core-Gateway",
        network_role=RouterNetworkRoleEnum.CORE,
        api_base_url="https://10.0.0.40:443",
    )
    mock_metric = SlaProbeMetric(
        id=uuid.uuid4(),
        tenant_id=sample_tenant_id,
        router_id=router_id,
        target_host="8.8.8.8",
        target_name="Google-DNS",
        uptime_percent=99.98,
        avg_latency_ms=12.4,
        p95_latency_ms=18.5,
        p99_latency_ms=25.0,
        jitter_ms=1.8,
        packet_loss_pct=0.0,
        sla_threshold_ms=50.0,
        compliance_status="COMPLIANT",
        recorded_at=datetime.now(UTC),
    )
    db.execute.side_effect = [
        MockDbResult([mock_router]),
        MockDbResult([mock_metric]),
        MockDbResult([mock_router]),  # for run_sla_probe
    ]

    metrics = await get_sla_metrics(router_id=router_id, limit=20, db=db, claims=sample_claims)
    assert len(metrics) == 1
    assert metrics[0].target_host == "8.8.8.8"
    assert metrics[0].compliance_status == "COMPLIANT"

    # Immediate Probe
    mock_client = AsyncMock()
    mock_client.post.return_value = [
        {"time": "10ms"},
        {"time": "12ms"},
        {"time": "14ms"},
        {"time": "15ms"},
        {"time": "16ms"},
    ]
    with patch("src.api.v1.sla.get_router_and_client", return_value=(mock_router, mock_client)):
        probe_req = SlaProbeRunRequest(
            router_id=router_id,
            target_host="8.8.8.8",
            target_name="Google-DNS",
            sla_threshold_ms=50.0,
            count=5,
        )
        probe_res = await run_sla_probe(payload=probe_req, db=db, claims=sample_claims)
        assert probe_res.target_host == "8.8.8.8"
        assert probe_res.avg_latency_ms > 0
        assert probe_res.compliance_status == "COMPLIANT"
        db.add.assert_called_once()


@pytest.mark.asyncio
async def test_export_sla_compliance_report(sample_tenant_id: uuid.UUID, sample_claims: dict[str, str]) -> None:
    db = AsyncMock()
    mock_metric = SlaProbeMetric(
        id=uuid.uuid4(),
        tenant_id=sample_tenant_id,
        router_id=uuid.uuid4(),
        target_host="1.1.1.1",
        target_name="Cloudflare",
        uptime_percent=99.99,
        avg_latency_ms=8.5,
        p95_latency_ms=12.0,
        p99_latency_ms=18.0,
        jitter_ms=0.9,
        packet_loss_pct=0.0,
        sla_threshold_ms=40.0,
        compliance_status="COMPLIANT",
        recorded_at=datetime.now(UTC),
    )
    db.execute.return_value = MockDbResult([mock_metric])

    report = await export_sla_report(db=db, claims=sample_claims)
    assert len(report.metrics) == 1
    assert report.global_uptime_percent > 99.0
    assert report.total_targets_monitored >= 1


def test_parse_ros7_ping_time_ms() -> None:
    """Verifica la conversión exacta de cadenas de tiempo RTT de RouterOS v7 (Hito 28.6)."""
    assert _parse_ros7_ping_time_ms("4ms520us") == 4.52
    assert _parse_ros7_ping_time_ms("650us") == 0.65
    assert _parse_ros7_ping_time_ms("1s15ms") == 1015.0
    assert _parse_ros7_ping_time_ms("12ms") == 12.0
    assert _parse_ros7_ping_time_ms("15.4ms") == 15.4
    assert _parse_ros7_ping_time_ms(14.2) == 14.2
    assert _parse_ros7_ping_time_ms(None) is None
    assert _parse_ros7_ping_time_ms("") is None
    assert _parse_ros7_ping_time_ms("invalid") is None


@pytest.mark.asyncio
async def test_get_sla_discovered_targets_and_real_wan_gateway(
    sample_tenant_id: uuid.UUID, sample_claims: dict[str, str]
) -> None:
    """Verifica el autodescubrimiento de Gateways WAN reales y servidores DNS con presets Quad9 (Hito 28.6)."""
    db = AsyncMock()
    router_id = uuid.uuid4()
    mock_router = Router(
        id=router_id,
        tenant_id=sample_tenant_id,
        display_name="Edge-CCR2004",
        network_role=RouterNetworkRoleEnum.CORE,
        api_base_url="https://10.0.0.1:443",
    )
    db.execute.return_value = MockDbResult([mock_router])

    mock_client = AsyncMock()
    mock_client.get.side_effect = lambda ep: {
        "/ip/route": [
            {
                "dst-address": "0.0.0.0/0",
                "gateway": "10.250.3.1",
                "immediate-gw": "10.250.3.1%ether1",
                "disabled": "false",
                "comment": "Uplink Principal Fibra",
            },
            {
                "dst-address": "192.168.88.0/24",
                "gateway": "bridge1",
            },
        ],
        "/ip/dns": {
            "servers": "1.1.1.1",
            "dynamic-servers": "8.8.8.8",
        },
    }.get(ep, [])

    with patch("src.api.v1.sla.get_router_and_client", return_value=(mock_router, mock_client)):
        targets = await get_sla_discovered_targets(router_id=router_id, db=db, claims=sample_claims)
        assert len(targets) >= 3

        # Gateway WAN descubierto
        gw = next((t for t in targets if t.category == "ROUTER_GATEWAY"), None)
        assert gw is not None
        assert gw.target_host == "10.250.3.1"
        assert gw.interface == "ether1"
        assert gw.target_name == "Uplink Principal Fibra"

        # DNS descubierto
        dns = next((t for t in targets if t.category == "ROUTER_DNS"), None)
        assert dns is not None

        # Referencia pública Quad9
        quad9 = next((t for t in targets if t.target_host == "9.9.9.9"), None)
        assert quad9 is not None
        assert quad9.category == "PUBLIC_REFERENCE"
        assert "Quad9" in quad9.target_name


@pytest.mark.asyncio
async def test_get_sla_metrics_empty_returns_zero_synthetic_data(
    sample_tenant_id: uuid.UUID, sample_claims: dict[str, str]
) -> None:
    """Verifica que get_sla_metrics retorna lista vacía cuando no hay métricas (cero mocks 190.202.10.1) (Hito 28.6)."""
    db = AsyncMock()
    router_id = uuid.uuid4()
    mock_router = Router(
        id=router_id,
        tenant_id=sample_tenant_id,
        display_name="Edge-CCR2004",
        network_role=RouterNetworkRoleEnum.CORE,
        api_base_url="https://10.0.0.1:443",
    )
    db.execute.side_effect = [
        MockDbResult([mock_router]),
        MockDbResult([]),
    ]

    metrics = await get_sla_metrics(router_id=router_id, limit=20, db=db, claims=sample_claims)
    assert len(metrics) == 0
    assert not any(m.target_host == "190.202.10.1" for m in metrics)


# ============================================================================
# Sub-tarea 20.6: Wi-Fi CAPsMAN / WiFiWave2
# ============================================================================


@pytest.mark.asyncio
async def test_capsman_overview_ssids_and_clients(sample_tenant_id: uuid.UUID, sample_claims: dict[str, str]) -> None:
    db = AsyncMock()
    db.add = MagicMock()
    router_id = uuid.uuid4()
    mock_router = Router(
        id=router_id,
        tenant_id=sample_tenant_id,
        display_name="CAPsMAN-Controller",
        network_role=RouterNetworkRoleEnum.CORPORATE_CPE,
        api_base_url="https://10.0.0.50:443",
    )
    db.execute.return_value = MockDbResult([mock_router])

    mock_client = AsyncMock()
    mock_client.get.side_effect = [
        {"enabled": "yes"},
        [{"name": "cap1"}, {"name": "cap2"}],
        [{"mac-address": "A1:B2:C3:D4:E5:F6"}, {"mac-address": "11:22:33:44:55:66"}],
        # Para list_capsman_ssids
        [
            {
                ".id": "*1",
                "name": "Corporativo-802.1X",
                "ssid": "CORP-SECURE-WIFI",
                "security.authentication-types": "WPA3-Enterprise 802.1X",
                "datapath.vlan-id": "20",
                "datapath.client-isolation": "no",
                "rates": "100M/50M",
            }
        ],
        # Lectura de reloj en inject_deadmans_switch + verificación de conectividad de Safe Mode durante create_capsman_ssid
        {"date": "2026-11-28", "time": "21:00:00"},
        {"version": "7.15"},
        # Para list_wifi_clients
        [
            {
                "mac-address": "F4:D4:88:12:34:56",
                "interface": "CAP-Piso3-Presidencia",
                "ssid": "CORP-SECURE-WIFI",
                "signal": "-54",
                "snr": "38",
                "standard": "Wi-Fi 6 (802.11ax)",
                "802.11r": True,
                "tx-rate": "866.7Mbps",
                "rx-rate": "866.7Mbps",
                "uptime": "2h",
            }
        ],
    ]

    with patch("src.api.v1.wifi.get_router_and_client", return_value=(mock_router, mock_client)):
        overview = await get_capsman_overview(router_id=router_id, db=db, claims=sample_claims)
        assert overview.capsman_running is True
        assert overview.managed_aps_count == 2
        assert overview.connected_clients_count == 2

        # SSIDs con datos reales del router
        ssids = await list_capsman_ssids(router_id=router_id, db=db, claims=sample_claims)
        assert len(ssids) == 1
        assert ssids[0].ssid == "CORP-SECURE-WIFI"
        assert ssids[0].security_type == "WPA3-Enterprise 802.1X"
        assert ssids[0].vlan_id == 20

        # Create SSID
        create_req = WifiSsidProfile(
            id="mock-ssid-1",
            name="Portal-Invitados",
            ssid="RoSGrid-Guest-Portal",
            security_type="WPA2-PSK",
            vlan_id=200,
            client_isolation=True,
            rate_limit_profile="20M/5M",
        )
        new_ssid = await create_capsman_ssid(router_id=router_id, payload=create_req, db=db, claims=sample_claims)
        assert new_ssid.ssid == "RoSGrid-Guest-Portal"
        assert new_ssid.vlan_id == 200

        # Clients con datos reales del router
        clients = await list_wifi_clients(router_id=router_id, db=db, claims=sample_claims)
        assert len(clients) == 1
        assert clients[0].mac_address == "F4:D4:88:12:34:56"
        assert clients[0].signal_rssi_dbm == -54
        assert clients[0].fast_roaming_supported is True
        assert clients[0].connected_duration_seconds == 7200

    # Prueba caso vacío: router sin CAPsMAN ni SSIDs ni clientes
    mock_client_empty = AsyncMock()
    mock_client_empty.get.return_value = []
    with patch("src.api.v1.wifi.get_router_and_client", return_value=(mock_router, mock_client_empty)):
        empty_ssids = await list_capsman_ssids(router_id=router_id, db=db, claims=sample_claims)
        assert empty_ssids == []

        empty_clients = await list_wifi_clients(router_id=router_id, db=db, claims=sample_claims)
        assert empty_clients == []


@pytest.mark.asyncio
async def test_cis_1_8_bruteforce_remediation_and_audit_reactivity(
    sample_tenant_id: uuid.UUID, sample_claims: dict[str, str], mock_request: MagicMock
) -> None:
    db = AsyncMock()
    router_id = uuid.uuid4()
    mock_router = Router(
        id=router_id,
        tenant_id=sample_tenant_id,
        display_name="Edge-Firewall-01",
        network_role=RouterNetworkRoleEnum.CORE,
        api_base_url="https://10.0.0.5:443",
    )
    db.execute.return_value = MockDbResult([mock_router])

    mock_client = AsyncMock()
    # Inicialmente el firewall no tiene reglas CIS-1.8
    mock_client.get.return_value = [
        {"name": "telnet", "disabled": True},
        {"name": "ftp", "disabled": True},
        {"name": "www", "disabled": True},
        {"name": "api", "disabled": True},
    ]

    mock_redis = AsyncMock()
    mock_redis.smembers.return_value = set()
    mock_redis.sadd.return_value = 1

    with (
        patch("src.api.v1.compliance.get_router_and_client", return_value=(mock_router, mock_client)),
        patch("src.api.v1.compliance.get_redis_client", return_value=mock_redis),
    ):
        initial_audit = await run_cis_audit(router_id=router_id, db=db, claims=sample_claims)
        cis18_initial = next(d for d in initial_audit.directives if d.code == "CIS-1.8")
        assert cis18_initial.passed is False
        assert "Faltan listas negras" in cis18_initial.finding

    # Remediación de CIS-1.8 bajo Safe Mode
    mock_audit_entry = MagicMock()
    mock_audit_entry.id = uuid.uuid4()
    with (
        patch("src.api.v1.compliance.get_router_and_client", return_value=(mock_router, mock_client)),
        patch("src.api.v1.compliance.execute_safe_mutation", AsyncMock(return_value={"status": "ok"})) as mock_safe,
        patch(
            "src.api.v1.compliance.write_audit_log", make_asserting_audit_mock(return_value=mock_audit_entry)
        ) as mock_cis_audit,
        patch("src.api.v1.compliance.get_redis_client", return_value=mock_redis),
    ):
        harden_payload = CisAutoHardenRequest(router_id=router_id, directive_codes_to_apply=["CIS-1.8"])
        harden_res = await auto_harden_router(
            router_id=router_id, payload=harden_payload, request=mock_request, db=db, claims=sample_claims
        )
        assert harden_res.new_security_score == initial_audit.security_score
        assert harden_res.applied_directives_count == 1
        assert harden_res.executed_under_safemode is True
        mock_safe.assert_called_once()
        mock_redis.sadd.assert_called_once()
        mock_cis_audit.assert_awaited_once()

    # Re-auditoría reactiva: la telemetría viva manda sobre KeyDB; si faltan reglas en firewall debe seguir en False
    mock_redis.smembers.return_value = {b"CIS-1.8"}
    with (
        patch("src.api.v1.compliance.get_router_and_client", return_value=(mock_router, mock_client)),
        patch("src.api.v1.compliance.get_redis_client", return_value=mock_redis),
    ):
        stale_audit = await run_cis_audit(router_id=router_id, db=db, claims=sample_claims)
        cis18_stale = next(d for d in stale_audit.directives if d.code == "CIS-1.8")
        assert cis18_stale.passed is False

    # Re-auditoría reactiva con reglas CIS-1.8 presentes en la telemetría viva del firewall
    async def _re_audit_get(path: str, *args: object, **kwargs: object) -> list[dict[str, object]] | dict[str, object]:
        if path == "/ip/firewall/filter":
            return [{"chain": "input", "action": "drop", "src-address-list": "ssh_blacklist", "comment": "CIS-1.8"}]
        if path == "/ip/service":
            return [
                {"name": "telnet", "disabled": True},
                {"name": "ftp", "disabled": True},
                {"name": "www", "disabled": True},
                {"name": "api", "disabled": True},
            ]
        return []

    mock_client.get.side_effect = _re_audit_get
    with (
        patch("src.api.v1.compliance.get_router_and_client", return_value=(mock_router, mock_client)),
        patch("src.api.v1.compliance.get_redis_client", return_value=mock_redis),
    ):
        re_audit = await run_cis_audit(router_id=router_id, db=db, claims=sample_claims)
        cis18_re = next(d for d in re_audit.directives if d.code == "CIS-1.8")
        assert cis18_re.passed is True
        assert "Defensa activa" in cis18_re.finding


def test_starter_templates_includes_dhcp_snooping_template() -> None:
    """Verifica que la plantilla #16 SEGURIDAD_L2_DHCP_SNOOPING_Y_OPTION82 está registrada (Hito 28.4)."""
    from src.api.v1.bulk_and_updates import _DEFAULT_STARTER_TEMPLATES

    tpl = next((t for t in _DEFAULT_STARTER_TEMPLATES if t["name"] == "SEGURIDAD_L2_DHCP_SNOOPING_Y_OPTION82"), None)
    assert tpl is not None
    assert "DHCP Snooping" in tpl["description"]
    assert "Option 82" in tpl["description"]
    assert len(tpl["rest_steps_template"]) == 2
    assert tpl["rest_steps_template"][0]["endpoint"] == "interface/bridge/port/set"
    assert tpl["rest_steps_template"][1]["endpoint"] == "interface/bridge/set"
