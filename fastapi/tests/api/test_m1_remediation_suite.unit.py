# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Suite RED-to-GREEN M1: Items #1-#9 (JWT preferred_username, STIG password history,
WallboardHeartbeatRequest, RBAC require_action, Switching 502, Drift Auto-Revert + CIS-ISP-6,
SD-WAN WireGuard real, Field Ops telemetria en vivo, SLA empty-state).
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import jwt
import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from pydantic import ValidationError

from src.api.deps import build_audit_actor
from src.api.v1 import approvals as approvals_api
from src.api.v1 import auth as auth_api
from src.api.v1 import compliance as compliance_api
from src.api.v1 import field_ops as field_ops_api
from src.api.v1 import maintenance as maintenance_api
from src.api.v1 import notification_channels as notif_api
from src.api.v1 import sdwan as sdwan_api
from src.api.v1 import sessions as sessions_api
from src.api.v1 import sla as sla_api
from src.api.v1 import subscribers as subscribers_api
from src.api.v1 import switching as switching_api
from src.api.v1 import system as system_api
from src.api.v1 import traffic_flow as traffic_flow_api
from src.api.v1 import users as users_api
from src.core.audit import audit_actor_from_claims, sanitize_sensitive_data
from src.core.config import settings
from src.core.crypto import hash_password, verify_password
from src.db.session import get_db_session
from src.main import app
from src.mikrotik.client import MikrotikApiError, MikrotikConnectionError
from src.mikrotik.normalizers import extract_ping_rtts_and_loss, parse_ros7_ping_time_ms
from src.models.core import SystemRoleEnum, Tenant, TenantStatusEnum, User
from src.models.inventory import Router, RouterNetworkRoleEnum
from src.models.ipam import CustomerService, CustomerServiceTypeEnum, ONUModeEnum, SubscriberDevice
from src.models.operations import ApprovalRequest, ApprovalStatusEnum, CriticalActionTypeEnum, SdwanSpokeTunnel
from src.schemas.enterprise import (
    CisAutoHardenRequest,
    ConfigDriftRevertRequest,
    DhcpSnoopingEnableRequest,
    RogueDhcpIsolatePortRequest,
    SdwanProvisionSpokeRequest,
)
from src.schemas.field_ops import FieldVerifySubscriberRequest
from src.schemas.inventory import CreateMaintenanceWindowRequest
from src.schemas.notifications import NotificationChannelCreateRequest
from src.schemas.traffic_flow import TrafficMitigationRequest
from src.schemas.users import AssignUserTenantRequest, ChangePasswordRequest
from tests.conftest import FakeAsyncRedis, make_asserting_audit_mock


class _OneRowResult:
    def __init__(self, single: Any = None, rows: list[Any] | None = None) -> None:
        self._single = single
        self._rows = rows if rows is not None else ([single] if single is not None else [])

    def scalar_one_or_none(self) -> Any:
        return self._single

    def scalars(self) -> "_OneRowResult":
        return self

    def all(self) -> list[Any]:
        return list(self._rows)


class _PasswordHistoryMockDb:
    def __init__(self, user: User) -> None:
        self.user = user
        self.committed = False
        self.added: list[Any] = []

    async def execute(self, stmt: Any, *args: Any, **kwargs: Any) -> _OneRowResult:
        return _OneRowResult(single=self.user)

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.committed = True


async def _register_auth_headers(
    fake_redis: FakeAsyncRedis,
    role: SystemRoleEnum,
    username: str = "m1_tester",
    tid: uuid.UUID | None = None,
    uid: uuid.UUID | None = None,
) -> tuple[uuid.UUID, uuid.UUID, dict[str, str]]:
    tenant_id = tid or uuid.uuid4()
    user_id = uid or uuid.uuid4()
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await fake_redis.hset(
        f"rg:{tenant_id}:sess:{sid}",
        mapping={"session_id": sid, "user_id": str(user_id), "username": username, "role": role.value},
    )
    tok = auth_api.create_jwt_access_token(
        str(user_id), str(tenant_id), "m1-isp", sid, role.value, True, preferred_username=username
    )
    return tenant_id, user_id, {"Authorization": f"Bearer {tok}", "Idempotency-Key": str(uuid.uuid4())}


# =============================================================================
# ITEM #1 — JWT preferred_username & Audit Actor Attribution
# =============================================================================


@pytest.mark.asyncio
async def test_jwt_preferred_username_and_audit_actor_attribution(fake_redis: FakeAsyncRedis) -> None:
    tid = uuid.uuid4()
    uid = uuid.uuid4()

    # 1. Compatibilidad 6 args (sin preferred_username) y 7 args (con preferred_username)
    tok_6 = auth_api.create_jwt_access_token(str(uid), str(tid), "isp", "s1", SystemRoleEnum.SUPPORT_L2.value, True)
    claims_6 = jwt.decode(tok_6, settings.ROSGRID_JWT_SECRET_KEY, algorithms=["HS256"])
    assert "preferred_username" not in claims_6

    tok_7 = auth_api.create_jwt_access_token(
        str(uid), str(tid), "isp", "s1", SystemRoleEnum.SUPPORT_L2.value, True, preferred_username="alice_noc"
    )
    claims_7 = jwt.decode(tok_7, settings.ROSGRID_JWT_SECRET_KEY, algorithms=["HS256"])
    assert claims_7["preferred_username"] == "alice_noc"

    # 2. audit_actor_from_claims prioriza preferred_username sobre username y sub
    actor = audit_actor_from_claims(
        {"sub": str(uid), "tid": str(tid), "rol": "SUPPORT_L2", "preferred_username": "alice_noc"}
    )
    assert actor["actor_username"] == "alice_noc"

    # 3. Redacción WORM de auth_key / auth-key
    sanitized = sanitize_sensitive_data({"auth-key": "topsecret", "ospf_auth_key": "topsecret", "interface": "ether1"})
    assert sanitized["auth-key"] == "[REDACTED]"
    assert sanitized["ospf_auth_key"] == "[REDACTED]"
    assert sanitized["interface"] == "ether1"


@pytest.mark.asyncio
async def test_api_v1_audit_callers_use_real_preferred_username(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
) -> None:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    claims = {
        "sub": str(uid),
        "tid": str(tid),
        "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value,
        "preferred_username": "real_alice",
    }
    req = MagicMock()
    req.client = MagicMock(host="10.10.0.5")
    req.headers = {"User-Agent": "pytest-m1"}
    req.url = MagicMock(scheme="http")

    # approvals.reject_request
    db_app = AsyncMock()
    pending_app = ApprovalRequest(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=uuid.uuid4(),
        requested_by=uuid.uuid4(),
        action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
        summary="Test reject",
        requester_justification="Justificación técnica M1",
        ros_rest_method="PUT",
        ros_rest_path="/ip/firewall/filter",
        request_payload={"chain": "input"},
        status=ApprovalStatusEnum.PENDING,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        created_at=datetime.now(UTC),
    )
    db_app.get.return_value = pending_app
    with (
        patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_app_audit,
        patch("src.api.v1.approvals.publish_maker_checker_event", AsyncMock()),
    ):
        await approvals_api.reject_request(
            pending_app.id,
            approvals_api.RejectRequestPayload(review_comment="Denegado en prueba M1"),
            request=req,
            claims=claims,
            db=db_app,
        )
    assert mock_app_audit.call_args.kwargs["actor_username"] == "real_alice"

    # notification_channels.create_channel
    db_notif = AsyncMock()
    db_notif.add = MagicMock()
    with (
        patch("src.api.v1.notification_channels._validate_channel_config_ssrf", AsyncMock()),
        patch("src.api.v1.notification_channels.write_audit_log", make_asserting_audit_mock()) as mock_notif_audit,
    ):

        async def _set_ts(obj: Any) -> None:
            obj.created_at = datetime.now(UTC)
            obj.updated_at = datetime.now(UTC)

        db_notif.refresh = AsyncMock(side_effect=_set_ts)
        await notif_api.create_channel(
            NotificationChannelCreateRequest(
                name="NOC Telegram",
                channel_type="TELEGRAM_BOT",
                is_enabled=True,
                config={"bot_token": "fake-bot-token", "chat_id": "12345"},
                subscribed_events=["ROUTER_OFFLINE"],
            ),
            request=req,
            claims=claims,
            db=db_notif,
        )
    assert mock_notif_audit.call_args.kwargs["actor_username"] == "real_alice"

    # maintenance.create_maintenance_window
    db_maint = AsyncMock()
    db_maint.add = MagicMock()

    async def _set_maint_ts(obj: Any) -> None:
        obj.id = uuid.uuid4()
        obj.is_cancelled = False
        obj.created_at = datetime.now(UTC)

    db_maint.refresh = AsyncMock(side_effect=_set_maint_ts)
    with patch("src.api.v1.maintenance.write_audit_log", make_asserting_audit_mock()) as mock_maint_audit:
        await maintenance_api.create_maintenance_window(
            CreateMaintenanceWindowRequest(
                title="Ventana M1",
                reason="Prueba atribución actor real",
                target_tag="core",
                starts_at=datetime.now(UTC),
                ends_at=datetime.now(UTC) + timedelta(hours=1),
                suppress_alerts=True,
            ),
            request=req,
            claims=claims,
            db=db_maint,
        )
    assert mock_maint_audit.call_args.kwargs["actor_username"] == "real_alice"

    # sessions.terminate_session
    db_sess = AsyncMock()
    with (
        patch("src.api.v1.sessions.get_redis_client", return_value=fake_redis),
        patch("src.api.v1.sessions.kill_session", AsyncMock(return_value=True)),
        patch("src.api.v1.sessions.set_tenant_context", AsyncMock()),
        patch("src.api.v1.sessions.write_audit_log", make_asserting_audit_mock()) as mock_sess_audit,
    ):
        await sessions_api.terminate_session("sid-test-1", request=req, claims=claims, db=db_sess)
    assert mock_sess_audit.call_args.kwargs["actor_username"] == "real_alice"

    # system.save_isp_siem_config & report_ui_error_telemetry
    db_sys = AsyncMock()
    with (
        patch(
            "src.api.v1.system.update_siem_forwarder_config",
            AsyncMock(
                return_value=SimpleNamespace(
                    enabled=True, protocol="LOKI_HTTP", host="loki", port=3100, has_auth_token=False
                )
            ),
        ),
        patch("src.api.v1.system.write_audit_log", make_asserting_audit_mock()) as mock_sys_audit,
    ):
        await system_api.save_isp_siem_config(MagicMock(), request=req, claims=claims, db=db_sys)
    assert mock_sys_audit.call_args.kwargs["actor_username"] == "real_alice"

    # users.reassign_user_tenant
    target_tenant = Tenant(id=uuid.uuid4(), name="Beta", slug="beta", status=TenantStatusEnum.ACTIVE)
    target_user = User(
        id=uuid.uuid4(),
        tenant_id=tid,
        username="bob_target",
        email="bob@test.local",
        full_name="Bob",
        password_hash="h",
        role=SystemRoleEnum.SUPPORT_L1,
        is_active=True,
        is_locked=False,
        failed_login_attempts=0,
        totp_enabled=False,
        has_all_routers_access=False,
        allowed_cidr_list=[],
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db_usr = AsyncMock()
    db_usr.execute.side_effect = [
        _OneRowResult(single=target_user),
        _OneRowResult(single=target_tenant),
        _OneRowResult(single=None),
        _OneRowResult(single=None),
    ]
    with (
        patch("src.api.v1.users.set_tenant_context", AsyncMock()),
        patch("src.api.v1.users.kill_all_user_sessions", AsyncMock()),
        patch("src.api.v1.users.write_audit_log", make_asserting_audit_mock()) as mock_usr_audit,
    ):
        await users_api.reassign_user_tenant(
            target_user.id,
            AssignUserTenantRequest(tenant_id=target_tenant.id, role=SystemRoleEnum.SUPPORT_L2),
            request=req,
            claims=claims,
            db=db_usr,
        )
    assert mock_usr_audit.call_args.kwargs["actor_username"] == "real_alice"


# =============================================================================
# ITEM #2 — STIG 5-Generation Password History
# =============================================================================


@pytest.mark.asyncio
async def test_stig_5_generation_password_history_enforced_self_and_admin(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
) -> None:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    p1 = "PasswordGen1!2026"
    p1_hash = hash_password(p1)
    user = User(
        id=uid,
        tenant_id=tid,
        username="stig_user",
        email="stig@rosgrid.local",
        full_name="STIG User",
        password_hash=p1_hash,
        password_history_hashes=[p1_hash],
        role=SystemRoleEnum.SUPPORT_L2,
        is_active=True,
        is_locked=False,
        failed_login_attempts=0,
        totp_enabled=False,
        has_all_routers_access=False,
    )
    mock_db = _PasswordHistoryMockDb(user)
    app.dependency_overrides[get_db_session] = lambda: mock_db
    _, _, user_hdrs = await _register_auth_headers(fake_redis, SystemRoleEnum.SUPPORT_L2, "stig_user", tid, uid)
    _, _, admin_hdrs = await _register_auth_headers(
        fake_redis, SystemRoleEnum.TENANT_ADMIN, "admin_stig", tid, uuid.uuid4()
    )

    try:
        pwds = [p1, "PasswordGen2!2026", "PasswordGen3!2026", "PasswordGen4!2026", "PasswordGen5!2026"]
        for prev_pwd, next_pwd in zip(pwds, pwds[1:], strict=False):
            res = await async_client.post(
                "/api/v1/users/change-password",
                json={"current_password": prev_pwd, "new_password": next_pwd},
                headers={**user_hdrs, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert res.status_code == 200
        assert len(user.password_history_hashes) == 5

        # Reutilizar P1..P4 por auto-cambio o reset admin -> 400 STIG V-222545
        res_reuse_self = await async_client.post(
            "/api/v1/users/change-password",
            json={"current_password": pwds[-1], "new_password": p1},
            headers={**user_hdrs, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert res_reuse_self.status_code == 400
        assert "últimas 5 contraseñas" in res_reuse_self.json()["detail"]

        res_reuse_admin = await async_client.post(
            "/api/v1/users/change-password",
            json={"user_id": str(uid), "new_password": pwds[1]},
            headers={**admin_hdrs, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert res_reuse_admin.status_code == 400

        # Cambiar a P6 expulsa P1 de las 5 generaciones; P1 ahora se acepta, P2 sigue bloqueado
        res_p6 = await async_client.post(
            "/api/v1/users/change-password",
            json={"user_id": str(uid), "new_password": "PasswordGen6!2026"},
            headers={**admin_hdrs, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert res_p6.status_code == 200
        assert len(user.password_history_hashes) == 5

        res_p2_still_blocked = await async_client.post(
            "/api/v1/users/change-password",
            json={"user_id": str(uid), "new_password": pwds[1]},
            headers={**admin_hdrs, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert res_p2_still_blocked.status_code == 400

        res_p1_aged_out = await async_client.post(
            "/api/v1/users/change-password",
            json={"user_id": str(uid), "new_password": p1},
            headers={**admin_hdrs, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert res_p1_aged_out.status_code == 200
    finally:
        app.dependency_overrides.pop(get_db_session, None)


# =============================================================================
# ITEM #3 & #4 — Strict Heartbeat Schema & RBAC require_action Overrides
# =============================================================================


@pytest.mark.asyncio
async def test_wallboard_heartbeat_strict_422_and_rbac_require_action_overrides(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
) -> None:
    tid, uid_noc, noc_hdrs = await _register_auth_headers(fake_redis, SystemRoleEnum.NOC_MONITOR, "noc_wall")
    # 1. Extra field -> HTTP 422 (ConfigDict extra="forbid")
    res_422 = await async_client.post(
        "/api/v1/sessions/heartbeat",
        json={"current_view_path": "/noc-wallboard", "injected_extra": True},
        headers=noc_hdrs,
    )
    assert res_422.status_code == 422

    # Valid NOC_MONITOR -> 200
    res_200 = await async_client.post(
        "/api/v1/sessions/heartbeat",
        json={"current_view_path": "/noc-wallboard"},
        headers={**noc_hdrs, "Idempotency-Key": str(uuid.uuid4())},
    )
    assert res_200.status_code == 200

    # 2. Override DENY en Redis bloquea PUT /rbac/roles/... y GET /tenants para TENANT_ADMIN
    _, _, ta_hdrs = await _register_auth_headers(fake_redis, SystemRoleEnum.TENANT_ADMIN, "ta_override", tid=tid)
    await fake_redis.set(f"rg:{tid}:rbac:TENANT_ADMIN", json.dumps({"USER_MANAGEMENT": "DENY"}))
    res_rbac_403 = await async_client.put(
        "/api/v1/rbac/roles/SUPPORT_L2/permissions",
        json={"permissions": {"L1_OPERATIONS": "ALLOW"}},
        headers=ta_hdrs,
    )
    assert res_rbac_403.status_code == 403
    res_ten_403 = await async_client.get("/api/v1/tenants", headers=ta_hdrs)
    assert res_ten_403.status_code == 403

    # 3. Override DENY en L1_OPERATIONS bloquea WebFig L1 GET
    rid = uuid.uuid4()
    _, _, l2_hdrs = await _register_auth_headers(fake_redis, SystemRoleEnum.SUPPORT_L2, "l2_override", tid=tid)
    await fake_redis.set(f"rg:{tid}:rbac:SUPPORT_L2", json.dumps({"L1_OPERATIONS": "DENY"}))
    res_wf_403 = await async_client.get(f"/api/v1/routers/{rid}/webfig/interfaces", headers=l2_hdrs)
    assert res_wf_403.status_code == 403

    # 4. INVENTORY_MANAGER bloqueado en /safemode/confirm por POLICY_MATRIX L1_OPERATIONS=DENY
    _, _, inv_hdrs = await _register_auth_headers(fake_redis, SystemRoleEnum.INVENTORY_MANAGER, "inv_mgr", tid=tid)
    res_sm_403 = await async_client.post(
        f"/api/v1/routers/{rid}/webfig/system/safemode/confirm",
        headers=inv_hdrs,
    )
    assert res_sm_403.status_code == 403


# =============================================================================
# ITEM #5 — Switching Real Error Propagation & Client Cleanup
# =============================================================================


@pytest.mark.asyncio
async def test_switching_propagates_errors_with_worm_audit_and_closes_client() -> None:
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": "TENANT_ADMIN", "preferred_username": "sw_op"}
    req = MagicMock(client=MagicMock(host="10.0.0.5"), headers={})
    router_obj = Router(
        id=rid,
        tenant_id=tid,
        display_name="CRS-Edge-01",
        network_role=RouterNetworkRoleEnum.DISTRIBUTION_SWITCH,
        api_base_url="https://10.0.0.5:443",
    )
    db = AsyncMock()
    db.execute.return_value = _OneRowResult(single=router_obj)

    client = AsyncMock()
    client.close = AsyncMock()
    with (
        patch("src.api.v1.switching.get_router_and_client", AsyncMock(return_value=(router_obj, client))),
        patch("src.api.v1.switching.execute_safe_mutation", AsyncMock(side_effect=MikrotikConnectionError("Timeout"))),
        patch("src.api.v1.switching.write_audit_log", make_asserting_audit_mock()) as mock_audit,
        pytest.raises(HTTPException) as exc_snoop,
    ):
        await switching_api.enable_dhcp_snooping(
            DhcpSnoopingEnableRequest(router_id=rid, bridge_name="bridge1", enabled=True),
            request=req,
            db=db,
            claims=claims,
        )
    assert exc_snoop.value.status_code == 502
    client.close.assert_awaited_once()
    assert mock_audit.call_args.kwargs["status_code"] == 502
    assert mock_audit.call_args.kwargs["after_state"]["status"] == "FAILED"

    client2 = AsyncMock()
    client2.close = AsyncMock()
    with (
        patch("src.api.v1.switching.get_router_and_client", AsyncMock(return_value=(router_obj, client2))),
        patch("src.api.v1.switching.execute_safe_mutation", AsyncMock(side_effect=RuntimeError("Port busy"))),
        patch("src.api.v1.switching.write_audit_log", make_asserting_audit_mock()) as mock_audit2,
        pytest.raises(HTTPException) as exc_iso,
    ):
        await switching_api.isolate_rogue_port(
            RogueDhcpIsolatePortRequest(router_id=rid, interface_name="ether4", reason="Rogue server detected"),
            request=req,
            db=db,
            claims=claims,
        )
    assert exc_iso.value.status_code == 502
    client2.close.assert_awaited_once()
    assert mock_audit2.call_args.kwargs["status_code"] == 502
    assert mock_audit2.call_args.kwargs["after_state"]["state"] == "ISOLATION_FAILED"

    # _mutate_bridge_snooping_on_ros propaga MikrotikConnectionError en paso 2/3
    bad_client = AsyncMock()
    bad_client.post.side_effect = [{"ok": True}, MikrotikConnectionError("Link down")]
    with pytest.raises(MikrotikConnectionError):
        await switching_api._mutate_bridge_snooping_on_ros(
            bad_client,
            DhcpSnoopingEnableRequest(router_id=rid, bridge_name="bridge1", enabled=True, add_dhcp_option82=True),
            ["ether1"],
        )

    # GETs propagan 403 de get_router_and_client en lugar de retornar []
    with (
        patch(
            "src.api.v1.switching.get_router_and_client",
            AsyncMock(side_effect=HTTPException(status_code=403, detail="Denied")),
        ),
        pytest.raises(HTTPException) as exc_get_403,
    ):
        await switching_api.get_dhcp_snooping_state(router_id=rid, db=db, claims=claims)
    assert exc_get_403.value.status_code == 403

    with (
        patch(
            "src.api.v1.switching.get_router_and_client",
            AsyncMock(side_effect=HTTPException(status_code=403, detail="Denied")),
        ),
        pytest.raises(HTTPException) as exc_alerts_403,
    ):
        await switching_api.list_rogue_dhcp_alerts(router_id=rid, db=db, claims=claims)
    assert exc_alerts_403.value.status_code == 403


# =============================================================================
# ITEM #6 — Config Drift Auto-Revert (All Templates) & CIS-ISP-6 Key Hardening
# =============================================================================


@pytest.mark.asyncio
async def test_compliance_revert_all_4_baselines_and_idempotency() -> None:
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": "TENANT_ADMIN", "preferred_username": "comp_op"}
    req = MagicMock(client=MagicMock(host="10.0.0.10"), headers={})

    async def _run_coro(client: Any, menu: str, action: str, coro_fn: Any, **kw: Any) -> Any:
        return await coro_fn()

    for role_key, role_enum in [
        ("BRANCH", RouterNetworkRoleEnum.CORPORATE_CPE),
        ("EDGE", RouterNetworkRoleEnum.CORE),
        ("CORE", RouterNetworkRoleEnum.CORE),
        ("CAMPUS", RouterNetworkRoleEnum.DISTRIBUTION_SWITCH),
    ]:
        router_obj = Router(
            id=rid,
            tenant_id=tid,
            display_name=f"R-{role_key}",
            network_role=role_enum,
            api_base_url="https://10.0.0.1:443",
        )
        tpl = SimpleNamespace(id=uuid.uuid4(), baseline_rsc_content=compliance_api.DEFAULT_BASELINE_TEMPLATES[role_key])
        db = AsyncMock()
        db.execute.side_effect = [_OneRowResult(single=router_obj), _OneRowResult(single=tpl)]

        client = AsyncMock()
        client.get.side_effect = lambda ep: (
            [
                {"name": "telnet", ".id": "*1"},
                {"name": "ftp", ".id": "*2"},
                {"name": "www", ".id": "*3"},
                {"name": "api", ".id": "*4"},
                {"name": "winbox", ".id": "*5"},
            ]
            if ep == "/ip/service"
            else ([{"name": "bridge-lan", ".id": "*B1"}] if ep == "/interface/bridge" else [])
        )
        client.post = AsyncMock(return_value={})
        client.patch = AsyncMock(return_value={})
        client.put = AsyncMock(return_value={})
        client.close = AsyncMock()

        with (
            patch("src.api.v1.compliance.get_router_and_client", AsyncMock(return_value=(router_obj, client))),
            patch("src.api.v1.compliance.execute_safe_mutation", AsyncMock(side_effect=_run_coro)),
            patch("src.api.v1.compliance.write_audit_log", make_asserting_audit_mock()) as mock_audit,
        ):
            res = await compliance_api.revert_config_drift(
                ConfigDriftRevertRequest(router_id=rid, template_id=tpl.id),
                request=req,
                db=db,
                claims=claims,
            )
        mock_audit.assert_awaited_once()
        assert mock_audit.call_args.kwargs["actor_username"] == "comp_op"
        assert mock_audit.call_args.kwargs["router_display_name"] == f"R-{role_key}"
        expected_total = len(compliance_api._parse_baseline_commands(tpl.baseline_rsc_content))
        assert res.status == "REVERTED_SUCCESSFULLY"
        assert res.applied_commands == expected_total
        assert res.skipped_commands == 0
        assert res.unsupported_commands == []
        client.close.assert_awaited_once()

    # Mixto (idempotente + comando no soportado) -> PARTIALLY_REVERTED
    mixed_tpl = SimpleNamespace(
        id=uuid.uuid4(),
        baseline_rsc_content=(
            "/ip dns set allow-remote-requests=no\n"
            "/ip firewall filter add chain=input connection-state=invalid action=drop\n"
            "/container add remote-image=alpine\n"
        ),
    )
    router_obj = Router(
        id=rid,
        tenant_id=tid,
        display_name="R-MIX",
        network_role=RouterNetworkRoleEnum.CORE,
        api_base_url="https://10.0.0.1:443",
    )
    db_mix = AsyncMock()
    db_mix.execute.side_effect = [_OneRowResult(single=router_obj), _OneRowResult(single=mixed_tpl)]
    mix_client = AsyncMock()
    mix_client.get.return_value = [{"chain": "input", "connection-state": "invalid", "action": "drop"}]
    mix_client.post = AsyncMock(return_value={})
    mix_client.put = AsyncMock(return_value={})
    mix_client.close = AsyncMock()

    with (
        patch("src.api.v1.compliance.get_router_and_client", AsyncMock(return_value=(router_obj, mix_client))),
        patch("src.api.v1.compliance.execute_safe_mutation", AsyncMock(side_effect=_run_coro)),
        patch("src.api.v1.compliance.write_audit_log", make_asserting_audit_mock()) as mock_mix_audit,
    ):
        res_mix = await compliance_api.revert_config_drift(
            ConfigDriftRevertRequest(router_id=rid, template_id=mixed_tpl.id),
            request=req,
            db=db_mix,
            claims=claims,
        )
    mock_mix_audit.assert_awaited_once()
    assert mock_mix_audit.call_args.kwargs["actor_username"] == "comp_op"
    assert mock_mix_audit.call_args.kwargs["router_display_name"] == "R-MIX"
    assert res_mix.status == "PARTIALLY_REVERTED"
    assert res_mix.applied_commands == 1
    assert res_mix.skipped_commands == 1
    assert res_mix.unsupported_commands == ["/container add remote-image=alpine"]
    mix_client.put.assert_not_awaited()


@pytest.mark.asyncio
async def test_cis_isp_6_no_hardcoded_key_and_audit_omits_secret(fake_redis: FakeAsyncRedis) -> None:
    assert all(
        "SecretOspfKey123" not in str(item.get("remediation_cmd", "")) for item in compliance_api.CIS_CATALOG_BASE
    )

    with pytest.raises(ValidationError):
        CisAutoHardenRequest(router_id=uuid.uuid4(), ospf_auth_key="short")

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    isp_rules = [r.model_dump() for r in compliance_api._build_default_cis_rules("ISP")]
    await fake_redis.set(
        f"rg:{tid}:cis_policies_config",
        json.dumps({"profile": "ISP", "updated_at": datetime.now(UTC).isoformat(), "rules": isp_rules}),
    )
    claims = {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": "TENANT_ADMIN", "preferred_username": "cis_op"}
    req = MagicMock(client=MagicMock(host="10.0.0.11"), headers={})
    router_obj = Router(
        id=rid,
        tenant_id=tid,
        display_name="ISP-Core",
        network_role=RouterNetworkRoleEnum.CORE,
        api_base_url="https://10.0.0.11:443",
    )

    async def _run_coro(client: Any, menu: str, action: str, coro_fn: Any, **kw: Any) -> Any:
        return await coro_fn()

    generated_keys: list[str] = []
    for _ in range(2):
        db = AsyncMock()
        db.execute.return_value = _OneRowResult(single=router_obj)
        c = AsyncMock()
        c.get.return_value = [{".id": "*o1"}]
        c.patch = AsyncMock(return_value={})
        c.close = AsyncMock()
        with (
            patch("src.api.v1.compliance.get_redis_client", return_value=fake_redis),
            patch("src.api.v1.compliance.get_router_and_client", AsyncMock(return_value=(router_obj, c))),
            patch("src.api.v1.compliance.execute_safe_mutation", AsyncMock(side_effect=_run_coro)),
            patch("src.api.v1.compliance.write_audit_log", make_asserting_audit_mock()) as mock_audit,
        ):
            res = await compliance_api.auto_harden_router(
                rid,
                CisAutoHardenRequest(router_id=rid, directive_codes_to_apply=["CIS-ISP-6"]),
                request=req,
                db=db,
                claims=claims,
            )
        assert res.generated_ospf_auth_key is not None
        assert len(res.generated_ospf_auth_key) >= 24
        assert res.generated_ospf_auth_key not in res.remediation_script
        assert res.generated_ospf_auth_key not in json.dumps(mock_audit.call_args.kwargs.get("after_state", {}))
        c.patch.assert_awaited_once_with(
            "/routing/ospf/interface-template/*o1",
            json_data={"auth": "sha256", "auth-key": res.generated_ospf_auth_key},
        )
        generated_keys.append(res.generated_ospf_auth_key)
    assert generated_keys[0] != generated_keys[1]


# =============================================================================
# ITEM #7, #8, #9 — SD-WAN WireGuard, Field Ops Telemetry, SLA Empty State
# =============================================================================


@pytest.mark.asyncio
async def test_sdwan_wireguard_fixture_and_unreachable_fallback() -> None:
    fixture_path = (
        Path(__file__).resolve().parents[1] / "fixtures" / "mikrotik" / "wireguard" / "active_hub_spoke_peers.json"
    )
    fx = json.loads(fixture_path.read_text(encoding="utf-8"))

    tid = uuid.uuid4()
    hub_id = uuid.uuid4()
    spoke_id = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": "TENANT_ADMIN", "preferred_username": "sdwan_op"}
    req = MagicMock(client=MagicMock(host="10.0.0.20"), headers={})
    hub_r = Router(
        id=hub_id,
        tenant_id=tid,
        display_name="Hub-01",
        network_role=RouterNetworkRoleEnum.CORE,
        api_base_url="https://200.1.1.1:443",
    )
    spoke_r = Router(
        id=spoke_id,
        tenant_id=tid,
        display_name="Spoke-01",
        network_role=RouterNetworkRoleEnum.CORPORATE_CPE,
        api_base_url="https://190.2.2.2:443",
    )

    # 1. Fallo en aprovisionamiento -> HTTP 502 sin commit de túnel ACTIVE
    db_fail = AsyncMock()
    db_fail.execute.side_effect = [_OneRowResult(single=hub_r), _OneRowResult(single=spoke_r)]
    hub_c = AsyncMock(close=AsyncMock())
    spoke_c = AsyncMock(close=AsyncMock())
    spoke_c.get.side_effect = MikrotikConnectionError("Spoke unreachable")
    with (
        patch("src.api.v1.sdwan.get_router_and_client", AsyncMock(side_effect=[(hub_r, hub_c), (spoke_r, spoke_c)])),
        pytest.raises(HTTPException) as exc_502,
    ):
        await sdwan_api.provision_spoke_tunnel(
            SdwanProvisionSpokeRequest(hub_router_id=hub_id, spoke_router_id=spoke_id, spoke_name="Branch-A"),
            request=req,
            db=db_fail,
            claims=claims,
        )
    assert exc_502.value.status_code == 502
    db_fail.commit.assert_not_awaited()
    hub_c.close.assert_awaited_once()
    spoke_c.close.assert_awaited_once()

    # 2. Topología con fixture real -> rx/tx/latency/ACTIVE; y Hub caído -> 0/0/0.0/DOWN
    tunnel_obj = SdwanSpokeTunnel(
        id=uuid.uuid4(),
        tenant_id=tid,
        hub_router_id=hub_id,
        spoke_router_id=spoke_id,
        spoke_name="Maracaibo-Branch",
        interface_name="wg-sdwan0",
        allocated_subnet="10.250.0.0/31",
        hub_endpoint="200.1.1.1:51820",
        spoke_public_key=fx["spoke_interfaces"][0]["public-key"],
        routing_protocol="OSPF",
        multi_wan_failover_enabled=True,
        status="ACTIVE",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db_topo = AsyncMock()
    db_topo.execute.side_effect = [_OneRowResult(rows=[tunnel_obj]), _OneRowResult(rows=[hub_r])]
    live_hub_c = AsyncMock(close=AsyncMock())
    live_hub_c.get.return_value = fx["hub_peers"]
    live_hub_c.post.return_value = fx["hub_ping_ok"]
    with patch("src.api.v1.sdwan.get_router_and_client", AsyncMock(return_value=(hub_r, live_hub_c))):
        topo_ok = await sdwan_api.get_sdwan_topology(tid, db=db_topo, claims=claims)
    assert topo_ok.active_spokes == 1
    assert topo_ok.tunnels[0].rx_bytes == 987654
    assert topo_ok.tunnels[0].tx_bytes == 1234567
    assert topo_ok.tunnels[0].latency_ms == 6.4

    db_down = AsyncMock()
    db_down.execute.side_effect = [_OneRowResult(rows=[tunnel_obj]), _OneRowResult(rows=[hub_r])]
    with patch("src.api.v1.sdwan.get_router_and_client", AsyncMock(side_effect=MikrotikConnectionError("Hub down"))):
        topo_down = await sdwan_api.get_sdwan_topology(tid, db=db_down, claims=claims)
    assert topo_down.down_spokes == 1
    assert topo_down.tunnels[0].rx_bytes == 0
    assert topo_down.tunnels[0].tx_bytes == 0
    assert topo_down.tunnels[0].latency_ms == 0.0
    assert topo_down.tunnels[0].status == "DOWN"


@pytest.mark.asyncio
async def test_field_ops_ping_timeout_queue_fallback_and_sla_empty_state() -> None:
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": "FIELD_TECH", "preferred_username": "tech_m1"}
    r_obj = Router(id=rid, tenant_id=tid, api_base_url="https://10.250.0.1:443", api_port=443)
    svc = CustomerService(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        endpoint_identifier="EP-TIMEOUT",
        service_type=CustomerServiceTypeEnum.PPPOE,
        pppoe_username="cli_timeout",
        onu_mac_address="AA:BB:CC:11:22:33",
        onu_mode=ONUModeEnum.ROUTER,
    )
    db = AsyncMock()
    db.execute.side_effect = [
        _OneRowResult(single=svc),
        _OneRowResult(single=r_obj),
        _OneRowResult(single=MagicMock(can_read=True)),
    ]

    # PPPoE activo ('3w2d' -> 1987200s) pero CPE no responde ICMP (timeout) y tráfico vía /queue/simple fallback
    c = AsyncMock()
    c.get.side_effect = [
        [{"address": "100.64.9.9", "caller-id": "AA:BB:CC:11:22:33", "uptime": "3w2d"}],  # /ppp/active
        [{"name": "SUB_EP-TIMEOUT", "target": "100.64.9.9/32", "rate": "45200/150400"}],  # /queue/simple
    ]
    c.post.side_effect = [
        [{"status": "timeout", "packet-loss": "100"}],  # /ping
        MikrotikApiError(400, "no such interface"),  # /interface/monitor-traffic fails -> fallback /queue/simple
    ]
    with patch("src.api.v1.field_ops._create_client_from_vault") as mock_v:
        mock_v.return_value.__aenter__.return_value = c
        res = await field_ops_api.verify_subscriber_live(
            svc.id,
            FieldVerifySubscriberRequest(customer_service_id=svc.id),
            db=db,
            claims=claims,
        )
    assert res.session_active is True
    assert res.uptime_seconds == 1987200
    assert res.ping_success is False
    assert res.ping_avg_ms is None
    assert res.ping_loss_pct == Decimal("100.00")
    assert res.traffic_rx_kbps == Decimal("150.40")
    assert res.traffic_tx_kbps == Decimal("45.20")

    # Item #9 — SLA empty-state honesty
    db_sla = AsyncMock()
    db_sla.execute.return_value = _OneRowResult(rows=[])
    sla_res = await sla_api.export_sla_report(db=db_sla, claims=claims)
    assert sla_res.total_targets_monitored == 0
    assert sla_res.global_uptime_percent == 0.0
    assert sla_res.total_contract_breaches == 0
    assert sla_res.total_downtime_minutes == 0.0
    assert sla_res.metrics == []


@pytest.mark.asyncio
async def test_m1_edge_branches_for_compliance_sdwan_switching_and_normalizers() -> None:
    # 1. Normalizers edge cases
    assert parse_ros7_ping_time_ms("bad-rtt") is None
    assert extract_ping_rtts_and_loss("not-a-list") == ([], 100.0)
    assert extract_ping_rtts_and_loss([123, {"status": "timeout"}, {"packet-loss": "100"}], expected_count=2) == (
        [],
        100.0,
    )
    rtts_ok, loss_ok = extract_ping_rtts_and_loss([{"avg-rtt": "4ms520us", "packet-loss": "0%"}], expected_count=1)
    assert rtts_ok == [4.52] and loss_ok == 0.0
    rtts_part, loss_part = extract_ping_rtts_and_loss([{"time": "10ms"}, {"status": "timeout"}], expected_count=2)
    assert rtts_part == [10.0] and loss_part == 50.0

    # 2. Compliance parser continuations, /export context headers, www-ssl guard, empty bridge, api error
    rsc = "/ip service\nset telnet,www-ssl disabled=yes\n/ip dns set \\\nallow-remote-requests=no\n"
    cmds = compliance_api._parse_baseline_commands(rsc)
    assert cmds == ["/ip service set telnet,www-ssl disabled=yes", "/ip dns set allow-remote-requests=no"]

    mock_c = AsyncMock()
    mock_c.get.side_effect = [
        [{"name": "telnet", ".id": "*1"}],
        [{"name": "telnet", ".id": "*1"}],
        [],
        [{"chain": "input"}],
        [{"chain": "input"}],
    ]
    assert await compliance_api._apply_ip_service_set(mock_c, ["www-ssl"], {"disabled": "yes"}) == "skipped"
    assert await compliance_api._apply_ip_service_set(mock_c, ["telnet"], {"disabled": "no"}) == "applied"
    assert await compliance_api._apply_bridge_set(mock_c, [], {"dhcp-snooping": "yes"}) == "skipped"
    assert await compliance_api._apply_bridge_set(mock_c, ["bridge1"], {"dhcp-snooping": "yes"}) == "applied"
    assert await compliance_api._apply_bridge_set(mock_c, ["bridge1"], {}) == "skipped"
    assert await compliance_api._apply_ip_service_set(mock_c, [], {"disabled": "yes"}) == "skipped"
    mock_c.put.side_effect = MikrotikApiError(400, "already exists")
    assert await compliance_api._apply_collection_add(mock_c, "/ip/firewall/filter", {"chain": "forward"}) == "skipped"
    mock_c.put.side_effect = MikrotikApiError(500, "internal failure")
    with pytest.raises(MikrotikApiError):
        await compliance_api._apply_collection_add(mock_c, "/ip/firewall/filter", {"chain": "forward"})
    assert (
        compliance_api._resolve_revert_telemetry(
            {"applied_commands": 0, "skipped_commands": 0, "unsupported_commands": ["/bad"]}
        )[3]
        == "UNSUPPORTED_BASELINE"
    )
    assert (
        compliance_api._resolve_revert_telemetry(
            {"applied_commands": 0, "skipped_commands": 1, "unsupported_commands": []}
        )[3]
        == "NO_CHANGES_APPLIED"
    )

    # 3. SD-WAN helper branches: subnet validation, IPv6 endpoint, existing peer PATCH, stale handshake DEGRADED
    with pytest.raises(HTTPException):
        sdwan_api._derive_p2p_tunnel_ips("not-a-cidr")
    with pytest.raises(HTTPException):
        sdwan_api._derive_p2p_tunnel_ips("10.0.0.1/32")
    assert sdwan_api._derive_p2p_tunnel_ips("10.250.0.0/30")[2] == "10.250.0.2"
    assert sdwan_api._split_endpoint_host_port("[2001:db8::1]:51821") == ("2001:db8::1", 51821)
    assert sdwan_api._split_endpoint_host_port("hub.example.com") == ("hub.example.com", 51820)
    assert sdwan_api._evaluate_tunnel_status(None, False) == "DOWN"
    assert sdwan_api._evaluate_tunnel_status({"last-handshake": "10m"}, True) == "DEGRADED"
    assert sdwan_api._evaluate_tunnel_status({"rx": "100", "tx": "0"}, False) == "DEGRADED"

    wg_c = AsyncMock()
    wg_c.get.return_value = [{"name": "wg-sdwan0", "public-key": "PK1"}]
    assert await sdwan_api._ensure_wireguard_interface(wg_c, uuid.uuid4(), "wg-sdwan0", 51820, "c") == "PK1"
    wg_c.get.return_value = [{"address": "10.250.0.1/31", "interface": "wg-sdwan0"}]
    await sdwan_api._ensure_wireguard_ip(wg_c, uuid.uuid4(), "wg-sdwan0", "10.250.0.1/31", "c")
    wg_c.get.return_value = [{".id": "*P9", "interface": "wg-sdwan0", "public-key": "PK2"}]
    with patch("src.api.v1.sdwan.execute_safe_mutation", AsyncMock(return_value={})) as mock_sm:
        await sdwan_api._ensure_wireguard_peer(wg_c, uuid.uuid4(), "wg-sdwan0", "PK2", "10.250.0.0/31", "c")
        mock_sm.assert_awaited_once()

    # 4. Switching HTTPException 502 audit + GET non-HTTPException fallback []
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": "TENANT_ADMIN", "preferred_username": "sw2"}
    req = MagicMock(client=MagicMock(host="10.0.0.5"), headers={})
    r_obj = Router(
        id=rid,
        tenant_id=tid,
        display_name="SW2",
        network_role=RouterNetworkRoleEnum.DISTRIBUTION_SWITCH,
        api_base_url="https://10.0.0.5:443",
    )
    db = AsyncMock()
    db.execute.return_value = _OneRowResult(single=r_obj)
    c_sw = AsyncMock(close=AsyncMock())
    with (
        patch("src.api.v1.switching.get_router_and_client", AsyncMock(return_value=(r_obj, c_sw))),
        patch(
            "src.api.v1.switching.execute_safe_mutation",
            AsyncMock(side_effect=HTTPException(status_code=502, detail="SM fail")),
        ),
        patch("src.api.v1.switching.write_audit_log", make_asserting_audit_mock()) as mock_sw_audit,
        pytest.raises(HTTPException),
    ):
        await switching_api.enable_dhcp_snooping(
            DhcpSnoopingEnableRequest(router_id=rid, bridge_name="b1", enabled=True),
            request=req,
            db=db,
            claims=claims,
        )
    mock_sw_audit.assert_awaited_once()
    assert mock_sw_audit.call_args.kwargs["actor_username"] == "sw2"
    assert mock_sw_audit.call_args.kwargs["router_display_name"] == "SW2"
    c_sw.close.assert_awaited_once()

    c_sw_get = AsyncMock(close=AsyncMock())
    c_sw_get.get.side_effect = RuntimeError("Read err")
    with patch("src.api.v1.switching.get_router_and_client", AsyncMock(return_value=(r_obj, c_sw_get))):
        assert await switching_api.get_dhcp_snooping_state(router_id=rid, db=db, claims=claims) == []
        assert await switching_api.list_rogue_dhcp_alerts(router_id=rid, db=db, claims=claims) == []
    assert c_sw_get.close.await_count == 2

    # 5. Field ops traffic parsing helpers & SD-WAN validation guards
    assert field_ops_api._parse_queue_rate_kbps("invalid") == (Decimal("0.00"), Decimal("0.00"))
    assert field_ops_api._bps_to_kbps("bad") == Decimal("0.00")

    # SD-WAN same-router 400 & cross-tenant topology 403
    hub_id = uuid.uuid4()
    hub_only = Router(
        id=hub_id,
        tenant_id=tid,
        display_name="HubOnly",
        network_role=RouterNetworkRoleEnum.CORE,
        api_base_url="https://10.0.0.9:443",
    )
    db_same = AsyncMock()
    db_same.execute.side_effect = [_OneRowResult(single=hub_only), _OneRowResult(single=hub_only)]
    with pytest.raises(HTTPException) as exc_same:
        await sdwan_api.provision_spoke_tunnel(
            SdwanProvisionSpokeRequest(hub_router_id=hub_id, spoke_router_id=hub_id, spoke_name="SameRouter"),
            request=req,
            db=db_same,
            claims=claims,
        )
    assert exc_same.value.status_code == 400

    with pytest.raises(HTTPException) as exc_sdwan_403:
        await sdwan_api.get_sdwan_topology(uuid.uuid4(), db=db, claims=claims)
    assert exc_sdwan_403.value.status_code == 403

    # SD-WAN empty public key -> 502
    spoke_id = uuid.uuid4()
    spoke_only = Router(
        id=spoke_id,
        tenant_id=tid,
        display_name="SpokeOnly",
        network_role=RouterNetworkRoleEnum.CORPORATE_CPE,
        api_base_url="https://10.0.0.10:443",
    )
    db_nokey = AsyncMock()
    db_nokey.execute.side_effect = [_OneRowResult(single=hub_only), _OneRowResult(single=spoke_only)]
    c_empty_h = AsyncMock(close=AsyncMock())
    c_empty_s = AsyncMock(close=AsyncMock())
    c_empty_s.get.return_value = [{"name": "wg-sdwan0"}]  # no public-key
    with (
        patch(
            "src.api.v1.sdwan.get_router_and_client",
            AsyncMock(side_effect=[(hub_only, c_empty_h), (spoke_only, c_empty_s)]),
        ),
        pytest.raises(HTTPException) as exc_nokey,
    ):
        await sdwan_api.provision_spoke_tunnel(
            SdwanProvisionSpokeRequest(hub_router_id=hub_id, spoke_router_id=spoke_id, spoke_name="NoKey"),
            request=req,
            db=db_nokey,
            claims=claims,
        )
    assert exc_nokey.value.status_code == 502
    c_empty_h.close.assert_awaited_once()
    c_empty_s.close.assert_awaited_once()

    # SD-WAN update existing tunnel + hub empty public-key -> 502 + missing router -> 404
    existing_tunnel = SdwanSpokeTunnel(
        id=uuid.uuid4(),
        tenant_id=tid,
        hub_router_id=hub_id,
        spoke_router_id=spoke_id,
        spoke_name="OldBranch",
        interface_name="wg-sdwan0",
        allocated_subnet="10.250.0.0/31",
        hub_endpoint="10.0.0.9:51820",
        spoke_public_key="OLDKEY==",
        routing_protocol="OSPF",
        multi_wan_failover_enabled=False,
        status="DOWN",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db_upd = AsyncMock()
    db_upd.execute.side_effect = [
        _OneRowResult(single=hub_only),
        _OneRowResult(single=spoke_only),
        _OneRowResult(single=existing_tunnel),
    ]
    c_upd_h = AsyncMock(close=AsyncMock())
    c_upd_h.get.side_effect = [[{"name": "wg-sdwan0", "public-key": "HUBKEY1="}], [], []]
    c_upd_s = AsyncMock(close=AsyncMock())
    c_upd_s.get.side_effect = [[{"name": "wg-sdwan0", "public-key": "SPKKEY2="}], [], []]
    with (
        patch(
            "src.api.v1.sdwan.get_router_and_client",
            AsyncMock(side_effect=[(hub_only, c_upd_h), (spoke_only, c_upd_s)]),
        ),
        patch("src.api.v1.sdwan.execute_safe_mutation", AsyncMock(return_value={})),
        patch("src.api.v1.sdwan.write_audit_log", make_asserting_audit_mock()) as mock_sdwan_audit,
    ):
        res_upd = await sdwan_api.provision_spoke_tunnel(
            SdwanProvisionSpokeRequest(
                hub_router_id=hub_id,
                spoke_router_id=spoke_id,
                spoke_name="UpdatedBranch",
                allocated_subnet="10.250.0.0/31",
            ),
            request=req,
            db=db_upd,
            claims=claims,
        )
    mock_sdwan_audit.assert_awaited_once()
    assert mock_sdwan_audit.call_args.kwargs["actor_username"] == "sw2"
    assert mock_sdwan_audit.call_args.kwargs["router_display_name"] == "SpokeOnly"
    assert res_upd.spoke_name == "UpdatedBranch"
    assert res_upd.status == "ACTIVE"
    c_upd_h.close.assert_awaited_once()
    c_upd_s.close.assert_awaited_once()

    # Field ops static ipv4 fallback + DHCP MAC normalization + _execute_baseline_directive skip empty params
    assert await compliance_api._execute_baseline_directive(AsyncMock(), "/ip dns set") == "skipped"
    assert compliance_api._parse_cli_directive("bad") == ("", "", [], {})
    assert sdwan_api._find_matching_dict("bad", "name", "x") is None
    assert sdwan_api._safe_int_counter("invalid") == 0
    assert sdwan_api._evaluate_tunnel_status({"last-handshake": ""}, True) == "ACTIVE"
    assert sdwan_api._evaluate_tunnel_status({"last-handshake": "10m"}, False) == "DOWN"
    assert field_ops_api._build_verify_summary(False, True).startswith("Conectividad ICMP")


# =============================================================================
# ITERATION 2 — RED-to-GREEN Regression Tests for All 11 Verifier Findings
# =============================================================================


@pytest.mark.asyncio
async def test_r2_item1_actor_attribution_field_ops_traffic_flow_subscribers(
    fake_redis: FakeAsyncRedis,
) -> None:
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    sub_uid = uuid.uuid4()
    req = MagicMock(client=MagicMock(host="10.10.0.8"), headers={"User-Agent": "pytest-r2"})

    # 1. field_ops.detect_fiber_cuts_engine debe usar preferred_username
    db_fiber = AsyncMock()
    db_fiber.add = MagicMock()
    db_fiber.execute.side_effect = [
        _OneRowResult(rows=[(rid, "pon-1/1", "BOX-01", 12)]),
        _OneRowResult(single=SimpleNamespace(mass_outage_threshold=10)),
        _OneRowResult(single=None),
    ]
    claims_fiber = {
        "sub": str(sub_uid),
        "tid": str(tid),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "fiber_op",
    }
    with (
        patch("src.api.v1.field_ops.publish_network_service_event", AsyncMock()),
        patch("src.api.v1.field_ops.get_redis_client", return_value=fake_redis),
        patch("src.api.v1.field_ops.write_audit_log", make_asserting_audit_mock()) as mock_fiber_audit,
    ):
        await field_ops_api.detect_fiber_cuts_engine(threshold_onus=3, db=db_fiber, claims=claims_fiber, request=req)
    mock_fiber_audit.assert_awaited_once()
    assert mock_fiber_audit.call_args.kwargs["actor_username"] == "fiber_op"

    # 2. traffic_flow.mitigate_traffic_anomaly debe usar preferred_username y nunca UUID sub
    router_obj = Router(
        id=rid,
        tenant_id=tid,
        display_name="Core-Mitig",
        network_role=RouterNetworkRoleEnum.CORE,
        api_base_url="https://10.0.0.1:443",
    )
    tf_client = AsyncMock()
    tf_client.__aenter__ = AsyncMock(return_value=tf_client)
    tf_client.__aexit__ = AsyncMock(return_value=False)
    tf_client.put = AsyncMock(return_value={})
    db_tf = AsyncMock()

    async def _run_sm(client: Any, menu: str, action: str, coro_fn: Any, **kw: Any) -> Any:
        return await coro_fn()

    with (
        patch("src.api.v1.traffic_flow.get_router_and_client", AsyncMock(return_value=(router_obj, tf_client))),
        patch("src.api.v1.traffic_flow.execute_safe_mutation", AsyncMock(side_effect=_run_sm)),
        patch("src.api.v1.traffic_flow.write_audit_log", make_asserting_audit_mock()) as mock_tf_audit,
    ):
        await traffic_flow_api.mitigate_traffic_anomaly(
            TrafficMitigationRequest(router_id=rid, target_ip="203.0.113.45", action="fast_drop"),
            request=req,
            claims={
                "sub": str(sub_uid),
                "tid": str(tid),
                "rol": SystemRoleEnum.TENANT_ADMIN.value,
                "preferred_username": "mitig_op",
            },
            db=db_tf,
        )
    assert mock_tf_audit.call_args.kwargs["actor_username"] == "mitig_op"

    with (
        patch("src.api.v1.traffic_flow.get_router_and_client", AsyncMock(return_value=(router_obj, tf_client))),
        patch("src.api.v1.traffic_flow.execute_safe_mutation", AsyncMock(side_effect=_run_sm)),
        patch("src.api.v1.traffic_flow.write_audit_log", make_asserting_audit_mock()) as mock_tf_fallback_audit,
    ):
        await traffic_flow_api.mitigate_traffic_anomaly(
            TrafficMitigationRequest(router_id=rid, target_ip="203.0.113.46", action="fast_drop"),
            request=req,
            claims={"sub": str(sub_uid), "tid": str(tid), "rol": SystemRoleEnum.TENANT_ADMIN.value},
            db=db_tf,
        )
    assert mock_tf_fallback_audit.call_args.kwargs["actor_username"] == "operator"

    # 3. subscribers.ping_subscriber_device debe usar preferred_username en tech_name
    dev = SubscriberDevice(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        endpoint_identifier="SUB-R2",
        assigned_ipv4="10.99.0.10",
        service_type=CustomerServiceTypeEnum.STATIC,
        onu_mode=ONUModeEnum.ROUTER,
        last_reachability_status="ONLINE",
    )
    db_sub = AsyncMock()
    db_sub.execute.side_effect = [_OneRowResult(single=dev), _OneRowResult(single=router_obj)]
    sub_client = AsyncMock()
    sub_client.__aenter__ = AsyncMock(return_value=sub_client)
    sub_client.__aexit__ = AsyncMock(return_value=False)
    sub_client.post = AsyncMock(return_value=[{"time": "5ms", "packet-loss": "0"}])

    lock_mock = AsyncMock(return_value={"locked": True, "technician_name": "pref_tech"})
    slot_cm = MagicMock()
    slot_cm.__aenter__ = AsyncMock(return_value=None)
    slot_cm.__aexit__ = AsyncMock(return_value=False)
    with (
        patch("src.api.v1.subscribers._check_router_permission", AsyncMock()),
        patch("src.api.v1.subscribers.DiagnosticGovernor.check_user_rate_limit", AsyncMock()),
        patch("src.api.v1.subscribers.DiagnosticGovernor.invalidate_cached_ping", AsyncMock()),
        patch("src.api.v1.subscribers.DiagnosticGovernor.check_root_cause_router_health", AsyncMock(return_value=None)),
        patch("src.api.v1.subscribers.DiagnosticGovernor.acquire_router_slot", return_value=slot_cm),
        patch("src.api.v1.subscribers._get_router_client", return_value=sub_client),
        patch("src.api.v1.subscribers.DiagnosticGovernor.record_router_success", AsyncMock()),
        patch("src.api.v1.subscribers.DiagnosticGovernor.acquire_device_operational_lock", lock_mock),
        patch("src.api.v1.subscribers.DiagnosticGovernor.set_cached_ping", AsyncMock()),
    ):
        await subscribers_api.ping_subscriber_device_live(
            device_id=dev.id,
            force=True,
            extended=False,
            db=db_sub,
            claims={
                "sub": str(sub_uid),
                "tid": str(tid),
                "rol": SystemRoleEnum.FIELD_TECH.value,
                "preferred_username": "pref_tech",
            },
        )
    assert lock_mock.call_args.kwargs["technician_name"] == "pref_tech"


@pytest.mark.asyncio
async def test_r2_item1_item2_crypto_invalid_hash_admin_reset_and_whitespace_claims() -> None:
    # 4. verify_password maneja InvalidHashError retornando False sin HTTP 500
    assert verify_password("Pass123!", "not-a-valid-argon-hash") is False

    tid = uuid.uuid4()
    admin_uid = uuid.uuid4()
    victim_uid = uuid.uuid4()
    valid_hash = hash_password("CurrentStrong!2026")
    victim = User(
        id=victim_uid,
        tenant_id=tid,
        username="victim_bob",
        email="victim@rosgrid.local",
        full_name="Victim Bob",
        password_hash=valid_hash,
        password_history_hashes=["corrupted-legacy-hash", valid_hash],
        role=SystemRoleEnum.SUPPORT_L2,
        is_active=True,
        is_locked=False,
        failed_login_attempts=0,
        totp_enabled=False,
        has_all_routers_access=False,
    )
    db_pwd = _PasswordHistoryMockDb(victim)
    req = MagicMock(client=MagicMock(host="10.0.0.15"), headers={})

    # 5. Admin reset sin preferred_username/username no debe atribuirse a victim_bob
    with (
        patch("src.api.v1.users.set_tenant_context", AsyncMock()),
        patch("src.api.v1.users.kill_all_user_sessions", AsyncMock()),
        patch("src.api.v1.users.write_audit_log", make_asserting_audit_mock()) as mock_pwd_audit,
    ):
        res = await users_api.change_password(
            ChangePasswordRequest(user_id=victim_uid, new_password="NewValidPassword!2026"),  # qa-secret-fixture-ok
            request=req,
            claims={"sub": str(admin_uid), "tid": str(tid), "rol": SystemRoleEnum.TENANT_ADMIN.value},
            db=db_pwd,
        )
    assert res["status"] == "password_changed"
    mock_pwd_audit.assert_awaited_once()
    assert mock_pwd_audit.call_args.kwargs["actor_username"] == "admin"

    # 6. Whitespace-only preferred_username hace fallback limpio a username -> operator/admin/system
    ws_claims = {
        "sub": str(uuid.uuid4()),
        "tid": str(tid),
        "rol": "SUPPORT_L3",
        "preferred_username": "   ",
        "username": "fallback_op",
    }
    assert audit_actor_from_claims(ws_claims)["actor_username"] == "fallback_op"
    assert build_audit_actor(ws_claims)["actor_username"] == "fallback_op"
    assert users_api._actor_username_from_claims(ws_claims) == "fallback_op"

    blank_both = {
        "sub": str(uuid.uuid4()),
        "tid": str(tid),
        "rol": "SUPPORT_L3",
        "preferred_username": "   ",
        "username": "  \t ",
    }
    assert build_audit_actor(blank_both)["actor_username"] == "operator"
    assert users_api._actor_username_from_claims(blank_both) == "admin"
    assert audit_actor_from_claims({"preferred_username": "   ", "username": "  "})["actor_username"] == "system"


@pytest.mark.asyncio
async def test_r2_item6_7_8_routeros_edge_cases_and_client_close_isolation() -> None:
    # 7. _evaluate_tunnel_status ignora "never", "none", "-"
    for sentinel in ("never", "none", "-"):
        assert (
            sdwan_api._evaluate_tunnel_status({"last-handshake": sentinel, "rx": "0", "tx": "0"}, ping_ok=False)
            == "DOWN"
        )
    assert sdwan_api._evaluate_tunnel_status({"last-handshake": "45s", "rx": "0", "tx": "0"}, ping_ok=False) == "ACTIVE"

    # 8. extract_ping_rtts_and_loss usa summary_losses[-1]
    rtts, loss = extract_ping_rtts_and_loss(
        [
            {"time": "10ms", "packet-loss": "0"},
            {"time": "12ms", "packet-loss": "0"},
            {"status": "timeout", "packet-loss": "33"},
        ],
        expected_count=3,
    )
    assert rtts == [10.0, 12.0]
    assert loss == 33.0

    # 9. compliance._split_cli_args / _parse_cli_directive elimina [ find ... ] balanceado
    menu1, verb1, targets1, kv1 = compliance_api._parse_cli_directive(
        "/interface bridge set [ find ] dhcp-snooping=yes"
    )
    assert (menu1, verb1, targets1, kv1) == ("/interface/bridge", "set", [], {"dhcp-snooping": "yes"})
    menu2, verb2, targets2, kv2 = compliance_api._parse_cli_directive(
        "/interface bridge set [ find name=bridge ] dhcp-snooping=yes"
    )
    assert (menu2, verb2, targets2, kv2) == ("/interface/bridge", "set", [], {"dhcp-snooping": "yes"})
    c_bridge = AsyncMock()
    c_bridge.get.return_value = [{".id": "*B1", "name": "bridge-lan"}]
    c_bridge.patch = AsyncMock(return_value={})
    status_bridge = await compliance_api._execute_baseline_directive(
        c_bridge, "/interface bridge set [ find default-name=ether1 ] dhcp-snooping=yes"
    )
    assert status_bridge == "applied"
    c_bridge.patch.assert_awaited_once_with("/interface/bridge/*B1", json_data={"dhcp-snooping": "yes"})

    # 10. field_ops._probe_simple_queue_kbps usa match IP/CIDR exacto y no substring
    c_queue = AsyncMock()
    c_queue.get.return_value = [
        {"name": "SUB_OTHER", "target": "10.0.0.10/32", "rate": "999000/999000"},
        {"name": "SUB_TARGET", "target": "10.0.0.2/32, 10.0.0.1/32", "rate": "45200/150400"},
    ]
    rx_kbps, tx_kbps = await field_ops_api._probe_simple_queue_kbps(c_queue, "10.0.0.1", "EP-NONMATCH")
    assert (rx_kbps, tx_kbps) == (Decimal("150.40"), Decimal("45.20"))

    # 11. sdwan._close_clients aisla excepciones por cliente sin filtrar clientes posteriores
    failing_c1 = AsyncMock()
    failing_c1.close = AsyncMock(side_effect=RuntimeError("Socket already closed"))
    healthy_c2 = AsyncMock()
    healthy_c2.close = AsyncMock()
    await sdwan_api._close_clients(failing_c1, healthy_c2)
    failing_c1.close.assert_awaited_once()
    healthy_c2.close.assert_awaited_once()
