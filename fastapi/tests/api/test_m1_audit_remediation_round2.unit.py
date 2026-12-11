# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Suite de pruebas unitarias M1 Round 2: remediación integral de auditoría backend."""

import io
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pyotp
import pytest
from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from starlette.requests import Request

from src.api.v1 import (
    bgp_looking_glass,
    compliance,
    fleet_metrics,
    inventory,
    ipam,
    optical_boxes,
    sla,
    subscribers,
    tenants,
    topology_l2,
    vault,
    webfig_layer2,
)
from src.core import ssrf as ssrf_mod
from src.core.audit import _normalize_actor_ip
from src.core.config import settings
from src.core.crypto import encrypt_aes_gcm
from src.models.core import SystemRoleEnum, Tenant, User
from src.models.inventory import Router, RouterCredentialsVault
from src.redis_layer import client as redis_client_mod
from src.schemas.field_ops import FieldCertifyOrderRequest
from src.schemas.inventory import VaultRotateRequest
from src.schemas.ipam import CustomerServiceCreate, SubscriberCsvCommitRequest, SubscriberCsvRowPreview
from src.services.compliance.cis_hardening import (
    CisHardenSecrets,
    _harden_cis_1_6,
    _harden_cis_1_7,
    _harden_cis_1_8,
    _harden_cis_1_10,
    _harden_cis_corp_6,
    _harden_cis_corp_8,
    _sanitize_ros_script_str,
    apply_cis_hardening_directives,
)
from src.services.mcp_tools import docs_tools
from src.workers import version_check_worker
from tests.conftest import make_asserting_audit_mock


def _make_fake_request(body_bytes: bytes = b"{}", content_type: str = "application/json") -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/test",
        "headers": [(b"content-type", content_type.encode("latin-1"))],
        "client": ("10.20.30.40", 12345),
    }

    async def _receive() -> dict[str, object]:
        return {"type": "http.request", "body": body_bytes, "more_body": False}

    return Request(scope, _receive)


@pytest.mark.asyncio
async def test_docs_tools_async_live_fetch_cache_ssrf_and_fallback(tmp_path: Path) -> None:
    fake_redis = AsyncMock()
    fake_redis.get.return_value = None
    fake_redis.set = AsyncMock()

    llms_body = (
        "# IP & Routing\n"
        "- [BGP Configuration](https://manual.mikrotik.com/docs/display/ROS/BGP): Border Gateway Protocol guide\n"
        "- [Invalid Path](https://manual.mikrotik.com/other/skip): Should skip non-/docs/\n"
    )
    page_body = "# BGP Configuration\n\nOfficial RouterOS v7 BGP markdown.\n"

    class _FakeHttpClient:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        async def __aenter__(self) -> "_FakeHttpClient":
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def get(self, url: str) -> httpx.Response:
            if url.endswith("/llms.txt"):
                return httpx.Response(200, text=llms_body)
            return httpx.Response(200, text=page_body)

    with (
        patch.object(docs_tools, "get_redis_client", return_value=fake_redis),
        patch.object(docs_tools, "is_safe_outbound_url_async", AsyncMock(return_value=True)),
        patch.object(docs_tools.httpx, "AsyncClient", _FakeHttpClient),
    ):
        res_search = await docs_tools.handle_search_mikrotik_docs_async({"query": "bgp"})
        assert res_search["total_matches"] == 1
        assert res_search["results"][0]["path"] == "/docs/display/ROS/BGP"
        fake_redis.set.assert_awaited()

        res_topic = await docs_tools.handle_get_mikrotik_doc_topic_async({"doc_path_or_url": "/docs/display/ROS/BGP"})
        assert res_topic["title"] == "BGP Configuration"
        assert "RouterOS v7 BGP" in res_topic["content_markdown"]

    # Cache hit path for both index and page
    cached_index = json.dumps(
        [
            {
                "title": "Cached WireGuard",
                "category": "VPN",
                "path": "/docs/spaces/ROS/pages/WireGuard",
                "url": "https://manual.mikrotik.com/docs/spaces/ROS/pages/WireGuard",
                "summary": "Cached VPN",
            }
        ]
    ).encode("utf-8")
    cached_page = json.dumps({"title": "Cached Topic", "category": "VPN", "content_markdown": "# Cached\nBody"}).encode(
        "utf-8"
    )
    fake_redis.get.side_effect = [cached_index, cached_page]
    with patch.object(docs_tools, "get_redis_client", return_value=fake_redis):
        res_cached_search = await docs_tools.handle_search_mikrotik_docs_async({"query": "wireguard"})
        assert res_cached_search["results"][0]["title"] == "Cached WireGuard"
        res_cached_page = await docs_tools.handle_get_mikrotik_doc_topic_async(
            {"doc_path_or_url": "/docs/spaces/ROS/pages/WireGuard", "max_characters": 256}
        )
        assert res_cached_page["title"] == "Cached Topic"

    # SSRF validation blocks non-manual.mikrotik.com and private IPs
    with pytest.raises(HTTPException) as exc_host:
        await docs_tools._validate_mikrotik_docs_url("https://169.254.169.254/latest")
    assert exc_host.value.status_code == 400

    with (
        patch.object(docs_tools, "is_safe_outbound_url_async", AsyncMock(return_value=False)),
        pytest.raises(HTTPException) as exc_ssrf,
    ):
        await docs_tools._validate_mikrotik_docs_url("https://manual.mikrotik.com/docs/spaces/ROS/pages/BGP")
    assert exc_ssrf.value.status_code == 400

    # Offline fallback + missing query + 404 unknown topic
    with pytest.raises(HTTPException):
        docs_tools.handle_search_mikrotik_docs({"query": ""})
    with pytest.raises(HTTPException):
        await docs_tools.handle_search_mikrotik_docs_async({"query": ""})

    fake_redis.get.side_effect = None
    fake_redis.get.return_value = None
    with (
        patch.object(docs_tools, "get_redis_client", return_value=fake_redis),
        patch.object(docs_tools, "is_safe_outbound_url_async", AsyncMock(return_value=True)),
        patch.object(docs_tools.httpx, "AsyncClient", side_effect=RuntimeError("offline")),
    ):
        res_fallback = await docs_tools.handle_search_mikrotik_docs_async({"query": "no-such-keyword-xyz"})
        assert res_fallback["total_matches"] >= 1
        with pytest.raises(HTTPException) as exc_404:
            await docs_tools.handle_get_mikrotik_doc_topic_async({"doc_path_or_url": "nonexistent-topic-xyz"})
        assert exc_404.value.status_code == 404

    skill_file = tmp_path / "SKILL.md"
    skill_file.write_text("# Test Skill", encoding="utf-8")
    assert docs_tools.load_skill_markdown((skill_file,)) == "# Test Skill"
    assert "NOC" in docs_tools.load_skill_markdown((tmp_path / "missing.md",))


@pytest.mark.asyncio
async def test_mikrotik_client_shared_pool_tofu_stream_and_close_all() -> None:
    from src.mikrotik.client import (
        _SHARED_CLIENT_POOL,
        MikrotikRestClient,
        MikrotikSSLError,
        _TOFUNetworkBackend,
        _verify_der_against_fingerprint,
        close_all_mikrotik_clients,
    )

    _SHARED_CLIENT_POOL.clear()
    c1 = MikrotikRestClient(host="10.250.99.1", port=443, username="u", password="p", use_ssl=False)
    c2 = MikrotikRestClient(host="10.250.99.1", port=443, username="u", password="p", use_ssl=False)

    h1, sem1 = await c1._get_client_and_semaphore()
    h2, sem2 = await c2._get_client_and_semaphore()
    assert h1 is h2
    assert sem1 is sem2
    assert sem1 is not None
    assert len(_SHARED_CLIENT_POOL) == 1

    # close() on non-owning pooled wrapper preserves shared pool until global shutdown
    await c1.close()
    assert not h1.is_closed
    assert len(_SHARED_CLIENT_POOL) == 1

    await close_all_mikrotik_clients()
    assert len(_SHARED_CLIENT_POOL) == 0
    assert h1.is_closed

    # TOFU backend & DER verification fail-closed checks
    fake_tls_no_cert = MagicMock()
    fake_tls_no_cert.get_extra_info.return_value = None
    fake_tls_no_cert.aclose = AsyncMock()
    fake_tls_no_cert.start_tls = AsyncMock(return_value=fake_tls_no_cert)
    fake_inner = MagicMock()
    fake_inner.connect_tcp = AsyncMock(return_value=fake_tls_no_cert)
    backend = _TOFUNetworkBackend(fake_inner, lambda _der: None)
    wrapped = await backend.connect_tcp("10.0.0.1", 443)
    with pytest.raises(MikrotikSSLError):
        await wrapped.start_tls()
    fake_tls_no_cert.aclose.assert_awaited_once()

    with pytest.raises(MikrotikSSLError):
        _verify_der_against_fingerprint(b"fake-der", "sha256:0000")


@pytest.mark.asyncio
async def test_vault_manual_rotation_two_phase_and_ipv6_host() -> None:
    assert vault._extract_vault_host("https://[2001:db8::10]:8443/rest") == "2001:db8::10"
    assert vault._extract_vault_host(None) == ""

    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    router_id = uuid.uuid4()
    secret = pyotp.random_base32()
    totp_code = pyotp.TOTP(secret).now()
    user_aad = f"{tenant_id}:{user_id}".encode()
    t_ct, t_iv, t_tag = encrypt_aes_gcm(secret.encode("utf-8"), user_aad)
    user_obj = User(
        id=user_id,
        tenant_id=tenant_id,
        username="vault_admin",
        email="va@test.local",
        password_hash="x",
        role=SystemRoleEnum.TENANT_ADMIN,
        totp_enabled=True,
        totp_secret_ciphertext=t_ct,
        totp_secret_iv=t_iv,
        totp_secret_tag=t_tag,
    )

    router_aad = f"{tenant_id}:{router_id}".encode()
    cur_ct, cur_iv, cur_tag = encrypt_aes_gcm(b"OldPass123!", router_aad)
    prev_ct, prev_iv, prev_tag = encrypt_aes_gcm(b"PrevPass123!", router_aad)
    vault_obj = RouterCredentialsVault(
        router_id=router_id,
        tenant_id=tenant_id,
        api_username="rosgrid_api",
        current_password_ciphertext=cur_ct,
        current_password_iv=cur_iv,
        current_password_tag=cur_tag,
        previous_password_ciphertext=prev_ct,
        previous_password_iv=prev_iv,
        previous_password_tag=prev_tag,
        rotation_interval_days=30,
        last_rotation_status="SUCCESS",
        next_rotation_due_at=datetime.now(UTC),
    )
    router_obj = Router(
        id=router_id,
        tenant_id=tenant_id,
        display_name="Core-IPv6",
        api_base_url="https://[2001:db8::1]:443",
        api_port=443,
        vault=vault_obj,
    )

    class _VaultDb:
        def __init__(self) -> None:
            self.commits = 0
            self.statuses: list[str] = []

        async def get(self, model: object, obj_id: object) -> object | None:
            if model is User and obj_id == user_id:
                return user_obj
            return None

        async def execute(self, stmt: object) -> object:
            res = MagicMock()
            res.scalar_one_or_none.return_value = router_obj
            return res

        async def commit(self) -> None:
            self.commits += 1
            self.statuses.append(vault_obj.last_rotation_status)

    db = _VaultDb()
    fake_redis = AsyncMock()
    fake_redis.set = AsyncMock(return_value=True)
    claims = {
        "tid": str(tenant_id),
        "sub": str(user_id),
        "preferred_username": "vault_admin",
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "all_r": True,
    }
    mock_mt_client = AsyncMock()
    mock_mt_client.__aenter__ = AsyncMock(return_value=mock_mt_client)
    mock_mt_client.__aexit__ = AsyncMock(return_value=None)
    mock_mt_client.patch = AsyncMock(return_value={})
    mock_mt_client.get = AsyncMock(return_value={"name": "Core-IPv6"})

    with (
        patch.object(vault, "get_redis_client", return_value=fake_redis),
        patch.object(vault, "MikrotikRestClient", return_value=mock_mt_client),
        patch.object(
            vault, "write_audit_log", make_asserting_audit_mock(return_value=SimpleNamespace(id=uuid.uuid4()))
        ) as mock_vault_audit_ok,
    ):
        res_ok = await vault.rotate_now(
            router_id=router_id,
            request=_make_fake_request(),
            claims=claims,
            db=db,  # type: ignore[arg-type]
            payload=VaultRotateRequest(totp_code=totp_code),
        )
        assert res_ok.status == "SUCCESS"
        assert db.statuses == ["PENDING", "SUCCESS"]
        assert vault_obj.previous_password_ciphertext == cur_ct
        mock_vault_audit_ok.assert_awaited_once()

    # Failure path reverts device password and records FAILED with restored previous_password
    mock_mt_client.get = AsyncMock(return_value=None)
    db_fail = _VaultDb()
    with (
        patch.object(vault, "get_redis_client", return_value=fake_redis),
        patch.object(vault, "MikrotikRestClient", return_value=mock_mt_client),
        patch.object(
            vault, "write_audit_log", make_asserting_audit_mock(return_value=SimpleNamespace(id=uuid.uuid4()))
        ) as mock_vault_audit_fail,
        pytest.raises(HTTPException) as exc_fail,
    ):
        await vault.rotate_now(
            router_id=router_id,
            request=_make_fake_request(),
            claims=claims,
            db=db_fail,  # type: ignore[arg-type]
            payload=VaultRotateRequest(totp_code=totp_code),
        )
    assert exc_fail.value.status_code == 502
    assert db_fail.statuses == ["PENDING", "FAILED"]
    mock_vault_audit_fail.assert_not_awaited()


@pytest.mark.asyncio
async def test_cis_hardening_escaping_cis_1_6_idempotency_and_compliance_probe() -> None:
    escaped = _sanitize_ros_script_str('pa$s"w[o]r\\d\n\r\x00!')
    assert "\n" not in escaped and "\r" not in escaped and "\x00" not in escaped
    assert '\\"' in escaped and "\\$" in escaped and "\\[" in escaped and "\\]" in escaped and "\\\\" in escaped

    # CIS-1.6 upgrades only when firmware mismatches
    cli = AsyncMock()
    cli.get = AsyncMock(return_value={"current-firmware": "7.13", "upgrade-firmware": "7.15"})
    cli.post = AsyncMock(return_value={})
    await _harden_cis_1_6(cli, CisHardenSecrets())
    cli.post.assert_awaited_once_with("/system/routerboard/upgrade", json_data={})

    cli_eq = AsyncMock()
    cli_eq.get = AsyncMock(return_value={"current-firmware": "7.15", "upgrade-firmware": "7.15"})
    cli_eq.post = AsyncMock()
    await _harden_cis_1_6(cli_eq, CisHardenSecrets())
    cli_eq.post.assert_not_awaited()

    # Idempotency skips client.put when entries already exist
    cli_idem = AsyncMock()
    cli_idem.put = AsyncMock()
    cli_idem.get = AsyncMock(
        side_effect=[
            [{"comment": "CIS-1.7: Bogon"}],
            [{"comment": "CIS-1.8: Stage 1"}],
            [{"name": "vlan99-mgmt"}],
            [
                {"topics": "system,info", "action": "rosgridsyslog"},
                {"topics": "account", "action": "rosgridsyslog"},
                {"topics": "firewall,info", "action": "rosgridsyslog"},
            ],
            [{"name": "nightly-encrypted-backup"}],
        ]
    )
    await _harden_cis_1_7(cli_idem, CisHardenSecrets())
    await _harden_cis_1_8(cli_idem, CisHardenSecrets())
    await _harden_cis_1_10(cli_idem, CisHardenSecrets())
    await _harden_cis_corp_6(cli_idem, CisHardenSecrets())
    await _harden_cis_corp_8(cli_idem, CisHardenSecrets(backup_password='abc"123$'))
    cli_idem.put.assert_not_awaited()

    # apply_cis_hardening_directives reports applied, failed and skipped
    cli_mix = AsyncMock()
    cli_mix.get = AsyncMock(side_effect=RuntimeError("boom"))
    cli_mix.post = AsyncMock(return_value={})
    res_mix = await apply_cis_hardening_directives(cli_mix, ["CIS-1.1", "CIS-ISP-7", "UNKNOWN-99"], CisHardenSecrets())
    assert res_mix["applied_codes"] == ["CIS-ISP-7"]
    assert res_mix["failed_codes"] == ["CIS-1.1"]
    assert res_mix["skipped_codes"] == ["UNKNOWN-99"]

    # compliance._probe_cis_state_for_router re-raises HTTPException (403/404) & fails closed on transport error
    with (
        patch.object(compliance, "get_router_and_client", AsyncMock(side_effect=HTTPException(403, "Denied"))),
        pytest.raises(HTTPException) as exc_403,
    ):
        await compliance._probe_cis_state_for_router(uuid.uuid4(), {}, AsyncMock())
    assert exc_403.value.status_code == 403

    with patch.object(compliance, "get_router_and_client", AsyncMock(side_effect=OSError("timeout"))):
        st_unreach = await compliance._probe_cis_state_for_router(uuid.uuid4(), {}, AsyncMock())
    assert st_unreach.unreachable is True


def test_audit_normalize_actor_ip_and_field_ops_svg_validator() -> None:
    assert _normalize_actor_ip("192.0.2.10") == "192.0.2.10"
    assert _normalize_actor_ip("2001:db8::1") == "2001:db8::1"
    assert _normalize_actor_ip("bulk-api") == "127.0.0.1"
    assert _normalize_actor_ip(None) == "127.0.0.1"

    assert FieldCertifyOrderRequest(customer_signature_svg="   ").customer_signature_svg is None
    with pytest.raises(ValueError):
        FieldCertifyOrderRequest(customer_signature_svg="<svg><script>alert(1)</script></svg>")
    with pytest.raises(ValueError):
        FieldCertifyOrderRequest(customer_signature_svg="<svg onload=alert(1)/>")
    with pytest.raises(ValueError):
        FieldCertifyOrderRequest(customer_signature_svg="<svg>" + ("A" * 66000) + "</svg>")


@pytest.mark.asyncio
async def test_topology_l2_rbac_and_poe_normalization_and_ipam_sla_bgp_fleet() -> None:
    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    r_id = uuid.uuid4()

    # topology_l2: non-admin queries UserRouterPermission and normalizes PoE keys
    db_topo = AsyncMock()
    db_topo.get = AsyncMock(
        return_value=SimpleNamespace(id=tenant_id, name="T1", slug="t1", topology_l2_enabled=True, is_active=True)
    )
    router_exists_res = MagicMock()
    router_exists_res.scalar_one_or_none.return_value = r_id
    perm_res = MagicMock()
    perm_res.scalars.return_value.all.return_value = [r_id]
    routers_res = MagicMock()
    routers_res.scalars.return_value.all.return_value = []
    db_topo.execute = AsyncMock(side_effect=[router_exists_res, perm_res, routers_res])

    claims_ro = {"tid": str(tenant_id), "sub": str(user_id), "rol": SystemRoleEnum.NOC_MONITOR.value, "all_r": False}
    with (
        patch.object(topology_l2, "_check_router_permission", AsyncMock(return_value=None)) as mock_perm,
        patch.object(topology_l2, "save_cached_topology", AsyncMock()),
    ):
        topo = await topology_l2.get_layer2_topology(router_id=r_id, refresh=False, claims=claims_ro, db=db_topo)
        assert topo.total_nodes == 0
        mock_perm.assert_awaited_once()

    mock_poe_cli = AsyncMock()
    mock_poe_cli.__aenter__ = AsyncMock(return_value=mock_poe_cli)
    mock_poe_cli.__aexit__ = AsyncMock(return_value=None)
    mock_poe_cli.get = AsyncMock(return_value=[{"name": "Ether1", "poe-out": "auto-on"}])
    with patch.object(topology_l2, "_create_client_from_vault", return_value=mock_poe_cli):
        poe = await topology_l2._fetch_router_poe(tenant_id, Router(id=r_id, tenant_id=tenant_id))
        assert "ether1" in poe

    # ipam.create_customer_service rejects cross-tenant router_id with 404
    db_ipam = AsyncMock()
    ipam_res = MagicMock()
    ipam_res.scalar_one_or_none.return_value = None
    db_ipam.execute = AsyncMock(return_value=ipam_res)
    with pytest.raises(HTTPException) as exc_ipam:
        await ipam.create_customer_service(
            payload=CustomerServiceCreate(router_id=uuid.uuid4(), endpoint_identifier="sub-1"),
            request=_make_fake_request(),
            db=db_ipam,
            claims={"tid": str(tenant_id), "sub": str(user_id), "rol": SystemRoleEnum.TENANT_ADMIN.value},
        )
    assert exc_ipam.value.status_code == 404

    # sla enforces _check_router_permission
    with (
        patch.object(sla, "_check_router_permission", AsyncMock(side_effect=HTTPException(403, "No perm"))),
        pytest.raises(HTTPException) as exc_sla,
    ):
        await sla.get_sla_metrics(router_id=r_id, db=AsyncMock(), claims=claims_ro)
    assert exc_sla.value.status_code == 403

    # bgp_looking_glass uses CIDR overlap (avoids substring false positive 10.2.0.0/16 vs 10.20.0.0/24)
    mock_bgp_cli = AsyncMock()
    mock_bgp_cli.__aenter__ = AsyncMock(return_value=mock_bgp_cli)
    mock_bgp_cli.__aexit__ = AsyncMock(return_value=None)
    with (
        patch.object(bgp_looking_glass, "get_router_and_client", AsyncMock(return_value=(MagicMock(), mock_bgp_cli))),
        patch.object(
            bgp_looking_glass,
            "cached_mikrotik_get",
            AsyncMock(
                return_value=[
                    {"dst-address": "10.2.0.0/24", "gateway": "1.1.1.1"},
                    {"dst-address": "10.20.1.0/24", "gateway": "2.2.2.2"},
                ]
            ),
        ),
    ):
        lg = await bgp_looking_glass.get_looking_glass_route(
            router_id=r_id, prefix="10.20.0.0/23", refresh=False, claims=claims_ro, db=AsyncMock()
        )
        assert lg.total_routes == 1
        assert lg.routes[0].prefix == "10.20.1.0/24"

    # fleet_metrics requires Bearer token outside dev env
    orig_env = settings.ROSGRID_ENV
    orig_tok = settings.ROSGRID_PROMETHEUS_SCRAPE_TOKEN
    try:
        settings.ROSGRID_ENV = "staging"
        settings.ROSGRID_PROMETHEUS_SCRAPE_TOKEN = None
        with pytest.raises(HTTPException) as exc_fleet:
            fleet_metrics._validate_scrape_auth(None)
        assert exc_fleet.value.status_code == 401
    finally:
        settings.ROSGRID_ENV = orig_env
        settings.ROSGRID_PROMETHEUS_SCRAPE_TOKEN = orig_tok


@pytest.mark.asyncio
async def test_csv_caps_413_500_rows_and_subscriber_ipv4_allocation() -> None:
    tenant_id = uuid.uuid4()
    router_id = uuid.uuid4()
    claims = {"tid": str(tenant_id), "sub": str(uuid.uuid4()), "rol": SystemRoleEnum.TENANT_ADMIN.value}

    class _FakeUpload:
        def __init__(self, payload: bytes) -> None:
            self._payload = payload

        async def read(self) -> bytes:
            return self._payload

    class _FakeFormReq:
        def __init__(self, payload: bytes) -> None:
            self.headers = {"content-type": "multipart/form-data; boundary=x"}
            self._upload = _FakeUpload(payload)

        async def form(self) -> dict[str, object]:
            return {"file": self._upload}

    # Subscribers commit 413 (>2MB) and >500 rows
    with patch.object(subscribers, "_load_subscriber_csv_context", AsyncMock(return_value=({}, {}, set(), set()))):
        with pytest.raises(HTTPException) as exc_sub_413:
            await subscribers.import_subscribers_csv_commit(
                request=_FakeFormReq(b"a" * (2 * 1024 * 1024 + 1)),  # type: ignore[arg-type]
                db=AsyncMock(),
                claims=claims,
            )
        assert exc_sub_413.value.status_code == 413

        too_many_rows = [
            SubscriberCsvRowPreview(
                row_number=i,
                router_name="R1",
                endpoint_identifier=f"pppoe-{i}",
                service_type="PPPOE",
                is_valid=True,
            )
            for i in range(1, 502)
        ]
        req_json_501 = _make_fake_request(SubscriberCsvCommitRequest(rows=too_many_rows).model_dump_json().encode())
        with pytest.raises(HTTPException) as exc_sub_500:
            await subscribers.import_subscribers_csv_commit(request=req_json_501, db=AsyncMock(), claims=claims)
        assert exc_sub_500.value.status_code == 400

    # Subscriber commit resolves assigned_ipv4 -> ipv4_address_id
    fake_router = Router(id=router_id, tenant_id=tenant_id, display_name="R1")
    added_objs: list[Any] = []

    def _add_sub(o: Any) -> None:
        if getattr(o, "id", None) is None:
            o.id = uuid.uuid4()
        added_objs.append(o)

    db_sub = AsyncMock()
    db_sub.add = _add_sub
    db_sub.flush = AsyncMock()
    db_sub.commit = AsyncMock()
    req_one = _make_fake_request(
        SubscriberCsvCommitRequest(
            rows=[
                SubscriberCsvRowPreview(
                    row_number=2,
                    router_name="R1",
                    endpoint_identifier="cli-ip-01",
                    service_type="PPPOE",
                    assigned_ipv4="10.99.0.10",
                    is_valid=True,
                )
            ]
        )
        .model_dump_json()
        .encode()
    )
    fake_ip_id = uuid.uuid4()
    with (
        patch.object(
            subscribers, "_load_subscriber_csv_context", AsyncMock(return_value=({"r1": fake_router}, {}, set(), set()))
        ),
        patch.object(subscribers, "_resolve_or_create_subscriber_ipv4", AsyncMock(return_value=fake_ip_id)),
        patch.object(
            subscribers, "write_audit_log", make_asserting_audit_mock(return_value=SimpleNamespace(id=uuid.uuid4()))
        ) as mock_sub_audit,
    ):
        res_commit = await subscribers.import_subscribers_csv_commit(request=req_one, db=db_sub, claims=claims)
        assert res_commit.imported_count == 1
        assert added_objs[0].ipv4_address_id == fake_ip_id
        mock_sub_audit.assert_awaited_once()

    # Optical boxes & Inventory >2MB -> 413
    from starlette.datastructures import UploadFile

    big_upload = UploadFile(file=io.BytesIO(b"x" * (2 * 1024 * 1024 + 1)), filename="big.csv")
    with pytest.raises(HTTPException) as exc_opt_413:
        await optical_boxes.import_optical_boxes_csv_dry_run(file=big_upload, db=AsyncMock(), claims=claims)
    assert exc_opt_413.value.status_code == 413

    big_inv = UploadFile(file=io.BytesIO(b"x" * (2 * 1024 * 1024 + 1)), filename="big.csv")
    with pytest.raises(HTTPException) as exc_inv_413:
        await inventory.import_csv_dry_run(file=big_inv, claims=claims, db=AsyncMock())
    assert exc_inv_413.value.status_code == 413


@pytest.mark.asyncio
async def test_webfig_l2_denylist_tenants_audit_ssrf_version_and_redis_close() -> None:
    # WebFig L2 blocks system/reset-configuration and system/license
    for forbidden in (
        "system/reset-configuration",
        "system/reset-configuration/run",
        "system/license",
        "system/license.key",
    ):
        with pytest.raises(HTTPException) as exc_l2:
            webfig_layer2._validate_l2_path(forbidden)
        assert exc_l2.value.status_code == 403
    with pytest.raises(HTTPException) as exc_dot:
        webfig_layer2._validate_l2_path("system.reset-configuration")
    assert exc_dot.value.status_code == 400

    # tenants.get_tenant_features_audit passes is_superadmin=True for SUPERADMIN_GLOBAL
    tid = uuid.uuid4()
    db_ten = AsyncMock()
    db_ten.get = AsyncMock(return_value=Tenant(id=tid, name="T", slug="t"))
    res_aud = MagicMock()
    res_aud.scalars.return_value.all.return_value = []
    db_ten.execute = AsyncMock(return_value=res_aud)
    with patch.object(tenants, "set_tenant_context", AsyncMock()) as mock_ctx:
        await tenants.get_tenant_features_audit(
            tenant_id=tid,
            limit=20,
            db=db_ten,
            claims={"tid": str(tid), "sub": str(uuid.uuid4()), "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value},
        )
        mock_ctx.assert_awaited_once_with(db_ten, tid, is_superadmin=True)

    # ssrf _allow_dns_error_fallback False outside dev/test & blocks unresolved host
    orig_env = settings.ROSGRID_ENV
    try:
        settings.ROSGRID_ENV = "production"
        assert ssrf_mod._allow_dns_error_fallback() is False
        with patch.object(ssrf_mod.asyncio, "get_running_loop") as mock_loop:
            fake_loop = MagicMock()
            fake_loop.getaddrinfo = AsyncMock(side_effect=OSError("NXDOMAIN"))
            mock_loop.return_value = fake_loop
            ok = await ssrf_mod.is_safe_outbound_url_async(
                "https://nonexistent.invalid/api", allow_private_cidrs=["10.0.0.0/8"]
            )
            assert ok is False
    finally:
        settings.ROSGRID_ENV = orig_env

    # version_check_worker blocks unsafe GitHub URL override
    fake_ver_redis = AsyncMock()
    fake_ver_redis.hset = AsyncMock()
    fake_ver_redis.hgetall = AsyncMock(return_value={b"last_status": b"ssrf_blocked"})
    with (
        patch.object(version_check_worker.settings, "ROSGRID_GITHUB_RELEASES_API_URL", "http://127.0.0.1:8080/rel"),
        patch.object(version_check_worker, "is_safe_outbound_url_async", AsyncMock(return_value=False)),
        patch.object(version_check_worker, "get_redis_client", return_value=fake_ver_redis),
    ):
        res_ver = await version_check_worker.check_github_release_once(force=True)
        assert res_ver["last_status"] == "ssrf_blocked"

    # close_redis_client tolerates closed event loop RuntimeError
    fake_cli = MagicMock()
    fake_cli.aclose = AsyncMock(side_effect=RuntimeError("Event loop is closed"))
    redis_client_mod._redis_client = fake_cli
    await redis_client_mod.close_redis_client()
    assert redis_client_mod._redis_client is None


@pytest.mark.asyncio
async def test_maker_checker_client_close_poe_batch_and_docs_cis_extra_coverage() -> None:
    from fastapi.responses import JSONResponse

    from src.api.v1 import bulk_and_updates, network_services, wifi
    from src.models.ipam import SubscriberDevice
    from src.schemas.bulk_and_updates import RosUpdateExecuteRequest
    from src.schemas.enterprise import CapsmanToggleRequest
    from src.services.compliance.cis_hardening import (
        CisPreconditionError,
        _harden_cis_1_1,
        _harden_cis_1_2,
        _harden_cis_1_3,
    )

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": SystemRoleEnum.TENANT_ADMIN.value, "all_r": True}

    # 1. wifi.toggle_capsman_manager closes client on Maker-Checker 202 and on exception
    db_wifi = AsyncMock()
    r_res = MagicMock()
    r_res.scalar_one_or_none.return_value = Router(id=rid, tenant_id=tid, display_name="AP-1")
    db_wifi.execute = AsyncMock(return_value=r_res)

    mc_client = AsyncMock()
    mc_client.close = AsyncMock()
    with (
        patch.object(wifi, "get_router_and_client", AsyncMock(return_value=(MagicMock(), mc_client))),
        patch.object(
            wifi,
            "intercept_maker_checker_if_needed",
            AsyncMock(return_value=JSONResponse(status_code=202, content={"status": "AWAITING_APPROVAL"})),
        ),
    ):
        resp_202 = await wifi.toggle_capsman_manager(
            router_id=rid, payload=CapsmanToggleRequest(enabled=True), db=db_wifi, claims=claims
        )
        assert getattr(resp_202, "status_code", None) == 202
        mc_client.close.assert_awaited_once()

    mc_client_err = AsyncMock()
    mc_client_err.close = AsyncMock()
    with (
        patch.object(wifi, "get_router_and_client", AsyncMock(return_value=(MagicMock(), mc_client_err))),
        patch.object(wifi, "intercept_maker_checker_if_needed", AsyncMock(side_effect=RuntimeError("db fail"))),
        pytest.raises(RuntimeError),
    ):
        await wifi.toggle_capsman_manager(
            router_id=rid, payload=CapsmanToggleRequest(enabled=False), db=db_wifi, claims=claims
        )
    mc_client_err.close.assert_awaited_once()

    # 2. network_services.restore_subscriber_service closes client on Maker-Checker 202
    sub_id = uuid.uuid4()
    db_ns = AsyncMock()
    sub_res = MagicMock()
    sub_res.scalar_one_or_none.return_value = SubscriberDevice(
        id=sub_id, tenant_id=tid, router_id=rid, endpoint_identifier="sub-mc-1", status="SUSPENDED"
    )
    db_ns.execute = AsyncMock(return_value=sub_res)
    ns_client = AsyncMock()
    ns_client.close = AsyncMock()
    with (
        patch.object(network_services, "get_router_and_client", AsyncMock(return_value=(MagicMock(), ns_client))),
        patch.object(
            network_services,
            "intercept_maker_checker_if_needed",
            AsyncMock(return_value=JSONResponse(status_code=202, content={"status": "AWAITING_APPROVAL"})),
        ),
    ):
        resp_ns_202 = await network_services.restore_network_service(
            service_id=sub_id,
            idempotency_key="01933e60-1234-7000-8000-000000000001",
            db=db_ns,
            claims=claims,
            request=_make_fake_request(),
        )
        assert getattr(resp_ns_202, "status_code", None) == 202
        ns_client.close.assert_awaited_once()

    # 3. bulk_and_updates._process_upgrade_stages uses total_batch (not incremental processed count)
    r1, r2, r3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    seen_totals: list[int] = []

    def _spy_safety(failed: int, total: int, threshold: int) -> bool:
        seen_totals.append(total)
        return (failed / total * 100) >= threshold

    payload_upd = RosUpdateExecuteRequest(
        router_ids=[r1, r2, r3],
        channel="stable",
        totp_code="123456",
        safety_stop_threshold_percent=50,
    )
    with (
        patch.object(
            bulk_and_updates,
            "_execute_single_router_upgrade",
            AsyncMock(
                side_effect=[
                    ({"router_id": str(r1)}, False),
                    ({"router_id": str(r2)}, True),
                    ({"router_id": str(r3)}, True),
                ]
            ),
        ),
        patch.object(bulk_and_updates, "evaluate_safety_stop", side_effect=_spy_safety),
    ):
        res_upd, stopped = await bulk_and_updates._process_upgrade_stages(
            [[r1], [r2, r3]], payload_upd, claims, AsyncMock(), tid, uuid.uuid4()
        )
        assert stopped is False
        assert len(res_upd) == 3
        assert seen_totals == [3, 3, 3]

    # 4. Extra coverage for docs_tools, FieldCertifyOrderRequest non-str, and cis_hardening non-existing paths
    res_cat = docs_tools.handle_search_mikrotik_docs({"query": "bgp", "category": "routing"})
    assert res_cat["total_matches"] >= 1
    assert docs_tools._match_canonical_doc("/docs/nonexistent-path-abc") is None
    with pytest.raises(ValueError):
        FieldCertifyOrderRequest.model_validate({"customer_signature_svg": 123})

    cli_missing = AsyncMock()
    cli_missing.get = AsyncMock(return_value=[])
    with pytest.raises(CisPreconditionError):
        await _harden_cis_1_7(cli_missing, CisHardenSecrets())
    with pytest.raises(CisPreconditionError):
        await _harden_cis_1_10(cli_missing, CisHardenSecrets())

    async def _fake_cis_create_get(path: str) -> list[dict[str, Any]]:
        if path == "/ip/firewall/address-list":
            return [{"list": "bogons"}]
        if path == "/interface":
            return [{"name": "ether1"}]
        return []

    cli_create = AsyncMock()
    cli_create.get = AsyncMock(side_effect=_fake_cis_create_get)
    cli_create.put = AsyncMock(return_value={})
    await _harden_cis_1_7(cli_create, CisHardenSecrets())
    await _harden_cis_1_8(cli_create, CisHardenSecrets())
    await _harden_cis_1_10(cli_create, CisHardenSecrets())
    await _harden_cis_corp_6(cli_create, CisHardenSecrets())
    await _harden_cis_corp_8(cli_create, CisHardenSecrets(backup_password="SafePwd123!"))
    assert cli_create.put.await_count >= 9

    cli_nonlist = AsyncMock()
    cli_nonlist.get = AsyncMock(return_value=None)
    await _harden_cis_1_1(cli_nonlist, CisHardenSecrets())
    await _harden_cis_1_2(cli_nonlist, CisHardenSecrets())
    await _harden_cis_1_3(cli_nonlist, CisHardenSecrets())


@pytest.mark.asyncio
async def test_optical_boxes_csv_commit_audit_helpers_and_cis_isp_idempotency() -> None:
    from decimal import Decimal

    from src.core import audit as audit_mod
    from src.models.ipam import OpticalBox
    from src.schemas.ipam import OpticalBoxCsvCommitRequest, OpticalBoxCsvRowPreview
    from src.services.compliance.cis_hardening import (
        CisPreconditionError,
        _harden_bgp_md5,
        _harden_cis_2_2,
        _harden_cis_isp_1,
        _harden_cis_isp_2,
        _harden_cis_isp_4,
        _harden_cis_isp_5,
        _harden_cis_isp_6,
    )

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": SystemRoleEnum.TENANT_ADMIN.value}

    # Optical boxes CSV commit: multipart >2MB -> 413, >500 rows -> 400, upsert + insert
    class _BigUpload:
        async def read(self) -> bytes:
            return b"z" * (2 * 1024 * 1024 + 1)

    class _MultipartReq:
        headers = {"content-type": "multipart/form-data; boundary=x"}

        async def form(self) -> dict[str, object]:
            return {"file": _BigUpload()}

    with patch.object(optical_boxes, "_load_optical_box_csv_context", AsyncMock(return_value=({}, {}))):
        with pytest.raises(HTTPException) as exc_opt_commit_413:
            await optical_boxes.import_optical_boxes_csv_commit(
                request=_MultipartReq(),  # type: ignore[arg-type]
                db=AsyncMock(),
                claims=claims,
            )
        assert exc_opt_commit_413.value.status_code == 413

        too_many_boxes = [
            OpticalBoxCsvRowPreview(
                row_number=i,
                box_code=f"NAP-{i}",
                router_name="R1",
                capacity_ports=16,
                splitter_ratio="1:16",
                installation_type="POLE",
                latitude=10.0,
                longitude=-66.0,
                is_valid=True,
            )
            for i in range(1, 502)
        ]
        req_501 = _make_fake_request(OpticalBoxCsvCommitRequest(rows=too_many_boxes).model_dump_json().encode())
        with pytest.raises(HTTPException) as exc_opt_501:
            await optical_boxes.import_optical_boxes_csv_commit(request=req_501, db=AsyncMock(), claims=claims)
        assert exc_opt_501.value.status_code == 400

    existing_box = OpticalBox(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        box_code="NAP-EXIST",
        capacity_ports=8,
        splitter_ratio="1:8",
        installation_type="POLE",
        latitude=Decimal("10.0"),
        longitude=Decimal("-66.0"),
        status="ACTIVE",
    )
    fake_router = Router(id=rid, tenant_id=tid, display_name="R1")
    added_boxes: list[Any] = []

    def _add_box(obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        added_boxes.append(obj)

    db_box = AsyncMock()
    db_box.add = _add_box
    db_box.flush = AsyncMock()
    db_box.commit = AsyncMock()

    rows_upsert = [
        OpticalBoxCsvRowPreview(
            row_number=2,
            box_code="NAP-EXIST",
            router_name="R1",
            capacity_ports=16,
            splitter_ratio="1:16",
            installation_type="FACADE",
            input_power_dbm=-17.5,
            latitude=10.5,
            longitude=-66.5,
            physical_location="Poste 99",
            is_update=True,
            is_valid=True,
        ),
        OpticalBoxCsvRowPreview(
            row_number=3,
            box_code="NAP-NEW",
            router_name="R1",
            capacity_ports=16,
            splitter_ratio="1:16",
            installation_type="POLE",
            latitude=10.6,
            longitude=-66.6,
            is_update=False,
            is_valid=True,
        ),
    ]
    req_upsert = _make_fake_request(OpticalBoxCsvCommitRequest(rows=rows_upsert).model_dump_json().encode())
    with (
        patch.object(
            optical_boxes,
            "_load_optical_box_csv_context",
            AsyncMock(return_value=({"r1": fake_router}, {"nap-exist": existing_box})),
        ),
        patch.object(
            optical_boxes, "write_audit_log", make_asserting_audit_mock(return_value=SimpleNamespace(id=uuid.uuid4()))
        ) as mock_box_audit,
    ):
        res_boxes = await optical_boxes.import_optical_boxes_csv_commit(request=req_upsert, db=db_box, claims=claims)
        assert res_boxes.imported_count == 1
        assert res_boxes.updated_count == 1
        assert len(added_boxes) == 1
        mock_box_audit.assert_awaited_once()

    # core.audit helpers
    sanitized = audit_mod.sanitize_sensitive_data(
        {"role": SystemRoleEnum.TENANT_ADMIN, "amount": Decimal("12.5"), "items": [1, "ok"]}
    )
    assert sanitized["role"] == "TENANT_ADMIN"
    assert sanitized["amount"] == 12.5
    assert audit_mod._is_trusted_proxy_ip(None) is False
    assert audit_mod._is_trusted_proxy_ip("not-an-ip") is False
    with patch.object(audit_mod.settings, "ROSGRID_TRUSTED_PROXIES", ["bad-cidr", "10.0.0.0/8"]):
        assert audit_mod._is_trusted_proxy_ip("10.1.2.3") is True
        assert audit_mod._parse_forwarded_for("198.51.100.5, , 10.1.2.3") == "198.51.100.5"
    assert audit_mod._parse_valid_ip_header("not-ip") is None

    # CIS ISP idempotency early returns & fail-closed preconditions (D4)
    cli_isp_skip = AsyncMock()
    cli_isp_skip.put = AsyncMock()
    cli_isp_skip.get = AsyncMock(
        side_effect=[
            [{"comment": "CIS-2.2"}],
            [{"comment": "CIS-ISP-1"}],
            [{"comment": "CIS-ISP-2"}],
            [{"comment": "CIS-ISP-4"}],
        ]
    )
    await _harden_cis_2_2(cli_isp_skip, CisHardenSecrets())
    await _harden_cis_isp_1(cli_isp_skip, CisHardenSecrets())
    await _harden_cis_isp_2(cli_isp_skip, CisHardenSecrets())
    await _harden_cis_isp_4(cli_isp_skip, CisHardenSecrets())

    cli_isp_skip.get = AsyncMock(return_value=None)
    with pytest.raises(CisPreconditionError):
        await _harden_bgp_md5(cli_isp_skip, CisHardenSecrets())
    with pytest.raises(CisPreconditionError):
        await _harden_cis_isp_5(cli_isp_skip, CisHardenSecrets())
    await _harden_cis_isp_6(cli_isp_skip, CisHardenSecrets())
    cli_isp_skip.put.assert_not_awaited()


@pytest.mark.asyncio
async def test_wifi_and_network_services_maker_checker_client_close_all() -> None:
    from fastapi.responses import JSONResponse

    from src.api.v1 import network_services, wifi
    from src.models.ipam import SubscriberDevice
    from src.schemas.enterprise import WifiConfigurationUpdate, WifiQuickSetupRequest, WifiSsidProfile

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": SystemRoleEnum.TENANT_ADMIN.value, "all_r": True}

    db_wifi = AsyncMock()
    r_res = MagicMock()
    r_res.scalar_one_or_none.return_value = Router(id=rid, tenant_id=tid, display_name="AP-2")
    db_wifi.execute = AsyncMock(return_value=r_res)

    async def _assert_closed(coro_factory: Any) -> None:
        cli = AsyncMock()
        cli.close = AsyncMock()
        with (
            patch.object(wifi, "get_router_and_client", AsyncMock(return_value=(MagicMock(), cli))),
            patch.object(
                wifi,
                "intercept_maker_checker_if_needed",
                AsyncMock(return_value=JSONResponse(status_code=202, content={"status": "AWAITING_APPROVAL"})),
            ),
        ):
            res = await coro_factory()
            assert getattr(res, "status_code", None) == 202
            cli.close.assert_awaited_once()

    await _assert_closed(
        lambda: wifi.create_capsman_ssid(
            router_id=rid,
            payload=WifiSsidProfile(id="*1", name="corp", ssid="CORP-5G", security_type="wpa2-psk"),
            db=db_wifi,
            claims=claims,
        )
    )
    await _assert_closed(
        lambda: wifi.update_capsman_configuration(
            router_id=rid, cfg_id="*1", payload=WifiConfigurationUpdate(ssid="CORP-6G"), db=db_wifi, claims=claims
        )
    )
    await _assert_closed(lambda: wifi.delete_security_profile(router_id=rid, sec_id="*2", db=db_wifi, claims=claims))
    await _assert_closed(
        lambda: wifi.quick_setup_wifi(
            router_id=rid,
            payload=WifiQuickSetupRequest(corporate_ssid="CORP", corporate_passphrase="SuperSecretPass123!"),
            db=db_wifi,
            claims=claims,
        )
    )

    sub_id = uuid.uuid4()
    db_ns = AsyncMock()
    sub_res = MagicMock()
    sub_res.scalar_one_or_none.return_value = SubscriberDevice(
        id=sub_id, tenant_id=tid, router_id=rid, endpoint_identifier="sub-iso-1", status="ACTIVE"
    )
    db_ns.execute = AsyncMock(return_value=sub_res)
    ns_cli = AsyncMock()
    ns_cli.close = AsyncMock()
    with (
        patch.object(network_services, "get_router_and_client", AsyncMock(return_value=(MagicMock(), ns_cli))),
        patch.object(
            network_services,
            "intercept_maker_checker_if_needed",
            AsyncMock(return_value=JSONResponse(status_code=202, content={"status": "AWAITING_APPROVAL"})),
        ),
    ):
        res_iso = await network_services.isolate_network_service(
            service_id=sub_id,
            idempotency_key="01933e60-1234-7000-8000-000000000002",
            db=db_ns,
            claims=claims,
            request=_make_fake_request(),
        )
        assert getattr(res_iso, "status_code", None) == 202
        ns_cli.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_inventory_helpers_syslog_sync_and_extra_wifi_mc_close() -> None:
    from fastapi.responses import JSONResponse

    from src.api.v1 import inventory_helpers, wifi
    from src.schemas.enterprise import WifiSecurityProfileCreate

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": SystemRoleEnum.TENANT_ADMIN.value, "all_r": True}

    # 1. discover_and_persist_syslog_status: enrolled + auto-syncs missing topics + error tolerance
    fake_redis = AsyncMock()
    fake_redis.set = AsyncMock()
    fake_redis.delete = AsyncMock()
    cli_syslog = AsyncMock()
    cli_syslog.get = AsyncMock(
        side_effect=[
            [{"name": "rosgridsyslog", "target": "remote", "remote": "10.0.0.2"}],
            [{"topics": "system,info", "action": "rosgridsyslog"}],
        ]
    )
    cli_syslog.put = AsyncMock(side_effect=[{}, RuntimeError("busy"), {}])
    ok_sys = await inventory_helpers.discover_and_persist_syslog_status(cli_syslog, tid, rid, redis=fake_redis)
    assert ok_sys is True
    assert fake_redis.set.await_count == 2
    assert cli_syslog.put.await_count == 3

    # Not enrolled -> deletes KeyDB keys
    cli_no_sys = AsyncMock()
    cli_no_sys.get = AsyncMock(side_effect=[[], []])
    no_sys = await inventory_helpers.discover_and_persist_syslog_status(cli_no_sys, tid, rid, redis=fake_redis)
    assert no_sys is False
    assert fake_redis.delete.await_count == 2

    # 2. Additional wifi Maker-Checker 202 client closures
    db_wifi = AsyncMock()
    r_res = MagicMock()
    r_res.scalar_one_or_none.return_value = Router(id=rid, tenant_id=tid, display_name="AP-3")
    db_wifi.execute = AsyncMock(return_value=r_res)
    for fn_call in (
        lambda: wifi.delete_capsman_configuration(router_id=rid, cfg_id="*1", db=db_wifi, claims=claims),
        lambda: wifi.create_security_profile(
            router_id=rid,
            payload=WifiSecurityProfileCreate(name="wpa3", passphrase="SuperSecretPass123!"),
            db=db_wifi,
            claims=claims,
        ),
    ):
        cli = AsyncMock()
        cli.close = AsyncMock()
        with (
            patch.object(wifi, "get_router_and_client", AsyncMock(return_value=(MagicMock(), cli))),
            patch.object(
                wifi,
                "intercept_maker_checker_if_needed",
                AsyncMock(return_value=JSONResponse(status_code=202, content={"status": "AWAITING_APPROVAL"})),
            ),
        ):
            res = await fn_call()
            assert getattr(res, "status_code", None) == 202
            cli.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_iteration2_cis_partial_probe_fail_closed_and_evaluator_state_and_svg_xss() -> None:
    from src.services.compliance.cis_catalog import build_default_cis_rules
    from src.services.compliance.cis_evaluator import CIS_DIRECTIVE_EVALUATORS, evaluate_cis_rules
    from src.services.compliance.cis_probes import CisRouterTelemetryState, collect_cis_router_state

    # CH-M1-01: partial probe failure must fail closed for unprobed directives
    all_rules = build_default_cis_rules("CORPORATE")
    partial_cli = AsyncMock()

    async def _partial_get(path: str) -> Any:
        if path == "/ip/service":
            return [{"name": "telnet", "disabled": "true"}]
        raise RuntimeError("endpoint 404")

    partial_cli.get.side_effect = _partial_get
    partial_state = await collect_cis_router_state(partial_cli, uuid.uuid4())
    assert partial_state.probed_groups == {"ip_services"}
    res_list, *_ = evaluate_cis_rules(all_rules, set(), partial_state)
    passed_codes = {r.code for r in res_list if r.passed}
    for must_fail in (
        "CIS-1.2",
        "CIS-1.4",
        "CIS-1.6",
        "CIS-1.9",
        "CIS-ISP-2",
        "CIS-ISP-8",
        "CIS-CORP-1",
        "CIS-CORP-7",
    ):
        assert must_fail not in passed_codes

    # Reviewer Minor #1: empty list responses still record probed_groups so stale cis_applied does not pass
    empty_cli = AsyncMock()

    async def _empty_lists_get(path: str) -> Any:
        if path in (
            "/ip/service",
            "/user",
            "/ip/firewall/filter",
            "/ip/firewall/raw",
            "/interface/vlan",
            "/routing/bgp/connection",
            "/interface/bridge",
            "/system/logging",
            "/system/scheduler",
            "/routing/ospf/interface-template",
            "/ip/ipsec/profile",
        ):
            return []
        raise RuntimeError("unavailable")

    empty_cli.get.side_effect = _empty_lists_get
    empty_state = await collect_cis_router_state(empty_cli, uuid.uuid4())
    assert {"ip_services", "fw_filter", "bgp", "ipsec"}.issubset(empty_state.probed_groups)
    assert empty_state.ipsec_crypto_secure is True
    res_empty, *_ = evaluate_cis_rules(all_rules, {"CIS-1.8"}, empty_state)
    cis_1_8 = next(r for r in res_empty if r.code == "CIS-1.8")
    assert cis_1_8.passed is False

    # CH-M1-09: direct CIS_DIRECTIVE_EVALUATORS call respects state=st and unreachable
    st_bad_rb = CisRouterTelemetryState(ros_routerboot_updated=False, probed_groups={"routerboard"})
    ok_rb, _ = CIS_DIRECTIVE_EVALUATORS["CIS-1.6"](st_bad_rb, {"CIS-1.6"})
    assert ok_rb is False
    ok_unreach, _ = CIS_DIRECTIVE_EVALUATORS["CIS-1.2"](CisRouterTelemetryState.unreachable_state(), {"CIS-1.2"})
    assert ok_unreach is False

    # CH-M1-02: strict SVG XML allowlist blocks entity-encoded/style/use/set/data XSS payloads
    deep_svg = ("<g>" * 34) + "<path d='M0 0'/>" + ("</g>" * 34)
    too_many_svg = "<svg>" + ("<path d='M0 0'/>" * 2005) + "</svg>"
    bad_svgs = [
        '<svg><a xlink:href="&#x6a;avascript:alert(1)">x</a></svg>',
        '<svg><a href="javascript&#58;alert(1)">x</a></svg>',
        '<svg><a xlink:href="data:image/svg+xml;base64,PHN2ZyBvbmxvYWQ9YWxlcnQoMSk+">x</a></svg>',
        '<svg><use href="https://evil.example/xss.svg#payload"/></svg>',
        '<svg><set attributeName="href" to="jav&#x09;ascript:alert(1)"/></svg>',
        "<svg><style>@import url(https://evil.example/x.css);</style></svg>",
        "<svg><text>javascript:alert(1)</text></svg>",
        "<svg><g/>javascript:alert(1)</svg>",
        '<svg><path d="M0 0" fill="url(https://evil.example/x)"/></svg>',
        '<svg xmlns="http://evil.example/ns"><path d="M0 0"/></svg>',
        '<svg style="background:url(x)"><path d="M0 0"/></svg>',
        '<!DOCTYPE svg [<!ENTITY xxe "boom">]><svg/>',
        '<?xml-stylesheet type="text/xsl" href="evil.xsl"?><svg/>',
        "<svg><not-xml",
        "<g><path d='M0 0'/></g>",
        f"<svg>{deep_svg}</svg>",
        too_many_svg,
    ]
    for bad in bad_svgs:
        with pytest.raises(ValueError):
            FieldCertifyOrderRequest(customer_signature_svg=bad)

    valid_svg = '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="40"><path d="M1 1 L10 10" stroke="#000" fill="none"/></svg>'
    assert FieldCertifyOrderRequest(customer_signature_svg=valid_svg).customer_signature_svg == valid_svg
    valid_png = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAUA"
    assert FieldCertifyOrderRequest(customer_signature_svg=valid_png).customer_signature_svg == valid_png


@pytest.mark.asyncio
async def test_iteration2_ssrf_ipv6_pool_webfig_csv_and_crear_admin(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    import threading

    from src.mikrotik import client as mt_client_mod

    # CH-M1-05: bracketed IPv6 and non-canonical IPv4 blocked even in prod with resolve_dns=False
    monkeypatch.setattr(settings, "ROSGRID_ENV", "production")
    for bad_router_host in (
        "[::1]",
        "[::ffff:127.0.0.1]",
        "[169.254.169.254]",
        "0177.0.0.1",
        "0x7f.0.0.1",
        "2130706433",
    ):
        with pytest.raises(ValueError):
            ssrf_mod.verify_router_host_ssrf(bad_router_host, resolve_dns=False)
        with pytest.raises(ValueError):
            await ssrf_mod.verify_router_host_ssrf_async(bad_router_host, resolve_dns=False)

    for bad_url in (
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://0177.0.0.1/",
        "http://0x7f.0.0.1/",
        "http://2130706433/",
    ):
        assert ssrf_mod.is_safe_outbound_url(bad_url, resolve_dns=False) is False
        assert await ssrf_mod.is_safe_outbound_url_async(bad_url) is False

    # CH-M1-06: bare IPv6 extraction preserved across shared helper & vault
    assert ssrf_mod.extract_host_from_target("2001:db8::1") == "2001:db8::1"
    assert vault._extract_vault_host("2001:db8::1") == "2001:db8::1"
    assert ssrf_mod.extract_host_from_target("[2001:db8::1]:443") == "2001:db8::1"
    assert ssrf_mod.extract_host_from_target("https://[2001:db8::1]:8443/rest") == "2001:db8::1"
    assert ssrf_mod.extract_host_from_target("192.168.88.1:443") == "192.168.88.1"
    assert ssrf_mod.extract_host_from_target(None) == ""

    # CH-M1-07: close_all_mikrotik_clients preserves active entries belonging to other loops
    await mt_client_mod.close_all_mikrotik_clients()
    mt_client_mod._SHARED_CLIENT_POOL.clear()
    t1_ready = threading.Event()
    t2_ready = threading.Event()
    t1_done = threading.Event()
    t2_closed: list[bool] = []

    def _run_t1() -> None:
        async def _inner() -> None:
            loop = asyncio.get_running_loop()
            c1 = httpx.AsyncClient()
            mt_client_mod._SHARED_CLIENT_POOL[(id(loop), "https://198.51.100.1:443/rest", "no-pin")] = (
                mt_client_mod._PooledTargetClient(loop=loop, client=c1, semaphore=asyncio.Semaphore(4))
            )
            t1_ready.set()
            t2_ready.wait(timeout=5)
            await mt_client_mod.close_all_mikrotik_clients()
            assert c1.is_closed is True
            t1_done.set()

        asyncio.run(_inner())

    def _run_t2() -> None:
        async def _inner() -> None:
            loop = asyncio.get_running_loop()
            c2 = httpx.AsyncClient()
            mt_client_mod._SHARED_CLIENT_POOL[(id(loop), "https://198.51.100.2:443/rest", "no-pin")] = (
                mt_client_mod._PooledTargetClient(loop=loop, client=c2, semaphore=asyncio.Semaphore(4))
            )
            t2_ready.set()
            t1_done.wait(timeout=5)
            assert len(mt_client_mod._SHARED_CLIENT_POOL) == 1
            await mt_client_mod.close_all_mikrotik_clients()
            t2_closed.append(c2.is_closed)

        asyncio.run(_inner())

    th1 = threading.Thread(target=_run_t1)
    th2 = threading.Thread(target=_run_t2)
    th1.start()
    th2.start()
    th1.join(timeout=10)
    th2.join(timeout=10)
    assert t2_closed == [True]
    assert len(mt_client_mod._SHARED_CLIENT_POOL) == 0

    # CH-M1-08: _compose_l2_item_path blocks forbidden.suffix
    for bad_item in ("license.key", "reset-configuration.foo"):
        with pytest.raises(HTTPException) as exc_l2:
            webfig_layer2._compose_l2_item_path("system", bad_item)
        assert exc_l2.value.status_code == 403

    # CH-M1-03: subscribers CSV commit assigns non-None UUID before flush()
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="r1", api_base_url="https://192.0.2.1")
    db_sub = AsyncMock()
    db_sub.add = MagicMock()
    db_sub.flush = AsyncMock()
    db_sub.commit = AsyncMock()
    with (
        patch.object(
            subscribers,
            "_load_subscriber_csv_context",
            AsyncMock(return_value=({"r1": router_obj}, {}, set(), set())),
        ),
        patch.object(
            subscribers,
            "write_audit_log",
            make_asserting_audit_mock(return_value=SimpleNamespace(id=uuid.uuid4())),
        ) as mock_sub_audit,
    ):
        sub_req = _make_fake_request(
            json.dumps(
                {
                    "rows": [
                        {
                            "row_number": 2,
                            "endpoint_identifier": "CLI-UUID-1",
                            "onu_serial_number": "ZTEG99887766",
                            "onu_mac_address": "AA:BB:CC:11:22:99",
                            "router_name": "r1",
                            "is_valid": True,
                        }
                    ]
                }
            ).encode("utf-8")
        )
        sub_res = await subscribers.import_subscribers_csv_commit(
            request=sub_req,
            db=db_sub,
            claims={
                "tid": str(tid),
                "sub": str(uuid.uuid4()),
                "username": "sub_importer",
                "rol": SystemRoleEnum.TENANT_ADMIN.value,
            },
        )
        assert sub_res.imported_count == 1
        assert len(sub_res.created_ids) == 1
        assert isinstance(sub_res.created_ids[0], uuid.UUID)
        mock_sub_audit.assert_awaited_once()
        assert mock_sub_audit.call_args.kwargs["actor_username"] == "sub_importer"
        assert mock_sub_audit.call_args.kwargs["after_state"]["imported_count"] == 1

    # CH-M1-04: inventory CSV commit > 500 JSON rows returns HTTP 400 (and bad schema returns 422)
    with patch.object(inventory, "_check_tenant_router_quota", AsyncMock(return_value=None)):
        req_501 = _make_fake_request(
            json.dumps({"rows": [{"display_name": f"R{i}"} for i in range(501)]}).encode("utf-8")
        )
        with pytest.raises(HTTPException) as exc_501:
            await inventory.import_csv_commit(
                request=req_501,
                claims={"tid": str(tid), "sub": str(uuid.uuid4()), "rol": SystemRoleEnum.TENANT_ADMIN.value},
                db=AsyncMock(),
            )
        assert exc_501.value.status_code == 400

        req_bad = _make_fake_request(json.dumps({"rows": []}).encode("utf-8"))
        with pytest.raises(RequestValidationError):
            await inventory.import_csv_commit(
                request=req_bad,
                claims={"tid": str(tid), "sub": str(uuid.uuid4()), "rol": SystemRoleEnum.TENANT_ADMIN.value},
                db=AsyncMock(),
            )

    # Reviewer Minor #2: crear_admin.py --password help text reflects 15-char STIG minimum
    crear_admin_src = Path(__file__).resolve().parents[2] / "scripts" / "crear_admin.py"
    assert "mínimo 15 caracteres" in crear_admin_src.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_iteration3_csv_commit_endpoints_reject_malformed_non_dict_invalid_schema_422_and_501_rows_400() -> None:
    """CH-M1-04-R1/R2: los 3 endpoints CSV commit retornan 422 ante JSON malformado/NaN/Infinity/no-dict/schema inválido y 400 si > 500 filas."""
    tid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": SystemRoleEnum.TENANT_ADMIN.value}
    bad_422_bodies = (
        b"{malformed",
        b"[]",
        b'"str"',
        b"123",
        b"null",
        b'{"rows": NaN}',
        b'{"rows": [NaN]}',
        b'{"rows": Infinity}',
        b'{"rows": -Infinity}',
    )
    schema_422_bodies = (
        json.dumps({"rows": "not-a-list"}).encode("utf-8"),
        json.dumps({"rows": [{"unexpected": 1}]}).encode("utf-8"),
    )
    body_501 = json.dumps({"rows": [{"row_number": i} for i in range(501)]}).encode("utf-8")

    with (
        patch.object(inventory, "_check_tenant_router_quota", AsyncMock(return_value=None)),
        patch.object(subscribers, "_load_subscriber_csv_context", AsyncMock(return_value=({}, {}, set(), set()))),
        patch.object(optical_boxes, "_load_optical_box_csv_context", AsyncMock(return_value=({}, {}))),
    ):
        for raw_body in bad_422_bodies:
            with pytest.raises(HTTPException) as exc_inv:
                await inventory.import_csv_commit(request=_make_fake_request(raw_body), claims=claims, db=AsyncMock())
            assert exc_inv.value.status_code == 422

            with pytest.raises(HTTPException) as exc_sub:
                await subscribers.import_subscribers_csv_commit(
                    request=_make_fake_request(raw_body), db=AsyncMock(), claims=claims
                )
            assert exc_sub.value.status_code == 422

            with pytest.raises(HTTPException) as exc_opt:
                await optical_boxes.import_optical_boxes_csv_commit(
                    request=_make_fake_request(raw_body), db=AsyncMock(), claims=claims
                )
            assert exc_opt.value.status_code == 422

        for raw_body in schema_422_bodies:
            with pytest.raises(RequestValidationError):
                await inventory.import_csv_commit(request=_make_fake_request(raw_body), claims=claims, db=AsyncMock())

            with pytest.raises(RequestValidationError):
                await subscribers.import_subscribers_csv_commit(
                    request=_make_fake_request(raw_body), db=AsyncMock(), claims=claims
                )

            with pytest.raises(RequestValidationError):
                await optical_boxes.import_optical_boxes_csv_commit(
                    request=_make_fake_request(raw_body), db=AsyncMock(), claims=claims
                )

        with pytest.raises(HTTPException) as exc_inv_501:
            await inventory.import_csv_commit(request=_make_fake_request(body_501), claims=claims, db=AsyncMock())
        assert exc_inv_501.value.status_code == 400

        with pytest.raises(HTTPException) as exc_sub_501:
            await subscribers.import_subscribers_csv_commit(
                request=_make_fake_request(body_501), db=AsyncMock(), claims=claims
            )
        assert exc_sub_501.value.status_code == 400

        with pytest.raises(HTTPException) as exc_opt_501:
            await optical_boxes.import_optical_boxes_csv_commit(
                request=_make_fake_request(body_501), db=AsyncMock(), claims=claims
            )
        assert exc_opt_501.value.status_code == 400


@pytest.mark.asyncio
async def test_iteration4_csv_commit_nan_inf_and_production_422_anti_enumeration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CH-M1-04-R2 & CH-M1-04-R3: NaN/Infinity -> 422, production 422 anti-enumeración y validation_exception_handler seguro."""
    from decimal import Decimal

    import jwt
    from httpx import ASGITransport, AsyncClient

    from src.db.session import get_tenant_db_session
    from src.main import _sanitize_validation_errors, create_app

    # 1. Verifica sanitizador directo contra valores no serializables en JSON RFC 8259
    sample_id = uuid.uuid4()
    raw_errors = [
        {
            "loc": ("body", "rows"),
            "input": float("nan"),
            "inf": float("inf"),
            "dec": Decimal("NaN"),
            "dec_ok": Decimal("12.5"),
            "uid": sample_id,
            "opaque": object(),
            "raw_bytes": b"\xff\xfe",
            "ctx": {"error": ValueError("invalid")},
        }
    ]
    sanitized = _sanitize_validation_errors(raw_errors)
    encoded = json.dumps(sanitized, allow_nan=False)
    assert '"nan"' in encoded.lower()
    assert '"inf"' in encoded.lower()
    assert str(sample_id) in encoded
    assert "12.5" in encoded

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    sid = str(uuid.uuid4())
    token = jwt.encode(
        {
            "sub": str(uid),
            "tid": str(tid),
            "sid": sid,
            "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value,
            "typ": "access",
            "username": "qa_superadmin",
        },
        settings.ROSGRID_JWT_SECRET_KEY,
        algorithm="HS256",
    )

    fake_db = AsyncMock()
    csv_endpoints = (
        "/api/v1/inventory/import-csv/commit",
        "/api/v1/subscriber-devices/import-csv/commit",
        "/api/v1/optical-boxes/import-csv/commit",
    )
    nan_inf_payloads = (
        b'{"rows": NaN}',
        b'{"rows": [NaN]}',
        b'{"rows": Infinity}',
    )

    with (
        patch("src.api.deps.validate_and_touch_session_activity", AsyncMock(return_value=(True, None))),
        patch("src.redis_layer.idempotency.validate_and_touch_session_activity", AsyncMock(return_value=(True, None))),
        patch("src.api.deps.cancel_session_closing", AsyncMock(return_value=None)),
        patch("src.api.deps.resolve_tenant_feature", AsyncMock(return_value=True)),
        patch.object(inventory, "_check_tenant_router_quota", AsyncMock(return_value=None)),
        patch.object(subscribers, "_load_subscriber_csv_context", AsyncMock(return_value=({}, {}, set(), set()))),
        patch.object(optical_boxes, "_load_optical_box_csv_context", AsyncMock(return_value=({}, {}))),
    ):
        for env_name in ("qa_test", "production"):
            monkeypatch.setattr(settings, "ROSGRID_ENV", env_name)
            test_app = create_app()
            test_app.dependency_overrides[get_tenant_db_session] = lambda: fake_db

            async with AsyncClient(
                transport=ASGITransport(app=test_app, raise_app_exceptions=False),
                base_url="http://testserver",
            ) as client:
                for ep in csv_endpoints:
                    for raw in nan_inf_payloads:
                        resp = await client.post(
                            ep,
                            content=raw,
                            headers={
                                "Authorization": f"Bearer {token}",
                                "Content-Type": "application/json",
                                "Idempotency-Key": str(uuid.uuid4()),
                            },
                        )
                        assert resp.status_code == 422, f"{env_name} {ep} {raw!r} -> {resp.status_code}"
                        assert resp.json()["detail"] == "JSON inválido o malformado."

                    resp_schema = await client.post(
                        ep,
                        content=b'{"rows": [{"unexpected": 1}]}',
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Content-Type": "application/json",
                            "Idempotency-Key": str(uuid.uuid4()),
                        },
                    )
                    assert resp_schema.status_code == 422
                    if env_name == "production":
                        assert resp_schema.json() == {
                            "detail": "Los datos proporcionados no cumplen con los requisitos de validación."
                        }
                    else:
                        assert isinstance(resp_schema.json()["detail"], list)

                # Control: POST /api/v1/field-ops/certify con NaN tampoco debe crashear con 500 en qa_test ni production
                resp_cert = await client.post(
                    "/api/v1/field-ops/certify",
                    content=b'{"customer_signature_svg": NaN}',
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json",
                        "Idempotency-Key": str(uuid.uuid4()),
                    },
                )
                assert resp_cert.status_code == 422
                if env_name == "production":
                    assert resp_cert.json() == {
                        "detail": "Los datos proporcionados no cumplen con los requisitos de validación."
                    }
                else:
                    assert isinstance(resp_cert.json()["detail"], list)


def test_iteration3_all_36_cis_directive_evaluators_fail_closed_on_unreachable_state() -> None:
    """CH-M1-09-R1: los 36 evaluadores CIS directos fallan de forma cerrada cuando state.unreachable es True."""
    from src.services.compliance.cis_evaluator import CIS_DIRECTIVE_EVALUATORS
    from src.services.compliance.cis_probes import CisRouterTelemetryState

    assert len(CIS_DIRECTIVE_EVALUATORS) == 36
    all_codes = set(CIS_DIRECTIVE_EVALUATORS.keys())
    unreach = CisRouterTelemetryState.unreachable_state()

    ok_1_1, msg_1_1 = CIS_DIRECTIVE_EVALUATORS["CIS-1.1"](unreach, {"CIS-1.1"})
    assert ok_1_1 is False
    assert "inalcanzable" in msg_1_1.lower()

    for code, evaluator in CIS_DIRECTIVE_EVALUATORS.items():
        passed, msg = evaluator(unreach, all_codes)
        assert passed is False, f"{code} must fail closed on unreachable_state()"
        assert "inalcanzable" in msg.lower()
