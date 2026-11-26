# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints de Ventanas de Mantenimiento Programadas (Silenciamiento de Alertas y Auto-Purga)."""

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import (
    commit_or_handle_integrity,
    flush_or_handle_integrity,
    get_current_user_claims,
    require_action,
    require_roles,
)
from src.core.audit import write_audit_log
from src.db.session import get_tenant_db_session
from src.models.core import SystemRoleEnum
from src.models.inventory import MaintenanceWindow, Router
from src.schemas.inventory import (
    CreateMaintenanceWindowRequest,
    MaintenanceWindowResponse,
)
from src.services.maintenance import (
    delete_and_audit_expired_window as _svc_delete_and_audit_expired_window,
)
from src.services.maintenance import (
    is_window_expired as _is_window_expired,
)
from src.services.maintenance import (
    purge_expired_maintenance_windows as _svc_purge_expired_maintenance_windows,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/maintenance", tags=["Maintenance"])


async def _delete_and_audit_expired_window(session: Any, window: Any, now_utc: datetime) -> None:
    """Elimina una ventana vencida delegando en el servicio de dominio con el audit_writer local."""
    await _svc_delete_and_audit_expired_window(session, window, now_utc, audit_writer=write_audit_log)


async def purge_expired_maintenance_windows(
    session: Any,
    tenant_id: uuid.UUID | None = None,
    commit: bool = False,
) -> int:
    """Busca y elimina todas las ventanas de mantenimiento cuya hora de finalización haya pasado."""
    return await _svc_purge_expired_maintenance_windows(
        session,
        tenant_id=tenant_id,
        commit=commit,
        audit_writer=write_audit_log,
    )


def _apply_window_filters(
    query: Any,
    router_id: uuid.UUID | None = None,
    is_active: bool | None = None,
    is_cancelled: bool | None = None,
) -> Any:
    if router_id is not None:
        query = query.where(MaintenanceWindow.router_id == router_id)
    if is_cancelled is not None:
        query = query.where(MaintenanceWindow.is_cancelled == is_cancelled)
    if is_active is not None:
        now_utc = datetime.now(UTC)
        if is_active:
            query = query.where(
                MaintenanceWindow.starts_at <= now_utc,
                MaintenanceWindow.ends_at >= now_utc,
                MaintenanceWindow.is_cancelled.is_(False),
            )
        else:
            query = query.where((MaintenanceWindow.ends_at < now_utc) | (MaintenanceWindow.is_cancelled.is_(True)))
    return query


@router.get("", response_model=list[MaintenanceWindowResponse])
@router.get("/windows", response_model=list[MaintenanceWindowResponse])
async def list_maintenance_windows(
    router_id: uuid.UUID | None = None,
    is_active: bool | None = None,
    is_cancelled: bool | None = None,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> list[MaintenanceWindowResponse]:
    """Lista las ventanas de mantenimiento programadas del Tenant."""
    tenant_id = uuid.UUID(claims["tid"])
    query = select(MaintenanceWindow).where(MaintenanceWindow.tenant_id == tenant_id)
    query = _apply_window_filters(query, router_id, is_active, is_cancelled)
    query = query.order_by(MaintenanceWindow.starts_at.desc())

    result = await db.execute(query)
    windows = list(result.scalars().all())
    now_utc = datetime.now(UTC)
    active_windows: list[Any] = []
    purged_any = False
    for w in windows:
        if _is_window_expired(w, now_utc):
            await _delete_and_audit_expired_window(db, w, now_utc)
            purged_any = True
        else:
            active_windows.append(w)
    if purged_any:
        await db.commit()
    return [MaintenanceWindowResponse.model_validate(w) for w in active_windows]


@router.post(
    "",
    response_model=MaintenanceWindowResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("SCHEDULE_MAINTENANCE"))],
)
@router.post(
    "/windows",
    response_model=MaintenanceWindowResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("SCHEDULE_MAINTENANCE"))],
)
async def create_maintenance_window(
    payload: CreateMaintenanceWindowRequest,
    request: Request,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.INVENTORY_MANAGER,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> MaintenanceWindowResponse:
    """Programa una nueva ventana de mantenimiento para uno o varios routers o grupo por etiqueta."""
    if payload.ends_at <= payload.starts_at:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La fecha de finalización debe ser posterior a la fecha de inicio",
        )

    target_router_ids: list[uuid.UUID] = []
    if payload.router_ids:
        target_router_ids.extend(payload.router_ids)
    elif payload.router_id:
        target_router_ids.append(payload.router_id)

    if not target_router_ids and not payload.target_tag:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Debe especificar al menos un router_id, una lista de routers o un target_tag",
        )

    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    ip_addr = request.client.host if request.client else "127.0.0.1"
    ua = request.headers.get("User-Agent")

    if target_router_ids:
        unique_router_ids = list(dict.fromkeys(target_router_ids))
        found_router_ids = set(
            (await db.execute(select(Router.id).where(Router.id.in_(unique_router_ids), Router.tenant_id == tenant_id)))
            .scalars()
            .all()
        )
        if len(found_router_ids) != len(unique_router_ids):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Uno o más routers no fueron encontrados en el tenant",
            )

        created_windows: list[MaintenanceWindow] = []
        for r_id in unique_router_ids:
            window = MaintenanceWindow(
                tenant_id=tenant_id,
                title=payload.title.strip(),
                reason=payload.reason.strip(),
                router_id=r_id,
                target_tag=payload.target_tag.strip().lower() if payload.target_tag else None,
                starts_at=payload.starts_at,
                ends_at=payload.ends_at,
                suppress_alerts=payload.suppress_alerts,
                created_by=user_id,
            )
            db.add(window)
            created_windows.append(window)
        await flush_or_handle_integrity(db, fk_detail="Referencia de router inválida en ventana de mantenimiento")

        for w in created_windows:
            await write_audit_log(
                session=db,
                tenant_id=tenant_id,
                actor_user_id=user_id,
                actor_username=str(claims.get("preferred_username") or claims.get("username") or "operator"),
                actor_role=claims.get("rol", SystemRoleEnum.TENANT_ADMIN),
                actor_ip=ip_addr,
                actor_user_agent=ua,
                event_category="OPERATIONS",
                event_action="MAINTENANCE_WINDOW_CREATED",
                router_id=w.router_id,
                after_state={
                    "title": w.title,
                    "starts_at": w.starts_at.isoformat() if w.starts_at else None,
                    "ends_at": w.ends_at.isoformat() if w.ends_at else None,
                },
            )
        await commit_or_handle_integrity(db, fk_detail="Referencia de router inválida en ventana de mantenimiento")
        await db.refresh(created_windows[0])
        return MaintenanceWindowResponse.model_validate(created_windows[0])

    # Caso por etiqueta (target_tag) sin router individual específico
    window = MaintenanceWindow(
        tenant_id=tenant_id,
        title=payload.title.strip(),
        reason=payload.reason.strip(),
        router_id=None,
        target_tag=payload.target_tag.strip().lower() if payload.target_tag else None,
        starts_at=payload.starts_at,
        ends_at=payload.ends_at,
        suppress_alerts=payload.suppress_alerts,
        created_by=user_id,
    )
    db.add(window)
    await db.flush()

    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=user_id,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "operator"),
        actor_role=claims.get("rol", SystemRoleEnum.TENANT_ADMIN),
        actor_ip=ip_addr,
        actor_user_agent=ua,
        event_category="OPERATIONS",
        event_action="MAINTENANCE_WINDOW_CREATED",
        router_id=window.router_id,
        after_state={
            "title": window.title,
            "starts_at": window.starts_at.isoformat() if window.starts_at else None,
            "ends_at": window.ends_at.isoformat() if window.ends_at else None,
        },
    )
    await db.commit()
    await db.refresh(window)
    return MaintenanceWindowResponse.model_validate(window)


@router.post(
    "/windows/{window_id}/cancel",
    response_model=MaintenanceWindowResponse,
    dependencies=[Depends(require_action("SCHEDULE_MAINTENANCE"))],
)
@router.delete(
    "/windows/{window_id}",
    response_model=MaintenanceWindowResponse,
    dependencies=[Depends(require_action("SCHEDULE_MAINTENANCE"))],
)
@router.delete(
    "/{window_id}",
    response_model=MaintenanceWindowResponse,
    dependencies=[Depends(require_action("SCHEDULE_MAINTENANCE"))],
)
async def cancel_maintenance_window(
    window_id: uuid.UUID,
    request: Request,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> MaintenanceWindowResponse:
    """Cancela de forma anticipada una ventana de mantenimiento y reactiva alertas."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])

    window = await db.get(MaintenanceWindow, window_id)
    if not window or window.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="Ventana de mantenimiento no encontrada")

    window.is_cancelled = True

    ip_addr = request.client.host if request.client else "127.0.0.1"
    ua = request.headers.get("User-Agent")
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=user_id,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "operator"),
        actor_role=claims.get("rol", SystemRoleEnum.TENANT_ADMIN),
        actor_ip=ip_addr,
        actor_user_agent=ua,
        event_category="OPERATIONS",
        event_action="MAINTENANCE_WINDOW_CANCELLED",
        router_id=window.router_id,
        after_state={"window_id": str(window.id), "is_cancelled": True},
    )
    await db.commit()
    await db.refresh(window)
    return MaintenanceWindowResponse.model_validate(window)
