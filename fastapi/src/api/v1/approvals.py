# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Bandeja de Aprobación Maker-Checker: Segregación estricta de funciones y ejecución diferida con Safe Mode."""

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import get_current_user_claims, require_action
from src.api.v1.bulk_and_updates import execute_bulk_job_on_fleet
from src.api.v1.webfig_common import (
    decrypt_approval_payload_secrets,
    execute_safe_mutation,
    get_router_and_client,
    invalidate_webfig_cache,
    publish_maker_checker_event,
    scrub_approval_payload,
)
from src.core.audit import extract_client_ip, sanitize_sensitive_data, write_audit_log
from src.core.dispatch_security import (
    DEFERRED_OP_KEY,
    DISPATCH_SIG_KEY,
    MCP_TOOL_KEY,
    strip_leading_rest_prefixes,
    strip_reserved_internal_keys,
    validate_ros_item_id_value,
    verify_internal_dispatch_signature,
)
from src.db.session import get_tenant_db_session
from src.mikrotik.client import MikrotikRestClient
from src.models.core import SystemRoleEnum, User
from src.models.inventory import Router
from src.models.operations import (
    ApprovalRequest,
    ApprovalStatusEnum,
    BulkJob,
    BulkJobStatusEnum,
    CriticalActionTypeEnum,
)
from src.redis_layer.client import get_redis_client
from src.schemas.approvals import (
    ApprovalListResponse,
    ApprovalRequestResponse,
    ApproveRequestPayload,
    RejectRequestPayload,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/operations/approvals", tags=["Maker-Checker Approvals"])

_GLOBAL_VIEW_ROLES = {
    SystemRoleEnum.SUPERADMIN_GLOBAL.value,
    SystemRoleEnum.TENANT_ADMIN.value,
    SystemRoleEnum.SUPERVISOR.value,
    SystemRoleEnum.SUPPORT_L3.value,
    SystemRoleEnum.AUDITOR.value,
}


def _filter_approvals_by_role(claims: dict[str, Any], stmt: Any) -> Any:
    role = claims.get("rol")
    if role not in _GLOBAL_VIEW_ROLES:
        user_id = uuid.UUID(claims["sub"])
        stmt = stmt.where(ApprovalRequest.requested_by == user_id)
    return stmt


def _verify_pending_and_not_expired(approval: ApprovalRequest) -> None:
    if approval.status != ApprovalStatusEnum.PENDING:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"La solicitud no está pendiente (estado actual: {approval.status.value})",
        )
    now_utc = datetime.now(UTC)
    if approval.expires_at < now_utc:
        approval.status = ApprovalStatusEnum.EXPIRED
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La solicitud ha expirado y no puede ser aprobada",
        )


def _normalize_rest_path(raw_path: str) -> str:
    path = strip_leading_rest_prefixes(raw_path)
    if not path or path.lower() == "rest":
        raise ValueError(f"Ruta REST inválida (segmento 'rest' vacío): '{raw_path}'")
    return path


def _safe_normalize_rest_path(raw_path: str) -> str | None:
    try:
        return _normalize_rest_path(raw_path)
    except ValueError:
        return None


def _decrypt_approval_payload(approval: ApprovalRequest) -> dict[str, Any]:
    raw_payload = approval.request_payload if isinstance(approval.request_payload, dict) else {}
    aad = f"{approval.tenant_id}:{approval.router_id}".encode("utf-8")
    return decrypt_approval_payload_secrets(raw_payload, aad)


def _validate_deferred_rest_path(raw_path: str) -> str:
    path = _normalize_rest_path(raw_path)
    if not path:
        raise ValueError(f"Ruta REST vacía en aprobación diferida: '{raw_path}'")
    for seg in path.split("/"):
        validate_ros_item_id_value(seg, field_name="ros_rest_path")
    return path


def _extract_validated_dot_id(payload: Any) -> str | None:
    if not isinstance(payload, dict) or payload.get(".id") is None:
        return None
    raw_id = payload.get(".id")
    if not isinstance(raw_id, str) or not raw_id.strip():
        return None
    return validate_ros_item_id_value(raw_id, field_name=".id")


def _resolve_deferred_target(method: str, path: str, dot_id: str | None) -> tuple[str, str | None, str]:
    if method not in ("PATCH", "DELETE"):
        return path, dot_id, path
    if "/" not in path:
        return path, dot_id, (f"{path}/{dot_id}" if dot_id else path)
    parent, last_seg = path.rsplit("/", 1)
    if last_seg.startswith("*") or last_seg.isdigit() or (dot_id is not None and dot_id == last_seg):
        if dot_id is not None and dot_id != last_seg:
            raise ValueError("El campo .id del payload no puede sobrescribir el identificador de la ruta")
        return parent, last_seg, path
    return path, dot_id, (f"{path}/{dot_id}" if dot_id else path)


async def _execute_deferred_operation(
    client: MikrotikRestClient,
    approval: ApprovalRequest,
) -> Any:
    method = approval.ros_rest_method.upper()
    path = _validate_deferred_rest_path(approval.ros_rest_path)
    payload = _decrypt_approval_payload(approval)
    keep_dot_id = method == "POST" and (
        path.endswith(("/remove", "/run", "/enable", "/disable", "/move", "/set", "/reset-counters"))
        or "/remove" in path
    )
    stripped = strip_reserved_internal_keys(payload)
    clean_payload = (
        stripped if keep_dot_id else {k: v for k, v in stripped.items() if k.strip().lower() not in {".id", "id"}}
    )

    dot_id = _extract_validated_dot_id(payload)
    if keep_dot_id and dot_id is not None and ".id" in clean_payload:
        clean_payload[".id"] = dot_id

    menu_path, inferred_id, target_path = _resolve_deferred_target(method, path, dot_id)

    if method == "POST" and path == "system/reboot":
        return await client.post(f"/{target_path}")

    async def _action() -> Any:
        if method == "PUT":
            return await client.put(f"/{target_path}", clean_payload)
        if method == "PATCH":
            return await client.patch(f"/{target_path}", clean_payload)
        if method == "DELETE":
            return await client.delete(f"/{target_path}")
        if method == "POST":
            return await client.post(f"/{target_path}", clean_payload)
        raise ValueError(f"Método REST no soportado: {method}")

    action_name = "create" if method == "PUT" else ("delete" if method == "DELETE" else "set")
    return await execute_safe_mutation(
        client=client,
        menu=menu_path,
        action=action_name,
        coro_fn=_action,
        item_id=inferred_id,
        before_state=approval.previous_state_snapshot,
        router_id=approval.router_id,
        tenant_id=approval.tenant_id,
        keep_alive_for_confirmation=False,
    )


# ============================================================================
# ENDPOINTS
# ============================================================================


@router.get("", response_model=ApprovalListResponse)
async def list_approvals(
    status_filter: ApprovalStatusEnum | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=2_147_483_647),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> ApprovalListResponse:
    """Lista solicitudes de cambio según el rol del usuario (SoD)."""
    tenant_id = uuid.UUID(claims["tid"])
    stmt = select(ApprovalRequest).where(ApprovalRequest.tenant_id == tenant_id)

    if status_filter:
        stmt = stmt.where(ApprovalRequest.status == status_filter)

    stmt = _filter_approvals_by_role(claims, stmt)

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = (await db.execute(count_stmt)).scalar() or 0

    stmt = stmt.order_by(desc(ApprovalRequest.created_at)).limit(limit).offset(offset)
    records = (await db.execute(stmt)).scalars().all()

    users_map: dict[uuid.UUID, User] = {}
    routers_map: dict[uuid.UUID, Router] = {}
    if isinstance(db, AsyncSession) and records:
        req_uids = {r.requested_by for r in records if r.requested_by}
        req_rids = {r.router_id for r in records if r.router_id}
        if req_uids:
            u_rows = (await db.execute(select(User).where(User.id.in_(req_uids)))).scalars().all()
            users_map = {u.id: u for u in u_rows}
        if req_rids:
            rt_rows = (await db.execute(select(Router).where(Router.id.in_(req_rids)))).scalars().all()
            routers_map = {rt.id: rt for rt in rt_rows}

    items: list[ApprovalRequestResponse] = []
    for r in records:
        req_username: str | None = None
        req_role: str | None = None
        r_name: str | None = None
        if r.requested_by in users_map:
            u_cached = users_map[r.requested_by]
            req_username = u_cached.username
            req_role = u_cached.role.value if hasattr(u_cached.role, "value") else str(u_cached.role)
        if r.router_id and r.router_id in routers_map:
            r_name = routers_map[r.router_id].display_name
        if not isinstance(db, AsyncSession):
            try:
                u_obj = await db.get(User, r.requested_by)
                if isinstance(u_obj, User):
                    req_username = u_obj.username
                    req_role = u_obj.role.value if hasattr(u_obj.role, "value") else str(u_obj.role)
                if r.router_id:
                    rt_obj = await db.get(Router, r.router_id)
                    if isinstance(rt_obj, Router):
                        r_name = rt_obj.display_name
            except Exception as exc:
                logger.debug("No se pudo resolver metadatos de solicitud en sesión mock: %s", exc)

        items.append(
            ApprovalRequestResponse(
                id=r.id,
                tenant_id=r.tenant_id,
                router_id=r.router_id,
                router_name=r_name,
                action_type=r.action_type.value,
                status=r.status.value,
                summary=r.summary,
                requester_justification=r.requester_justification,
                ros_rest_method=r.ros_rest_method,
                ros_rest_path=r.ros_rest_path,
                request_payload=scrub_approval_payload(r.request_payload),
                previous_state_snapshot=(
                    scrub_approval_payload(r.previous_state_snapshot) if r.previous_state_snapshot is not None else None
                ),
                requested_by=r.requested_by,
                requested_by_username=req_username,
                requested_by_role=req_role,
                reviewed_by=r.reviewed_by,
                review_comment=r.review_comment,
                expires_at=r.expires_at,
                reviewed_at=r.reviewed_at,
                executed_at=r.executed_at,
                execution_result=(
                    scrub_approval_payload(r.execution_result) if r.execution_result is not None else None
                ),
                created_at=r.created_at,
            )
        )

    return ApprovalListResponse(total=total, items=items)


async def _execute_deferred_pppoe_reconnect(
    approval: ApprovalRequest,
    payload: dict[str, Any],
    claims: dict[str, Any],
    db: AsyncSession,
    client: MikrotikRestClient | None = None,
) -> dict[str, Any]:
    from src.services.mcp_tools.helpers import find_pppoe_item_id

    username = str(payload.get("pppoe_username") or "").strip()
    if not approval.router_id or not username:
        raise HTTPException(status_code=400, detail="Solicitud de reconexión PPPoE incompleta")
    owns_client = client is None
    active_client = client
    if active_client is None:
        _, active_client = await get_router_and_client(approval.router_id, claims, db, require_write=True)
    try:
        active_rows = await active_client.get("ppp/active") or []
        live_id = find_pppoe_item_id(active_rows, username)
        if not live_id:
            return {
                "status": "SESSION_ALREADY_DISCONNECTED",
                "pppoe_username": username,
                "message": "La sesión PPPoE ya no se encontraba activa al momento de ejecutar",
            }
        await execute_safe_mutation(
            client=active_client,
            menu="ppp/active",
            action="reconnect",
            coro_fn=lambda: active_client.post("/ppp/active/remove", {".id": live_id}),
            item_id=live_id,
            router_id=approval.router_id,
            summary=f"Reconectar sesión PPPoE {username}",
            keep_alive_for_confirmation=False,
        )
        return {"status": "RECONNECTED", "pppoe_username": username, "removed_session_id": live_id}
    finally:
        if owns_client and active_client is not None:
            await active_client.close()


async def _execute_deferred_upgrade(
    payload: dict[str, Any],
    claims: dict[str, Any],
    db: AsyncSession,
    tenant_id: uuid.UUID,
    checker_user_id: uuid.UUID,
) -> dict[str, Any]:
    from src.api.v1.bulk_and_updates import _process_upgrade_stages, _resolve_upgrade_stages
    from src.schemas.bulk_and_updates import RosUpdateExecuteRequest

    rids = [uuid.UUID(str(x)) for x in payload.get("router_ids", [])]
    raw_thresh = payload.get("safety_stop_threshold_percent", payload.get("safety_stop_threshold_pct", 1.0))
    upg_req = RosUpdateExecuteRequest(
        router_ids=rids,
        channel=str(payload.get("channel") or "stable"),
        target_version=payload.get("target_version"),
        auto_upgrade_firmware=bool(payload.get("auto_upgrade_firmware", True)),
        poe_aware=bool(payload.get("poe_aware", True)),
        safety_stop_threshold_percent=float(raw_thresh),
    )
    stages = await _resolve_upgrade_stages(tenant_id, upg_req.router_ids, upg_req.poe_aware)
    results, stopped = await _process_upgrade_stages(stages, upg_req, claims, db, tenant_id, checker_user_id)
    return {
        "status": "SAFETY_STOPPED" if stopped else "COMPLETED",
        "safety_stop_triggered": stopped,
        "processed_count": len(results),
        "results": results,
    }


async def _execute_deferred_subscriber_mutation(
    mcp_tool: str,
    payload: dict[str, Any],
    claims: dict[str, Any],
    db: AsyncSession,
) -> dict[str, Any] | None:
    if mcp_tool not in (
        "rosgrid_isolate_subscriber",
        "rosgrid_restore_subscriber",
        "rosgrid_change_rate_limit",
        "rosgrid_change_subscriber_rate_limit",
    ):
        return None
    raw_sub_id = payload.get("subscriber_device_id")
    if not raw_sub_id:
        return None
    ik = str(payload.get("idempotency_key") or uuid.uuid4())
    sub_id = uuid.UUID(str(raw_sub_id))
    if mcp_tool == "rosgrid_isolate_subscriber":
        from src.api.v1.network_services import _execute_isolate_network_service

        res = await _execute_isolate_network_service(
            sub_id, ik, db, claims, bypass_maker_checker=True, commit_changes=False
        )
        return res.model_dump(mode="json")
    if mcp_tool == "rosgrid_restore_subscriber":
        from src.api.v1.network_services import _execute_restore_network_service

        res = await _execute_restore_network_service(
            sub_id, ik, db, claims, bypass_maker_checker=True, commit_changes=False
        )
        return res.model_dump(mode="json")
    from src.api.v1.network_services import _execute_change_network_service_rate_limit
    from src.schemas.network_services import ChangeRateLimitRequest

    prof_id = uuid.UUID(str(payload["bandwidth_profile_id"]))
    req = ChangeRateLimitRequest(bandwidth_profile_id=prof_id)
    res_limit = await _execute_change_network_service_rate_limit(
        sub_id, req, ik, db, claims, bypass_maker_checker=True, commit_changes=False
    )
    return res_limit.model_dump(mode="json")


_MCP_DEFERRED_ORIGIN_CONTRACTS: dict[str, tuple[str, str, CriticalActionTypeEnum, bool]] = {
    "rosgrid_reconnect_pppoe_client": (
        "POST",
        "ppp/active/remove",
        CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        True,
    ),
    "rosgrid_isolate_subscriber": (
        "POST",
        "ip/firewall/address-list",
        CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
        False,
    ),
    "rosgrid_restore_subscriber": (
        "DELETE",
        "ip/firewall/address-list",
        CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
        False,
    ),
    "rosgrid_change_rate_limit": (
        "PATCH",
        "queue/simple",
        CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        False,
    ),
    "rosgrid_change_subscriber_rate_limit": (
        "PATCH",
        "queue/simple",
        CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        False,
    ),
    "rosgrid_execute_poe_aware_upgrade": (
        "POST",
        "system/package/update/install",
        CriticalActionTypeEnum.BULK_MULTI_ROUTER_EXECUTION,
        True,
    ),
}


def _is_valid_mcp_deferred_approval(approval: ApprovalRequest) -> bool:
    payload = approval.request_payload if isinstance(approval.request_payload, dict) else {}
    mcp_tool = payload.get(MCP_TOOL_KEY)
    if not isinstance(mcp_tool, str) or mcp_tool not in _MCP_DEFERRED_ORIGIN_CONTRACTS:
        return False
    exp_method, exp_path, exp_action, requires_router = _MCP_DEFERRED_ORIGIN_CONTRACTS[mcp_tool]
    if approval.ros_rest_method.upper() != exp_method:
        return False
    if _safe_normalize_rest_path(approval.ros_rest_path) != exp_path:
        return False
    if approval.action_type != exp_action:
        return False
    if requires_router and approval.router_id is None:
        return False
    return verify_internal_dispatch_signature(approval, dispatch_kind="mcp_tool", dispatch_op=mcp_tool)


def _is_valid_l2_bulk_deferred_approval(approval: ApprovalRequest) -> bool:
    if not approval.router_id or approval.ros_rest_method.upper() not in ("PATCH", "DELETE"):
        return False
    if approval.action_type == CriticalActionTypeEnum.BULK_MULTI_ROUTER_EXECUTION:
        return False
    payload = approval.request_payload if isinstance(approval.request_payload, dict) else {}
    if payload.get(DEFERRED_OP_KEY) != "webfig_l2_bulk":
        return False
    return verify_internal_dispatch_signature(approval, dispatch_kind="deferred_op", dispatch_op="webfig_l2_bulk")


async def _execute_mcp_deferred_tool(
    approval: ApprovalRequest,
    claims: dict[str, Any],
    db: AsyncSession,
    tenant_id: uuid.UUID,
    checker_user_id: uuid.UUID,
    client: MikrotikRestClient | None = None,
) -> dict[str, Any] | None:
    if not _is_valid_mcp_deferred_approval(approval):
        return None
    payload = approval.request_payload
    mcp_tool = str(payload[MCP_TOOL_KEY])
    if mcp_tool == "rosgrid_reconnect_pppoe_client":
        return await _execute_deferred_pppoe_reconnect(approval, payload, claims, db, client=client)
    if mcp_tool == "rosgrid_execute_poe_aware_upgrade":
        return await _execute_deferred_upgrade(payload, claims, db, tenant_id, checker_user_id)
    return await _execute_deferred_subscriber_mutation(mcp_tool, payload, claims, db)


async def _execute_deferred_l2_bulk(
    approval: ApprovalRequest,
    client: MikrotikRestClient,
) -> dict[str, Any] | None:
    if not _is_valid_l2_bulk_deferred_approval(approval):
        return None
    payload = _decrypt_approval_payload(approval)
    path = _normalize_rest_path(approval.ros_rest_path)
    from src.api.v1.webfig_layer2 import _execute_bulk_on_client

    return await _execute_bulk_on_client(
        client=client,
        tenant_id=approval.tenant_id,
        clean_path=path,
        action=str(payload["action"]),
        item_ids=[str(item) for item in payload.get("item_ids", [])],
        comment=payload.get("comment"),
        enable_safemode=bool(payload.get("enable_safemode", True)),
    )


def _to_ros_bool(val: Any, default: bool | None = None) -> bool | None:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    return str(val).lower() in ("yes", "true", "1")


def _wifi_cfg_from_payload(payload: dict[str, Any]) -> Any:
    from src.schemas.enterprise import WifiConfigurationCreate

    vlan_raw = (
        payload.get("datapath.vlan-id") if payload.get("datapath.vlan-id") is not None else payload.get("vlan_id")
    )
    sec_prof = payload.get("security") or payload.get("security-profile") or payload.get("security_profile")
    return WifiConfigurationCreate(
        name=str(payload["name"]),
        ssid=str(payload["ssid"]),
        security_profile=str(sec_prof) if sec_prof else None,
        vlan_id=int(vlan_raw) if vlan_raw is not None else None,
        client_isolation=bool(_to_ros_bool(payload.get("datapath.client-isolation"), False)),
        disabled=bool(_to_ros_bool(payload.get("disabled"), False)),
        hide_ssid=bool(_to_ros_bool(payload.get("hide-ssid"), False)),
        comment=payload.get("comment"),
    )


def _wifi_patch_from_payload(payload: dict[str, Any]) -> Any:
    from src.schemas.enterprise import WifiConfigurationUpdate

    vlan_raw = (
        payload.get("datapath.vlan-id") if payload.get("datapath.vlan-id") is not None else payload.get("vlan_id")
    )
    sec_prof = payload.get("security") or payload.get("security-profile") or payload.get("security_profile")
    iso_val = (
        payload.get("datapath.client-isolation")
        if "datapath.client-isolation" in payload
        else payload.get("client_isolation")
    )
    hide_val = payload.get("hide-ssid") if "hide-ssid" in payload else payload.get("hide_ssid")
    return WifiConfigurationUpdate(
        ssid=payload.get("ssid"),
        security_profile=str(sec_prof) if sec_prof else None,
        vlan_id=int(vlan_raw) if vlan_raw is not None else None,
        client_isolation=_to_ros_bool(iso_val),
        disabled=_to_ros_bool(payload.get("disabled")),
        hide_ssid=_to_ros_bool(hide_val),
        comment=payload.get("comment"),
    )


def _wifi_sec_from_payload(payload: dict[str, Any]) -> Any:
    from src.schemas.enterprise import WifiSecurityProfileCreate

    auth_raw = str(payload.get("authentication-types") or "wpa2-psk,wpa3-psk")
    auth_types = [a.strip() for a in auth_raw.split(",") if a.strip()] or ["wpa2-psk", "wpa3-psk"]
    return WifiSecurityProfileCreate(
        name=str(payload["name"]),
        authentication_types=auth_types,
        passphrase=str(payload.get("passphrase") or ""),
        wps_disabled=payload.get("wps", "disable") in ("disable", "disabled", False, "no"),
        ft_enabled=bool(_to_ros_bool(payload.get("ft", "yes"), True)),
        comment=payload.get("comment"),
    )


def _wifi_prov_from_payload(payload: dict[str, Any]) -> Any:
    from src.schemas.enterprise import WifiProvisioningRuleCreate

    slaves_raw = str(payload.get("slave-configurations") or "")
    bands_raw = str(payload.get("supported-bands") or "")
    return WifiProvisioningRuleCreate(
        name=str(payload.get("name") or "prov-rule"),
        action=str(payload.get("action") or "create-dynamic-enabled"),
        master_configuration=str(payload.get("master-configuration") or payload.get("master_configuration") or ""),
        slave_configurations=[s.strip() for s in slaves_raw.split(",") if s.strip()],
        supported_bands=[b.strip() for b in bands_raw.split(",") if b.strip()] or ["2ghz-ax", "5ghz-ax"],
        identity_regex=str(payload.get("identity-regex") or ".*"),
        comment=payload.get("comment"),
    )


async def _deferred_wifi_toggle(
    router_id: uuid.UUID,
    payload: dict[str, Any],
    db: AsyncSession,
    claims: dict[str, Any],
    client: MikrotikRestClient | None,
) -> Any:
    from src.api.v1 import wifi as wifi_api
    from src.schemas.enterprise import CapsmanToggleRequest

    req = CapsmanToggleRequest(
        enabled=bool(_to_ros_bool(payload.get("enabled"), False)),
        require_peer_certificate=bool(_to_ros_bool(payload.get("require-peer-certificate"), False)),
        auto_certificates=payload.get("ca-certificate") == "auto" or payload.get("auto-certificate") == "yes",
    )
    return await wifi_api._execute_toggle_capsman_manager(
        router_id, req, db, claims, bypass_maker_checker=True, commit_changes=False, client=client
    )


async def _deferred_wifi_create_cfg(
    router_id: uuid.UUID,
    payload: dict[str, Any],
    db: AsyncSession,
    claims: dict[str, Any],
    client: MikrotikRestClient | None,
) -> Any:
    from src.api.v1 import wifi as wifi_api

    return await wifi_api._execute_create_capsman_configuration(
        router_id,
        _wifi_cfg_from_payload(payload),
        db,
        claims,
        bypass_maker_checker=True,
        commit_changes=False,
        client=client,
    )


async def _deferred_wifi_create_sec(
    router_id: uuid.UUID,
    payload: dict[str, Any],
    db: AsyncSession,
    claims: dict[str, Any],
    client: MikrotikRestClient | None,
) -> Any:
    from src.api.v1 import wifi as wifi_api

    return await wifi_api._execute_create_security_profile(
        router_id,
        _wifi_sec_from_payload(payload),
        db,
        claims,
        bypass_maker_checker=True,
        commit_changes=False,
        client=client,
    )


async def _deferred_wifi_create_prov(
    router_id: uuid.UUID,
    payload: dict[str, Any],
    db: AsyncSession,
    claims: dict[str, Any],
    client: MikrotikRestClient | None,
) -> Any:
    from src.api.v1 import wifi as wifi_api

    return await wifi_api._execute_create_provisioning_rule(
        router_id,
        _wifi_prov_from_payload(payload),
        db,
        claims,
        bypass_maker_checker=True,
        commit_changes=False,
        client=client,
    )


async def _deferred_wifi_reprovision(
    router_id: uuid.UUID,
    payload: dict[str, Any],
    db: AsyncSession,
    claims: dict[str, Any],
    client: MikrotikRestClient | None,
) -> Any:
    from src.api.v1 import wifi as wifi_api

    return await wifi_api._execute_reprovision_capsman_fleet(
        router_id, db, claims, bypass_maker_checker=True, commit_changes=False, client=client
    )


async def _deferred_wifi_quick_setup(
    router_id: uuid.UUID,
    payload: dict[str, Any],
    db: AsyncSession,
    claims: dict[str, Any],
    client: MikrotikRestClient | None,
) -> Any:
    from src.api.v1 import wifi as wifi_api
    from src.schemas.enterprise import WifiQuickSetupRequest

    qs_req = WifiQuickSetupRequest(
        corporate_ssid=str(payload["corporate_ssid"]),
        corporate_passphrase=str(payload.get("corporate_passphrase") or ""),
        guest_ssid_enabled=bool(payload.get("guest_ssid_enabled", False)),
        guest_ssid=payload.get("guest_ssid"),
        guest_passphrase=payload.get("guest_passphrase"),
        guest_vlan_id=payload.get("guest_vlan_id", 200),
        bridge_name=str(payload.get("bridge_name") or "bridge"),
    )
    return await wifi_api._execute_quick_setup_wifi(
        router_id, qs_req, db, claims, bypass_maker_checker=True, commit_changes=False, client=client
    )


_WIFI_COLLECTION_HANDLERS: dict[tuple[str, str], Any] = {
    ("POST", "interface/wifi/capsman/set"): _deferred_wifi_toggle,
    ("PUT", "interface/wifi/configuration"): _deferred_wifi_create_cfg,
    ("PUT", "interface/wifi/security"): _deferred_wifi_create_sec,
    ("PUT", "interface/wifi/provisioning"): _deferred_wifi_create_prov,
    ("POST", "interface/wifi/radio/provision"): _deferred_wifi_reprovision,
    ("POST", "interface/wifi/quick-setup"): _deferred_wifi_quick_setup,
}


async def _deferred_wifi_patch_cfg(
    router_id: uuid.UUID,
    item_id: str,
    payload: dict[str, Any],
    db: AsyncSession,
    claims: dict[str, Any],
    client: MikrotikRestClient | None,
) -> Any:
    from src.api.v1 import wifi as wifi_api

    return await wifi_api._execute_update_capsman_configuration(
        router_id,
        item_id,
        _wifi_patch_from_payload(payload),
        db,
        claims,
        bypass_maker_checker=True,
        commit_changes=False,
        client=client,
    )


async def _deferred_wifi_del_cfg(
    router_id: uuid.UUID,
    item_id: str,
    _payload: dict[str, Any],
    db: AsyncSession,
    claims: dict[str, Any],
    client: MikrotikRestClient | None,
) -> dict[str, Any]:
    from src.api.v1 import wifi as wifi_api

    await wifi_api._execute_delete_capsman_configuration(
        router_id, item_id, db, claims, bypass_maker_checker=True, commit_changes=False, client=client
    )
    return {"status": "DELETED", "id": item_id}


async def _deferred_wifi_del_sec(
    router_id: uuid.UUID,
    item_id: str,
    _payload: dict[str, Any],
    db: AsyncSession,
    claims: dict[str, Any],
    client: MikrotikRestClient | None,
) -> dict[str, Any]:
    from src.api.v1 import wifi as wifi_api

    await wifi_api._execute_delete_security_profile(
        router_id, item_id, db, claims, bypass_maker_checker=True, commit_changes=False, client=client
    )
    return {"status": "DELETED", "id": item_id}


async def _deferred_wifi_del_prov(
    router_id: uuid.UUID,
    item_id: str,
    _payload: dict[str, Any],
    db: AsyncSession,
    claims: dict[str, Any],
    client: MikrotikRestClient | None,
) -> dict[str, Any]:
    from src.api.v1 import wifi as wifi_api

    await wifi_api._execute_delete_provisioning_rule(
        router_id, item_id, db, claims, bypass_maker_checker=True, commit_changes=False, client=client
    )
    return {"status": "DELETED", "id": item_id}


async def _deferred_wifi_del_client(
    router_id: uuid.UUID,
    item_id: str,
    _payload: dict[str, Any],
    db: AsyncSession,
    claims: dict[str, Any],
    client: MikrotikRestClient | None,
) -> dict[str, Any]:
    from src.api.v1 import wifi as wifi_api

    await wifi_api._execute_delete_wifi_client(
        router_id, item_id, db, claims, bypass_maker_checker=True, commit_changes=False, client=client
    )
    return {"status": "DELETED", "id": item_id}


_WIFI_ITEM_HANDLERS: dict[tuple[str, str], Any] = {
    ("PATCH", "interface/wifi/configuration"): _deferred_wifi_patch_cfg,
    ("DELETE", "interface/wifi/configuration"): _deferred_wifi_del_cfg,
    ("DELETE", "interface/wifi/security"): _deferred_wifi_del_sec,
    ("DELETE", "interface/wifi/provisioning"): _deferred_wifi_del_prov,
    ("DELETE", "interface/wifi/registration-table"): _deferred_wifi_del_client,
}


_WIFI_COLLECTION_DEFERRED_OPS: dict[tuple[str, str], str] = {
    ("POST", "interface/wifi/capsman/set"): "wifi_toggle",
    ("PUT", "interface/wifi/configuration"): "wifi_create_cfg",
    ("PUT", "interface/wifi/security"): "wifi_create_sec",
    ("PUT", "interface/wifi/provisioning"): "wifi_create_prov",
    ("POST", "interface/wifi/radio/provision"): "wifi_reprovision_fleet",
    ("POST", "interface/wifi/quick-setup"): "wifi_quick_setup",
}

_WIFI_ITEM_DEFERRED_OPS: dict[tuple[str, str], str] = {
    ("PATCH", "interface/wifi/configuration"): "wifi_patch_cfg",
    ("DELETE", "interface/wifi/configuration"): "wifi_del_cfg",
    ("DELETE", "interface/wifi/security"): "wifi_del_sec",
    ("DELETE", "interface/wifi/provisioning"): "wifi_del_prov",
    ("DELETE", "interface/wifi/registration-table"): "wifi_del_client",
}


def _is_valid_wifi_deferred_approval(approval: ApprovalRequest) -> bool:
    if not approval.router_id:
        return False
    method = approval.ros_rest_method.upper()
    path = _safe_normalize_rest_path(approval.ros_rest_path)
    if not path or not path.startswith("interface/wifi/"):
        return False
    raw_payload = approval.request_payload if isinstance(approval.request_payload, dict) else {}
    deferred_op = raw_payload.get(DEFERRED_OP_KEY)
    if not isinstance(deferred_op, str) or not deferred_op:
        return False
    col_match = _WIFI_COLLECTION_DEFERRED_OPS.get((method, path)) == deferred_op
    item_match = "/" in path and _WIFI_ITEM_DEFERRED_OPS.get((method, path.rsplit("/", 1)[0])) == deferred_op
    if not (col_match or item_match):
        return False
    return verify_internal_dispatch_signature(approval, dispatch_kind="deferred_op", dispatch_op=deferred_op)


def _has_untrusted_internal_dispatch_metadata(approval: ApprovalRequest) -> bool:
    payload = approval.request_payload if isinstance(approval.request_payload, dict) else {}
    if MCP_TOOL_KEY in payload:
        return not _is_valid_mcp_deferred_approval(approval)
    if DEFERRED_OP_KEY in payload:
        return not (_is_valid_l2_bulk_deferred_approval(approval) or _is_valid_wifi_deferred_approval(approval))
    return DISPATCH_SIG_KEY in payload


async def _execute_deferred_wifi_operation(
    approval: ApprovalRequest,
    claims: dict[str, Any],
    db: AsyncSession,
    client: MikrotikRestClient | None = None,
) -> dict[str, Any] | None:
    if not _is_valid_wifi_deferred_approval(approval):
        return None
    method = approval.ros_rest_method.upper()
    path = _normalize_rest_path(approval.ros_rest_path)
    payload = _decrypt_approval_payload(approval)
    deferred_op = str(payload.get(DEFERRED_OP_KEY) or "")
    col_handler = _WIFI_COLLECTION_HANDLERS.get((method, path))
    if col_handler is not None and _WIFI_COLLECTION_DEFERRED_OPS.get((method, path)) == deferred_op:
        res = await col_handler(approval.router_id, payload, db, claims, client)
        return res.model_dump(mode="json") if hasattr(res, "model_dump") else dict(res)
    prefix, item_id = path.rsplit("/", 1)
    item_handler = _WIFI_ITEM_HANDLERS.get((method, prefix))
    if item_handler is None or _WIFI_ITEM_DEFERRED_OPS.get((method, prefix)) != deferred_op:
        return None
    item_res = await item_handler(approval.router_id, item_id, payload, db, claims, client)
    return item_res.model_dump(mode="json") if hasattr(item_res, "model_dump") else dict(item_res)


async def _try_domain_deferred_dispatch(
    client: MikrotikRestClient | None,
    approval: ApprovalRequest,
    claims: dict[str, Any] | None,
    db: AsyncSession | None,
    tenant_id: uuid.UUID | None,
    checker_user_id: uuid.UUID | None,
) -> dict[str, Any] | None:
    if not (claims and db and tenant_id and checker_user_id):
        return None
    mcp_res = await _execute_mcp_deferred_tool(approval, claims, db, tenant_id, checker_user_id, client=client)
    if mcp_res is not None:
        return mcp_res
    wifi_res = await _execute_deferred_wifi_operation(approval, claims, db, client=client)
    return scrub_approval_payload(wifi_res) if wifi_res is not None else None


async def _execute_approval_lifecycle(
    client: MikrotikRestClient | None,
    approval: ApprovalRequest,
    now_utc: datetime,
    claims: dict[str, Any] | None = None,
    db: AsyncSession | None = None,
    tenant_id: uuid.UUID | None = None,
    checker_user_id: uuid.UUID | None = None,
) -> tuple[str, int]:
    try:
        domain_res = await _try_domain_deferred_dispatch(client, approval, claims, db, tenant_id, checker_user_id)
        if domain_res is not None:
            approval.execution_result = domain_res
            approval.status = ApprovalStatusEnum.APPROVED_AND_EXECUTED
            approval.executed_at = now_utc
            return "MAKER_CHECKER_APPROVED_AND_EXECUTED", 200
        if _has_untrusted_internal_dispatch_metadata(approval):
            raise ValueError("Metadato de despacho diferido no autorizado o firma de integridad inválida")
        if client:
            bulk_res = await _execute_deferred_l2_bulk(approval, client)
            exec_res = bulk_res if bulk_res is not None else await _execute_deferred_operation(client, approval)
            approval.execution_result = (
                scrub_approval_payload(exec_res)
                if isinstance(exec_res, dict)
                else {"response": sanitize_sensitive_data(exec_res)}
            )
        approval.status = ApprovalStatusEnum.APPROVED_AND_EXECUTED
        approval.executed_at = now_utc
        return "MAKER_CHECKER_APPROVED_AND_EXECUTED", 200
    except Exception as exc:
        logger.error("Error al ejecutar cambio diferido aprobado: %s", exc)
        approval.status = ApprovalStatusEnum.APPROVED_EXECUTION_FAILED
        err_detail = str(exc.detail) if isinstance(exc, HTTPException) else str(exc)
        approval.execution_result = {"error": err_detail}
        return "MAKER_CHECKER_EXECUTION_FAILED", 500


async def _log_approval_audit(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    claims: dict[str, Any],
    request: Request,
    checker_user_id: uuid.UUID,
    approval: ApprovalRequest,
    router_name: str | None,
    event_action: str,
    stat_code: int,
) -> None:
    err_msg = (
        str(approval.execution_result.get("error"))
        if (stat_code == 500 and approval.execution_result is not None)
        else None
    )
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "checker"),
        actor_role=claims.get("rol", SystemRoleEnum.SUPPORT_L3.value),
        actor_ip=extract_client_ip(request),
        event_category="MAKER_CHECKER",
        event_action=event_action,
        actor_user_id=checker_user_id,
        router_id=approval.router_id,
        router_display_name=router_name,
        ros_rest_method=approval.ros_rest_method,
        ros_rest_endpoint=approval.ros_rest_path,
        before_state=(
            scrub_approval_payload(approval.previous_state_snapshot)
            if approval.previous_state_snapshot is not None
            else None
        ),
        after_state=scrub_approval_payload(approval.request_payload),
        status_code=stat_code,
        error_message=err_msg,
    )


@router.post(
    "/{approval_id}/approve",
    response_model=ApprovalRequestResponse,
)
async def approve_request(
    approval_id: uuid.UUID,
    payload: ApproveRequestPayload,
    request: Request,
    claims: dict[str, Any] = Depends(require_action("APPROVE_MAKER_CHECKER")),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> ApprovalRequestResponse:
    """Aprobación Checker: Aplica el cambio diferido en el MikroTik con Safe Mode."""
    tenant_id = uuid.UUID(claims["tid"])
    checker_user_id = uuid.UUID(claims["sub"])

    from src.api.v1.vault import _verify_admin_totp

    checker_user = await db.get(User, checker_user_id) if isinstance(db, AsyncSession) else None
    if isinstance(checker_user, User) and getattr(checker_user, "totp_enabled", False):
        if not payload.totp_code:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Código 2FA TOTP requerido para aprobar cambios críticos en la red",
            )
        await _verify_admin_totp(db, tenant_id, checker_user_id, payload.totp_code)
    elif payload.totp_code:
        await _verify_admin_totp(db, tenant_id, checker_user_id, payload.totp_code)

    is_real_session = isinstance(db, AsyncSession)
    if is_real_session:
        stmt_lock = (
            select(ApprovalRequest)
            .where(ApprovalRequest.id == approval_id, ApprovalRequest.tenant_id == tenant_id)
            .with_for_update()
        )
        approval = (await db.execute(stmt_lock)).scalar_one_or_none()
    else:
        approval = await db.get(ApprovalRequest, approval_id)
    if not approval or approval.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="Solicitud de aprobación no encontrada")

    # Inquebrantable SoD: Quien solicita NUNCA puede aprobar su propio cambio (excepto SUPERADMIN_GLOBAL en entorno único)
    if approval.requested_by == checker_user_id and claims.get("rol") != SystemRoleEnum.SUPERADMIN_GLOBAL.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Violación Maker-Checker: El solicitante no puede aprobar su propio cambio",
        )

    try:
        _verify_pending_and_not_expired(approval)
    except HTTPException:
        if approval.status == ApprovalStatusEnum.EXPIRED:
            await db.commit()
        raise

    if _has_untrusted_internal_dispatch_metadata(approval):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solicitud Maker-Checker rechazada: metadato de despacho diferido no autorizado o firma inválida",
        )

    is_mcp_upgrade = (
        _is_valid_mcp_deferred_approval(approval)
        and approval.request_payload.get(MCP_TOOL_KEY) == "rosgrid_execute_poe_aware_upgrade"
    )
    is_valid_bulk_job = (
        approval.action_type == CriticalActionTypeEnum.BULK_MULTI_ROUTER_EXECUTION
        and not is_mcp_upgrade
        and approval.ros_rest_method.upper() in ("BULK", "POST")
        and _safe_normalize_rest_path(approval.ros_rest_path) == "operations/bulk-jobs"
    )
    if approval.action_type == CriticalActionTypeEnum.BULK_MULTI_ROUTER_EXECUTION and not (
        is_mcp_upgrade or is_valid_bulk_job
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solicitud BULK_MULTI_ROUTER_EXECUTION con origen o método REST no autorizado",
        )

    # Transición atómica PENDING -> EXECUTING + commit corto para liberar SELECT FOR UPDATE antes de I/O HTTP
    if is_real_session:
        approval.status = ApprovalStatusEnum.EXECUTING
        await db.commit()

    client: MikrotikRestClient | None = None
    router_name: str | None = None
    now_utc = datetime.now(UTC)
    final_status = ApprovalStatusEnum.APPROVED_EXECUTION_FAILED
    final_result: dict[str, Any] | None = None
    final_executed_at: datetime | None = None
    event_action = "MAKER_CHECKER_EXECUTION_FAILED"
    stat_code = 500

    try:
        if approval.router_id:
            r_obj, client = await get_router_and_client(approval.router_id, claims, db, require_write=True)
            router_name = r_obj.display_name

        if is_valid_bulk_job:
            stmt_job = select(BulkJob).where(BulkJob.approval_request_id == approval.id)
            job_obj = (await db.execute(stmt_job)).scalar_one_or_none()
            if job_obj:
                job_obj = await execute_bulk_job_on_fleet(job_obj, db, claims)
                if job_obj.status in (BulkJobStatusEnum.COMPLETED, BulkJobStatusEnum.PARTIAL_FAILURE):
                    final_status = ApprovalStatusEnum.APPROVED_AND_EXECUTED
                    final_result = {
                        "succeeded_count": job_obj.succeeded_count,
                        "failed_count": job_obj.failed_count,
                        "total_routers": job_obj.total_routers,
                        "job_status": job_obj.status.value,
                    }
                    event_action = "MAKER_CHECKER_APPROVED_AND_EXECUTED"
                    stat_code = 200
                else:
                    final_status = ApprovalStatusEnum.APPROVED_EXECUTION_FAILED
                    final_result = {
                        "succeeded_count": job_obj.succeeded_count,
                        "failed_count": job_obj.failed_count,
                        "job_status": job_obj.status.value,
                        "error": "Falló la ejecución de la plantilla en los routers objetivo",
                    }
                    event_action = "MAKER_CHECKER_EXECUTION_FAILED"
                    stat_code = 500
            else:
                final_status = ApprovalStatusEnum.APPROVED_AND_EXECUTED
                final_result = {"status": "NO_BULK_JOB_ATTACHED"}
                event_action = "MAKER_CHECKER_APPROVED_AND_EXECUTED"
                stat_code = 200
            final_executed_at = now_utc
        else:
            event_action, stat_code = await _execute_approval_lifecycle(
                client, approval, now_utc, claims=claims, db=db, tenant_id=tenant_id, checker_user_id=checker_user_id
            )
            final_status = approval.status
            final_result = approval.execution_result
            final_executed_at = approval.executed_at
    except HTTPException as http_exc:
        if is_real_session:
            approval.status = ApprovalStatusEnum.APPROVED_EXECUTION_FAILED
            approval.reviewed_by = checker_user_id
            approval.reviewed_at = now_utc
            approval.review_comment = payload.review_comment
            approval.execution_result = {"error": str(http_exc.detail)}
            await db.commit()
        raise
    finally:
        if client is not None:
            await client.close()

    async def _finalize_approval() -> None:
        approval.reviewed_by = checker_user_id
        approval.reviewed_at = now_utc
        approval.review_comment = payload.review_comment
        approval.status = final_status
        approval.execution_result = final_result
        approval.executed_at = final_executed_at
        await _log_approval_audit(
            db, tenant_id, claims, request, checker_user_id, approval, router_name, event_action, stat_code
        )

    if is_real_session:
        async with db.begin_nested():
            await _finalize_approval()
    else:
        await _finalize_approval()

    await db.commit()
    await db.refresh(approval)

    await publish_maker_checker_event(
        tenant_id=tenant_id,
        event_name="MAKER_CHECKER_RESOLVED",
        approval_id=approval.id,
        summary=approval.summary,
        router_id=approval.router_id,
        resolution_status=approval.status.value if hasattr(approval.status, "value") else str(approval.status),
    )

    if approval.router_id and approval.ros_rest_path:
        try:
            redis = get_redis_client()
            clean_p = strip_leading_rest_prefixes(approval.ros_rest_path)
            if clean_p and clean_p.lower() != "rest":
                await invalidate_webfig_cache(redis, tenant_id, approval.router_id, f"/{clean_p}")
                if "/" in clean_p:
                    await invalidate_webfig_cache(redis, tenant_id, approval.router_id, f"/{clean_p.rsplit('/', 1)[0]}")
        except Exception as exc:
            logger.debug("Invalidación de caché L2 WebFig tras aprobación omitida: %s", exc)

    return ApprovalRequestResponse(
        id=approval.id,
        tenant_id=approval.tenant_id,
        router_id=approval.router_id,
        router_name=router_name,
        action_type=approval.action_type.value,
        status=approval.status.value,
        summary=approval.summary,
        requester_justification=approval.requester_justification,
        ros_rest_method=approval.ros_rest_method,
        ros_rest_path=approval.ros_rest_path,
        request_payload=scrub_approval_payload(approval.request_payload),
        previous_state_snapshot=(
            scrub_approval_payload(approval.previous_state_snapshot)
            if approval.previous_state_snapshot is not None
            else None
        ),
        requested_by=approval.requested_by,
        reviewed_by=approval.reviewed_by,
        review_comment=approval.review_comment,
        expires_at=approval.expires_at,
        reviewed_at=approval.reviewed_at,
        executed_at=approval.executed_at,
        execution_result=(
            scrub_approval_payload(approval.execution_result) if approval.execution_result is not None else None
        ),
        created_at=approval.created_at,
    )


@router.post(
    "/{approval_id}/reject",
    response_model=ApprovalRequestResponse,
)
async def reject_request(
    approval_id: uuid.UUID,
    payload: RejectRequestPayload,
    request: Request,
    claims: dict[str, Any] = Depends(require_action("APPROVE_MAKER_CHECKER")),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> ApprovalRequestResponse:
    """Rechaza una solicitud de cambio pendiente."""
    tenant_id = uuid.UUID(claims["tid"])
    checker_user_id = uuid.UUID(claims["sub"])

    from src.api.v1.vault import _verify_admin_totp

    checker_user = await db.get(User, checker_user_id) if isinstance(db, AsyncSession) else None
    if isinstance(checker_user, User) and getattr(checker_user, "totp_enabled", False):
        if not payload.totp_code:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Código 2FA TOTP requerido para aprobar cambios críticos en la red",
            )
        await _verify_admin_totp(db, tenant_id, checker_user_id, payload.totp_code)
    elif payload.totp_code:
        await _verify_admin_totp(db, tenant_id, checker_user_id, payload.totp_code)

    if isinstance(db, AsyncSession):
        stmt_lock = (
            select(ApprovalRequest)
            .where(ApprovalRequest.id == approval_id, ApprovalRequest.tenant_id == tenant_id)
            .with_for_update()
        )
        approval = (await db.execute(stmt_lock)).scalar_one_or_none()
    else:
        approval = await db.get(ApprovalRequest, approval_id)
    if not approval or approval.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="Solicitud de aprobación no encontrada")

    # Inquebrantable SoD: Quien solicita NUNCA puede dictaminar como Checker (salvo SUPERADMIN_GLOBAL)
    if approval.requested_by == checker_user_id and claims.get("rol") != SystemRoleEnum.SUPERADMIN_GLOBAL.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Violación Maker-Checker: El solicitante no puede dictaminar el rechazo formal como Checker",
        )

    if approval.status != ApprovalStatusEnum.PENDING:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"La solicitud no está pendiente (estado actual: {approval.status.value})",
        )

    now_utc = datetime.now(UTC)

    async def _apply_reject() -> None:
        approval.status = ApprovalStatusEnum.REJECTED
        approval.reviewed_by = checker_user_id
        approval.reviewed_at = now_utc
        approval.review_comment = payload.review_comment

        await write_audit_log(
            session=db,
            tenant_id=tenant_id,
            actor_username=str(claims.get("preferred_username") or claims.get("username") or "checker"),
            actor_role=claims.get("rol", SystemRoleEnum.SUPPORT_L3.value),
            actor_ip=extract_client_ip(request),
            event_category="MAKER_CHECKER",
            event_action="MAKER_CHECKER_REJECTED",
            actor_user_id=checker_user_id,
            router_id=approval.router_id,
            status_code=200,
        )
        if approval.action_type == CriticalActionTypeEnum.BULK_MULTI_ROUTER_EXECUTION:
            stmt_job = select(BulkJob).where(BulkJob.approval_request_id == approval.id)
            job_obj = (await db.execute(stmt_job)).scalar_one_or_none()
            if job_obj:
                job_obj.status = BulkJobStatusEnum.FAILED

    if isinstance(db, AsyncSession):
        async with db.begin_nested():
            await _apply_reject()
    else:
        await _apply_reject()

    await db.commit()
    await db.refresh(approval)

    await publish_maker_checker_event(
        tenant_id=tenant_id,
        event_name="MAKER_CHECKER_RESOLVED",
        approval_id=approval.id,
        summary=approval.summary,
        router_id=approval.router_id,
        resolution_status="REJECTED",
    )

    return ApprovalRequestResponse(
        id=approval.id,
        tenant_id=approval.tenant_id,
        router_id=approval.router_id,
        action_type=approval.action_type.value,
        status=approval.status.value,
        summary=approval.summary,
        requester_justification=approval.requester_justification,
        ros_rest_method=approval.ros_rest_method,
        ros_rest_path=approval.ros_rest_path,
        request_payload=scrub_approval_payload(approval.request_payload),
        previous_state_snapshot=(
            scrub_approval_payload(approval.previous_state_snapshot)
            if approval.previous_state_snapshot is not None
            else None
        ),
        requested_by=approval.requested_by,
        reviewed_by=approval.reviewed_by,
        review_comment=approval.review_comment,
        expires_at=approval.expires_at,
        reviewed_at=approval.reviewed_at,
        executed_at=approval.executed_at,
        execution_result=(
            scrub_approval_payload(approval.execution_result) if approval.execution_result is not None else None
        ),
        created_at=approval.created_at,
    )
