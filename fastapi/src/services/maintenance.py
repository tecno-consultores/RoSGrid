# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Servicio de purga automática y evaluación de ventanas de mantenimiento programadas."""

import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from src.core.audit import write_audit_log
from src.models.core import SystemRoleEnum
from src.models.inventory import MaintenanceWindow

logger = logging.getLogger(__name__)


def is_window_expired(window: Any, now_utc: datetime) -> bool:
    """Verifica de forma segura si un registro de ventana de mantenimiento ha superado su ends_at."""
    ends_at = getattr(window, "ends_at", None)
    if not isinstance(ends_at, datetime) or not hasattr(window, "starts_at") or not hasattr(window, "title"):
        return False
    if ends_at.tzinfo is None:
        ends_at = ends_at.replace(tzinfo=UTC)
    return ends_at <= now_utc


async def delete_and_audit_expired_window(
    session: Any,
    window: Any,
    now_utc: datetime,
    *,
    audit_writer: Callable[..., Awaitable[Any]] | None = None,
) -> None:
    """Elimina una ventana de mantenimiento vencida y deja constancia WORM en el AuditLog y en el log del sistema."""
    logger.info(
        "Eliminando automáticamente ventana de mantenimiento expirada id=%s title='%s' (ends_at=%s)",
        window.id,
        window.title,
        window.ends_at,
    )
    starts_at = getattr(window, "starts_at", None)
    ends_at = getattr(window, "ends_at", None)
    writer = audit_writer or write_audit_log
    await writer(
        session=session,
        tenant_id=window.tenant_id,
        actor_user_id=getattr(window, "created_by", None),
        actor_username="system:maintenance-auto-purger",
        actor_role=SystemRoleEnum.SUPERADMIN_GLOBAL.value,
        actor_ip="127.0.0.1",
        actor_user_agent="RoSGrid-Maintenance-Auto-Purger/1.0",
        event_category="OPERATIONS",
        event_action="MAINTENANCE_WINDOW_EXPIRED_AUTO_DELETED",
        router_id=getattr(window, "router_id", None),
        before_state={
            "window_id": str(window.id),
            "title": window.title,
            "reason": getattr(window, "reason", ""),
            "target_tag": getattr(window, "target_tag", None),
            "starts_at": starts_at.isoformat() if isinstance(starts_at, datetime) else None,
            "ends_at": ends_at.isoformat() if isinstance(ends_at, datetime) else None,
        },
        after_state={
            "window_id": str(window.id),
            "status": "EXPIRED_AND_DELETED",
            "deleted_at": now_utc.isoformat(),
        },
    )
    await session.delete(window)


async def purge_expired_maintenance_windows(
    session: Any,
    tenant_id: uuid.UUID | None = None,
    commit: bool = False,
    *,
    audit_writer: Callable[..., Awaitable[Any]] | None = None,
) -> int:
    """Busca y elimina todas las ventanas de mantenimiento cuya hora de finalización haya pasado."""
    now_utc = datetime.now(UTC)
    stmt = select(MaintenanceWindow).where(MaintenanceWindow.ends_at <= now_utc)
    if tenant_id is not None:
        stmt = stmt.where(MaintenanceWindow.tenant_id == tenant_id)
    result = await session.execute(stmt)
    candidates = result.scalars().all()
    expired = [w for w in candidates if is_window_expired(w, now_utc)]
    for w in expired:
        await delete_and_audit_expired_window(session, w, now_utc, audit_writer=audit_writer)
    if expired and commit:
        await session.commit()
    return len(expired)
