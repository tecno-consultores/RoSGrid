# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import asyncio
import json
import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

import src.services.cve_matcher as cve_matcher
from src.api.v1.cve import get_fleet_cves_summary, get_router_cves, sync_cve_database
from src.api.v1.syslog import get_router_syslog, get_syslog_provisioning_template
from src.models.core import Tenant, TenantStatusEnum
from src.models.inventory import Router
from src.schemas.cve import CveSyncResponse, FleetCveSummary, RouterCveEvaluation
from src.services.cve_matcher import (
    _check_single_clause,
    compare_ros_versions,
    evaluate_fleet_cves,
    evaluate_router_cves,
    is_version_affected,
    load_cve_catalog,
    parse_ros_version,
    sync_cve_catalog,
)
from src.workers.syslog_collector import (
    SyslogUdpProtocol,
    get_router_syslog_events,
    load_ip_router_map,
    parse_syslog_message,
    push_event_to_ringbuffer,
    syslog_collector_worker_loop,
)


def test_parse_semver_valid():
    assert parse_ros_version("7.16.2") == (7, 16, 2, 3, 0)
    assert parse_ros_version("7.16.2 (stable)") == (7, 16, 2, 3, 0)
    assert parse_ros_version("v7.15") == (7, 15, 0, 3, 0)
    assert parse_ros_version("7.13rc2") == (7, 13, 0, 2, 2)
    assert parse_ros_version("7.15:rc1") == (7, 15, 0, 2, 1)
    assert parse_ros_version("7.15 beta3") == (7, 15, 0, 1, 3)
    assert parse_ros_version("2021-01-04") is None
    assert parse_ros_version("invalid") is None
    assert parse_ros_version(None) is None


def test_compare_semver():
    v1 = (7, 12, 0)
    v2 = (7, 13, 0)
    assert compare_ros_versions(v1, "<", v2) is True
    assert compare_ros_versions(v1, "<=", v2) is True
    assert compare_ros_versions(v2, ">", v1) is True
    assert compare_ros_versions(v1, ">=", v2) is False
    assert compare_ros_versions(v1, "==", (7, 12, 0)) is True
    assert compare_ros_versions(v1, "!=", v2) is False


def test_is_version_affected():
    expr = ">=7.0.0,<7.16.0"
    assert is_version_affected("7.15.3", expr) is True
    assert is_version_affected("7.16.0", expr) is False
    assert is_version_affected("7.16.2", expr) is False
    assert is_version_affected("6.49", expr) is False
    assert is_version_affected(None, expr) is False
    assert _check_single_clause((7, 15, 0), "invalid_clause") is False
    assert _check_single_clause((7, 15, 0), ">=invalid_version") is False


@pytest.fixture(autouse=True)
def _isolate_cve_matcher_cache() -> Iterator[None]:
    """Aisla y restaura las variables globales de caché de cve_matcher entre tests."""
    orig_catalog = cve_matcher._CACHED_CATALOG
    orig_loaded_at = cve_matcher._CACHED_CATALOG_LOADED_AT
    orig_unanalyzed = cve_matcher._CACHED_UNANALYZED
    orig_path = cve_matcher._CATALOG_PATH
    cve_matcher._CACHED_CATALOG = None
    cve_matcher._CACHED_CATALOG_LOADED_AT = None
    cve_matcher._CACHED_UNANALYZED = None
    try:
        yield
    finally:
        cve_matcher._CACHED_CATALOG = orig_catalog
        cve_matcher._CACHED_CATALOG_LOADED_AT = orig_loaded_at
        cve_matcher._CACHED_UNANALYZED = orig_unanalyzed
        cve_matcher._CATALOG_PATH = orig_path


def test_cve_catalog_loading():
    catalog = load_cve_catalog(force_reload=True)
    assert len(catalog) >= 5
    cve_ids = [item.cve_id for item in catalog]
    assert "CVE-2023-32154" in cve_ids
    assert "CVE-2024-38355" in cve_ids


@pytest.fixture
def sample_tenant() -> Tenant:
    return Tenant(
        id=uuid.uuid4(),
        name="Corp Net",
        slug="corp-net",
        status=TenantStatusEnum.ACTIVE,
        cve_scanner_enabled=True,
        syslog_collector_enabled=True,
        l2_topology_enabled=True,
    )


@pytest.fixture
def sample_claims(sample_tenant: Tenant) -> dict[str, str]:
    return {
        "sub": str(uuid.uuid4()),
        "tid": str(sample_tenant.id),
        "rol": "TENANT_ADMIN",
    }


def test_evaluate_router_cves():
    res = evaluate_router_cves(uuid.uuid4(), "Core-Router", "7.8")
    assert isinstance(res, RouterCveEvaluation)
    assert res.total_vulnerabilities > 0
    assert any(c.cve_id == "CVE-2023-32154" for c in res.vulnerabilities)

    # Version segura reciente
    res_clean = evaluate_router_cves(uuid.uuid4(), "Edge-Router", "7.26")
    assert res_clean.total_vulnerabilities == 0


def test_evaluate_fleet_cves():
    fleet = [
        {"id": uuid.uuid4(), "display_name": "R1", "ros_version": "7.10"},
        {"id": uuid.uuid4(), "display_name": "R2", "ros_version": "7.26"},
    ]
    summary = evaluate_fleet_cves(fleet)
    assert isinstance(summary, FleetCveSummary)
    assert summary.total_evaluated_routers == 2
    assert summary.vulnerable_routers_count == 1


def test_parse_syslog_bsd_message():
    raw_info = "<14>Feb 20 10:00:00 MikroTik system,info User admin logged in"
    event_info = parse_syslog_message(raw_info)
    assert event_info.severity == "info"
    assert event_info.is_critical is False
    assert "User admin logged in" in event_info.message

    raw_crit = "<11>Feb 20 10:01:00 MikroTik interface,warning ether1 link down"
    event_crit = parse_syslog_message(raw_crit)
    assert event_crit.severity == "error"
    assert event_crit.is_critical is True


def test_parse_syslog_routeros_v7_winbox_and_rest_samples():
    raw_winbox = '<30>Oct 27 14:24:46 1 filter rule added by mac-msg(winbox):sinfallas@F4:B5:20:5E:2B:50 (*4 = /ip firewall filter add action=accept chain=input comment=bbbbbbbb disabled=no log=no log-prefix="")'
    ev_winbox = parse_syslog_message(raw_winbox)
    assert ev_winbox.severity == "info"
    assert ev_winbox.topics == "system,info"
    assert "filter rule added" in ev_winbox.message
    assert "Oct 27" not in ev_winbox.message

    raw_api_del = (
        "<30>Oct 27 14:32:18 1 filter rule removed by api:rosgrid_agent@::/action:0 (/ip firewall filter remove *5)"
    )
    ev_api = parse_syslog_message(raw_api_del)
    assert ev_api.severity == "info"
    assert ev_api.topics == "system,info"
    assert "filter rule removed" in ev_api.message
    assert "Oct 27" not in ev_api.message


@pytest.mark.asyncio
async def test_syslog_ringbuffer_push_and_query():
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    ev1 = parse_syslog_message("<11>Feb 20 10:01:00 MikroTik interface,warning ether1 link down")
    ev2 = parse_syslog_message("<14>Feb 20 10:02:00 MikroTik system,info ping reply")

    await push_event_to_ringbuffer(tid, rid, ev1)
    await push_event_to_ringbuffer(tid, rid, ev2)

    events = await get_router_syslog_events(tid, rid, limit=10)
    assert len(events) >= 2
    assert any(e.is_critical for e in events)


@pytest.mark.asyncio
async def test_cve_api_endpoints(sample_tenant, sample_claims):
    db = AsyncMock()
    db.get.return_value = sample_tenant
    mock_res = MagicMock()
    mock_res.all.return_value = [
        (uuid.uuid4(), "R1", "7.10"),
        (uuid.uuid4(), "R2", "7.19"),
    ]
    db.execute.return_value = mock_res

    res = await get_fleet_cves_summary(claims=sample_claims, db=db)
    assert res.total_evaluated_routers == 2

    fake_sync = CveSyncResponse(
        success=True,
        source_url="https://feed.local",
        total_cves=6,
        updated_at=datetime.now(timezone.utc),
        message="Synced",
    )
    with patch("src.api.v1.cve.sync_cve_catalog", AsyncMock(return_value=fake_sync)):
        sync_res = await sync_cve_database(claims=sample_claims, db=db)
        assert sync_res.total_cves == 6


@pytest.mark.asyncio
async def test_cve_autosync_first_time_of_day_and_24h_cache(sample_tenant, sample_claims):
    db = AsyncMock()
    db.get.return_value = sample_tenant
    mock_res = MagicMock()
    mock_res.all.return_value = [(uuid.uuid4(), "R1", "7.10")]
    db.execute.return_value = mock_res

    fake_redis = AsyncMock()
    fake_redis.get.return_value = None  # No hay caché previo (primera vez en el día)
    fake_redis.set = AsyncMock()
    fake_redis.ttl.return_value = None

    fake_sync = CveSyncResponse(
        success=True,
        source_url="https://mikrotik.com/supportsec",
        total_cves=25,
        updated_at=datetime.now(timezone.utc),
        message="Synced successfully",
    )

    with (
        patch("src.api.v1.cve.get_redis_client", return_value=fake_redis),
        patch("src.api.v1.cve.sync_cve_catalog", AsyncMock(return_value=fake_sync)) as mock_sync,
    ):
        res = await get_fleet_cves_summary(claims=sample_claims, db=db)
        assert res.auto_synced is True
        assert res.is_cache_fresh is True
        assert res.cache_ttl_seconds == 86400
        mock_sync.assert_awaited_once()
        fake_redis.set.assert_awaited_once()
        args, kwargs = fake_redis.set.call_args
        assert args[0] == "rg:cve:sync_meta"
        assert kwargs.get("ex") == 86400


@pytest.mark.asyncio
async def test_cve_cache_fresh_does_not_call_remote_sync(sample_tenant, sample_claims):
    db = AsyncMock()
    db.get.return_value = sample_tenant
    mock_res = MagicMock()
    mock_res.all.return_value = [(uuid.uuid4(), "R1", "7.10")]
    db.execute.return_value = mock_res

    fake_redis = AsyncMock()
    now_iso = datetime.now(timezone.utc).isoformat()
    # Caché existente y vigente con 72000s restantes
    fake_redis.get.return_value = json.dumps(
        {
            "last_sync": now_iso,
            "total_cves": 25,
            "source_url": "https://mikrotik.com/supportsec",
        }
    )
    fake_redis.ttl.return_value = 72000

    with (
        patch("src.api.v1.cve.get_redis_client", return_value=fake_redis),
        patch("src.api.v1.cve.sync_cve_catalog", AsyncMock()) as mock_sync,
    ):
        res = await get_fleet_cves_summary(claims=sample_claims, db=db)
        assert res.auto_synced is False
        assert res.is_cache_fresh is True
        assert res.cache_ttl_seconds == 72000
        mock_sync.assert_not_called()  # NO se llama a la sincronización remota porque el caché está vigente


@pytest.mark.asyncio
async def test_sync_cve_catalog_mikrotik_rss_success(tmp_path):
    sample_rss = """<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0">
      <channel>
        <item>
          <title>CVE-2025-10948</title>
          <pubDate>Tue, 20 Oct 2026 00:00:00 +0000</pubDate>
          <description>Critical vulnerability in WebFig fixed in RouterOS 7.24.2</description>
        </item>
      </channel>
    </rss>"""

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.text = sample_rss

    temp_catalog = tmp_path / "catalog.json"
    temp_catalog.write_text(cve_matcher._CATALOG_PATH.read_text(encoding="utf-8"), encoding="utf-8")

    with (
        patch("httpx.AsyncClient.get", AsyncMock(return_value=mock_resp)),
        patch("src.services.cve_matcher._CATALOG_PATH", temp_catalog),
    ):
        res = await sync_cve_catalog(sync_nvd=False)
        assert res.success is True
        assert res.source_url == "https://mikrotik.com/supportsec"
        assert "mikrotik.com/supportsec" in res.message
        assert "nvd.nist.gov" in res.message
        assert res.total_cves >= 20
        assert res.mikrotik_cves_count >= 1


@pytest.mark.asyncio
async def test_parse_nvd_response_ros7_and_legacy_filtering():
    from src.schemas.cve import CveItem
    from src.services.cve_matcher import _is_exclusively_legacy_ros, _parse_nvd_response

    # 1. Comprobar filtro legacy
    assert _is_exclusively_legacy_ros("Vulnerability in RouterOS version 6.49.14", "CVE-2024-27686") is True
    assert _is_exclusively_legacy_ros("Vulnerability in RouterOS v7.18.0", "CVE-2024-54772") is False
    assert _is_exclusively_legacy_ros("Vulnerability in RouterOS v6 and v7", "CVE-2024-11111") is False

    # 2. Payload sintético de NIST NVD v2.0
    nvd_payload = {
        "vulnerabilities": [
            {
                # CVE exclusivo de RouterOS v6 (debe ser descartado)
                "cve": {
                    "id": "CVE-2018-14847",
                    "descriptions": [
                        {"lang": "en", "value": "Directory traversal in RouterOS version 6 before 6.42.1."}
                    ],
                    "metrics": {"cvssMetricV31": [{"cvssData": {"baseScore": 9.8, "baseSeverity": "CRITICAL"}}]},
                    "configurations": [
                        {
                            "nodes": [
                                {
                                    "cpeMatch": [
                                        {
                                            "criteria": "cpe:2.3:o:mikrotik:routeros:*:*:*:*:*:*:*:*",
                                            "versionEndExcluding": "6.42.1",
                                        }
                                    ]
                                }
                            ]
                        }
                    ],
                }
            },
            {
                # CVE nuevo de RouterOS v7
                "cve": {
                    "id": "CVE-2025-99901",
                    "descriptions": [
                        {"lang": "es", "value": "Vulnerabilidad en módulo BGP de RouterOS v7 corregida en v7.18."},
                        {"lang": "en", "value": "Vulnerability in RouterOS v7 BGP module fixed in 7.18."},
                    ],
                    "metrics": {"cvssMetricV31": [{"cvssData": {"baseScore": 8.1, "baseSeverity": "HIGH"}}]},
                    "configurations": [
                        {
                            "nodes": [
                                {
                                    "cpeMatch": [
                                        {
                                            "criteria": "cpe:2.3:o:mikrotik:routeros:*:*:*:*:*:*:*:*",
                                            "versionStartIncluding": "7.0",
                                            "versionEndExcluding": "7.18",
                                        }
                                    ]
                                }
                            ]
                        }
                    ],
                    "published": "2025-06-15T12:00:00.000",
                }
            },
            {
                # CVE preexistente en catálogo (debe fusionarse con source="BOTH")
                "cve": {
                    "id": "CVE-2024-54772",
                    "descriptions": [{"lang": "es", "value": "Descripción enriquecida por NIST NVD"}],
                    "metrics": {"cvssMetricV31": [{"cvssData": {"baseScore": 5.3, "baseSeverity": "MEDIUM"}}]},
                    "configurations": [
                        {
                            "nodes": [
                                {
                                    "cpeMatch": [
                                        {
                                            "criteria": "cpe:2.3:o:mikrotik:routeros:*:*:*:*:*:*:*:*",
                                            "versionStartIncluding": "7.1",
                                            "versionEndExcluding": "7.18.0",
                                        }
                                    ]
                                }
                            ]
                        }
                    ],
                    "published": "2025-05-06T00:00:00.000",
                }
            },
        ]
    }

    base_catalog = [
        CveItem(
            cve_id="CVE-2024-54772",
            title="Aviso de seguridad MikroTik (CVE-2024-54772)",
            cvss_score=5.3,
            severity="MEDIUM",
            affected_versions_expr=">=7.0.0,<7.24.2",
            fixed_in_version="7.24.2",
            description_es="Desc base",
            remediation="Remediation",
            published_date="2025-01-01",
            source="MIKROTIK",
        )
    ]

    result = _parse_nvd_response(nvd_payload, base_catalog)
    res_map = {x.cve_id: x for x in result}

    # Descarte de v6
    assert "CVE-2018-14847" not in res_map
    # Incorporación de v7
    assert "CVE-2025-99901" in res_map
    assert res_map["CVE-2025-99901"].source == "NIST_NVD"
    assert res_map["CVE-2025-99901"].severity == "HIGH"
    # Fusión multi-fuente
    assert "CVE-2024-54772" in res_map
    assert res_map["CVE-2024-54772"].source == "BOTH"
    assert res_map["CVE-2024-54772"].fixed_in_version == "7.18.0"


def test_nvd_cvss_v40_cpe_prerelease_corrupt_date_and_unanalyzed():
    """Verifica prioridad CVSS v4.0 + attackVector, CPE parts[6] rc/beta, descarte de fechas y unanalyzed_cves."""
    from src.schemas.cve import UnanalyzedCveItem
    from src.services.cve_matcher import (
        _extract_cpe_version,
        _extract_nvd_cvss,
        _extract_unanalyzed_nvd_cves,
        _has_corrupt_version_bound,
        _parse_nvd_response,
    )

    # 1. Prioridad CVSS v4.0 sobre v3.1 + attackVector
    score, sev, ver, vec = _extract_nvd_cvss(
        {
            "cvssMetricV40": [{"cvssData": {"baseScore": 9.3, "baseSeverity": "CRITICAL", "attackVector": "NETWORK"}}],
            "cvssMetricV31": [{"cvssData": {"baseScore": 7.5, "baseSeverity": "HIGH", "attackVector": "LOCAL"}}],
        }
    )
    assert (score, sev, ver, vec) == (9.3, "CRITICAL", "4.0", "NETWORK")

    # 2. Extracción CPE con parts[6] pre-release (rc/beta/alpha)
    assert _extract_cpe_version({"criteria": "cpe:2.3:o:mikrotik:routeros:7.15:rc1:*:*:*:*:*:*"}) == (
        None,
        False,
        "7.15rc1",
        False,
    )
    assert _extract_cpe_version({"criteria": "cpe:2.3:o:mikrotik:routeros:7.16.2:-:*:*:*:*:*:*"}) == (
        None,
        False,
        "7.16.2",
        False,
    )

    # 3. Descarte de cotas corruptas con fechas (2021-01-04)
    assert _has_corrupt_version_bound("2021-01-04", None) is True
    assert _has_corrupt_version_bound(None, "2021-01-04") is True
    assert _has_corrupt_version_bound(None, "7.18.0") is False

    # 4. Payload NVD con CVSS v4.0, CPE con rc1, cota corrupta y CVE sin CPE (unanalyzed)
    payload = {
        "vulnerabilities": [
            {
                "cve": {
                    "id": "CVE-2026-40001",
                    "descriptions": [{"lang": "en", "value": "RouterOS v7.15rc1 memory flaw"}],
                    "metrics": {
                        "cvssMetricV40": [
                            {"cvssData": {"baseScore": 8.7, "baseSeverity": "HIGH", "attackVector": "NETWORK"}}
                        ]
                    },
                    "configurations": [
                        {
                            "nodes": [
                                {
                                    "cpeMatch": [
                                        {
                                            "criteria": "cpe:2.3:o:mikrotik:routeros:7.15:rc1:*:*:*:*:*:*",
                                        }
                                    ]
                                }
                            ]
                        }
                    ],
                    "published": "2026-04-10T00:00:00.000",
                }
            },
            {
                "cve": {
                    "id": "CVE-2026-40002",
                    "descriptions": [{"lang": "en", "value": "Corrupt date CPE bound in RouterOS"}],
                    "metrics": {"cvssMetricV31": [{"cvssData": {"baseScore": 6.5, "baseSeverity": "MEDIUM"}}]},
                    "configurations": [
                        {
                            "nodes": [
                                {
                                    "cpeMatch": [
                                        {
                                            "criteria": "cpe:2.3:o:mikrotik:routeros:*:*:*:*:*:*:*:*",
                                            "versionStartIncluding": "2021-01-04",
                                        }
                                    ]
                                }
                            ]
                        }
                    ],
                }
            },
            {
                "cve": {
                    "id": "CVE-2026-40003",
                    "vulnStatus": "Awaiting Analysis",
                    "descriptions": [{"lang": "en", "value": "Pending RouterOS advisory without CPE yet"}],
                    "metrics": {
                        "cvssMetricV40": [
                            {"cvssData": {"baseScore": 7.8, "baseSeverity": "HIGH", "attackVector": "ADJACENT"}}
                        ]
                    },
                    "configurations": [],
                    "published": "2026-05-01T00:00:00.000",
                }
            },
        ]
    }

    parsed = _parse_nvd_response(payload, [])
    by_id = {c.cve_id: c for c in parsed}
    assert "CVE-2026-40001" in by_id
    assert by_id["CVE-2026-40001"].cvss_version == "4.0"
    assert by_id["CVE-2026-40001"].attack_vector == "NETWORK"
    assert "7.15rc1" in by_id["CVE-2026-40001"].affected_versions_expr
    assert "CVE-2026-40002" not in by_id

    unanalyzed = _extract_unanalyzed_nvd_cves(payload)
    assert len(unanalyzed) == 1
    assert unanalyzed[0].cve_id == "CVE-2026-40003"
    assert unanalyzed[0].vuln_status == "Awaiting Analysis"
    assert unanalyzed[0].nvd_url.endswith("/CVE-2026-40003")

    # Propagación en evaluate_fleet_cves
    summary = evaluate_fleet_cves(
        [{"id": uuid.uuid4(), "display_name": "R-Clean", "ros_version": "7.26.0 (stable)"}],
        unanalyzed_cves=[UnanalyzedCveItem(**unanalyzed[0].model_dump())],
    )
    assert len(summary.unanalyzed_cves) == 1
    assert summary.unanalyzed_cves[0].cve_id == "CVE-2026-40003"

    # Fallbacks CVSS v3.0, v2.0 y vacío
    assert _extract_nvd_cvss(
        {"cvssMetricV30": [{"cvssData": {"baseScore": 6.8, "baseSeverity": "MEDIUM", "attackVector": "LOCAL"}}]}
    ) == (6.8, "MEDIUM", "3.0", "LOCAL")
    assert _extract_nvd_cvss({"cvssMetricV2": [{"cvssData": {"baseScore": 5.0, "accessVector": "NETWORK"}}]}) == (
        5.0,
        "MEDIUM",
        "2.0",
        "NETWORK",
    )
    assert _extract_nvd_cvss({}) == (5.0, "MEDIUM", "3.1", None)


@pytest.mark.asyncio
async def test_unanalyzed_cves_keydb_persistence_and_dual_nvd_sync():
    """Cubre persistencia y carga KeyDB de unanalyzed_cves y sincronización dual NVD."""
    from src.schemas.cve import UnanalyzedCveItem
    from src.services.cve_matcher import (
        _download_nvd_safe,
        _persist_unanalyzed_keydb,
        load_unanalyzed_cves_async,
    )

    sample_item = UnanalyzedCveItem(
        cve_id="CVE-2026-50001",
        vuln_status="Awaiting Analysis",
        published_date="2026-05-10",
        description_es="Pendiente de rango CPE en NVD",
        nvd_url="https://nvd.nist.gov/vuln/detail/CVE-2026-50001",
    )
    fake_redis = AsyncMock()
    fake_redis.get.return_value = json.dumps([sample_item.model_dump()]).encode("utf-8")

    with patch("src.services.cve_matcher.get_redis_client", return_value=fake_redis):
        await _persist_unanalyzed_keydb([sample_item])
        fake_redis.set.assert_awaited_once()
        loaded = await load_unanalyzed_cves_async(force_reload=True)
        assert len(loaded) == 1
        assert loaded[0].cve_id == "CVE-2026-50001"

    # Dual sync: CPE query vacío + keywordSearch devuelve 1 CVE sin CPE
    kw_payload = {
        "vulnerabilities": [
            {
                "cve": {
                    "id": "CVE-2026-50002",
                    "vulnStatus": "Undergoing Analysis",
                    "descriptions": [{"lang": "en", "value": "MikroTik RouterOS awaiting CPE"}],
                    "configurations": [],
                    "published": "2026-05-11T00:00:00.000",
                }
            }
        ]
    }
    fake_http = AsyncMock()
    with patch(
        "src.services.cve_matcher.fetch_nvd_cves",
        AsyncMock(side_effect=[{"vulnerabilities": []}, kw_payload]),
    ):
        _, ok_nvd, unanalyzed = await _download_nvd_safe(fake_http, [])
        assert ok_nvd is True
        assert len(unanalyzed) == 1
        assert unanalyzed[0].cve_id == "CVE-2026-50002"


@pytest.mark.asyncio
async def test_sync_cve_catalog_multi_source_mikrotik_and_nvd(tmp_path):
    sample_rss = """<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0">
      <channel>
        <item>
          <title>CVE-2026-88464</title>
          <pubDate>Tue, 20 Oct 2026 00:00:00 +0000</pubDate>
          <description>Desbordamiento SNMP fixed in RouterOS 7.23.3</description>
        </item>
      </channel>
    </rss>"""

    nvd_json = {
        "vulnerabilities": [
            {
                "cve": {
                    "id": "CVE-2025-99902",
                    "descriptions": [{"lang": "es", "value": "Falla en RouterOS v7"}],
                    "metrics": {"cvssMetricV31": [{"cvssData": {"baseScore": 7.5, "baseSeverity": "HIGH"}}]},
                    "configurations": [
                        {
                            "nodes": [
                                {
                                    "cpeMatch": [
                                        {
                                            "criteria": "cpe:2.3:o:mikrotik:routeros:*:*:*:*:*:*:*:*",
                                            "versionStartIncluding": "7.0",
                                            "versionEndExcluding": "7.16",
                                        }
                                    ]
                                }
                            ]
                        }
                    ],
                    "published": "2025-08-01T00:00:00.000",
                }
            }
        ]
    }

    async def mock_get(url, *args, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        if "rss.xml" in str(url):
            resp.text = sample_rss
        elif "services.nvd.nist.gov" in str(url):
            resp.json.return_value = nvd_json
        return resp

    temp_catalog = tmp_path / "catalog.json"
    temp_catalog.write_text(cve_matcher._CATALOG_PATH.read_text(encoding="utf-8"), encoding="utf-8")

    with (
        patch("httpx.AsyncClient.get", side_effect=mock_get),
        patch("src.services.cve_matcher._CATALOG_PATH", temp_catalog),
    ):
        res = await sync_cve_catalog(sync_nvd=True)
        assert res.success is True
        assert res.mikrotik_cves_count > 0
        assert res.nvd_cves_count > 0
        assert res.total_cves >= 20


@pytest.mark.asyncio
async def test_sync_cve_catalog_offline_fallback():
    with patch("httpx.AsyncClient.get", AsyncMock(side_effect=Exception("Connection refused"))):
        res = await sync_cve_catalog()
        assert res.success is False
        assert res.source_url == "https://mikrotik.com/supportsec"
        assert "https://mikrotik.com/supportsec" in res.message
        assert "https://nvd.nist.gov/vuln/search" in res.message
        assert res.total_cves >= 20


@pytest.mark.asyncio
async def test_syslog_api_template_endpoint(sample_tenant, sample_claims):
    db = AsyncMock()
    db.get.return_value = sample_tenant
    res = await get_syslog_provisioning_template(claims=sample_claims, db=db)
    assert "/system logging action" in res.template_content
    assert res.default_port == 5514


@pytest.mark.asyncio
async def test_syslog_api_template_tenant_not_found(sample_claims):
    db = AsyncMock()
    db.get.return_value = None
    with pytest.raises(HTTPException) as exc:
        await get_syslog_provisioning_template(claims=sample_claims, db=db)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_syslog_api_template_feature_disabled(sample_tenant, sample_claims):
    sample_tenant.syslog_collector_enabled = False
    db = AsyncMock()
    db.get.return_value = sample_tenant
    with pytest.raises(HTTPException) as exc:
        await get_syslog_provisioning_template(claims=sample_claims, db=db)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_get_router_syslog_endpoint(sample_tenant, sample_claims):
    db = AsyncMock()
    db.get.return_value = sample_tenant
    router_id = uuid.uuid4()
    mock_router = Router(id=router_id, tenant_id=sample_tenant.id, display_name="R-Test", is_reachable=True)
    mock_res = MagicMock()
    mock_res.scalar_one_or_none.return_value = mock_router
    db.execute.return_value = mock_res

    with patch("src.api.v1.syslog.get_router_syslog_events", AsyncMock(return_value=[])):
        res = await get_router_syslog(router_id=router_id, limit=20, claims=sample_claims, db=db)
        assert res.router_id == router_id
        assert res.total_in_buffer == 0


@pytest.mark.asyncio
async def test_get_router_syslog_router_not_found(sample_tenant, sample_claims):
    db = AsyncMock()
    db.get.return_value = sample_tenant
    mock_res = MagicMock()
    mock_res.scalar_one_or_none.return_value = None
    db.execute.return_value = mock_res

    with pytest.raises(HTTPException) as exc:
        await get_router_syslog(router_id=uuid.uuid4(), limit=20, claims=sample_claims, db=db)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_get_router_syslog_tenant_not_found(sample_claims):
    db = AsyncMock()
    db.get.return_value = None
    with pytest.raises(HTTPException) as exc:
        await get_router_syslog(router_id=uuid.uuid4(), limit=20, claims=sample_claims, db=db)
    assert exc.value.status_code == 404


def test_parse_syslog_local_facility():
    # pri 134: facility = 134 >> 3 = 16 (local0), severity = 134 & 7 = 6 (info)
    msg = "<134>Feb 20 10:00:00 MikroTik system,info local facility test"
    event = parse_syslog_message(msg)
    assert event.facility == "local16"
    assert event.severity == "info"


@pytest.mark.asyncio
async def test_push_event_to_ringbuffer_handles_redis_error():
    ev = parse_syslog_message("<11> critical down")
    assert ev.severity == "error"
    with patch("src.workers.syslog_collector.get_redis_client", side_effect=Exception("Redis down")) as mock_get_redis:
        # Should not raise exception
        res = await push_event_to_ringbuffer(uuid.uuid4(), uuid.uuid4(), ev)
        assert res is None
        assert mock_get_redis.call_count == 1


@pytest.mark.asyncio
async def test_get_router_syslog_events_handles_redis_error():
    with patch("src.workers.syslog_collector.get_redis_client", side_effect=Exception("Redis down")):
        events = await get_router_syslog_events(uuid.uuid4(), uuid.uuid4())
        assert events == []


def test_syslog_udp_protocol():
    from src.api.v1.syslog import CANONICAL_SYSLOG_TOPICS

    assert len(CANONICAL_SYSLOG_TOPICS) == 10
    assert "pppoe,ppp,info,warning,error" in CANONICAL_SYSLOG_TOPICS

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    ip_map = {"192.168.1.1": (tid, rid)}
    proto = SyslogUdpProtocol(ip_map)

    # Unknown IP dropped
    with patch("src.workers.syslog_collector.parse_syslog_message") as mock_parse_unknown:
        proto.datagram_received(b"<14>test", ("10.0.0.99", 5514))
        mock_parse_unknown.assert_not_called()

    # Known IP processed
    with (
        patch("src.workers.syslog_collector.push_event_to_ringbuffer", new_callable=AsyncMock) as mock_push,
        patch("asyncio.create_task") as mock_task,
    ):
        proto.datagram_received(b"<14>test known", ("192.168.1.1", 5514))
        mock_push.assert_called_once()
        mock_task.assert_called_once()
        coro = mock_task.call_args[0][0]
        if hasattr(coro, "close"):
            coro.close()

    # Error handling during decode / parse
    with patch("src.workers.syslog_collector.parse_syslog_message", side_effect=Exception("parse error")) as mock_err:
        proto.datagram_received(b"broken", ("192.168.1.1", 5514))
        mock_err.assert_called_once()


def test_cve_catalog_loading_missing_and_corrupt(tmp_path):
    with patch("src.services.cve_matcher._CATALOG_PATH", tmp_path / "nonexistent.json"):
        cat = load_cve_catalog(force_reload=True)
        assert cat == []

    corrupt_file = tmp_path / "corrupt.json"
    corrupt_file.write_text("not json content", encoding="utf-8")
    with patch("src.services.cve_matcher._CATALOG_PATH", corrupt_file):
        cat_corrupt = load_cve_catalog(force_reload=True)
        assert cat_corrupt == []


@pytest.mark.asyncio
async def test_sync_cve_catalog(tmp_path):
    # Successful mock response
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = [
        {
            "cve_id": "CVE-2026-9999",
            "title": "Mock Vulnerability",
            "cvss_score": 8.0,
            "severity": "HIGH",
            "affected_versions_expr": ">=7.0.0,<7.20.0",
            "fixed_in_version": "7.20.0",
            "description_es": "Descripción de prueba",
            "remediation": "Actualizar RouterOS",
            "published_date": "2026-01-01",
        }
    ]

    mock_client = AsyncMock()
    mock_client.get.return_value = mock_resp
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = None

    mock_catalog_file = tmp_path / "mock_catalog.json"
    with (
        patch("httpx.AsyncClient", return_value=mock_client),
        patch("src.services.cve_matcher._CATALOG_PATH", mock_catalog_file),
    ):
        res = await sync_cve_catalog("https://example.com/cve-feed")
        assert res.success is True
        assert res.total_cves == 1

    # Failure fallback to local catalog
    mock_fail_client = AsyncMock()
    mock_fail_client.get.side_effect = Exception("Network timeout")
    mock_fail_client.__aenter__.return_value = mock_fail_client
    mock_fail_client.__aexit__.return_value = None

    with patch("httpx.AsyncClient", return_value=mock_fail_client):
        res_fail = await sync_cve_catalog("https://invalid.local")
        assert res_fail.success is False
        assert res_fail.total_cves >= 0


@pytest.mark.asyncio
async def test_get_router_cves_endpoint(sample_tenant, sample_claims):
    db = AsyncMock()
    db.get.return_value = sample_tenant
    r_id = uuid.uuid4()
    mock_r = Router(id=r_id, tenant_id=sample_tenant.id, display_name="R1", ros_version="7.10")
    mock_res = MagicMock()
    mock_res.scalar_one_or_none.return_value = mock_r
    db.execute.return_value = mock_res

    res = await get_router_cves(router_id=r_id, claims=sample_claims, db=db)
    assert res.router_id == r_id
    assert res.total_vulnerabilities > 0


@pytest.mark.asyncio
async def test_get_router_cves_not_found(sample_tenant, sample_claims):
    db = AsyncMock()
    db.get.return_value = sample_tenant
    mock_res = MagicMock()
    mock_res.scalar_one_or_none.return_value = None
    db.execute.return_value = mock_res

    with pytest.raises(HTTPException) as exc:
        await get_router_cves(router_id=uuid.uuid4(), claims=sample_claims, db=db)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_cve_endpoints_tenant_not_found_and_disabled(sample_tenant, sample_claims):
    db = AsyncMock()
    db.get.return_value = None

    with pytest.raises(HTTPException) as exc:
        await get_fleet_cves_summary(claims=sample_claims, db=db)
    assert exc.value.status_code == 404

    with pytest.raises(HTTPException) as exc:
        await sync_cve_database(claims=sample_claims, db=db)
    assert exc.value.status_code == 404

    with pytest.raises(HTTPException) as exc:
        await get_router_cves(router_id=uuid.uuid4(), claims=sample_claims, db=db)
    assert exc.value.status_code == 404

    # Feature disabled
    sample_tenant.cve_scanner_enabled = False
    db.get.return_value = sample_tenant

    with pytest.raises(HTTPException) as exc:
        await get_fleet_cves_summary(claims=sample_claims, db=db)
    assert exc.value.status_code == 403

    with pytest.raises(HTTPException) as exc:
        await sync_cve_database(claims=sample_claims, db=db)
    assert exc.value.status_code == 403

    with pytest.raises(HTTPException) as exc:
        await get_router_cves(router_id=uuid.uuid4(), claims=sample_claims, db=db)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_load_ip_router_map_success():
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.all.return_value = [
        (rid, tid, "https://10.250.3.8:443", "Router-Core", "mikrotik-core"),
        (uuid.uuid4(), tid, "http://192.168.88.1/rest", "Router-Edge", "mikrotik-edge"),
        (uuid.uuid4(), tid, "", None, None),
    ]
    mock_session.execute.return_value = mock_result

    class MockSessionFactory:
        async def __aenter__(self):
            return mock_session

        async def __aexit__(self, *args):
            pass

    with patch("src.db.session.async_session_maker", return_value=MockSessionFactory()):
        ip_map = await load_ip_router_map()
        assert "10.250.3.8" in ip_map
        assert ip_map["10.250.3.8"] == (tid, rid)
        assert "192.168.88.1" in ip_map


@pytest.mark.asyncio
async def test_load_ip_router_map_handles_error():
    with patch("src.db.session.async_session_maker", side_effect=Exception("DB error")):
        ip_map = await load_ip_router_map()
        assert ip_map == {}


@pytest.mark.asyncio
async def test_syslog_collector_worker_loop_bind_and_cancel():
    mock_transport = MagicMock()
    mock_transport.is_closing.return_value = False
    mock_proto = MagicMock()
    mock_proto.ip_router_map = {}

    with (
        patch(
            "src.workers.syslog_collector.load_router_syslog_maps",
            AsyncMock(return_value=({"10.0.0.1": (uuid.uuid4(), uuid.uuid4())}, {})),
        ),
        patch("asyncio.get_running_loop") as mock_get_loop,
    ):
        mock_loop = MagicMock()
        mock_loop.create_datagram_endpoint = AsyncMock(return_value=(mock_transport, mock_proto))
        mock_get_loop.return_value = mock_loop

        task = asyncio.create_task(syslog_collector_worker_loop())
        await asyncio.sleep(0.01)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        assert mock_loop.create_datagram_endpoint.await_count == 1
        protocol_factory = mock_loop.create_datagram_endpoint.call_args.args[0]
        created_proto = protocol_factory()
        assert isinstance(created_proto, SyslogUdpProtocol)
        assert len(created_proto.ip_router_map) == 1
        assert "10.0.0.1" in created_proto.ip_router_map
        assert mock_transport.close.call_count == 1


@pytest.mark.asyncio
async def test_syslog_collector_worker_loop_bind_error():
    with (
        patch(
            "src.workers.syslog_collector.load_router_syslog_maps",
            AsyncMock(return_value=({}, {})),
        ),
        patch("asyncio.get_running_loop") as mock_get_loop,
    ):
        mock_loop = MagicMock()
        mock_loop.create_datagram_endpoint = AsyncMock(side_effect=OSError("Address already in use"))
        mock_get_loop.return_value = mock_loop

        # Must propagate bind error so runner.py activates exponential backoff
        with pytest.raises(OSError, match="Address already in use"):
            await syslog_collector_worker_loop()
        mock_loop.create_datagram_endpoint.assert_awaited_once()


def test_syslog_udp_protocol_connection_made():
    proto = SyslogUdpProtocol({})
    transport = MagicMock()
    proto.connection_made(transport)
    assert proto.transport is transport


@pytest.mark.asyncio
async def test_enrich_router_telemetry_with_syslog():
    from src.api.v1.inventory_helpers import enrich_router_telemetry

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    mock_redis = MagicMock()
    mock_pipe = MagicMock()
    mock_pipe.execute = AsyncMock(
        return_value=[
            {"operational_status": "ONLINE", "last_cpu_load_pct": "12", "last_free_memory_pct": "60"},
            1,  # exists -> True
            5,  # llen -> 5
            0,  # configured -> 0
        ]
    )
    mock_redis.pipeline.return_value = mock_pipe

    res = await enrich_router_telemetry(mock_redis, tid, rid)
    assert res["operational_status"] == "ONLINE"
    assert res["syslog_active"] is True
    assert res["syslog_event_count"] == 5
    assert res["cpu_load_percent"] == 12
    assert res["memory_used_percent"] == 40


@pytest.mark.asyncio
async def test_enrich_router_telemetry_configured_without_traffic():
    from src.api.v1.inventory_helpers import enrich_router_telemetry

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    mock_redis = MagicMock()
    mock_pipe = MagicMock()
    mock_pipe.execute = AsyncMock(
        return_value=[
            {"operational_status": "ONLINE", "last_cpu_load_pct": "5", "last_free_memory_pct": "80"},
            0,  # traffic -> False
            0,  # llen -> 0
            1,  # configured -> True
        ]
    )
    mock_redis.pipeline.return_value = mock_pipe

    res = await enrich_router_telemetry(mock_redis, tid, rid)
    assert res["operational_status"] == "ONLINE"
    assert res["syslog_active"] is True
    assert res["syslog_event_count"] == 0


def _extract_compose_service_block(content: str, service_name: str) -> str:
    """Extrae el bloque YAML de un servicio bajo `services:` sin dependencias externas."""
    lines = content.splitlines()
    start_idx = next((i for i, ln in enumerate(lines) if ln.startswith(f"  {service_name}:")), -1)
    assert start_idx >= 0, f"Servicio '{service_name}' no encontrado en Compose"
    block: list[str] = []
    for ln in lines[start_idx + 1 :]:
        if ln and not ln.startswith("   ") and not ln.startswith("#"):
            break
        block.append(ln)
    return "\n".join(block)


def test_compose_syslog_udp_bind_contract_and_db_isolation() -> None:
    """Invariante anti-regresión IaC: rosgrid-worker debe exponer UDP 5514 en 0.0.0.0 por defecto (no 127.0.0.1),
    mientras rosgrid-db y rosgrid-redis permanecen estrictamente aislados sin puertos en el host."""
    import re
    from pathlib import Path

    workspace_root = (
        Path("/workspace") if Path("/workspace/docker-compose.yml").is_file() else Path(__file__).resolve().parents[3]
    )
    compose_files = (
        workspace_root / "docker-compose.yml",
        workspace_root / "docker-compose.prod.yml",
        workspace_root / "docker-compose.prod.local.yml",
    )
    expected_re = re.compile(
        r'-\s*"\$\{ROSGRID_SYSLOG_BIND_IP:-0\.0\.0\.0\}:\$\{ROSGRID_SYSLOG_PORT:-5514\}(?::(?:\$\{ROSGRID_SYSLOG_PORT:-5514\}|5514))?/udp"'
    )

    for compose_path in compose_files:
        assert compose_path.is_file(), f"Archivo Compose ausente: {compose_path}"
        text = compose_path.read_text(encoding="utf-8")
        worker_block = _extract_compose_service_block(text, "rosgrid-worker")
        assert expected_re.search(worker_block), (
            f"{compose_path.name}: rosgrid-worker debe enlazar UDP 5514 con default 0.0.0.0 "
            "(nunca loopback 127.0.0.1) para aceptar paquetes Syslog desde routers MikroTik externos."
        )
        for internal_svc in ("rosgrid-db", "rosgrid-redis"):
            svc_block = _extract_compose_service_block(text, internal_svc)
            assert not re.search(r"^\s+ports:\s*$", svc_block, re.MULTILINE), (
                f"{compose_path.name}: {internal_svc} no debe exponer puertos hacia el host."
            )

    env_example = (workspace_root / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"^ROSGRID_SYSLOG_BIND_IP=0\.0\.0\.0\s*$", env_example, re.MULTILINE)
    assert re.search(r"^ROSGRID_SYSLOG_PORT=5514\s*$", env_example, re.MULTILINE)
