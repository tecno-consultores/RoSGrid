# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Herramientas MCP de descubrimiento (Fase 1: #24-#27) para cerrar cadenas rotas."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import String, cast, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.models.core import UserRouterPermission
from src.models.inventory import MaintenanceWindow, Router
from src.models.ipam import (
    BandwidthProfile,
    CustomerServiceStatusEnum,
    IPAMAddress,
    OpticalBox,
    SubscriberDevice,
)
from src.models.operations import (
    ApprovalRequest,
    ApprovalStatusEnum,
    AuditLog,
    RouterBackup,
)
from src.services.mcp_tools.helpers import (
    serialize_approval_summary,
    serialize_audit_log_summary,
    serialize_backup_summary,
    serialize_bandwidth_profile,
    serialize_maintenance_window,
    serialize_subscriber_summary,
    should_filter_user_routers,
)
from src.services.mcp_tools.readonly_query import clamp_readonly_limit
from src.services.mcp_tools.security import (
    verify_mcp_router_permission,
    verify_tenant_resource_ownership,
)

_EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def _escape_ilike(raw: str) -> str:
    """Escapa comodines SQL LIKE/ILIKE para búsquedas seguras."""
    return raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _allowed_routers_subquery(tenant_id: uuid.UUID, user_id: uuid.UUID) -> Any:
    return select(UserRouterPermission.router_id).where(
        UserRouterPermission.tenant_id == tenant_id,
        UserRouterPermission.user_id == user_id,
        UserRouterPermission.can_read.is_(True),
    )


def _parse_service_status(raw_status: Any) -> CustomerServiceStatusEnum | None:
    if not raw_status:
        return None
    norm = str(raw_status).strip().upper()
    try:
        return CustomerServiceStatusEnum(norm)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"status de abonado inválido: {raw_status}",
        ) from exc


def _parse_approval_status(raw_status: Any) -> ApprovalStatusEnum | None:
    if not raw_status:
        return None
    norm = str(raw_status).strip().upper()
    try:
        return ApprovalStatusEnum(norm)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"status de aprobación inválido: {raw_status}",
        ) from exc


async def handle_search_subscribers(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
) -> dict[str, Any]:
    """Tool #24: Busca abonados del tenant resolviendo subscriber_device_id, IP, NAP y perfil QoS."""
    limit = clamp_readonly_limit(args.get("limit"), default=20, maximum=50)
    stmt = (
        select(SubscriberDevice)
        .options(
            selectinload(SubscriberDevice.ipv4_address),
            selectinload(SubscriberDevice.bandwidth_profile),
            selectinload(SubscriberDevice.optical_box_rel),
        )
        .where(SubscriberDevice.tenant_id == tenant_id)
    )
    if should_filter_user_routers(claims):
        stmt = stmt.where(SubscriberDevice.router_id.in_(_allowed_routers_subquery(tenant_id, user_id)))

    router_id_str = args.get("router_id")
    if router_id_str:
        rid = uuid.UUID(str(router_id_str))
        await verify_tenant_resource_ownership(db, Router, rid, tenant_id, "Router")
        await verify_mcp_router_permission(db, tenant_id, user_id, claims, rid)
        stmt = stmt.where(SubscriberDevice.router_id == rid)

    svc_status = _parse_service_status(args.get("status"))
    if svc_status is not None:
        stmt = stmt.where(SubscriberDevice.status == svc_status)

    reach = str(args.get("reachability_status") or "").strip().upper()
    if reach:
        stmt = stmt.where(SubscriberDevice.last_reachability_status == reach)

    box_filter = str(args.get("optical_box") or "").strip()
    query_str = str(args.get("query") or "").strip()
    if box_filter or query_str:
        stmt = stmt.outerjoin(OpticalBox, SubscriberDevice.optical_box_id == OpticalBox.id)
    if box_filter:
        pat_box = f"%{_escape_ilike(box_filter)}%"
        stmt = stmt.where(
            or_(
                SubscriberDevice.optical_box.ilike(pat_box, escape="\\"),
                OpticalBox.box_code.ilike(pat_box, escape="\\"),
            )
        )

    if query_str:
        pat = f"%{_escape_ilike(query_str)}%"
        stmt = stmt.outerjoin(IPAMAddress, SubscriberDevice.ipv4_address_id == IPAMAddress.id).where(
            or_(
                SubscriberDevice.endpoint_identifier.ilike(pat, escape="\\"),
                SubscriberDevice.device_serial.ilike(pat, escape="\\"),
                SubscriberDevice.onu_mac_address.ilike(pat, escape="\\"),
                SubscriberDevice.cpe_wifi_mac_address.ilike(pat, escape="\\"),
                SubscriberDevice.pon_port.ilike(pat, escape="\\"),
                SubscriberDevice.optical_box.ilike(pat, escape="\\"),
                OpticalBox.box_code.ilike(pat, escape="\\"),
                cast(IPAMAddress.address, String).ilike(pat, escape="\\"),
            )
        )

    rows = list((await db.execute(stmt.order_by(SubscriberDevice.updated_at.desc()).limit(limit))).scalars().all())
    return {
        "total": len(rows),
        "limit": limit,
        "subscribers": [serialize_subscriber_summary(s) for s in rows],
    }


async def handle_list_bandwidth_profiles(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
) -> dict[str, Any]:
    """Tool #25: Lista los perfiles de ancho de banda disponibles en el tenant actual."""
    limit = clamp_readonly_limit(args.get("limit"), default=50, maximum=100)
    stmt = select(BandwidthProfile).where(BandwidthProfile.tenant_id == tenant_id)
    query_str = str(args.get("query") or "").strip()
    if query_str:
        pat = f"%{_escape_ilike(query_str)}%"
        stmt = stmt.where(BandwidthProfile.name.ilike(pat, escape="\\"))
    stmt = stmt.order_by(BandwidthProfile.rate_down_kbps.asc()).limit(limit)
    profiles = list((await db.execute(stmt)).scalars().all())
    return {
        "total": len(profiles),
        "profiles": [serialize_bandwidth_profile(p) for p in profiles],
    }


async def handle_list_router_backups(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
) -> dict[str, Any]:
    """Tool #26: Lista respaldos válidos (.rsc no vacíos) de un router para alimentar Diff Git."""
    router_id = uuid.UUID(str(args["router_id"]))
    limit = clamp_readonly_limit(args.get("limit"), default=20, maximum=50)
    await verify_tenant_resource_ownership(db, Router, router_id, tenant_id, "Router")
    await verify_mcp_router_permission(db, tenant_id, user_id, claims, router_id)
    stmt = (
        select(RouterBackup)
        .where(
            RouterBackup.tenant_id == tenant_id,
            RouterBackup.router_id == router_id,
            RouterBackup.rsc_size_bytes > 2,
            RouterBackup.rsc_sha256_hash != _EMPTY_SHA256,
        )
        .order_by(RouterBackup.created_at.desc())
        .limit(limit)
    )
    backups = list((await db.execute(stmt)).scalars().all())
    return {
        "router_id": str(router_id),
        "total": len(backups),
        "backups": [serialize_backup_summary(b) for b in backups],
    }


async def _query_approvals_context(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    *,
    approval_id: uuid.UUID | None,
    router_id: uuid.UUID | None,
    approval_status: ApprovalStatusEnum | None,
    limit: int,
) -> list[dict[str, Any]]:
    stmt = select(ApprovalRequest).where(ApprovalRequest.tenant_id == tenant_id)
    if approval_id is not None:
        stmt = stmt.where(ApprovalRequest.id == approval_id)
    if router_id is not None:
        stmt = stmt.where(ApprovalRequest.router_id == router_id)
    if approval_status is not None:
        stmt = stmt.where(ApprovalRequest.status == approval_status)
    if should_filter_user_routers(claims):
        allowed_sub = _allowed_routers_subquery(tenant_id, user_id)
        stmt = stmt.where(or_(ApprovalRequest.router_id.in_(allowed_sub), ApprovalRequest.requested_by == user_id))
    rows = list((await db.execute(stmt.order_by(ApprovalRequest.created_at.desc()).limit(limit))).scalars().all())
    return [serialize_approval_summary(r) for r in rows]


async def _query_maintenance_context(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    *,
    router_id: uuid.UUID | None,
) -> list[dict[str, Any]]:
    now = datetime.now(UTC)
    horizon = now + timedelta(hours=24)
    stmt = select(MaintenanceWindow).where(
        MaintenanceWindow.tenant_id == tenant_id,
        MaintenanceWindow.is_cancelled.is_(False),
        MaintenanceWindow.ends_at >= now,
        MaintenanceWindow.starts_at <= horizon,
    )
    if router_id is not None:
        stmt = stmt.where(or_(MaintenanceWindow.router_id.is_(None), MaintenanceWindow.router_id == router_id))
    if should_filter_user_routers(claims):
        allowed_sub = _allowed_routers_subquery(tenant_id, user_id)
        stmt = stmt.where(or_(MaintenanceWindow.router_id.is_(None), MaintenanceWindow.router_id.in_(allowed_sub)))
    rows = list((await db.execute(stmt.order_by(MaintenanceWindow.starts_at.asc()).limit(25))).scalars().all())
    return [serialize_maintenance_window(w) for w in rows]


async def _query_audit_context(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    *,
    router_id: uuid.UUID | None,
    since_hours: int,
    limit: int,
) -> list[dict[str, Any]]:
    cutoff = datetime.now(UTC) - timedelta(hours=since_hours)
    stmt = select(AuditLog).where(
        AuditLog.tenant_id == tenant_id,
        AuditLog.created_at >= cutoff,
    )
    if router_id is not None:
        stmt = stmt.where(AuditLog.router_id == router_id)
    if should_filter_user_routers(claims):
        allowed_sub = _allowed_routers_subquery(tenant_id, user_id)
        stmt = stmt.where(or_(AuditLog.router_id.in_(allowed_sub), AuditLog.actor_user_id == user_id))
    rows = list((await db.execute(stmt.order_by(AuditLog.created_at.desc()).limit(limit))).scalars().all())
    return [serialize_audit_log_summary(a) for a in rows]


async def handle_get_operational_context(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
) -> dict[str, Any]:
    """Tool #27: Consolida aprobaciones Maker-Checker, ventanas de mantenimiento y auditoría WORM."""
    limit = clamp_readonly_limit(args.get("limit"), default=15, maximum=30)
    since_hours = clamp_readonly_limit(args.get("since_hours"), default=24, maximum=168, field_name="since_hours")

    router_id: uuid.UUID | None = None
    if args.get("router_id"):
        router_id = uuid.UUID(str(args["router_id"]))
        await verify_tenant_resource_ownership(db, Router, router_id, tenant_id, "Router")
        await verify_mcp_router_permission(db, tenant_id, user_id, claims, router_id)

    approval_id = uuid.UUID(str(args["approval_request_id"])) if args.get("approval_request_id") else None
    approval_status = _parse_approval_status(args.get("status"))

    approvals = await _query_approvals_context(
        db,
        tenant_id,
        user_id,
        claims,
        approval_id=approval_id,
        router_id=router_id,
        approval_status=approval_status,
        limit=limit,
    )
    maintenance = await _query_maintenance_context(db, tenant_id, user_id, claims, router_id=router_id)
    audits = await _query_audit_context(
        db,
        tenant_id,
        user_id,
        claims,
        router_id=router_id,
        since_hours=since_hours,
        limit=limit,
    )
    return {
        "router_id": str(router_id) if router_id else None,
        "since_hours": since_hours,
        "approvals_count": len(approvals),
        "approvals": approvals,
        "maintenance_windows_count": len(maintenance),
        "active_maintenance_count": sum(1 for w in maintenance if w["is_active_now"]),
        "maintenance_windows": maintenance,
        "recent_audit_events_count": len(audits),
        "recent_audit_events": audits,
    }
