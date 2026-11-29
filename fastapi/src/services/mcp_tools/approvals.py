# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Constructores y persistencia de solicitudes Maker-Checker (AWAITING_APPROVAL) para tools mutantes MCP."""

import json
import logging
import unicodedata
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.dispatch_security import (
    DISPATCH_SIG_KEY,
    MCP_TOOL_KEY,
    assert_no_reserved_internal_keys,
    sign_internal_dispatch,
    strip_leading_rest_prefixes,
    validate_ros_item_id,
)
from src.models.inventory import Router
from src.models.ipam import BandwidthProfile, SubscriberDevice
from src.models.operations import (
    ApprovalRequest,
    ApprovalStatusEnum,
    CriticalActionTypeEnum,
)
from src.redis_layer.client import get_redis_client
from src.services.mcp_tools.catalog import (
    ALLOWED_MCP_PROPOSE_HTTP_METHODS,
    RESERVED_MCP_PAYLOAD_KEYS,
    resolve_critical_action,
)
from src.services.mcp_tools.helpers import parse_poe_upgrade_args
from src.services.mcp_tools.security import (
    verify_mcp_router_permission,
    verify_mcp_routers_access,
    verify_tenant_resource_ownership,
)

logger = logging.getLogger(__name__)


async def _publish_canonical_maker_checker_requested(
    *,
    tenant_id: uuid.UUID,
    approval_id: uuid.UUID,
    summary: str,
    router_id: uuid.UUID | None,
) -> None:
    """Publica MAKER_CHECKER_REQUESTED en KeyDB Pub/Sub bajo Contrato 10 después del commit."""
    try:
        redis = get_redis_client()
        if not redis or not hasattr(redis, "publish"):
            return
        now_iso = datetime.now(UTC).isoformat()
        payload = {
            "id": str(uuid.uuid4()),
            "type": "MAKER_CHECKER_REQUESTED",
            "event": "MAKER_CHECKER_REQUESTED",
            "event_name": "MAKER_CHECKER_REQUESTED",
            "tenant_id": str(tenant_id),
            "router_id": str(router_id) if router_id else None,
            "approval_request_id": str(approval_id),
            "severity": "WARNING",
            "message": summary,
            "status": "PENDING",
            "timestamp": now_iso,
            "timestamp_iso": now_iso,
            "payload": {
                "approval_request_id": str(approval_id),
                "summary": summary,
                "status": "PENDING",
                "severity": "WARNING",
            },
        }
        await redis.publish(f"rg:pubsub:events:{tenant_id}", json.dumps(payload))
    except Exception as exc:
        logger.debug("No se pudo publicar MAKER_CHECKER_REQUESTED en Pub/Sub: %s", exc)


async def create_mcp_approval_request(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    router_id: uuid.UUID | None,
    action_type: CriticalActionTypeEnum,
    summary: str,
    justification: str,
    ros_rest_method: str,
    ros_rest_path: str,
    request_payload: dict[str, Any],
    extra_fields: dict[str, Any] | None = None,
    *,
    publish_event_fn: Callable[..., Awaitable[Any]] | None = None,
) -> dict[str, Any]:
    """Crea una solicitud Maker-Checker PENDING y publica evento Pub/Sub."""
    now = datetime.now(UTC)
    req_id = uuid.uuid4()
    stored_payload = dict(request_payload)
    mcp_tool_name = stored_payload.get(MCP_TOOL_KEY)
    if isinstance(mcp_tool_name, str) and mcp_tool_name:
        stored_payload[DISPATCH_SIG_KEY] = sign_internal_dispatch(
            tenant_id=tenant_id,
            router_id=router_id,
            ros_rest_method=ros_rest_method.upper(),
            ros_rest_path=ros_rest_path,
            action_type=action_type,
            dispatch_kind="mcp_tool",
            dispatch_op=mcp_tool_name,
            payload=stored_payload,
        )
    req = ApprovalRequest(
        id=req_id,
        tenant_id=tenant_id,
        router_id=router_id,
        action_type=action_type,
        status=ApprovalStatusEnum.PENDING,
        summary=summary[:255],
        requester_justification=justification,
        ros_rest_method=ros_rest_method.upper(),
        ros_rest_path=ros_rest_path[:255],
        request_payload=stored_payload,
        requested_by=user_id,
        expires_at=now + timedelta(hours=24),
    )
    db.add(req)
    await db.flush()
    if hasattr(db, "commit"):
        await db.commit()
    effective_approval_id = req.id or req_id
    if publish_event_fn is not None:
        await publish_event_fn(
            tenant_id=tenant_id,
            event_name="MAKER_CHECKER_REQUESTED",
            approval_id=effective_approval_id,
            summary=req.summary,
            router_id=router_id,
        )
    else:
        await _publish_canonical_maker_checker_requested(
            tenant_id=tenant_id,
            approval_id=effective_approval_id,
            summary=req.summary,
            router_id=router_id,
        )
    resp: dict[str, Any] = {
        "status": "AWAITING_APPROVAL",
        "approval_request_id": str(req.id or req_id),
        "safe_mode_timeout_seconds": 60,
        "message": "Propuesta enviada exitosamente a la bandeja de aprobación Maker-Checker (Safe Mode 60s)",
    }
    if extra_fields:
        resp.update(extra_fields)
    return resp


def _validate_propose_ros_path(ros_path: str) -> str:
    clean_ros_path = unicodedata.normalize("NFKC", ros_path).strip().strip("/")
    if not clean_ros_path or "//" in clean_ros_path:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Ruta REST inválida o sospechosa en propuesta MCP: '{ros_path}'",
        )
    for seg in clean_ros_path.split("/"):
        validate_ros_item_id(seg, field_name="ros_path")
    clean_ros_path = strip_leading_rest_prefixes(clean_ros_path)
    if not clean_ros_path:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Ruta REST inválida o sospechosa en propuesta MCP: '{ros_path}'",
        )
    lowered = clean_ros_path.lower()
    if lowered == "rest" or lowered.startswith("rest."):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Ruta prohibida en propuesta MCP: '/{clean_ros_path}'",
        )
    for forbidden in ("user", "system/reset-configuration", "system/license"):
        if lowered == forbidden or lowered.startswith(f"{forbidden}/") or lowered.startswith(f"{forbidden}."):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Ruta prohibida en propuesta MCP: '/{clean_ros_path}'",
            )
    if len(clean_ros_path) > 254:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ruta REST excede la longitud máxima permitida (255 caracteres).",
        )
    return f"/{clean_ros_path}"


def _append_dot_id_if_needed(normalized_path: str, http_method: str, raw_payload: dict[str, Any]) -> str:
    raw_dot_id = raw_payload.get(".id")
    if http_method not in ("PATCH", "DELETE") or raw_dot_id is None or not str(raw_dot_id).strip():
        return normalized_path
    dot_id = validate_ros_item_id(str(raw_dot_id), field_name=".id")
    last_seg = normalized_path.rsplit("/", 1)[-1]
    if last_seg == dot_id:
        return normalized_path
    if last_seg.startswith("*") or last_seg.isdigit():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Identificador .id no coincide con el identificador de la ruta REST",
        )
    combined = f"{normalized_path}/{dot_id}"
    if len(combined) > 255:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ruta REST excede la longitud máxima permitida (255 caracteres).",
        )
    return combined


async def handle_propose_network_change(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    publish_event_fn: Callable[..., Awaitable[Any]] | None = None,
) -> dict[str, Any]:
    """Valida y encola en Maker-Checker una propuesta genérica de cambio RouterOS REST."""
    router_id = uuid.UUID(str(args["router_id"]))
    http_method = str(args.get("http_method", "POST")).upper()
    if http_method not in ALLOWED_MCP_PROPOSE_HTTP_METHODS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Método HTTP no permitido en propuesta MCP: {http_method}",
        )
    await verify_tenant_resource_ownership(db, Router, router_id, tenant_id, "Router")
    await verify_mcp_router_permission(db, tenant_id, user_id, claims, router_id)
    act_type = resolve_critical_action(args.get("category", "FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE"))
    raw_payload = dict(args.get("payload") or {})
    assert_no_reserved_internal_keys(raw_payload, field_name="payload")
    normalized_path = _validate_propose_ros_path(str(args.get("ros_path", "")).strip())
    normalized_path = _append_dot_id_if_needed(normalized_path, http_method, raw_payload)
    sanitized_payload = {
        k: v
        for k, v in raw_payload.items()
        if k not in RESERVED_MCP_PAYLOAD_KEYS
        and not (http_method in ("PATCH", "DELETE") and str(k).strip().lower() in {".id", "id"})
    }
    return await create_mcp_approval_request(
        db=db,
        tenant_id=tenant_id,
        user_id=user_id,
        router_id=router_id,
        action_type=act_type,
        summary=f"MCP AI Propose: {normalized_path}",
        justification=str(args.get("justification", "MCP AI Agent proposal")),
        ros_rest_method=http_method,
        ros_rest_path=normalized_path,
        request_payload=sanitized_payload,
        publish_event_fn=publish_event_fn,
    )


async def _verify_subscriber_device_access(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    service_id: uuid.UUID,
) -> Any:
    device = await verify_tenant_resource_ownership(
        db, SubscriberDevice, service_id, tenant_id, "Dispositivo de abonado"
    )
    if isinstance(device, SubscriberDevice) and getattr(device, "router_id", None):
        await verify_mcp_router_permission(db, tenant_id, user_id, claims, device.router_id)
    return device


async def handle_isolate_subscriber(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    publish_event_fn: Callable[..., Awaitable[Any]] | None = None,
) -> dict[str, Any]:
    """Encola propuesta Maker-Checker de aislamiento técnico de abonado."""
    service_id = uuid.UUID(str(args["subscriber_device_id"]))
    await _verify_subscriber_device_access(db, tenant_id, user_id, claims, service_id)
    ik = str(args.get("idempotency_key") or uuid.uuid4())
    reason = str(args.get("reason") or "MCP AI Subscriber Isolation Proposal")
    return await create_mcp_approval_request(
        db=db,
        tenant_id=tenant_id,
        user_id=user_id,
        router_id=None,
        action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
        summary=f"MCP AI Isolate Subscriber: {service_id}",
        justification=reason,
        ros_rest_method="POST",
        ros_rest_path="/ip/firewall/address-list",
        request_payload={
            "mcp_tool": "rosgrid_isolate_subscriber",
            "subscriber_device_id": str(service_id),
            "idempotency_key": ik,
            "reason": reason,
        },
        extra_fields={"service_id": str(service_id)},
        publish_event_fn=publish_event_fn,
    )


async def handle_restore_subscriber(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    publish_event_fn: Callable[..., Awaitable[Any]] | None = None,
) -> dict[str, Any]:
    """Encola propuesta Maker-Checker de restauración técnica de abonado."""
    service_id = uuid.UUID(str(args["subscriber_device_id"]))
    await _verify_subscriber_device_access(db, tenant_id, user_id, claims, service_id)
    ik = str(args.get("idempotency_key") or uuid.uuid4())
    return await create_mcp_approval_request(
        db=db,
        tenant_id=tenant_id,
        user_id=user_id,
        router_id=None,
        action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
        summary=f"MCP AI Restore Subscriber: {service_id}",
        justification="MCP AI Subscriber Restoration Proposal",
        ros_rest_method="DELETE",
        ros_rest_path="/ip/firewall/address-list",
        request_payload={
            "mcp_tool": "rosgrid_restore_subscriber",
            "subscriber_device_id": str(service_id),
            "idempotency_key": ik,
        },
        extra_fields={"service_id": str(service_id)},
        publish_event_fn=publish_event_fn,
    )


async def handle_change_rate_limit(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    publish_event_fn: Callable[..., Awaitable[Any]] | None = None,
) -> dict[str, Any]:
    """Encola propuesta Maker-Checker de cambio de perfil QoS para abonado."""
    service_id = uuid.UUID(str(args["subscriber_device_id"]))
    profile_id = uuid.UUID(str(args["bandwidth_profile_id"]))
    await _verify_subscriber_device_access(db, tenant_id, user_id, claims, service_id)
    await verify_tenant_resource_ownership(db, BandwidthProfile, profile_id, tenant_id, "Perfil de ancho de banda")
    ik = str(args.get("idempotency_key") or uuid.uuid4())
    return await create_mcp_approval_request(
        db=db,
        tenant_id=tenant_id,
        user_id=user_id,
        router_id=None,
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        summary=f"MCP AI Change Rate Limit: {service_id} -> {profile_id}",
        justification="MCP AI QoS Rate Limit Change Proposal",
        ros_rest_method="PATCH",
        ros_rest_path="/queue/simple",
        request_payload={
            "mcp_tool": "rosgrid_change_rate_limit",
            "subscriber_device_id": str(service_id),
            "bandwidth_profile_id": str(profile_id),
            "idempotency_key": ik,
        },
        extra_fields={
            "service_id": str(service_id),
            "bandwidth_profile_id": str(profile_id),
        },
        publish_event_fn=publish_event_fn,
    )


async def handle_execute_poe_aware_upgrade(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    resolve_upgrade_stages_fn: Callable[[uuid.UUID, list[uuid.UUID], bool], Awaitable[list[list[uuid.UUID]]]],
    publish_event_fn: Callable[..., Awaitable[Any]] | None = None,
) -> dict[str, Any]:
    """Encola propuesta Maker-Checker de actualización PoE-aware ordenada por etapas DAG."""
    rids, channel, target_version, poe_aware, auto_firmware, threshold = parse_poe_upgrade_args(args)
    await verify_mcp_routers_access(db, tenant_id, user_id, claims, rids)
    ordered_stages = await resolve_upgrade_stages_fn(tenant_id, rids, poe_aware)
    poe_stages_str = [[str(r) for r in s] for s in ordered_stages] if poe_aware else None
    return await create_mcp_approval_request(
        db=db,
        tenant_id=tenant_id,
        user_id=user_id,
        router_id=rids[0],
        action_type=CriticalActionTypeEnum.BULK_MULTI_ROUTER_EXECUTION,
        summary=f"MCP AI PoE-Aware Upgrade ({channel}): {len(rids)} routers",
        justification=str(args.get("justification") or "MCP AI PoE-Aware Firmware & OS Upgrade Proposal"),
        ros_rest_method="POST",
        ros_rest_path="/system/package/update/install",
        request_payload={
            "mcp_tool": "rosgrid_execute_poe_aware_upgrade",
            "router_ids": [str(x) for x in rids],
            "channel": channel,
            "target_version": target_version,
            "auto_upgrade_firmware": auto_firmware,
            "poe_aware": poe_aware,
            "safety_stop_threshold_percent": threshold,
            "poe_stages": poe_stages_str,
        },
        extra_fields={
            "target_routers_count": len(rids),
            "channel": channel,
            "target_version": target_version,
            "poe_stages": poe_stages_str,
        },
        publish_event_fn=publish_event_fn,
    )
