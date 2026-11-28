# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias de regresión Tier-5 (L4, L5, L6, L8-1, L8-3, G1–G4)."""

import asyncio
import ipaddress
import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from httpx import AsyncClient
from pydantic import AnyUrl, HttpUrl
from sqlalchemy.ext.asyncio import AsyncSession

from scripts import generar_token_mcp
from src.api.deps import get_current_user_claims
from src.api.v1 import approvals as api_approvals
from src.api.v1 import auth as api_auth
from src.api.v1 import bulk_and_updates as api_bulk
from src.api.v1 import compliance as api_compliance
from src.api.v1 import network_services as api_network_services
from src.api.v1 import sessions as api_sessions
from src.api.v1 import switching as api_switching
from src.api.v1 import traffic_flow as api_traffic
from src.api.v1 import users as api_users
from src.api.v1 import webfig_common
from src.api.v1 import webfig_layer2 as api_l2
from src.api.v1 import webfig_ppp as api_ppp
from src.api.v1 import webfig_system_tools as api_systools
from src.api.v1 import wifi as api_wifi
from src.core.audit import sanitize_sensitive_data
from src.core.crypto import encrypt_aes_gcm, hash_password
from src.core.dispatch_security import sign_approval_dispatch
from src.db.session import get_db_session
from src.main import app
from src.mikrotik.client import MikrotikRestClient, _PooledTargetClient
from src.models.core import SystemRoleEnum, Tenant, TenantStatusEnum, User, UserRouterPermission
from src.models.inventory import Router, RouterNetworkRoleEnum, SSLTrustStatusEnum
from src.models.ipam import BandwidthProfile, CustomerServiceStatusEnum, SubscriberDevice
from src.models.operations import (
    ApprovalRequest,
    ApprovalStatusEnum,
    BulkJobStatusEnum,
    CriticalActionTypeEnum,
    GoldenConfigTemplate,
)
from src.redis_layer.sessions import (
    _should_evict_active_session,
    kill_session,
    purge_expired_active_sessions,
    validate_and_touch_session_activity,
)
from src.schemas.approvals import ApproveRequestPayload, RejectRequestPayload
from src.schemas.bulk_and_updates import BulkJobCreateRequest
from src.schemas.enterprise import (
    CapsmanToggleRequest,
    RogueDhcpIsolatePortRequest,
    WifiConfigurationCreate,
    WifiConfigurationUpdate,
    WifiProvisioningRuleCreate,
    WifiQuickSetupRequest,
    WifiSecurityProfileCreate,
    WifiSsidProfile,
)
from src.schemas.traffic_flow import TrafficMitigationRequest
from src.schemas.users import GenerateMcpTokenRequest
from src.schemas.webfig_layer2 import (
    DynamicLayer2BulkRequest,
    DynamicLayer2CommandRequest,
    DynamicLayer2WriteRequest,
)
from src.schemas.webfig_ops import (
    PppSecretCreateRequest,
    PppSecretUpdateRequest,
    SystemRebootRequest,
    SystemUserCreateRequest,
)
from src.services.diagnostics_and_siem import redact_sensitive_diagnostic_text
from src.workers.syslog_collector import _index_syslog_row
from tests.conftest import FakeAsyncRedis, make_asserting_audit_mock


class _SubclassedAsyncSession(AsyncSession):
    """Subclase de AsyncSession para validar isinstance() frente a type() is AsyncSession (L4)."""


# ============================================================================
# L4: isinstance(db, AsyncSession) en approve_request y reject_request
# ============================================================================


@pytest.mark.asyncio
async def test_approvals_subclass_async_session_enforces_totp_and_row_lock() -> None:
    tid = uuid.uuid4()
    maker_id = uuid.uuid4()
    checker_id = uuid.uuid4()
    approval_id = uuid.uuid4()

    checker_ct, checker_iv, checker_tag = encrypt_aes_gcm(b"JBSWY3DPEHPK3PXP", f"{tid}:{checker_id}".encode())
    checker_user = User(
        id=checker_id,
        tenant_id=tid,
        username="checker_totp",
        email="checker@rosgrid.local",
        full_name="Checker User",
        password_hash="hash",
        role=SystemRoleEnum.TENANT_ADMIN,
        is_active=True,
        totp_enabled=True,
        totp_secret_ciphertext=checker_ct,
        totp_secret_iv=checker_iv,
        totp_secret_tag=checker_tag,
    )
    pending_approval = ApprovalRequest(
        id=approval_id,
        tenant_id=tid,
        router_id=uuid.uuid4(),
        action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
        status=ApprovalStatusEnum.PENDING,
        summary="Test L4",
        requester_justification="Test",
        ros_rest_method="POST",
        ros_rest_path="/ip/firewall/filter",
        request_payload={"chain": "input"},
        requested_by=maker_id,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        created_at=datetime.now(UTC),
    )

    sub_db = _SubclassedAsyncSession()
    sub_db.get = AsyncMock(return_value=checker_user)  # type: ignore[method-assign]
    exec_res = MagicMock()
    exec_res.scalar_one_or_none.return_value = pending_approval
    sub_db.execute = AsyncMock(return_value=exec_res)  # type: ignore[method-assign]

    claims = {"tid": str(tid), "sub": str(checker_id), "rol": SystemRoleEnum.TENANT_ADMIN.value}
    fake_req = MagicMock()
    fake_req.client.host = "127.0.0.1"

    with pytest.raises(HTTPException) as exc_app:
        await api_approvals.approve_request(
            approval_id=approval_id,
            payload=ApproveRequestPayload(review_comment="Sin TOTP", totp_code=None),
            request=fake_req,
            claims=claims,
            db=sub_db,
        )
    assert exc_app.value.status_code == 400
    sub_db.get.assert_awaited_once_with(User, checker_id)

    with pytest.raises(HTTPException) as exc_rej:
        await api_approvals.reject_request(
            approval_id=approval_id,
            payload=RejectRequestPayload(review_comment="Sin TOTP", totp_code=None),
            request=fake_req,
            claims=claims,
            db=sub_db,
        )
    assert exc_rej.value.status_code == 400

    with pytest.raises(HTTPException) as exc_bad_app:
        await api_approvals.approve_request(
            approval_id=approval_id,
            payload=ApproveRequestPayload(review_comment="Mal TOTP", totp_code="000000"),
            request=fake_req,
            claims=claims,
            db=sub_db,
        )
    assert exc_bad_app.value.status_code == 401

    with pytest.raises(HTTPException) as exc_bad_rej:
        await api_approvals.reject_request(
            approval_id=approval_id,
            payload=RejectRequestPayload(review_comment="Mal TOTP", totp_code="000000"),
            request=fake_req,
            claims=claims,
            db=sub_db,
        )
    assert exc_bad_rej.value.status_code == 401

    # Verificar que también ejecuta la consulta .with_for_update() (execute) cuando no exige TOTP
    checker_user.totp_enabled = False
    pending_approval.status = ApprovalStatusEnum.APPROVED_AND_EXECUTED  # Fuerza salida 400 tras el bloqueo
    with pytest.raises(HTTPException) as exc_locked:
        await api_approvals.reject_request(
            approval_id=approval_id,
            payload=RejectRequestPayload(review_comment="Ya procesada", totp_code=None),
            request=fake_req,
            claims=claims,
            db=sub_db,
        )
    assert exc_locked.value.status_code == 400
    sub_db.execute.assert_awaited()

    # list_approvals con sesión mock (not isinstance AsyncSession) resuelve usuario y router
    mock_db = AsyncMock()
    list_res = MagicMock()
    list_res.scalars.return_value.all.return_value = [pending_approval]
    cnt_res = MagicMock()
    cnt_res.scalar.return_value = 1
    mock_db.execute = AsyncMock(side_effect=[cnt_res, list_res])
    router_obj = Router(id=pending_approval.router_id, tenant_id=tid, display_name="Edge-List")
    mock_db.get = AsyncMock(side_effect=[checker_user, router_obj])
    listed = await api_approvals.list_approvals(
        status_filter=None,
        limit=50,
        offset=0,
        claims=claims,
        db=mock_db,
    )
    assert listed.total == 1
    assert listed.items[0].requested_by_username == "checker_totp"
    assert listed.items[0].router_name == "Edge-List"

    # Second call with exception inside mock fallback covers 196-198 safely
    mock_db_err = AsyncMock()
    mock_db_err.execute = AsyncMock(side_effect=[cnt_res, list_res])
    mock_db_err.get = AsyncMock(side_effect=RuntimeError("mock get err"))
    listed_fallback = await api_approvals.list_approvals(
        status_filter=ApprovalStatusEnum.PENDING,
        limit=10,
        offset=0,
        claims=claims,
        db=mock_db_err,
    )
    assert listed_fallback.total == 1

    # approve_request con sesión mock (not isinstance AsyncSession) valida fallback no-FOR-UPDATE (462-467)
    mock_app_db = AsyncMock()
    mock_app_db.get = AsyncMock(return_value=pending_approval)
    with pytest.raises(HTTPException) as exc_mock_app:
        await api_approvals.approve_request(
            approval_id=approval_id,
            payload=ApproveRequestPayload(review_comment="Mock fallback", totp_code=None),
            request=fake_req,
            claims=claims,
            db=mock_app_db,
        )
    assert exc_mock_app.value.status_code == 400


# ============================================================================
# L5: IPv6 Host/Port/CIDR Parsing en Syslog Collector y Traffic Flow
# ============================================================================


def test_ipv6_parsing_syslog_and_traffic_flow() -> None:
    r1 = uuid.uuid4()
    r2 = uuid.uuid4()
    t1 = uuid.uuid4()
    ip_candidates: dict[str, dict[uuid.UUID, uuid.UUID]] = {}
    name_candidates: dict[str, list[tuple[uuid.UUID, uuid.UUID]]] = {}

    _index_syslog_row((r1, t1, "https://[2001:db8::1]:8443", "R-V6-1", None), ip_candidates, name_candidates)
    _index_syslog_row((r2, t1, "https://[::ffff:192.0.2.1]:443", "R-V6-2", None), ip_candidates, name_candidates)
    _index_syslog_row((r2, t1, "https://core-router.example.com:8443", "R-HOST", None), ip_candidates, name_candidates)

    assert "2001:db8::1" in ip_candidates
    assert "[2001" not in ip_candidates
    assert "::ffff:192.0.2.1" in ip_candidates
    assert "core-router.example.com" in ip_candidates
    assert "[" not in ip_candidates

    for raw, expected in (
        ("[2001:db8::1]:8443", "2001:db8::1"),
        ("[::ffff:192.0.2.1]:443", "::ffff:192.0.2.1"),
        ("2001:db8::1", "2001:db8::1"),
        ("2001:db8::1/64", "2001:db8::1"),
    ):
        extracted = api_traffic._extract_ip_from_address(raw)
        assert extracted == expected
        assert api_traffic._is_valid_anomaly_source_ip(extracted) is True


@pytest.mark.asyncio
async def test_mitigate_traffic_anomaly_accepts_ipv6_and_cidr() -> None:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPPORT_L3.value, "preferred_username": "noc_l3"}
    router_obj = Router(
        id=rid,
        tenant_id=tid,
        display_name="Core-V6",
        api_base_url="https://[2001:db8::10]:443",
        api_port=443,
        ssl_trust_status=SSLTrustStatusEnum.TRUSTED_PINNED,
    )
    client = AsyncMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    db = AsyncMock()
    db.add = MagicMock()
    _db_res = MagicMock()
    _db_res.scalar_one_or_none.return_value = None
    db.execute.return_value = _db_res
    req = MagicMock()
    req.client.host = "127.0.0.1"

    for target in ("2001:db8::1", "2001:db8::1/64", "[2001:db8::1]:8443", "[::ffff:192.0.2.1]:443"):
        with (
            patch("src.api.v1.traffic_flow.get_router_and_client", AsyncMock(return_value=(router_obj, client))),
            patch("src.api.v1.traffic_flow.execute_safe_mutation", AsyncMock(return_value={"ret": "*1"})),
            patch("src.api.v1.traffic_flow.write_audit_log", make_asserting_audit_mock()) as mock_traffic_audit,
        ):
            res = await api_traffic.mitigate_traffic_anomaly(
                payload=TrafficMitigationRequest(router_id=rid, target_ip=target, action="fast_drop"),
                request=req,
                claims=claims,
                db=db,
            )
            assert res.status == "MITIGATED"
            assert res.target_ip == target
            mock_traffic_audit.assert_awaited_once()
            assert mock_traffic_audit.await_args is not None
            assert mock_traffic_audit.await_args.kwargs["actor_username"] == "noc_l3"
            assert mock_traffic_audit.await_args.kwargs["router_display_name"] == "Core-V6"

    with pytest.raises(HTTPException) as exc_bad:
        await api_traffic.mitigate_traffic_anomaly(
            payload=TrafficMitigationRequest(router_id=rid, target_ip="2001:db8::1/999", action="fast_drop"),
            request=req,
            claims=claims,
            db=db,
        )
    assert exc_bad.value.status_code == 422


# ============================================================================
# L6: Maker-Checker vs POLICY_MATRIX, Overrides y Tenant.enforce_maker_checker
# ============================================================================


@pytest.mark.asyncio
async def test_maker_checker_policy_matrix_overrides_and_tenant_flag(fake_redis: FakeAsyncRedis) -> None:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()

    db = AsyncMock()
    db.add = MagicMock()
    _db_res = MagicMock()
    _db_res.scalar_one_or_none.return_value = None
    db.execute.return_value = _db_res
    no_perm_res = MagicMock()
    no_perm_res.scalar_one_or_none.return_value = None
    empty_dup_res = MagicMock()
    empty_dup_res.scalars.return_value.all.return_value = []
    db.execute = AsyncMock(side_effect=[no_perm_res, empty_dup_res] * 6)

    # 1. SUPERVISOR en WEBFIG_L2_RPC_COMMANDS debe interceptarse (202) según POLICY_MATRIX
    sup_claims = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPERVISOR.value}
    res_sup = await webfig_common.intercept_maker_checker_if_needed(
        db=db,
        claims=sup_claims,
        router_id=rid,
        summary="RPC L2 Supervisor",
        ros_rest_method="POST",
        ros_rest_path="/certificate/sign",
        request_payload={".id": "*1"},
        action_key="WEBFIG_L2_RPC_COMMANDS",
    )
    assert isinstance(res_sup, JSONResponse)
    assert res_sup.status_code == 202

    # 2. Override dinámico MAKER_CHECKER intercepta a SUPPORT_L3
    await fake_redis.set(f"rg:{tid}:rbac:SUPPORT_L3", json.dumps({"CONFIG_STANDARD_L1": "MAKER_CHECKER"}))
    l3_claims = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPPORT_L3.value}
    res_l3 = await webfig_common.intercept_maker_checker_if_needed(
        db=db,
        claims=l3_claims,
        router_id=rid,
        summary="Override dinámico L3",
        ros_rest_method="PUT",
        ros_rest_path="/ip/pool",
        request_payload={"name": "pool-l3"},
        action_key="CONFIG_STANDARD_L1",
    )
    assert isinstance(res_l3, JSONResponse)
    assert res_l3.status_code == 202

    # 3. SUPPORT_L2 en acciones ALLOW (SUBSCRIBERS_QOS_PROVISIONING, WIFI_CAPSMAN_PROVISIONING, pool L1) ejecuta directo
    l2_claims = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPPORT_L2.value}
    for action_k, path in (
        ("SUBSCRIBERS_QOS_PROVISIONING", "/queue/simple"),
        ("WIFI_CAPSMAN_PROVISIONING", "/interface/wifi/configuration"),
        ("CONFIG_STANDARD_L1", "/ip/pool"),
    ):
        res_allow = await webfig_common.intercept_maker_checker_if_needed(
            db=db,
            claims=l2_claims,
            router_id=rid,
            summary=f"Directo {action_k}",
            ros_rest_method="PUT",
            ros_rest_path=path,
            request_payload={"name": "ok"},
            action_key=action_k,
        )
        assert res_allow is None

    # 4. SUPPORT_L2 en acción crítica /ip/address sí se intercepta por classify_critical_mikrotik_operation
    res_crit = await webfig_common.intercept_maker_checker_if_needed(
        db=db,
        claims=l2_claims,
        router_id=rid,
        summary="IP crítica L2",
        ros_rest_method="PUT",
        ros_rest_path="/ip/address",
        request_payload={"address": "198.51.100.1/24"},
        action_key="CONFIG_STANDARD_L1",
    )
    assert isinstance(res_crit, JSONResponse)
    assert res_crit.status_code == 202

    # 5. Tenant.enforce_maker_checker=False desactiva intercepción (vía DB miss->cache y cache hit)
    class _TenantFlagRes:
        def __init__(self, row: tuple[Any, ...] | None) -> None:
            self._row = row

        def fetchone(self) -> tuple[Any, ...] | None:
            return self._row

        def scalar_one_or_none(self) -> Any:
            return self._row[0] if self._row else None

    class _TenantDbSess:
        async def execute(self, stmt: Any, *_args: Any, **_kwargs: Any) -> _TenantFlagRes:
            if "enforce_maker_checker" in str(stmt):
                return _TenantFlagRes((False,))
            return _TenantFlagRes(None)

    class _TenantDbCtx:
        async def __aenter__(self) -> _TenantDbSess:
            return _TenantDbSess()

        async def __aexit__(self, *_args: Any) -> None:
            return None

    assert (
        webfig_common._infer_maker_checker_action_key(
            "/system/reboot", CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN
        )
        == "REBOOT_SHUTDOWN"
    )
    assert (
        webfig_common._infer_maker_checker_action_key(
            "/system/script/run", CriticalActionTypeEnum.BACKUP_RESTORE_OR_CUSTOM_SCRIPT
        )
        == "RESTORE_BACKUP_CUSTOM_SCRIPT"
    )
    assert (
        webfig_common._infer_maker_checker_action_key(
            "/ip/firewall/filter", CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE
        )
        == "CRITICAL_NETWORK_ACTIONS"
    )
    assert (
        webfig_common._infer_maker_checker_action_key(
            "/interface/wifi/configuration", CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE
        )
        == "WIFI_CAPSMAN_PROVISIONING"
    )

    await fake_redis.delete(f"rg:{tid}:features")
    l1_claims = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPPORT_L1.value}
    with patch("src.db.session.async_session_maker", lambda: _TenantDbCtx()):
        res_disabled_db = await webfig_common.intercept_maker_checker_if_needed(
            db=db,
            claims=l1_claims,
            router_id=rid,
            summary="Tenant DB flag False",
            ros_rest_method="POST",
            ros_rest_path="/ip/firewall/filter",
            request_payload={"chain": "input"},
            action_key="CRITICAL_NETWORK_ACTIONS",
        )
    assert res_disabled_db is None
    assert await fake_redis.hget(f"rg:{tid}:features", "enforce_maker_checker") == "0"

    res_disabled = await webfig_common.intercept_maker_checker_if_needed(
        db=db,
        claims=l1_claims,
        router_id=rid,
        summary="Tenant sin Maker-Checker",
        ros_rest_method="POST",
        ros_rest_path="/ip/firewall/filter",
        request_payload={"chain": "input"},
        action_key="CRITICAL_NETWORK_ACTIONS",
    )
    assert res_disabled is None

    # BulkJob con enforce_maker_checker=False crea trabajo QUEUED (no AWAITING_APPROVAL)
    added_objs: list[Any] = []
    bulk_db = AsyncMock()
    bulk_db.add = MagicMock(side_effect=added_objs.append)
    bulk_db.flush = AsyncMock()
    bulk_db.commit = AsyncMock()
    bulk_db.refresh = AsyncMock()
    bulk_db_res = MagicMock()
    bulk_db_res.scalars.return_value.all.return_value = [rid]
    bulk_db.execute = AsyncMock(return_value=bulk_db_res)
    with (
        patch("src.api.v1.bulk_and_updates._resolve_target_router_ids", AsyncMock(return_value=[rid])),
        patch("src.api.v1.bulk_and_updates._check_router_permission", AsyncMock()),
        patch("src.api.v1.bulk_and_updates.write_audit_log", make_asserting_audit_mock()) as mock_bulk_audit,
        patch(
            "src.api.v1.bulk_and_updates.execute_bulk_job_on_fleet",
            AsyncMock(side_effect=lambda job, *_a: job),
        ) as mock_exec_fleet,
        patch(
            "src.api.v1.bulk_and_updates.get_bulk_job",
            AsyncMock(side_effect=lambda jid, *_a: added_objs[0]),
        ),
    ):
        bulk_res = await api_bulk.create_bulk_job(
            payload=BulkJobCreateRequest(
                job_type="CONFIG_TEMPLATE",
                title="Bulk sin Maker-Checker",
                target_router_ids=[str(rid)],
                execution_parameters={"dry_run": True},
            ),
            claims={**l2_claims, "preferred_username": "l2_op"},
            db=bulk_db,
        )
        assert bulk_res.status == BulkJobStatusEnum.QUEUED
        mock_exec_fleet.assert_awaited_once()
        mock_bulk_audit.assert_awaited_once()
        assert mock_bulk_audit.await_args is not None
        assert mock_bulk_audit.await_args.kwargs["actor_username"] == "l2_op"
        assert not any(isinstance(o, ApprovalRequest) for o in added_objs)


# ============================================================================
# L8-1: Account Lockout cuando is_locked=True y locked_until=None
# ============================================================================


@pytest.mark.asyncio
async def test_locked_account_with_none_locked_until_blocks_login_and_2fa(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
) -> None:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    locked_user = User(
        id=uid,
        tenant_id=tid,
        username="locked_perm",
        email="locked_perm@rosgrid.local",
        full_name="Locked Permanent",
        password_hash=hash_password("ValidStigPass2026!"),
        role=SystemRoleEnum.SUPPORT_L2,
        is_active=True,
        is_locked=True,
        locked_until=None,
        failed_login_attempts=5,
        totp_enabled=True,
    )
    db = AsyncMock()
    db.add = MagicMock()
    _db_res = MagicMock()
    _db_res.scalar_one_or_none.return_value = None
    db.execute.return_value = _db_res

    with pytest.raises(HTTPException) as exc_login:
        await api_auth._verify_user_credentials(db, locked_user, "ValidStigPass2026!")
    assert exc_login.value.status_code == 423
    assert locked_user.is_locked is True

    # Paso 2 (2FA verify) también debe rechazar con HTTP 423
    cid = "chal-locked-none"
    await fake_redis.hset(
        f"rg:{tid}:preauth:{cid}",
        mapping={"user_id": str(uid), "tenant_id": str(tid), "status": "2FA_REQUIRED", "attempts": "0"},
    )
    await fake_redis.set(f"rg:preauth_idx:{cid}", str(tid))

    class _ExecRes:
        def __init__(self, val: Any) -> None:
            self._val = val

        def scalar_one_or_none(self) -> Any:
            return self._val

    fake_db = AsyncMock()
    fake_db.add = MagicMock()
    fake_db.get = AsyncMock(return_value=None)
    fake_db.execute = AsyncMock(
        side_effect=lambda stmt, *_a, **_kw: _ExecRes(locked_user if "from users" in str(stmt).lower() else None)
    )
    app.dependency_overrides[get_db_session] = lambda: fake_db
    try:
        res_2fa = await async_client.post(
            "/api/v1/auth/2fa/verify",
            json={"challenge_id": cid, "totp_code": "123456"},
        )
        assert res_2fa.status_code == 423
    finally:
        app.dependency_overrides.pop(get_db_session, None)


# ============================================================================
# L8-3: sanitize_sensitive_data convierte IPv*Address/Network y AnyUrl
# ============================================================================


@pytest.mark.asyncio
async def test_sanitize_sensitive_data_coerces_ip_networks_and_urls() -> None:
    payload = {
        "v4": ipaddress.IPv4Address("192.0.2.1"),
        "v6": ipaddress.IPv6Address("2001:db8::1"),
        "net4": ipaddress.IPv4Network("198.51.100.0/24"),
        "net6": ipaddress.IPv6Network("2001:db8::/48"),
        "url_http": HttpUrl("https://router.example.com:8443/rest"),
        "url_any": AnyUrl("wss://telemetry.example.com/ws"),
        "api_token": "SuperSecretToken",
    }
    sanitized = sanitize_sensitive_data(payload)
    assert sanitized["v4"] == "192.0.2.1"
    assert sanitized["v6"] == "2001:db8::1"
    assert sanitized["net4"] == "198.51.100.0/24"
    assert sanitized["net6"] == "2001:db8::/48"
    assert sanitized["url_http"] == "https://router.example.com:8443/rest"
    assert sanitized["url_any"] == "wss://telemetry.example.com/ws"
    assert sanitized["api_token"] == "[REDACTED]"
    dumped = json.dumps(sanitized)
    assert "2001:db8::1" in dumped
    assert isinstance(Tenant(slug="t", name="T", status=TenantStatusEnum.ACTIVE), Tenant)
    assert api_traffic._extract_ip_from_address("") == ""
    assert api_traffic._extract_ip_from_address("[2001:db8::1") == "[2001:db8::1"
    with patch("src.db.session.async_session_maker", side_effect=RuntimeError("db down")):
        assert await webfig_common._is_maker_checker_enforced(uuid.uuid4()) is True
        assert await webfig_common.is_auto_safemode_enforced(uuid.uuid4()) is True


# ============================================================================
# G1: 90-Day MCP SERVICE_ACCOUNT Session Survival & Kill-Switch Enforcement
# ============================================================================


@pytest.mark.asyncio
async def test_mcp_service_account_90d_session_survives_idle_and_active_purge_and_honors_kill_switch(
    fake_redis: FakeAsyncRedis,
) -> None:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    admin_uid = uuid.uuid4()
    tenant = Tenant(id=tid, slug="isp-mcp", name="ISP MCP", status=TenantStatusEnum.ACTIVE)
    sa_user = User(
        id=uid,
        tenant_id=tid,
        username="hermes_mcp",
        email="hermes@isp-mcp.local",
        full_name="Hermes MCP",
        password_hash="hash",
        role=SystemRoleEnum.SERVICE_ACCOUNT,
        is_active=True,
        is_locked=False,
        has_all_routers_access=True,
        allowed_cidr_list=["198.51.100.10/32"],
    )

    class _ExecRes:
        def __init__(self, obj: Any) -> None:
            self._obj = obj

        def scalar_one_or_none(self) -> Any:
            return self._obj

        def scalars(self) -> "_ExecRes":
            return self

        def all(self) -> list[Any]:
            return [self._obj] if self._obj is not None else []

    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.execute = AsyncMock(side_effect=[_ExecRes(sa_user), _ExecRes(tenant)])
    req = MagicMock()
    req.client.host = "127.0.0.1"
    req.headers.get.return_value = "UnitTest"
    admin_claims = {
        "tid": str(tid),
        "sub": str(admin_uid),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "admin_mcp",
    }

    with (
        patch("src.api.v1.vault._verify_admin_totp", AsyncMock()),
        patch("src.api.v1.users.set_tenant_context", AsyncMock()),
        patch("src.api.v1.users.write_audit_log", make_asserting_audit_mock()) as mock_mcp_audit,
    ):
        tok_resp = await api_users.generate_user_mcp_token(
            user_id=uid,
            body=GenerateMcpTokenRequest(expiry_days=90, totp_code="123456"),
            request=req,
            claims=admin_claims,
            db=db,
        )
        mock_mcp_audit.assert_awaited_once()
        assert mock_mcp_audit.await_args is not None
        assert mock_mcp_audit.await_args.kwargs["actor_username"] == "admin_mcp"

    sid_api = tok_resp.session_id
    sess_api = await fake_redis.hgetall(f"rg:{tid}:sess:{sid_api}")
    assert sess_api["idle_timeout_seconds"] == "0"
    assert sess_api["is_service_account"] == "true"

    # CLI generar_token_mcp.generate_mcp_token también almacena idle_timeout_seconds = "0"
    with patch("scripts.generar_token_mcp.get_redis_client", return_value=fake_redis):
        cli_db = AsyncMock()
        cli_db.execute = AsyncMock(side_effect=[_ExecRes(sa_user), _ExecRes(tenant)])
        cli_tok, _tslug, _rol, sid_cli = await generar_token_mcp.generate_mcp_token(
            cli_db, "hermes_mcp", "isp-mcp", expiry_days=90
        )
    assert len(cli_tok) > 20
    sess_cli = await fake_redis.hgetall(f"rg:{tid}:sess:{sid_cli}")
    assert sess_cli["idle_timeout_seconds"] == "0"

    # Simular inactividad de 960s (16 min) y 28860s (8h 1m) -> sesión sigue viva y válida en /api/v1/mcp
    for idle_seconds in (960, 28860):
        old_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(time.time()) - idle_seconds))
        await fake_redis.hset(f"rg:{tid}:sess:{sid_api}", mapping={"last_activity_at": old_iso})
        ok, err = await validate_and_touch_session_activity(str(tid), sid_api, "SERVICE_ACCOUNT")
        assert ok is True
        assert err is None
        assert await fake_redis.exists(f"rg:{tid}:sess:{sid_api}") == 1

        mcp_req = MagicMock()
        mcp_req.cookies = {}
        mcp_req.headers = {"Authorization": f"Bearer {tok_resp.token}"}
        mcp_req.url.path = "/api/v1/mcp"
        claims_out = await get_current_user_claims(mcp_req)
        assert claims_out["sid"] == sid_api

    # Simular score > 8h (28860s) en active_sessions -> purge_expired_active_sessions NO evicta MCP vivo,
    # pero SÍ purga una sesión muerta antigua y list_active_sessions sigue mostrando la sesión MCP.
    stale_score = float(int(time.time()) - 28860)
    await fake_redis.zadd(f"rg:{tid}:active_sessions", {sid_api: stale_score, "dead-human-sid": 100.0})
    purged = await purge_expired_active_sessions(str(tid))
    assert purged == 1
    active_members = await fake_redis.zrange(f"rg:{tid}:active_sessions", 0, -1)
    assert sid_api in active_members
    assert "dead-human-sid" not in active_members

    active_resp = await api_sessions.list_active_sessions(claims=admin_claims)
    active_sids = {item.session_id for item in active_resp.items}
    assert sid_api in active_sids

    # Legacy SERVICE_ACCOUNT sin idle_timeout_seconds explícito también está exento de eviction
    legacy_sid = "sess-mcp-legacy"
    await fake_redis.hset(
        f"rg:{tid}:sess:{legacy_sid}",
        mapping={
            "session_id": legacy_sid,
            "user_id": str(uid),
            "role": "SERVICE_ACCOUNT",
            "is_service_account": "true",
            "last_activity_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(time.time()) - 1800)),
        },
    )
    ok_leg, err_leg = await validate_and_touch_session_activity(str(tid), legacy_sid, "SERVICE_ACCOUNT")
    assert ok_leg is True and err_leg is None

    # Fallbacks de _should_evict_active_session / purge_expired_active_sessions con mocks sin hgetall/zrangebyscore
    min_redis_exists = MagicMock(spec=["exists"])
    min_redis_exists.exists = AsyncMock(return_value=1)
    assert await _should_evict_active_session(min_redis_exists, str(tid), "x") is False
    min_redis_empty = MagicMock(spec=[])
    assert await _should_evict_active_session(min_redis_empty, str(tid), "x") is True
    fallback_redis = MagicMock(spec=["zremrangebyscore"])
    fallback_redis.zremrangebyscore = AsyncMock(return_value=2)
    with patch("src.redis_layer.sessions.get_redis_client", return_value=fallback_redis):
        assert await purge_expired_active_sessions(str(tid)) == 2

    # Kill-Switch inmediato -> devuelve 401
    killed = await kill_session(str(tid), sid_api, killed_by="admin_mcp", reason="Revocación MCP")
    assert killed is True
    mcp_req_killed = MagicMock()
    mcp_req_killed.cookies = {}
    mcp_req_killed.headers = {"Authorization": f"Bearer {tok_resp.token}"}
    mcp_req_killed.url.path = "/api/v1/mcp"
    with pytest.raises(HTTPException) as exc_401:
        await get_current_user_claims(mcp_req_killed)
    assert exc_401.value.status_code == 401


# ============================================================================
# G2: WebFig Layer 2 Paths Prohibidos, Maker-Checker y Tenant.auto_safemode_enforced
# ============================================================================


@pytest.mark.asyncio
async def test_webfig_l2_forbidden_paths_maker_checker_and_auto_safemode(
    fake_redis: FakeAsyncRedis,
) -> None:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    l3_claims = {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.SUPPORT_L3.value,
        "preferred_username": "noc_l3",
    }
    perm = UserRouterPermission(
        tenant_id=tid,
        user_id=uid,
        router_id=rid,
        can_read=True,
        can_write_layer2=True,
        can_execute_l2_rpc=True,
        can_bulk_edit_l2=True,
        can_reboot=False,
    )
    router_obj = Router(id=rid, tenant_id=tid, display_name="R-L2-Guard")
    client = AsyncMock()
    client.get = AsyncMock(return_value={".id": "*1", "chain": "input"})
    client.put = AsyncMock(return_value={".id": "*9"})
    client.patch = AsyncMock(return_value={".id": "*1"})
    client.post = AsyncMock(return_value={"ret": "ok"})
    client.delete = AsyncMock(return_value={})
    client.close = AsyncMock()

    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    no_dup_res = MagicMock()
    no_dup_res.scalars.return_value.all.return_value = []
    db.execute = AsyncMock(return_value=no_dup_res)
    req = MagicMock()
    req.client.host = "127.0.0.1"

    # 1. Rutas críticas prohibidas en Capa 2 deben fallar con 403 antes de tocar el router
    for bad_path in ("system/reboot", "system/shutdown", "system/backup/load", "import", "system/script"):
        with pytest.raises(HTTPException) as exc_cmd_403:
            await api_l2.execute_command(
                rid, bad_path, DynamicLayer2CommandRequest(action="", enable_safemode=False), req, l3_claims, db
            )
        assert exc_cmd_403.value.status_code == 403

        with pytest.raises(HTTPException) as exc_create_403:
            await api_l2.create_resource(
                rid,
                bad_path,
                DynamicLayer2WriteRequest(attributes={"name": "x"}, enable_safemode=False),
                req,
                None,
                l3_claims,
                db,
            )
        assert exc_create_403.value.status_code == 403

    with pytest.raises(HTTPException) as exc_split_reboot:
        await api_l2.execute_command(
            rid, "system", DynamicLayer2CommandRequest(action="reboot", enable_safemode=False), req, l3_claims, db
        )
    assert exc_split_reboot.value.status_code == 403

    # 2. Overrides dinámicos MAKER_CHECKER interceptan con 202 en create/update/singleton/delete/bulk/command
    await fake_redis.hset(f"rg:{tid}:features", "enforce_maker_checker", "1")
    await fake_redis.set(
        f"rg:{tid}:rbac:SUPPORT_L3",
        json.dumps(
            {
                "WEBFIG_L2_UNIVERSAL": "MAKER_CHECKER",
                "WEBFIG_L2_BULK_OPS": "MAKER_CHECKER",
                "WEBFIG_L2_RPC_COMMANDS": "MAKER_CHECKER",
                "CRITICAL_NETWORK_ACTIONS": "MAKER_CHECKER",
            }
        ),
    )

    with (
        patch("src.api.v1.webfig_layer2._get_user_perm", AsyncMock(return_value=perm)),
        patch("src.api.v1.webfig_layer2.get_router_and_client", AsyncMock(return_value=(router_obj, client))),
        patch("src.api.v1.webfig_common.publish_maker_checker_event", AsyncMock()),
    ):
        res_create = await api_l2.create_resource(
            rid,
            "mpls/interface",
            DynamicLayer2WriteRequest(attributes={"interface": "ether2"}, enable_safemode=False),
            req,
            claims=l3_claims,
            db=db,
        )
        assert isinstance(res_create, JSONResponse) and res_create.status_code == 202

        res_update = await api_l2.update_resource(
            rid,
            "mpls/interface",
            "*1",
            DynamicLayer2WriteRequest(attributes={"mpls-mtu": "1526"}, enable_safemode=False),
            req,
            claims=l3_claims,
            db=db,
        )
        assert isinstance(res_update, JSONResponse) and res_update.status_code == 202

        res_update_singleton = await api_l2.update_resource(
            rid,
            "system",
            "identity",
            DynamicLayer2WriteRequest(attributes={"name": "Intercepted-ID"}, enable_safemode=False),
            req,
            claims=l3_claims,
            db=db,
        )
        assert isinstance(res_update_singleton, JSONResponse) and res_update_singleton.status_code == 202

        res_singleton = await api_l2.update_singleton_resource(
            rid,
            "system/ntp/client",
            DynamicLayer2WriteRequest(attributes={"enabled": "true"}, enable_safemode=False),
            req,
            claims=l3_claims,
            db=db,
        )
        assert isinstance(res_singleton, JSONResponse) and res_singleton.status_code == 202

        res_delete = await api_l2.delete_resource(rid, "mpls/interface", "*1", req, claims=l3_claims, db=db)
        assert isinstance(res_delete, JSONResponse) and res_delete.status_code == 202

        res_bulk = await api_l2.execute_bulk_operation(
            rid,
            "ip/firewall/filter",
            DynamicLayer2BulkRequest(action="disable", item_ids=["*1"], enable_safemode=False),
            req,
            claims=l3_claims,
            db=db,
        )
        assert isinstance(res_bulk, JSONResponse) and res_bulk.status_code == 202

        # execute_command con descriptor.requires_maker_checker=False (make-static en ip/arp) también debe interceptarse
        res_cmd = await api_l2.execute_command(
            rid,
            "ip/arp",
            DynamicLayer2CommandRequest(action="make-static", item_id="*1", enable_safemode=False),
            req,
            claims=l3_claims,
            db=db,
        )
        assert isinstance(res_cmd, JSONResponse) and res_cmd.status_code == 202

        # También CRITICAL_NETWORK_ACTIONS=MAKER_CHECKER con WEBFIG_L2_UNIVERSAL=ALLOW intercepta /ip/firewall/filter input
        await fake_redis.set(
            f"rg:{tid}:rbac:SUPPORT_L3",
            json.dumps({"WEBFIG_L2_UNIVERSAL": "ALLOW", "CRITICAL_NETWORK_ACTIONS": "MAKER_CHECKER"}),
        )
        res_crit_fw = await api_l2.create_resource(
            rid,
            "ip/firewall/filter",
            DynamicLayer2WriteRequest(attributes={"chain": "input", "action": "drop"}, enable_safemode=False),
            req,
            claims=l3_claims,
            db=db,
        )
        assert isinstance(res_crit_fw, JSONResponse) and res_crit_fw.status_code == 202

        # intercept_maker_checker_if_needed clasifica reboot/script bajo acción WEBFIG_L2_*
        l2_claims_role = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPPORT_L2.value}
        for crit_path in ("/system/reboot", "/system/script/run"):
            res_crit_l2 = await webfig_common.intercept_maker_checker_if_needed(
                db=db,
                claims=l2_claims_role,
                router_id=rid,
                summary=f"Crit {crit_path}",
                ros_rest_method="POST",
                ros_rest_path=crit_path,
                request_payload={},
                action_key="WEBFIG_L2_RPC_COMMANDS",
            )
            assert isinstance(res_crit_l2, JSONResponse) and res_crit_l2.status_code == 202

    client.put.assert_not_awaited()
    client.patch.assert_not_awaited()
    client.post.assert_not_awaited()
    client.delete.assert_not_awaited()

    # 3. Tenant.auto_safemode_enforced=True fuerza execute_safe_mutation aunque enable_safemode=False
    await fake_redis.delete(f"rg:{tid}:rbac:SUPPORT_L3")
    await fake_redis.hset(f"rg:{tid}:features", "auto_safemode_enforced", "1")
    safe_calls: list[str] = []

    async def _track_safe(_c: Any, menu: str, _act: str, coro_fn: Any, **_kw: Any) -> Any:
        safe_calls.append(menu)
        return await coro_fn()

    with (
        patch("src.api.v1.webfig_layer2._get_user_perm", AsyncMock(return_value=perm)),
        patch("src.api.v1.webfig_layer2.get_router_and_client", AsyncMock(return_value=(router_obj, client))),
        patch("src.api.v1.webfig_layer2.execute_safe_mutation", AsyncMock(side_effect=_track_safe)),
        patch("src.api.v1.webfig_layer2.invalidate_webfig_cache", AsyncMock()),
        patch("src.api.v1.webfig_layer2.write_audit_log", make_asserting_audit_mock()) as mock_l2_audit,
    ):
        await api_l2.create_resource(
            rid,
            "mpls/interface",
            DynamicLayer2WriteRequest(attributes={"interface": "ether3"}, enable_safemode=False),
            req,
            claims=l3_claims,
            db=db,
        )
        await api_l2.update_resource(
            rid,
            "mpls/interface",
            "*1",
            DynamicLayer2WriteRequest(attributes={"mpls-mtu": "1526"}, enable_safemode=False),
            req,
            claims=l3_claims,
            db=db,
        )
        await api_l2.update_singleton_resource(
            rid,
            "system/ntp/client",
            DynamicLayer2WriteRequest(attributes={"enabled": "true"}, enable_safemode=False),
            req,
            claims=l3_claims,
            db=db,
        )
        bulk_sm_res = await api_l2.execute_bulk_operation(
            rid,
            "mpls/interface",
            DynamicLayer2BulkRequest(action="enable", item_ids=["*1"], enable_safemode=False),
            req,
            claims=l3_claims,
            db=db,
        )
        assert bulk_sm_res.safemode_applied is True
        await api_l2.execute_command(
            rid,
            "ip/arp",
            DynamicLayer2CommandRequest(action="make-static", item_id="*1", enable_safemode=False),
            req,
            claims=l3_claims,
            db=db,
        )
        assert mock_l2_audit.await_count == 5
        assert mock_l2_audit.await_args is not None
        assert mock_l2_audit.await_args.kwargs["actor_username"] == "noc_l3"
        assert mock_l2_audit.await_args.kwargs["router_display_name"] == "R-L2-Guard"
    assert safe_calls == [
        "mpls/interface",
        "mpls/interface",
        "system/ntp/client",
        "mpls/interface",
        "ip/arp/make-static",
    ]


# ============================================================================
# G3: Normalización IPv4/IPv6/CIDR/Port en traffic_flow.mitigate_traffic_anomaly
# ============================================================================


@pytest.mark.asyncio
async def test_mitigate_traffic_anomaly_normalizes_ipv4_ipv6_cidr_and_ports() -> None:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPPORT_L3.value, "preferred_username": "noc_l3"}
    router_obj = Router(id=rid, tenant_id=tid, display_name="Core-Mitig")
    db = AsyncMock()
    db.commit = AsyncMock()
    req = MagicMock()
    req.client.host = "127.0.0.1"

    async def _run_safe(*, coro_fn: Any, **_kw: Any) -> Any:
        return await coro_fn()

    cases: list[tuple[str, str, str, str, str]] = [
        ("2001:db8::1", "blackhole", "/ipv6/route", "dst-address", "2001:db8::1/128"),
        ("198.51.100.0/24", "blackhole", "/ip/route", "dst-address", "198.51.100.0/24"),
        ("2001:db8::1/64", "blackhole", "/ipv6/route", "dst-address", "2001:db8::/64"),
        ("[2001:db8::1]:443", "fast_drop", "/ipv6/firewall/address-list", "address", "2001:db8::1"),
        ("198.51.100.5:8080", "blackhole", "/ip/route", "dst-address", "198.51.100.5/32"),
    ]
    for target, action, expected_ep, field_key, expected_val in cases:
        client = AsyncMock()
        client.put = AsyncMock(return_value={".id": "*1"})
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        with (
            patch("src.api.v1.traffic_flow.get_router_and_client", AsyncMock(return_value=(router_obj, client))),
            patch("src.api.v1.traffic_flow.execute_safe_mutation", AsyncMock(side_effect=_run_safe)),
            patch("src.api.v1.traffic_flow.write_audit_log", make_asserting_audit_mock()) as mock_mitig_audit,
        ):
            res = await api_traffic.mitigate_traffic_anomaly(
                payload=TrafficMitigationRequest(router_id=rid, target_ip=target, action=action),  # type: ignore[arg-type]
                request=req,
                claims=claims,
                db=db,
            )
            assert res.status == "MITIGATED"
            mock_mitig_audit.assert_awaited_once()
            assert mock_mitig_audit.await_args is not None
            assert mock_mitig_audit.await_args.kwargs["actor_username"] == "noc_l3"
            assert mock_mitig_audit.await_args.kwargs["router_display_name"] == "Core-Mitig"
        client.put.assert_awaited_once()
        called_ep = client.put.call_args.args[0]
        called_json = client.put.call_args.kwargs["json_data"]
        assert called_ep == expected_ep
        assert called_json[field_key] == expected_val

    with pytest.raises(HTTPException) as exc_reserved_cidr:
        await api_traffic.mitigate_traffic_anomaly(
            payload=TrafficMitigationRequest(router_id=rid, target_ip="127.0.0.0/8", action="blackhole"),
            request=req,
            claims=claims,
            db=db,
        )
    assert exc_reserved_cidr.value.status_code == 422


# ============================================================================
# G4: Redacción de Secretos Diagnósticos (api_password, TOTP, Cookies)
# ============================================================================


def test_redact_sensitive_diagnostic_text_masks_api_password_totp_and_cookies() -> None:
    raw = (
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abc.def | "  # qa-secret-fixture-ok
        '"api_password": "vault-api-pass-val", "new_password": "new-pass-val", '  # qa-secret-fixture-ok
        '"current_password": "cur-pass-val", "totp_code": "654321", "totp_secret": "JBSWY3DPEHPK3PXP" | '  # qa-secret-fixture-ok
        "Cookie: rg_at=secretjwt1; rg_rt=secretjwt2 | "  # qa-secret-fixture-ok
        "Set-Cookie: __Host-rg_at=secretcookieval; Path=/; HttpOnly | "  # qa-secret-fixture-ok
        "rg_at=standalone_at; rg_rt=standalone_rt; api_password=inline_apipass"  # qa-secret-fixture-ok
    )
    sanitized, count = redact_sensitive_diagnostic_text(raw)
    assert count >= 9
    for secret_val in (
        "eyJhbGciOiJIUzI1NiJ9.abc.def",
        "vault-api-pass-val",
        "new-pass-val",
        "cur-pass-val",
        "654321",
        "JBSWY3DPEHPK3PXP",
        "secretjwt1",
        "secretjwt2",
        "secretcookieval",
        "standalone_at",
        "standalone_rt",
        "inline_apipass",
    ):
        assert secret_val not in sanitized
    assert "[REDACTED]" in sanitized


# ============================================================================
# G5: Ejecución Diferida Maker-Checker de Mutaciones MCP de Abonados
# ============================================================================


@pytest.mark.asyncio
async def test_approvals_deferred_mcp_subscriber_mutations_succeed_under_maker_checker_override() -> None:
    tid = uuid.uuid4()
    maker_id = uuid.uuid4()
    rid = uuid.uuid4()
    sub_id = uuid.uuid4()
    prof_id = uuid.uuid4()

    router_obj = Router(id=rid, tenant_id=tid, display_name="OLT-Core-G5")
    profile_obj = BandwidthProfile(
        id=prof_id,
        tenant_id=tid,
        name="Plan-300M",
        rate_up_kbps=300000,
        rate_down_kbps=300000,
        burst_up_kbps=350000,
        burst_down_kbps=350000,
        burst_threshold_up_kbps=250000,
        burst_threshold_down_kbps=250000,
        burst_time_seconds=8,
        priority=4,
    )

    tool_cases: list[tuple[str, CustomerServiceStatusEnum, str, str, CriticalActionTypeEnum, dict[str, Any], str]] = [
        (
            "rosgrid_isolate_subscriber",
            CustomerServiceStatusEnum.ACTIVE,
            "POST",
            "/ip/firewall/address-list",
            CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
            {"mcp_tool": "rosgrid_isolate_subscriber", "subscriber_device_id": str(sub_id)},
            "NETWORK_SERVICE_ISOLATED",
        ),
        (
            "rosgrid_restore_subscriber",
            CustomerServiceStatusEnum.SUSPENDED,
            "DELETE",
            "/ip/firewall/address-list",
            CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
            {"mcp_tool": "rosgrid_restore_subscriber", "subscriber_device_id": str(sub_id)},
            "NETWORK_SERVICE_RESTORED",
        ),
        (
            "rosgrid_change_rate_limit",
            CustomerServiceStatusEnum.ACTIVE,
            "PATCH",
            "/queue/simple",
            CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            {
                "mcp_tool": "rosgrid_change_rate_limit",
                "subscriber_device_id": str(sub_id),
                "bandwidth_profile_id": str(prof_id),
            },
            "NETWORK_SERVICE_RATE_LIMIT_CHANGED",
        ),
    ]

    for checker_role in (
        SystemRoleEnum.SUPPORT_L3,
        SystemRoleEnum.SUPERVISOR,
        SystemRoleEnum.TENANT_ADMIN,
    ):
        fake_redis = FakeAsyncRedis()
        await fake_redis.hset(f"rg:{tid}:features", mapping={"enforce_maker_checker": "1"})
        await fake_redis.set(
            f"rg:{tid}:rbac:{checker_role.value}",
            json.dumps({"SUBSCRIBERS_QOS_PROVISIONING": "MAKER_CHECKER"}),
        )

        for tool_name, init_status, req_method, req_path, req_action_type, req_payload, expected_ns_audit in tool_cases:
            checker_id = uuid.uuid4()
            approval_id = uuid.uuid4()
            device = SubscriberDevice(
                id=sub_id,
                tenant_id=tid,
                router_id=rid,
                endpoint_identifier="CPE-G5-01",
                device_serial="SN-G5-01",
                assigned_ipv4="100.64.5.10",
                status=init_status,
                bandwidth_profile=profile_obj,
                bandwidth_profile_id=prof_id,
            )
            approval = ApprovalRequest(
                id=approval_id,
                tenant_id=tid,
                router_id=rid,
                action_type=req_action_type,
                status=ApprovalStatusEnum.PENDING,
                summary=f"MCP {tool_name}",
                requester_justification="G5 regression check",
                ros_rest_method=req_method,
                ros_rest_path=req_path,
                request_payload=dict(req_payload),
                requested_by=maker_id,
                expires_at=datetime.now(UTC) + timedelta(hours=1),
                created_at=datetime.now(UTC),
            )
            sign_approval_dispatch(approval, dispatch_kind="mcp_tool", dispatch_op=tool_name)

            added_objs: list[Any] = []
            db = AsyncMock()
            db.add = MagicMock(side_effect=added_objs.append)
            db.get = AsyncMock(return_value=approval)
            db.commit = AsyncMock()
            db.refresh = AsyncMock()

            exec_results: list[Any] = []
            for item in (device, profile_obj) if tool_name == "rosgrid_change_rate_limit" else (device,):
                res_m = MagicMock()
                res_m.scalar_one_or_none.return_value = item
                exec_results.append(res_m)
            db.execute = AsyncMock(side_effect=exec_results)

            mock_client = AsyncMock()
            mock_client.get = AsyncMock(
                return_value=[{".id": "*1"}] if tool_name != "rosgrid_isolate_subscriber" else []
            )
            mock_client.put = AsyncMock(return_value={".id": "*2"})
            mock_client.patch = AsyncMock(return_value={".id": "*1"})
            mock_client.delete = AsyncMock(return_value={})
            mock_client.close = AsyncMock()
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=None)

            async def _run_safe(*, coro_fn: Any, **_kw: Any) -> Any:
                return await coro_fn()

            claims = {
                "tid": str(tid),
                "sub": str(checker_id),
                "rol": checker_role.value,
                "preferred_username": f"chk_{checker_role.value.lower()}",
            }
            req = MagicMock()
            req.client.host = "10.0.0.5"

            with (
                patch("src.api.v1.approvals.get_router_and_client", AsyncMock(return_value=(router_obj, mock_client))),
                patch(
                    "src.api.v1.network_services.get_router_and_client",
                    AsyncMock(return_value=(router_obj, mock_client)),
                ),
                patch("src.api.v1.network_services.execute_safe_mutation", AsyncMock(side_effect=_run_safe)),
                patch("src.api.v1.network_services.publish_network_service_event", AsyncMock()),
                patch("src.api.v1.approvals.publish_maker_checker_event", AsyncMock()),
                patch("src.api.v1.approvals.get_redis_client", return_value=fake_redis),
                patch("src.api.deps.get_redis_client", return_value=fake_redis),
                patch("src.api.v1.network_services.write_audit_log", make_asserting_audit_mock()) as mock_ns_audit,
                patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_app_audit,
            ):
                resp = await api_approvals.approve_request(
                    approval_id=approval_id,
                    payload=ApproveRequestPayload(review_comment="G5 approved"),
                    request=req,
                    claims=claims,
                    db=db,
                )

            assert resp.status == ApprovalStatusEnum.APPROVED_AND_EXECUTED.value
            assert not any(isinstance(o, ApprovalRequest) for o in added_objs)
            assert db.commit.await_count == 1
            mock_ns_audit.assert_awaited_once()
            assert mock_ns_audit.await_args is not None
            assert mock_ns_audit.await_args.kwargs["event_action"] == expected_ns_audit
            mock_app_audit.assert_awaited_once()
            assert mock_app_audit.await_args is not None
            assert mock_app_audit.await_args.kwargs["event_action"] == "MAKER_CHECKER_APPROVED_AND_EXECUTED"


def test_network_services_routes_do_not_expose_bypass_maker_checker_in_openapi() -> None:
    schema = app.openapi()
    for suffix in ("isolate", "restore", "change-rate-limit"):
        op = schema["paths"][f"/api/v1/network-services/{{service_id}}/{suffix}"]["post"]
        param_names = {p["name"] for p in op.get("parameters", [])}
        assert "bypass_maker_checker" not in param_names
        assert "commit_changes" not in param_names
    assert api_network_services.isolate_network_service is not None


# ============================================================================
# G6: Protección AES-GCM en Reposo y Redacción de Secretos PPP / Maker-Checker
# ============================================================================


@pytest.mark.asyncio
async def test_webfig_ppp_maker_checker_encrypts_secret_at_rest_scrubs_responses_and_executes_genuinely() -> None:
    tid = uuid.uuid4()
    maker_id = uuid.uuid4()
    checker_id = uuid.uuid4()
    rid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="BRAS-G6")

    fake_redis = FakeAsyncRedis()
    await fake_redis.hset(f"rg:{tid}:features", mapping={"enforce_maker_checker": "1"})
    await fake_redis.set(
        f"rg:{tid}:rbac:{SystemRoleEnum.SUPPORT_L2.value}",
        json.dumps({"CONFIG_STANDARD_L1": "MAKER_CHECKER", "CRITICAL_NETWORK_ACTIONS": "MAKER_CHECKER"}),
    )

    maker_claims = {
        "tid": str(tid),
        "sub": str(maker_id),
        "rol": SystemRoleEnum.SUPPORT_L2.value,
        "preferred_username": "l2_maker",
    }
    checker_claims = {
        "tid": str(tid),
        "sub": str(checker_id),
        "rol": SystemRoleEnum.SUPPORT_L3.value,
        "preferred_username": "l3_checker",
    }

    secret_pw_create = "SuperSecretPppPassword!99"  # qa-secret-fixture-ok
    secret_pw_update = "UpdatedSecretPppPassword!88"  # qa-secret-fixture-ok
    sys_pw = "SystemUserSecret!77"  # qa-secret-fixture-ok

    stored_approvals: list[ApprovalRequest] = []
    mock_client = AsyncMock()
    mock_client.put = AsyncMock(return_value={".id": "*91", "password": secret_pw_create})
    mock_client.patch = AsyncMock(return_value={".id": "*1", "password": secret_pw_update})
    mock_client.close = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    def _make_intercept_db() -> AsyncMock:
        db_m = AsyncMock()
        perm_res = MagicMock()
        perm_res.scalar_one_or_none.return_value = None
        dup_res = MagicMock()
        dup_scalars = MagicMock()
        dup_scalars.all.return_value = []
        dup_res.scalars.return_value = dup_scalars
        db_m.execute = AsyncMock(side_effect=[perm_res, dup_res])
        db_m.add = MagicMock(side_effect=lambda obj: stored_approvals.append(obj))
        db_m.commit = AsyncMock()
        return db_m

    with (
        patch("src.api.v1.webfig_ppp.get_router_and_client", AsyncMock(return_value=(router_obj, mock_client))),
        patch(
            "src.api.v1.webfig_system_tools.get_router_and_client", AsyncMock(return_value=(router_obj, mock_client))
        ),
        patch("src.api.v1.webfig_common.publish_maker_checker_event", AsyncMock()),
        patch("src.api.deps.get_redis_client", return_value=fake_redis),
    ):
        res_create = await api_ppp.create_secret(
            router_id=rid,
            payload=PppSecretCreateRequest(name="cli_g6", password=secret_pw_create, service="pppoe"),
            claims=maker_claims,
            db=_make_intercept_db(),
        )
        res_update = await api_ppp.update_secret(
            router_id=rid,
            item_id="*1",
            payload=PppSecretUpdateRequest(password=secret_pw_update),
            claims=maker_claims,
            db=_make_intercept_db(),
        )
        res_sys = await api_systools.create_system_user(
            router_id=rid,
            payload=SystemUserCreateRequest(name="ops_g6", password=sys_pw, group="read"),
            claims=maker_claims,
            db=_make_intercept_db(),
        )

    assert isinstance(res_create, JSONResponse) and res_create.status_code == 202
    assert isinstance(res_update, JSONResponse) and res_update.status_code == 202
    assert isinstance(res_sys, JSONResponse) and res_sys.status_code == 202
    assert len(stored_approvals) == 3

    for app_row, raw_secret in zip(stored_approvals, (secret_pw_create, secret_pw_update, sys_pw), strict=True):
        assert app_row.request_payload["password"] == "[REDACTED]"
        assert raw_secret not in json.dumps(app_row.request_payload)
        assert "__encrypted_fields__" in app_row.request_payload

    # Verificar que list_approvals y reject_request nunca expongan cleartext ni __encrypted_fields__
    list_db = MagicMock()
    count_res = MagicMock()
    count_res.scalar.return_value = len(stored_approvals)
    rows_res = MagicMock()
    rows_scalars = MagicMock()
    rows_scalars.all.return_value = stored_approvals
    rows_res.scalars.return_value = rows_scalars
    list_db.execute = AsyncMock(side_effect=[count_res, rows_res])
    list_db.get = AsyncMock(return_value=None)

    listed = await api_approvals.list_approvals(
        status_filter=None, limit=50, offset=0, claims=checker_claims, db=list_db
    )
    assert listed.total == 3
    for item in listed.items:
        assert item.request_payload["password"] == "[REDACTED]"
        assert "__encrypted_fields__" not in item.request_payload
        serialized = json.dumps(item.model_dump(mode="json"))
        for raw_secret in (secret_pw_create, secret_pw_update, sys_pw):
            assert raw_secret not in serialized

    # Rechazar solicitud #3 y verificar respuesta limpia
    rej_db = AsyncMock()
    rej_db.get = AsyncMock(return_value=stored_approvals[2])
    rej_req = MagicMock()
    rej_req.client.host = "127.0.0.1"
    with (
        patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_rej_audit,
        patch("src.api.v1.approvals.publish_maker_checker_event", AsyncMock()),
    ):
        rej_resp = await api_approvals.reject_request(
            approval_id=stored_approvals[2].id,
            payload=RejectRequestPayload(review_comment="Rechazo prueba G6"),
            request=rej_req,
            claims=checker_claims,
            db=rej_db,
        )
    mock_rej_audit.assert_awaited_once()
    assert rej_resp.request_payload["password"] == "[REDACTED]"
    assert "__encrypted_fields__" not in rej_resp.request_payload
    assert sys_pw not in json.dumps(rej_resp.model_dump(mode="json"))

    # Aprobar solicitudes PPP (#0 PUT y #1 PATCH) -> debe descifrar en memoria hacia RouterOS sin filtrar secreto en respuesta/auditoría
    async def _run_deferred_safe(*, coro_fn: Any, **_kw: Any) -> Any:
        return await coro_fn()

    for idx, expected_method, expected_pw in (
        (0, "put", secret_pw_create),
        (1, "patch", secret_pw_update),
    ):
        app_row = stored_approvals[idx]
        app_db = AsyncMock()
        app_db.get = AsyncMock(return_value=app_row)
        exec_client = AsyncMock()
        exec_client.put = AsyncMock(return_value={".id": "*91", "password": expected_pw})
        exec_client.patch = AsyncMock(return_value={".id": "*1", "password": expected_pw})
        exec_client.close = AsyncMock()
        with (
            patch("src.api.v1.approvals.get_router_and_client", AsyncMock(return_value=(router_obj, exec_client))),
            patch("src.api.v1.approvals.execute_safe_mutation", AsyncMock(side_effect=_run_deferred_safe)),
            patch("src.api.v1.approvals.invalidate_webfig_cache", AsyncMock()),
            patch("src.api.v1.approvals.publish_maker_checker_event", AsyncMock()),
            patch("src.api.v1.approvals.get_redis_client", return_value=fake_redis),
            patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_app_audit,
        ):
            app_resp = await api_approvals.approve_request(
                approval_id=app_row.id,
                payload=ApproveRequestPayload(review_comment="Aprobado G6"),
                request=rej_req,
                claims=checker_claims,
                db=app_db,
            )

        assert app_resp.status == ApprovalStatusEnum.APPROVED_AND_EXECUTED.value
        assert app_resp.request_payload["password"] == "[REDACTED]"
        assert "__encrypted_fields__" not in app_resp.request_payload
        assert expected_pw not in json.dumps(app_resp.model_dump(mode="json"))
        mock_app_audit.assert_awaited_once()
        assert mock_app_audit.await_args is not None
        audit_after = mock_app_audit.await_args.kwargs["after_state"]
        assert audit_after["password"] == "[REDACTED]"
        assert "__encrypted_fields__" not in audit_after

        if expected_method == "put":
            exec_client.put.assert_awaited_once()
            sent_payload = exec_client.put.call_args.args[1]
        else:
            exec_client.patch.assert_awaited_once()
            sent_payload = exec_client.patch.call_args.args[1]
        assert sent_payload["password"] == expected_pw


@pytest.mark.asyncio
async def test_webfig_layer2_sensitive_attributes_encrypted_in_approval_request() -> None:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="WG-L2-G6")

    fake_redis = FakeAsyncRedis()
    await fake_redis.hset(f"rg:{tid}:features", mapping={"enforce_maker_checker": "1"})
    await fake_redis.set(
        f"rg:{tid}:rbac:{SystemRoleEnum.SUPPORT_L3.value}",
        json.dumps({"WEBFIG_L2_UNIVERSAL": "MAKER_CHECKER"}),
    )
    claims = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPPORT_L3.value, "all_r": True}
    psk = "WireGuardPreSharedSecret!42"  # qa-secret-fixture-ok

    added: list[ApprovalRequest] = []
    db = AsyncMock()
    perm_res = MagicMock()
    perm_res.scalar_one_or_none.return_value = None
    dup_res = MagicMock()
    dup_scalars = MagicMock()
    dup_scalars.all.return_value = []
    dup_res.scalars.return_value = dup_scalars
    db.execute = AsyncMock(side_effect=[perm_res, dup_res])
    db.add = MagicMock(side_effect=lambda obj: added.append(obj))
    db.commit = AsyncMock()

    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    with (
        patch("src.api.v1.webfig_layer2.get_router_and_client", AsyncMock(return_value=(router_obj, mock_client))),
        patch("src.api.v1.webfig_common.publish_maker_checker_event", AsyncMock()),
        patch("src.api.deps.get_redis_client", return_value=fake_redis),
    ):
        res = await api_l2.create_resource(
            router_id=rid,
            ros_path="interface/wireguard/peers",
            payload=DynamicLayer2WriteRequest(
                attributes={"interface": "wg0", "public-key": "abc=", "preshared-key": psk}
            ),
            request=MagicMock(),
            claims=claims,
            db=db,
        )

    assert isinstance(res, JSONResponse) and res.status_code == 202
    assert len(added) == 1
    assert added[0].request_payload["preshared-key"] == "[REDACTED]"
    assert psk not in json.dumps(added[0].request_payload)
    scrubbed = webfig_common.scrub_approval_payload(added[0].request_payload)
    assert scrubbed == {"interface": "wg0", "public-key": "abc=", "preshared-key": "[REDACTED]"}


# ============================================================================
# G7: Config Drift utiliza POST /export (export_router_rsc) en lugar de GET /export
# ============================================================================


@pytest.mark.asyncio
async def test_compliance_check_config_drift_uses_post_export_via_routeros_rest_mock() -> None:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.TENANT_ADMIN.value}
    router_obj = Router(
        id=rid,
        tenant_id=tid,
        display_name="CCR2004-Core-01",
        network_role=RouterNetworkRoleEnum.CORE,
        api_base_url="https://10.0.0.10:443",
    )

    mock_app = FastAPI()

    @mock_app.get("/rest/export")
    async def _bad_get_export() -> JSONResponse:
        return JSONResponse({"error": 400, "detail": "no such command or directory"}, status_code=400)

    @mock_app.get("/rest/file")
    async def _get_file() -> list[dict[str, Any]]:
        return []

    @mock_app.post("/rest/export")
    async def _post_export(_req: Request) -> dict[str, str]:
        return {"ret": "# nov/19/2026 RouterOS 7.16.1\n/system identity set name=CCR2004-Core-01\n"}

    client = MikrotikRestClient(
        host="198.51.100.10",
        port=8443,
        username="admin",
        password="pwd",  # qa-secret-fixture-ok
        use_ssl=False,
    )
    client._ssl_verified = True
    http_cli = httpx.AsyncClient(transport=httpx.ASGITransport(app=mock_app), base_url="http://198.51.100.10:8443/rest")
    client._client = http_cli
    client._pool_entry = _PooledTargetClient(
        loop=asyncio.get_running_loop(),
        client=http_cli,
        semaphore=asyncio.Semaphore(4),
    )

    tpl_diff = GoldenConfigTemplate(
        id=uuid.uuid4(),
        tenant_id=tid,
        name="Golden-Core-G7",
        network_role="CORE",
        baseline_rsc_content="/ip service set telnet disabled=yes",
        enforce_strict_firewall=True,
        enforce_ntp_dns=True,
    )
    tpl_match = GoldenConfigTemplate(
        id=uuid.uuid4(),
        tenant_id=tid,
        name="Golden-Core-Match",
        network_role="CORE",
        baseline_rsc_content="/system identity set name=CCR2004-Core-01",
        enforce_strict_firewall=True,
        enforce_ntp_dns=True,
    )

    db = MagicMock()
    r_res = MagicMock()
    r_res.scalar_one_or_none.return_value = router_obj
    t_diff_res = MagicMock()
    t_diff_res.scalar_one_or_none.return_value = tpl_diff
    t_match_res = MagicMock()
    t_match_res.scalar_one_or_none.return_value = tpl_match
    db.execute = AsyncMock(side_effect=[r_res, t_diff_res, r_res, t_match_res])

    with (
        patch("src.api.v1.compliance.get_router_and_client", AsyncMock(return_value=(router_obj, client))),
        patch("src.mikrotik.rsc_export.asyncio.sleep", AsyncMock()),
    ):
        drift_res = await api_compliance.check_config_drift(router_id=rid, db=db, claims=claims)
        assert drift_res.drift_detected is True
        assert "/system identity set name=CCR2004-Core-01" in drift_res.added_lines
        assert "/ip service set telnet disabled=yes" in drift_res.removed_lines

        # Recrear cliente para la segunda invocación porque finally cierra el anterior
        client2 = MikrotikRestClient(
            host="198.51.100.10",
            port=8443,
            username="admin",
            password="pwd",  # qa-secret-fixture-ok
            use_ssl=False,
        )
        client2._ssl_verified = True
        http_cli2 = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=mock_app), base_url="http://198.51.100.10:8443/rest"
        )
        client2._client = http_cli2
        client2._pool_entry = _PooledTargetClient(
            loop=asyncio.get_running_loop(),
            client=http_cli2,
            semaphore=asyncio.Semaphore(4),
        )
        with patch("src.api.v1.compliance.get_router_and_client", AsyncMock(return_value=(router_obj, client2))):
            match_res = await api_compliance.check_config_drift(router_id=rid, db=db, claims=claims)
        assert match_res.drift_detected is False
        assert match_res.total_drift_lines == 0


# ============================================================================
# G8 & G9 + List-of-Dicts Secrets + Reboot Body Hygiene
# ============================================================================


def _make_stateful_ros_mock_app() -> tuple[FastAPI, dict[str, Any]]:
    state: dict[str, Any] = {
        "requests": [],
        "ip/firewall/filter": [
            {".id": "*1", "chain": "input", "action": "accept", "disabled": "false", "comment": "init1"},
            {".id": "*2", "chain": "forward", "action": "accept", "disabled": "false", "comment": "init2"},
            {".id": "*3", "chain": "forward", "action": "drop", "disabled": "false", "comment": "keep3"},
        ],
        "interface/wifi/capsman": {"enabled": "no"},
        "interface/wifi/security": [],
        "interface/wifi/configuration": [],
        "interface/wifi/datapath": [],
        "interface/wifi/provisioning": [],
        "interface/wifi/radio": [{".id": "*R1", "name": "wifi1"}, {".id": "*R2", "name": "wifi2"}],
        "system/scheduler": [],
    }
    mock_app = FastAPI()

    @mock_app.api_route("/rest/{subpath:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def _catchall(subpath: str, request: Request) -> Any:
        clean = subpath.strip("/")
        body: dict[str, Any] = {}
        if request.method in ("POST", "PUT", "PATCH"):
            raw = await request.body()
            if raw:
                body = json.loads(raw)
        state["requests"].append((request.method, f"/{clean}", body))
        if clean == "system/identity" and request.method == "GET":
            return {"name": "MockRouter"}
        if clean == "system/reboot" and request.method == "POST":
            return {"status": "ok"}
        if clean == "system/script/run" and request.method == "POST":
            if not body.get(".id"):
                return JSONResponse({"error": 400, "detail": "missing .id"}, status_code=400)
            return {"ret": "ok"}
        if clean == "interface/wifi/capsman/set" and request.method == "POST":
            state["interface/wifi/capsman"].update(body)
            return state["interface/wifi/capsman"]
        if clean == "interface/wifi/capsman" and request.method == "GET":
            return state["interface/wifi/capsman"]
        if clean.startswith("interface/wifi/radio/") and clean.endswith("/provision"):
            return {"status": "provisioned"}
        if clean in state and isinstance(state[clean], list):
            rows: list[dict[str, Any]] = state[clean]
            if request.method == "GET":
                return rows
            if request.method in ("PUT", "POST"):
                new_item = {".id": f"*{len(rows) + 100}", **body}
                rows.append(new_item)
                return JSONResponse(new_item, status_code=201 if request.method == "PUT" else 200)
        if "/" in clean:
            table, item_id = clean.rsplit("/", 1)
            if table in state and isinstance(state[table], list):
                rows = state[table]
                if request.method == "GET":
                    for row in rows:
                        if row.get(".id") == item_id:
                            return row
                    return JSONResponse({"error": 404}, status_code=404)
                if request.method == "PATCH":
                    for row in rows:
                        if row.get(".id") == item_id:
                            row.update(body)
                            return row
                    return JSONResponse({"error": 404}, status_code=404)
                if request.method == "DELETE":
                    state[table] = [r for r in rows if r.get(".id") != item_id]
                    return JSONResponse({}, status_code=204)
        return JSONResponse({"error": 400, "detail": f"Unsupported {request.method} /{clean}"}, status_code=400)

    return mock_app, state


def _make_asgi_ros_client(mock_app: FastAPI) -> MikrotikRestClient:
    client = MikrotikRestClient(
        host="198.51.100.20",
        port=8443,
        username="admin",
        password="pwd",  # qa-secret-fixture-ok
        use_ssl=False,
    )
    client._ssl_verified = True
    http_cli = httpx.AsyncClient(transport=httpx.ASGITransport(app=mock_app), base_url="http://198.51.100.20:8443/rest")
    client._client = http_cli
    client._pool_entry = _PooledTargetClient(
        loop=asyncio.get_running_loop(),
        client=http_cli,
        semaphore=asyncio.Semaphore(4),
    )
    return client


@pytest.mark.asyncio
async def test_g8_webfig_l2_bulk_maker_checker_executes_per_item_id_without_corrupting_action() -> None:
    tid = uuid.uuid4()
    maker_id = uuid.uuid4()
    checker_id = uuid.uuid4()
    rid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="CCR-G8")

    fake_redis = FakeAsyncRedis()
    await fake_redis.hset(f"rg:{tid}:features", mapping={"enforce_maker_checker": "1", "auto_safemode_enforced": "1"})
    await fake_redis.set(
        f"rg:{tid}:rbac:{SystemRoleEnum.SUPPORT_L3.value}",
        json.dumps({"WEBFIG_L2_BULK_OPS": "MAKER_CHECKER", "CRITICAL_NETWORK_ACTIONS": "MAKER_CHECKER"}),
    )

    maker_claims = {
        "tid": str(tid),
        "sub": str(maker_id),
        "rol": SystemRoleEnum.SUPPORT_L3.value,
        "all_r": True,
        "preferred_username": "l3_maker",
    }
    checker_claims = {
        "tid": str(tid),
        "sub": str(checker_id),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "all_r": True,
        "preferred_username": "admin_checker",
    }
    perm = UserRouterPermission(
        tenant_id=tid, user_id=maker_id, router_id=rid, can_read=True, can_write_layer2=True, can_bulk_edit_l2=True
    )

    mock_app, ros_state = _make_stateful_ros_mock_app()
    stored: list[ApprovalRequest] = []

    bulk_cases = [
        DynamicLayer2BulkRequest(action="disable", item_ids=["*1", "*2"], enable_safemode=False),
        DynamicLayer2BulkRequest(action="enable", item_ids=["*1", "*2"], enable_safemode=False),
        DynamicLayer2BulkRequest(action="comment", item_ids=["*1", "*2"], comment="bulk-note", enable_safemode=False),
        DynamicLayer2BulkRequest(action="remove", item_ids=["*1", "*2"], enable_safemode=False),
    ]

    for req_payload in bulk_cases:
        cli_maker = _make_asgi_ros_client(mock_app)
        db_maker = AsyncMock()
        perm_res = MagicMock()
        perm_res.scalar_one_or_none.return_value = None
        dup_res = MagicMock()
        dup_res.scalars.return_value.all.return_value = []
        db_maker.execute = AsyncMock(side_effect=[perm_res, dup_res])
        db_maker.add = MagicMock(side_effect=lambda obj: stored.append(obj))
        db_maker.commit = AsyncMock()

        with (
            patch("src.api.v1.webfig_layer2._get_user_perm", AsyncMock(return_value=perm)),
            patch("src.api.v1.webfig_layer2.get_router_and_client", AsyncMock(return_value=(router_obj, cli_maker))),
            patch("src.api.v1.webfig_common.publish_maker_checker_event", AsyncMock()),
            patch("src.api.deps.get_redis_client", return_value=fake_redis),
        ):
            res_202 = await api_l2.execute_bulk_operation(
                router_id=rid,
                ros_path="ip/firewall/filter",
                payload=req_payload,
                request=MagicMock(),
                claims=maker_claims,
                db=db_maker,
            )
        assert isinstance(res_202, JSONResponse) and res_202.status_code == 202

    assert len(stored) == 4
    assert len(ros_state["ip/firewall/filter"]) == 3

    req_http = MagicMock()
    req_http.client.host = "127.0.0.1"

    for idx, expected_action in enumerate(("disable", "enable", "comment", "remove")):
        app_row = stored[idx]
        app_db = AsyncMock()
        app_db.get = AsyncMock(return_value=app_row)
        cli_exec = _make_asgi_ros_client(mock_app)
        with (
            patch("src.api.v1.approvals.get_router_and_client", AsyncMock(return_value=(router_obj, cli_exec))),
            patch("src.api.v1.approvals.invalidate_webfig_cache", AsyncMock()),
            patch("src.api.v1.approvals.publish_maker_checker_event", AsyncMock()),
            patch("src.api.v1.approvals.get_redis_client", return_value=fake_redis),
            patch("src.api.v1.webfig_layer2.is_auto_safemode_enforced", AsyncMock(return_value=False)),
            patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_g8_audit,
        ):
            resp = await api_approvals.approve_request(
                approval_id=app_row.id,
                payload=ApproveRequestPayload(review_comment=f"Approve {expected_action}"),
                request=req_http,
                claims=checker_claims,
                db=app_db,
            )
        assert resp.status == ApprovalStatusEnum.APPROVED_AND_EXECUTED.value
        mock_g8_audit.assert_awaited_once()
        assert mock_g8_audit.await_args is not None
        assert mock_g8_audit.await_args.kwargs["event_action"] == "MAKER_CHECKER_APPROVED_AND_EXECUTED"
        assert mock_g8_audit.await_args.kwargs["router_display_name"] == "CCR-G8"
        rows_now = ros_state["ip/firewall/filter"]
        if expected_action == "disable":
            assert all(
                r["disabled"] == "true" and r["action"] == "accept" and "item_ids" not in r for r in rows_now[:2]
            )
        elif expected_action == "enable":
            assert all(
                r["disabled"] == "false" and r["action"] == "accept" and "item_ids" not in r for r in rows_now[:2]
            )
        elif expected_action == "comment":
            assert all(
                r["comment"] == "bulk-note" and r["action"] == "accept" and "item_ids" not in r for r in rows_now[:2]
            )
        elif expected_action == "remove":
            assert [r[".id"] for r in rows_now] == ["*3"]


@pytest.mark.asyncio
async def test_g9_wifi_maker_checker_encrypts_passphrases_and_executes_canonical_routeros_payloads() -> None:
    tid = uuid.uuid4()
    maker_id = uuid.uuid4()
    checker_id = uuid.uuid4()
    rid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="CAPsMAN-G9")

    fake_redis = FakeAsyncRedis()
    await fake_redis.hset(f"rg:{tid}:features", mapping={"enforce_maker_checker": "1"})
    await fake_redis.set(
        f"rg:{tid}:rbac:{SystemRoleEnum.SUPPORT_L2.value}",
        json.dumps({"WIFI_CAPSMAN_PROVISIONING": "MAKER_CHECKER"}),
    )

    maker_claims = {
        "tid": str(tid),
        "sub": str(maker_id),
        "rol": SystemRoleEnum.SUPPORT_L2.value,
        "all_r": True,
        "preferred_username": "l2_wifi_maker",
    }
    checker_claims = {
        "tid": str(tid),
        "sub": str(checker_id),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "all_r": True,
        "preferred_username": "admin_wifi_checker",
    }

    sec_pass = "SuperWifiPassphrase!2026"  # qa-secret-fixture-ok
    corp_pass = "CorpQuickSetupPass!2026"  # qa-secret-fixture-ok
    guest_pass = "GuestQuickSetupPass!2026"  # qa-secret-fixture-ok

    mock_app, ros_state = _make_stateful_ros_mock_app()
    stored: list[ApprovalRequest] = []

    def _wifi_intercept_db() -> AsyncMock:
        db = AsyncMock()
        r_res = MagicMock()
        r_res.scalar_one_or_none.return_value = router_obj
        perm_res = MagicMock()
        perm_res.scalar_one_or_none.return_value = None
        dup_res = MagicMock()
        dup_res.scalars.return_value.all.return_value = []
        db.execute = AsyncMock(side_effect=[r_res, perm_res, dup_res])
        db.add = MagicMock(side_effect=lambda obj: stored.append(obj))
        db.commit = AsyncMock()
        return db

    with (
        patch(
            "src.api.v1.wifi.get_router_and_client",
            AsyncMock(side_effect=lambda *_a, **_k: (router_obj, _make_asgi_ros_client(mock_app))),
        ),
        patch("src.api.v1.webfig_common.publish_maker_checker_event", AsyncMock()),
        patch("src.api.deps.get_redis_client", return_value=fake_redis),
    ):
        r_toggle = await api_wifi.toggle_capsman_manager(
            rid,
            CapsmanToggleRequest(enabled=True, require_peer_certificate=True, auto_certificates=True),
            _wifi_intercept_db(),
            maker_claims,
        )
        r_sec = await api_wifi.create_security_profile(
            rid,
            WifiSecurityProfileCreate(
                name="corp-wpa3", passphrase=sec_pass, wps_disabled=True, ft_enabled=True, comment="WPA3-FT"
            ),
            _wifi_intercept_db(),
            maker_claims,
        )
        r_cfg = await api_wifi.create_capsman_configuration(
            rid,
            WifiConfigurationCreate(
                name="cfg-corp",
                ssid="Corp-WiFi",
                security_profile="corp-wpa3",
                vlan_id=100,
                client_isolation=True,
                hide_ssid=True,
            ),
            _wifi_intercept_db(),
            maker_claims,
        )
        r_upd = await api_wifi.update_capsman_configuration(
            rid,
            "*100",
            WifiConfigurationUpdate(
                ssid="Corp-WiFi-V2", security_profile="corp-wpa3", vlan_id=200, client_isolation=False, disabled=True
            ),
            _wifi_intercept_db(),
            maker_claims,
        )
        r_prov = await api_wifi.create_provisioning_rule(
            rid,
            WifiProvisioningRuleCreate(
                name="prov-corp",
                master_configuration="cfg-corp",
                slave_configurations=["cfg-guest"],
                supported_bands=["2ghz-ax", "5ghz-ax"],
            ),
            _wifi_intercept_db(),
            maker_claims,
        )
        r_reprov = await api_wifi.reprovision_capsman_fleet(rid, _wifi_intercept_db(), maker_claims)
        r_qs = await api_wifi.quick_setup_wifi(
            rid,
            WifiQuickSetupRequest(
                corporate_ssid="CorpQuick",
                corporate_passphrase=corp_pass,
                guest_ssid_enabled=True,
                guest_ssid="GuestQuick",
                guest_passphrase=guest_pass,
                guest_vlan_id=300,
                bridge_name="br-lan",
            ),
            _wifi_intercept_db(),
            maker_claims,
        )

    for res_202 in (r_toggle, r_sec, r_cfg, r_upd, r_prov, r_reprov, r_qs):
        assert isinstance(res_202, JSONResponse) and res_202.status_code == 202
    assert len(stored) == 7

    # Verificar cifrado en reposo y cero fugas de passphrases en ApprovalRequest y list_approvals
    sec_approval = stored[1]
    assert sec_approval.request_payload["passphrase"] == "[REDACTED]"
    assert "__encrypted_fields__" in sec_approval.request_payload
    assert sec_pass not in json.dumps(sec_approval.request_payload)

    qs_approval = stored[6]
    assert qs_approval.request_payload["corporate_passphrase"] == "[REDACTED]"
    assert qs_approval.request_payload["guest_passphrase"] == "[REDACTED]"
    assert "__encrypted_fields__" in qs_approval.request_payload
    assert corp_pass not in json.dumps(qs_approval.request_payload)
    assert guest_pass not in json.dumps(qs_approval.request_payload)

    list_db = MagicMock()
    cnt_res = MagicMock()
    cnt_res.scalar.return_value = len(stored)
    rows_res = MagicMock()
    rows_res.scalars.return_value.all.return_value = stored
    list_db.execute = AsyncMock(side_effect=[cnt_res, rows_res])
    list_db.get = AsyncMock(return_value=None)
    listed = await api_approvals.list_approvals(
        status_filter=None, limit=50, offset=0, claims=checker_claims, db=list_db
    )
    listed_json = json.dumps(listed.model_dump(mode="json"))
    for s_val in (sec_pass, corp_pass, guest_pass, "__encrypted_fields__"):
        assert s_val not in listed_json

    # Aprobar las 7 operaciones Wi-Fi y validar las llamadas reales en RouterOS REST
    req_http = MagicMock()
    req_http.client.host = "127.0.0.1"

    for app_row in stored:
        app_db = AsyncMock()
        app_db.get = AsyncMock(return_value=app_row)
        r_res = MagicMock()
        r_res.scalar_one_or_none.return_value = router_obj
        app_db.execute = AsyncMock(return_value=r_res)
        cli_exec = _make_asgi_ros_client(mock_app)
        with (
            patch("src.api.v1.approvals.get_router_and_client", AsyncMock(return_value=(router_obj, cli_exec))),
            patch("src.api.v1.approvals.invalidate_webfig_cache", AsyncMock()),
            patch("src.api.v1.approvals.publish_maker_checker_event", AsyncMock()),
            patch("src.api.v1.approvals.get_redis_client", return_value=fake_redis),
            patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_app_audit,
            patch("src.api.v1.wifi.write_audit_log", make_asserting_audit_mock()) as mock_wifi_audit,
        ):
            resp = await api_approvals.approve_request(
                approval_id=app_row.id,
                payload=ApproveRequestPayload(review_comment="Approved G9"),
                request=req_http,
                claims=checker_claims,
                db=app_db,
            )
        assert resp.status == ApprovalStatusEnum.APPROVED_AND_EXECUTED.value
        mock_app_audit.assert_awaited_once()
        mock_wifi_audit.assert_awaited_once()
        assert mock_app_audit.await_args is not None
        assert mock_app_audit.await_args.kwargs["router_display_name"] == "CAPsMAN-G9"
        resp_dump = json.dumps(resp.model_dump(mode="json"))
        audit_dump = json.dumps(mock_app_audit.await_args.kwargs["after_state"])
        for secret_val in (sec_pass, corp_pass, guest_pass, "__encrypted_fields__"):
            assert secret_val not in resp_dump
            assert secret_val not in audit_dump

    assert ros_state["interface/wifi/capsman"]["enabled"] == "yes"
    assert ros_state["interface/wifi/capsman"]["ca-certificate"] == "auto"
    assert (
        "POST",
        "/interface/wifi/capsman/set",
        {
            "enabled": "yes",
            "require-peer-certificate": "yes",
            "ca-certificate": "auto",
            "certificate": "auto",
        },
    ) in ros_state["requests"]

    sec_names = {s["name"]: s for s in ros_state["interface/wifi/security"]}
    assert sec_names["corp-wpa3"]["passphrase"] == sec_pass
    assert sec_names["corp-wpa3"]["wps"] == "disable"
    assert sec_names["corp-wpa3"]["ft"] == "yes"
    assert sec_names["sec-corporate"]["passphrase"] == corp_pass
    assert sec_names["sec-guest"]["passphrase"] == guest_pass

    cfg_names = {c["name"]: c for c in ros_state["interface/wifi/configuration"]}
    assert cfg_names["cfg-corp"]["ssid"] == "Corp-WiFi-V2"
    assert cfg_names["cfg-corp"]["datapath.vlan-id"] == "200"
    assert cfg_names["cfg-corp"]["disabled"] == "yes"
    assert cfg_names["cfg-corp"]["hide-ssid"] == "yes"
    assert cfg_names["cfg-corporate"]["ssid"] == "CorpQuick"
    assert cfg_names["cfg-guest"]["ssid"] == "GuestQuick"

    prov_names = {p["name"]: p for p in ros_state["interface/wifi/provisioning"]}
    assert prov_names["prov-corp"]["master-configuration"] == "cfg-corp"
    assert prov_names["prov-corp"]["slave-configurations"] == "cfg-guest"
    assert prov_names["prov-corporate-all"]["master-configuration"] == "cfg-corporate"

    paths_called = [(m, p) for m, p, _b in ros_state["requests"]]
    assert ("POST", "/interface/wifi/quick-setup") not in paths_called
    assert ("POST", "/interface/wifi/radio/*R1/provision") in paths_called
    assert ("POST", "/interface/wifi/radio/*R2/provision") in paths_called


def test_g9_wifi_routes_do_not_expose_bypass_flags_in_openapi() -> None:
    schema = app.openapi()
    for path, methods in schema["paths"].items():
        if path.startswith("/api/v1/wifi/"):
            for op in methods.values():
                param_names = {p["name"] for p in op.get("parameters", [])}
                assert "bypass_maker_checker" not in param_names
                assert "commit_changes" not in param_names


def test_encrypt_decrypt_approval_payload_secrets_recurses_into_list_of_dicts() -> None:
    aad = b"tenant-1:router-1"
    raw = {
        "peers": [
            {"name": "p1", "preshared-key": "ListDictSecret!123"},  # qa-secret-fixture-ok
            {"name": "p2", "public-key": "pub2"},
        ]
    }
    enc = webfig_common.encrypt_approval_payload_secrets(raw, aad)
    assert enc["peers"][0]["preshared-key"] == "[REDACTED]"
    assert "__encrypted_fields__" in enc["peers"][0]
    assert "ListDictSecret!123" not in json.dumps(enc)
    scrubbed = webfig_common.scrub_approval_payload(enc)
    assert scrubbed == {"peers": [{"name": "p1", "preshared-key": "[REDACTED]"}, {"name": "p2", "public-key": "pub2"}]}
    dec = webfig_common.decrypt_approval_payload_secrets(enc, aad)
    assert dec["peers"][0]["preshared-key"] == "ListDictSecret!123"


@pytest.mark.asyncio
async def test_reboot_maker_checker_omits_reason_from_routeros_post_body() -> None:
    tid = uuid.uuid4()
    maker_id = uuid.uuid4()
    checker_id = uuid.uuid4()
    rid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="CCR-Reboot")
    fake_redis = FakeAsyncRedis()
    await fake_redis.hset(f"rg:{tid}:features", mapping={"enforce_maker_checker": "1"})
    await fake_redis.set(
        f"rg:{tid}:rbac:{SystemRoleEnum.SUPPORT_L2.value}", json.dumps({"REBOOT_SHUTDOWN": "MAKER_CHECKER"})
    )

    maker_claims = {"tid": str(tid), "sub": str(maker_id), "rol": SystemRoleEnum.SUPPORT_L2.value, "all_r": True}
    checker_claims = {"tid": str(tid), "sub": str(checker_id), "rol": SystemRoleEnum.TENANT_ADMIN.value, "all_r": True}
    perm = UserRouterPermission(tenant_id=tid, user_id=maker_id, router_id=rid, can_read=True, can_reboot=True)

    mock_app, ros_state = _make_stateful_ros_mock_app()
    stored: list[ApprovalRequest] = []
    db_maker = AsyncMock()
    perm_res = MagicMock()
    perm_res.scalar_one_or_none.return_value = perm
    dup_res = MagicMock()
    dup_res.scalars.return_value.all.return_value = []
    db_maker.execute = AsyncMock(side_effect=[perm_res, dup_res])
    db_maker.add = MagicMock(side_effect=lambda obj: stored.append(obj))
    db_maker.commit = AsyncMock()

    with (
        patch(
            "src.api.v1.webfig_system_tools.get_router_and_client",
            AsyncMock(return_value=(router_obj, _make_asgi_ros_client(mock_app))),
        ),
        patch("src.api.v1.webfig_common.publish_maker_checker_event", AsyncMock()),
        patch("src.api.deps.get_redis_client", return_value=fake_redis),
    ):
        res_202 = await api_systools.reboot_router(
            rid, MagicMock(), SystemRebootRequest(reason="Ventana Nocturna"), claims=maker_claims, db=db_maker
        )
    assert isinstance(res_202, JSONResponse) and res_202.status_code == 202

    app_db = AsyncMock()
    app_db.get = AsyncMock(return_value=stored[0])
    req_http = MagicMock()
    req_http.client.host = "127.0.0.1"
    with (
        patch(
            "src.api.v1.approvals.get_router_and_client",
            AsyncMock(return_value=(router_obj, _make_asgi_ros_client(mock_app))),
        ),
        patch("src.api.v1.approvals.invalidate_webfig_cache", AsyncMock()),
        patch("src.api.v1.approvals.publish_maker_checker_event", AsyncMock()),
        patch("src.api.v1.approvals.get_redis_client", return_value=fake_redis),
        patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_rb_audit,
    ):
        resp = await api_approvals.approve_request(
            approval_id=stored[0].id,
            payload=ApproveRequestPayload(review_comment="Approve reboot"),
            request=req_http,
            claims=checker_claims,
            db=app_db,
        )
    assert resp.status == ApprovalStatusEnum.APPROVED_AND_EXECUTED.value
    mock_rb_audit.assert_awaited_once()
    assert mock_rb_audit.await_args is not None
    assert mock_rb_audit.await_args.kwargs["router_display_name"] == "CCR-Reboot"
    reboot_calls = [(m, p, b) for m, p, b in ros_state["requests"] if p == "/system/reboot"]
    assert reboot_calls == [("POST", "/system/reboot", {})]


# ============================================================================
# G10, G11 & G12: Script Run .id, L2 vs Wi-Fi Discriminator, Legacy CAPsMAN PATCH
# ============================================================================


@pytest.mark.asyncio
async def test_g10_run_script_maker_checker_preserves_dot_id_on_approval() -> None:
    tid = uuid.uuid4()
    maker_id = uuid.uuid4()
    checker_id = uuid.uuid4()
    rid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="CCR-G10-Script")

    fake_redis = FakeAsyncRedis()
    await fake_redis.hset(f"rg:{tid}:features", mapping={"enforce_maker_checker": "1"})
    await fake_redis.set(
        f"rg:{tid}:rbac:{SystemRoleEnum.SUPPORT_L3.value}",
        json.dumps({"RESTORE_BACKUP_CUSTOM_SCRIPT": "MAKER_CHECKER"}),
    )

    maker_claims = {
        "tid": str(tid),
        "sub": str(maker_id),
        "rol": SystemRoleEnum.SUPPORT_L3.value,
        "all_r": True,
        "preferred_username": "l3_script_maker",
    }
    checker_claims = {
        "tid": str(tid),
        "sub": str(checker_id),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "all_r": True,
        "preferred_username": "admin_script_checker",
    }

    mock_app, ros_state = _make_stateful_ros_mock_app()

    stored: list[ApprovalRequest] = []
    db_maker = AsyncMock()
    perm_res = MagicMock()
    perm_res.scalar_one_or_none.return_value = None
    dup_res = MagicMock()
    dup_res.scalars.return_value.all.return_value = []
    db_maker.execute = AsyncMock(side_effect=[perm_res, dup_res])
    db_maker.add = MagicMock(side_effect=lambda obj: stored.append(obj))
    db_maker.commit = AsyncMock()

    with (
        patch(
            "src.api.v1.webfig_system_tools.get_router_and_client",
            AsyncMock(return_value=(router_obj, _make_asgi_ros_client(mock_app))),
        ),
        patch("src.api.v1.webfig_common.publish_maker_checker_event", AsyncMock()),
        patch("src.api.deps.get_redis_client", return_value=fake_redis),
    ):
        res_202 = await api_systools.run_script(
            router_id=rid,
            item_id="*1",
            claims=maker_claims,
            db=db_maker,
        )

    assert isinstance(res_202, JSONResponse) and res_202.status_code == 202
    assert len(stored) == 1
    assert stored[0].request_payload == {".id": "*1"}

    app_db = AsyncMock()
    app_db.get = AsyncMock(return_value=stored[0])
    req_http = MagicMock()
    req_http.client.host = "127.0.0.1"
    with (
        patch(
            "src.api.v1.approvals.get_router_and_client",
            AsyncMock(return_value=(router_obj, _make_asgi_ros_client(mock_app))),
        ),
        patch("src.api.v1.approvals.invalidate_webfig_cache", AsyncMock()),
        patch("src.api.v1.approvals.publish_maker_checker_event", AsyncMock()),
        patch("src.api.v1.approvals.get_redis_client", return_value=fake_redis),
        patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_g10_audit,
    ):
        resp = await api_approvals.approve_request(
            approval_id=stored[0].id,
            payload=ApproveRequestPayload(review_comment="Approve script run"),
            request=req_http,
            claims=checker_claims,
            db=app_db,
        )

    assert resp.status == ApprovalStatusEnum.APPROVED_AND_EXECUTED.value
    mock_g10_audit.assert_awaited_once()
    assert mock_g10_audit.await_args is not None
    assert mock_g10_audit.await_args.kwargs["router_display_name"] == "CCR-G10-Script"
    script_calls = [(m, p, b) for m, p, b in ros_state["requests"] if p == "/system/script/run"]
    assert script_calls == [("POST", "/system/script/run", {".id": "*1"})]


@pytest.mark.asyncio
async def test_g11_layer2_interface_wifi_executes_verbatim_without_colliding_with_wifi_handlers() -> None:
    tid = uuid.uuid4()
    maker_id = uuid.uuid4()
    checker_id = uuid.uuid4()
    rid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="CCR-G11-L2")

    fake_redis = FakeAsyncRedis()
    await fake_redis.hset(f"rg:{tid}:features", mapping={"enforce_maker_checker": "1"})
    await fake_redis.set(
        f"rg:{tid}:rbac:{SystemRoleEnum.SUPPORT_L3.value}",
        json.dumps({"WEBFIG_L2_UNIVERSAL": "MAKER_CHECKER"}),
    )
    await fake_redis.set(
        f"rg:{tid}:rbac:{SystemRoleEnum.SUPPORT_L2.value}",
        json.dumps({"WIFI_CAPSMAN_PROVISIONING": "MAKER_CHECKER"}),
    )

    l2_maker_claims = {
        "tid": str(tid),
        "sub": str(maker_id),
        "rol": SystemRoleEnum.SUPPORT_L3.value,
        "all_r": True,
        "preferred_username": "l3_g11_maker",
    }
    wifi_maker_claims = {
        "tid": str(tid),
        "sub": str(maker_id),
        "rol": SystemRoleEnum.SUPPORT_L2.value,
        "all_r": True,
        "preferred_username": "l2_g11_maker",
    }
    checker_claims = {
        "tid": str(tid),
        "sub": str(checker_id),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "all_r": True,
        "preferred_username": "admin_g11_checker",
    }
    perm = UserRouterPermission(tenant_id=tid, user_id=maker_id, router_id=rid, can_read=True, can_write_layer2=True)

    mock_app, ros_state = _make_stateful_ros_mock_app()
    ros_state["interface/wifi/configuration"].append({".id": "*105", "name": "existing-tpl", "ssid": "Old"})
    ros_state["interface/wifi/provisioning"].append({".id": "*P1", "name": "p1", "master-configuration": "other"})
    ros_state["interface/wifi/registration-table"] = [{".id": "*C1", "mac-address": "AA:BB:CC:DD:EE:FF"}]

    stored_l2: list[ApprovalRequest] = []

    def _l2_db() -> AsyncMock:
        db = AsyncMock()
        perm_res = MagicMock()
        perm_res.scalar_one_or_none.return_value = None
        dup_res = MagicMock()
        dup_res.scalars.return_value.all.return_value = []
        db.execute = AsyncMock(side_effect=[perm_res, dup_res])
        db.add = MagicMock(side_effect=lambda obj: stored_l2.append(obj))
        db.commit = AsyncMock()
        return db

    with (
        patch("src.api.v1.webfig_layer2._get_user_perm", AsyncMock(return_value=perm)),
        patch(
            "src.api.v1.webfig_layer2.get_router_and_client",
            AsyncMock(side_effect=lambda *_a, **_k: (router_obj, _make_asgi_ros_client(mock_app))),
        ),
        patch("src.api.v1.webfig_common.publish_maker_checker_event", AsyncMock()),
        patch("src.api.deps.get_redis_client", return_value=fake_redis),
    ):
        r_tpl = await api_l2.create_resource(
            router_id=rid,
            ros_path="interface/wifi/configuration",
            payload=DynamicLayer2WriteRequest(
                attributes={"name": "tpl-5g", "country": "Spain", "channel.band": "5ghz-ax"},
                enable_safemode=False,
            ),
            request=MagicMock(),
            claims=l2_maker_claims,
            db=_l2_db(),
        )
        r_eap = await api_l2.create_resource(
            router_id=rid,
            ros_path="interface/wifi/security",
            payload=DynamicLayer2WriteRequest(
                attributes={"name": "sec-eap", "authentication-types": "wpa2-eap", "eap-methods": "peap"},
                enable_safemode=False,
            ),
            request=MagicMock(),
            claims=l2_maker_claims,
            db=_l2_db(),
        )
        r_extra = await api_l2.create_resource(
            router_id=rid,
            ros_path="interface/wifi/configuration",
            payload=DynamicLayer2WriteRequest(
                attributes={"name": "cfg-extra", "ssid": "Lab", "country": "Spain", "channel": "ch-5g"},
                enable_safemode=False,
            ),
            request=MagicMock(),
            claims=l2_maker_claims,
            db=_l2_db(),
        )
        r_upd = await api_l2.update_resource(
            router_id=rid,
            ros_path="interface/wifi/configuration",
            item_id="*105",
            payload=DynamicLayer2WriteRequest(attributes={"country": "Spain"}, enable_safemode=False),
            request=MagicMock(),
            claims=l2_maker_claims,
            db=_l2_db(),
        )

    for res_202 in (r_tpl, r_eap, r_extra, r_upd):
        assert isinstance(res_202, JSONResponse) and res_202.status_code == 202
    assert len(stored_l2) == 4
    assert all("rosgrid_deferred_op" not in row.request_payload for row in stored_l2)

    req_http = MagicMock()
    req_http.client.host = "127.0.0.1"
    for app_row in stored_l2:
        app_db = AsyncMock()
        app_db.get = AsyncMock(return_value=app_row)
        with (
            patch(
                "src.api.v1.approvals.get_router_and_client",
                AsyncMock(side_effect=lambda *_a, **_k: (router_obj, _make_asgi_ros_client(mock_app))),
            ),
            patch("src.api.v1.approvals.invalidate_webfig_cache", AsyncMock()),
            patch("src.api.v1.approvals.publish_maker_checker_event", AsyncMock()),
            patch("src.api.v1.approvals.get_redis_client", return_value=fake_redis),
            patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_l2_audit,
        ):
            resp = await api_approvals.approve_request(
                approval_id=app_row.id,
                payload=ApproveRequestPayload(review_comment="Approve L2 WiFi verbatim"),
                request=req_http,
                claims=checker_claims,
                db=app_db,
            )
        assert resp.status == ApprovalStatusEnum.APPROVED_AND_EXECUTED.value
        mock_l2_audit.assert_awaited_once()

    assert (
        "PUT",
        "/interface/wifi/configuration",
        {"name": "tpl-5g", "country": "Spain", "channel.band": "5ghz-ax"},
    ) in ros_state["requests"]
    assert (
        "PUT",
        "/interface/wifi/security",
        {"name": "sec-eap", "authentication-types": "wpa2-eap", "eap-methods": "peap"},
    ) in ros_state["requests"]
    assert (
        "PUT",
        "/interface/wifi/configuration",
        {"name": "cfg-extra", "ssid": "Lab", "country": "Spain", "channel": "ch-5g"},
    ) in ros_state["requests"]
    assert ("PATCH", "/interface/wifi/configuration/*105", {"country": "Spain"}) in ros_state["requests"]

    # Verificar que los endpoints wifi.py restantes etiquetan rosgrid_deferred_op, lo ocultan en respuestas y ejecutan por _execute_deferred_wifi_operation
    stored_wifi: list[ApprovalRequest] = []

    def _wifi_db() -> AsyncMock:
        db = AsyncMock()
        r_res = MagicMock()
        r_res.scalar_one_or_none.return_value = router_obj
        perm_res = MagicMock()
        perm_res.scalar_one_or_none.return_value = None
        dup_res = MagicMock()
        dup_res.scalars.return_value.all.return_value = []
        db.execute = AsyncMock(side_effect=[r_res, perm_res, dup_res])
        db.add = MagicMock(side_effect=lambda obj: stored_wifi.append(obj))
        db.commit = AsyncMock()
        return db

    with (
        patch(
            "src.api.v1.wifi.get_router_and_client",
            AsyncMock(side_effect=lambda *_a, **_k: (router_obj, _make_asgi_ros_client(mock_app))),
        ),
        patch("src.api.v1.webfig_common.publish_maker_checker_event", AsyncMock()),
        patch("src.api.deps.get_redis_client", return_value=fake_redis),
    ):
        r_ssid = await api_wifi.create_capsman_ssid(
            router_id=rid,
            payload=WifiSsidProfile(
                id="temp", name="cfg-legacy-ssid", ssid="LegacySSID", security_type="wpa2-psk", vlan_id=50
            ),
            db=_wifi_db(),
            claims=wifi_maker_claims,
        )
        r_del_cfg = await api_wifi.delete_capsman_configuration(
            router_id=rid, cfg_id="*105", db=_wifi_db(), claims=wifi_maker_claims
        )
        r_del_sec = await api_wifi.delete_security_profile(
            router_id=rid, sec_id="*100", db=_wifi_db(), claims=wifi_maker_claims
        )
        r_del_prov = await api_wifi.delete_provisioning_rule(
            router_id=rid, prov_id="*P1", db=_wifi_db(), claims=wifi_maker_claims
        )
        r_del_cli = await api_wifi.delete_wifi_client(
            router_id=rid, client_id="*C1", db=_wifi_db(), claims=wifi_maker_claims
        )

    for res_202 in (r_ssid, r_del_cfg, r_del_sec, r_del_prov, r_del_cli):
        assert isinstance(res_202, JSONResponse) and res_202.status_code == 202
    assert [row.request_payload.get("rosgrid_deferred_op") for row in stored_wifi] == [
        "wifi_create_cfg",
        "wifi_del_cfg",
        "wifi_del_sec",
        "wifi_del_prov",
        "wifi_del_client",
    ]

    for app_row in stored_wifi:
        app_db = AsyncMock()
        app_db.get = AsyncMock(return_value=app_row)
        r_res = MagicMock()
        r_res.scalar_one_or_none.return_value = router_obj
        app_db.execute = AsyncMock(return_value=r_res)
        with (
            patch(
                "src.api.v1.approvals.get_router_and_client",
                AsyncMock(side_effect=lambda *_a, **_k: (router_obj, _make_asgi_ros_client(mock_app))),
            ),
            patch("src.api.v1.approvals.invalidate_webfig_cache", AsyncMock()),
            patch("src.api.v1.approvals.publish_maker_checker_event", AsyncMock()),
            patch("src.api.v1.approvals.get_redis_client", return_value=fake_redis),
            patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_app_audit,
            patch("src.api.v1.wifi.write_audit_log", make_asserting_audit_mock()) as mock_wifi_audit,
        ):
            resp = await api_approvals.approve_request(
                approval_id=app_row.id,
                payload=ApproveRequestPayload(review_comment="Approve wifi.py op"),
                request=req_http,
                claims=checker_claims,
                db=app_db,
            )
        assert resp.status == ApprovalStatusEnum.APPROVED_AND_EXECUTED.value
        assert "rosgrid_deferred_op" not in resp.request_payload
        mock_app_audit.assert_awaited_once()
        mock_wifi_audit.assert_awaited_once()
        assert mock_app_audit.await_args is not None
        assert "rosgrid_deferred_op" not in mock_app_audit.await_args.kwargs["after_state"]

    assert ("DELETE", "/interface/wifi/configuration/*105", {}) in ros_state["requests"]
    assert ("DELETE", "/interface/wifi/security/*100", {}) in ros_state["requests"]
    assert ("DELETE", "/interface/wifi/provisioning/*P1", {}) in ros_state["requests"]
    assert ("DELETE", "/interface/wifi/registration-table/*C1", {}) in ros_state["requests"]


@pytest.mark.asyncio
async def test_g12_legacy_capsman_patch_uses_security_profile_and_modern_uses_security() -> None:
    tid = uuid.uuid4()
    maker_id = uuid.uuid4()
    checker_id = uuid.uuid4()
    rid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="CCR-G12-CAPsMAN")

    fake_redis = FakeAsyncRedis()
    await fake_redis.hset(f"rg:{tid}:features", mapping={"enforce_maker_checker": "1"})
    await fake_redis.set(
        f"rg:{tid}:rbac:{SystemRoleEnum.SUPPORT_L2.value}",
        json.dumps({"WIFI_CAPSMAN_PROVISIONING": "MAKER_CHECKER"}),
    )

    maker_claims = {
        "tid": str(tid),
        "sub": str(maker_id),
        "rol": SystemRoleEnum.SUPPORT_L2.value,
        "all_r": True,
        "preferred_username": "l2_g12_maker",
    }
    admin_claims = {
        "tid": str(tid),
        "sub": str(checker_id),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "all_r": True,
        "preferred_username": "admin_g12",
    }

    # 1) Router Legacy CAPsMAN (/interface/wifi/* -> 400, /caps-man/* -> 200)
    legacy_requests: list[tuple[str, str, dict[str, Any]]] = []
    legacy_app = FastAPI()

    @legacy_app.api_route("/rest/{subpath:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def _legacy_ros(subpath: str, request: Request) -> Any:
        clean = subpath.strip("/")
        raw = await request.body()
        body = json.loads(raw) if raw else {}
        legacy_requests.append((request.method, f"/{clean}", body))
        if clean == "system/identity" and request.method == "GET":
            return {"name": "LegacyCAPsMAN"}
        if clean.startswith("interface/wifi/"):
            return JSONResponse({"error": 400, "detail": "no such command"}, status_code=400)
        if clean == "caps-man/configuration/*1" and request.method == "PATCH":
            if "security" in body:
                return JSONResponse({"error": 400, "detail": "unknown parameter security"}, status_code=400)
            return {".id": "*1", **body}
        if clean == "system/scheduler" and request.method == "GET":
            return []
        if clean == "system/scheduler" and request.method == "PUT":
            return {".id": "*S1", **body}
        if clean.startswith("system/scheduler/") and request.method == "DELETE":
            return JSONResponse({}, status_code=204)
        return JSONResponse({"error": 400}, status_code=400)

    def _router_db() -> AsyncMock:
        db = AsyncMock()
        r_res = MagicMock()
        r_res.scalar_one_or_none.return_value = router_obj
        db.execute = AsyncMock(return_value=r_res)
        db.commit = AsyncMock()
        return db

    # Direct PATCH as TENANT_ADMIN against legacy CAPsMAN
    with (
        patch(
            "src.api.v1.wifi.get_router_and_client",
            AsyncMock(return_value=(router_obj, _make_asgi_ros_client(legacy_app))),
        ),
        patch("src.api.v1.wifi.write_audit_log", make_asserting_audit_mock()) as mock_direct_audit,
    ):
        direct_res = await api_wifi.update_capsman_configuration(
            router_id=rid,
            cfg_id="*1",
            payload=WifiConfigurationUpdate(security_profile="sec-legacy", vlan_id=10),
            db=_router_db(),
            claims=admin_claims,
        )
    assert direct_res["status"] == "ok"
    mock_direct_audit.assert_awaited_once()
    assert ("PATCH", "/caps-man/configuration/*1", {"security-profile": "sec-legacy", "datapath.vlan-id": "10"}) in (
        legacy_requests
    )

    # Maker-Checker deferred PATCH as SUPPORT_L2 -> TENANT_ADMIN approve against legacy CAPsMAN
    stored_mc: list[ApprovalRequest] = []
    db_mc = AsyncMock()
    r_res_mc = MagicMock()
    r_res_mc.scalar_one_or_none.return_value = router_obj
    perm_res_mc = MagicMock()
    perm_res_mc.scalar_one_or_none.return_value = None
    dup_res_mc = MagicMock()
    dup_res_mc.scalars.return_value.all.return_value = []
    db_mc.execute = AsyncMock(side_effect=[r_res_mc, perm_res_mc, dup_res_mc])
    db_mc.add = MagicMock(side_effect=lambda obj: stored_mc.append(obj))
    db_mc.commit = AsyncMock()

    with (
        patch(
            "src.api.v1.wifi.get_router_and_client",
            AsyncMock(return_value=(router_obj, _make_asgi_ros_client(legacy_app))),
        ),
        patch("src.api.v1.webfig_common.publish_maker_checker_event", AsyncMock()),
        patch("src.api.deps.get_redis_client", return_value=fake_redis),
    ):
        res_202 = await api_wifi.update_capsman_configuration(
            router_id=rid,
            cfg_id="*1",
            payload=WifiConfigurationUpdate(security_profile="sec-legacy-mc", vlan_id=20),
            db=db_mc,
            claims=maker_claims,
        )
    assert isinstance(res_202, JSONResponse) and res_202.status_code == 202

    app_db = AsyncMock()
    app_db.get = AsyncMock(return_value=stored_mc[0])
    r_res_app = MagicMock()
    r_res_app.scalar_one_or_none.return_value = router_obj
    app_db.execute = AsyncMock(return_value=r_res_app)
    req_http = MagicMock()
    req_http.client.host = "127.0.0.1"
    with (
        patch(
            "src.api.v1.approvals.get_router_and_client",
            AsyncMock(return_value=(router_obj, _make_asgi_ros_client(legacy_app))),
        ),
        patch("src.api.v1.approvals.invalidate_webfig_cache", AsyncMock()),
        patch("src.api.v1.approvals.publish_maker_checker_event", AsyncMock()),
        patch("src.api.v1.approvals.get_redis_client", return_value=fake_redis),
        patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_mc_app_audit,
        patch("src.api.v1.wifi.write_audit_log", make_asserting_audit_mock()) as mock_mc_wifi_audit,
    ):
        mc_resp = await api_approvals.approve_request(
            approval_id=stored_mc[0].id,
            payload=ApproveRequestPayload(review_comment="Approve legacy CAPsMAN"),
            request=req_http,
            claims=admin_claims,
            db=app_db,
        )
    assert mc_resp.status == ApprovalStatusEnum.APPROVED_AND_EXECUTED.value
    mock_mc_app_audit.assert_awaited_once()
    mock_mc_wifi_audit.assert_awaited_once()
    assert (
        "PATCH",
        "/caps-man/configuration/*1",
        {"security-profile": "sec-legacy-mc", "datapath.vlan-id": "20"},
    ) in legacy_requests

    # 2) Router Modern WiFiWave2 (/interface/wifi/configuration/*1 accepts "security")
    modern_app, modern_state = _make_stateful_ros_mock_app()
    modern_state["interface/wifi/configuration"].append({".id": "*1", "name": "cfg-mod", "ssid": "Mod"})
    with (
        patch(
            "src.api.v1.wifi.get_router_and_client",
            AsyncMock(return_value=(router_obj, _make_asgi_ros_client(modern_app))),
        ),
        patch("src.api.v1.wifi.write_audit_log", make_asserting_audit_mock()) as mock_mod_audit,
    ):
        mod_res = await api_wifi.update_capsman_configuration(
            router_id=rid,
            cfg_id="*1",
            payload=WifiConfigurationUpdate(security_profile="sec-modern", vlan_id=30),
            db=_router_db(),
            claims=admin_claims,
        )
    assert mod_res["status"] == "ok"
    mock_mod_audit.assert_awaited_once()
    assert (
        "PATCH",
        "/interface/wifi/configuration/*1",
        {"security": "sec-modern", "datapath.vlan-id": "30"},
    ) in modern_state["requests"]


# ============================================================================
# G13: Reserved Internal Key Injection, Legacy Bulk Removal & Trusted Dispatch
# ============================================================================


@pytest.mark.asyncio
async def test_g13_rejects_reserved_internal_keys_at_all_input_boundaries(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
) -> None:
    from pydantic import ValidationError

    from src.api.v1 import webfig_firewall as api_fw
    from src.db.session import get_tenant_db_session
    from src.schemas.bulk_and_updates import (
        BulkJobCreateRequest,
        ConfigTemplateCreateRequest,
        TemplateRenderPreviewRequest,
    )
    from src.schemas.mcp import McpJsonRpcRequest
    from src.schemas.notifications import NotificationChannelCreateRequest
    from src.schemas.webfig_firewall import FirewallRuleCreateRequest, FirewallRuleUpdateRequest
    from src.services.mcp_tools.approvals import handle_propose_network_change

    tid = uuid.uuid4()
    maker_id = uuid.uuid4()
    rid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="CCR-G13-Boundary")
    perm = UserRouterPermission(
        tenant_id=tid,
        user_id=maker_id,
        router_id=rid,
        can_read=True,
        can_write_layer1=True,
        can_write_layer2=True,
        can_execute_l2_rpc=True,
    )

    await fake_redis.hset(f"rg:{tid}:features", mapping={"enforce_maker_checker": "1"})
    await fake_redis.set(
        f"rg:{tid}:rbac:{SystemRoleEnum.SUPPORT_L3.value}",
        json.dumps(
            {
                "WEBFIG_L2_UNIVERSAL": "MAKER_CHECKER",
                "WEBFIG_L2_RPC_COMMANDS": "MAKER_CHECKER",
                "CRITICAL_NETWORK_ACTIONS": "MAKER_CHECKER",
            }
        ),
    )

    mock_app, ros_state = _make_stateful_ros_mock_app()
    fake_db = AsyncMock()
    r_res = MagicMock()
    r_res.scalar_one_or_none.return_value = router_obj
    perm_res = MagicMock()
    perm_res.scalar_one_or_none.return_value = perm
    fake_db.execute = AsyncMock(return_value=r_res)

    reserved_samples: list[dict[str, Any]] = [
        {"rosgrid_deferred_op": "webfig_l2_bulk"},
        {"mcp_tool": "rosgrid_execute_poe_aware_upgrade"},
        {"__encrypted_fields__": {"secret": {"ct": "x", "iv": "y", "tag": "z"}}},
        {"__rosgrid_dispatch_sig__": "forged-sig"},
        {"ROSGRID_CUSTOM_KEY": "1"},
        {"__custom_dunder__": "1"},
        {"nested": {"items": [{"mcp_tool": "rosgrid_reconnect_pppoe_client"}]}},
    ]

    for role_enum in (SystemRoleEnum.SUPPORT_L3, SystemRoleEnum.TENANT_ADMIN):
        active_claims = {
            "tid": str(tid),
            "sub": str(maker_id),
            "rol": role_enum.value,
            "all_r": True,
            "preferred_username": f"u_{role_enum.value.lower()}",
        }
        app.dependency_overrides[get_current_user_claims] = lambda c=active_claims: c
        app.dependency_overrides[get_tenant_db_session] = lambda: fake_db
        try:
            with (
                patch("src.api.v1.webfig_layer2._get_user_perm", AsyncMock(return_value=perm)),
                patch(
                    "src.api.v1.webfig_layer2.get_router_and_client",
                    AsyncMock(side_effect=lambda *_a, **_k: (router_obj, _make_asgi_ros_client(mock_app))),
                ),
                patch(
                    "src.api.v1.webfig_firewall.get_router_and_client",
                    AsyncMock(side_effect=lambda *_a, **_k: (router_obj, _make_asgi_ros_client(mock_app))),
                ),
            ):
                for bad_kv in reserved_samples:
                    hdrs = {"Authorization": "Bearer g13-unit", "Idempotency-Key": str(uuid.uuid4())}

                    # 1. webfig_layer2.create_resource
                    r_c = await async_client.post(
                        f"/api/v1/routers/{rid}/webfig/layer2/resource/ip/firewall/filter",
                        headers=hdrs,
                        json={"attributes": {"chain": "forward", **bad_kv}, "enable_safemode": False},
                    )
                    assert r_c.status_code == 422

                    # 2. webfig_layer2.update_resource (wrapped and raw flat dict)
                    r_u1 = await async_client.patch(
                        f"/api/v1/routers/{rid}/webfig/layer2/resource/ip/firewall/filter/*1",
                        headers=hdrs,
                        json={"attributes": {"comment": "x", **bad_kv}, "enable_safemode": False},
                    )
                    assert r_u1.status_code == 422

                    r_u2 = await async_client.patch(
                        f"/api/v1/routers/{rid}/webfig/layer2/resource/ip/firewall/filter/*1",
                        headers=hdrs,
                        json={"comment": "x", **bad_kv},
                    )
                    assert r_u2.status_code == 422

                    # 3. webfig_layer2.update_singleton_resource (wrapped and raw flat dict)
                    r_s1 = await async_client.patch(
                        f"/api/v1/routers/{rid}/webfig/layer2/singleton/system/identity",
                        headers=hdrs,
                        json={"attributes": {"name": "R1", **bad_kv}, "enable_safemode": False},
                    )
                    assert r_s1.status_code == 422

                    r_s2 = await async_client.patch(
                        f"/api/v1/routers/{rid}/webfig/layer2/singleton/system/identity",
                        headers=hdrs,
                        json={"name": "R1", **bad_kv},
                    )
                    assert r_s2.status_code == 422

                    # 4. webfig_layer2.execute_command
                    r_cmd = await async_client.post(
                        f"/api/v1/routers/{rid}/webfig/layer2/command/interface/wifi/quick-setup",
                        headers=hdrs,
                        json={"arguments": {"corporate_ssid": "Corp", **bad_kv}, "enable_safemode": False},
                    )
                    assert r_cmd.status_code == 422

                    # 5. webfig_firewall.create_rule & update_rule (extra_params)
                    r_fw_c = await async_client.post(
                        f"/api/v1/routers/{rid}/webfig/firewall/ip/filter",
                        headers=hdrs,
                        json={"chain": "forward", "action": "accept", "extra_params": dict(bad_kv)},
                    )
                    assert r_fw_c.status_code == 422

                    r_fw_u = await async_client.patch(
                        f"/api/v1/routers/{rid}/webfig/firewall/ip/filter/*1",
                        headers=hdrs,
                        json={"comment": "upd", "extra_params": dict(bad_kv)},
                    )
                    assert r_fw_u.status_code == 422
        finally:
            app.dependency_overrides.pop(get_current_user_claims, None)
            app.dependency_overrides.pop(get_tenant_db_session, None)

    assert ros_state["requests"] == []

    # Direct Python checks on _build_firewall_patch_data, schemas & rosgrid_propose_network_change
    for bad_key in ("rosgrid_deferred_op", "mcp_tool", "__encrypted_fields__", "__rosgrid_dispatch_sig__"):
        with pytest.raises(ValidationError):
            FirewallRuleCreateRequest(chain="forward", action="accept", extra_params={bad_key: "x"})
        with pytest.raises(ValidationError):
            FirewallRuleUpdateRequest(comment="ok", extra_params={bad_key: "x"})
        with pytest.raises(ValidationError):
            BulkJobCreateRequest(job_type="CONFIG_TEMPLATE", title="T", execution_parameters={bad_key: "x"})
        with pytest.raises(ValidationError):
            ConfigTemplateCreateRequest(
                name="Tpl", category="NET", description="Desc", rest_steps_template=[{bad_key: "x"}]
            )
        with pytest.raises(ValidationError):
            TemplateRenderPreviewRequest(variables={bad_key: "x"})
        with pytest.raises(ValidationError):
            NotificationChannelCreateRequest(name="Hook", channel_type="GENERIC_WEBHOOK", config={bad_key: "x"})
        with pytest.raises(ValidationError):
            McpJsonRpcRequest(id=1, method="tools/call", params={"arguments": {"payload": {bad_key: "x"}}})

    # Verify _RESERVED_FIREWALL_FIELDS (chain/action/disabled) still stripped cleanly without 422
    fw_ok = FirewallRuleUpdateRequest(
        comment="keep",
        extra_params={"chain": "input", "action": "drop", "disabled": True, "log-prefix": "G13"},
    )
    assert api_fw._build_firewall_patch_data(fw_ok) == {"comment": "keep", "log-prefix": "G13"}

    # Verify handle_propose_network_change rejects reserved internal keys directly
    mcp_db = AsyncMock()
    mcp_r_res = MagicMock()
    mcp_r_res.scalar_one_or_none.return_value = router_obj
    mcp_db.execute = AsyncMock(return_value=mcp_r_res)
    for bad_key in ("rosgrid_deferred_op", "mcp_tool", "__encrypted_fields__"):
        with pytest.raises(HTTPException) as exc_mcp_prop:
            await handle_propose_network_change(
                mcp_db,
                tid,
                maker_id,
                {"tid": str(tid), "sub": str(maker_id), "rol": SystemRoleEnum.SERVICE_ACCOUNT.value, "all_r": True},
                {
                    "router_id": str(rid),
                    "ros_path": "/ip/firewall/filter",
                    "http_method": "POST",
                    "payload": {"chain": "forward", bad_key: "evil"},
                },
            )
        assert exc_mcp_prop.value.status_code == 422


@pytest.mark.asyncio
async def test_g13_removes_legacy_l2_bulk_heuristic_while_preserving_explicit_bulk() -> None:
    tid = uuid.uuid4()
    maker_id = uuid.uuid4()
    checker_id = uuid.uuid4()
    rid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="CCR-G13-Bulk")
    perm = UserRouterPermission(
        tenant_id=tid,
        user_id=maker_id,
        router_id=rid,
        can_read=True,
        can_write_layer2=True,
        can_bulk_edit_l2=True,
    )

    fake_redis = FakeAsyncRedis()
    await fake_redis.hset(f"rg:{tid}:features", mapping={"enforce_maker_checker": "1", "auto_safemode_enforced": "0"})
    await fake_redis.set(
        f"rg:{tid}:rbac:{SystemRoleEnum.SUPPORT_L3.value}",
        json.dumps(
            {
                "WEBFIG_L2_UNIVERSAL": "MAKER_CHECKER",
                "WEBFIG_L2_BULK_OPS": "MAKER_CHECKER",
                "CRITICAL_NETWORK_ACTIONS": "MAKER_CHECKER",
            }
        ),
    )

    maker_claims = {
        "tid": str(tid),
        "sub": str(maker_id),
        "rol": SystemRoleEnum.SUPPORT_L3.value,
        "all_r": True,
        "preferred_username": "l3_g13_maker",
    }
    checker_claims = {
        "tid": str(tid),
        "sub": str(checker_id),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "all_r": True,
        "preferred_username": "admin_g13_checker",
    }

    mock_app, ros_state = _make_stateful_ros_mock_app()
    ros_state["ip/firewall/filter"] = [{".id": "*1", "chain": "forward", "action": "accept"}]
    stored: list[ApprovalRequest] = []

    def _maker_db() -> AsyncMock:
        db = AsyncMock()
        perm_res = MagicMock()
        perm_res.scalar_one_or_none.return_value = perm
        dup_res = MagicMock()
        dup_res.scalars.return_value.all.return_value = []
        db.execute = AsyncMock(side_effect=[perm_res, dup_res])
        db.add = MagicMock(side_effect=lambda obj: stored.append(obj))
        db.commit = AsyncMock()
        return db

    with (
        patch("src.api.v1.webfig_layer2._get_user_perm", AsyncMock(return_value=perm)),
        patch(
            "src.api.v1.webfig_layer2.get_router_and_client",
            AsyncMock(side_effect=lambda *_a, **_k: (router_obj, _make_asgi_ros_client(mock_app))),
        ),
        patch("src.api.v1.webfig_common.publish_maker_checker_event", AsyncMock()),
        patch("src.api.deps.get_redis_client", return_value=fake_redis),
    ):
        # 1. PATCH update_resource with {"action": "remove", "item_ids": ["*1"]} must NOT trigger _execute_deferred_l2_bulk
        res_upd = await api_l2.update_resource(
            router_id=rid,
            ros_path="ip/firewall/filter",
            item_id="*1",
            payload=DynamicLayer2WriteRequest(
                attributes={"action": "remove", "item_ids": ["*1"]}, enable_safemode=False
            ),
            request=MagicMock(),
            claims=maker_claims,
            db=_maker_db(),
        )
        assert isinstance(res_upd, JSONResponse) and res_upd.status_code == 202

        # 2. Explicit execute_bulk_operation still tags signed rosgrid_deferred_op="webfig_l2_bulk"
        res_bulk = await api_l2.execute_bulk_operation(
            router_id=rid,
            ros_path="ip/firewall/filter",
            payload=DynamicLayer2BulkRequest(action="remove", item_ids=["*1"], enable_safemode=False),
            request=MagicMock(),
            claims=maker_claims,
            db=_maker_db(),
        )
        assert isinstance(res_bulk, JSONResponse) and res_bulk.status_code == 202

    assert len(stored) == 2
    assert "rosgrid_deferred_op" not in stored[0].request_payload
    assert stored[1].request_payload.get("rosgrid_deferred_op") == "webfig_l2_bulk"
    assert "__rosgrid_dispatch_sig__" in stored[1].request_payload

    req_http = MagicMock()
    req_http.client.host = "127.0.0.1"
    for idx, app_row in enumerate(stored):
        app_db = AsyncMock()
        app_db.get = AsyncMock(return_value=app_row)
        with (
            patch(
                "src.api.v1.approvals.get_router_and_client",
                AsyncMock(side_effect=lambda *_a, **_k: (router_obj, _make_asgi_ros_client(mock_app))),
            ),
            patch("src.api.v1.approvals.invalidate_webfig_cache", AsyncMock()),
            patch("src.api.v1.approvals.publish_maker_checker_event", AsyncMock()),
            patch("src.api.v1.approvals.get_redis_client", return_value=fake_redis),
            patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_audit,
        ):
            resp = await api_approvals.approve_request(
                approval_id=app_row.id,
                payload=ApproveRequestPayload(review_comment=f"Approve case {idx}"),
                request=req_http,
                claims=checker_claims,
                db=app_db,
            )
        assert resp.status == ApprovalStatusEnum.APPROVED_AND_EXECUTED.value
        assert "rosgrid_deferred_op" not in resp.request_payload
        assert "__rosgrid_dispatch_sig__" not in resp.request_payload
        mock_audit.assert_awaited_once()
        assert mock_audit.await_args is not None
        assert "__rosgrid_dispatch_sig__" not in mock_audit.await_args.kwargs["after_state"]

    # update_resource executed PATCH /ip/firewall/filter/*1 verbatim (not DELETE /*1/*1)
    assert ("PATCH", "/ip/firewall/filter/*1", {"action": "remove", "item_ids": ["*1"]}) in ros_state["requests"]
    assert ("DELETE", "/ip/firewall/filter/*1/*1", {}) not in ros_state["requests"]
    # execute_bulk_operation executed DELETE /ip/firewall/filter/*1
    assert ("DELETE", "/ip/firewall/filter/*1", {}) in ros_state["requests"]


@pytest.mark.asyncio
async def test_g13_defense_in_depth_blocks_forged_approval_dispatch_and_cross_router_escalation() -> None:
    tid = uuid.uuid4()
    maker_id = uuid.uuid4()
    checker_id = uuid.uuid4()
    router_a_id = uuid.uuid4()
    router_b_id = uuid.uuid4()
    router_a = Router(id=router_a_id, tenant_id=tid, display_name="Router-A")

    checker_claims = {
        "tid": str(tid),
        "sub": str(checker_id),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "all_r": True,
        "preferred_username": "admin_g13",
    }
    now_utc = datetime.now(UTC)

    forged_cases: list[tuple[str, str, CriticalActionTypeEnum, uuid.UUID | None, dict[str, Any]]] = [
        # 1. Forged MCP PoE upgrade inside PUT /ip/address targeting Router-B
        (
            "PUT",
            "/ip/address",
            CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            router_a_id,
            {
                "address": "192.0.2.10/24",
                "mcp_tool": "rosgrid_execute_poe_aware_upgrade",
                "router_ids": [str(router_b_id)],
            },
        ),
        # 2. Forged MCP PoE upgrade even with matching path/action_type but without valid HMAC signature
        (
            "POST",
            "/system/package/update/install",
            CriticalActionTypeEnum.BULK_MULTI_ROUTER_EXECUTION,
            router_a_id,
            {
                "mcp_tool": "rosgrid_execute_poe_aware_upgrade",
                "router_ids": [str(router_b_id)],
                "__rosgrid_dispatch_sig__": "0" * 64,
            },
        ),
        # 3. Forged MCP PPPoE reconnect inside PUT /ip/firewall/filter
        (
            "PUT",
            "/ip/firewall/filter",
            CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
            router_a_id,
            {
                "chain": "forward",
                "mcp_tool": "rosgrid_reconnect_pppoe_client",
                "pppoe_username": "victim",
            },
        ),
        # 4. Forged MCP subscriber isolation inside PUT /ip/address
        (
            "PUT",
            "/ip/address",
            CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            router_a_id,
            {
                "mcp_tool": "rosgrid_isolate_subscriber",
                "subscriber_device_id": str(uuid.uuid4()),
            },
        ),
        # 5. Forged L2 bulk inside PUT /ip/firewall/filter
        (
            "PUT",
            "/ip/firewall/filter",
            CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
            router_a_id,
            {
                "rosgrid_deferred_op": "webfig_l2_bulk",
                "action": "remove",
                "item_ids": ["*1"],
            },
        ),
        # 6. Forged Wi-Fi quick_setup even on matching path without HMAC signature
        (
            "POST",
            "/interface/wifi/quick-setup",
            CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            router_a_id,
            {
                "rosgrid_deferred_op": "wifi_quick_setup",
                "corporate_ssid": "RogueCorp",
                "corporate_passphrase": "Password123!",
            },
        ),
        # 7. Forged BULK_MULTI_ROUTER_EXECUTION on non-bulk path
        (
            "POST",
            "/ip/address",
            CriticalActionTypeEnum.BULK_MULTI_ROUTER_EXECUTION,
            router_a_id,
            {"address": "192.0.2.50/24"},
        ),
    ]

    mock_app, ros_state = _make_stateful_ros_mock_app()
    req_http = MagicMock()
    req_http.client.host = "127.0.0.1"

    with (
        patch(
            "src.api.v1.approvals.get_router_and_client",
            AsyncMock(return_value=(router_a, _make_asgi_ros_client(mock_app))),
        ),
        patch("src.api.v1.bulk_and_updates._resolve_upgrade_stages", AsyncMock()) as mock_upg_stages,
        patch("src.api.v1.webfig_layer2._execute_bulk_on_client", AsyncMock()) as mock_l2_bulk,
        patch("src.api.v1.wifi._execute_quick_setup_wifi", AsyncMock()) as mock_wifi_qs,
    ):
        for method, path, act_type, r_id_val, forged_payload in forged_cases:
            forged_row = ApprovalRequest(
                id=uuid.uuid4(),
                tenant_id=tid,
                router_id=r_id_val,
                action_type=act_type,
                status=ApprovalStatusEnum.PENDING,
                summary="Forged request",
                requester_justification="Forged",
                ros_rest_method=method,
                ros_rest_path=path,
                request_payload=dict(forged_payload),
                requested_by=maker_id,
                expires_at=now_utc + timedelta(hours=1),
                created_at=now_utc,
            )
            db = AsyncMock()
            db.get = AsyncMock(return_value=forged_row)
            with pytest.raises(HTTPException) as exc_app:
                await api_approvals.approve_request(
                    approval_id=forged_row.id,
                    payload=ApproveRequestPayload(review_comment="Should reject forged"),
                    request=req_http,
                    claims=checker_claims,
                    db=db,
                )
            assert exc_app.value.status_code == 403

            # Direct _execute_approval_lifecycle call also refuses without calling RouterOS
            if "mcp_tool" in forged_payload or "rosgrid_deferred_op" in forged_payload:
                ev_action, st_code = await api_approvals._execute_approval_lifecycle(
                    _make_asgi_ros_client(mock_app),
                    forged_row,
                    now_utc,
                    claims=checker_claims,
                    db=db,
                    tenant_id=tid,
                    checker_user_id=checker_id,
                )
                assert st_code == 500
                assert ev_action == "MAKER_CHECKER_EXECUTION_FAILED"
                assert forged_row.status == ApprovalStatusEnum.APPROVED_EXECUTION_FAILED

    mock_upg_stages.assert_not_awaited()
    mock_l2_bulk.assert_not_awaited()
    mock_wifi_qs.assert_not_awaited()
    assert ros_state["requests"] == []

    # Verify _execute_deferred_operation no longer sets keep_dot_id from "mcp_tool" and strips reserved keys
    client_mock = AsyncMock()
    req_dot_id = ApprovalRequest(
        tenant_id=tid,
        router_id=router_a_id,
        requested_by=maker_id,
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        summary="POST check",
        ros_rest_method="POST",
        ros_rest_path="/ip/address",
        request_payload={".id": "*99", "mcp_tool": "rosgrid_reconnect_pppoe_client", "comment": "safe"},
        status=ApprovalStatusEnum.PENDING,
    )

    async def _passthrough(client: Any, menu: str, action: str, coro_fn: Any, **_kw: Any) -> Any:
        return await coro_fn()

    with patch("src.api.v1.approvals.execute_safe_mutation", side_effect=_passthrough):
        await api_approvals._execute_deferred_operation(client_mock, req_dot_id)
    client_mock.post.assert_awaited_once_with("/ip/address", {"comment": "safe"})


# ============================================================================
# G14: RouterOS REST .id Path Traversal in Maker-Checker Deferred Dispatch
# ============================================================================


@pytest.mark.asyncio
async def test_g14_strips_dot_id_and_id_across_l2_and_firewall_maker_checker() -> None:
    from src.api.v1 import webfig_firewall as api_fw
    from src.schemas.webfig_firewall import FirewallRuleCreateRequest, FirewallRuleUpdateRequest

    tid = uuid.uuid4()
    maker_id = uuid.uuid4()
    checker_id = uuid.uuid4()
    rid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="CCR-G14")
    perm = UserRouterPermission(
        tenant_id=tid,
        user_id=maker_id,
        router_id=rid,
        can_read=True,
        can_write_layer2=True,
        can_write_layer1=True,
    )

    fake_redis = FakeAsyncRedis()
    await fake_redis.hset(f"rg:{tid}:features", mapping={"enforce_maker_checker": "1", "auto_safemode_enforced": "0"})
    await fake_redis.set(
        f"rg:{tid}:rbac:{SystemRoleEnum.SUPPORT_L3.value}",
        json.dumps({"WEBFIG_L2_UNIVERSAL": "MAKER_CHECKER", "CRITICAL_NETWORK_ACTIONS": "MAKER_CHECKER"}),
    )

    maker_claims = {
        "tid": str(tid),
        "sub": str(maker_id),
        "rol": SystemRoleEnum.SUPPORT_L3.value,
        "all_r": True,
        "preferred_username": "l3_g14_maker",
    }
    checker_claims = {
        "tid": str(tid),
        "sub": str(checker_id),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "all_r": True,
        "preferred_username": "admin_g14_checker",
    }

    mock_app, ros_state = _make_stateful_ros_mock_app()
    ros_state["ip/firewall/filter"] = [{".id": "*1", "chain": "forward", "action": "accept"}]
    ros_state["interface"] = [{".id": "ether1", "name": "ether1", "mtu": 1500}]
    stored: list[ApprovalRequest] = []

    def _maker_db() -> AsyncMock:
        db = AsyncMock()
        perm_res = MagicMock()
        perm_res.scalar_one_or_none.return_value = perm
        dup_res = MagicMock()
        dup_res.scalars.return_value.all.return_value = []
        db.execute = AsyncMock(side_effect=[perm_res, dup_res])
        db.add = MagicMock(side_effect=lambda obj: stored.append(obj))
        db.commit = AsyncMock()
        return db

    traversal_dot_id = "../../../user/*1"
    traversal_eth = "../../user/*1"

    with (
        patch("src.api.v1.webfig_layer2._get_user_perm", AsyncMock(return_value=perm)),
        patch(
            "src.api.v1.webfig_layer2.get_router_and_client",
            AsyncMock(side_effect=lambda *_a, **_k: (router_obj, _make_asgi_ros_client(mock_app))),
        ),
        patch(
            "src.api.v1.webfig_firewall.get_router_and_client",
            AsyncMock(side_effect=lambda *_a, **_k: (router_obj, _make_asgi_ros_client(mock_app))),
        ),
        patch("src.api.v1.webfig_common.publish_maker_checker_event", AsyncMock()),
        patch("src.api.deps.get_redis_client", return_value=fake_redis),
    ):
        # 1. L2 update_resource via DynamicLayer2WriteRequest
        r1 = await api_l2.update_resource(
            router_id=rid,
            ros_path="ip/firewall/filter",
            item_id="*1",
            payload=DynamicLayer2WriteRequest(
                attributes={".id": traversal_dot_id, "id": "../user/*2", "group": "full", "comment": "l2-model"},
                enable_safemode=False,
            ),
            request=MagicMock(),
            claims=maker_claims,
            db=_maker_db(),
        )
        # 2. L2 update_resource via raw dict with non-* named ID (interface/ether1)
        r2 = await api_l2.update_resource(
            router_id=rid,
            ros_path="interface",
            item_id="ether1",
            payload={
                "attributes": {".id": traversal_eth, "ID": "../user/*3", "comment": "l2-dict"},
                "enable_safemode": False,
            },
            request=MagicMock(),
            claims=maker_claims,
            db=_maker_db(),
        )
        # 3. L2 create_resource via DynamicLayer2WriteRequest
        r3 = await api_l2.create_resource(
            router_id=rid,
            ros_path="ip/firewall/filter",
            payload=DynamicLayer2WriteRequest(
                attributes={".id": traversal_dot_id, "chain": "forward", "action": "accept", "comment": "l2-create"},
                enable_safemode=False,
            ),
            request=MagicMock(),
            claims=maker_claims,
            db=_maker_db(),
        )
        # 4. Firewall update_rule via extra_params
        r4 = await api_fw.update_rule(
            router_id=rid,
            proto="ip",
            table_type="filter",
            rule_id="*1",
            payload=FirewallRuleUpdateRequest(
                comment="fw-upd",
                extra_params={".id": traversal_dot_id, "id": "../user/*4", "group": "full"},
            ),
            claims=maker_claims,
            db=_maker_db(),
        )
        # 5. Firewall create_rule via extra_params
        r5 = await api_fw.create_rule(
            router_id=rid,
            proto="ip",
            table_type="filter",
            payload=FirewallRuleCreateRequest(
                chain="forward",
                action="accept",
                comment="fw-create",
                extra_params={".id": traversal_dot_id, "id": "../user/*5"},
            ),
            claims=maker_claims,
            db=_maker_db(),
        )

    for res_202 in (r1, r2, r3, r4, r5):
        assert isinstance(res_202, JSONResponse) and res_202.status_code == 202
    assert len(stored) == 5
    for row in stored:
        assert ".id" not in row.request_payload
        assert "id" not in row.request_payload
        assert "ID" not in row.request_payload

    req_http = MagicMock()
    req_http.client.host = "127.0.0.1"
    for row in stored:
        app_db = AsyncMock()
        app_db.get = AsyncMock(return_value=row)
        with (
            patch(
                "src.api.v1.approvals.get_router_and_client",
                AsyncMock(side_effect=lambda *_a, **_k: (router_obj, _make_asgi_ros_client(mock_app))),
            ),
            patch("src.api.v1.approvals.invalidate_webfig_cache", AsyncMock()),
            patch("src.api.v1.approvals.publish_maker_checker_event", AsyncMock()),
            patch("src.api.v1.approvals.get_redis_client", return_value=fake_redis),
            patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_audit,
        ):
            resp = await api_approvals.approve_request(
                approval_id=row.id,
                payload=ApproveRequestPayload(review_comment="Approve sanitized G14"),
                request=req_http,
                claims=checker_claims,
                db=app_db,
            )
        assert resp.status == ApprovalStatusEnum.APPROVED_AND_EXECUTED.value
        mock_audit.assert_awaited_once()
        assert mock_audit.await_args is not None
        assert ".id" not in mock_audit.await_args.kwargs["after_state"]

    dispatched_paths = [req_path for _, req_path, _ in ros_state["requests"]]
    assert all("/user" not in p for p in dispatched_paths)
    assert ("PATCH", "/ip/firewall/filter/*1", {"group": "full", "comment": "l2-model"}) in ros_state["requests"]
    assert ("PATCH", "/interface/ether1", {"comment": "l2-dict"}) in ros_state["requests"]
    assert ("PATCH", "/ip/firewall/filter/*1", {"comment": "fw-upd", "group": "full"}) in ros_state["requests"]


@pytest.mark.asyncio
async def test_g14_execute_deferred_operation_blocks_dot_id_traversal_and_preserves_run_script() -> None:
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    maker_id = uuid.uuid4()
    client_mock = AsyncMock()

    async def _passthrough(
        _client: Any = None, _menu: str = "", _action: str = "", coro_fn: Any = None, **_kw: Any
    ) -> Any:
        return await coro_fn()

    bad_cases: list[tuple[str, str, dict[str, Any]]] = [
        ("PATCH", "/ip/firewall/filter/*1", {".id": "../../../user/*1", "group": "full"}),
        ("PATCH", "/ip/firewall/filter/*1", {".id": "*99", "comment": "override"}),
        ("PATCH", "/interface/ether1", {".id": "../../user/*1", "comment": "x"}),
        ("DELETE", "/ip/firewall/filter/*1", {".id": "../user/*1"}),
        ("POST", "/system/script/run", {".id": "../../../user/*1"}),
        ("PATCH", "/ip/firewall/../../../user/*1", {"group": "full"}),
        ("PATCH", "/ip/service/*1?foo=bar", {"port": 8443}),
        ("DELETE", "/ip/service/*1#frag", {}),
    ]

    with patch("src.api.v1.approvals.execute_safe_mutation", side_effect=_passthrough):
        for method, rest_path, payload in bad_cases:
            bad_req = ApprovalRequest(
                tenant_id=tid,
                router_id=rid,
                requested_by=maker_id,
                action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
                summary="G14 traversal",
                ros_rest_method=method,
                ros_rest_path=rest_path,
                request_payload=payload,
                status=ApprovalStatusEnum.PENDING,
            )
            with pytest.raises(ValueError):
                await api_approvals._execute_deferred_operation(client_mock, bad_req)

        client_mock.patch.assert_not_awaited()
        client_mock.delete.assert_not_awaited()
        client_mock.post.assert_not_awaited()

        # Named L1 delete must not double-append ID
        named_del = ApprovalRequest(
            tenant_id=tid,
            router_id=rid,
            requested_by=maker_id,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            summary="Named VLAN delete",
            ros_rest_method="DELETE",
            ros_rest_path="/interface/vlan/vlan10",
            request_payload={".id": "vlan10"},
            status=ApprovalStatusEnum.PENDING,
        )
        await api_approvals._execute_deferred_operation(client_mock, named_del)
        client_mock.delete.assert_awaited_once_with("/interface/vlan/vlan10")

        # G10 legitimate run_script POST still forwards {".id": "*1"}
        run_req = ApprovalRequest(
            tenant_id=tid,
            router_id=rid,
            requested_by=maker_id,
            action_type=CriticalActionTypeEnum.BACKUP_RESTORE_OR_CUSTOM_SCRIPT,
            summary="Run script G10",
            ros_rest_method="POST",
            ros_rest_path="/system/script/run",
            request_payload={".id": "*1"},
            status=ApprovalStatusEnum.PENDING,
        )
        await api_approvals._execute_deferred_operation(client_mock, run_req)
        client_mock.post.assert_awaited_once_with("/system/script/run", {".id": "*1"})


# ============================================================================
# G15: Path Param Validation Across L1 WebFig & Wi-Fi + Firewall Audit Fix
# ============================================================================


@pytest.mark.asyncio
async def test_g15_l1_webfig_and_wifi_reject_path_traversal_and_query_injection_over_http(
    async_client: AsyncClient,
) -> None:
    from src.core.dispatch_security import validate_ros_item_id
    from src.db.session import get_tenant_db_session

    for valid_id in ("*1", "*1A", "ether1", "sfp-sfpplus1", "admin@isp", "bridge-lan", "192.0.2.1", "2001:db8::1"):
        assert validate_ros_item_id(valid_id) == valid_id

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="CCR-G15")

    admin_claims = {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "all_r": True,
        "preferred_username": "admin_g15",
    }

    fake_redis = FakeAsyncRedis()
    await fake_redis.hset(
        f"rg:{tid}:features",
        mapping={"enforce_maker_checker": "0", "auto_safemode_enforced": "0", "capsman_wifi_enabled": "1"},
    )

    fake_db = AsyncMock()
    r_res = MagicMock()
    r_res.scalar_one_or_none.return_value = router_obj
    fake_db.execute = AsyncMock(return_value=r_res)

    ros_guard = AsyncMock(side_effect=AssertionError("RouterOS client should never be reached on invalid item_id"))
    hdrs = {"Authorization": "Bearer g15-unit"}

    probes: list[tuple[str, str, dict[str, Any] | None]] = [
        ("PATCH", f"/api/v1/routers/{rid}/webfig/ip/services/%2E%2E", {"port": 8443}),
        ("PATCH", f"/api/v1/routers/{rid}/webfig/ip/services/*1%3Ffoo=bar", {"port": 8443}),
        ("PATCH", f"/api/v1/routers/{rid}/webfig/firewall/ip/filter/*1%3Fdisabled=false", {"comment": "x"}),
        ("DELETE", f"/api/v1/routers/{rid}/webfig/firewall/ip/filter/*1%23frag", None),
        ("PATCH", f"/api/v1/routers/{rid}/webfig/firewall/ip/address-lists/%2E%2E", {"comment": "x"}),
        ("DELETE", f"/api/v1/routers/{rid}/webfig/firewall/connections/*1%3Ffoo=bar", None),
        ("PATCH", f"/api/v1/routers/{rid}/webfig/system/users/%2E%2E", {"comment": "x"}),
        ("POST", f"/api/v1/routers/{rid}/webfig/system/scripts/*1%23frag/run", None),
        ("PATCH", f"/api/v1/routers/{rid}/webfig/interfaces/%2E%2E", {"comment": "x"}),
        ("PATCH", f"/api/v1/routers/{rid}/webfig/ipv6/addresses/*1%3Fx=1", {"comment": "x"}),
        ("DELETE", f"/api/v1/routers/{rid}/webfig/ppp/active/*1%23x", None),
        ("PATCH", f"/api/v1/routers/{rid}/webfig/queues/simple/%2E%2E", {"comment": "x"}),
        ("PATCH", f"/api/v1/routers/{rid}/webfig/routing/tables/*1%3Ffoo=1", {"comment": "x"}),
        ("DELETE", f"/api/v1/wifi/clients/{rid}/*1%23frag", None),
    ]

    app.dependency_overrides[get_current_user_claims] = lambda: admin_claims
    app.dependency_overrides[get_tenant_db_session] = lambda: fake_db
    try:
        with (
            patch("src.api.deps.get_redis_client", return_value=fake_redis),
            patch("src.redis_layer.idempotency.get_redis_client", return_value=fake_redis),
            patch("src.api.deps._load_user_overrides_from_db", AsyncMock(return_value={})),
            patch("src.api.v1.webfig_ip.get_router_and_client", ros_guard),
            patch("src.api.v1.webfig_firewall.get_router_and_client", ros_guard),
            patch("src.api.v1.webfig_system_tools.get_router_and_client", ros_guard),
            patch("src.api.v1.webfig_interfaces.get_router_and_client", ros_guard),
            patch("src.api.v1.webfig_ipv6.get_router_and_client", ros_guard),
            patch("src.api.v1.webfig_ppp.get_router_and_client", ros_guard),
            patch("src.api.v1.webfig_queues.get_router_and_client", ros_guard),
            patch("src.api.v1.webfig_routing.get_router_and_client", ros_guard),
            patch("src.api.v1.wifi.get_router_and_client", ros_guard),
        ):
            for method, url, body in probes:
                req_hdrs = {**hdrs, "Idempotency-Key": str(uuid.uuid4())} if method != "GET" else hdrs
                resp = await async_client.request(method, url, headers=req_hdrs, json=body)
                assert resp.status_code == 400, f"Expected 400 for {method} {url}, got {resp.status_code}: {resp.text}"
                assert "Idempotency-Key" not in resp.text
        ros_guard.assert_not_awaited()
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)


@pytest.mark.asyncio
async def test_g15_webfig_firewall_update_address_list_audit_metadata() -> None:
    from src.api.v1 import webfig_firewall as api_fw
    from src.schemas.webfig_firewall import AddressListUpdateRequest

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="CCR-G15-FW")
    admin_claims = {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "all_r": True,
        "preferred_username": "admin_fw_audit",
    }

    fake_redis = FakeAsyncRedis()
    await fake_redis.hset(f"rg:{tid}:features", mapping={"enforce_maker_checker": "0", "auto_safemode_enforced": "0"})
    mock_app, ros_state = _make_stateful_ros_mock_app()
    ros_state["ip/firewall/address-list"] = [
        {".id": "*5", "list": "blocked", "address": "203.0.113.5", "comment": "old"}
    ]

    db = AsyncMock()
    db.commit = AsyncMock()

    with (
        patch(
            "src.api.v1.webfig_firewall.get_router_and_client",
            AsyncMock(return_value=(router_obj, _make_asgi_ros_client(mock_app))),
        ),
        patch("src.api.v1.webfig_firewall.get_redis_client", return_value=fake_redis),
        patch("src.api.v1.webfig_firewall.invalidate_webfig_cache", AsyncMock()),
        patch("src.redis_layer.client.get_redis_client", return_value=fake_redis),
        patch("src.api.deps.get_redis_client", return_value=fake_redis),
        patch("src.core.audit.write_audit_log", make_asserting_audit_mock()) as audit_mock,
    ):
        res = await api_fw.update_address_list(
            router_id=rid,
            proto="ip",
            item_id="*5",
            payload=AddressListUpdateRequest(comment="updated-entry"),
            claims=admin_claims,
            db=db,
        )

    assert isinstance(res, dict)
    audit_mock.assert_awaited_once()
    assert audit_mock.await_args is not None
    kwargs = audit_mock.await_args.kwargs
    assert kwargs["event_action"] == "FIREWALL_ADDRESS_LIST_UPDATED"
    assert kwargs["ros_rest_method"] == "PATCH"
    assert kwargs["ros_rest_endpoint"] == "/rest/ip/firewall/address-list/*5"
    assert kwargs["after_state"] == {"comment": "updated-entry"}
    assert isinstance(kwargs["before_state"], dict) and kwargs["before_state"].get(".id") == "*5"


# ============================================================================
# G16: WebFig L2 /%2E/ Dot-Segment Bypass & Critical Classification
# ============================================================================


@pytest.mark.asyncio
async def test_g16_webfig_l2_blocks_dot_segments_and_classifies_critical_paths(
    async_client: AsyncClient,
) -> None:
    from src.db.session import get_tenant_db_session
    from src.rbac.checker import classify_critical_mikrotik_operation

    assert (
        classify_critical_mikrotik_operation("POST", "/rest/system/./reboot", {})
        == CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN
    )
    assert (
        classify_critical_mikrotik_operation("POST", "/rest/system/%2E/reboot", {})
        == CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN
    )
    assert (
        classify_critical_mikrotik_operation("PATCH", "/rest/ip/./service/*1", {})
        == CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE
    )
    assert (
        classify_critical_mikrotik_operation("PUT", "/rest/system/./scheduler", {})
        == CriticalActionTypeEnum.BACKUP_RESTORE_OR_CUSTOM_SCRIPT
    )
    assert (
        classify_critical_mikrotik_operation("PATCH", "/rest/./user/*1", {})
        == CriticalActionTypeEnum.ROUTER_INTERNAL_USER_CHANGE
    )

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="CCR-G16")
    l3_claims = {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.SUPPORT_L3.value,
        "all_r": True,
        "preferred_username": "noc_l3_g16",
    }

    fake_redis = FakeAsyncRedis()
    await fake_redis.hset(
        f"rg:{tid}:features",
        mapping={"enforce_maker_checker": "0", "auto_safemode_enforced": "0"},
    )
    fake_db = AsyncMock()
    r_res = MagicMock()
    r_res.scalar_one_or_none.return_value = router_obj
    fake_db.execute = AsyncMock(return_value=r_res)

    ros_guard = AsyncMock(side_effect=AssertionError("RouterOS client should never be called on L2 dot-segment bypass"))
    hdrs = {"Authorization": "Bearer g16-unit"}

    probes: list[tuple[str, str, dict[str, Any] | None, int]] = [
        ("POST", f"/api/v1/routers/{rid}/webfig/layer2/command/system/%2E/reboot", {"action": ""}, 400),
        (
            "PATCH",
            f"/api/v1/routers/{rid}/webfig/layer2/resource/ip/%2E/service/*1",
            {"attributes": {"disabled": "true"}},
            400,
        ),
        (
            "POST",
            f"/api/v1/routers/{rid}/webfig/layer2/resource/system/%2E/scheduler",
            {"attributes": {"name": "evil"}},
            400,
        ),
        (
            "POST",
            f"/api/v1/routers/{rid}/webfig/layer2/resource/system/%2E/script",
            {"attributes": {"name": "evil"}},
            400,
        ),
        (
            "POST",
            f"/api/v1/routers/{rid}/webfig/layer2/bulk/ip/%2E/service",
            {"action": "disable", "item_ids": ["*1"]},
            400,
        ),
        ("GET", f"/api/v1/routers/{rid}/webfig/layer2/resource/ip/%2E/service", None, 400),
        ("GET", f"/api/v1/routers/{rid}/webfig/layer2/resource/system/%EF%BC%8E/reboot", None, 400),
        ("GET", f"/api/v1/routers/{rid}/webfig/layer2/resource/rest/user", None, 403),
    ]

    app.dependency_overrides[get_current_user_claims] = lambda: l3_claims
    app.dependency_overrides[get_tenant_db_session] = lambda: fake_db
    try:
        with (
            patch("src.api.deps.get_redis_client", return_value=fake_redis),
            patch("src.api.v1.webfig_layer2.get_router_and_client", ros_guard),
        ):
            for method, url, body, expected_status in probes:
                req_hdrs = {**hdrs, "Idempotency-Key": str(uuid.uuid4())} if method != "GET" else hdrs
                resp = await async_client.request(method, url, headers=req_hdrs, json=body)
                assert resp.status_code == expected_status, (
                    f"Expected {expected_status} for {method} {url}, got {resp.status_code}: {resp.text}"
                )
                assert "Idempotency-Key" not in resp.text
        ros_guard.assert_not_awaited()
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)


# ============================================================================
# G17: Rogue DHCP Isolate Port interface_name Path Traversal Validation
# ============================================================================


@pytest.mark.asyncio
async def test_g17_isolate_rogue_port_rejects_path_traversal_vectors(
    async_client: AsyncClient,
) -> None:
    from pydantic import ValidationError

    from src.db.session import get_tenant_db_session

    rid = uuid.uuid4()
    tid = uuid.uuid4()
    uid = uuid.uuid4()

    valid_req = RogueDhcpIsolatePortRequest(router_id=rid, interface_name="ether1", reason="rogue")
    assert valid_req.interface_name == "ether1"

    bad_vectors = [
        "../user/*1",
        "%2E%2E",
        "ether1/sub",
        "ether1?disabled=false",
        "ether1#frag",
        "ether1\x00",
        "ether1\n",
        ".",
        "..",
        "\uff0e\uff0e/user/*1",
    ]
    for bad_iface in bad_vectors:
        with pytest.raises(ValidationError):
            RogueDhcpIsolatePortRequest(router_id=rid, interface_name=bad_iface, reason="rogue")

    l3_claims = {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.SUPPORT_L3.value,
        "all_r": True,
        "preferred_username": "noc_l3_g17",
    }
    router_obj = Router(id=rid, tenant_id=tid, display_name="SW-G17")
    fake_redis = FakeAsyncRedis()
    await fake_redis.hset(f"rg:{tid}:features", mapping={"rogue_dhcp_enabled": "1"})

    fake_db = AsyncMock()
    r_res = MagicMock()
    r_res.scalar_one_or_none.return_value = router_obj
    fake_db.execute = AsyncMock(return_value=r_res)

    ros_guard = AsyncMock(side_effect=AssertionError("RouterOS client should never be reached on bad interface_name"))
    hdrs = {"Authorization": "Bearer g17-unit"}

    app.dependency_overrides[get_current_user_claims] = lambda: l3_claims
    app.dependency_overrides[get_tenant_db_session] = lambda: fake_db
    try:
        with (
            patch("src.api.deps.get_redis_client", return_value=fake_redis),
            patch("src.api.v1.switching.get_router_and_client", ros_guard),
        ):
            for bad_iface in bad_vectors:
                resp = await async_client.post(
                    "/api/v1/switching/rogue-dhcp/isolate-port",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                    json={"router_id": str(rid), "interface_name": bad_iface, "reason": "rogue"},
                )
                assert resp.status_code == 422, f"Expected 422 for {bad_iface!r}, got {resp.status_code}: {resp.text}"

            # Defense-in-depth inside handler even if schema validation were bypassed
            unvalidated = RogueDhcpIsolatePortRequest.model_construct(
                router_id=rid, interface_name="../user/*1", reason="rogue"
            )
            with pytest.raises(HTTPException) as exc_400:
                await api_switching.isolate_rogue_port(
                    payload=unvalidated,
                    request=MagicMock(),
                    db=fake_db,
                    claims=l3_claims,
                )
            assert exc_400.value.status_code == 400
        ros_guard.assert_not_awaited()
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)


# ============================================================================
# G18 & Sweep: Bulk Step Endpoint, MCP Propose Path, Drift Revert, Client URL
# ============================================================================


@pytest.mark.asyncio
async def test_g18_and_sweep_reject_dot_segments_and_path_traversal() -> None:
    from src.services.compliance.drift_revert import apply_bridge_set, apply_ip_service_set
    from src.services.mcp_tools.approvals import _validate_propose_ros_path

    client_mock = AsyncMock()
    for bad_ep in (
        "./user/*1",
        "./system/reset-configuration",
        "./system/license",
        "ip\\..\\user/*1",
        "\uff0e/user/*1",
        "rest/user/*1",
    ):
        with pytest.raises(HTTPException) as exc_ep:
            api_bulk._validate_bulk_step_endpoint(bad_ep)
        assert exc_ep.value.status_code in (400, 403)

        with pytest.raises(HTTPException) as exc_step:
            await api_bulk._execute_single_step(
                client_mock,
                {"method": "PATCH", "endpoint": bad_ep, "payload": {"disabled": "true"}},
            )
        assert exc_step.value.status_code in (400, 403)

    assert api_bulk._validate_bulk_step_endpoint("/snmp/community/*0") == "snmp/community/*0"

    # Sweep: MCP propose path rest/ prefix & dot-segment bypasses
    with pytest.raises(HTTPException) as exc_mcp_rest:
        _validate_propose_ros_path("rest/user/*1")
    assert exc_mcp_rest.value.status_code == 403
    with pytest.raises(HTTPException) as exc_mcp_dot:
        _validate_propose_ros_path("system/./reboot")
    assert exc_mcp_dot.value.status_code == 400

    # Sweep: drift_revert target path validation
    client_mock.get = AsyncMock(return_value=[])
    with pytest.raises(ValueError):
        await apply_ip_service_set(client_mock, ["../user/*1"], {"disabled": "true"})
    with pytest.raises(ValueError):
        await apply_bridge_set(client_mock, ["../user/*1"], {"comment": "x"})

    # Sweep: MikrotikRestClient._build_url rejects dot segments & backslashes
    ros_client = MikrotikRestClient(host="198.51.100.10", username="api", password="pw")  # nosec B106
    assert ros_client._build_url("/ip/address") == "https://198.51.100.10:443/rest/ip/address"
    assert ros_client._build_url("file?name=bk.rsc") == "https://198.51.100.10:443/rest/file?name=bk.rsc"
    for bad_client_ep in ("system/./reboot", "../user/*1", "ip\\..\\user/*1", "system/%2e/reboot"):
        with pytest.raises(ValueError):
            ros_client._build_url(bad_client_ep)

    client_mock.patch.assert_not_awaited()
    client_mock.put.assert_not_awaited()
    client_mock.post.assert_not_awaited()
    client_mock.delete.assert_not_awaited()


# ============================================================================
# G19: WebFig L2 _compose_l2_item_path stripped_rest & bare "rest" Bypass Guard
# ============================================================================


@pytest.mark.asyncio
async def test_g19_webfig_l2_compose_item_path_blocks_rest_prefix_and_bare_rest(
    async_client: AsyncClient,
) -> None:
    from src.db.session import get_tenant_db_session

    for clean_p, item_id in (("rest", "user"), ("rest/ip", "service"), ("rest/rest/ip", "service")):
        with pytest.raises(HTTPException) as exc_direct:
            api_l2._compose_l2_item_path(clean_p, item_id)
        assert exc_direct.value.status_code == 403

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="CCR-G19")
    l3_claims = {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.SUPPORT_L3.value,
        "all_r": True,
        "preferred_username": "noc_l3_g19",
    }

    fake_redis = FakeAsyncRedis()
    await fake_redis.hset(
        f"rg:{tid}:features",
        mapping={"enforce_maker_checker": "0", "auto_safemode_enforced": "0"},
    )
    fake_db = AsyncMock()
    r_res = MagicMock()
    r_res.scalar_one_or_none.return_value = router_obj
    fake_db.execute = AsyncMock(return_value=r_res)

    ros_guard = AsyncMock(side_effect=AssertionError("RouterOS client should never be called on L2 rest/ bypass"))
    hdrs = {"Authorization": "Bearer g19-unit"}

    probes: list[tuple[str, str, dict[str, Any] | None]] = [
        (
            "PATCH",
            f"/api/v1/routers/{rid}/webfig/layer2/resource/rest/ip/service",
            {"attributes": {"disabled": "true"}},
        ),
        ("PATCH", f"/api/v1/routers/{rid}/webfig/layer2/resource/rest/user", {"attributes": {"disabled": "true"}}),
        ("DELETE", f"/api/v1/routers/{rid}/webfig/layer2/resource/rest/ip/service", None),
        (
            "PATCH",
            f"/api/v1/routers/{rid}/webfig/layer2/resource/rest/rest/ip/service",
            {"attributes": {"disabled": "true"}},
        ),
        (
            "POST",
            f"/api/v1/routers/{rid}/webfig/layer2/bulk/rest/ip",
            {"action": "disable", "item_ids": ["service"]},
        ),
        ("GET", f"/api/v1/routers/{rid}/webfig/layer2/resource/rest", None),
    ]

    app.dependency_overrides[get_current_user_claims] = lambda: l3_claims
    app.dependency_overrides[get_tenant_db_session] = lambda: fake_db
    try:
        with (
            patch("src.api.deps.get_redis_client", return_value=fake_redis),
            patch("src.redis_layer.idempotency.get_redis_client", return_value=fake_redis),
            patch("src.api.deps._load_user_overrides_from_db", AsyncMock(return_value={})),
            patch("src.api.v1.webfig_layer2.get_router_and_client", ros_guard),
        ):
            for method, url, body in probes:
                req_hdrs = {**hdrs, "Idempotency-Key": str(uuid.uuid4())} if method != "GET" else hdrs
                resp = await async_client.request(method, url, headers=req_hdrs, json=body)
                assert resp.status_code == 403, f"Expected 403 for {method} {url}, got {resp.status_code}: {resp.text}"
                assert "Idempotency-Key" not in resp.text
        ros_guard.assert_not_awaited()
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)


# ============================================================================
# G20: Cross-Subscriber Query-String Injection & Schema Validation
# ============================================================================


@pytest.mark.asyncio
async def test_g20_subscriber_schemas_and_queries_prevent_query_string_injection() -> None:
    from pydantic import ValidationError

    from src.api.v1 import field_ops as api_field_ops
    from src.models.ipam import CustomerService, CustomerServiceTypeEnum, ONUModeEnum
    from src.schemas.ipam import SubscriberDeviceCreate, SubscriberDeviceUpdate

    rid = uuid.uuid4()
    valid_create = SubscriberDeviceCreate(
        router_id=rid,
        endpoint_identifier="sub.01@isp.net",
        pppoe_username="user@isp.net",
        assigned_ipv4="10.0.0.1/24",
    )
    assert valid_create.endpoint_identifier == "sub.01@isp.net"
    assert valid_create.pppoe_username == "user@isp.net"
    assert valid_create.assigned_ipv4 == "10.0.0.1/24"

    valid_update = SubscriberDeviceUpdate(
        endpoint_identifier="host.local",
        pppoe_username="user@isp.net",
        assigned_ipv4="10.0.0.5",
    )
    assert valid_update.assigned_ipv4 == "10.0.0.5"

    bad_identifiers = [
        "x&name=SUB_victim",
        "y&disabled=false",
        "a=b",
        "a?b=1",
        "a#frag",
        "../user/*1",
        "a/b",
        "a\\b",
        "a%20b",
        ".hidden",
        "a b",
        "a\x00b",
        "x\uff06name=victim",
    ]
    for bad_val in bad_identifiers:
        with pytest.raises(ValidationError):
            SubscriberDeviceCreate(router_id=rid, endpoint_identifier=bad_val)
        with pytest.raises(ValidationError):
            SubscriberDeviceCreate(router_id=rid, pppoe_username=bad_val)
        with pytest.raises(ValidationError):
            SubscriberDeviceUpdate(endpoint_identifier=bad_val)
        with pytest.raises(ValidationError):
            SubscriberDeviceUpdate(pppoe_username=bad_val)

    for bad_ip in ("10.0.0.1&list=OTHER", "10.0.0.1?foo=bar", "not-an-ip", "2001:db8::1"):
        with pytest.raises(ValidationError):
            SubscriberDeviceCreate(router_id=rid, assigned_ipv4=bad_ip)
        with pytest.raises(ValidationError):
            SubscriberDeviceUpdate(assigned_ipv4=bad_ip)

    captured_requests: list[tuple[str, str, list[tuple[str, str]]]] = []

    def _mock_transport_handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append((request.method, request.url.path, list(request.url.params.multi_items())))
        if request.url.path.endswith("/rest/ip/firewall/address-list") and request.method == "GET":
            return httpx.Response(200, json=[{".id": "*AL1", "address": "10.20.30.40"}])
        if request.url.path.endswith("/rest/queue/simple") and request.method == "GET":
            return httpx.Response(200, json=[{".id": "*Q1", "name": "SUB_x&name=SUB_victim"}])
        if request.url.path.endswith("/rest/ppp/active") and request.method == "GET":
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={})

    real_client = MikrotikRestClient(
        host="198.51.100.10",
        username="api",
        password="pw",  # nosec B106
        use_ssl=False,
    )
    real_client._client = httpx.AsyncClient(transport=httpx.MockTransport(_mock_transport_handler))
    real_client._owns_client = True

    tid = uuid.uuid4()
    sid = uuid.uuid4()
    prof_id = uuid.uuid4()
    claims = {
        "tid": str(tid),
        "sub": str(uuid.uuid4()),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "admin_g20",
    }
    prof = BandwidthProfile(
        id=prof_id,
        tenant_id=tid,
        name="100M",
        rate_down_kbps=100000,
        rate_up_kbps=50000,
        burst_down_kbps=0,
        burst_up_kbps=0,
        burst_threshold_down_kbps=0,
        burst_threshold_up_kbps=0,
        burst_time_seconds=8,
        priority=4,
    )
    dev = SubscriberDevice(
        id=sid,
        tenant_id=tid,
        router_id=rid,
        endpoint_identifier="x&name=SUB_victim",
        assigned_ipv4="10.20.30.40",
        bandwidth_profile_id=prof_id,
        status="ACTIVE",
    )
    dev.bandwidth_profile = prof

    db_mock = AsyncMock()
    res_dev = MagicMock()
    res_dev.scalar_one_or_none.return_value = dev
    res_prof = MagicMock()
    res_prof.scalar_one_or_none.return_value = prof

    async def _no_safemode(**kwargs: Any) -> Any:
        return await kwargs["coro_fn"]()

    with (
        patch("src.api.v1.network_services.get_router_and_client", AsyncMock(return_value=(MagicMock(), real_client))),
        patch("src.api.v1.network_services.intercept_maker_checker_if_needed", AsyncMock(return_value=None)),
        patch("src.api.v1.network_services.execute_safe_mutation", AsyncMock(side_effect=_no_safemode)),
        patch("src.api.v1.network_services.write_audit_log", make_asserting_audit_mock()) as mock_g20_audit,
        patch("src.api.v1.network_services.publish_network_service_event", AsyncMock()),
    ):
        db_mock.execute = AsyncMock(return_value=res_dev)
        await api_network_services._execute_isolate_network_service(
            service_id=sid,
            idempotency_key=str(uuid.uuid4()),
            db=db_mock,
            claims=claims,
        )
        await real_client.close()
        real_client._client = httpx.AsyncClient(transport=httpx.MockTransport(_mock_transport_handler))
        dev.status = CustomerServiceStatusEnum.SUSPENDED
        await api_network_services._execute_restore_network_service(
            service_id=sid,
            idempotency_key=str(uuid.uuid4()),
            db=db_mock,
            claims=claims,
        )
        await real_client.close()
        real_client._client = httpx.AsyncClient(transport=httpx.MockTransport(_mock_transport_handler))
        db_mock.execute = AsyncMock(side_effect=[res_dev, res_prof])
        from src.schemas.network_services import ChangeRateLimitRequest

        await api_network_services._execute_change_network_service_rate_limit(
            service_id=sid,
            payload=ChangeRateLimitRequest(bandwidth_profile_id=prof_id),
            idempotency_key=str(uuid.uuid4()),
            db=db_mock,
            claims=claims,
        )
        await real_client.close()
        assert mock_g20_audit.await_count == 3
        assert mock_g20_audit.await_args.kwargs["actor_username"] == "admin_g20"

    real_client._client = httpx.AsyncClient(transport=httpx.MockTransport(_mock_transport_handler))
    svc_probe = CustomerService(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        endpoint_identifier="x&name=admin_pppoe",
        service_type=CustomerServiceTypeEnum.PPPOE,
        onu_mode=ONUModeEnum.ROUTER,
    )
    await api_field_ops._probe_session_details(real_client, svc_probe)
    await real_client.close()

    queue_queries = [
        items for method, path, items in captured_requests if method == "GET" and path == "/rest/queue/simple"
    ]
    assert len(queue_queries) == 3
    for q_items in queue_queries:
        assert q_items == [("name", "SUB_x&name=SUB_victim")]

    addr_queries = [
        items
        for method, path, items in captured_requests
        if method == "GET" and path == "/rest/ip/firewall/address-list"
    ]
    assert len(addr_queries) == 2
    for a_items in addr_queries:
        assert a_items == [("list", "AISLADOS_TECNICO"), ("address", "10.20.30.40")]

    ppp_queries = [items for method, path, items in captured_requests if method == "GET" and path == "/rest/ppp/active"]
    assert ppp_queries == [[("name", "x&name=admin_pppoe")]]


# ============================================================================
# G21: NFKC(unquote(...)) Ordering in MikrotikRestClient & RBAC Checker
# ============================================================================


def test_g21_nfkc_after_unquote_blocks_encoded_fullwidth_dot_traversal() -> None:
    from src.rbac.checker import classify_critical_mikrotik_operation

    assert (
        classify_critical_mikrotik_operation("POST", "/rest/system/%EF%BC%8E/reboot", {})
        == CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN
    )
    assert (
        classify_critical_mikrotik_operation("PATCH", "/rest/ip/%EF%BC%8E/service/*1", {})
        == CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE
    )

    ros_client = MikrotikRestClient(host="198.51.100.10", username="api", password="pw")  # nosec B106
    for encoded_dot_path in ("system/%EF%BC%8E/reboot", "system/%EF%BC%8E%EF%BC%8E/user/*1"):
        with pytest.raises(ValueError):
            ros_client._build_url(encoded_dot_path)


# ============================================================================
# G22: Repeated 'rest/' Prefix & Bare 'rest' Rejection Across MCP, Bulk & Approvals
# ============================================================================


@pytest.mark.asyncio
async def test_g22_repeated_rest_prefixes_and_bare_rest_blocked_across_all_validators() -> None:
    from src.core.dispatch_security import _normalize_dispatch_path, strip_leading_rest_prefixes
    from src.db.session import get_tenant_db_session
    from src.services.mcp_tools.approvals import _validate_propose_ros_path

    assert strip_leading_rest_prefixes("/REST/rest/ip/firewall/filter/") == "ip/firewall/filter"
    assert _validate_propose_ros_path("rest/rest/ip/firewall/filter") == "/ip/firewall/filter"
    assert api_bulk._validate_bulk_step_endpoint("rest/rest/ip/firewall/filter") == "ip/firewall/filter"
    assert api_approvals._normalize_rest_path("rest/rest/ip/firewall/filter") == "ip/firewall/filter"
    assert _normalize_dispatch_path("rest/rest/ip/firewall/filter") == "ip/firewall/filter"

    forbidden_vectors = (
        "rest/rest/user/add",
        "rest/rest/system/reset-configuration",
        "rest/rest/system/license",
        "REST/rest/user",
        "rest/rest/user.export",
        "rest",
        "rest/rest",
        "/rest/",
    )
    for bad_path in forbidden_vectors:
        with pytest.raises(HTTPException) as exc_mcp:
            _validate_propose_ros_path(bad_path)
        assert exc_mcp.value.status_code == 403, f"MCP allowed {bad_path}: {exc_mcp.value}"

        with pytest.raises(HTTPException) as exc_bulk:
            api_bulk._validate_bulk_step_endpoint(bad_path)
        assert exc_bulk.value.status_code == 403, f"Bulk allowed {bad_path}: {exc_bulk.value}"

    for bare_rest in ("rest", "rest/rest", "/rest/", "rest/rest/"):
        with pytest.raises(ValueError):
            api_approvals._normalize_rest_path(bare_rest)
        with pytest.raises(ValueError):
            _normalize_dispatch_path(bare_rest)

    # Full MCP HTTP call with ros_path='rest/rest/user/add' must return 403 error and never persist ApprovalRequest
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="CCR-G22")
    mcp_claims = {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.SERVICE_ACCOUNT.value,
        "scope": "mcp_only",
        "all_r": True,
        "preferred_username": "mcp_agent_g22",
    }
    fake_db = AsyncMock()
    r_res = MagicMock()
    r_res.scalar_one_or_none.return_value = router_obj
    fake_db.execute = AsyncMock(return_value=r_res)

    async def _raise_if_called(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("No debe crearse ApprovalRequest en ruta prohibida")

    with (
        patch("src.api.v1.mcp.get_tenant_db_session", return_value=fake_db),
        patch("src.services.mcp_tools.approvals.create_mcp_approval_request", side_effect=_raise_if_called),
    ):
        app.dependency_overrides[get_current_user_claims] = lambda: mcp_claims
        app.dependency_overrides[get_tenant_db_session] = lambda: fake_db
        try:
            from src.services.mcp_tools.approvals import handle_propose_network_change

            for attack_path in (
                "rest/rest/user/add",
                "rest/rest/system/reset-configuration",
                "rest/rest/system/license",
                "REST/rest/user",
                "rest",
            ):
                with pytest.raises(HTTPException) as exc_handler:
                    await handle_propose_network_change(
                        db=fake_db,
                        tenant_id=tid,
                        user_id=uid,
                        claims=mcp_claims,
                        args={
                            "router_id": str(rid),
                            "http_method": "POST",
                            "ros_path": attack_path,
                            "payload": {"name": "backdoor_admin", "group": "full"},
                            "justification": "G22 adversarial test",
                        },
                    )
                assert exc_handler.value.status_code == 403
        finally:
            app.dependency_overrides.pop(get_current_user_claims, None)
            app.dependency_overrides.pop(get_tenant_db_session, None)

    fake_db.add.assert_not_called()
    fake_db.commit.assert_not_awaited()


# ============================================================================
# G23: Subscriber CSV Preview/Commit Validation & RouterOS Queue Script Escaping
# ============================================================================


@pytest.mark.asyncio
async def test_g23_subscriber_csv_commit_validation_preview_preservation_and_script_escaping(
    async_client: AsyncClient,
) -> None:
    from pydantic import ValidationError

    from src.db.session import get_tenant_db_session
    from src.schemas.ipam import SubscriberCsvRowPreview

    # 1. Schema validation: is_valid=True enforces strict rules; is_valid=False preserves preview rows
    bad_valid_cases: list[dict[str, Any]] = [
        {"endpoint_identifier": "CLI-1", "router_name": "R1", "service_status": "BOGUS_ENUM", "is_valid": True},
        {"endpoint_identifier": "A" * 65, "router_name": "R1", "service_status": "ACTIVE", "is_valid": True},
        {
            "endpoint_identifier": 'evil" /system reboot',
            "router_name": "R1",
            "service_status": "ACTIVE",
            "is_valid": True,
        },
        {
            "endpoint_identifier": "CLI-1",
            "router_name": "R1",
            "assigned_ipv4": "10.0.0.1/24",
            "service_status": "ACTIVE",
            "is_valid": True,
        },
        {
            "endpoint_identifier": "CLI-1",
            "router_name": "R1",
            "onu_mac_address": "NOT-A-MAC",
            "service_status": "ACTIVE",
            "is_valid": True,
        },
        {
            "endpoint_identifier": "CLI-1",
            "router_name": "R1",
            "box_port_number": 99,
            "service_status": "ACTIVE",
            "is_valid": True,
        },
        {
            "endpoint_identifier": "CLI-1",
            "router_name": "R1",
            "latitude": float("nan"),
            "longitude": -66.9,
            "service_status": "ACTIVE",
            "is_valid": True,
        },
    ]
    for bad_case in bad_valid_cases:
        with pytest.raises(ValidationError):
            SubscriberCsvRowPreview(row_number=2, **bad_case)

    invalid_preview = SubscriberCsvRowPreview(
        row_number=2,
        endpoint_identifier='bad"ep',
        router_name="R1",
        service_status="BOGUS_ENUM",
        is_valid=False,
        errors=["Identificador inválido"],
    )
    assert invalid_preview.is_valid is False

    # 2. HTTP dry-run & commit tests
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="OLT-G23", ros_identity="OLT-G23", api_base_url="10.0.0.1")
    existing_sub = SubscriberDevice(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        endpoint_identifier="CLI-EXISTING",
        device_serial="SN-EXISTING",
    )
    admin_claims = {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "all_r": True,
        "preferred_username": "admin_g23",
    }

    fake_redis = FakeAsyncRedis()
    await fake_redis.hset(f"rg:{tid}:features", mapping={"enforce_maker_checker": "0"})

    def _make_csv_db() -> AsyncMock:
        res_routers = MagicMock()
        res_routers.scalars.return_value.all.return_value = [router_obj]
        res_boxes = MagicMock()
        res_boxes.scalars.return_value.all.return_value = []
        res_subs = MagicMock()
        res_subs.scalars.return_value.all.return_value = [existing_sub]
        db_mock = AsyncMock()
        db_mock.execute = AsyncMock(side_effect=[res_routers, res_boxes, res_subs])
        db_mock.add = MagicMock()
        db_mock.flush = AsyncMock()
        db_mock.commit = AsyncMock()
        return db_mock

    hdrs = {"Authorization": "Bearer g23-unit"}
    app.dependency_overrides[get_current_user_claims] = lambda: admin_claims
    try:
        with (
            patch("src.api.deps.get_redis_client", return_value=fake_redis),
            patch("src.redis_layer.idempotency.get_redis_client", return_value=fake_redis),
            patch("src.api.deps._load_user_overrides_from_db", AsyncMock(return_value={})),
            patch("src.api.v1.subscribers.write_audit_log", make_asserting_audit_mock()) as mock_audit,
        ):
            # 2a. CSV dry-run with mixed valid + invalid rows (injection, >64, NaN, bad status) returns 200 without crashing
            csv_body = (
                "endpoint_identifier,onu_serial_number,onu_mac_address,assigned_ipv4,router_name,"
                "optical_box_name,box_port_number,latitude,longitude,service_status\n"
                "CLI-OK-01,HWTC00000001,AA:BB:CC:11:22:33,,OLT-G23,,1,10.48,-66.90,ACTIVE\n"
                'evil"ep,HWTC00000002,AA:BB:CC:11:22:34,,OLT-G23,,2,10.48,-66.90,ACTIVE\n'
                f"{'A' * 65},HWTC00000003,AA:BB:CC:11:22:35,,OLT-G23,,3,NaN,-66.90,BOGUS_ENUM\n"
            ).encode("utf-8")
            db_dry = _make_csv_db()
            app.dependency_overrides[get_tenant_db_session] = lambda: db_dry
            resp_dry = await async_client.post(
                "/api/v1/subscriber-devices/import-csv/dry-run",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                files={"file": ("subs.csv", csv_body, "text/csv")},
            )
            assert resp_dry.status_code == 200, resp_dry.text
            dry_data = resp_dry.json()
            assert dry_data["total_rows"] == 3
            assert dry_data["valid_rows_count"] == 1
            assert dry_data["invalid_rows_count"] == 2
            assert dry_data["can_proceed"] is False
            assert dry_data["rows"][1]["is_valid"] is False
            assert dry_data["rows"][2]["is_valid"] is False

            # 2b. JSON import-csv/commit rejects BOGUS_ENUM, >64 chars, injection with 422 (never 500 or 200)
            for bad_row in (
                {
                    "row_number": 2,
                    "endpoint_identifier": "CLI-BAD-ENUM",
                    "router_name": "OLT-G23",
                    "service_status": "BOGUS_ENUM",
                    "is_valid": True,
                },
                {
                    "row_number": 2,
                    "endpoint_identifier": 'evil" /system reboot # ' + ("A" * 60),
                    "router_name": "OLT-G23",
                    "service_status": "ACTIVE",
                    "is_valid": True,
                },
                {
                    "row_number": 2,
                    "endpoint_identifier": 'bad"ep$x',
                    "router_name": "OLT-G23",
                    "service_status": "ACTIVE",
                    "is_valid": True,
                },
            ):
                db_bad = _make_csv_db()
                app.dependency_overrides[get_tenant_db_session] = lambda db_b=db_bad: db_b
                resp_bad = await async_client.post(
                    "/api/v1/subscriber-devices/import-csv/commit",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                    json={"rows": [bad_row]},
                )
                assert resp_bad.status_code == 422, f"Expected 422, got {resp_bad.status_code}: {resp_bad.text}"

            # 2c. JSON import-csv/commit rejects duplicate endpoint_identifier with 409 Conflict (never 500)
            db_dup = _make_csv_db()
            app.dependency_overrides[get_tenant_db_session] = lambda: db_dup
            resp_dup = await async_client.post(
                "/api/v1/subscriber-devices/import-csv/commit",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={
                    "rows": [
                        {
                            "row_number": 2,
                            "endpoint_identifier": "CLI-EXISTING",
                            "router_name": "OLT-G23",
                            "service_status": "ACTIVE",
                            "is_valid": True,
                        }
                    ]
                },
            )
            assert resp_dup.status_code == 409, resp_dup.text

            # 2d. JSON import-csv/commit succeeds for valid row and emits WORM audit log
            db_ok = _make_csv_db()
            app.dependency_overrides[get_tenant_db_session] = lambda: db_ok
            resp_ok = await async_client.post(
                "/api/v1/subscriber-devices/import-csv/commit",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={
                    "rows": [
                        {
                            "row_number": 2,
                            "endpoint_identifier": "CLI-VALID-99",
                            "router_name": "OLT-G23",
                            "service_status": "ACTIVE",
                            "is_valid": True,
                        }
                    ]
                },
            )
            assert resp_ok.status_code == 200, resp_ok.text
            assert resp_ok.json()["imported_count"] == 1
            assert mock_audit.await_count == 1
            assert mock_audit.await_args.kwargs["event_action"] == "SUBSCRIBERS_CSV_BULK_IMPORTED"
            assert mock_audit.await_args.kwargs["actor_username"] == "admin_g23"

            # 3. mikrotik-queue-script escapes ", $, \, and strips control/newlines
            dev_id = uuid.uuid4()
            prof_id = uuid.uuid4()
            legacy_evil_dev = SubscriberDevice(
                id=dev_id,
                tenant_id=tid,
                router_id=rid,
                endpoint_identifier='cli1" /system reboot\n$x\\y',
                bandwidth_profile_id=prof_id,
            )
            prof_obj = BandwidthProfile(
                id=prof_id,
                tenant_id=tid,
                name="PLAN-50M",
                rate_down_kbps=50000,
                rate_up_kbps=50000,
                burst_down_kbps=0,
                burst_up_kbps=0,
                burst_threshold_down_kbps=0,
                burst_threshold_up_kbps=0,
                burst_time_seconds=8,
                priority=4,
                queue_type='pcq"bad$type\n',
            )
            res_d = MagicMock()
            res_d.scalar_one_or_none.return_value = legacy_evil_dev
            res_p = MagicMock()
            res_p.scalar_one_or_none.return_value = prof_obj
            db_script = AsyncMock()
            db_script.execute = AsyncMock(side_effect=[res_d, res_p])
            app.dependency_overrides[get_tenant_db_session] = lambda: db_script
            resp_script = await async_client.get(
                f"/api/v1/subscriber-devices/{dev_id}/mikrotik-queue-script",
                headers=hdrs,
            )
            assert resp_script.status_code == 200, resp_script.text
            cmd = resp_script.json()["command"]
            assert "\n" not in cmd
            assert 'name="SUB_cli1\\" /system reboot\\$x\\\\y"' in cmd
            assert 'target="cli1\\" /system reboot\\$x\\\\y"' in cmd
            assert 'queue="pcq\\"bad\\$type/pcq\\"bad\\$type"' in cmd
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)


# ============================================================================
# G24: OpticalBox CSV Preview/Commit Bounds, NaN/Inf Sanitization & Inventory Sibling
# ============================================================================


@pytest.mark.asyncio
async def test_g24_optical_boxes_csv_validation_nan_sanitization_and_inventory_sibling(
    async_client: AsyncClient,
) -> None:
    from datetime import date
    from decimal import Decimal

    from pydantic import ValidationError

    from src.db.session import get_tenant_db_session
    from src.models.ipam import OpticalBox
    from src.schemas.inventory import CsvCommitRowItem
    from src.schemas.ipam import OpticalBoxCreate, OpticalBoxCsvRowPreview, OpticalBoxUpdate

    # 1. Schema validation: OpticalBoxCsvRowPreview(is_valid=True) & OpticalBoxCreate reject bad bounds/enums
    rid = uuid.uuid4()
    bad_preview_cases: list[dict[str, Any]] = [
        {"box_code": "A" * 120, "router_name": "OLT-1", "latitude": 10.0, "longitude": -66.0, "is_valid": True},
        {"box_code": "   ", "router_name": "OLT-1", "latitude": 10.0, "longitude": -66.0, "is_valid": True},
        {
            "box_code": "NAP-1",
            "router_name": "OLT-1",
            "capacity_ports": -99,
            "latitude": 10.0,
            "longitude": -66.0,
            "is_valid": True,
        },
        {
            "box_code": "NAP-1",
            "router_name": "OLT-1",
            "splitter_ratio": "BOGUS" * 10,
            "latitude": 10.0,
            "longitude": -66.0,
            "is_valid": True,
        },
        {
            "box_code": "NAP-1",
            "router_name": "OLT-1",
            "installation_type": "BOGUS" * 15,
            "latitude": 10.0,
            "longitude": -66.0,
            "is_valid": True,
        },
        {
            "box_code": "NAP-1",
            "router_name": "OLT-1",
            "input_power_dbm": float("nan"),
            "latitude": 10.0,
            "longitude": -66.0,
            "is_valid": True,
        },
        {
            "box_code": "NAP-1",
            "router_name": "OLT-1",
            "input_power_dbm": -99.0,
            "latitude": 10.0,
            "longitude": -66.0,
            "is_valid": True,
        },
        {"box_code": "NAP-1", "router_name": "OLT-1", "latitude": 9999.0, "longitude": -66.0, "is_valid": True},
        {"box_code": "NAP-1", "router_name": "OLT-1", "latitude": 10.0, "longitude": float("inf"), "is_valid": True},
        {
            "box_code": "NAP-1",
            "router_name": "OLT-1",
            "latitude": 10.0,
            "longitude": -66.0,
            "physical_location": "X" * 256,
            "is_valid": True,
        },
    ]
    for bad_case in bad_preview_cases:
        with pytest.raises(ValidationError):
            OpticalBoxCsvRowPreview(row_number=2, **bad_case)

    with pytest.raises(ValidationError):
        OpticalBoxCreate(
            router_id=rid,
            box_code="A" * 65,
            capacity_ports=-1,
            splitter_ratio="BOGUS",
            installation_type="BOGUS",
            latitude=Decimal("10.0"),
            longitude=Decimal("-66.0"),
        )
    for bad_create_patch in (
        {"box_code": "   "},
        {"status": "BOGUS"},
        {"brand": "B" * 65},
        {"input_power_dbm": Decimal("-99.0")},
        {"latitude": Decimal("91.0")},
        {"longitude": Decimal("181.0")},
    ):
        base_create: dict[str, Any] = {
            "router_id": rid,
            "box_code": "NAP-C-1",
            "brand": "Huawei",
            "model": "FAT-16",
            "capacity_ports": 16,
            "splitter_ratio": "1:16",
            "installation_type": "POLE",
            "physical_location": "Poste 1",
            "input_power_dbm": Decimal("-18.0"),
            "latitude": Decimal("10.0"),
            "longitude": Decimal("-66.0"),
            "status": "ACTIVE",
        }
        base_create.update(bad_create_patch)
        with pytest.raises(ValidationError):
            OpticalBoxCreate(**base_create)

    ok_update = OpticalBoxUpdate(
        box_code="NAP-U-1",
        brand="ZTE",
        model="ODB-8",
        capacity_ports=8,
        splitter_ratio="1:8",
        installation_type="FACADE",
        physical_location="Fachada 2",
        input_power_dbm=Decimal("-16.5"),
        latitude=Decimal("10.5"),
        longitude=Decimal("-66.5"),
        status="MAINTENANCE",
    )
    assert ok_update.status == "MAINTENANCE"
    none_update = OpticalBoxUpdate()
    assert none_update.box_code is None
    for bad_upd_patch in (
        {"box_code": "   "},
        {"capacity_ports": 99},
        {"splitter_ratio": "BOGUS"},
        {"installation_type": "BOGUS"},
        {"physical_location": "L" * 256},
        {"input_power_dbm": Decimal("25.0")},
        {"latitude": Decimal("-95.0")},
        {"longitude": Decimal("185.0")},
        {"status": "BOGUS"},
    ):
        with pytest.raises(ValidationError):
            OpticalBoxUpdate(**bad_upd_patch)

    # Preview preservation when is_valid=False
    invalid_preview = OpticalBoxCsvRowPreview(
        row_number=2,
        box_code="NAP-BAD",
        router_name="OLT-1",
        capacity_ports=-5,
        splitter_ratio="INVALID",
        installation_type="INVALID",
        latitude=0.0,
        longitude=0.0,
        is_valid=False,
        errors=["Fila inválida"],
    )
    assert invalid_preview.is_valid is False

    # Sibling CsvCommitRowItem rejects overlength tag (>48) & whitespace-only display_name
    for bad_inv_patch in ({"tags": ["A" * 60]}, {"display_name": "   "}, {"network_role": "  "}):
        inv_payload: dict[str, Any] = {
            "display_name": "R-OK",
            "api_base_url": "https://203.0.113.10",
            "api_password": "test-g24-password",  # qa-secret-fixture-ok
            "physical_location": "Sede",
            "online_since_date": date(2026, 1, 1),
            "serial_number": "SN-OK",
        }
        inv_payload.update(bad_inv_patch)
        with pytest.raises(ValidationError):
            CsvCommitRowItem(**inv_payload)

    # 2. HTTP tests for optical-boxes dry-run & commit + inventory multipart commit
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    router_obj = Router(id=rid, tenant_id=tid, display_name="OLT-G24", ros_identity="OLT-G24", api_base_url="10.0.0.2")
    admin_claims = {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "all_r": True,
        "preferred_username": "admin_g24",
    }
    fake_redis = FakeAsyncRedis()
    await fake_redis.hset(f"rg:{tid}:features", mapping={"isp_module_enabled": "1", "enforce_maker_checker": "0"})

    def _make_box_db(existing: list[OpticalBox] | None = None) -> AsyncMock:
        res_routers = MagicMock()
        res_routers.scalars.return_value.all.return_value = [router_obj]
        res_boxes = MagicMock()
        res_boxes.scalars.return_value.all.return_value = existing or []
        db_mock = AsyncMock()
        db_mock.execute = AsyncMock(side_effect=[res_routers, res_boxes])

        def _add_side_effect(obj: Any) -> None:
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()

        db_mock.add = MagicMock(side_effect=_add_side_effect)
        db_mock.flush = AsyncMock()
        db_mock.commit = AsyncMock()
        db_mock.rollback = AsyncMock()
        return db_mock

    hdrs = {"Authorization": "Bearer g24-unit"}
    app.dependency_overrides[get_current_user_claims] = lambda: admin_claims
    try:
        with (
            patch("src.api.deps.get_redis_client", return_value=fake_redis),
            patch("src.redis_layer.idempotency.get_redis_client", return_value=fake_redis),
            patch("src.api.deps._load_user_overrides_from_db", AsyncMock(return_value={})),
            patch("src.api.v1.optical_boxes.write_audit_log", make_asserting_audit_mock()) as mock_box_audit,
        ):
            # 2a. dry-run with input_power_dbm="NaN", latitude="inf", duplicate box_code, invalid power/coords/location
            csv_body = (
                "box_code,router_name,capacity_ports,splitter_ratio,installation_type,"
                "input_power_dbm,latitude,longitude,physical_location\n"
                "NAP-G24-OK,OLT-G24,16,1:16,POLE,-18.5,10.48,-66.90,Poste 1\n"
                "NAP-G24-NAN,OLT-G24,16,1:16,POLE,NaN,10.48,-66.90,Poste 2\n"
                "NAP-G24-INF,OLT-G24,16,1:16,POLE,-18.5,inf,-66.90,Poste 3\n"
                f"NAP-G24-OK,,abc,1:16,POLE,not-a-num,,,{'X' * 256}\n"
                f"{'B' * 65},{'R' * 129},16,1:16,POLE,-18.5,bad,bad,Poste 5\n"
            ).encode("utf-8")
            db_dry = _make_box_db()
            app.dependency_overrides[get_tenant_db_session] = lambda: db_dry
            resp_dry = await async_client.post(
                "/api/v1/optical-boxes/import-csv/dry-run",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                files={"file": ("boxes.csv", csv_body, "text/csv")},
            )
            assert resp_dry.status_code == 200, resp_dry.text
            dry_data = resp_dry.json()
            assert dry_data["total_rows"] == 5
            assert dry_data["valid_rows_count"] == 1
            assert dry_data["invalid_rows_count"] == 4
            assert dry_data["can_proceed"] is False
            assert dry_data["rows"][1]["is_valid"] is False
            assert dry_data["rows"][1]["input_power_dbm"] is None
            assert any("Potencia óptica" in err for err in dry_data["rows"][1]["errors"])
            assert dry_data["rows"][2]["is_valid"] is False
            assert any("Coordenadas GPS" in err for err in dry_data["rows"][2]["errors"])
            assert dry_data["rows"][3]["is_valid"] is False
            assert dry_data["rows"][4]["is_valid"] is False

            # 2b. JSON commit rejects out-of-bounds/overlength/invalid enum payloads with 422
            bad_json_rows = [
                {
                    "row_number": 2,
                    "box_code": "A" * 120,
                    "router_name": "OLT-G24",
                    "capacity_ports": 16,
                    "splitter_ratio": "1:16",
                    "installation_type": "POLE",
                    "latitude": 10.48,
                    "longitude": -66.90,
                    "is_valid": True,
                },
                {
                    "row_number": 2,
                    "box_code": "NAP-NEG-CAP",
                    "router_name": "OLT-G24",
                    "capacity_ports": -99,
                    "splitter_ratio": "1:16",
                    "installation_type": "POLE",
                    "latitude": 10.48,
                    "longitude": -66.90,
                    "is_valid": True,
                },
                {
                    "row_number": 2,
                    "box_code": "NAP-BAD-SPLIT",
                    "router_name": "OLT-G24",
                    "capacity_ports": 16,
                    "splitter_ratio": "BOGUS" * 10,
                    "installation_type": "POLE",
                    "latitude": 10.48,
                    "longitude": -66.90,
                    "is_valid": True,
                },
                {
                    "row_number": 2,
                    "box_code": "NAP-BAD-INST",
                    "router_name": "OLT-G24",
                    "capacity_ports": 16,
                    "splitter_ratio": "1:16",
                    "installation_type": "BOGUS" * 15,
                    "latitude": 10.48,
                    "longitude": -66.90,
                    "is_valid": True,
                },
                {
                    "row_number": 2,
                    "box_code": "NAP-BAD-COORD",
                    "router_name": "OLT-G24",
                    "capacity_ports": 16,
                    "splitter_ratio": "1:16",
                    "installation_type": "POLE",
                    "latitude": 9999.0,
                    "longitude": 9999.0,
                    "is_valid": True,
                },
                {
                    "row_number": 2,
                    "box_code": "NAP-BAD-PWR",
                    "router_name": "OLT-G24",
                    "capacity_ports": 16,
                    "splitter_ratio": "1:16",
                    "installation_type": "POLE",
                    "input_power_dbm": -99.0,
                    "latitude": 10.48,
                    "longitude": -66.90,
                    "is_valid": True,
                },
            ]
            for bad_row in bad_json_rows:
                db_bad = _make_box_db()
                app.dependency_overrides[get_tenant_db_session] = lambda db_b=db_bad: db_b
                resp_bad = await async_client.post(
                    "/api/v1/optical-boxes/import-csv/commit",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                    json={"rows": [bad_row]},
                )
                assert resp_bad.status_code == 422, f"Expected 422, got {resp_bad.status_code}: {resp_bad.text}"

            # 2c. JSON commit rejects duplicate box_code within same batch with 409 Conflict
            dup_row = {
                "row_number": 2,
                "box_code": "NAP-DUP-BATCH",
                "router_name": "OLT-G24",
                "capacity_ports": 16,
                "splitter_ratio": "1:16",
                "installation_type": "POLE",
                "latitude": 10.48,
                "longitude": -66.90,
                "is_valid": True,
            }
            db_dup = _make_box_db()
            app.dependency_overrides[get_tenant_db_session] = lambda: db_dup
            resp_dup = await async_client.post(
                "/api/v1/optical-boxes/import-csv/commit",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={"rows": [dup_row, {**dup_row, "row_number": 3}]},
            )
            assert resp_dup.status_code == 409, resp_dup.text

            # 2d. JSON commit succeeds cleanly for valid row and records WORM audit
            db_ok = _make_box_db()
            app.dependency_overrides[get_tenant_db_session] = lambda: db_ok
            resp_ok = await async_client.post(
                "/api/v1/optical-boxes/import-csv/commit",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={
                    "rows": [
                        {
                            "row_number": 2,
                            "box_code": "NAP-G24-VALID",
                            "router_name": "OLT-G24",
                            "capacity_ports": 16,
                            "splitter_ratio": "1:16",
                            "installation_type": "POLE",
                            "input_power_dbm": -18.5,
                            "latitude": 10.48,
                            "longitude": -66.90,
                            "physical_location": "Poste G24",
                            "is_valid": True,
                        }
                    ]
                },
            )
            assert resp_ok.status_code == 200, resp_ok.text
            assert resp_ok.json()["imported_count"] == 1
            assert mock_box_audit.await_count == 1
            assert mock_box_audit.await_args.kwargs["event_action"] == "OPTICAL_BOXES_CSV_BULK_IMPORTED"
            assert mock_box_audit.await_args.kwargs["actor_username"] == "admin_g24"

            # 2d-extra. JSON commit rejects unknown router with 422 and maps IntegrityError to 409
            db_unk = _make_box_db()
            app.dependency_overrides[get_tenant_db_session] = lambda: db_unk
            resp_unk = await async_client.post(
                "/api/v1/optical-boxes/import-csv/commit",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={
                    "rows": [
                        {
                            "row_number": 2,
                            "box_code": "NAP-G24-UNK",
                            "router_name": "UNKNOWN-OLT",
                            "capacity_ports": 16,
                            "splitter_ratio": "1:16",
                            "installation_type": "POLE",
                            "latitude": 10.48,
                            "longitude": -66.90,
                            "is_valid": True,
                        }
                    ]
                },
            )
            assert resp_unk.status_code == 422, resp_unk.text

            from sqlalchemy.exc import IntegrityError

            db_race = _make_box_db()
            db_race.flush = AsyncMock(side_effect=IntegrityError("stmt", {}, Exception("uq_optical_boxes_tenant_code")))
            app.dependency_overrides[get_tenant_db_session] = lambda: db_race
            resp_race = await async_client.post(
                "/api/v1/optical-boxes/import-csv/commit",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={
                    "rows": [
                        {
                            "row_number": 2,
                            "box_code": "NAP-G24-RACE",
                            "router_name": "OLT-G24",
                            "capacity_ports": 16,
                            "splitter_ratio": "1:16",
                            "installation_type": "POLE",
                            "latitude": 10.48,
                            "longitude": -66.90,
                            "is_valid": True,
                        }
                    ]
                },
            )
            assert resp_race.status_code == 409, resp_race.text
            db_race.rollback.assert_awaited_once()

            # 2e. Inventory sibling: multipart CSV commit with out-of-range latitude returns 422 (not 500)
            inv_csv = (
                "display_name,api_base_url,api_username,api_password,physical_location,serial_number,latitude,longitude\n"
                "R-G24,https://203.0.113.20,rosgrid_api_admin,test-g24-pw,Sede,SN-G24,999.0,-66.9\n"
            ).encode("utf-8")
            res_serials = MagicMock()
            res_serials.scalars.return_value.all.return_value = []
            db_inv = AsyncMock()
            db_inv.execute = AsyncMock(return_value=res_serials)
            app.dependency_overrides[get_tenant_db_session] = lambda: db_inv
            with patch("src.api.v1.inventory._check_tenant_router_quota", AsyncMock(return_value=None)):
                resp_inv = await async_client.post(
                    "/api/v1/inventory/import-csv/commit",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                    files={"file": ("routers.csv", inv_csv, "text/csv")},
                )
            assert resp_inv.status_code == 422, resp_inv.text
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)


# ============================================================================
# G25: Cross-Tenant FK Ownership Checks & Clean IntegrityError Handling
# ============================================================================


@pytest.mark.asyncio
async def test_g25_cross_tenant_and_missing_fk_rejected_and_integrity_error_mapped() -> None:
    from datetime import datetime
    from types import SimpleNamespace

    from sqlalchemy.exc import IntegrityError

    from src.api.deps import get_current_user_claims
    from src.db.session import get_tenant_db_session
    from src.main import app
    from src.models.core import SystemRoleEnum
    from src.models.inventory import Router
    from src.models.ipam import CustomerServiceStatusEnum, CustomerServiceTypeEnum, ONUModeEnum, SubscriberDevice

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    dev_id = uuid.uuid4()
    claims = {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "admin_g25",
        "all_r": True,
    }
    hdrs = {"Authorization": "Bearer g25-dummy"}

    def _empty_result() -> MagicMock:
        r = MagicMock()
        r.scalar_one_or_none.return_value = None
        r.scalars.return_value.all.return_value = []
        return r

    def _row_result(row: Any) -> MagicMock:
        r = MagicMock()
        r.scalar_one_or_none.return_value = row
        r.scalars.return_value.all.return_value = [row]
        return r

    fake_router = Router(
        id=rid,
        tenant_id=tid,
        display_name="R-G25",
        api_base_url="https://203.0.113.25:443",
        api_port=443,
        network_role="EDGE_BGP",
        physical_location="NOC",
        serial_number="SN-G25",
    )
    fake_device = SubscriberDevice(
        id=dev_id,
        tenant_id=tid,
        router_id=rid,
        endpoint_identifier="sub-g25",
        service_type=CustomerServiceTypeEnum.PPPOE,
        onu_mode=ONUModeEnum.ROUTER,
        status=CustomerServiceStatusEnum.ACTIVE,
        last_reachability_status="ONLINE",
    )
    fake_svc = SimpleNamespace(id=uuid.uuid4(), tenant_id=tid, router_id=rid, endpoint_identifier="svc-g25")

    app.dependency_overrides[get_current_user_claims] = lambda: claims
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            # 1. ipam/prefixes missing vrf_id -> 404
            db_missing = AsyncMock()
            db_missing.add = MagicMock()
            db_missing.execute = AsyncMock(return_value=_empty_result())
            app.dependency_overrides[get_tenant_db_session] = lambda: db_missing
            r_pfx = await async_client.post(
                "/api/v1/ipam/prefixes",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={"vrf_id": str(uuid.uuid4()), "prefix": "100.64.50.0/24", "ip_family": "IPv4"},
            )
            assert r_pfx.status_code == 404, r_pfx.text

            # 1b. ipam/prefixes IntegrityError FK -> 422 with rollback
            db_fk_err = AsyncMock()
            db_fk_err.add = MagicMock()
            db_fk_err.execute = AsyncMock(side_effect=[_row_result(SimpleNamespace(id=uuid.uuid4())), _empty_result()])
            db_fk_err.commit = AsyncMock(side_effect=IntegrityError("stmt", {}, Exception("violates foreign key")))
            app.dependency_overrides[get_tenant_db_session] = lambda: db_fk_err
            r_pfx_fk = await async_client.post(
                "/api/v1/ipam/prefixes",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={"vrf_id": str(uuid.uuid4()), "prefix": "100.64.51.0/24", "ip_family": "IPv4"},
            )
            assert r_pfx_fk.status_code == 422, r_pfx_fk.text
            db_fk_err.rollback.assert_awaited_once()

            # 1c. field-ops/orders flush IntegrityError unique conflict -> 409 with rollback
            db_flush_err = AsyncMock()
            db_flush_err.add = MagicMock()
            db_flush_err.execute = AsyncMock(
                side_effect=[_row_result(fake_svc), _row_result(SimpleNamespace(id=uuid.uuid4()))]
            )
            db_flush_err.flush = AsyncMock(side_effect=IntegrityError("stmt", {}, Exception("duplicate key value")))
            app.dependency_overrides[get_tenant_db_session] = lambda: db_flush_err
            r_fo_dup = await async_client.post(
                "/api/v1/field-ops/orders",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={"customer_service_id": str(fake_svc.id), "assigned_tech_id": str(uuid.uuid4())},
            )
            assert r_fo_dup.status_code == 409, r_fo_dup.text
            db_flush_err.rollback.assert_awaited_once()

            # 2. ipam/addresses missing prefix_id -> 404
            app.dependency_overrides[get_tenant_db_session] = lambda: db_missing
            r_addr = await async_client.post(
                "/api/v1/ipam/addresses",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={"prefix_id": str(uuid.uuid4()), "address": "100.64.50.10/32", "ip_family": "IPv4"},
            )
            assert r_addr.status_code == 404, r_addr.text

            # 3. ipam/customer-services missing bandwidth_profile_id -> 404
            db_cs = AsyncMock()
            db_cs.add = MagicMock()
            db_cs.execute = AsyncMock(side_effect=[_row_result(fake_router), _empty_result(), _empty_result()])
            app.dependency_overrides[get_tenant_db_session] = lambda: db_cs
            r_cs = await async_client.post(
                "/api/v1/ipam/customer-services",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={
                    "router_id": str(rid),
                    "endpoint_identifier": "cs-g25",
                    "bandwidth_profile_id": str(uuid.uuid4()),
                },
            )
            assert r_cs.status_code == 404, r_cs.text

            # 4. subscriber-devices POST missing bandwidth_profile_id -> 404
            db_sub_post = AsyncMock()
            db_sub_post.add = MagicMock()
            db_sub_post.execute = AsyncMock(side_effect=[_row_result(fake_router), _empty_result(), _empty_result()])
            app.dependency_overrides[get_tenant_db_session] = lambda: db_sub_post
            r_sub_post = await async_client.post(
                "/api/v1/subscriber-devices",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={
                    "router_id": str(rid),
                    "endpoint_identifier": "sub-g25-bp",
                    "bandwidth_profile_id": str(uuid.uuid4()),
                },
            )
            assert r_sub_post.status_code == 404, r_sub_post.text

            # 5. subscriber-devices PATCH missing router_id / bandwidth_profile_id / optical_box_id -> 404
            for patch_body in (
                {"router_id": str(uuid.uuid4())},
                {"bandwidth_profile_id": str(uuid.uuid4())},
                {"ipv4_address_id": str(uuid.uuid4())},
                {"optical_box_id": str(uuid.uuid4())},
            ):
                db_sub_patch = AsyncMock()
                db_sub_patch.execute = AsyncMock(side_effect=[_row_result(fake_device), _empty_result()])
                app.dependency_overrides[get_tenant_db_session] = lambda _db=db_sub_patch: _db
                r_patch = await async_client.patch(
                    f"/api/v1/subscriber-devices/{dev_id}",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                    json=patch_body,
                )
                assert r_patch.status_code == 404, f"{patch_body}: {r_patch.text}"

            # 6. field-ops/orders missing assigned_tech_id -> 404
            db_fo = AsyncMock()
            db_fo.execute = AsyncMock(side_effect=[_row_result(fake_svc), _empty_result()])
            app.dependency_overrides[get_tenant_db_session] = lambda: db_fo
            r_fo = await async_client.post(
                "/api/v1/field-ops/orders",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={"customer_service_id": str(fake_svc.id), "assigned_tech_id": str(uuid.uuid4())},
            )
            assert r_fo.status_code == 404, r_fo.text

            # 7. field-ops/certify missing customer_service_id -> 404
            db_cert = AsyncMock()
            db_cert.execute = AsyncMock(side_effect=[_empty_result(), _empty_result()])
            app.dependency_overrides[get_tenant_db_session] = lambda: db_cert
            r_cert = await async_client.post(
                "/api/v1/field-ops/certify",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={"customer_service_id": str(uuid.uuid4()), "onu_scanned_serial": "SN-CERT-G25"},
            )
            assert r_cert.status_code == 404, r_cert.text

            # 8. maintenance/windows missing router_id -> 404
            app.dependency_overrides[get_tenant_db_session] = lambda: db_missing
            now = datetime.now(UTC)
            r_mw = await async_client.post(
                "/api/v1/maintenance/windows",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={
                    "title": "Ventana G25",
                    "reason": "Prueba FK cross-tenant",
                    "router_id": str(uuid.uuid4()),
                    "starts_at": now.isoformat(),
                    "ends_at": (now + timedelta(hours=1)).isoformat(),
                },
            )
            assert r_mw.status_code == 404, r_mw.text

            # 9. operations/bulk-jobs invalid UUID -> 422 & missing router_id -> 404
            r_bulk_bad = await async_client.post(
                "/api/v1/operations/bulk-jobs",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={"job_type": "TEMPLATE_ROLLOUT", "title": "Bulk Bad", "target_router_ids": ["not-a-uuid"]},
            )
            assert r_bulk_bad.status_code == 422, r_bulk_bad.text

            r_bulk_miss = await async_client.post(
                "/api/v1/operations/bulk-jobs",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={
                    "job_type": "TEMPLATE_ROLLOUT",
                    "title": "Bulk Missing",
                    "target_router_ids": [str(uuid.uuid4())],
                },
            )
            assert r_bulk_miss.status_code == 404, r_bulk_miss.text
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)


# ============================================================================
# G26: BandwidthProfile RouterOS CLI Script Injection & Schema Validation
# ============================================================================


@pytest.mark.asyncio
async def test_g26_bandwidth_profile_rejects_cli_injection_and_escapes_script() -> None:
    from pydantic import ValidationError

    from src.api.deps import get_current_user_claims
    from src.db.session import get_tenant_db_session
    from src.main import app
    from src.models.core import SystemRoleEnum
    from src.models.ipam import BandwidthProfile
    from src.schemas.ipam import BandwidthProfileCreate, BandwidthProfileUpdate

    for ok_name in ("Plan 10M", "pcq-download-default", "100M_FTTH", "Plan Básico 50/50 (Residencial)"):
        obj = BandwidthProfileCreate(
            name=ok_name, rate_down_kbps=10000, rate_up_kbps=5000, queue_type="pcq-download-default"
        )
        assert obj.name == ok_name

    for bad_str in (
        'bp-e62a" /system reboot #',
        'pcq" /user/add name=pwn #',
        "Plan; /system reboot",
        "Plan$inject",
        "Plan\\escape",
        "Plan\n/user/add",
        "Plan[find]",
        "Plan`id`",
    ):
        with pytest.raises(ValidationError):
            BandwidthProfileCreate(name=bad_str, rate_down_kbps=10000, rate_up_kbps=5000)
        with pytest.raises(ValidationError):
            BandwidthProfileCreate(name="Plan 10M", rate_down_kbps=10000, rate_up_kbps=5000, queue_type=bad_str)
        with pytest.raises(ValidationError):
            BandwidthProfileUpdate(name=bad_str)
        with pytest.raises(ValidationError):
            BandwidthProfileUpdate(queue_type=bad_str)

    assert BandwidthProfileUpdate(name=None, queue_type=None).name is None
    for empty_bad in (" ", "x", "x" * 65):
        with pytest.raises(ValidationError):
            BandwidthProfileCreate(name=empty_bad, rate_down_kbps=10000, rate_up_kbps=5000)
    with pytest.raises(ValidationError):
        BandwidthProfileCreate(name="Plan 10M", rate_down_kbps=10000, rate_up_kbps=5000, queue_type="   ")

    tid = uuid.uuid4()
    bp_id = uuid.uuid4()
    claims = {
        "tid": str(tid),
        "sub": str(uuid.uuid4()),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "admin_g26",
    }
    hdrs = {"Authorization": "Bearer g26-dummy"}
    legacy_bp = BandwidthProfile(
        id=bp_id,
        tenant_id=tid,
        name='bp-e62a" /system reboot $\n#',
        rate_down_kbps=10000,
        rate_up_kbps=5000,
        burst_down_kbps=0,
        burst_up_kbps=0,
        burst_threshold_down_kbps=0,
        burst_threshold_up_kbps=0,
        burst_time_seconds=8,
        priority=8,
        queue_type='pcq" /user/add\\$x',
    )
    res_bp = MagicMock()
    res_bp.scalar_one_or_none.return_value = legacy_bp
    db_mock = AsyncMock()
    db_mock.execute = AsyncMock(return_value=res_bp)

    app.dependency_overrides[get_current_user_claims] = lambda: claims
    app.dependency_overrides[get_tenant_db_session] = lambda: db_mock
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            r_bad_post = await async_client.post(
                "/api/v1/bandwidth-profiles",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={
                    "name": 'bp-e62a" /system reboot #',
                    "rate_down_kbps": 10000,
                    "rate_up_kbps": 5000,
                    "queue_type": 'pcq" /user/add name=pwn #',
                },
            )
            assert r_bad_post.status_code == 422, r_bad_post.text

            r_dup_patch = await async_client.patch(
                f"/api/v1/bandwidth-profiles/{bp_id}",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={"name": "Plan Duplicado"},
            )
            assert r_dup_patch.status_code == 409, r_dup_patch.text

            r_script = await async_client.get(
                f"/api/v1/bandwidth-profiles/{bp_id}/mikrotik-script",
                headers=hdrs,
            )
            assert r_script.status_code == 200, r_script.text
            body = r_script.json()
            for key in ("simple_queue_command", "queue_tree_download_command", "queue_tree_upload_command"):
                cmd = body[key]
                assert "\n" not in cmd
                assert '\\"' in cmd
                assert "\\$" in cmd
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)


# ============================================================================
# G27: Enum, Length & Integer Bounds Validation (Zero Unhandled 500s)
# ============================================================================


@pytest.mark.asyncio
async def test_g27_subscriber_enum_length_and_integer_bounds_validation() -> None:
    from decimal import Decimal

    from pydantic import ValidationError

    from src.api.deps import get_current_user_claims
    from src.db.session import get_tenant_db_session
    from src.main import app
    from src.models.core import SystemRoleEnum
    from src.schemas.ipam import SubscriberDeviceCreate, SubscriberDeviceUpdate

    rid = uuid.uuid4()
    valid = SubscriberDeviceCreate(
        router_id=rid,
        onu_mac_address="aa-bb-cc-dd-ee-ff",
        cpe_wifi_mac_address="1122.3344.5566",
        ipv6_delegated_prefix="2803:cafe:1::/48",
        optical_box_port=16,
        device_serial="  sn-123  ",
        rx_optical_power_dbm=Decimal("-18.5"),
        latitude=Decimal("10.48"),
        longitude=Decimal("-66.90"),
    )
    assert valid.onu_mac_address == "AA:BB:CC:DD:EE:FF"
    assert valid.cpe_wifi_mac_address == "11:22:33:44:55:66"
    assert valid.ipv6_delegated_prefix == "2803:cafe:1::/48"
    assert valid.device_serial == "sn-123"

    blank_opt = SubscriberDeviceUpdate(
        onu_mac_address="   ",
        cpe_wifi_mac_address="",
        ipv6_delegated_prefix="  ",
        device_serial="   ",
    )
    assert blank_opt.onu_mac_address is None
    assert blank_opt.cpe_wifi_mac_address is None
    assert blank_opt.ipv6_delegated_prefix is None
    assert blank_opt.device_serial is None

    for ctrl_bad in ("abc\x00def", "abc\ndef", "abc\x7fdef"):
        with pytest.raises(ValidationError):
            SubscriberDeviceUpdate(device_serial=ctrl_bad)
    for bad_dec in (Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")):
        with pytest.raises(ValidationError):
            SubscriberDeviceUpdate(rx_optical_power_dbm=bad_dec)
        with pytest.raises(ValidationError):
            SubscriberDeviceUpdate(latitude=bad_dec)

    from src.schemas.field_ops import FieldOrderUpdate
    from src.schemas.ipam import IPAMAddressUpdate, IPAMPrefixUpdate

    with pytest.raises(ValidationError):
        IPAMPrefixUpdate(default_child_prefix_len=999)
    with pytest.raises(ValidationError):
        IPAMAddressUpdate(mac_address="X" * 30)
    with pytest.raises(ValidationError):
        FieldOrderUpdate(onu_scanned_mac="X" * 30)

    for bad_kwargs in (
        {"optical_box_port": 0},
        {"optical_box_port": 999999},
        {"drop_cable_meters": -1},
        {"rx_optical_power_dbm": 99},
        {"latitude": 999},
        {"longitude": -181},
        {"onu_mac_address": "A" * 40},
        {"cpe_wifi_mac_address": "not-a-mac"},
        {"device_serial": "S" * 100},
        {"pon_port": "P" * 100},
        {"optical_box": "B" * 100},
        {"ipv6_delegated_prefix": "not-a-v6-prefix"},
    ):
        with pytest.raises(ValidationError):
            SubscriberDeviceCreate(router_id=rid, **bad_kwargs)
        with pytest.raises(ValidationError):
            SubscriberDeviceUpdate(**bad_kwargs)

    with pytest.raises(ValidationError):
        SubscriberDeviceUpdate(status="BOGUS")  # type: ignore[arg-type]

    tid = uuid.uuid4()
    claims = {
        "tid": str(tid),
        "sub": str(uuid.uuid4()),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "admin_g27",
    }
    hdrs = {"Authorization": "Bearer g27-dummy"}
    db_mock = AsyncMock()
    app.dependency_overrides[get_current_user_claims] = lambda: claims
    app.dependency_overrides[get_tenant_db_session] = lambda: db_mock
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            r_list = await async_client.get("/api/v1/subscriber-devices?status_filter=BOGUS", headers=hdrs)
            assert r_list.status_code == 422, r_list.text

            r_post = await async_client.post(
                "/api/v1/subscriber-devices",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={"router_id": str(rid), "endpoint_identifier": "sub-g27", "optical_box_port": 999999},
            )
            assert r_post.status_code == 422, r_post.text

            r_patch = await async_client.patch(
                f"/api/v1/subscriber-devices/{uuid.uuid4()}",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={"status": "BOGUS", "onu_mac_address": "X" * 40, "device_serial": "S" * 100},
            )
            assert r_patch.status_code == 422, r_patch.text
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)


# ============================================================================
# G28: OpticalBox PATCH Duplicate box_code -> 409 Conflict
# ============================================================================


@pytest.mark.asyncio
async def test_g28_optical_box_patch_duplicate_box_code_returns_409() -> None:
    from datetime import datetime
    from decimal import Decimal

    from sqlalchemy.exc import IntegrityError

    from src.api.deps import get_current_user_claims
    from src.db.session import get_tenant_db_session
    from src.main import app
    from src.models.core import SystemRoleEnum
    from src.models.ipam import OpticalBox

    tid = uuid.uuid4()
    box_id = uuid.uuid4()
    now = datetime.now(UTC)
    claims = {
        "tid": str(tid),
        "sub": str(uuid.uuid4()),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "admin_g28",
    }
    hdrs = {"Authorization": "Bearer g28-dummy"}
    box = OpticalBox(
        id=box_id,
        tenant_id=tid,
        router_id=uuid.uuid4(),
        box_code="NAP-G28-A",
        capacity_ports=16,
        splitter_ratio="1:16",
        installation_type="POLE",
        latitude=Decimal("10.480000"),
        longitude=Decimal("-66.900000"),
        status="ACTIVE",
        created_at=now,
        updated_at=now,
    )

    res_box = MagicMock()
    res_box.scalar_one_or_none.return_value = box
    res_dup = MagicMock()
    res_dup.scalar_one_or_none.return_value = uuid.uuid4()
    res_none = MagicMock()
    res_none.scalar_one_or_none.return_value = None
    res_cnt = MagicMock()
    res_cnt.scalar.return_value = 0

    app.dependency_overrides[get_current_user_claims] = lambda: claims
    try:
        transport = httpx.ASGITransport(app=app)
        with patch("src.api.v1.optical_boxes.write_audit_log", make_asserting_audit_mock()) as mock_box_audit:
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
                # 1. Duplicate box_code pre-check returns 409 Conflict
                db_dup = AsyncMock()
                db_dup.execute = AsyncMock(side_effect=[res_box, res_dup])
                app.dependency_overrides[get_tenant_db_session] = lambda: db_dup
                r_dup = await async_client.patch(
                    f"/api/v1/optical-boxes/{box_id}",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                    json={"box_code": "NAP-G28-B"},
                )
                assert r_dup.status_code == 409, r_dup.text

                # 2. Race condition IntegrityError on commit rolls back and returns 409 Conflict
                db_race = AsyncMock()
                db_race.execute = AsyncMock(side_effect=[res_box, res_none])
                db_race.commit = AsyncMock(
                    side_effect=IntegrityError("stmt", {}, Exception("uq_optical_boxes_tenant_code"))
                )
                app.dependency_overrides[get_tenant_db_session] = lambda: db_race
                r_race = await async_client.patch(
                    f"/api/v1/optical-boxes/{box_id}",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                    json={"box_code": "NAP-G28-RACE"},
                )
                assert r_race.status_code == 409, r_race.text
                db_race.rollback.assert_awaited_once()

                # 3. Valid rename succeeds with 200 and records WORM audit
                db_ok = AsyncMock()
                db_ok.execute = AsyncMock(side_effect=[res_box, res_none, res_cnt])
                app.dependency_overrides[get_tenant_db_session] = lambda: db_ok
                r_ok = await async_client.patch(
                    f"/api/v1/optical-boxes/{box_id}",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                    json={"box_code": "NAP-G28-RENAMED"},
                )
                assert r_ok.status_code == 200, r_ok.text
                assert r_ok.json()["box_code"] == "NAP-G28-RENAMED"
                assert mock_box_audit.await_count == 2
                assert mock_box_audit.await_args is not None
                assert mock_box_audit.await_args.kwargs["event_action"] == "OPTICAL_BOX_UPDATED"
                assert mock_box_audit.await_args.kwargs["actor_username"] == "admin_g28"
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)


# ============================================================================
# G29: Dual-Alias Short-Circuit Bypass on SubscriberDevice PATCH
# ============================================================================


@pytest.mark.asyncio
async def test_g29_subscriber_update_rejects_dual_alias_router_bypass() -> None:
    from datetime import datetime

    from src.api.deps import get_current_user_claims
    from src.db.session import get_tenant_db_session
    from src.main import app
    from src.models.core import SystemRoleEnum
    from src.models.ipam import (
        AuthBackendEnum,
        CustomerServiceStatusEnum,
        CustomerServiceTypeEnum,
        ONUModeEnum,
        SubscriberDevice,
    )

    now = datetime.now(UTC)
    tid = uuid.uuid4()
    dev_id = uuid.uuid4()
    orig_router_id = uuid.uuid4()
    valid_tenant_b_router = uuid.uuid4()
    cross_tenant_a_router = uuid.uuid4()
    claims = {
        "tid": str(tid),
        "sub": str(uuid.uuid4()),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "admin_g29",
        "all_r": True,
    }
    hdrs = {"Authorization": "Bearer g29-dummy"}

    def _make_device() -> SubscriberDevice:
        return SubscriberDevice(
            id=dev_id,
            tenant_id=tid,
            router_id=orig_router_id,
            endpoint_identifier="sub-g29",
            service_type=CustomerServiceTypeEnum.PPPOE,
            auth_backend=AuthBackendEnum.LOCAL_SECRET,
            onu_mode=ONUModeEnum.ROUTER,
            status=CustomerServiceStatusEnum.ACTIVE,
            last_reachability_status="ONLINE",
            created_at=now,
            updated_at=now,
        )

    def _result(row: Any) -> MagicMock:
        r = MagicMock()
        r.scalar_one_or_none.return_value = row
        r.scalar_one.return_value = row
        return r

    app.dependency_overrides[get_current_user_claims] = lambda: claims
    try:
        transport = httpx.ASGITransport(app=app)
        with (
            patch("src.api.v1.subscribers.DiagnosticGovernor.invalidate_cached_ping", AsyncMock()),
            patch("src.api.v1.subscribers.write_audit_log", make_asserting_audit_mock()) as mock_sub_audit,
        ):
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
                # 1. Conflicting bng_router_id (valid) + router_id (cross-tenant) -> 422, router_id untouched
                dev_conflict = _make_device()
                db_conflict = AsyncMock()
                db_conflict.execute = AsyncMock(side_effect=[_result(dev_conflict)])
                app.dependency_overrides[get_tenant_db_session] = lambda: db_conflict
                r_conflict = await async_client.patch(
                    f"/api/v1/subscriber-devices/{dev_id}",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                    json={"bng_router_id": str(valid_tenant_b_router), "router_id": str(cross_tenant_a_router)},
                )
                assert r_conflict.status_code == 422, r_conflict.text
                assert dev_conflict.router_id == orig_router_id

                # 2. Matching cross-tenant/missing bng_router_id & router_id -> 404, router_id untouched
                dev_xtenant = _make_device()
                db_xtenant = AsyncMock()
                db_xtenant.execute = AsyncMock(side_effect=[_result(dev_xtenant), _result(None)])
                app.dependency_overrides[get_tenant_db_session] = lambda: db_xtenant
                r_xtenant = await async_client.patch(
                    f"/api/v1/subscriber-devices/{dev_id}",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                    json={"bng_router_id": str(cross_tenant_a_router), "router_id": str(cross_tenant_a_router)},
                )
                assert r_xtenant.status_code == 404, r_xtenant.text
                assert dev_xtenant.router_id == orig_router_id

                # 3. Matching valid same-tenant bng_router_id & router_id -> 200 & audit verified
                dev_ok = _make_device()
                db_ok = AsyncMock()
                db_ok.execute = AsyncMock(
                    side_effect=[_result(dev_ok), _result(valid_tenant_b_router), _result(dev_ok)]
                )
                app.dependency_overrides[get_tenant_db_session] = lambda: db_ok
                r_ok = await async_client.patch(
                    f"/api/v1/subscriber-devices/{dev_id}",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                    json={"bng_router_id": str(valid_tenant_b_router), "router_id": str(valid_tenant_b_router)},
                )
                assert r_ok.status_code == 200, r_ok.text
                assert r_ok.json()["router_id"] == str(valid_tenant_b_router)
                assert dev_ok.router_id == valid_tenant_b_router
                assert mock_sub_audit.await_count == 1
                assert mock_sub_audit.await_args is not None
                assert mock_sub_audit.await_args.kwargs["event_action"] == "UPDATE_SUBSCRIBER_DEVICE"
                assert mock_sub_audit.await_args.kwargs["actor_username"] == "admin_g29"
                assert mock_sub_audit.await_args.kwargs["router_id"] == valid_tenant_b_router

                # 4. Explicit None paired with valid bng_router_id does not leak router_id=None into setattr
                dev_null_pair = _make_device()
                db_null_pair = AsyncMock()
                db_null_pair.execute = AsyncMock(
                    side_effect=[_result(dev_null_pair), _result(valid_tenant_b_router), _result(dev_null_pair)]
                )
                app.dependency_overrides[get_tenant_db_session] = lambda: db_null_pair
                r_null_pair = await async_client.patch(
                    f"/api/v1/subscriber-devices/{dev_id}",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                    json={"bng_router_id": str(valid_tenant_b_router), "router_id": None},
                )
                assert r_null_pair.status_code == 200, r_null_pair.text
                assert dev_null_pair.router_id == valid_tenant_b_router

                # 5. Explicit router_id=None leaves device.router_id untouched
                dev_null_only = _make_device()
                db_null_only = AsyncMock()
                db_null_only.execute = AsyncMock(side_effect=[_result(dev_null_only), _result(dev_null_only)])
                app.dependency_overrides[get_tenant_db_session] = lambda: db_null_only
                r_null_only = await async_client.patch(
                    f"/api/v1/subscriber-devices/{dev_id}",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                    json={"router_id": None},
                )
                assert r_null_only.status_code == 200, r_null_only.text
                assert dev_null_only.router_id == orig_router_id
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)


# ============================================================================
# G30: DELETE /inventory/routers/{id} RESTRICT FK 409 & Race Guard
# ============================================================================


@pytest.mark.asyncio
async def test_g30_delete_router_rejects_dependents_and_handles_restrict_race() -> None:
    from sqlalchemy.exc import IntegrityError

    from src.api.deps import get_current_user_claims
    from src.db.session import get_tenant_db_session
    from src.main import app
    from src.models.core import SystemRoleEnum
    from src.models.inventory import Router

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    claims = {
        "tid": str(tid),
        "sub": str(uuid.uuid4()),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "admin_g30",
        "all_r": True,
    }
    hdrs = {"Authorization": "Bearer g30-dummy"}

    def _router_obj() -> Router:
        return Router(
            id=rid,
            tenant_id=tid,
            display_name="r-g30",
            api_base_url="https://10.0.0.1",
            api_port=443,
            network_role="ACCESS",
            physical_location="POP-1",
            serial_number="SN-G30",
        )

    def _scalar_res(val: int) -> MagicMock:
        r = MagicMock()
        r.scalar.return_value = val
        return r

    app.dependency_overrides[get_current_user_claims] = lambda: claims
    try:
        transport = httpx.ASGITransport(app=app)
        with patch("src.api.v1.inventory.write_audit_log", make_asserting_audit_mock()) as mock_inv_audit:
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
                # 1. SubscriberDevice attached -> 409 Conflict
                db_sub = AsyncMock()
                db_sub.get = AsyncMock(return_value=_router_obj())
                db_sub.execute = AsyncMock(side_effect=[_scalar_res(2), _scalar_res(0), _scalar_res(0)])
                app.dependency_overrides[get_tenant_db_session] = lambda: db_sub
                r_sub = await async_client.delete(
                    f"/api/v1/inventory/routers/{rid}",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                )
                assert r_sub.status_code == 409, r_sub.text
                assert "abonado" in r_sub.json()["detail"].lower()
                db_sub.delete.assert_not_awaited()

                # 2. OpticalBox attached -> 409 Conflict
                db_box = AsyncMock()
                db_box.get = AsyncMock(return_value=_router_obj())
                db_box.execute = AsyncMock(side_effect=[_scalar_res(0), _scalar_res(1), _scalar_res(0)])
                app.dependency_overrides[get_tenant_db_session] = lambda: db_box
                r_box = await async_client.delete(
                    f"/api/v1/inventory/routers/{rid}",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                )
                assert r_box.status_code == 409, r_box.text
                assert "nap" in r_box.json()["detail"].lower()
                db_box.delete.assert_not_awaited()

                # 3. FiberCutIncident attached -> 409 Conflict
                db_inc = AsyncMock()
                db_inc.get = AsyncMock(return_value=_router_obj())
                db_inc.execute = AsyncMock(side_effect=[_scalar_res(0), _scalar_res(0), _scalar_res(1)])
                app.dependency_overrides[get_tenant_db_session] = lambda: db_inc
                r_inc = await async_client.delete(
                    f"/api/v1/inventory/routers/{rid}",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                )
                assert r_inc.status_code == 409, r_inc.text
                assert "incidente" in r_inc.json()["detail"].lower()
                db_inc.delete.assert_not_awaited()

                # 4. Concurrent RESTRICT FK race on commit -> 409 Conflict + rollback
                db_race = AsyncMock()
                db_race.get = AsyncMock(return_value=_router_obj())
                db_race.execute = AsyncMock(side_effect=[_scalar_res(0), _scalar_res(0), _scalar_res(0)])
                db_race.commit = AsyncMock(
                    side_effect=IntegrityError(
                        "DELETE",
                        {},
                        Exception('Key (id)=(...) is still referenced from table "optical_boxes".'),
                    )
                )
                app.dependency_overrides[get_tenant_db_session] = lambda: db_race
                r_race = await async_client.delete(
                    f"/api/v1/inventory/routers/{rid}",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                )
                assert r_race.status_code == 409, r_race.text
                db_race.rollback.assert_awaited_once()

                # 5. Clean delete with 0 dependents -> 204 & WORM audit
                db_ok = AsyncMock()
                db_ok.get = AsyncMock(return_value=_router_obj())
                db_ok.execute = AsyncMock(side_effect=[_scalar_res(0), _scalar_res(0), _scalar_res(0)])
                app.dependency_overrides[get_tenant_db_session] = lambda: db_ok
                r_ok = await async_client.delete(
                    f"/api/v1/inventory/routers/{rid}",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                )
                assert r_ok.status_code == 204, r_ok.text
                db_ok.delete.assert_awaited_once()
                assert mock_inv_audit.await_count >= 1
                assert mock_inv_audit.await_args is not None
                assert mock_inv_audit.await_args.kwargs["event_action"] == "ROUTER_DELETED"
                assert mock_inv_audit.await_args.kwargs["actor_username"] == "admin_g30"
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)


# ============================================================================
# G31: IPAM next-available Skips DEPRECATED Rows & Handles Unique Race
# ============================================================================


@pytest.mark.asyncio
async def test_g31_ipam_next_available_skips_deprecated_and_handles_race() -> None:
    from sqlalchemy.exc import IntegrityError

    from src.api.deps import get_current_user_claims
    from src.db.session import get_tenant_db_session
    from src.main import app
    from src.models.core import SystemRoleEnum
    from src.models.ipam import IPAddressStatusEnum, IPAMPrefix, IPFamilyEnum

    tid = uuid.uuid4()
    pid = uuid.uuid4()
    claims = {
        "tid": str(tid),
        "sub": str(uuid.uuid4()),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "admin_g31",
        "all_r": True,
    }
    hdrs = {"Authorization": "Bearer g31-dummy"}
    pfx_29 = IPAMPrefix(
        id=pid,
        tenant_id=tid,
        vrf_id=uuid.uuid4(),
        prefix="10.99.0.0/29",
        ip_family=IPFamilyEnum.IPv4,
    )
    pfx_30 = IPAMPrefix(
        id=pid,
        tenant_id=tid,
        vrf_id=uuid.uuid4(),
        prefix="10.99.0.0/30",
        ip_family=IPFamilyEnum.IPv4,
    )

    def _pfx_res(pfx: IPAMPrefix) -> MagicMock:
        r = MagicMock()
        r.scalar_one_or_none.return_value = pfx
        return r

    def _addrs_res(addrs: list[str]) -> MagicMock:
        r = MagicMock()
        sc = MagicMock()
        sc.all.return_value = addrs
        r.scalars.return_value = sc
        return r

    app.dependency_overrides[get_current_user_claims] = lambda: claims
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            # 1. GET next-available is strictly read-only (no db.add, skips DEPRECATED/CIDR -> returns .3)
            db_ro = AsyncMock()
            db_ro.add = MagicMock()
            db_ro.execute = AsyncMock(side_effect=[_pfx_res(pfx_29), _addrs_res(["10.99.0.1/32", "10.99.0.2/29"])])
            app.dependency_overrides[get_tenant_db_session] = lambda: db_ro
            r_ro = await async_client.get(f"/api/v1/ipam/prefixes/{pid}/next-available", headers=hdrs)
            assert r_ro.status_code == 200, r_ro.text
            assert r_ro.json()["next_available"] == "10.99.0.3"
            db_ro.add.assert_not_called()

            # 1b. POST reserve-next purges expired SOFT_LOCKED & atomically reserves .3
            db_ok = AsyncMock()
            db_ok.add = MagicMock()
            db_ok.execute = AsyncMock(
                side_effect=[_pfx_res(pfx_29), MagicMock(), _addrs_res(["10.99.0.1/32", "10.99.0.2/29"])]
            )
            app.dependency_overrides[get_tenant_db_session] = lambda: db_ok
            r_ok = await async_client.post(
                f"/api/v1/ipam/prefixes/{pid}/reserve-next",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert r_ok.status_code == 200, r_ok.text
            assert r_ok.json()["next_available"] == "10.99.0.3"
            added_obj = db_ok.add.call_args[0][0]
            assert added_obj.address == "10.99.0.3/32"
            assert added_obj.status == IPAddressStatusEnum.SOFT_LOCKED

            # 2. Full /30 (only .1 and .2 hosts, both existing) -> 404 on GET & POST
            db_full = AsyncMock()
            db_full.execute = AsyncMock(side_effect=[_pfx_res(pfx_30), _addrs_res(["10.99.0.1/32", "10.99.0.2/32"])])
            app.dependency_overrides[get_tenant_db_session] = lambda: db_full
            r_full = await async_client.get(f"/api/v1/ipam/prefixes/{pid}/next-available", headers=hdrs)
            assert r_full.status_code == 404, r_full.text

            # 3. Concurrent UniqueViolationError on POST reserve-next commit -> 409 Conflict + rollback
            db_race = AsyncMock()
            db_race.add = MagicMock()
            db_race.execute = AsyncMock(side_effect=[_pfx_res(pfx_29), MagicMock(), _addrs_res([])])
            db_race.commit = AsyncMock(
                side_effect=IntegrityError("INSERT", {}, Exception("uq_ipam_addresses_prefix_addr"))
            )
            app.dependency_overrides[get_tenant_db_session] = lambda: db_race
            r_race = await async_client.post(
                f"/api/v1/ipam/prefixes/{pid}/reserve-next",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert r_race.status_code == 409, r_race.text
            db_race.rollback.assert_awaited_once()
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)


# ============================================================================
# G32: Int32/Int64 Bounds & UpdateTenantRequest.tax_id max_length
# ============================================================================


@pytest.mark.asyncio
async def test_g32_bounded_int32_query_and_schema_fields_reject_overflows() -> None:
    from pydantic import ValidationError

    from src.api.deps import get_current_user_claims
    from src.db.session import get_db_session, get_tenant_db_session
    from src.main import app
    from src.models.core import SystemRoleEnum
    from src.schemas.ipam import BandwidthProfileCreate, BandwidthProfileUpdate
    from src.schemas.tenants import CreateTenantRequest, UpdateTenantRequest

    tid = uuid.uuid4()
    claims = {
        "tid": str(tid),
        "sub": str(uuid.uuid4()),
        "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value,
        "preferred_username": "admin_g32",
        "all_r": True,
    }
    hdrs = {"Authorization": "Bearer g32-dummy"}

    # Schema unit validations (max int32 accepted, int32+1 rejected, tax_id >64 rejected)
    bp_ok = BandwidthProfileCreate(name="PlanMax", rate_down_kbps=2_147_483_647, rate_up_kbps=2_147_483_647)
    assert bp_ok.rate_down_kbps == 2_147_483_647
    with pytest.raises(ValidationError):
        BandwidthProfileCreate(name="PlanOver", rate_down_kbps=2_147_483_648, rate_up_kbps=1000)
    with pytest.raises(ValidationError):
        BandwidthProfileUpdate(burst_up_kbps=9_999_999_999)
    with pytest.raises(ValidationError):
        CreateTenantRequest(
            slug="isp-g32",
            name="ISP G32",
            max_routers_quota=9_999_999_999,
            admin_username="admin32",
            admin_email="admin32@example.com",
            admin_password="MockFixturePassword!2026",
        )
    with pytest.raises(ValidationError):
        UpdateTenantRequest(tax_id="X" * 65)
    with pytest.raises(ValidationError):
        UpdateTenantRequest(max_users_quota=9_999_999_999)

    app.dependency_overrides[get_current_user_claims] = lambda: claims
    app.dependency_overrides[get_tenant_db_session] = lambda: AsyncMock()
    app.dependency_overrides[get_db_session] = lambda: AsyncMock()
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            r1 = await async_client.post(
                "/api/v1/field-ops/detect-fiber-cuts?threshold_onus=999999999999",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert r1.status_code == 422, r1.text

            r2 = await async_client.get("/api/v1/audit/logs?status_code=999999999999", headers=hdrs)
            assert r2.status_code == 422, r2.text

            r3 = await async_client.get("/api/v1/audit/logs?limit=50&offset=99999999999999999999", headers=hdrs)
            assert r3.status_code == 422, r3.text

            r4 = await async_client.get("/api/v1/audit/logs/export?format=json&status_code=999999999999", headers=hdrs)
            assert r4.status_code == 422, r4.text

            r5 = await async_client.get("/api/v1/operations/approvals?offset=99999999999999999999", headers=hdrs)
            assert r5.status_code == 422, r5.text

            r6 = await async_client.post(
                "/api/v1/bandwidth-profiles",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={"name": "PlanHuge", "rate_down_kbps": 9999999999, "rate_up_kbps": 10000},
            )
            assert r6.status_code == 422, r6.text

            r7 = await async_client.patch(
                f"/api/v1/tenants/{tid}",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={"tax_id": "X" * 100},
            )
            assert r7.status_code == 422, r7.text
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)
        app.dependency_overrides.pop(get_db_session, None)


# ============================================================================
# G33: Backups & L2 Topology Enforce Router.tenant_id Existence (404)
# ============================================================================


@pytest.mark.asyncio
async def test_g33_backups_and_topology_enforce_router_tenant_existence() -> None:
    from src.api.deps import get_current_user_claims
    from src.db.session import get_tenant_db_session
    from src.main import app
    from src.models.core import SystemRoleEnum, Tenant

    tid = uuid.uuid4()
    foreign_router_id = uuid.uuid4()
    backup_id = uuid.uuid4()
    claims = {
        "tid": str(tid),
        "sub": str(uuid.uuid4()),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "admin_g33",
        "all_r": True,
    }
    hdrs = {"Authorization": "Bearer g33-dummy"}

    res_none = MagicMock()
    res_none.scalar_one_or_none.return_value = None

    tenant_obj = Tenant(id=tid, slug="t-g33", name="Tenant G33", l2_topology_enabled=True)

    app.dependency_overrides[get_current_user_claims] = lambda: claims
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            for url in (
                f"/api/v1/routers/{foreign_router_id}/backups",
                f"/api/v1/routers/{foreign_router_id}/backups/diff?base_backup_id={backup_id}&target_backup_id=LIVE",
                f"/api/v1/routers/{foreign_router_id}/backups/{backup_id}/download",
            ):
                db_mock = AsyncMock()
                db_mock.execute = AsyncMock(return_value=res_none)
                app.dependency_overrides[get_tenant_db_session] = lambda d=db_mock: d
                resp = await async_client.get(url, headers=hdrs)
                assert resp.status_code == 404, f"{url} -> {resp.status_code}: {resp.text}"

            db_topo = AsyncMock()
            db_topo.get = AsyncMock(return_value=tenant_obj)
            db_topo.execute = AsyncMock(return_value=res_none)
            app.dependency_overrides[get_tenant_db_session] = lambda: db_topo
            r_topo = await async_client.get(
                f"/api/v1/topology/l2?router_id={foreign_router_id}",
                headers=hdrs,
            )
            assert r_topo.status_code == 404, r_topo.text
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)


# ============================================================================
# G34: Inventory Router Tags (>48 chars / Control Chars) & Schema Bounds
# ============================================================================


@pytest.mark.asyncio
async def test_g34_router_tags_and_sibling_schema_bounds() -> None:
    from datetime import date

    from pydantic import ValidationError

    from src.api.deps import get_current_user_claims
    from src.db.session import get_tenant_db_session
    from src.main import app
    from src.models.core import SystemRoleEnum
    from src.schemas.bulk_and_updates import BulkJobCreateRequest
    from src.schemas.enterprise import GoldenTemplateCreateRequest
    from src.schemas.field_ops import FieldVerifySubscriberRequest
    from src.schemas.inventory import CreateRouterRequest, UpdateRouterRequest

    base_router_payload: dict[str, Any] = {
        "display_name": "Edge-G34",
        "api_base_url": "https://203.0.113.50",
        "api_password": "StrongRouterPass!2026",  # qa-secret-fixture-ok
        "network_role": "CORE",
        "physical_location": "DC-Caracas",
        "online_since_date": date(2026, 1, 1),
        "serial_number": "SN-G34-01",
    }

    # 1. Valid NFKC & whitespace-skip normalization on CreateRouterRequest & UpdateRouterRequest
    ok_create = CreateRouterRequest(**base_router_payload, tags=["  Core  ", "", "Edge-1", "ａｂｃ"])
    assert ok_create.tags == ["Core", "Edge-1", "abc"]
    ok_upd_none = UpdateRouterRequest(tags=None)
    assert ok_upd_none.tags is None
    ok_upd_tags = UpdateRouterRequest(tags=["T" * 48])
    assert ok_upd_tags.tags == ["T" * 48]

    # 2. Overlength (>48), Unicode case-folding expansion (>48), & control-char tags rejected
    for bad_tags in (["T" * 49], ["T" * 60], ["İ" * 30], ["bad\ntag"], ["bad\x00tag"], ["\x7f"]):
        with pytest.raises(ValidationError):
            CreateRouterRequest(**base_router_payload, tags=bad_tags)
        with pytest.raises(ValidationError):
            UpdateRouterRequest(tags=bad_tags)

    # 3. Sibling String(N) schema bounds from sweep
    with pytest.raises(ValidationError):
        BulkJobCreateRequest(job_type="TEMPLATE_ROLLOUT", title="Bulk Tag", target_tag="T" * 49)
    with pytest.raises(ValidationError):
        BulkJobCreateRequest(job_type="TEMPLATE_ROLLOUT", title="Bulk Role", target_role="R" * 65)
    with pytest.raises(ValidationError):
        FieldVerifySubscriberRequest(customer_service_id=uuid.uuid4(), onu_scanned_serial="S" * 65)
    with pytest.raises(ValidationError):
        GoldenTemplateCreateRequest(name="   ", baseline_rsc_content="/ip address print")

    # 4. HTTP 422 on POST & PUT /api/v1/inventory/routers with tags > 48 chars
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    claims = {
        "tid": str(tid),
        "sub": str(uuid.uuid4()),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "admin_g34",
        "all_r": True,
    }
    hdrs = {"Authorization": "Bearer g34-dummy"}
    app.dependency_overrides[get_current_user_claims] = lambda: claims
    app.dependency_overrides[get_tenant_db_session] = lambda: AsyncMock()
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            post_body = {
                **base_router_payload,
                "online_since_date": "2026-01-01",
                "tags": ["T" * 60],
            }
            r_post = await async_client.post(
                "/api/v1/inventory/routers",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json=post_body,
            )
            assert r_post.status_code == 422, r_post.text

            r_put = await async_client.put(
                f"/api/v1/inventory/routers/{rid}",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={"tags": ["T" * 60]},
            )
            assert r_put.status_code == 422, r_put.text
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)


# ============================================================================
# G35: AUTOFLUSH_BEFORE_AUDIT in compliance.py & All Sibling Endpoints
# ============================================================================


@pytest.mark.asyncio
async def test_g35_autoflush_before_audit_golden_template_and_siblings(fake_redis: FakeAsyncRedis) -> None:
    from datetime import UTC, datetime

    from sqlalchemy.exc import IntegrityError

    from src.api.deps import get_current_user_claims
    from src.db.session import get_db_session, get_tenant_db_session
    from src.main import app
    from src.models.core import SystemRoleEnum, Tenant
    from src.models.inventory import Router, TenantCustomRole
    from src.models.ipam import BandwidthProfile, OpticalBox, SubscriberDevice
    from src.models.operations import AlertChannelTypeEnum, AuditLog, NotificationChannel

    tid = uuid.uuid4()
    await fake_redis.hset(f"rg:{tid}:features", "outbound_webhooks_enabled", "1")
    uid = uuid.uuid4()
    claims = {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value,
        "preferred_username": "admin_g35",
        "all_r": True,
    }
    hdrs = {"Authorization": "Bearer g35-dummy"}

    class _AutoflushAuditSimDb:
        """Simulates SQLAlchemy autoflush=True so execute() fails if flush wasn't handled first."""

        def __init__(
            self,
            *,
            execute_results: list[Any] | None = None,
            get_obj: Any = None,
            flush_exc: Exception | None = None,
        ) -> None:
            self._results = list(execute_results or [])
            self._get_obj = get_obj
            self._flush_exc = flush_exc
            self.added: list[Any] = []
            self.deleted: list[Any] = []
            self.flushed_before_audit = False
            self.dirty_unflushed = False
            self.rollback = AsyncMock()
            self.commit = AsyncMock()
            self.refresh = AsyncMock()
            self.call_order: list[str] = []

        def add(self, obj: Any) -> None:
            self.added.append(obj)
            self.dirty_unflushed = True
            self.call_order.append("add")

        async def delete(self, obj: Any) -> None:
            self.deleted.append(obj)
            self.dirty_unflushed = True
            self.call_order.append("delete")

        async def get(self, _model: Any, _pk: Any) -> Any:
            return self._get_obj

        async def flush(self) -> None:
            self.call_order.append("flush")
            if self._flush_exc is not None:
                raise self._flush_exc
            self.dirty_unflushed = False
            self.flushed_before_audit = True

        async def execute(self, stmt: Any, *_args: Any, **_kwargs: Any) -> MagicMock:
            sql_text = str(stmt)
            if "set_config" in sql_text.lower() or "set local" in sql_text.lower():
                r = MagicMock()
                r.scalar_one_or_none.return_value = None
                return r
            if "audit_logs" in sql_text.lower() or "pg_advisory_xact_lock" in sql_text.lower():
                self.call_order.append("audit_execute")
                if self.dirty_unflushed:
                    await self.flush()
                r = MagicMock()
                r.scalar_one_or_none.return_value = None
                return r
            self.call_order.append("query_execute")
            if self._results:
                return self._results.pop(0)
            r = MagicMock()
            r.scalar_one_or_none.return_value = None
            r.scalar.return_value = 0
            return r

    def _scalar_res(val: Any) -> MagicMock:
        r = MagicMock()
        r.scalar_one_or_none.return_value = val
        r.scalar.return_value = val if isinstance(val, int) else 0
        return r

    app.dependency_overrides[get_current_user_claims] = lambda: claims
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            # 1a. Golden Template duplicate name pre-check -> 409 Conflict (no add/audit)
            db_dup = _AutoflushAuditSimDb(execute_results=[_scalar_res(uuid.uuid4())])
            app.dependency_overrides[get_tenant_db_session] = lambda: db_dup
            r_dup = await async_client.post(
                "/api/v1/compliance/golden-templates",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={
                    "name": "Golden-Core-Prod",
                    "network_role": "CORE",
                    "baseline_rsc_content": "/ip service set telnet disabled=yes",
                },
            )
            assert r_dup.status_code == 409, r_dup.text
            assert not db_dup.added

            # 1b. Golden Template race IntegrityError caught in flush_or_handle_integrity BEFORE write_audit_log -> 409
            db_race = _AutoflushAuditSimDb(
                execute_results=[_scalar_res(None)],
                flush_exc=IntegrityError("INSERT", {}, Exception("uq_golden_template_tenant_name")),
            )
            app.dependency_overrides[get_tenant_db_session] = lambda: db_race
            r_race = await async_client.post(
                "/api/v1/compliance/golden-templates",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={
                    "name": "Golden-Core-Prod",
                    "network_role": "CORE",
                    "baseline_rsc_content": "/ip service set telnet disabled=yes",
                },
            )
            assert r_race.status_code == 409, r_race.text
            db_race.rollback.assert_awaited_once()
            assert "audit_execute" not in db_race.call_order

            # 1c. Golden Template happy path: explicit flush() occurs BEFORE write_audit_log & real AuditLog recorded
            db_ok = _AutoflushAuditSimDb(execute_results=[_scalar_res(None)])
            app.dependency_overrides[get_tenant_db_session] = lambda: db_ok
            r_ok = await async_client.post(
                "/api/v1/compliance/golden-templates",
                headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                json={
                    "name": "Golden-Core-New",
                    "network_role": "CORE",
                    "baseline_rsc_content": "/ip service set telnet disabled=yes",
                },
            )
            assert r_ok.status_code == 201, r_ok.text
            assert db_ok.call_order.index("flush") < db_ok.call_order.index("audit_execute")
            audit_rows = [o for o in db_ok.added if isinstance(o, AuditLog)]
            assert len(audit_rows) == 1
            assert audit_rows[0].event_action == "GOLDEN_TEMPLATE_CREATED"
            assert audit_rows[0].actor_username == "admin_g35"

            # 2. Sibling AUTOFLUSH_BEFORE_AUDIT endpoints intercept IntegrityError in flush_or_handle_integrity
            rid = uuid.uuid4()
            ch_id = uuid.uuid4()
            bp_id = uuid.uuid4()
            dev_id = uuid.uuid4()
            box_id = uuid.uuid4()
            fk_exc = IntegrityError("DELETE", {}, Exception('Key (id)=(...) is still referenced from table "x".'))
            uq_exc = IntegrityError("INSERT", {}, Exception("duplicate key value violates unique constraint"))

            sibling_cases: list[tuple[str, str, dict[str, Any] | None, _AutoflushAuditSimDb, bool]] = [
                (
                    "DELETE",
                    f"/api/v1/inventory/routers/{rid}",
                    None,
                    _AutoflushAuditSimDb(
                        execute_results=[_scalar_res(0), _scalar_res(0), _scalar_res(0)],
                        get_obj=Router(id=rid, tenant_id=tid, display_name="R-G35", api_base_url="https://10.0.0.5"),
                        flush_exc=fk_exc,
                    ),
                    False,
                ),
                (
                    "POST",
                    "/api/v1/inventory/network-roles",
                    {"role_name": "EDGE_G35", "description": "G35"},
                    _AutoflushAuditSimDb(execute_results=[_scalar_res(None)], flush_exc=uq_exc),
                    False,
                ),
                (
                    "DELETE",
                    "/api/v1/inventory/network-roles/EDGE_G35",
                    None,
                    _AutoflushAuditSimDb(
                        execute_results=[
                            _scalar_res(TenantCustomRole(id=uuid.uuid4(), tenant_id=tid, role_name="EDGE_G35"))
                        ],
                        flush_exc=fk_exc,
                    ),
                    False,
                ),
                (
                    "POST",
                    "/api/v1/operations/notification-channels",
                    {
                        "name": "Slack-G35",
                        "channel_type": "GENERIC_WEBHOOK",
                        "is_enabled": True,
                        "config": {"webhook_url": "https://hooks.example.com/g35"},
                    },
                    _AutoflushAuditSimDb(flush_exc=uq_exc),
                    False,
                ),
                (
                    "PATCH",
                    f"/api/v1/operations/notification-channels/{ch_id}",
                    {"name": "Slack-G35-Renamed"},
                    _AutoflushAuditSimDb(
                        get_obj=NotificationChannel(
                            id=ch_id,
                            tenant_id=tid,
                            name="Slack-G35",
                            channel_type=AlertChannelTypeEnum.GENERIC_WEBHOOK,
                            is_enabled=True,
                            config_ciphertext=b"x",
                            config_iv=b"y" * 12,
                            config_tag=b"z" * 16,
                            subscribed_events=[],
                            created_at=datetime.now(UTC),
                            updated_at=datetime.now(UTC),
                        ),
                        flush_exc=uq_exc,
                    ),
                    False,
                ),
                (
                    "DELETE",
                    f"/api/v1/operations/notification-channels/{ch_id}",
                    None,
                    _AutoflushAuditSimDb(
                        get_obj=NotificationChannel(
                            id=ch_id,
                            tenant_id=tid,
                            name="Slack-G35",
                            channel_type=AlertChannelTypeEnum.GENERIC_WEBHOOK,
                            is_enabled=True,
                            config_ciphertext=b"x",
                            config_iv=b"y" * 12,
                            config_tag=b"z" * 16,
                            subscribed_events=[],
                            created_at=datetime.now(UTC),
                            updated_at=datetime.now(UTC),
                        ),
                        flush_exc=fk_exc,
                    ),
                    False,
                ),
                (
                    "DELETE",
                    f"/api/v1/bandwidth-profiles/{bp_id}",
                    None,
                    _AutoflushAuditSimDb(
                        execute_results=[
                            _scalar_res(
                                BandwidthProfile(
                                    id=bp_id, tenant_id=tid, name="BP-G35", rate_down_kbps=1000, rate_up_kbps=1000
                                )
                            ),
                            _scalar_res(0),
                        ],
                        flush_exc=fk_exc,
                    ),
                    False,
                ),
                (
                    "DELETE",
                    f"/api/v1/subscriber-devices/{dev_id}",
                    None,
                    _AutoflushAuditSimDb(
                        execute_results=[
                            _scalar_res(SubscriberDevice(id=dev_id, tenant_id=tid, endpoint_identifier="SUB-G35"))
                        ],
                        flush_exc=fk_exc,
                    ),
                    False,
                ),
                (
                    "PATCH",
                    f"/api/v1/optical-boxes/{box_id}",
                    {"box_code": "NAP-G35-DUP"},
                    _AutoflushAuditSimDb(
                        execute_results=[
                            _scalar_res(
                                OpticalBox(
                                    id=box_id,
                                    tenant_id=tid,
                                    router_id=rid,
                                    box_code="NAP-G35",
                                    capacity_ports=16,
                                    splitter_ratio="1:16",
                                    installation_type="POLE",
                                    latitude=10.0,
                                    longitude=-66.0,
                                    status="ACTIVE",
                                )
                            ),
                            _scalar_res(None),
                        ],
                        flush_exc=uq_exc,
                    ),
                    False,
                ),
                (
                    "PATCH",
                    f"/api/v1/tenants/{tid}",
                    {"slug": "dup-slug-g35"},
                    _AutoflushAuditSimDb(
                        execute_results=[
                            _scalar_res(Tenant(id=tid, slug="orig-g35", name="Tenant G35")),
                            _scalar_res(None),
                        ],
                        flush_exc=uq_exc,
                    ),
                    True,
                ),
                (
                    "PATCH",
                    f"/api/v1/tenants/{tid}/features",
                    {"isp_module_enabled": True},
                    _AutoflushAuditSimDb(
                        execute_results=[_scalar_res(Tenant(id=tid, slug="orig-g35", name="Tenant G35"))],
                        flush_exc=uq_exc,
                    ),
                    True,
                ),
            ]

            for method, path, body_json, sim_db, uses_raw_db in sibling_cases:
                provider = (lambda d: lambda: d)(sim_db)
                if uses_raw_db:
                    app.dependency_overrides[get_db_session] = provider
                else:
                    app.dependency_overrides[get_tenant_db_session] = provider
                req_kwargs: dict[str, Any] = {"headers": {**hdrs, "Idempotency-Key": str(uuid.uuid4())}}
                if body_json is not None:
                    req_kwargs["json"] = body_json
                resp = await async_client.request(method, path, **req_kwargs)
                assert resp.status_code == 409, f"{method} {path} -> {resp.status_code}: {resp.text}"
                assert sim_db.rollback.await_count == 1, (
                    f"{method} {path}: rollback={sim_db.rollback.await_count}, order={sim_db.call_order}, body={resp.text}"
                )
                assert "audit_execute" not in sim_db.call_order, f"{method} {path} leaked into audit before flush!"
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_g35_identity_sync_and_extra_autoflush_siblings() -> None:
    from datetime import UTC, datetime

    from sqlalchemy.exc import IntegrityError

    from src.api.deps import get_current_user_claims
    from src.api.v1 import backups as api_backups
    from src.db.session import get_db_session, get_tenant_db_session
    from src.main import app
    from src.models.core import SystemRoleEnum, Tenant, User
    from src.models.inventory import Router

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    target_tid = uuid.uuid4()
    claims = {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value,
        "preferred_username": "admin_g35_extra",
        "all_r": True,
    }
    hdrs = {"Authorization": "Bearer g35-dummy"}
    uq_exc = IntegrityError("UPDATE", {}, Exception("duplicate key value violates unique constraint"))

    class _SimDb:
        def __init__(self, *, results: list[Any] | None = None, flush_exc: Exception | None = None) -> None:
            self._results = list(results or [])
            self._flush_exc = flush_exc
            self.order: list[str] = []
            self.rollback = AsyncMock()
            self.commit = AsyncMock()
            self.refresh = AsyncMock()

        def add(self, _obj: Any) -> None:
            self.order.append("add")

        async def flush(self) -> None:
            self.order.append("flush")
            if self._flush_exc is not None:
                raise self._flush_exc

        async def execute(self, stmt: Any, *_a: Any, **_k: Any) -> MagicMock:
            sql_low = str(stmt).lower()
            if "audit_logs" in sql_low or "pg_advisory_xact_lock" in sql_low:
                self.order.append("audit_execute")
                r = MagicMock()
                r.scalar_one_or_none.return_value = None
                return r
            if self._results:
                return self._results.pop(0)
            r = MagicMock()
            r.scalar_one_or_none.return_value = None
            return r

    def _res(val: Any) -> MagicMock:
        r = MagicMock()
        r.scalar_one_or_none.return_value = val
        return r

    router_obj = Router(id=rid, tenant_id=tid, display_name="Old-Name", api_base_url="https://10.0.0.9")
    long_ident = "R" * 125

    fake_ros = AsyncMock()
    fake_ros.__aenter__ = AsyncMock(return_value=fake_ros)
    fake_ros.__aexit__ = AsyncMock(return_value=False)
    fake_ros.post = AsyncMock(return_value={})
    fake_ros.get = AsyncMock(return_value={"name": "Old-Name"})
    fake_ros.patch = AsyncMock(return_value={"name": long_ident})
    fake_ros.close = AsyncMock()

    app.dependency_overrides[get_current_user_claims] = lambda: claims
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            # 1. webfig_system_tools.update_identity: caps display_name<=120 and flushes before audit
            db_sys_ok = _SimDb()
            app.dependency_overrides[get_tenant_db_session] = lambda: db_sys_ok
            with (
                patch(
                    "src.api.v1.webfig_system_tools.get_router_and_client",
                    AsyncMock(return_value=(router_obj, fake_ros)),
                ),
                patch("src.api.v1.webfig_system_tools.get_redis_client", return_value=FakeAsyncRedis()),
                patch("src.api.v1.webfig_system_tools.invalidate_webfig_cache", AsyncMock()),
            ):
                r_sys_ok = await async_client.patch(
                    f"/api/v1/routers/{rid}/webfig/system/identity",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                    json={"name": long_ident, "sync_display_name": True},
                )
            assert r_sys_ok.status_code == 200, r_sys_ok.text
            assert len(router_obj.ros_identity or "") == 125
            assert len(router_obj.display_name) == 120
            assert db_sys_ok.order.index("flush") < db_sys_ok.order.index("audit_execute")

            # 2. webfig_system_tools.update_identity conflict -> 409 before audit
            db_sys_dup = _SimDb(flush_exc=uq_exc)
            app.dependency_overrides[get_tenant_db_session] = lambda: db_sys_dup
            with (
                patch(
                    "src.api.v1.webfig_system_tools.get_router_and_client",
                    AsyncMock(return_value=(router_obj, fake_ros)),
                ),
                patch("src.api.v1.webfig_system_tools.get_redis_client", return_value=FakeAsyncRedis()),
                patch("src.api.v1.webfig_system_tools.invalidate_webfig_cache", AsyncMock()),
            ):
                r_sys_dup = await async_client.patch(
                    f"/api/v1/routers/{rid}/webfig/system/identity",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                    json={"name": "DupRouterName", "sync_display_name": True},
                )
            assert r_sys_dup.status_code == 409, r_sys_dup.text
            db_sys_dup.rollback.assert_awaited_once()
            assert "audit_execute" not in db_sys_dup.order

            # 3. webfig_layer2 singleton system/identity conflict -> 409 before audit
            db_l2_dup = _SimDb(flush_exc=uq_exc)
            app.dependency_overrides[get_tenant_db_session] = lambda: db_l2_dup
            with (
                patch("src.api.v1.webfig_layer2.get_router_and_client", AsyncMock(return_value=(router_obj, fake_ros))),
                patch("src.api.v1.webfig_layer2.is_auto_safemode_enforced", AsyncMock(return_value=False)),
                patch("src.api.v1.webfig_layer2.invalidate_webfig_cache", AsyncMock()),
            ):
                r_l2_dup = await async_client.patch(
                    f"/api/v1/routers/{rid}/webfig/layer2/singleton/system/identity",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                    json={"attributes": {"name": long_ident}},
                )
            assert r_l2_dup.status_code == 409, r_l2_dup.text
            assert len(router_obj.display_name) == 120
            db_l2_dup.rollback.assert_awaited_once()
            assert "audit_execute" not in db_l2_dup.order

            # 4. users.reassign_user_tenant race IntegrityError -> 409 before audit
            u_obj = User(
                id=uid,
                tenant_id=tid,
                username="mover",
                email="mover@example.com",
                full_name="Mover",
                password_hash="x",
                role=SystemRoleEnum.SUPPORT_L3,
            )
            t_dest = Tenant(id=target_tid, slug="dest-g35", name="Dest G35")
            db_user_dup = _SimDb(results=[_res(u_obj), _res(t_dest), _res(None), _res(None)], flush_exc=uq_exc)
            app.dependency_overrides[get_db_session] = lambda: db_user_dup
            with (
                patch("src.api.v1.users.set_tenant_context", AsyncMock()),
                patch("src.api.v1.users.kill_all_user_sessions", AsyncMock()),
            ):
                r_usr_dup = await async_client.patch(
                    f"/api/v1/users/{uid}/tenant",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                    json={"tenant_id": str(target_tid)},
                )
            assert r_usr_dup.status_code == 409, r_usr_dup.text
            db_user_dup.rollback.assert_awaited_once()
            assert "audit_execute" not in db_user_dup.order

        # 5. backups._execute_router_backup_core flushes before write_audit_log
        db_bk_ok = _SimDb(results=[_res(None)])
        with (
            patch("src.api.v1.backups.get_router_and_client", AsyncMock(return_value=(router_obj, fake_ros))),
            patch("src.api.v1.backups.export_router_rsc", AsyncMock(return_value="/system identity set name=ok")),
        ):
            _, bk_resp = await api_backups._execute_router_backup_core(
                router_id=rid,
                tenant_id=tid,
                user_id=uid,
                actor_username="admin_g35_extra",
                actor_role="SUPERADMIN_GLOBAL",
                actor_ip="127.0.0.1",
                claims=claims,
                db=db_bk_ok,  # type: ignore[arg-type]
            )
        assert bk_resp.status == "CREATED"
        assert db_bk_ok.order.index("flush") < db_bk_ok.order.index("audit_execute")
        assert isinstance(datetime.now(UTC), datetime)
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_g36_reject_user_soft_revoke_and_sibling_bounded_columns() -> None:
    """Verifica G36 (soft-revoke <= 64/255 + flush->audit->commit) y truncamiento seguro en IPAM/MCP."""
    from sqlalchemy.exc import IntegrityError

    from src.api.deps import get_current_user_claims
    from src.api.v1 import ipam as api_ipam
    from src.db.session import get_db_session
    from src.main import app
    from src.models.core import SystemRoleEnum, User
    from src.models.inventory import Router
    from src.models.ipam import IPAMAddress, IPAMPrefix, IPAMVrf
    from src.services.mcp_tools import approvals as mcp_approvals

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    target_uid = uuid.uuid4()
    claims = {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "admin_g36",
        "all_r": True,
    }
    hdrs = {"Authorization": "Bearer g36-dummy"}

    long_username = "u" * 64
    long_email = f"{'a' * 242}@example.com"
    assert len(long_username) == 64
    assert len(long_email) == 254

    u_obj = User(
        id=target_uid,
        tenant_id=tid,
        username=long_username,
        email=long_email,
        full_name="G36 Target User",
        password_hash="x",
        role=SystemRoleEnum.NOC_MONITOR,
        is_active=False,
        is_locked=False,
    )

    class _G36Db:
        def __init__(self, users_seq: list[User]) -> None:
            self._users_seq = list(users_seq)
            self.order: list[str] = []
            self.added: list[Any] = []
            self.rollback = AsyncMock(side_effect=self._on_rollback)
            self.commit = AsyncMock(side_effect=self._on_commit)

        async def _on_rollback(self) -> None:
            self.order.append("rollback")

        async def _on_commit(self) -> None:
            self.order.append("commit")

        def add(self, obj: Any) -> None:
            self.added.append(obj)
            self.order.append("add")

        async def delete(self, _obj: Any) -> None:
            self.order.append("delete")
            raise IntegrityError("DELETE", {}, Exception("still referenced by maintenance_windows"))

        async def flush(self) -> None:
            self.order.append("flush")

        async def execute(self, stmt: Any, *_a: Any, **_k: Any) -> MagicMock:
            sql_low = str(stmt).lower()
            if "audit_logs" in sql_low or "pg_advisory_xact_lock" in sql_low:
                self.order.append("audit_execute")
                r = MagicMock()
                r.scalar_one_or_none.return_value = None
                return r
            r = MagicMock()
            r.scalar_one_or_none.return_value = self._users_seq.pop(0) if self._users_seq else None
            return r

    db_reject = _G36Db([u_obj, u_obj])
    app.dependency_overrides[get_current_user_claims] = lambda: claims
    app.dependency_overrides[get_db_session] = lambda: db_reject
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            with (
                patch("src.api.v1.users.set_tenant_context", AsyncMock()),
                patch("src.api.v1.users.kill_all_user_sessions", AsyncMock()),
            ):
                resp = await async_client.delete(
                    f"/api/v1/users/{target_uid}/reject",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                )
        assert resp.status_code == 204, resp.text
        assert u_obj.is_active is False
        assert u_obj.is_locked is True
        assert u_obj.username.startswith("rejected_")
        assert len(u_obj.username) <= 64
        assert u_obj.email.startswith("rejected_")
        assert len(u_obj.email) <= 255
        rb_idx = db_reject.order.index("rollback")
        assert db_reject.order.index("flush", rb_idx) < db_reject.order.index("audit_execute", rb_idx)
        assert db_reject.order.index("audit_execute", rb_idx) < db_reject.order.index("commit", rb_idx)

        # Re-ejecutar soft-revoke sobre el mismo usuario ya truncado mantiene <= 64 y <= 255
        db_re_reject = _G36Db([u_obj, u_obj])
        app.dependency_overrides[get_db_session] = lambda: db_re_reject
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            with (
                patch("src.api.v1.users.set_tenant_context", AsyncMock()),
                patch("src.api.v1.users.kill_all_user_sessions", AsyncMock()),
            ):
                resp2 = await async_client.delete(
                    f"/api/v1/users/{target_uid}/reject",
                    headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
                )
        assert resp2.status_code == 204, resp2.text
        assert len(u_obj.username) <= 64
        assert len(u_obj.email) <= 255
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_db_session, None)

    # Sibling 1: IPAM sync_ipam_from_routers trunca description (255) e interface_name (64)
    r_obj = Router(id=uuid.uuid4(), tenant_id=tid, display_name="R" * 120, api_base_url="https://10.0.0.10")
    vrf_obj = IPAMVrf(id=uuid.uuid4(), tenant_id=tid, name="default")
    long_iface = "ether-" + ("x" * 90)
    long_comment = "C" * 300
    long_host = "host-" + ("h" * 280)
    long_srv = "dhcp-" + ("s" * 90)

    fake_client = AsyncMock()
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=False)
    fake_client.get = AsyncMock(
        side_effect=[
            [{"address": "10.99.50.1/24", "interface": long_iface, "comment": long_comment}],
            [{"name": "pool-" + ("p" * 150), "ranges": "10.99.50.10-10.99.50.200"}],
            [{"pool": "pool-" + ("p" * 150), "address": "10.99.50.10"}],
            [{"name": long_srv, "address-pool": "pool-" + ("p" * 150), "interface": long_iface}],
            [{"address": "10.99.50.0/24"}],
            [
                {
                    "address": "10.99.50.25",
                    "host-name": long_host,
                    "server": long_srv,
                    "mac-address": "AA:BB:CC:DD:EE:FF",
                }
            ],
        ]
    )

    class _IpamDb:
        def __init__(self) -> None:
            self.added: list[Any] = []
            self.commit = AsyncMock()
            self.flush = AsyncMock()

        def add(self, obj: Any) -> None:
            self.added.append(obj)

        async def execute(self, *_a: Any, **_k: Any) -> MagicMock:
            r = MagicMock()
            r.scalars.return_value.all.return_value = []
            r.scalar_one_or_none.return_value = None
            return r

    db_ipam = _IpamDb()
    with patch("src.api.v1.ipam._get_router_client", return_value=fake_client):
        pfx_cnt, ip_cnt = await api_ipam._sync_single_router_ipam(r_obj, tid, db_ipam, vrf_obj)  # type: ignore[arg-type]
    assert pfx_cnt == 1 and ip_cnt == 2
    prefixes = [x for x in db_ipam.added if isinstance(x, IPAMPrefix)]
    addrs = [x for x in db_ipam.added if isinstance(x, IPAMAddress)]
    assert len(prefixes) == 1 and len(prefixes[0].description or "") <= 255
    assert len(addrs) == 2
    assert all(len(a.interface_name or "") <= 64 for a in addrs)
    assert all(len(a.description or "") <= 255 for a in addrs)

    # Sibling 2: MCP propose_network_change acota summary<=255 y rechaza ros_path>255 con HTTP 400
    class _McpDb:
        def __init__(self) -> None:
            self.added: list[Any] = []
            self.flush = AsyncMock()

        def add(self, obj: Any) -> None:
            self.added.append(obj)

    db_mcp = _McpDb()
    path_245 = "/ip/firewall/filter/" + "/".join(["a" * 50, "b" * 50, "c" * 50, "d" * 72])
    assert len(path_245) == 245
    with (
        patch("src.services.mcp_tools.approvals.verify_tenant_resource_ownership", AsyncMock(return_value=r_obj)),
        patch("src.services.mcp_tools.approvals.verify_mcp_router_permission", AsyncMock()),
    ):
        mcp_res = await mcp_approvals.handle_propose_network_change(
            db=db_mcp,  # type: ignore[arg-type]
            tenant_id=tid,
            user_id=uid,
            claims=claims,
            args={
                "router_id": str(r_obj.id),
                "http_method": "POST",
                "ros_path": path_245,
                "payload": {"comment": "test"},
            },
        )
    assert mcp_res["status"] == "AWAITING_APPROVAL"
    assert len(db_mcp.added) == 1
    assert len(db_mcp.added[0].summary) <= 255
    assert len(db_mcp.added[0].ros_rest_path) == 245

    path_262 = "/ip/firewall/filter/" + "/".join(["a" * 80, "b" * 80, "c" * 80])
    with (
        patch("src.services.mcp_tools.approvals.verify_tenant_resource_ownership", AsyncMock(return_value=r_obj)),
        patch("src.services.mcp_tools.approvals.verify_mcp_router_permission", AsyncMock()),
        pytest.raises(HTTPException) as exc_path_long,
    ):
        await mcp_approvals.handle_propose_network_change(
            db=db_mcp,  # type: ignore[arg-type]
            tenant_id=tid,
            user_id=uid,
            claims=claims,
            args={
                "router_id": str(r_obj.id),
                "http_method": "POST",
                "ros_path": path_262,
                "payload": {"comment": "too-long"},
            },
        )
    assert exc_path_long.value.status_code == 400
    assert "longitud máxima" in str(exc_path_long.value.detail)


async def test_g37_nul_byte_guard_rejects_path_query_json_form_and_preserves_valid_streams() -> None:
    """G37: El guardia ASGI puro rechaza \\x00/%00/\\u0000 con HTTP 422 sin romper JSON, multipart ni streaming."""
    from fastapi.responses import StreamingResponse

    from src.core.nul_guard import NulByteGuardMiddleware

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
        # 1. Unauthenticated auth/login y auth/register con \u0000 -> 422 antes de tocar PG17
        r_login = await async_client.post(
            "/api/v1/auth/login",
            content=b'{"tenant_slug":"isp-demo","username_or_email":"bad\\u0000user","password":"MockE2eAdminPass2026!"}',
            headers={"Content-Type": "application/json"},
        )
        assert r_login.status_code == 422, r_login.text

        r_reg = await async_client.post(
            "/api/v1/auth/register",
            content=(
                b'{"tenant_slug":"isp-demo","username":"reg_nul_probe1",'
                b'"email":"regnul1@example.com","full_name":"Reg\\u0000User",'
                b'"password":"MockE2eAdminPass2026!"}'
            ),
            headers={"Content-Type": "application/json"},
        )
        assert r_reg.status_code == 422, r_reg.text

        # 2. Query string %00 y path param %00 -> 422
        r_query = await async_client.get("/api/v1/inventory/routers?search=bad%00query")
        assert r_query.status_code == 422, r_query.text

        r_path = await async_client.get("/api/v1/inventory/routers/bad%00id")
        assert r_path.status_code == 422, r_path.text

        # 3. Nested JSON dict keys, arrays, +json media type, form-urlencoded y MCP -> 422
        r_key = await async_client.post(
            "/api/v1/auth/login",
            content=b'{"bad\\u0000key": "value"}',
            headers={"Content-Type": "application/json"},
        )
        assert r_key.status_code == 422, r_key.text

        r_arr = await async_client.post(
            "/api/v1/inventory/routers",
            content=b'{"display_name":"ok","tags":["clean",{"nested":"bad\\u0000val"}]}',
            headers={"Content-Type": "application/vnd.api+json"},
        )
        assert r_arr.status_code == 422, r_arr.text

        r_mcp = await async_client.post(
            "/api/v1/mcp",
            content=(
                b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"rosgrid_propose_network_change",'
                b'"arguments":{"justification":"MCP\\u0000NUL","payload":{"comment":"bad\\u0000nul"}}}}'
            ),
            headers={"Content-Type": "application/json"},
        )
        assert r_mcp.status_code == 422, r_mcp.text

        r_form = await async_client.post(
            "/api/v1/auth/login",
            content=b"username=bad%00user&password=secret",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert r_form.status_code == 422, r_form.text

        # 4. Malformed JSON pasa limpiamente sin 500 -> 422
        r_malformed = await async_client.post(
            "/api/v1/auth/login",
            content=b'{"tenant_slug": invalid_json',
            headers={"Content-Type": "application/json"},
        )
        assert r_malformed.status_code == 422, r_malformed.text

        # 5. Valid JSON y multipart/form-data binario NO se rompen ni pierden bytes
        r_health = await async_client.get("/health")
        assert r_health.status_code in (200, 503)

    # 6. Verificar replay exacto de body + StreamingResponse + paso intacto de WebSocket scope
    mini = FastAPI()
    mini.add_middleware(NulByteGuardMiddleware)
    seen_bodies: list[bytes] = []

    @mini.post("/echo")
    async def _echo(request: Request) -> JSONResponse:
        raw = await request.body()
        seen_bodies.append(raw)
        return JSONResponse({"len": len(raw)})

    @mini.post("/upload")
    async def _upload(request: Request) -> JSONResponse:
        raw = await request.body()
        return JSONResponse({"has_nul_bytes": b"\x00" in raw, "len": len(raw)})

    @mini.get("/stream")
    async def _stream() -> StreamingResponse:
        async def _gen() -> Any:
            yield b"chunk-1-"
            yield b"chunk-2"

        return StreamingResponse(_gen(), media_type="text/plain")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=mini), base_url="http://testserver") as mini_client:
        valid_json = b'{"ok":"hola","nested":[1,2,3]}'
        r_echo = await mini_client.post("/echo", content=valid_json, headers={"Content-Type": "application/json"})
        assert r_echo.status_code == 200 and r_echo.json()["len"] == len(valid_json)
        assert seen_bodies == [valid_json]

        # Multipart binario con bytes 0x00 no es bloqueado por el guardia JSON
        r_mp = await mini_client.post(
            "/upload",
            files={"file": ("backup.bin", b"PK\x00\x01\x02\x00", "application/octet-stream")},
        )
        assert r_mp.status_code == 200
        assert r_mp.json()["has_nul_bytes"] is True

        r_strm = await mini_client.get("/stream")
        assert r_strm.status_code == 200 and r_strm.text == "chunk-1-chunk-2"

        # Non-HTTP scope (WebSocket) pasa sin alteración
        ws_called = False

        async def _dummy_asgi(scope: Any, receive: Any, send: Any) -> None:
            nonlocal ws_called
            ws_called = scope["type"] == "websocket"

        guard = NulByteGuardMiddleware(_dummy_asgi)
        await guard({"type": "websocket", "path": "/ws/v1/tenant/events"}, AsyncMock(), AsyncMock())
        assert ws_called is True

    # 7. IdempotencyMiddleware + CSRFProtectionMiddleware + NulByteGuardMiddleware replay intacto + modo prod
    from src.core.csrf import CSRFProtectionMiddleware, generate_csrf_token
    from src.redis_layer.idempotency import IdempotencyMiddleware

    stack_app = FastAPI()
    stack_app.add_middleware(IdempotencyMiddleware)
    stack_app.add_middleware(CSRFProtectionMiddleware)
    stack_app.add_middleware(NulByteGuardMiddleware)

    @stack_app.post("/api/v1/test-mutate")
    async def _test_mutate(request: Request) -> JSONResponse:
        raw = await request.body()
        return JSONResponse({"ok": True, "body_len": len(raw)}, status_code=200)

    tid_s = str(uuid.uuid4())
    uid_s = str(uuid.uuid4())
    sid_s = str(uuid.uuid4())
    tok_s = api_auth.create_jwt_access_token(
        user_id=uid_s,
        tenant_id=tid_s,
        tenant_slug="isp-demo",
        session_id=sid_s,
        role=SystemRoleEnum.TENANT_ADMIN.value,
        all_routers=True,
    )
    csrf_s = generate_csrf_token(sid_s, tid_s)

    fake_redis_idemp = AsyncMock()
    fake_redis_idemp.hgetall = AsyncMock(return_value={})
    fake_redis_idemp.set = AsyncMock(return_value=True)
    fake_redis_idemp.hset = AsyncMock()
    fake_redis_idemp.expire = AsyncMock()
    fake_redis_idemp.delete = AsyncMock()

    with patch("src.redis_layer.idempotency.get_redis_client", return_value=fake_redis_idemp):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=stack_app),
            base_url="http://testserver",
            cookies={"rg_at": tok_s},
        ) as stack_client:
            payload_ok = b'{"router":"r1","comment":"clean"}'
            r_stack_ok = await stack_client.post(
                "/api/v1/test-mutate",
                content=payload_ok,
                headers={
                    "Content-Type": "application/json",
                    "X-CSRF-Token": csrf_s,
                    "Idempotency-Key": str(uuid.uuid4()),
                },
            )
            assert r_stack_ok.status_code == 200, r_stack_ok.text
            assert r_stack_ok.json()["body_len"] == len(payload_ok)

            with patch("src.core.nul_guard.is_dev_environment", return_value=False):
                r_stack_nul = await stack_client.post(
                    "/api/v1/test-mutate",
                    content=b'{"router":"r1","comment":"bad\\u0000nul"}',
                    headers={
                        "Content-Type": "application/json",
                        "X-CSRF-Token": csrf_s,
                        "Idempotency-Key": str(uuid.uuid4()),
                    },
                )
            assert r_stack_nul.status_code == 422
            assert isinstance(r_stack_nul.json()["detail"], str)


async def test_g37_dbapi_nul_byte_defense_in_depth_handlers() -> None:
    """G37: El manejador DBAPIError en main.py y deps.py convierte errores PG 0x00 en HTTP 422 sin falsos positivos."""
    from sqlalchemy.exc import DBAPIError, IntegrityError

    from src.api.deps import commit_or_handle_integrity, flush_or_handle_integrity
    from src.core.nul_guard import is_pg_nul_byte_error

    class _CharacterNotInRepertoireError(Exception):
        pgcode = "22021"

    _CharacterNotInRepertoireError.__name__ = "CharacterNotInRepertoireError"

    class _UntranslatableError(Exception):
        sqlstate = "22P05"

    _UntranslatableError.__name__ = "UntranslatableCharacterError"

    class _NotNullOrig(Exception):
        pgcode = "23502"

    nul_exc = DBAPIError("SELECT 1", {}, Exception('invalid byte sequence for encoding "UTF8": 0x00'))
    repertoire_exc = DBAPIError("SELECT 1", {}, _CharacterNotInRepertoireError("bad utf8"))
    untranslatable_exc = DBAPIError("SELECT 1", {}, _UntranslatableError("untranslatable"))
    not_null_exc = IntegrityError(
        "INSERT", {}, _NotNullOrig('null value in column "name" violates not-null constraint')
    )
    other_dbapi_exc = DBAPIError("SELECT 1", {}, Exception("connection reset by peer"))

    assert is_pg_nul_byte_error(nul_exc) is True
    assert is_pg_nul_byte_error(repertoire_exc) is True
    assert is_pg_nul_byte_error(untranslatable_exc) is True
    assert is_pg_nul_byte_error(not_null_exc) is False
    assert is_pg_nul_byte_error(other_dbapi_exc) is False

    # deps.py flush_or_handle_integrity & commit_or_handle_integrity
    fake_db = MagicMock(spec=AsyncSession)
    fake_db.flush = AsyncMock(side_effect=nul_exc)
    fake_db.commit = AsyncMock(side_effect=nul_exc)
    fake_db.rollback = AsyncMock()

    with pytest.raises(HTTPException) as exc_flush:
        await flush_or_handle_integrity(fake_db)
    assert exc_flush.value.status_code == 422
    fake_db.rollback.assert_awaited()

    fake_db.rollback.reset_mock()
    with pytest.raises(HTTPException) as exc_commit:
        await commit_or_handle_integrity(fake_db)
    assert exc_commit.value.status_code == 422
    fake_db.rollback.assert_awaited()

    # Non-NUL DBAPIError re-raises normally after rollback
    fake_db.commit = AsyncMock(side_effect=other_dbapi_exc)
    fake_db.rollback.reset_mock()
    with pytest.raises(DBAPIError):
        await commit_or_handle_integrity(fake_db)
    fake_db.rollback.assert_awaited_once()

    # App-level @app.exception_handler(DBAPIError) when DB raises 0x00 directly on a query
    db_query_fail = MagicMock(spec=AsyncSession)
    db_query_fail.execute = AsyncMock(side_effect=nul_exc)
    db_query_fail.scalar = AsyncMock(side_effect=nul_exc)
    db_query_fail.commit = AsyncMock()
    db_query_fail.rollback = AsyncMock()
    app.dependency_overrides[get_db_session] = lambda: db_query_fail
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://testserver",
        ) as async_client:
            resp = await async_client.post(
                "/api/v1/auth/login",
                json={
                    "tenant_slug": "isp-demo",
                    "username_or_email": "clean_user",
                    "password": "MockE2eAdminPass2026!",
                },
            )
        assert resp.status_code == 422, resp.text
    finally:
        app.dependency_overrides.pop(get_db_session, None)
