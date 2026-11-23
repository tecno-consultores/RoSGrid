# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import json
import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import get_client_ip, get_current_user_claims, require_action, require_roles
from src.core.audit import write_audit_log
from src.db.session import get_db_session, set_tenant_context
from src.models.core import SystemRoleEnum, User
from src.redis_layer.client import get_redis_client
from src.redis_layer.sessions import (
    kill_all_user_sessions,
    kill_session,
    purge_expired_active_sessions,
    validate_and_touch_session_activity,
)
from src.schemas.sessions import (
    ActiveSessionItem,
    ActiveSessionsListResponse,
    TerminateSessionRequest,
    WallboardHeartbeatRequest,
)

router = APIRouter(prefix="/sessions", tags=["Sessions"])


@router.get(
    "/active",
    response_model=ActiveSessionsListResponse,
    dependencies=[Depends(require_action("VIEW_ACTIVE_SESSIONS_KILLSWITCH", allow_read_only=True))],
)
async def list_active_sessions(
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.AUDITOR,
        )
    ),
) -> ActiveSessionsListResponse:
    tenant_id = claims["tid"]
    redis = get_redis_client()
    await purge_expired_active_sessions(tenant_id)
    session_ids = await redis.zrange(f"rg:{tenant_id}:active_sessions", 0, -1)

    items: list[ActiveSessionItem] = []
    for sid in session_ids:
        sid_str = sid.decode("utf-8") if isinstance(sid, bytes) else str(sid)
        sess_data = await redis.hgetall(f"rg:{tenant_id}:sess:{sid_str}")
        if not sess_data:
            await redis.zrem(f"rg:{tenant_id}:active_sessions", sid_str)
            continue
        if sess_data:
            is_sa = str(sess_data.get("is_service_account", "")).lower() in ("true", "1")
            raw_cidrs = sess_data.get("allowed_cidr_list")
            parsed_cidrs: list[str] = []
            if raw_cidrs:
                try:
                    loaded = json.loads(str(raw_cidrs))
                    if isinstance(loaded, list):
                        parsed_cidrs = [str(c) for c in loaded]
                except Exception:
                    parsed_cidrs = [c.strip() for c in str(raw_cidrs).split(",") if c.strip()]

            issued_by_val = sess_data.get("issued_by_username")
            items.append(
                ActiveSessionItem(
                    session_id=str(sess_data.get("session_id", sid_str)),
                    user_id=str(sess_data.get("user_id", "")),
                    username=str(sess_data.get("username", "")),
                    full_name=str(sess_data.get("full_name", "")),
                    role=str(sess_data.get("role", "")),
                    ip_address=str(sess_data.get("ip_address") or sess_data.get("ip") or ""),
                    user_agent=str(sess_data.get("user_agent", "")),
                    current_router_id=str(sess_data.get("current_router_id"))
                    if sess_data.get("current_router_id")
                    else None,
                    current_router_name=str(sess_data.get("current_router_name"))
                    if sess_data.get("current_router_name")
                    else None,
                    current_view_path=str(sess_data.get("current_view_path"))
                    if sess_data.get("current_view_path")
                    else None,
                    created_at=str(sess_data.get("created_at", "")),
                    last_activity_at=str(sess_data.get("last_activity_at", "")),
                    is_service_account=is_sa,
                    issued_by_username=str(issued_by_val) if issued_by_val else None,
                    allowed_cidr_list=parsed_cidrs,
                )
            )

    return ActiveSessionsListResponse(total_active_sessions=len(items), items=items)


@router.delete(
    "/{session_id}",
    dependencies=[Depends(require_action("VIEW_ACTIVE_SESSIONS_KILLSWITCH"))],
)
async def terminate_session(
    session_id: str,
    body: TerminateSessionRequest | None = None,
    request: Request = None,  # type: ignore[assignment]
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
        )
    ),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, str]:
    tenant_id = claims["tid"]
    is_sa = claims.get("rol") == SystemRoleEnum.SUPERADMIN_GLOBAL.value
    redis = get_redis_client()
    if redis is not None and hasattr(redis, "hgetall"):
        sess_meta = await redis.hgetall(f"rg:{tenant_id}:sess:{session_id}")
        if isinstance(sess_meta, dict):
            raw_role = sess_meta.get("role") or sess_meta.get(b"role")
            sess_role = raw_role.decode("utf-8") if isinstance(raw_role, bytes) else str(raw_role or "")
            if sess_role == SystemRoleEnum.SUPERADMIN_GLOBAL.value and not is_sa:
                raise HTTPException(
                    status_code=403,
                    detail="Solo un SUPERADMIN_GLOBAL puede revocar sesiones de un Superadministrador.",
                )

    reason = body.reason if body else "Revocación manual por el Administrador"
    success = await kill_session(tenant_id, session_id, killed_by=claims["sub"], reason=reason)
    if not success:
        raise HTTPException(status_code=404, detail="Sesión no encontrada o ya finalizada")
    if db is not None and hasattr(db, "add"):
        if hasattr(db, "execute"):
            await set_tenant_context(db, uuid.UUID(str(tenant_id)), is_superadmin=is_sa)
        actor_username = str(claims.get("preferred_username") or claims.get("username") or "admin")
        await write_audit_log(
            session=db,
            tenant_id=uuid.UUID(str(tenant_id)),
            actor_user_id=uuid.UUID(str(claims["sub"])),
            actor_username=actor_username,
            actor_role=str(claims.get("rol") or ""),
            actor_ip=get_client_ip(request),
            event_category="SECURITY",
            event_action="SESSION_TERMINATED",
            after_state={"terminated_session_id": session_id, "reason": reason},
            status_code=200,
        )
        await db.commit()
    return {"status": "terminated", "session_id": session_id}


@router.delete(
    "/user/{user_id}/all",
    dependencies=[Depends(require_action("VIEW_ACTIVE_SESSIONS_KILLSWITCH"))],
)
async def terminate_all_user_sessions(
    user_id: uuid.UUID,
    request: Request = None,  # type: ignore[assignment]
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
        )
    ),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    tenant_id = claims["tid"]
    is_sa = claims.get("rol") == SystemRoleEnum.SUPERADMIN_GLOBAL.value
    if db is not None and hasattr(db, "execute"):
        await set_tenant_context(db, uuid.UUID(str(tenant_id)), is_superadmin=is_sa)
        target_user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if isinstance(target_user, User) and target_user.role == SystemRoleEnum.SUPERADMIN_GLOBAL and not is_sa:
            raise HTTPException(
                status_code=403,
                detail="Solo un SUPERADMIN_GLOBAL puede revocar las sesiones de un Superadministrador.",
            )

    count = await kill_all_user_sessions(
        tenant_id, str(user_id), killed_by=claims["sub"], reason="Revocación global de sesiones"
    )
    if db is not None and hasattr(db, "add"):
        actor_username = str(claims.get("preferred_username") or claims.get("username") or "admin")
        await write_audit_log(
            session=db,
            tenant_id=uuid.UUID(str(tenant_id)),
            actor_user_id=uuid.UUID(str(claims["sub"])),
            actor_username=actor_username,
            actor_role=str(claims.get("rol") or ""),
            actor_ip=get_client_ip(request),
            event_category="SECURITY",
            event_action="USER_ALL_SESSIONS_TERMINATED",
            after_state={"target_user_id": str(user_id), "revoked_count": count},
            status_code=200,
        )
        await db.commit()
    return {"status": "terminated_all", "revoked_count": count}


@router.post("/heartbeat")
async def wallboard_session_heartbeat(
    payload: WallboardHeartbeatRequest = Body(default_factory=WallboardHeartbeatRequest),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> dict[str, str]:
    """Heartbeat explícito para sesiones de monitoreo continuo NOC_MONITOR en /noc-wallboard."""
    role = str(claims.get("rol") or "")
    view_path = payload.current_view_path.strip()
    if role != SystemRoleEnum.NOC_MONITOR.value or view_path != "/noc-wallboard":
        raise HTTPException(
            status_code=403,
            detail="El heartbeat continuo está reservado exclusivamente para NOC_MONITOR en /noc-wallboard.",
        )
    ok, err = await validate_and_touch_session_activity(
        str(claims["tid"]),
        str(claims["sid"]),
        role,
        current_view_path="/noc-wallboard",
    )
    if not ok:
        raise HTTPException(status_code=401, detail=err or "Sesión expirada")
    return {"status": "alive", "session_id": str(claims["sid"])}
