# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Suite trimodal (Virgin / Nominal / Degraded) ejecutada sobre evaluadores reales de producción (`REQ-012`).

Cada dominio invoca directamente funciones/handlers reales del backend alimentados con los
fixtures Ground Truth de MikroTik RouterOS v7 (`tests/fixtures/mikrotik/`), eliminando
aserciones tautológicas sobre el JSON crudo conforme a:
- docs/specs/features/ola0-hardening-rls-and-real-qa.spec.md (`REQ-012`)
- docs/specs/43_REAL_FLEET_SMOKE_TESTS_GROUND_TRUTH_FIXTURES_AND_DETERMINISTIC_SENSING.md
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.api.v1 import switching, webfig_ip, wifi
from src.mikrotik.client import MikrotikApiError, MikrotikConnectionError, MikrotikTimeoutError
from src.models.inventory import Router
from src.schemas.enterprise import CisPolicyRule
from src.services.compliance.baselines import compute_config_drift_diff, normalize_rsc_content
from src.services.compliance.cis_catalog import CIS_CATALOG_BASE
from src.services.compliance.cis_evaluator import compute_cis_score_and_grade, evaluate_cis_rules
from src.services.compliance.cis_probes import CisRouterTelemetryState, _probe_poe, collect_cis_router_state
from src.services.poe_aware_upgrade import order_routers_by_poe_stages
from src.services.topology_l2 import _extract_poe_status, process_topology_graph

FIXTURES_BASE = Path(__file__).parent.parent / "fixtures" / "mikrotik"


def _load_json_fixture(subpath: str) -> Any:
    with open(FIXTURES_BASE / subpath, encoding="utf-8") as f:
        return json.load(f)


def _load_text_fixture(subpath: str) -> str:
    with open(FIXTURES_BASE / subpath, encoding="utf-8") as f:
        return f.read()


class _FixtureRestClient:
    """Cliente REST determinista alimentado por fixtures reales de RouterOS v7."""

    def __init__(self, routes: dict[str, Any], *, fail_all: Exception | None = None) -> None:
        self._routes = routes
        self._fail_all = fail_all
        self.closed = False

    async def __aenter__(self) -> _FixtureRestClient:
        return self

    async def __aexit__(self, *_args: Any) -> None:
        self.closed = True

    async def close(self) -> None:
        self.closed = True

    async def get(self, path: str, **_kwargs: Any) -> Any:
        if self._fail_all is not None:
            raise self._fail_all
        if path in self._routes:
            val = self._routes[path]
            if isinstance(val, Exception):
                raise val
            return val
        raise MikrotikApiError(f"404 menu {path} not present in fixture", status_code=404)


def _build_cis_rules() -> list[CisPolicyRule]:
    return [CisPolicyRule(**entry, enabled=True) for entry in CIS_CATALOG_BASE]


def _cis_fixture_to_routes(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "/ip/service": data["ip_service"],
        "/user": data["user"],
        "/ip/dns": data["ip_dns"],
        "/ip/neighbor/discovery-settings": data["neighbor_discovery"],
        "/ip/firewall/filter": data["firewall_filter"],
        "/ip/firewall/raw": data["firewall_raw"],
        "/interface/vlan": data["interface_vlan"],
    }


def _mock_router_db(router_obj: Router) -> AsyncMock:
    res = MagicMock()
    res.scalar_one_or_none.return_value = router_obj
    db = AsyncMock()
    db.execute = AsyncMock(return_value=res)
    return db


def _make_router(tenant_id: uuid.UUID, name: str, ip: str, *, identity: str | None = None) -> Router:
    return Router(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        display_name=name,
        ros_identity=identity or name,
        api_base_url=f"https://{ip}",
        physical_location="Lab",
        network_role="CORE",
        is_reachable=True,
    )


# ============================================================================
# 1. DOMINIO CIS HARDENING (collect_cis_router_state + evaluate_cis_rules)
# ============================================================================


@pytest.mark.asyncio
async def test_cis_hardening_trimodal_virgin_nominal_and_degraded() -> None:
    """REQ-012: Ejecuta el pipeline real CIS sobre fixtures virgin, nominal y degraded/unreachable."""
    rules = _build_cis_rules()
    router_id = uuid.uuid4()

    # 1. Virgin (factory_default_cis.json): reprueba directivas críticas y obtiene calificación F
    virgin_client = _FixtureRestClient(_cis_fixture_to_routes(_load_json_fixture("cis/factory_default_cis.json")))
    virgin_state = await collect_cis_router_state(virgin_client, router_id)
    assert virgin_state.unreachable is False
    v_res, v_earned, v_active, _, _ = evaluate_cis_rules(rules, set(), virgin_state)
    v_by_code = {r.code: r for r in v_res}
    v_score, v_grade = compute_cis_score_and_grade(v_earned, v_active)
    assert v_by_code["CIS-1.1"].passed is False
    assert v_by_code["CIS-1.2"].passed is False
    assert v_by_code["CIS-1.3"].passed is False
    assert v_by_code["CIS-1.5"].passed is False
    assert v_by_code["CIS-1.7"].passed is False
    assert v_grade == "F"

    # 2. Nominal (hardened_rosgrid_cis.json): aprueba directivas endurecidas y supera score de fábrica
    nominal_client = _FixtureRestClient(_cis_fixture_to_routes(_load_json_fixture("cis/hardened_rosgrid_cis.json")))
    nominal_state = await collect_cis_router_state(nominal_client, router_id)
    n_res, n_earned, n_active, _, _ = evaluate_cis_rules(rules, set(), nominal_state)
    n_by_code = {r.code: r for r in n_res}
    n_score, _ = compute_cis_score_and_grade(n_earned, n_active)
    for code in ("CIS-1.1", "CIS-1.2", "CIS-1.3", "CIS-1.4", "CIS-1.5", "CIS-1.7", "CIS-1.8", "CIS-1.10", "CIS-2.2"):
        assert n_by_code[code].passed is True, f"{code} debía aprobar en fixture endurecido: {n_by_code[code].finding}"
    assert n_score > v_score

    # 3a. Degraded parcial (partial_hardened_cis.json): falla Open DNS Resolver (CIS-1.4), FTP/WWW y admin
    partial_client = _FixtureRestClient(_cis_fixture_to_routes(_load_json_fixture("cis/partial_hardened_cis.json")))
    partial_state = await collect_cis_router_state(partial_client, router_id)
    p_res, _, _, _, _ = evaluate_cis_rules(rules, set(), partial_state)
    p_by_code = {r.code: r for r in p_res}
    assert p_by_code["CIS-1.1"].passed is False
    assert p_by_code["CIS-1.2"].passed is False
    assert p_by_code["CIS-1.4"].passed is False

    # 3b. Degraded inalcanzable: evaluación estrictamente fail-closed (score=0, grade=F)
    down_client = _FixtureRestClient({}, fail_all=MikrotikConnectionError("Timeout router"))
    down_state = await collect_cis_router_state(down_client, router_id)
    assert down_state.unreachable is True
    d_res, d_earned, d_active, _, _ = evaluate_cis_rules(rules, {"CIS-1.1", "CIS-1.2"}, down_state)
    d_score, d_grade = compute_cis_score_and_grade(d_earned, d_active)
    assert d_score == 0
    assert d_grade == "F"
    assert all(not r.passed for r in d_res)


# ============================================================================
# 2. DOMINIO TOPOLOGÍA L2 MNDP + POE-AWARE UPGRADE
# ============================================================================


def test_topology_l2_trimodal_virgin_nominal_and_degraded() -> None:
    """REQ-012: Ejecuta `process_topology_graph` y `order_routers_by_poe_stages` en estados trimodales."""
    tenant_id = uuid.uuid4()
    r1 = _make_router(tenant_id, "r1-core", "10.250.3.8", identity="r1")
    r2 = _make_router(tenant_id, "r2-dist", "10.250.3.13", identity="r2")
    r3 = _make_router(tenant_id, "r3-edge", "10.250.3.14", identity="r3")

    # 1. Virgin (tabla vacía): 1 nodo, 0 aristas
    empty_neighbors = _load_json_fixture("topology/factory_default_neighbors.json")
    virgin_graph = process_topology_graph([r1], {r1.id: empty_neighbors}, {r1.id: {}})
    assert virgin_graph.total_nodes == 1
    assert virgin_graph.total_edges == 0
    assert virgin_graph.edges == []

    # 2. Nominal (malla adoptada + PoE activo en ether2): 2 enlaces + orden DAG PD->PSE
    meshed_neighbors = _load_json_fixture("topology/meshed_neighbors.json")
    poe_list = _load_json_fixture("poe/active_poe_netpower.json")
    poe_map = {str(p["name"]): p for p in poe_list}
    nominal_graph = process_topology_graph([r1, r2, r3], {r1.id: meshed_neighbors}, {r1.id: poe_map})
    assert nominal_graph.total_nodes == 3
    assert nominal_graph.total_edges == 2
    poe_edges = [e for e in nominal_graph.edges if e.is_poe_delivering]
    assert len(poe_edges) == 1
    assert poe_edges[0].poe_power_watts == pytest.approx(4.3)
    pse_map = {n.id: n.is_pse for n in nominal_graph.nodes}
    assert pse_map[r1.id] is True
    assert pse_map[r2.id] is False

    stages = order_routers_by_poe_stages([r1.id, r2.id, r3.id], nominal_graph.edges)
    assert len(stages) == 2
    assert r2.id in stages[0] and r1.id not in stages[0]
    assert stages[1] == [r1.id]

    # 3. Degraded (vecinos de terceros no adoptados): 0 aristas fantasma
    thirdparty = _load_json_fixture("topology/thirdparty_neighbors.json")
    degraded_graph = process_topology_graph([r1], {r1.id: thirdparty}, {r1.id: {}})
    assert degraded_graph.total_edges == 0


# ============================================================================
# 3. DOMINIO IPAM & POOLS DHCP (handlers reales webfig_ip + caché KeyDB)
# ============================================================================


@pytest.mark.asyncio
async def test_ipam_dhcp_trimodal_virgin_nominal_and_degraded() -> None:
    """REQ-012: Invoca handlers reales `list_pools`, `list_dhcp_leases` y `list_dhcp_servers`."""
    tid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": "TENANT_ADMIN"}

    for subpath, expected_pools, expected_leases, expected_disabled_srv in (
        ("ipam/factory_default_dhcp.json", {"default-dhcp"}, 0, False),
        ("ipam/configured_dhcp_pools.json", {"pool-pcs", "pool-aps"}, 2, False),
        ("ipam/disabled_dhcp_server.json", {"pool-disabled"}, 0, True),
    ):
        data = _load_json_fixture(subpath)
        router_obj = _make_router(tid, f"r-{subpath}", "10.250.3.20")
        client = _FixtureRestClient(
            {
                "/ip/pool": data["ip_pool"],
                "/ip/dhcp-server/lease": data["dhcp_lease"],
                "/ip/dhcp-server": data["dhcp_server"],
            }
        )
        with patch("src.api.v1.webfig_ip.get_router_and_client", AsyncMock(return_value=(router_obj, client))):
            pools = await webfig_ip.list_pools(router_obj.id, refresh=True, claims=claims, db=AsyncMock())
            leases = await webfig_ip.list_dhcp_leases(router_obj.id, refresh=True, claims=claims, db=AsyncMock())
            servers = await webfig_ip.list_dhcp_servers(router_obj.id, refresh=True, claims=claims, db=AsyncMock())

        assert {p["name"] for p in pools} == expected_pools
        assert len(leases) == expected_leases
        if expected_disabled_srv:
            assert servers[0]["disabled"] is True
            assert servers[0]["invalid"] is True


# ============================================================================
# 4. DOMINIO POE & HARDWARE NO COMPATIBLE (_extract_poe_status + _probe_poe)
# ============================================================================


@pytest.mark.asyncio
async def test_poe_hardware_trimodal_virgin_nominal_and_degraded() -> None:
    """REQ-012: Valida `_extract_poe_status` y `_probe_poe` frente a sin-PoE, NetPower activo y overload/short."""
    # 1. Virgin (hardware sin PoE): exento (poe_applicable=False, poe_safe_mode=True) y sin entrega
    no_poe = _load_json_fixture("poe/factory_default_no_poe.json")
    v_state = CisRouterTelemetryState()
    await _probe_poe(_FixtureRestClient({"/interface/ethernet/poe": no_poe}), v_state)
    assert v_state.poe_applicable is False
    assert v_state.poe_safe_mode is True
    assert _extract_poe_status({"interface": "ether1"}, {}) == (False, None)

    # 2. Nominal (NetPower con PoE delivering-power): extrae watts exactos y aprueba CIS-CORP-10 (auto-on)
    active_poe = _load_json_fixture("poe/active_poe_netpower.json")
    active_map = {str(p["name"]): p for p in active_poe}
    assert _extract_poe_status({"interface": "ether1"}, active_map) == (True, 7.2)
    assert _extract_poe_status({"interface": "ether2"}, active_map) == (True, 4.3)
    assert _extract_poe_status({"interface": "ether3"}, active_map) == (False, None)
    n_state = CisRouterTelemetryState()
    await _probe_poe(_FixtureRestClient({"/interface/ethernet/poe": active_poe}), n_state)
    assert n_state.poe_applicable is True
    assert n_state.poe_safe_mode is True

    # 3. Degraded (overload / short-circuit): jamás reporta entrega activa de potencia
    overload_poe = _load_json_fixture("poe/overload_poe.json")
    overload_map = {str(p["name"]): p for p in overload_poe}
    assert _extract_poe_status({"interface": "ether1"}, overload_map) == (False, None)
    assert _extract_poe_status({"interface": "ether2"}, overload_map) == (False, None)


# ============================================================================
# 5. DOMINIO ROGUE DHCP SNOOPING (list_rogue_dhcp_alerts + _parse_bridge_snooping_states)
# ============================================================================


@pytest.mark.asyncio
async def test_rogue_dhcp_trimodal_virgin_nominal_and_degraded() -> None:
    """REQ-012: Valida `list_rogue_dhcp_alerts` y `_parse_bridge_snooping_states` en los 3 estados."""
    tid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": "TENANT_ADMIN"}
    router_obj = _make_router(tid, "sw-access-01", "10.250.3.30")
    db = _mock_router_db(router_obj)

    # 1. Virgin (sin alertas de fábrica)
    virgin_client = _FixtureRestClient(
        {"/ip/dhcp-server/alert": _load_json_fixture("rogue_dhcp/factory_default_bridge.json")}
    )
    with patch("src.api.v1.switching.get_router_and_client", AsyncMock(return_value=(router_obj, virgin_client))):
        virgin_alerts = await switching.list_rogue_dhcp_alerts(router_obj.id, db=db, claims=claims)
    assert virgin_alerts == []

    # 2. Nominal (ataque detectado -> RogueDhcpAlertItem estructurado)
    alert_client = _FixtureRestClient(
        {"/ip/dhcp-server/alert": _load_json_fixture("rogue_dhcp/rogue_server_alert.json")}
    )
    with patch("src.api.v1.switching.get_router_and_client", AsyncMock(return_value=(router_obj, alert_client))):
        active_alerts = await switching.list_rogue_dhcp_alerts(router_obj.id, db=db, claims=claims)
    assert len(active_alerts) == 1
    assert active_alerts[0].rogue_server_mac == "E4:8D:8C:99:88:77"
    assert active_alerts[0].status == "ALERT_ACTIVE"

    # 3. Degraded (timeout de transporte -> degradación limpia [] + parser de snooping clasifica trusted/untrusted)
    timeout_client = _FixtureRestClient({}, fail_all=MikrotikTimeoutError("Timeout switch"))
    with patch("src.api.v1.switching.get_router_and_client", AsyncMock(return_value=(router_obj, timeout_client))):
        degraded_alerts = await switching.list_rogue_dhcp_alerts(router_obj.id, db=db, claims=claims)
    assert degraded_alerts == []

    states = switching._parse_bridge_snooping_states(
        bridges=[{"name": "bridge-lan", "dhcp-snooping": "yes", "add-dhcp-option82": "yes"}],
        ports=[
            {"bridge": "bridge-lan", "interface": "sfp-sfpplus1", "trusted": "yes"},
            {"bridge": "bridge-lan", "interface": "ether4", "trusted": "no"},
        ],
    )
    assert len(states) == 1
    assert states[0].dhcp_snooping_enabled is True
    assert states[0].trusted_ports == ["sfp-sfpplus1"]
    assert states[0].untrusted_ports == ["ether4"]


# ============================================================================
# 6. DOMINIO CAPsMAN & WIFI 6 (get_capsman_overview real)
# ============================================================================


@pytest.mark.asyncio
async def test_capsman_wifi_trimodal_virgin_nominal_and_degraded() -> None:
    """REQ-012: Valida el handler real `wifi.get_capsman_overview` con fixtures virgin, nominal y degraded."""
    tid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": "TENANT_ADMIN"}
    router_obj = _make_router(tid, "caps-ctrl-01", "10.250.3.40")
    db = _mock_router_db(router_obj)

    def _wifi_routes(fixture_path: str) -> dict[str, Any]:
        d = _load_json_fixture(fixture_path)
        return {
            "/interface/wifi/capsman": d["manager"],
            "/interface/wifi/capsman/remote-cap": d["remote_cap"],
            "/interface/wifi/registration-table": d["registration_table"],
        }

    # 1. Virgin (sin Wi-Fi / CAPsMAN apagado): 0 APs, 0 radios, 0 clientes
    v_client = _FixtureRestClient(_wifi_routes("wifi/factory_default_no_wifi.json"))
    with patch("src.api.v1.wifi.get_router_and_client", AsyncMock(return_value=(router_obj, v_client))):
        v_resp = await wifi.get_capsman_overview(router_obj.id, db=db, claims=claims)
    assert v_resp.capsman_running is False
    assert v_resp.managed_aps_count == 0
    assert v_resp.active_radios_count == 0
    assert v_resp.connected_clients_count == 0

    # 2. Nominal (WiFiWave2 CAPsMAN activo con 2 APs y 2 clientes)
    n_client = _FixtureRestClient(_wifi_routes("wifi/active_wifiwave2_capsman.json"))
    with patch("src.api.v1.wifi.get_router_and_client", AsyncMock(return_value=(router_obj, n_client))):
        n_resp = await wifi.get_capsman_overview(router_obj.id, db=db, claims=claims)
    assert n_resp.capsman_running is True
    assert n_resp.managed_aps_count == 2
    assert n_resp.active_radios_count >= 2
    assert n_resp.connected_clients_count == 2

    # 3a. Degraded (AP no autorizado, 0 clientes)
    u_client = _FixtureRestClient(_wifi_routes("wifi/unregistered_ap.json"))
    with patch("src.api.v1.wifi.get_router_and_client", AsyncMock(return_value=(router_obj, u_client))):
        u_resp = await wifi.get_capsman_overview(router_obj.id, db=db, claims=claims)
    assert u_resp.capsman_running is True
    assert u_resp.managed_aps_count == 1
    assert u_resp.connected_clients_count == 0

    # 3b. Degraded (fallo total de transporte en ambos drivers): ceros deterministas sin excepción 500
    down_client = _FixtureRestClient({}, fail_all=MikrotikConnectionError("Router unreachable"))
    with patch("src.api.v1.wifi.get_router_and_client", AsyncMock(return_value=(router_obj, down_client))):
        d_resp = await wifi.get_capsman_overview(router_obj.id, db=db, claims=claims)
    assert d_resp.capsman_running is False
    assert d_resp.managed_aps_count == 0
    assert d_resp.connected_clients_count == 0


# ============================================================================
# 7. DOMINIO CONFIG DRIFT (compute_config_drift_diff + normalize_rsc_content)
# ============================================================================


def test_config_drift_trimodal_virgin_nominal_and_degraded() -> None:
    """REQ-012: Valida `compute_config_drift_diff` y `normalize_rsc_content` frente a fábrica, baseline y tampering."""
    golden_rsc = _load_text_fixture("drift/golden_baseline_export.rsc")
    factory_rsc = _load_text_fixture("drift/factory_default_export.rsc")
    tampered_rsc = _load_text_fixture("drift/tampered_export.rsc")

    # 1. Virgin (export de fábrica vs Golden Baseline): detecta drift y ausencia de rosgridsyslog
    v_drift, _v_added, v_removed, v_unified = compute_config_drift_diff(
        golden_rsc, factory_rsc, "CORE-Golden", "r-factory"
    )
    assert v_drift is True
    assert any("add name=rosgridsyslog" in line for line in v_removed)
    assert "-add name=rosgridsyslog" in v_unified

    # 2. Nominal (Golden + cabeceras volátiles de timestamp/modelo RouterOS): cero drift tras normalización
    volatile_golden = (
        "# dec/11/2026 12:00:00 by RouterOS 7.18.2\n"
        "# model = CCR2004-1G-12S+2XS\n"
        "# serial number = HFA09999999\n"
        f"{golden_rsc}"
    )
    assert normalize_rsc_content(volatile_golden) == normalize_rsc_content(golden_rsc)
    n_drift, n_added, n_removed, _ = compute_config_drift_diff(
        golden_rsc, volatile_golden, "CORE-Golden", "r-homologated"
    )
    assert n_drift is False
    assert n_added == []
    assert n_removed == []

    # 3. Degraded (configuración manipulada reabriendo telnet y ssh 0.0.0.0/0): detecta drift exacto
    t_drift, t_added, _t_removed, _ = compute_config_drift_diff(golden_rsc, tampered_rsc, "CORE-Golden", "r-tampered")
    assert t_drift is True
    assert "set telnet disabled=no" in t_added
    assert "set ssh address=0.0.0.0/0 disabled=no" in t_added
