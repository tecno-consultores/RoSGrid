# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import json
import logging
import secrets
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import (
    _load_role_and_user_overrides,
    commit_or_handle_integrity,
    flush_or_handle_integrity,
    get_client_ip,
    get_current_user_claims,
    require_action,
    require_roles,
    resolve_claim_actor,
)
from src.api.v1.rbac import ACTIONS_METADATA, _get_tenant_role_overrides
from src.core.audit import write_audit_log
from src.core.config import settings
from src.core.crypto import (
    decrypt_aes_gcm,
    encrypt_aes_gcm,
    hash_password_async,
    validate_stig_password_complexity,
    verify_password_async,
)
from src.db.session import get_db_session, set_tenant_context
from src.models.core import SystemRoleEnum, SystemRuntimeSetting, Tenant, User, UserRouterPermission
from src.rbac.checker import evaluate_role_permission
from src.rbac.policy_matrix import DENY, POLICY_MATRIX
from src.redis_layer.client import get_redis_client
from src.redis_layer.sessions import kill_all_user_sessions
from src.schemas.users import (
    AssignUserRoutersRequest,
    AssignUserTenantRequest,
    ChangePasswordRequest,
    CreateUserRequest,
    GenerateMcpTokenRequest,
    McpTokenResponse,
    UpdateUserFeatureFlagsRequest,
    UserResponse,
    _parse_and_validate_cidr_list,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/users", tags=["Users"])


class Reset2FARequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    admin_totp_code: str | None = Field(default=None, min_length=6, max_length=10)
    current_password: str | None = Field(default=None, min_length=1, max_length=256)
    totp_code: str | None = Field(default=None, min_length=6, max_length=10)


class ToggleRegistrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


class ApproveUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: SystemRoleEnum
    has_all_routers_access: bool = False
    allowed_cidr_list: list[str] = []

    @field_validator("allowed_cidr_list", mode="before")
    @classmethod
    def _validate_cidrs(cls, v: Any) -> list[str]:
        return _parse_and_validate_cidr_list(v)


def _actor_username_from_claims(claims: dict[str, Any], fallback: str = "admin") -> str:
    return resolve_claim_actor(claims, fallback)


async def _resolve_tenant_for_quota(db: AsyncSession, tenant_id: uuid.UUID, tenant_obj: Tenant | None) -> Tenant | None:
    if tenant_obj is not None:
        return tenant_obj
    cand = (await db.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    return cand if isinstance(cand, Tenant) else None


async def _count_active_tenant_users(db: AsyncSession, tenant_id: uuid.UUID) -> int | None:
    raw_users = getattr(db, "users", None)
    if isinstance(raw_users, list):
        return sum(
            1 for u in raw_users if getattr(u, "tenant_id", None) == tenant_id and bool(getattr(u, "is_active", True))
        )
    res_cnt = await db.execute(select(func.count(User.id)).where(User.tenant_id == tenant_id, User.is_active.is_(True)))
    raw_cnt = res_cnt.scalar_one_or_none() if hasattr(res_cnt, "scalar_one_or_none") else None
    return raw_cnt if isinstance(raw_cnt, int) else None


async def _check_tenant_user_quota(db: AsyncSession, tenant_id: uuid.UUID, tenant_obj: Tenant | None = None) -> None:
    """Valida que el tenant no exceda su cuota máxima de usuarios activos."""
    tenant = await _resolve_tenant_for_quota(db, tenant_id, tenant_obj)
    max_quota = int(getattr(tenant, "max_users_quota", 0) or 0) if tenant is not None else 0
    if max_quota <= 0:
        return
    active_count = await _count_active_tenant_users(db, tenant_id)
    if active_count is not None and active_count >= max_quota:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Cuota máxima de usuarios alcanzada ({active_count}/{max_quota}).",
        )


@router.get(
    "",
    response_model=list[UserResponse],
    dependencies=[Depends(require_action("USER_MANAGEMENT", allow_read_only=True))],
)
async def list_users(
    role: SystemRoleEnum | None = None,
    is_active: bool | None = None,
    pending_only: bool = False,
    search: str | None = None,
    all_tenants: bool = False,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.AUDITOR,
        )
    ),
    db: AsyncSession = Depends(get_db_session),
) -> list[UserResponse]:
    tenant_id = uuid.UUID(claims["tid"])
    is_sa = claims["rol"] == SystemRoleEnum.SUPERADMIN_GLOBAL.value
    await set_tenant_context(db, tenant_id, is_superadmin=is_sa)

    stmt = select(User)
    if not (is_sa and all_tenants):
        stmt = stmt.where(User.tenant_id == tenant_id)
    if role is not None:
        stmt = stmt.where(User.role == role)
    if pending_only:
        stmt = stmt.where(User.is_active.is_(False))
    elif is_active is not None:
        stmt = stmt.where(User.is_active == is_active)
    if search:
        pattern = f"%{search}%"
        stmt = stmt.where(User.username.ilike(pattern) | User.email.ilike(pattern))

    users = list((await db.execute(stmt)).scalars().all())
    tenant_map: dict[uuid.UUID, tuple[str, str]] = {}
    try:
        t_ids = {u.tenant_id for u in users if getattr(u, "tenant_id", None)}
        if t_ids:
            t_rows = (await db.execute(select(Tenant).where(Tenant.id.in_(t_ids)))).scalars().all()
            tenant_map = {
                t.id: (t.slug, t.name)
                for t in t_rows
                if getattr(t, "id", None) and getattr(t, "slug", None) and getattr(t, "name", None)
            }
    except Exception as exc:
        logger.debug("No se pudo precargar mapa de tenants en listado de usuarios: %s", exc)
        tenant_map = {}

    items: list[UserResponse] = []
    for u in users:
        resp = UserResponse.model_validate(u)
        if u.tenant_id in tenant_map:
            resp.tenant_slug, resp.tenant_name = tenant_map[u.tenant_id]
        items.append(resp)
    return items


@router.post(
    "",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("USER_MANAGEMENT"))],
)
async def create_user(
    body: CreateUserRequest,
    request: Request = None,  # type: ignore[assignment]
    claims: dict[str, Any] = Depends(require_roles(SystemRoleEnum.SUPERADMIN_GLOBAL, SystemRoleEnum.TENANT_ADMIN)),
    db: AsyncSession = Depends(get_db_session),
) -> UserResponse:
    caller_tenant_id = uuid.UUID(claims["tid"])
    is_sa = claims["rol"] == SystemRoleEnum.SUPERADMIN_GLOBAL.value
    target_tenant_id = body.tenant_id if (is_sa and body.tenant_id) else caller_tenant_id
    if not is_sa and body.tenant_id and body.tenant_id != caller_tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo SUPERADMIN_GLOBAL puede crear usuarios en otra organización.",
        )
    await set_tenant_context(db, target_tenant_id, is_superadmin=is_sa)

    if not is_sa and body.role == SystemRoleEnum.SUPERADMIN_GLOBAL:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Un Administrador de Organización no puede asignar el rol SUPERADMIN_GLOBAL.",
        )

    target_tenant: Tenant | None = None
    if is_sa and body.tenant_id:
        t_res = await db.execute(select(Tenant).where(Tenant.id == target_tenant_id))
        target_tenant = t_res.scalar_one_or_none()
        if not target_tenant:
            raise HTTPException(status_code=404, detail="La organización destino especificada no existe")

    await _check_tenant_user_quota(db, target_tenant_id, target_tenant)

    # Comprobar unicidad
    stmt_check = select(User).where(
        User.tenant_id == target_tenant_id,
        (User.username == body.username) | (User.email == body.email),
    )
    existing = await db.execute(stmt_check)
    if existing.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ya existe un usuario con este username o email en la organización",
        )

    raw_pwd = str(body.temporary_password)
    is_valid_pwd, pwd_err = validate_stig_password_complexity(raw_pwd)
    if not is_valid_pwd:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=pwd_err or "Contraseña temporal no cumple complejidad STIG.",
        )
    new_pwd_hash = await hash_password_async(raw_pwd)
    new_user = User(
        tenant_id=target_tenant_id,
        username=body.username.strip(),
        email=body.email.strip().lower(),
        full_name=body.full_name.strip(),
        password_hash=new_pwd_hash,
        password_history_hashes=[new_pwd_hash],
        role=body.role,
        is_active=True,
        is_locked=False,
        failed_login_attempts=0,
        totp_enabled=False,
        has_all_routers_access=body.has_all_routers_access,
        allowed_cidr_list=body.allowed_cidr_list or [],
    )
    db.add(new_user)
    await db.flush()
    await write_audit_log(
        session=db,
        tenant_id=target_tenant_id,
        actor_user_id=uuid.UUID(str(claims["sub"])),
        actor_username=_actor_username_from_claims(claims),
        actor_role=str(claims.get("rol") or ""),
        actor_ip=get_client_ip(request),
        event_category="USER_MANAGEMENT",
        event_action="USER_CREATED",
        after_state={"user_id": str(new_user.id), "username": new_user.username, "role": new_user.role.value},
        status_code=201,
    )
    await db.commit()
    await db.refresh(new_user)
    resp = UserResponse.model_validate(new_user)
    if target_tenant:
        resp.tenant_slug = target_tenant.slug
        resp.tenant_name = target_tenant.name
    else:
        try:
            t_row = (await db.execute(select(Tenant).where(Tenant.id == target_tenant_id))).scalar_one_or_none()
            if t_row:
                resp.tenant_slug = t_row.slug
                resp.tenant_name = t_row.name
        except Exception as exc:
            logger.debug("No se pudo resolver metadata de tenant en respuesta de usuario: %s", exc)
    return resp


@router.get(
    "/{user_id}/router-permissions",
    dependencies=[Depends(require_action("USER_MANAGEMENT", allow_read_only=True))],
)
async def get_user_router_permissions(
    user_id: uuid.UUID,
    claims: dict[str, Any] = Depends(require_roles(SystemRoleEnum.SUPERADMIN_GLOBAL, SystemRoleEnum.TENANT_ADMIN)),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    tenant_id = uuid.UUID(claims["tid"])
    is_sa = claims["rol"] == SystemRoleEnum.SUPERADMIN_GLOBAL.value
    await set_tenant_context(db, tenant_id, is_superadmin=is_sa)

    stmt_user = select(User).where(User.id == user_id)
    if not is_sa:
        stmt_user = stmt_user.where(User.tenant_id == tenant_id)
    u_res = await db.execute(stmt_user)
    target_user = u_res.scalar_one_or_none()
    if not target_user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    target_tenant_id = target_user.tenant_id

    from sqlalchemy.orm import selectinload

    from src.models.inventory import Router

    stmt_routers = (
        select(Router)
        .options(selectinload(Router.tags))
        .where(Router.tenant_id == target_tenant_id)
        .order_by(Router.display_name.asc())
    )
    routers = (await db.execute(stmt_routers)).scalars().all()

    stmt_perms = select(UserRouterPermission).where(
        UserRouterPermission.tenant_id == target_tenant_id, UserRouterPermission.user_id == user_id
    )
    perms_map = {p.router_id: p for p in (await db.execute(stmt_perms)).scalars().all()}

    res_permissions = []
    for r in routers:
        p = perms_map.get(r.id)
        tag_str = r.tags[0].tag_name if r.tags and len(r.tags) > 0 else ""
        role_str = r.network_role.value if hasattr(r.network_role, "value") else str(r.network_role or "")
        res_permissions.append(
            {
                "router_id": str(r.id),
                "router_name": r.display_name,
                "network_role": role_str,
                "tag": tag_str,
                "can_read": p.can_read if p else False,
                "can_write_layer1": p.can_write_layer1 if p else False,
                "can_write_layer2": p.can_write_layer2 if p else False,
                "can_execute_l2_rpc": p.can_execute_l2_rpc if p else False,
                "can_bulk_edit_l2": p.can_bulk_edit_l2 if p else False,
                "can_export_l2_rsc": p.can_export_l2_rsc if p else True,
                "can_execute_diagnostics": p.can_execute_diagnostics if p else False,
                "can_trigger_backup": p.can_trigger_backup if p else False,
                "can_reboot": p.can_reboot if p else False,
                "bypass_maker_checker": p.bypass_maker_checker if p else False,
            }
        )

    return {
        "has_all_routers_access": target_user.has_all_routers_access,
        "permissions": res_permissions,
    }


@router.put(
    "/{user_id}/router-permissions",
    dependencies=[Depends(require_action("USER_MANAGEMENT"))],
)
async def assign_router_permissions(
    user_id: uuid.UUID,
    body: AssignUserRoutersRequest,
    request: Request = None,  # type: ignore[assignment]
    claims: dict[str, Any] = Depends(require_roles(SystemRoleEnum.SUPERADMIN_GLOBAL, SystemRoleEnum.TENANT_ADMIN)),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    tenant_id = uuid.UUID(claims["tid"])
    is_sa = claims["rol"] == SystemRoleEnum.SUPERADMIN_GLOBAL.value
    await set_tenant_context(db, tenant_id, is_superadmin=is_sa)

    stmt_user = select(User).where(User.id == user_id)
    if not is_sa:
        stmt_user = stmt_user.where(User.tenant_id == tenant_id)
    u_res = await db.execute(stmt_user)
    target_user = u_res.scalar_one_or_none()
    if not target_user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    if not is_sa and target_user.role == SystemRoleEnum.SUPERADMIN_GLOBAL:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Un Administrador de Organización no puede modificar permisos de un SUPERADMIN_GLOBAL.",
        )

    target_tenant_id = target_user.tenant_id
    target_user.has_all_routers_access = body.has_all_routers_access

    if body.router_assignments and isinstance(db, AsyncSession):
        from src.models.inventory import Router

        assigned_ids = [item.router_id for item in body.router_assignments]
        stmt_chk = select(Router.id).where(Router.id.in_(assigned_ids), Router.tenant_id == target_tenant_id)
        res_chk = await db.execute(stmt_chk)
        valid_ids = set(res_chk.scalars().all())
        invalid = [str(rid) for rid in assigned_ids if rid not in valid_ids]
        if invalid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Los siguientes routers no pertenecen a la empresa del usuario: {', '.join(invalid)}",
            )

    # Limpiar asignaciones previas y crear nuevas
    stmt_del = delete(UserRouterPermission).where(
        UserRouterPermission.tenant_id == target_tenant_id, UserRouterPermission.user_id == user_id
    )
    await db.execute(stmt_del)

    admin_uuid = uuid.UUID(claims["sub"])
    for item in body.router_assignments:
        perm = UserRouterPermission(
            tenant_id=target_tenant_id,
            user_id=user_id,
            router_id=item.router_id,
            can_read=item.can_read,
            can_write_layer1=item.can_write_layer1,
            can_write_layer2=item.can_write_layer2,
            can_execute_l2_rpc=item.can_execute_l2_rpc,
            can_bulk_edit_l2=item.can_bulk_edit_l2,
            can_export_l2_rsc=item.can_export_l2_rsc,
            can_execute_diagnostics=item.can_execute_diagnostics,
            can_trigger_backup=item.can_trigger_backup,
            can_reboot=item.can_reboot,
            bypass_maker_checker=item.bypass_maker_checker,
            assigned_by=admin_uuid,
        )
        db.add(perm)

    await flush_or_handle_integrity(
        db,
        conflict_detail="Permiso duplicado para un mismo router en la solicitud",
        fk_detail="Referencia de router inválida al asignar permisos",
    )
    await write_audit_log(
        session=db,
        tenant_id=target_tenant_id,
        actor_user_id=admin_uuid,
        actor_username=_actor_username_from_claims(claims),
        actor_role=str(claims.get("rol") or ""),
        actor_ip=get_client_ip(request),
        event_category="USER_MANAGEMENT",
        event_action="USER_ROUTER_PERMISSIONS_UPDATED",
        after_state={
            "target_user_id": str(user_id),
            "has_all_routers_access": body.has_all_routers_access,
            "assigned_count": len(body.router_assignments),
        },
        status_code=200,
    )
    await commit_or_handle_integrity(
        db,
        conflict_detail="Permiso duplicado para un mismo router en la solicitud",
        fk_detail="Referencia de router inválida al asignar permisos",
    )
    return {"status": "success", "assigned_count": len(body.router_assignments)}


async def _load_caller_for_admin_reset(db: AsyncSession, caller_id: uuid.UUID) -> User | None:
    """Obtiene el administrador invocante sin silenciar fallos de BD (fail-closed)."""
    if hasattr(db, "users") and isinstance(db.users, list):
        return next((x for x in db.users if getattr(x, "id", None) == caller_id), None)
    if hasattr(db, "get"):
        cand = await db.get(User, caller_id)
        if isinstance(cand, User):
            return cand
    if isinstance(db, AsyncSession):
        cand_caller = (await db.execute(select(User).where(User.id == caller_id))).scalar_one_or_none()
        return cand_caller if isinstance(cand_caller, User) else None
    return None


_USER_MGMT_CHECKER = require_action("USER_MANAGEMENT")


async def _verify_step_up_totp(db: AsyncSession, tenant_id: uuid.UUID, caller_id: uuid.UUID, code: str) -> None:
    from src.api.v1.vault import _verify_admin_totp

    try:
        await _verify_admin_totp(db, tenant_id, caller_id, code)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_401_UNAUTHORIZED:
            headers = dict(exc.headers or {})
            headers["X-Auth-Error-Code"] = "STEP_UP_2FA_INVALID"
            raise HTTPException(status_code=exc.status_code, detail=exc.detail, headers=headers) from exc
        raise


async def _require_reset_2fa_permission(
    user_id: uuid.UUID,
    request: Request,
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> dict[str, Any]:
    if str(user_id) == str(claims.get("sub")):
        return claims
    return await _USER_MGMT_CHECKER(request=request, claims=claims)


async def _revoke_superadmin_sessions_across_tenants(
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    primary_tenant_id: str,
    killed_by: str,
) -> None:
    tenant_ids: set[str] = set()
    if hasattr(db, "scalars"):
        try:
            await set_tenant_context(db, None, is_superadmin=True)
            rows = (await db.scalars(select(Tenant.id))).all()
            tenant_ids.update(str(t) for t in rows if t is not None)
        except Exception as exc:
            logger.debug("No se pudieron consultar tenants para revocación global: %s", exc)
    redis = get_redis_client()
    scan_iter = getattr(redis, "scan_iter", None)
    if callable(scan_iter):
        try:
            async for raw_key in scan_iter(f"rg:*:user_sessions:{user_id}"):
                key_str = raw_key.decode("utf-8") if isinstance(raw_key, bytes) else str(raw_key)
                parts = key_str.split(":")
                if len(parts) >= 4 and parts[1]:
                    tenant_ids.add(parts[1])
        except Exception as exc:
            logger.debug("No se pudo escanear sesiones KeyDB en revocación global: %s", exc)
    else:
        fake_sets = getattr(redis, "sets", None)
        if isinstance(fake_sets, dict):
            suffix = f":user_sessions:{user_id}"
            for key_str in list(fake_sets.keys()):
                if isinstance(key_str, str) and key_str.startswith("rg:") and key_str.endswith(suffix):
                    parts = key_str.split(":")
                    if len(parts) >= 4 and parts[1]:
                        tenant_ids.add(parts[1])
    for tid_str in tenant_ids:
        if tid_str != primary_tenant_id:
            await kill_all_user_sessions(tid_str, str(user_id), killed_by=killed_by, reason="Reinicio de 2FA")


async def _verify_self_2fa_reset(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    caller_id: uuid.UUID,
    target_user: User,
    body: Reset2FARequest | None,
) -> None:
    """Exige contraseña actual o código TOTP vigente para auto-reinicio de 2FA."""
    if not body or (not body.current_password and not body.totp_code):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Se requiere current_password o totp_code para reiniciar tu propio 2FA.",
        )
    if body.current_password:
        valid_pwd = bool(
            target_user.password_hash and await verify_password_async(body.current_password, target_user.password_hash)
        )
        if not valid_pwd:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Contraseña actual inválida",
                headers={"X-Auth-Error-Code": "STEP_UP_2FA_INVALID"},
            )
        return
    if body.totp_code:
        await _verify_step_up_totp(db, tenant_id, caller_id, body.totp_code)


@router.post(
    "/{user_id}/reset-2fa",
    dependencies=[Depends(_require_reset_2fa_permission)],
)
async def reset_user_2fa(
    user_id: uuid.UUID,
    body: Reset2FARequest | None = None,
    request: Request = None,  # type: ignore[assignment]
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
            SystemRoleEnum.FIELD_TECH,
            SystemRoleEnum.INVENTORY_MANAGER,
            SystemRoleEnum.AUDITOR,
            SystemRoleEnum.NOC_MONITOR,
            SystemRoleEnum.SERVICE_ACCOUNT,
        )
    ),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, str]:
    caller_id = uuid.UUID(claims["sub"])
    caller_role = claims["rol"]
    tenant_id = uuid.UUID(claims["tid"])
    is_sa = caller_role == SystemRoleEnum.SUPERADMIN_GLOBAL.value
    is_admin = caller_role in (SystemRoleEnum.SUPERADMIN_GLOBAL.value, SystemRoleEnum.TENANT_ADMIN.value)

    if not is_admin and caller_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permisos para reiniciar el 2FA de otro usuario.",
        )

    await set_tenant_context(db, tenant_id, is_superadmin=is_sa)

    if is_admin and caller_id != user_id:
        caller_user = await _load_caller_for_admin_reset(db, caller_id)
        if caller_user and getattr(caller_user, "totp_enabled", False):
            if not body or not body.admin_totp_code:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Código 2FA TOTP del administrador requerido para reiniciar el 2FA de un usuario",
                )
            await _verify_step_up_totp(db, tenant_id, caller_id, body.admin_totp_code)

    stmt = select(User).where(User.id == user_id)
    if not is_sa:
        stmt = stmt.where(User.tenant_id == tenant_id)
    target_user = (await db.execute(stmt)).scalar_one_or_none()
    if not target_user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    if not is_sa and target_user.role == SystemRoleEnum.SUPERADMIN_GLOBAL:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Un Administrador de Organización no puede reiniciar el 2FA de un SUPERADMIN_GLOBAL.",
        )

    if caller_id == user_id:
        await _verify_self_2fa_reset(db, tenant_id, caller_id, target_user, body)

    target_user.totp_enabled = False
    target_user.totp_secret_ciphertext = None
    target_user.totp_secret_iv = None
    target_user.totp_secret_tag = None
    target_user.totp_recovery_codes_hashes = []

    await write_audit_log(
        session=db,
        tenant_id=target_user.tenant_id,
        actor_user_id=caller_id,
        actor_username=_actor_username_from_claims(claims, target_user.username),
        actor_role=str(caller_role),
        actor_ip=get_client_ip(request),
        event_category="USER_SECURITY",
        event_action="USER_2FA_RESET",
        after_state={"target_user_id": str(target_user.id), "self_reset": caller_id == user_id},
        status_code=200,
    )
    await db.commit()

    # Expulsión de sesiones activas del usuario por Kill-Switch (todos los tenants si es SUPERADMIN_GLOBAL)
    await kill_all_user_sessions(
        str(target_user.tenant_id), str(user_id), killed_by=claims["sub"], reason="Reinicio de 2FA"
    )
    if target_user.role == SystemRoleEnum.SUPERADMIN_GLOBAL:
        await _revoke_superadmin_sessions_across_tenants(
            db,
            user_id,
            primary_tenant_id=str(target_user.tenant_id),
            killed_by=str(claims["sub"]),
        )

    return {"status": "2fa_reset_completed"}


def _build_rotated_password_history(
    new_hash: str,
    current_hash: str | None,
    prior_hashes: list[str],
    generations: int,
) -> list[str]:
    updated = [new_hash]
    for candidate in [current_hash, *prior_hashes]:
        if isinstance(candidate, str) and candidate and candidate not in updated:
            updated.append(candidate)
    return updated[:generations]


async def _enforce_and_rotate_password_history(user: User, clean_new_pwd: str) -> None:
    generations = max(1, int(getattr(settings, "ROSGRID_PASSWORD_HISTORY_GENERATIONS", 5)))
    if user.password_hash and await verify_password_async(clean_new_pwd, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La nueva contraseña no puede ser idéntica a la contraseña actual (DISA STIG V-222545).",
        )
    raw_history = getattr(user, "password_history_hashes", None) or []
    prior_hashes = [h for h in raw_history if isinstance(h, str) and h and h != user.password_hash][
        : max(0, generations - 1)
    ]
    for old_hash in prior_hashes:
        if await verify_password_async(clean_new_pwd, old_hash):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"La nueva contraseña no puede coincidir con ninguna de las últimas {generations} "
                    "contraseñas utilizadas (DISA STIG V-222545)."
                ),
            )
    new_hash = await hash_password_async(clean_new_pwd)
    user.password_history_hashes = _build_rotated_password_history(
        new_hash, user.password_hash, prior_hashes, generations
    )
    user.password_hash = new_hash


@router.post("/change-password")
async def change_password(
    body: ChangePasswordRequest,
    request: Request = None,  # type: ignore[assignment]
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
            SystemRoleEnum.FIELD_TECH,
            SystemRoleEnum.INVENTORY_MANAGER,
            SystemRoleEnum.AUDITOR,
            SystemRoleEnum.NOC_MONITOR,
            SystemRoleEnum.SERVICE_ACCOUNT,
        )
    ),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, str]:
    caller_id = uuid.UUID(claims["sub"])
    caller_role = claims["rol"]
    tenant_id = uuid.UUID(claims["tid"])
    is_sa = caller_role == SystemRoleEnum.SUPERADMIN_GLOBAL.value
    is_admin = caller_role in (SystemRoleEnum.SUPERADMIN_GLOBAL.value, SystemRoleEnum.TENANT_ADMIN.value)

    target_user_id = body.user_id or caller_id
    is_self = target_user_id == caller_id

    if not is_self:
        if not is_admin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No tienes permisos para modificar la contraseña de otro usuario.",
            )
        await _USER_MGMT_CHECKER(request=request, claims=claims)

    await set_tenant_context(db, tenant_id, is_superadmin=is_sa)
    stmt = select(User).where(User.id == target_user_id)
    if not is_sa:
        stmt = stmt.where(User.tenant_id == tenant_id)
    res = await db.execute(stmt)
    user = res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Usuario no encontrado")

    if not is_sa and not is_self and user.role == SystemRoleEnum.SUPERADMIN_GLOBAL:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Un Administrador de Organización no puede modificar la contraseña de un SUPERADMIN_GLOBAL.",
        )

    if is_self:
        if not user.is_active or user.is_locked:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cuenta inactiva o bloqueada; contacta a un administrador.",
            )
        if not body.current_password:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Debes ingresar tu contraseña actual para cambiarla.",
            )
        is_valid_curr = await verify_password_async(body.current_password, user.password_hash)
        if not is_valid_curr:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="La contraseña actual ingresada es incorrecta.",
            )

    clean_new_pwd = body.new_password.strip()
    is_valid_pwd, pwd_err = validate_stig_password_complexity(clean_new_pwd)
    if not is_valid_pwd:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=pwd_err or "La nueva contraseña no cumple la complejidad mínima STIG.",
        )

    await _enforce_and_rotate_password_history(user, clean_new_pwd)

    from datetime import UTC, datetime

    user.password_changed_at = datetime.now(UTC)
    user.failed_login_attempts = 0
    user.is_locked = False

    if not is_self:
        await kill_all_user_sessions(
            str(user.tenant_id),
            str(user.id),
            killed_by=str(caller_id),
            reason="Cambio administrativo de contraseña (OWASP 4.3.7 SM-8)",
        )

    await write_audit_log(
        session=db,
        tenant_id=user.tenant_id,
        actor_username=_actor_username_from_claims(claims, fallback=user.username if is_self else "admin"),
        actor_role=str(caller_role),
        actor_ip=get_client_ip(request),
        event_category="USER_SECURITY",
        event_action="CHANGE_PASSWORD",
        actor_user_id=caller_id,
        after_state={"target_user_id": str(user.id), "username": user.username, "self_change": is_self},
        status_code=200,
    )
    await db.commit()

    return {"status": "password_changed", "message": "Contraseña actualizada exitosamente."}


@router.post(
    "/registration-toggle",
    dependencies=[Depends(require_action("USER_MANAGEMENT"))],
)
async def toggle_registration(
    body: ToggleRegistrationRequest,
    request: Request = None,  # type: ignore[assignment]
    claims: dict[str, Any] = Depends(require_roles(SystemRoleEnum.SUPERADMIN_GLOBAL, SystemRoleEnum.TENANT_ADMIN)),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Habilita o deshabilita el auto-registro público persistiendo en PG17 y caché L2 KeyDB (REQ-005)."""
    redis = get_redis_client()
    val = "true" if body.enabled else "false"
    is_sa = claims.get("rol") == SystemRoleEnum.SUPERADMIN_GLOBAL.value
    tenant_id = uuid.UUID(str(claims["tid"]))
    if db is not None and hasattr(db, "add") and hasattr(db, "commit"):
        if hasattr(db, "execute"):
            await set_tenant_context(db, tenant_id, is_superadmin=is_sa)
        if isinstance(db, AsyncSession):
            if is_sa:
                setting_row = (
                    await db.execute(
                        select(SystemRuntimeSetting).where(SystemRuntimeSetting.key == "public_registration_enabled")
                    )
                ).scalar_one_or_none()
                if setting_row is None:
                    db.add(
                        SystemRuntimeSetting(
                            key="public_registration_enabled",
                            value_json={"enabled": body.enabled},
                            updated_at=datetime.now(UTC),
                        )
                    )
                else:
                    setting_row.value_json = {"enabled": body.enabled}
                    setting_row.updated_at = datetime.now(UTC)
            else:
                tenant_row = (await db.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
                if tenant_row is not None:
                    tenant_row.public_registration_enabled = body.enabled
        await write_audit_log(
            session=db,
            tenant_id=tenant_id,
            actor_user_id=uuid.UUID(str(claims["sub"])),
            actor_username=_actor_username_from_claims(claims),
            actor_role=str(claims.get("rol") or ""),
            actor_ip=get_client_ip(request),
            event_category="USER_MANAGEMENT",
            event_action="PUBLIC_REGISTRATION_TOGGLED",
            after_state={"enabled": body.enabled, "scope": "global" if is_sa else "tenant"},
            status_code=200,
        )
        await db.commit()
    try:
        if is_sa:
            await redis.set("rg:config:public_registration_enabled", val, ex=86400)
        else:
            await redis.set(f"rg:{tenant_id}:config:public_registration_enabled", val, ex=86400)
    except Exception as exc:
        logger.warning("No se pudo actualizar caché L2 KeyDB de public_registration_enabled: %s", exc)
    return {"registration_enabled": body.enabled}


@router.put(
    "/{user_id}/approve",
    response_model=UserResponse,
    dependencies=[Depends(require_action("USER_MANAGEMENT"))],
)
async def approve_user(
    user_id: uuid.UUID,
    body: ApproveUserRequest,
    request: Request = None,  # type: ignore[assignment]
    claims: dict[str, Any] = Depends(require_roles(SystemRoleEnum.SUPERADMIN_GLOBAL, SystemRoleEnum.TENANT_ADMIN)),
    db: AsyncSession = Depends(get_db_session),
) -> UserResponse:
    """Aprueba un usuario auto-registrado en estado PENDIENTE, activándolo y asignándole un rol."""
    tenant_id = uuid.UUID(claims["tid"])
    is_sa = claims["rol"] == SystemRoleEnum.SUPERADMIN_GLOBAL.value
    await set_tenant_context(db, tenant_id, is_superadmin=is_sa)

    if not is_sa and body.role == SystemRoleEnum.SUPERADMIN_GLOBAL:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Un Administrador de Organización no puede asignar el rol SUPERADMIN_GLOBAL.",
        )

    if body.role == SystemRoleEnum.SERVICE_ACCOUNT and not body.allowed_cidr_list:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Una cuenta de servicio (SERVICE_ACCOUNT) requiere al menos una red CIDR autorizada (allowed_cidr_list)",
        )

    stmt = select(User).where(User.id == user_id, User.tenant_id == tenant_id)
    res = await db.execute(stmt)
    target_user = res.scalar_one_or_none()
    if not target_user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    if not is_sa and target_user.role == SystemRoleEnum.SUPERADMIN_GLOBAL:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Un Administrador de Organización no puede modificar un usuario SUPERADMIN_GLOBAL.",
        )

    if not target_user.is_active:
        await _check_tenant_user_quota(db, target_user.tenant_id)

    role_changed = target_user.role != body.role
    target_user.is_active = True
    target_user.role = body.role
    target_user.has_all_routers_access = body.has_all_routers_access
    target_user.allowed_cidr_list = body.allowed_cidr_list
    await write_audit_log(
        session=db,
        tenant_id=target_user.tenant_id,
        actor_user_id=uuid.UUID(str(claims["sub"])),
        actor_username=_actor_username_from_claims(claims),
        actor_role=str(claims.get("rol") or ""),
        actor_ip=get_client_ip(request),
        event_category="USER_MANAGEMENT",
        event_action="USER_APPROVED",
        after_state={"user_id": str(target_user.id), "username": target_user.username, "role": body.role.value},
        status_code=200,
    )
    await db.commit()
    await db.refresh(target_user)

    if role_changed:
        await kill_all_user_sessions(
            str(target_user.tenant_id),
            str(target_user.id),
            killed_by=str(claims.get("sub", "admin")),
            reason="Cambio administrativo de rol",
        )

    return UserResponse.model_validate(target_user)


@router.delete(
    "/{user_id}/reject",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_action("USER_MANAGEMENT"))],
)
async def reject_user(
    user_id: uuid.UUID,
    request: Request = None,  # type: ignore[assignment]
    claims: dict[str, Any] = Depends(require_roles(SystemRoleEnum.SUPERADMIN_GLOBAL, SystemRoleEnum.TENANT_ADMIN)),
    db: AsyncSession = Depends(get_db_session),
) -> None:
    """Rechaza y elimina una solicitud de registro pendiente de aprobación.
    Si ya existen trazas inmutables en audit_logs (donde WORM prohíbe UPDATE),
    bloquea y desactiva el usuario permanentemente."""
    tenant_id = uuid.UUID(claims["tid"])
    is_sa = claims["rol"] == SystemRoleEnum.SUPERADMIN_GLOBAL.value
    await set_tenant_context(db, tenant_id, is_superadmin=is_sa)

    stmt = select(User).where(User.id == user_id, User.tenant_id == tenant_id)
    res = await db.execute(stmt)
    target_user = res.scalar_one_or_none()
    if not target_user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    if not is_sa and target_user.role == SystemRoleEnum.SUPERADMIN_GLOBAL:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Un Administrador de Organización no puede desactivar ni eliminar un SUPERADMIN_GLOBAL.",
        )

    await kill_all_user_sessions(
        str(target_user.tenant_id),
        str(target_user.id),
        killed_by=str(claims.get("sub", "admin")),
        reason="Usuario rechazado o revocado",
    )

    rejected_username = target_user.username
    caller_uid = uuid.UUID(str(claims["sub"])) if claims.get("sub") else None
    try:
        await db.delete(target_user)
        await write_audit_log(
            session=db,
            tenant_id=target_user.tenant_id,
            actor_user_id=caller_uid,
            actor_username=_actor_username_from_claims(claims),
            actor_role=str(claims.get("rol") or ""),
            actor_ip=get_client_ip(request),
            event_category="USER_MANAGEMENT",
            event_action="USER_REJECTED",
            after_state={"target_user_id": str(user_id), "username": rejected_username, "mode": "deleted"},
            status_code=204,
        )
        await db.commit()
    except Exception as exc:
        logger.warning("Eliminación física de usuario %s falló (%s); aplicando revocación soft-delete", user_id, exc)
        await db.rollback()
        await set_tenant_context(db, tenant_id, is_superadmin=is_sa)
        # Se recarga el usuario para aplicar soft-delete / revocación definitiva
        res_reload = await db.execute(stmt)
        u_reload = res_reload.scalar_one_or_none()
        if u_reload:
            u_reload.is_active = False
            u_reload.is_locked = True
            rnd_suffix = secrets.token_hex(4)
            u_reload.username = f"rejected_{u_reload.username[:46]}_{rnd_suffix}"
            u_reload.email = f"rejected_{rnd_suffix}_{u_reload.email[:237]}"
            await flush_or_handle_integrity(
                db,
                conflict_detail="Conflicto de unicidad al revocar usuario",
            )
            await write_audit_log(
                session=db,
                tenant_id=u_reload.tenant_id,
                actor_user_id=caller_uid,
                actor_username=_actor_username_from_claims(claims),
                actor_role=str(claims.get("rol") or ""),
                actor_ip=get_client_ip(request),
                event_category="USER_MANAGEMENT",
                event_action="USER_REJECTED",
                after_state={"target_user_id": str(user_id), "username": rejected_username, "mode": "soft_revoked"},
                status_code=204,
            )
            await commit_or_handle_integrity(
                db,
                conflict_detail="Conflicto de unicidad al revocar usuario",
            )


@router.post(
    "/{user_id}/mcp-token",
    response_model=McpTokenResponse,
    dependencies=[Depends(require_action("USER_MANAGEMENT"))],
)
async def generate_user_mcp_token(
    user_id: uuid.UUID,
    body: GenerateMcpTokenRequest | None = None,
    request: Request = None,  # type: ignore[assignment]
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
        )
    ),
    db: AsyncSession = Depends(get_db_session),
) -> McpTokenResponse:
    """Emite un token Bearer JWT de larga duración para operar el endpoint MCP y registra la sesión en KeyDB."""
    caller_role = claims.get("rol")
    caller_id = uuid.UUID(str(claims["sub"]))
    caller_tenant_id = uuid.UUID(claims["tid"])
    caller_username = str(claims.get("preferred_username") or claims.get("username") or "admin")
    is_sa = caller_role == SystemRoleEnum.SUPERADMIN_GLOBAL.value

    await set_tenant_context(db, caller_tenant_id, is_superadmin=is_sa)

    if not body or not body.totp_code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Se requiere código 2FA TOTP vigente (totp_code) para emitir un token MCP",
        )
    await _verify_step_up_totp(db, caller_tenant_id, caller_id, body.totp_code)

    if is_sa:
        stmt = select(User).where(User.id == user_id)
    else:
        stmt = select(User).where(User.id == user_id, User.tenant_id == caller_tenant_id)

    res = await db.execute(stmt)
    target_user = res.scalar_one_or_none()
    if not target_user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Usuario no encontrado")

    if not target_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se puede emitir un token MCP para un usuario inactivo o deshabilitado.",
        )

    if target_user.is_locked:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se puede emitir un token MCP para un usuario bloqueado por seguridad.",
        )

    allowed_mcp_roles = {
        SystemRoleEnum.SERVICE_ACCOUNT,
    }
    if target_user.role not in allowed_mcp_roles:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"El usuario con rol '{target_user.role.value}' no tiene permitido operar el endpoint MCP (roles permitidos: SERVICE_ACCOUNT)",
        )

    stmt_t = select(Tenant).where(Tenant.id == target_user.tenant_id)
    res_t = await db.execute(stmt_t)
    tenant = res_t.scalar_one_or_none()
    tenant_slug = tenant.slug if tenant else "default"

    expiry_days = body.expiry_days if body else 90
    session_id = str(uuid.uuid4())
    redis = get_redis_client()
    now = int(time.time())
    ttl_seconds = expiry_days * 86400
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    exp_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now + ttl_seconds))

    allowed_ip = (
        target_user.allowed_cidr_list[0]
        if (target_user.allowed_cidr_list and len(target_user.allowed_cidr_list) > 0)
        else "127.0.0.1"
    )

    sess_key = f"rg:{target_user.tenant_id}:sess:{session_id}"
    active_sess_key = f"rg:{target_user.tenant_id}:active_sessions"
    user_sess_key = f"rg:{target_user.tenant_id}:user_sessions:{target_user.id}"

    mapping = {
        "session_id": session_id,
        "user_id": str(target_user.id),
        "username": target_user.username,
        "full_name": target_user.full_name or target_user.username,
        "role": target_user.role.value,
        "tenant_id": str(target_user.tenant_id),
        "created_at": now_iso,
        "last_activity_at": now_iso,
        "idle_timeout_seconds": "0",
        "expires_at": exp_iso,
        "ip_address": allowed_ip,
        "user_agent": "RoSGrid-MCP-Daemon/1.0",
        "is_service_account": "true",
        "issued_by_username": str(caller_username),
        "allowed_cidr_list": json.dumps(target_user.allowed_cidr_list),
    }

    current_active_ttl = await redis.ttl(active_sess_key) if hasattr(redis, "ttl") else -2
    pipe = redis.pipeline()
    pipe.hset(sess_key, mapping=mapping)  # type: ignore[arg-type]
    pipe.expire(sess_key, ttl_seconds)
    pipe.set(f"rg:sess_idx:{session_id}", str(target_user.tenant_id), ex=ttl_seconds)
    pipe.zadd(active_sess_key, {session_id: float(now)})
    if not isinstance(current_active_ttl, int) or current_active_ttl < ttl_seconds:
        pipe.expire(active_sess_key, ttl_seconds)
    pipe.sadd(user_sess_key, session_id)
    pipe.expire(user_sess_key, ttl_seconds)
    await pipe.execute()

    payload = {
        "sub": str(target_user.id),
        "tid": str(target_user.tenant_id),
        "tslug": tenant_slug,
        "sid": session_id,
        "rol": target_user.role.value,
        "scope": "mcp_only",
        "typ": "access",
        "all_r": target_user.has_all_routers_access,
        "preferred_username": target_user.username,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    token = jwt.encode(payload, settings.ROSGRID_JWT_SECRET_KEY, algorithm="HS256")

    await write_audit_log(
        session=db,
        tenant_id=target_user.tenant_id,
        actor_username=str(caller_username),
        actor_role=str(caller_role or "ADMIN"),
        actor_ip=get_client_ip(request),
        event_category="MCP_TOKEN_ISSUED",
        event_action="GENERATE_MCP_TOKEN",
        actor_user_id=uuid.UUID(claims["sub"]),
        after_state={
            "target_user_id": str(target_user.id),
            "target_username": target_user.username,
            "role": target_user.role.value,
            "expiry_days": expiry_days,
            "session_id": session_id,
            "allowed_cidr_list": target_user.allowed_cidr_list,
        },
        status_code=200,
    )
    await db.commit()

    return McpTokenResponse(
        token=token,
        token_type="Bearer",  # nosec B106
        session_id=session_id,
        expires_at=exp_iso,
        expiry_days=expiry_days,
        user_id=target_user.id,
        username=target_user.username,
        tenant_slug=tenant_slug,
        role=target_user.role.value,
        allowed_cidr_list=target_user.allowed_cidr_list,
        issued_by=str(caller_username),
    )


def _normalize_flag_override_value(raw_val: str | bool | None) -> str | None:
    """Convierte booleanos o niveles RBAC en nivel canónico (CC = 4)."""
    if raw_val is None:
        return None
    if isinstance(raw_val, bool):
        return "ALLOW" if raw_val else "DENY"
    upper = str(raw_val).strip().upper()
    return upper if upper in ("ALLOW", "MAKER_CHECKER", "READ_ONLY", "DENY") else None


def _enforce_no_flag_privilege_escalation(
    *,
    actor_role: SystemRoleEnum,
    actor_overrides: dict[str, str] | None,
    incoming: dict[str, str | bool | None],
) -> None:
    """Bloquea escalación de privilegios en feature_flags_override (REQ-001 / CONS-06)."""
    if actor_role == SystemRoleEnum.SUPERADMIN_GLOBAL:
        return
    for key, raw_val in incoming.items():
        if key == "TENANT_MANAGEMENT":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Solo SUPERADMIN_GLOBAL puede asignar o modificar la acción TENANT_MANAGEMENT.",
            )
        if raw_val is None:
            continue
        norm = _normalize_flag_override_value(raw_val)
        if norm is not None and norm != DENY:
            actor_decision = evaluate_role_permission(actor_role, key, overrides=actor_overrides or None)
            if actor_decision == DENY:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"No autorizado para otorgar la acción '{key}' que tu rol no posee.",
                )


def _sanitize_user_flag_overrides(
    existing: dict[str, str], incoming: dict[str, str | bool | None], valid_keys: set[str]
) -> dict[str, str]:
    """Aplica cambios de overrides eliminando claves con None y validando action_keys (CC = 4)."""
    merged = dict(existing or {})
    for key, raw_val in incoming.items():
        if key not in valid_keys:
            raise HTTPException(status_code=400, detail=f"Flag de función desconocido: '{key}'")
        if raw_val is None:
            merged.pop(key, None)
            continue
        norm = _normalize_flag_override_value(raw_val)
        if norm is None:
            raise HTTPException(status_code=400, detail=f"Valor de permiso inválido para '{key}'")
        merged[key] = norm
    return merged


@router.get(
    "/{user_id}/effective-permissions",
    dependencies=[Depends(require_action("USER_MANAGEMENT", allow_read_only=True))],
)
async def get_user_effective_permissions(
    user_id: uuid.UUID,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.AUDITOR,
        )
    ),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Devuelve los permisos efectivos consolidando matriz de rol, tenant y overrides de usuario (CC = 5)."""
    tenant_id = uuid.UUID(claims["tid"])
    is_sa = claims["rol"] == SystemRoleEnum.SUPERADMIN_GLOBAL.value
    await set_tenant_context(db, tenant_id, is_superadmin=is_sa)

    stmt = select(User).where(User.id == user_id)
    if not is_sa:
        stmt = stmt.where(User.tenant_id == tenant_id)
    res = await db.execute(stmt)
    target_user = res.scalar_one_or_none()
    if not target_user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    role_defaults = dict(POLICY_MATRIX.get(target_user.role, {}))
    tenant_role_overrides = await _get_tenant_role_overrides(str(target_user.tenant_id), target_user.role.value)
    effective_permissions = {**role_defaults, **(tenant_role_overrides or {})}

    user_overrides = dict(target_user.feature_flags_override or {})
    for key, val in user_overrides.items():
        if val is not None:
            effective_permissions[key] = val

    return {
        "user_id": str(target_user.id),
        "username": target_user.username,
        "role": target_user.role.value,
        "role_defaults": role_defaults,
        "tenant_role_overrides": tenant_role_overrides or {},
        "user_overrides": user_overrides,
        "effective_permissions": effective_permissions,
        "actions_catalog": ACTIONS_METADATA,
    }


@router.patch(
    "/{user_id}/feature-flags",
    dependencies=[Depends(require_action("USER_MANAGEMENT"))],
)
async def update_user_feature_flags(
    user_id: uuid.UUID,
    body: UpdateUserFeatureFlagsRequest,
    request: Request = None,  # type: ignore[assignment]
    claims: dict[str, Any] = Depends(require_roles(SystemRoleEnum.SUPERADMIN_GLOBAL, SystemRoleEnum.TENANT_ADMIN)),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Actualiza overrides individuales de flags para un operador e invalida caché (CC = 4)."""
    tenant_id = uuid.UUID(claims["tid"])
    is_sa = claims["rol"] == SystemRoleEnum.SUPERADMIN_GLOBAL.value
    await set_tenant_context(db, tenant_id, is_superadmin=is_sa)

    stmt = select(User).where(User.id == user_id)
    if not is_sa:
        stmt = stmt.where(User.tenant_id == tenant_id)
    res = await db.execute(stmt)
    target_user = res.scalar_one_or_none()
    if not target_user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    if not is_sa and target_user.role == SystemRoleEnum.SUPERADMIN_GLOBAL:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Un Administrador de Organización no puede modificar flags de un SUPERADMIN_GLOBAL.",
        )

    valid_keys = {action["key"] for action in ACTIONS_METADATA}
    old_overrides = dict(target_user.feature_flags_override or {})
    new_overrides = _sanitize_user_flag_overrides(old_overrides, body.feature_flags_override, valid_keys)
    actor_role_enum = SystemRoleEnum(str(claims["rol"]))
    actor_overrides: dict[str, str] = {}
    if not is_sa:
        actor_overrides = await _load_role_and_user_overrides(
            str(tenant_id),
            str(claims["sub"]),
            actor_role_enum.value,
            fail_closed=True,
        )
    _enforce_no_flag_privilege_escalation(
        actor_role=actor_role_enum,
        actor_overrides=actor_overrides,
        incoming=body.feature_flags_override,
    )

    target_user.feature_flags_override = new_overrides

    actor_uid = uuid.UUID(claims["sub"])
    actor_username = str(claims.get("preferred_username") or claims.get("username") or "").strip()
    if not actor_username:
        if hasattr(db, "get"):
            try:
                caller_obj = await db.get(User, actor_uid)
                uname = getattr(caller_obj, "username", None)
                if isinstance(uname, str) and uname.strip():
                    actor_username = uname.strip()
            except Exception as exc:
                logger.debug("No se pudo resolver username del actor %s: %s", actor_uid, exc)
                actor_username = ""
        if not actor_username:
            actor_username = "operator"
    await write_audit_log(
        session=db,
        tenant_id=target_user.tenant_id,
        actor_username=actor_username,
        actor_role=str(claims.get("rol") or "ADMIN"),
        actor_ip=get_client_ip(request),
        event_category="USER_MANAGEMENT",
        event_action="USER_PROFILE_FLAGS_UPDATED",
        actor_user_id=actor_uid,
        before_state={"feature_flags_override": old_overrides},
        after_state={"feature_flags_override": target_user.feature_flags_override},
        status_code=200,
    )
    await db.commit()
    await db.refresh(target_user)

    return {
        "status": "success",
        "user_id": str(target_user.id),
        "feature_flags_override": target_user.feature_flags_override,
    }


@router.patch(
    "/{user_id}/tenant",
    response_model=UserResponse,
    dependencies=[Depends(require_action("USER_MANAGEMENT"))],
)
async def reassign_user_tenant(
    user_id: uuid.UUID,
    body: AssignUserTenantRequest,
    request: Request = None,  # type: ignore[assignment]
    claims: dict[str, Any] = Depends(require_roles(SystemRoleEnum.SUPERADMIN_GLOBAL)),
    db: AsyncSession = Depends(get_db_session),
) -> UserResponse:
    """Reasigna un usuario a otra empresa (exclusivo SUPERADMIN_GLOBAL), limpiando permisos de routers previos."""
    caller_id = uuid.UUID(claims["sub"])
    await set_tenant_context(db, None, is_superadmin=True)

    u_res = await db.execute(select(User).where(User.id == user_id))
    target_user = u_res.scalar_one_or_none()
    if not target_user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    t_res = await db.execute(select(Tenant).where(Tenant.id == body.tenant_id))
    target_tenant = t_res.scalar_one_or_none()
    if not target_tenant:
        raise HTTPException(status_code=404, detail="Empresa destino no encontrada")

    old_tenant_id = target_user.tenant_id
    old_role = target_user.role.value if hasattr(target_user.role, "value") else str(target_user.role)

    if old_tenant_id != target_tenant.id:
        conflict_stmt = select(User).where(
            User.tenant_id == target_tenant.id,
            User.id != target_user.id,
            (User.username == target_user.username) | (User.email == target_user.email),
        )
        conflict_user = (await db.execute(conflict_stmt)).scalar_one_or_none()
        if (
            conflict_user is not None
            and conflict_user.id != target_user.id
            and conflict_user.tenant_id == target_tenant.id
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Ya existe un usuario con ese username o email en la empresa destino",
            )

        await db.execute(
            delete(UserRouterPermission).where(
                UserRouterPermission.user_id == target_user.id,
                UserRouterPermission.tenant_id == old_tenant_id,
            )
        )
        try:
            await kill_all_user_sessions(
                str(old_tenant_id),
                str(target_user.id),
                killed_by=str(caller_id),
                reason=f"Transferencia de empresa hacia {target_tenant.slug}",
            )
        except Exception as exc:
            logger.warning("Fallo al revocar sesiones en KeyDB para usuario transferido %s: %s", target_user.id, exc)

        if target_user.totp_secret_ciphertext and target_user.totp_secret_iv and target_user.totp_secret_tag:
            old_aad = f"{old_tenant_id}:{target_user.id}".encode()
            new_aad = f"{target_tenant.id}:{target_user.id}".encode()
            raw_secret = decrypt_aes_gcm(
                target_user.totp_secret_ciphertext,
                target_user.totp_secret_iv,
                target_user.totp_secret_tag,
                old_aad,
            )
            new_ct, new_iv, new_tag = encrypt_aes_gcm(raw_secret, new_aad)
            target_user.totp_secret_ciphertext = new_ct
            target_user.totp_secret_iv = new_iv
            target_user.totp_secret_tag = new_tag

        target_user.tenant_id = target_tenant.id

    if body.role is not None:
        target_user.role = body.role

    await flush_or_handle_integrity(
        db,
        conflict_detail="Ya existe un usuario con ese username o email en la empresa destino",
    )
    await write_audit_log(
        session=db,
        tenant_id=target_tenant.id,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "superadmin"),
        actor_role=str(claims.get("rol") or SystemRoleEnum.SUPERADMIN_GLOBAL.value),
        actor_ip=get_client_ip(request),
        event_category="USER_MANAGEMENT",
        event_action="USER_TENANT_REASSIGNED",
        actor_user_id=caller_id,
        before_state={"tenant_id": str(old_tenant_id), "role": old_role},
        after_state={
            "user_id": str(target_user.id),
            "username": target_user.username,
            "tenant_id": str(target_tenant.id),
            "tenant_slug": target_tenant.slug,
            "role": target_user.role.value if hasattr(target_user.role, "value") else str(target_user.role),
        },
        status_code=200,
    )
    await commit_or_handle_integrity(
        db,
        conflict_detail="Ya existe un usuario con ese username o email en la empresa destino",
    )
    await db.refresh(target_user)

    resp = UserResponse.model_validate(target_user)
    resp.tenant_slug = target_tenant.slug
    resp.tenant_name = target_tenant.name
    return resp
