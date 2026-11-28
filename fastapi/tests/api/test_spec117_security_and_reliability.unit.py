# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Suite de regresión y endurecimiento integral Spec 117 / Hito 30.45 (Ola 1)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pyotp
import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from pydantic import ValidationError

from src.api.deps import require_action
from src.api.v1.bulk_and_updates import (
    _fetch_latest_version_via_http_fallback,
    _install_routeros_via_fetch_fallback,
    _render_template_steps,
    _validate_bulk_step_endpoint,
    create_bulk_job,
)
from src.api.v1.compliance import auto_harden_router, check_config_drift
from src.api.v1.rbac import reset_role_permissions
from src.api.v1.sessions import terminate_session
from src.api.v1.users import reassign_user_tenant, reset_user_2fa, update_user_feature_flags
from src.api.v1.webfig_firewall import _build_firewall_patch_data, update_rule
from src.api.v1.webfig_layer2 import (
    _compose_l2_item_path,
    _resolve_rpc_target_and_args,
    _validate_l2_item_id,
    execute_bulk_operation,
    execute_command,
    export_layer2_submenu,
)
from src.api.v1.webfig_routing import update_table
from src.api.v1.webfig_system_tools import reboot_router
from src.core.audit import extract_client_ip
from src.core.config import settings
from src.core.crypto import decrypt_aes_gcm, encrypt_aes_gcm
from src.models.core import SystemRoleEnum, Tenant, TenantStatusEnum, User, UserRouterPermission
from src.models.inventory import Router
from src.models.operations import ConfigTemplate, CriticalActionTypeEnum
from src.rbac.checker import classify_critical_mikrotik_operation, verify_router_access
from src.redis_layer.idempotency import IdempotencyMiddleware, _read_bounded_request_body
from src.schemas.bulk_and_updates import BulkJobCreateRequest
from src.schemas.enterprise import CisAutoHardenRequest, CisPoliciesConfigResponse, CisPolicyRule
from src.schemas.users import AssignUserTenantRequest, UpdateUserFeatureFlagsRequest
from src.schemas.webfig_firewall import FirewallRuleUpdateRequest, RoutingTableUpdateRequest
from src.schemas.webfig_layer2 import (
    DynamicLayer2BulkRequest,
    DynamicLayer2CommandRequest,
    DynamicLayer2ExportRequest,
)
from src.schemas.webfig_ops import SystemRebootRequest
from src.workers.syslog_collector import SyslogUdpProtocol
from tests.conftest import FakeAsyncRedis, make_asserting_audit_mock


class _Res:
    def __init__(self, single: Any = None, items: list[Any] | None = None) -> None:
        self._single = single
        self._items = items or ([] if single is None else [single])

    def scalar_one_or_none(self) -> Any:
        return self._single

    def scalars(self) -> "_Res":
        return self

    def all(self) -> list[Any]:
        return self._items


@pytest.mark.asyncio
async def test_webfig_l2_traversal_rpc_parent_bypass_and_granular_flags() -> None:
    # 1. Validación estricta de item_id y _compose_l2_item_path contra Path Traversal / prefijos prohibidos
    for bad_id in ("../user", "*1?debug=1", "bad/slash", "..", "a" * 129):
        with pytest.raises(HTTPException) as exc_bad:
            _validate_l2_item_id(bad_id)
        assert exc_bad.value.status_code == 400

    with pytest.raises(HTTPException) as exc_forb:
        _compose_l2_item_path("system", "scheduler")
    assert exc_forb.value.status_code == 403

    # 2. Validación de acción RPC y resolución del catálogo padre cuando action está vacío
    with pytest.raises(ValidationError):
        DynamicLayer2CommandRequest(action="../sign", item_id="*1", arguments={})
    with pytest.raises(HTTPException) as exc_rpc_bad:
        _resolve_rpc_target_and_args(
            "certificate",
            SimpleNamespace(action="../sign", item_id="*1", arguments={}),
        )
    assert exc_rpc_bad.value.status_code == 400

    ep, args, desc = _resolve_rpc_target_and_args(
        "certificate/sign",
        DynamicLayer2CommandRequest(action="", item_id="*2", arguments={}),
    )
    assert ep == "certificate/sign"
    assert desc is not None
    assert desc.requires_maker_checker is True
    assert desc.id_param_key == "numbers"
    assert args[desc.id_param_key] == "*2"

    # 3. Permisos granulares L2 aplicados antes de Maker-Checker
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    l3_claims = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPPORT_L3.value, "all_r": False}
    restricted_perm = UserRouterPermission(
        tenant_id=tid,
        user_id=uid,
        router_id=rid,
        can_read=True,
        can_write_layer2=True,
        can_execute_l2_rpc=False,
        can_bulk_edit_l2=False,
        can_export_l2_rsc=False,
    )
    db = AsyncMock()
    db.execute.return_value = _Res(single=restricted_perm)
    req = MagicMock()
    req.client.host = "10.0.0.5"

    with (
        patch("src.api.v1.webfig_layer2.intercept_maker_checker_if_needed", AsyncMock()) as mc_mock,
        pytest.raises(HTTPException) as exc_cmd,
    ):
        await execute_command(
            rid,
            "certificate",
            DynamicLayer2CommandRequest(action="sign", item_id="*1", arguments={}),
            request=req,
            claims=l3_claims,
            db=db,
        )
    assert exc_cmd.value.status_code == 403
    mc_mock.assert_not_awaited()

    with pytest.raises(HTTPException) as exc_bulk:
        await execute_bulk_operation(
            rid,
            "mpls/interface",
            DynamicLayer2BulkRequest(action="enable", item_ids=["*1"], enable_safemode=False),
            request=req,
            claims=l3_claims,
            db=db,
        )
    assert exc_bulk.value.status_code == 403

    with pytest.raises(HTTPException) as exc_exp:
        await export_layer2_submenu(
            rid,
            "mpls/interface",
            DynamicLayer2ExportRequest(mode="compact"),
            request=req,
            claims=l3_claims,
            db=db,
        )
    assert exc_exp.value.status_code == 403


@pytest.mark.asyncio
async def test_bulk_recursive_render_endpoint_guard_tenant_check_and_fetch_tls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Renderizado recursivo inmune a inyección JSON
    injected_val = '8.8.8.8", "injected": true, "foo": "'
    steps = [{"method": "PATCH", "endpoint": "/ip/dns", "payload": {"servers": "{{ dns }}", "tags": ["a-{{dns}}"]}}]
    rendered = _render_template_steps(steps, {"dns": injected_val})
    assert isinstance(rendered[0]["payload"], dict)
    assert set(rendered[0]["payload"].keys()) == {"servers", "tags"}
    assert rendered[0]["payload"]["servers"] == injected_val
    assert rendered[0]["payload"]["tags"] == [f"a-{injected_val}"]

    # 2. _validate_bulk_step_endpoint bloquea traversal, query strings y prefijos peligrosos
    for bad in ("../ip/dns", "ip/dns?x=1", "ip/dns#frag", "//etc/passwd"):
        with pytest.raises(HTTPException) as exc_ep:
            _validate_bulk_step_endpoint(bad)
        assert exc_ep.value.status_code == 400

    for forbidden in ("/user/add", "system/reset-configuration", "/system/license"):
        with pytest.raises(HTTPException) as exc_forb:
            _validate_bulk_step_endpoint(forbidden)
        assert exc_forb.value.status_code == 403

    # 3. create_bulk_job bloquea plantilla de otro tenant con 403
    my_tid = uuid.uuid4()
    other_tid = uuid.uuid4()
    tpl_other = ConfigTemplate(
        id=uuid.uuid4(),
        tenant_id=other_tid,
        name="Other Tenant",
        category="SECURITY",
        variables_schema=[],
        rest_steps_template=[],
        created_by=uuid.uuid4(),
    )
    db = AsyncMock()
    db.execute.return_value = _Res(single=None)
    db.get.return_value = tpl_other
    with pytest.raises(HTTPException) as exc_tpl_403:
        await create_bulk_job(
            BulkJobCreateRequest(
                title="Cross tenant attempt",
                job_type="TEMPLATE_ROLLOUT",
                template_id=tpl_other.id,
                target_router_ids=[str(uuid.uuid4())],
            ),
            claims={"tid": str(my_tid), "sub": str(uuid.uuid4()), "rol": SystemRoleEnum.TENANT_ADMIN.value},
            db=db,
        )
    assert exc_tpl_403.value.status_code == 403

    # 4. /tool/fetch usa HTTPS upgrade.mikrotik.com + ROSGRID_MIKROTIK_FETCH_VERIFY_TLS
    cli = AsyncMock()
    cli.post = AsyncMock(return_value=[{"data": "7.26.0 1730000000"}])
    r_obj = Router(
        id=uuid.uuid4(),
        tenant_id=my_tid,
        display_name="CCR-TLS",
        api_base_url="https://10.1.1.1",
        api_port=443,
        physical_location="DC1",
        ros_version="7.25.0",
        architecture_name="arm64",
    )
    monkeypatch.setattr(settings, "ROSGRID_MIKROTIK_FETCH_VERIFY_TLS", True)
    det = await _fetch_latest_version_via_http_fallback(cli, "stable")
    assert det == "7.26.0"
    args_fetch = cli.post.call_args.args
    assert args_fetch[0] == "tool/fetch"
    assert args_fetch[1]["url"] == "https://upgrade.mikrotik.com/routeros/NEWESTa7.stable"
    assert args_fetch[1]["check-certificate"] == "yes"

    cli.post.reset_mock()
    monkeypatch.setattr(settings, "ROSGRID_MIKROTIK_FETCH_VERIFY_TLS", False)
    res_inst = await _install_routeros_via_fetch_fallback(cli, r_obj, "stable", target_version="7.26.0")
    assert res_inst["status"] == "INSTALLED_VIA_FETCH_FALLBACK"
    npk_call = cli.post.call_args_list[0].args
    assert npk_call[1]["url"] == "https://upgrade.mikrotik.com/routeros/7.26.0/routeros-7.26.0-arm64.npk"
    assert npk_call[1]["check-certificate"] == "no"


@pytest.mark.asyncio
async def test_cis_corp8_unique_random_password_and_worm_redaction() -> None:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.TENANT_ADMIN.value, "preferred_username": "sec"}
    r_obj = Router(
        id=uuid.uuid4(),
        tenant_id=tid,
        display_name="Core-CIS",
        api_base_url="https://10.2.2.2",
        api_port=443,
        physical_location="DC-Core",
        ros_version="7.20",
    )
    db = AsyncMock()
    db.execute.return_value = _Res(single=r_obj)
    req = MagicMock()
    req.client.host = "127.0.0.1"
    req.headers.get.return_value = "Pytest"

    cli = AsyncMock()
    cli.get = AsyncMock(return_value=[])
    cli.post = AsyncMock(return_value={})
    cli.put = AsyncMock(return_value={})
    cli.patch = AsyncMock(return_value={})
    cli.close = AsyncMock()

    async def _run_sm(*_args: Any, **kw: Any) -> Any:
        coro = kw["coro_fn"] if "coro_fn" in kw else _args[3]
        return await coro()

    policy = CisPoliciesConfigResponse(
        tenant_id=tid,
        profile="CORPORATE",
        updated_at=datetime.now(UTC).isoformat(),
        rules=[
            CisPolicyRule(
                code="CIS-CORP-8",
                title="Encrypted Backup",
                remediation_cmd="/system backup save encryption=aes-sha256",
            )
        ],
    )

    with (
        patch("src.api.v1.compliance.get_tenant_cis_policies_helper", AsyncMock(return_value=policy)),
        patch("src.api.v1.compliance.get_router_and_client", AsyncMock(return_value=(r_obj, cli))),
        patch("src.api.v1.compliance.execute_safe_mutation", AsyncMock(side_effect=_run_sm)),
        patch("src.api.v1.compliance.write_audit_log", make_asserting_audit_mock()) as audit_mock,
    ):
        res1 = await auto_harden_router(
            r_obj.id,
            CisAutoHardenRequest(router_id=r_obj.id, directive_codes_to_apply=["CIS-CORP-8"]),
            request=req,
            db=db,
            claims=claims,
        )
        res2 = await auto_harden_router(
            r_obj.id,
            CisAutoHardenRequest(router_id=r_obj.id, directive_codes_to_apply=["CIS-CORP-8"]),
            request=req,
            db=db,
            claims=claims,
        )

    assert res1.generated_backup_password is not None
    assert res2.generated_backup_password is not None
    assert len(res1.generated_backup_password) >= 24
    assert res1.generated_backup_password != res2.generated_backup_password
    assert "ClaveRobustaCifradoRespaldo2026" not in res1.remediation_script
    assert res1.generated_backup_password not in res1.remediation_script
    audit_mock.assert_awaited()
    for call in audit_mock.await_args_list:
        after_s = call.kwargs.get("after_state") or {}
        assert res1.generated_backup_password not in str(after_s)

    # Custom password opcional también funciona sin quedar en WORM log
    custom_pw = "MiClaveCifradoPersonalizada2026!"
    db.execute.return_value = _Res(single=r_obj)
    with (
        patch("src.api.v1.compliance.get_tenant_cis_policies_helper", AsyncMock(return_value=policy)),
        patch("src.api.v1.compliance.get_router_and_client", AsyncMock(return_value=(r_obj, cli))),
        patch("src.api.v1.compliance.execute_safe_mutation", AsyncMock(side_effect=_run_sm)),
        patch("src.api.v1.compliance.write_audit_log", make_asserting_audit_mock()) as audit_mock_custom,
    ):
        res_custom = await auto_harden_router(
            r_obj.id,
            CisAutoHardenRequest(
                router_id=r_obj.id,
                directive_codes_to_apply=["CIS-CORP-8"],
                backup_encryption_password=custom_pw,
            ),
            request=req,
            db=db,
            claims=claims,
        )
    assert res_custom.generated_backup_password == custom_pw
    audit_mock_custom.assert_awaited_once()
    db.execute.side_effect = [_Res(single=r_obj), _Res(single=None)]
    cli_fail = AsyncMock()
    cli_fail.post = AsyncMock(side_effect=RuntimeError("conn lost"))
    cli_fail.get = AsyncMock(side_effect=RuntimeError("conn lost"))
    cli_fail.close = AsyncMock()
    with (
        patch("src.api.v1.compliance.get_router_and_client", AsyncMock(return_value=(r_obj, cli_fail))),
        pytest.raises(HTTPException) as exc_drift,
    ):
        await check_config_drift(r_obj.id, db=db, claims=claims)
    assert exc_drift.value.status_code == 502


@pytest.mark.asyncio
async def test_rbac_fail_closed_503_granular_flags_and_critical_classifier() -> None:
    tid = uuid.uuid4()
    uid = uuid.uuid4()

    # 1. Fail-closed 503 en POST cuando KeyDB cae, fallback GET permitido
    broken_redis = MagicMock()
    broken_redis.get = AsyncMock(side_effect=ConnectionError("Redis offline"))
    with patch("src.api.deps.get_redis_client", return_value=broken_redis):
        post_req = MagicMock()
        post_req.method = "POST"
        with pytest.raises(HTTPException) as exc_503:
            await require_action("CRITICAL_NETWORK_ACTIONS")(
                request=post_req, claims={"sub": str(uid), "tid": str(tid), "rol": "SUPPORT_L2"}
            )
        assert exc_503.value.status_code == 503

        get_req = MagicMock()
        get_req.method = "GET"
        ok_claims = await require_action("VIEW_OSM_MAP_NOC_CHARTS", allow_read_only=True)(
            request=get_req, claims={"sub": str(uid), "tid": str(tid), "rol": "NOC_MONITOR"}
        )
        assert ok_claims["rol"] == "NOC_MONITOR"

    # 2. verify_router_access con flags granulares L1/L2 y overrides
    perm_no_l1 = UserRouterPermission(
        tenant_id=tid,
        user_id=uid,
        router_id=uuid.uuid4(),
        can_read=True,
        can_write_layer1=False,
        can_write_layer2=True,
    )
    assert verify_router_access(SystemRoleEnum.SUPPORT_L3, False, perm_no_l1, "L1_OPERATIONS") == "DENY"
    assert verify_router_access(SystemRoleEnum.SUPPORT_L3, False, perm_no_l1, "WEBFIG_L2_UNIVERSAL") == "ALLOW"
    assert (
        verify_router_access(
            SystemRoleEnum.SUPPORT_L3,
            False,
            perm_no_l1,
            "WEBFIG_L2_UNIVERSAL",
            overrides={"WEBFIG_L2_UNIVERSAL": "DENY"},
        )
        == "DENY"
    )

    # 3. Clasificador crítico con query string, DELETE interface, "yes" e ipv6 address
    assert (
        classify_critical_mikrotik_operation("PUT", "/rest/ipv6/address?dry-run=true", {})
        == CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE
    )
    assert (
        classify_critical_mikrotik_operation("DELETE", "/rest/interface/ether2", {})
        == CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE
    )
    assert (
        classify_critical_mikrotik_operation("PATCH", "/rest/interface/*1", {"disabled": "yes"})
        == CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE
    )

    # 4. reset_role_permissions rechaza SUPERADMIN_GLOBAL (403) y rol inexistente (400)
    sa_claims = {"tid": str(tid), "sub": str(uid), "rol": "SUPERADMIN_GLOBAL"}
    req = MagicMock()
    req.client.host = "127.0.0.1"
    with pytest.raises(HTTPException) as exc_sa:
        await reset_role_permissions("SUPERADMIN_GLOBAL", request=req, claims=sa_claims, db=AsyncMock())
    assert exc_sa.value.status_code == 403

    with pytest.raises(HTTPException) as exc_inv_role:
        await reset_role_permissions("UNKNOWN_ROLE", request=req, claims=sa_claims, db=AsyncMock())
    assert exc_inv_role.value.status_code == 400


@pytest.mark.asyncio
async def test_firewall_route_ordering_extra_params_and_input_chain_protection(
    async_client: AsyncClient,
) -> None:
    from src.api.deps import get_current_user_claims
    from src.db.session import get_tenant_db_session
    from src.main import app

    # 1. _build_firewall_patch_data ignora chain/action/disabled en extra_params
    upd = FirewallRuleUpdateRequest(
        comment="Safe comment",
        extra_params={"chain": "input", "action": "accept", "disabled": False, "log-prefix": "FW"},
    )
    patch_data = _build_firewall_patch_data(upd)
    assert "chain" not in patch_data
    assert "action" not in patch_data
    assert "disabled" not in patch_data
    assert patch_data["log-prefix"] == "FW"

    # 2. Orden de rutas FastAPI: /ip/address-lists NO choca con /{proto}/{table_type}
    rid = uuid.uuid4()
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)
    mock_client.get = AsyncMock(return_value=[{"list": "bogons", "address": "10.0.0.0/8"}])

    app.dependency_overrides[get_current_user_claims] = lambda: {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
    }
    app.dependency_overrides[get_tenant_db_session] = lambda: AsyncMock()
    try:
        with (
            patch("src.api.v1.webfig_firewall.get_redis_client", return_value=FakeAsyncRedis()),
            patch(
                "src.api.v1.webfig_firewall.get_router_and_client",
                AsyncMock(return_value=(MagicMock(id=rid), mock_client)),
            ),
        ):
            res_al = await async_client.get(f"/api/v1/routers/{rid}/webfig/firewall/ip/address-lists")
        assert res_al.status_code == 200
        assert res_al.json() == [{"list": "bogons", "address": "10.0.0.0/8"}]
        mock_client.get.assert_awaited_with("/ip/firewall/address-list")
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)

    # 3. Protección de cadena 'input' existente aunque payload.chain sea None
    mock_client_rule = AsyncMock()
    mock_client_rule.__aenter__ = AsyncMock(return_value=mock_client_rule)
    mock_client_rule.__aexit__ = AsyncMock(return_value=None)
    mock_client_rule.get = AsyncMock(return_value={".id": "*1", "chain": "input"})
    l1_claims = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPPORT_L1.value}
    with (
        patch(
            "src.api.v1.webfig_firewall.get_router_and_client",
            AsyncMock(return_value=(MagicMock(id=rid), mock_client_rule)),
        ),
        patch("src.api.v1.webfig_firewall.intercept_maker_checker_if_needed", AsyncMock(return_value=None)),
        pytest.raises(HTTPException) as exc_inp,
    ):
        await update_rule(
            router_id=rid,
            proto="ip",
            table_type="filter",
            rule_id="*1",
            payload=FirewallRuleUpdateRequest(comment="touch input"),
            claims=l1_claims,
            db=AsyncMock(),
        )
    assert exc_inp.value.status_code == 403


@pytest.mark.asyncio
async def test_users_sessions_superadmin_immutability_and_totp_aad_reencryption() -> None:
    t_old = uuid.uuid4()
    t_new = uuid.uuid4()
    sa_id = uuid.uuid4()
    u_id = uuid.uuid4()
    admin_id = uuid.uuid4()

    ta_claims = {"tid": str(t_old), "sub": str(admin_id), "rol": SystemRoleEnum.TENANT_ADMIN.value}
    sa_target = User(
        id=sa_id,
        tenant_id=t_old,
        username="root_sa",
        email="root@rosgrid.local",
        password_hash="h",
        role=SystemRoleEnum.SUPERADMIN_GLOBAL,
        is_active=True,
        is_locked=False,
    )
    req = MagicMock()
    req.client.host = "127.0.0.1"
    req.headers.get.return_value = "Pytest"

    db_sa = AsyncMock()
    db_sa.execute.return_value = _Res(single=sa_target)
    with pytest.raises(HTTPException) as exc_ff:
        await update_user_feature_flags(
            sa_id,
            UpdateUserFeatureFlagsRequest(feature_flags_override={"REBOOT_SHUTDOWN": "DENY"}),
            request=req,
            claims=ta_claims,
            db=db_sa,
        )
    assert exc_ff.value.status_code == 403

    # reset_user_2fa bloquea TenantAdmin intentando resetear SUPERADMIN_GLOBAL
    caller_ta = User(
        id=admin_id, tenant_id=t_old, username="ta", email="ta@local", password_hash="h", totp_enabled=False
    )
    db_r2fa = AsyncMock()
    db_r2fa.get.return_value = caller_ta
    db_r2fa.execute.side_effect = [_Res(single=sa_target)]
    with (
        patch("src.api.v1.users.set_tenant_context", AsyncMock()),
        pytest.raises(HTTPException) as exc_r2fa,
    ):
        await reset_user_2fa(sa_id, body=None, claims=ta_claims, db=db_r2fa)
    assert exc_r2fa.value.status_code == 403

    # terminate_session bloquea TenantAdmin intentando revocar sesión de SUPERADMIN_GLOBAL
    fake_redis = FakeAsyncRedis()
    await fake_redis.hset(f"rg:{t_old}:sess:sa-sess-1", mapping={"role": SystemRoleEnum.SUPERADMIN_GLOBAL.value})
    with (
        patch("src.api.v1.sessions.get_redis_client", return_value=fake_redis),
        pytest.raises(HTTPException) as exc_sess,
    ):
        await terminate_session("sa-sess-1", request=req, claims=ta_claims, db=AsyncMock())
    assert exc_sess.value.status_code == 403

    # reassign_user_tenant re-cifra TOTP secret con el AAD del nuevo tenant
    totp_secret = pyotp.random_base32()
    old_aad = f"{t_old}:{u_id}".encode()
    ct, iv, tag = encrypt_aes_gcm(totp_secret.encode("utf-8"), old_aad)
    moved_user = User(
        id=u_id,
        tenant_id=t_old,
        username="mover",
        email="mover@local",
        full_name="Mover User",
        password_hash="h",
        role=SystemRoleEnum.SUPPORT_L3,
        is_active=True,
        is_locked=False,
        failed_login_attempts=0,
        has_all_routers_access=False,
        totp_enabled=True,
        totp_secret_ciphertext=ct,
        totp_secret_iv=iv,
        totp_secret_tag=tag,
        allowed_cidr_list=[],
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    dest_tenant = Tenant(id=t_new, name="New Corp", slug="new-corp", status=TenantStatusEnum.ACTIVE)
    db_move = AsyncMock()
    db_move.execute.side_effect = [
        _Res(single=moved_user),
        _Res(single=dest_tenant),
        _Res(single=None),
        MagicMock(),
    ]
    with (
        patch("src.api.v1.users.set_tenant_context", AsyncMock()),
        patch("src.api.v1.users.kill_all_user_sessions", AsyncMock()),
        patch("src.api.v1.users.write_audit_log", make_asserting_audit_mock()) as mock_reassign_audit,
    ):
        await reassign_user_tenant(
            u_id,
            AssignUserTenantRequest(tenant_id=t_new),
            request=req,
            claims={"tid": str(t_old), "sub": str(sa_id), "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value},
            db=db_move,
        )
        mock_reassign_audit.assert_awaited_once()
    assert moved_user.tenant_id == t_new
    decrypted_with_new_aad = decrypt_aes_gcm(
        moved_user.totp_secret_ciphertext,
        moved_user.totp_secret_iv,
        moved_user.totp_secret_tag,
        f"{t_new}:{u_id}".encode(),
    ).decode("utf-8")
    assert decrypted_with_new_aad == totp_secret


@pytest.mark.asyncio
async def test_idempotency_413_preauth_and_syslog_strict_cidr_matching() -> None:
    # 1. Cuerpo mayor que max_bytes retorna 413 en IdempotencyMiddleware
    async def _receive_large() -> dict[str, Any]:
        return {"type": "http.request", "body": b"x" * 64, "more_body": False}

    req_large = MagicMock()
    req_large.headers = {"Content-Length": "64"}
    assert await _read_bounded_request_body(req_large, max_bytes=32) is None

    mw = IdempotencyMiddleware(app=AsyncMock())
    big_post = MagicMock()
    big_post.method = "POST"
    big_post.url.path = "/api/v1/inventory/routers"
    big_post.headers = {"Idempotency-Key": str(uuid.uuid4()), "Content-Length": str(5 * 1024 * 1024)}
    resp_413 = await mw.dispatch(big_post, AsyncMock())
    assert resp_413.status_code == 413

    # Pre-auth sin JWT (global/anonymous) no contamina KeyDB
    anon_post = MagicMock()
    anon_post.method = "POST"
    anon_post.url.path = "/api/v1/inventory/routers"
    anon_post.headers = {"Idempotency-Key": str(uuid.uuid4())}
    anon_post.cookies = {}
    anon_post.state = SimpleNamespace()

    async def _stream_small():
        yield b'{"ok":true}'

    anon_post.stream = _stream_small
    ok_next = MagicMock(status_code=200)
    with patch("src.redis_layer.idempotency.get_redis_client") as mock_get_r:
        res_anon = await mw.dispatch(anon_post, AsyncMock(return_value=ok_next))
    assert res_anon.status_code == 200
    mock_get_r.assert_not_called()

    # 2. SyslogUdpProtocol CIDR 172.16.0.0/12 y sin coincidencia de subcadena en IP
    t1 = uuid.uuid4()
    r1 = uuid.uuid4()
    proto = SyslogUdpProtocol(
        ip_router_map={"10.0.0.100": (t1, r1)},
        name_router_map={"core-gw": (t1, r1)},
    )
    assert proto._is_docker_bridge_ip("172.17.0.2") is True
    assert proto._is_docker_bridge_ip("172.31.255.10") is True
    assert proto._is_docker_bridge_ip("172.32.0.1") is False

    # Atacante desde IP externa mencionando "10.0.0.100" en texto NO resuelve router
    assert proto._resolve_target("198.51.100.99", "fake syslog 10.0.0.100 error") is None
    assert proto._resolve_target("10.0.0.10", "prefix 10.0.0.1 match trap") is None
    assert proto._resolve_target("10.0.0.100", "real link down") == (t1, r1)
    assert proto._resolve_target("172.18.0.5", "host=core-gw link down") == (t1, r1)


@pytest.mark.asyncio
async def test_audit_xff_right_to_left_and_webfig_permissions_before_maker_checker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. X-Forwarded-For derecho a izquierdo ignora IP falseada por atacante a la izquierda
    monkeypatch.setattr(settings, "ROSGRID_TRUSTED_PROXIES", ["127.0.0.1/32", "10.0.0.0/8"])
    req_xff = MagicMock()
    req_xff.client.host = "127.0.0.1"
    req_xff.headers = {"X-Forwarded-For": "1.2.3.4, 203.0.113.55, 10.10.0.2"}
    assert extract_client_ip(req_xff) == "203.0.113.55"

    # Peer no confiable nunca lee XFF
    req_untrusted = MagicMock()
    req_untrusted.client.host = "198.51.100.77"
    req_untrusted.headers = {"X-Forwarded-For": "10.0.0.1"}
    assert extract_client_ip(req_untrusted) == "198.51.100.77"

    # 2. Permisos en webfig_routing y reboot_router validados ANTES de intercept_maker_checker_if_needed
    rid = uuid.uuid4()
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    l2_claims = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPPORT_L2.value}

    db_no_perm = AsyncMock()
    db_no_perm.execute.return_value = _Res(single=None)
    with (
        patch("src.api.v1.webfig_routing.intercept_maker_checker_if_needed", AsyncMock()) as mc_rt,
        pytest.raises(HTTPException) as exc_rt,
    ):
        await update_table(
            router_id=rid,
            item_id="*1",
            payload=RoutingTableUpdateRequest(comment="no perm"),
            claims=l2_claims,
            db=db_no_perm,
        )
    assert exc_rt.value.status_code == 403
    mc_rt.assert_not_awaited()

    perm_no_reboot = UserRouterPermission(
        tenant_id=tid,
        user_id=uid,
        router_id=rid,
        can_read=True,
        can_write_layer1=True,
        can_reboot=False,
    )
    db_no_rb = AsyncMock()
    db_no_rb.execute.return_value = _Res(single=perm_no_reboot)
    with (
        patch("src.api.v1.webfig_system_tools.intercept_maker_checker_if_needed", AsyncMock()) as mc_rb,
        pytest.raises(HTTPException) as exc_rb,
    ):
        await reboot_router(
            router_id=rid,
            request=req_untrusted,
            payload=SystemRebootRequest(reason="Test reboot"),
            claims=l2_claims,
            db=db_no_rb,
        )
    assert exc_rb.value.status_code == 403
    mc_rb.assert_not_awaited()


@pytest.mark.asyncio
async def test_spec117_extra_hardening_branches() -> None:
    from src.api.deps import _load_user_overrides_from_db
    from src.api.v1.webfig_common import _check_router_permission, _create_client_from_vault
    from src.core.csrf import _is_same_origin_request

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()

    # 1. _load_user_overrides_from_db: fail_closed=True lanza 503 vs fail_closed=False retorna {}
    with patch("src.db.session.async_session_maker", side_effect=RuntimeError("DB down")):
        with pytest.raises(HTTPException) as exc_db_503:
            await _load_user_overrides_from_db(str(uid), str(tid), fail_closed=True)
        assert exc_db_503.value.status_code == 503
        assert await _load_user_overrides_from_db(str(uid), str(tid), fail_closed=False) == {}

    # 2. _is_same_origin_request valida Origin frente a Host/CORS permitidos
    bad_origin_req = MagicMock()
    bad_origin_req.headers = {
        "Sec-Fetch-Site": "same-origin",
        "Origin": "https://evil.example.com",
        "Host": "noc.local",
    }
    assert _is_same_origin_request(bad_origin_req) is False

    ok_origin_req = MagicMock()
    ok_origin_req.headers = {"Sec-Fetch-Site": "same-origin", "Origin": "https://noc.local", "Host": "noc.local"}
    assert _is_same_origin_request(ok_origin_req) is True

    # 3. reset_role_permissions restaura rol válido en KeyDB + registra auditoría WORM
    fake_redis = FakeAsyncRedis()
    await fake_redis.set(f"rg:{tid}:rbac:SUPPORT_L2", '{"REBOOT_SHUTDOWN": "ALLOW"}')
    db_rbac = AsyncMock()
    req_rbac = MagicMock()
    req_rbac.client.host = "127.0.0.1"
    with (
        patch("src.api.v1.rbac.get_redis_client", return_value=fake_redis),
        patch("src.api.v1.rbac.set_tenant_context", AsyncMock()),
        patch("src.api.v1.rbac.write_audit_log", make_asserting_audit_mock()) as rbac_audit,
    ):
        res_rst = await reset_role_permissions(
            "SUPPORT_L2",
            request=req_rbac,
            claims={"tid": str(tid), "sub": str(uid), "rol": "TENANT_ADMIN", "preferred_username": "admin_rbac"},
            db=db_rbac,
        )
    assert res_rst["status"] == "success"
    rbac_audit.assert_awaited_once()
    assert await fake_redis.get(f"rg:{tid}:rbac:SUPPORT_L2") is None

    # 4. _check_router_permission con can_read=False y _create_client_from_vault sin bóveda
    perm_no_read = UserRouterPermission(
        tenant_id=tid, user_id=uid, router_id=rid, can_read=False, can_write_layer1=True
    )
    db_nr = AsyncMock()
    db_nr.execute.return_value = _Res(single=perm_no_read)
    with pytest.raises(HTTPException) as exc_nr:
        await _check_router_permission(
            db_nr, tid, uid, rid, {"rol": SystemRoleEnum.SUPPORT_L2.value}, require_write=False
        )
    assert exc_nr.value.status_code == 403

    r_no_vault = Router(
        id=rid,
        tenant_id=tid,
        display_name="NoVault",
        api_base_url="https://10.9.9.9",
        api_port=443,
        physical_location="Lab",
    )
    with pytest.raises(HTTPException) as exc_nv:
        _create_client_from_vault(r_no_vault, tid)
    assert exc_nv.value.status_code == 400

    # 5. _read_bounded_request_body detecta desborde de tamaño en streaming sin Content-Length válido
    stream_req = MagicMock()
    stream_req.headers = {"Content-Length": "not-an-int"}

    async def _big_stream():
        yield b"a" * 20
        yield b"b" * 20

    stream_req.stream = _big_stream
    assert await _read_bounded_request_body(stream_req, max_bytes=32) is None


@pytest.mark.asyncio
async def test_spec117_review_hardening_regression_guards(async_client: AsyncClient) -> None:
    from src.api.deps import get_current_user_claims
    from src.api.v1.users import assign_router_permissions
    from src.api.v1.webfig_interfaces import sfp_monitor
    from src.db.session import get_tenant_db_session
    from src.main import app
    from src.schemas.users import AssignUserRoutersRequest

    # 1. CisAutoHardenRequest bloquea inyección RouterOS CLI y espacios en backup_encryption_password
    rid = uuid.uuid4()
    for bad_pw in (
        'ValidPrefix12345"; /user add name=pwn;',
        "                ",
        "PassWith Space12345",
        "Short123",
    ):
        with pytest.raises(ValidationError):
            CisAutoHardenRequest(router_id=rid, backup_encryption_password=bad_pw)

    # 2. _build_firewall_patch_data ignora claves reservadas incluso con mayúsculas/espacios en extra_params
    upd_case = FirewallRuleUpdateRequest(
        comment="FW check",
        extra_params={"Chain ": "input", "ACTION": "accept", "disabled": True, "log-prefix": "SAFE"},
    )
    patch_case = _build_firewall_patch_data(upd_case)
    assert "Chain " not in patch_case
    assert "ACTION" not in patch_case
    assert "disabled" not in patch_case
    assert patch_case["log-prefix"] == "SAFE"

    # 3. sfp_monitor exige LIVE_DIAGNOSTICS + can_execute_diagnostics=True (403 si es False o rol NOC_MONITOR)
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    l1_claims = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPPORT_L1.value, "all_r": False}
    perm_no_diag = UserRouterPermission(
        tenant_id=tid,
        user_id=uid,
        router_id=rid,
        can_read=True,
        can_execute_diagnostics=False,
    )
    db_no_diag = AsyncMock()
    db_no_diag.execute.return_value = _Res(single=perm_no_diag)
    with pytest.raises(HTTPException) as exc_sfp_perm:
        await sfp_monitor(rid, "*1", claims=l1_claims, db=db_no_diag)
    assert exc_sfp_perm.value.status_code == 403

    app.dependency_overrides[get_current_user_claims] = lambda: {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.NOC_MONITOR.value,
    }
    app.dependency_overrides[get_tenant_db_session] = lambda: AsyncMock()
    try:
        res_noc_sfp = await async_client.post(
            f"/api/v1/routers/{rid}/webfig/interfaces/ethernet/*1/sfp-monitor",
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        assert res_noc_sfp.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user_claims, None)
        app.dependency_overrides.pop(get_tenant_db_session, None)

    # 4. assign_router_permissions bloquea con 403 a TENANT_ADMIN modificando a SUPERADMIN_GLOBAL
    sa_target = User(
        id=uuid.uuid4(),
        tenant_id=tid,
        username="sa_root",
        email="sa@local",
        password_hash="h",
        role=SystemRoleEnum.SUPERADMIN_GLOBAL,
        is_active=True,
        is_locked=False,
    )
    db_assign = AsyncMock()
    db_assign.execute.return_value = _Res(single=sa_target)
    with (
        patch("src.api.v1.users.set_tenant_context", AsyncMock()),
        pytest.raises(HTTPException) as exc_assign_sa,
    ):
        await assign_router_permissions(
            sa_target.id,
            AssignUserRoutersRequest(has_all_routers_access=False, router_assignments=[]),
            claims={"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.TENANT_ADMIN.value},
            db=db_assign,
        )
    assert exc_assign_sa.value.status_code == 403

    # 5. _resolve_rpc_target_and_args reconoce ros_endpoint válido y bloquea 'certificate' con 403
    ep_arp, args_arp, desc_arp = _resolve_rpc_target_and_args(
        "ip/arp",
        DynamicLayer2CommandRequest(action="make-static", item_id="*1", arguments={}),
    )
    assert ep_arp == "ip/arp/make-static"
    assert args_arp["numbers"] == "*1"
    assert desc_arp is not None
    assert desc_arp.action == "make-static"

    with pytest.raises(HTTPException) as exc_cert_l2:
        _resolve_rpc_target_and_args(
            "certificate",
            DynamicLayer2CommandRequest(action="enable-ssl-certificate", arguments={"dns-name": "r1.local"}),
        )
    assert exc_cert_l2.value.status_code == 403
