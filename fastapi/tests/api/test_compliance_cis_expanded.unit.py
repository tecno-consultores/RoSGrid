# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias para la expansión de CIS Benchmark (36 Directivas, Enlaces Oficiales, Evidencia Granular) y Catálogo de Plantillas Masivas Avanzadas (Hito 27.11 / v1.3.0)."""

import uuid
from datetime import date
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from starlette.requests import Request

from src.api.v1.bulk_and_updates import _DEFAULT_STARTER_TEMPLATES
from src.api.v1.compliance import (
    CIS_CATALOG_BASE,
    _build_default_cis_rules,
    get_cis_catalog,
    run_cis_audit,
)
from src.models.inventory import Router
from src.schemas.enterprise import (
    CisPolicyRule,
)


class MockDbResult:
    """Mock para resultados de SQLAlchemy en AsyncSession."""

    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def scalar_one_or_none(self) -> Any:
        return self._items[0] if self._items else None

    def scalars(self) -> "MockDbResult":
        return self

    def all(self) -> list[Any]:
        return self._items


@pytest.fixture
def sample_tenant_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def sample_claims(sample_tenant_id: uuid.UUID) -> dict[str, Any]:
    return {
        "sub": str(uuid.uuid4()),
        "tid": str(sample_tenant_id),
        "username": "noc_operator",
        "rol": "TENANT_ADMIN",
    }


@pytest.fixture
def mock_request() -> MagicMock:
    req = MagicMock(spec=Request)
    req.client.host = "10.250.0.10"
    req.headers = {"user-agent": "RoSGrid-11X-TestRunner"}
    return req


def test_cis_catalog_completeness_and_official_links() -> None:
    """Certifica que el catálogo base CIS contenga exactamente 36 directivas con referencias y enlaces canónicos."""
    assert len(CIS_CATALOG_BASE) == 36, f"Se esperaban 36 directivas CIS, encontradas: {len(CIS_CATALOG_BASE)}"

    expected_codes = {
        "CIS-1.1",
        "CIS-1.2",
        "CIS-1.3",
        "CIS-1.4",
        "CIS-1.5",
        "CIS-1.6",
        "CIS-1.7",
        "CIS-1.8",
        "CIS-1.9",
        "CIS-1.10",
        "CIS-1.11",
        "CIS-1.12",
        "CIS-1.13",
        "CIS-1.14",
        "CIS-2.1",
        "CIS-2.2",
        "CIS-ISP-1",
        "CIS-ISP-2",
        "CIS-ISP-3",
        "CIS-ISP-4",
        "CIS-ISP-5",
        "CIS-ISP-6",
        "CIS-ISP-7",
        "CIS-ISP-8",
        "CIS-ISP-9",
        "CIS-ISP-10",
        "CIS-CORP-1",
        "CIS-CORP-2",
        "CIS-CORP-3",
        "CIS-CORP-4",
        "CIS-CORP-5",
        "CIS-CORP-6",
        "CIS-CORP-7",
        "CIS-CORP-8",
        "CIS-CORP-9",
        "CIS-CORP-10",
    }
    actual_codes = {item["code"] for item in CIS_CATALOG_BASE}
    assert actual_codes == expected_codes, f"Discrepancia en códigos de directivas: {actual_codes ^ expected_codes}"

    for d in CIS_CATALOG_BASE:
        code = d["code"]
        assert d.get("title"), f"Directiva {code} carece de título"
        assert d.get("category"), f"Directiva {code} carece de categoría"
        assert d.get("weight", 0) > 0, f"Directiva {code} tiene peso inválido"
        assert d.get("severity") in ("CRITICAL", "HIGH", "MEDIUM", "LOW"), f"Severidad inválida en {code}"
        assert d.get("remediation_cmd"), f"Directiva {code} carece de comando de remediación"
        assert d.get("standard_ref"), f"Directiva {code} carece de standard_ref normativo"
        assert d.get("standard_url", "").startswith("http"), f"Directiva {code} carece de standard_url HTTP válida"
        assert "manual.mikrotik.com" in d.get("reference_url", ""), (
            f"Directiva {code} no apunta al manual oficial de MikroTik"
        )
        assert d.get("rationale"), f"Directiva {code} carece de rationale de riesgo"


@pytest.mark.asyncio
async def test_get_cis_catalog_endpoint() -> None:
    """Certifica que el endpoint GET /compliance/cis-catalog exponga las 36 directivas completas."""
    catalog = await get_cis_catalog()
    assert len(catalog) == 36
    assert all(isinstance(r, CisPolicyRule) for r in catalog)
    assert all(r.enabled is True for r in catalog)


def test_build_default_cis_rules_sovereignty() -> None:
    """Certifica la soberanía del usuario: todas las directivas están disponibles y se pre-activan según perfil."""
    # 1. Perfil ISP
    isp_rules = _build_default_cis_rules("ISP")
    assert len(isp_rules) == 36
    isp_enabled_codes = {r.code for r in isp_rules if r.enabled}
    assert "CIS-ISP-1" in isp_enabled_codes
    assert "CIS-ISP-9" in isp_enabled_codes
    assert "CIS-ISP-10" in isp_enabled_codes
    assert "CIS-CORP-1" not in isp_enabled_codes
    assert "CIS-1.10" not in isp_enabled_codes

    # 2. Perfil CORPORATE
    corp_rules = _build_default_cis_rules("CORPORATE")
    assert len(corp_rules) == 36
    corp_enabled_codes = {r.code for r in corp_rules if r.enabled}
    assert "CIS-CORP-1" in corp_enabled_codes
    assert "CIS-CORP-9" in corp_enabled_codes
    assert "CIS-CORP-10" in corp_enabled_codes
    assert "CIS-ISP-3" not in corp_enabled_codes

    # 3. Perfil DATACENTER (todas activas)
    dc_rules = _build_default_cis_rules("DATACENTER")
    assert len(dc_rules) == 36
    assert all(r.enabled is True for r in dc_rules)


@pytest.mark.asyncio
async def test_run_cis_audit_score_dynamic_calculation(
    sample_tenant_id: uuid.UUID, sample_claims: dict[str, Any]
) -> None:
    """Certifica el cálculo dinámico del Security Score considerando únicamente directivas habilitadas."""
    router_id = uuid.uuid4()
    mock_router = Router(
        id=router_id,
        tenant_id=sample_tenant_id,
        display_name="Router 1 Core Test",
        api_base_url="https://10.250.3.4",
        api_port=443,
        network_role="CORE",
        serial_number="SN-TEST-CIS-12345",
        physical_location="NOC Principal",
        online_since_date=date(2026, 1, 1),
    )

    db = AsyncMock()
    db.execute.return_value = MockDbResult([mock_router])

    mock_redis = AsyncMock()
    mock_redis.get.return_value = None  # Default CORPORATE
    mock_redis.smembers.return_value = {b"CIS-1.1", b"CIS-1.2", b"CIS-CORP-1"}

    with (
        patch("src.api.v1.compliance.get_redis_client", return_value=mock_redis),
        patch("src.api.v1.compliance.get_router_and_client", side_effect=Exception("Offline Router Mock")),
    ):
        audit_res = await run_cis_audit(router_id=router_id, db=db, claims=sample_claims)

        assert audit_res.router_id == router_id
        assert audit_res.total_directives > 0
        assert len(audit_res.directives) == 36
        assert 0 <= audit_res.security_score <= 100

        # Verificar directivas deshabilitadas para CORPORATE
        disabled_dirs = [d for d in audit_res.directives if d.enabled is False]
        assert len(disabled_dirs) > 0
        for d in disabled_dirs:
            assert "desactivada" in d.finding.lower()
            assert d.passed is False


@pytest.mark.asyncio
async def test_run_cis_audit_live_evaluates_all_36_directives_including_v724_and_evidence(
    sample_tenant_id: uuid.UUID, sample_claims: dict[str, Any]
) -> None:
    """Certifica evaluación en vivo de las 36 directivas (incluyendo v7.24+ available-from, CHR, MAC triple, SNMP, Wi-Fi/PoE y evidence[])."""
    router_id = uuid.uuid4()
    mock_router = Router(
        id=router_id,
        tenant_id=sample_tenant_id,
        display_name="Router Live CIS 36",
        api_base_url="https://10.250.3.5",
        api_port=443,
        network_role="CORE",
        serial_number="SN-LIVE-CIS-36",
        physical_location="NOC Principal",
        online_since_date=date(2026, 1, 1),
    )

    db = AsyncMock()
    db.execute.return_value = MockDbResult([mock_router])

    import json

    mock_redis = AsyncMock()
    dc_policy = {
        "profile": "DATACENTER",
        "updated_at": "2026-11-28T00:00:00Z",
        "rules": [r.model_dump() for r in _build_default_cis_rules("DATACENTER")],
    }
    mock_redis.get.return_value = json.dumps(dc_policy).encode("utf-8")
    mock_redis.smembers.return_value = set()

    mock_client = AsyncMock()

    async def _fake_get(path: str) -> Any:
        mapping: dict[str, Any] = {
            "/ip/service": [
                {"name": "telnet", "disabled": "true"},
                {"name": "ftp", "disabled": "true"},
                {"name": "www", "disabled": "true"},
                {"name": "api", "disabled": "true"},
                {"name": "ssh", "disabled": "false", "available-from": "10.0.0.0/8"},
                {"name": "winbox", "disabled": "false", "available-from": "10.0.0.0/8"},
                {"name": "api-ssl", "disabled": "false", "address": "10.0.0.0/8", "certificate": "rosgrid-tls"},
                {"name": "www-ssl", "disabled": "false", "address": "10.0.0.0/8", "certificate": "none"},
                {"name": "dynamic-svc", "disabled": "false", "dynamic": "true", "address": ""},
            ],
            "/tool/bandwidth-server": {"enabled": "false"},
            "/ip/socks": {"enabled": "false"},
            "/ip/proxy": {"enabled": "false"},
            "/ip/neighbor/discovery-settings": {"discover-interface-list": "LAN"},
            "/tool/mac-server": {"allowed-interface-list": "none"},
            "/tool/mac-server/mac-winbox": {"allowed-interface-list": "all"},
            "/tool/mac-server/ping": {"enabled": "yes"},
            "/ip/dns": {"allow-remote-requests": "false"},
            "/ip/settings": {"rp-filter": "strict", "ip-forward": "true", "send-redirects": "no"},
            "/system/ntp/client": {"enabled": "true"},
            "/system/logging/action": [{"name": "remote", "target": "remote", "remote": "10.0.0.50"}],
            "/user": [
                {"name": "rosgrid_svc", "disabled": "false", "address": "10.0.0.0/8"},
                {"name": "mikrotik", "disabled": "false", "address": ""},
            ],
            "/user/settings": {"minimum-password-length": "12", "minimum-categories": "3"},
            "/ip/ssh": {"strong-crypto": "true", "forwarding-enabled": "no"},
            "/snmp": {"enabled": "true", "trap-version": "2"},
            "/snmp/community": [{"name": "public", "write-access": "yes", "addresses": "0.0.0.0/0"}],
            "/ip/firewall/filter": [{"chain": "input", "action": "drop"}],
            "/routing/bgp/connection": [{"name": "peer1", "tcp-md5-key": "secret"}],
            "/interface/bridge": [{"name": "bridge1", "vlan-filtering": "true"}],
            "/ip/ipsec/profile": [
                {"name": "default", "dh-group": "modp2048", "enc-algorithm": "aes-256", "hash-algorithm": "sha256"}
            ],
            "/system/routerboard": {"routerboard": "false"},
            "/ip/smb": {"enabled": "yes"},
            "/ip/upnp": {"enabled": "yes"},
            "/ip/cloud": {"ddns-enabled": "yes", "update-time": "yes"},
            "/interface/wifi/security": [{"name": "corp-wifi", "wps": "push-button", "disable-pmkid": "no"}],
            "/interface/ethernet/poe": [{"name": "ether5", "poe-out": "forced-on"}],
        }
        return mapping.get(path, [])

    mock_client.get.side_effect = _fake_get

    with (
        patch("src.api.v1.compliance.get_redis_client", return_value=mock_redis),
        patch("src.api.v1.compliance.get_router_and_client", return_value=(mock_router, mock_client)),
    ):
        audit_res = await run_cis_audit(router_id=router_id, db=db, claims=sample_claims)
        assert len(audit_res.directives) == 36
        by_code = {d.code: d for d in audit_res.directives}
        # v7.24+ available-from + ignorar dynamic=true -> CIS-1.3 pasa
        assert by_code["CIS-1.3"].passed is True
        assert by_code["CIS-1.3"].evidence == []
        # MAC-WinBox=all y MAC-Ping=yes -> CIS-1.5 y CIS-CORP-2 fallan con evidencia
        assert by_code["CIS-1.5"].passed is False
        assert any("mac-winbox" in e for e in by_code["CIS-1.5"].evidence)
        assert any("mac-server/ping" in e for e in by_code["CIS-1.5"].evidence)
        assert by_code["CIS-CORP-2"].passed is False
        assert any("mac-server/ping" in e for e in by_code["CIS-CORP-2"].evidence)
        # CIS-1.6 y CIS-1.9 pasan
        assert by_code["CIS-1.6"].passed is True
        assert by_code["CIS-1.9"].passed is True
        # CIS-1.11 pasa (/user/settings >= 12, >= 3)
        assert by_code["CIS-1.11"].passed is True
        # CIS-1.12 detecta usuario genérico mikrotik sin IP
        assert by_code["CIS-1.12"].passed is False
        assert any("mikrotik" in e for e in by_code["CIS-1.12"].evidence)
        # CIS-1.13 exento en CHR (routerboard=false)
        assert by_code["CIS-1.13"].passed is True
        # CIS-1.14 detecta SMB y UPnP
        assert by_code["CIS-1.14"].passed is False
        assert any("smb" in e for e in by_code["CIS-1.14"].evidence)
        assert any("upnp" in e for e in by_code["CIS-1.14"].evidence)
        # CIS-ISP-9 detecta /ip/cloud activo
        assert by_code["CIS-ISP-9"].passed is False
        # CIS-ISP-10 detecta www-ssl con certificate=none
        assert by_code["CIS-ISP-10"].passed is False
        assert any("www-ssl" in e for e in by_code["CIS-ISP-10"].evidence)
        # CIS-CORP-5 detecta SNMP comunidad public + write-access=yes
        assert by_code["CIS-CORP-5"].passed is False
        assert any("public" in e for e in by_code["CIS-CORP-5"].evidence)
        # CIS-CORP-9 detecta WPS/PMKID en Wi-Fi v7
        assert by_code["CIS-CORP-9"].passed is False
        assert any("corp-wifi" in e for e in by_code["CIS-CORP-9"].evidence)
        # CIS-CORP-10 detecta PoE forced-on en ether5
        assert by_code["CIS-CORP-10"].passed is False
        assert any("ether5" in e for e in by_code["CIS-CORP-10"].evidence)


@pytest.mark.asyncio
async def test_legacy_28_directive_policy_in_keydb_auto_merges_to_36(sample_tenant_id: uuid.UUID) -> None:
    """Verifica que una política legacy de 28 directivas en KeyDB se fusiona automáticamente a 36 sin perder estado."""
    import json

    from src.services.compliance.cis_catalog import get_tenant_cis_policies

    legacy_28 = [r.model_dump() for r in _build_default_cis_rules("CORPORATE")][:28]
    legacy_doc = {"profile": "CORPORATE", "updated_at": "2026-10-01T00:00:00Z", "rules": legacy_28}
    mock_redis = AsyncMock()
    mock_redis.get.return_value = json.dumps(legacy_doc).encode("utf-8")

    with patch("src.services.compliance.cis_catalog.get_redis_client", return_value=mock_redis):
        res = await get_tenant_cis_policies(sample_tenant_id)
        assert len(res.rules) == 36
        codes = {r.code for r in res.rules}
        assert {
            "CIS-1.11",
            "CIS-1.12",
            "CIS-1.13",
            "CIS-1.14",
            "CIS-ISP-9",
            "CIS-ISP-10",
            "CIS-CORP-9",
            "CIS-CORP-10",
        } <= codes


@pytest.mark.asyncio
async def test_cis_probes_legacy_wifi_na_poe_and_chr_resource() -> None:
    """Cubre sondas de legacy wireless (wps-mode/disable-pmkid), N/A cuando listas vacías y CHR por /system/resource."""
    from src.services.compliance.cis_probes import collect_cis_router_state

    # Caso 1: legacy wireless vulnerable + CHR por /system/resource + PoE vacío (N/A)
    cli_leg = AsyncMock()

    async def _get_leg(path: str) -> Any:
        mapping: dict[str, Any] = {
            "/system/resource": {"board-name": "CHR", "platform": "MikroTik"},
            "/system/routerboard": {},
            "/interface/wifi/security": [],
            "/interface/wifi": [],
            "/interface/wireless/security-profiles": [
                {"name": "leg-sec", "disable-pmkid": "no", "wps-mode": "push-button"}
            ],
            "/interface/wireless": [
                {"name": "wlan1", "disabled": "false", "wps-mode": "push-button"},
                {"name": "wlan2", "disabled": "true", "wps-mode": "push-button"},
            ],
            "/interface/ethernet/poe": [],
            "/snmp": {"enabled": "false"},
        }
        return mapping.get(path, [])

    cli_leg.get.side_effect = _get_leg
    st = await collect_cis_router_state(cli_leg, uuid.uuid4())
    assert st.is_chr_platform is True
    assert st.protected_routerboot_enabled is True
    assert st.wifi_security_hardened is False
    assert any("leg-sec" in e for e in st.evidence.get("CIS-CORP-9", []))
    assert any("wlan1" in e for e in st.evidence.get("CIS-CORP-9", []))
    assert st.poe_safe_mode is True
    assert st.snmp_v3_secure is True

    # Caso 2: sin Wi-Fi ni PoE (listas vacías) -> N/A pasa
    cli_na = AsyncMock()

    async def _get_na(path: str) -> Any:
        if path in (
            "/interface/wifi/security",
            "/interface/wifi",
            "/interface/wireless/security-profiles",
            "/interface/wireless",
            "/interface/ethernet/poe",
        ):
            return []
        return {}

    cli_na.get.side_effect = _get_na
    st_na = await collect_cis_router_state(cli_na, uuid.uuid4())
    assert "wifi_security" in st_na.probed_groups and st_na.wifi_security_hardened is True
    assert "poe" in st_na.probed_groups and st_na.poe_safe_mode is True


def test_starter_templates_catalog_and_syslog() -> None:
    """Certifica la presencia y validez de las 10 nuevas plantillas masivas avanzadas y la plantilla de Syslog."""
    template_names = {t["name"] for t in _DEFAULT_STARTER_TEMPLATES}

    # 1. Verificar plantilla de Syslog centralizado
    assert "SYSLOG_CENTRALIZADO_ROSGRID" in template_names
    syslog_tpl = next(t for t in _DEFAULT_STARTER_TEMPLATES if t["name"] == "SYSLOG_CENTRALIZADO_ROSGRID")
    syslog_cli = syslog_tpl["ros_command_template"]
    assert "topics=system,info" in syslog_cli
    assert "topics=account" in syslog_cli
    assert "topics=firewall,info" in syslog_cli
    assert "topics=pppoe,ppp,info,warning,error" in syslog_cli

    # 2. Verificar las 10 nuevas plantillas masivas
    advanced_templates = [
        "ISP_BGP_RPKI_STRICT_VALIDATION",
        "ISP_CGNAT_DETERMINISTIC_OVERLOAD",
        "ISP_IPV6_DUAL_STACK_PD",
        "COPP_CONTROL_PLANE_PROTECTION",
        "BCP38_ANTI_SPOOFING_FILTER",
        "TCP_MSS_CLAMPING_OPTIMIZER",
        "ENTERPRISE_BRIDGE_VLAN_TRUNK_ACCESS",
        "QOS_CAKE_SMART_QUEUE",
        "SDWAN_WIREGUARD_SITE_TO_SITE",
        "NIGHTLY_ENCRYPTED_BACKUP_SFTP",
    ]

    for name in advanced_templates:
        assert name in template_names, f"Falta plantilla masiva avanzada: {name}"
        tpl = next(t for t in _DEFAULT_STARTER_TEMPLATES if t["name"] == name)
        assert tpl.get("category"), f"Plantilla {name} carece de categoría"
        assert tpl.get("description"), f"Plantilla {name} carece de descripción"
        assert tpl.get("variables_schema"), f"Plantilla {name} carece de variables_schema"
        assert tpl.get("rest_steps_template"), f"Plantilla {name} carece de rest_steps_template"
        assert tpl.get("requires_safemode") is True, f"Plantilla {name} debe exigir Safe Mode"
