# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints de Inventario de Equipos MikroTik, Importación Masiva CSV y Re-Pin SSL TOFU."""

import asyncio
import csv
import io
import logging
import unicodedata
import uuid
from datetime import UTC, datetime
from decimal import InvalidOperation
from typing import Any, NoReturn

import pyotp
from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from pydantic import ValidationError
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from starlette.datastructures import FormData

import src.redis_layer.client as redis_client_mod
from src.api.deps import (
    commit_or_handle_integrity,
    flush_or_handle_integrity,
    get_client_ip,
    get_current_user_claims,
    parse_csv_commit_json_payload,
    require_action,
    require_roles,
)
from src.api.v1.inventory_helpers import (
    apply_router_scalar_updates,
    build_router_from_csv,
    build_router_response,
    enrich_router_telemetry,
    perform_discovery,
    resolve_active_maintenance_router_ids,
    row_to_commit_item,
    validate_single_csv_row,
)
from src.api.v1.webfig_common import _check_router_permission
from src.core.audit import write_audit_log
from src.core.crypto import decrypt_aes_gcm, encrypt_aes_gcm
from src.core.ssrf import extract_host_from_target
from src.db.session import get_tenant_db_session
from src.mikrotik.client import MikrotikRestClient
from src.mikrotik.ssl_tofu import MikrotikSSLFingerprintMismatchError
from src.models.core import SystemRoleEnum, Tenant, User, UserRouterPermission
from src.models.inventory import (
    Router,
    RouterAdminStateEnum,
    RouterCredentialsVault,
    RouterNetworkRoleEnum,
    RouterTag,
    SSLTrustStatusEnum,
    TenantCustomRole,
)
from src.models.ipam import FiberCutIncident, OpticalBox, SubscriberDevice
from src.redis_layer.client import get_redis_client
from src.schemas.inventory import (
    CreateRouterRequest,
    CsvCommitRequest,
    CsvCommitResponse,
    CsvCommitRowItem,
    CsvDryRunResponse,
    CsvDryRunRowPreview,
    CustomNetworkRoleCreate,
    CustomNetworkRoleItem,
    NetworkRolesListResponse,
    RePinSSLRequest,
    RouterResponse,
    UpdateRouterRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/inventory", tags=["Inventory"])
inventory_legacy_router = APIRouter(prefix="/vault/routers", tags=["Inventory Legacy"], include_in_schema=False)

_GLOBAL_ROUTER_ROLES = {
    SystemRoleEnum.SUPERADMIN_GLOBAL.value,
    SystemRoleEnum.TENANT_ADMIN.value,
    SystemRoleEnum.SUPERVISOR.value,
    SystemRoleEnum.INVENTORY_MANAGER.value,
    SystemRoleEnum.AUDITOR.value,
}

DEFAULT_NETWORK_ROLES = [
    "CORE",
    "EDGE_BGP",
    "WAN_BALANCER",
    "BRAS_PPPOE",
    "DISTRIBUTION_SWITCH",
    "TOWER_AP",
    "CORPORATE_CPE",
]


async def _ensure_custom_network_roles(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    role_names: set[str] | list[str],
    description: str = "Rol detectado y registrado automáticamente",
) -> list[TenantCustomRole]:
    """Registra de forma idempotente cualquier rol de red personalizado que no exista aún en el Tenant."""
    standard_set = set(DEFAULT_NETWORK_ROLES) | {r.value for r in RouterNetworkRoleEnum}
    candidates = {
        r.strip().upper()
        for r in role_names
        if isinstance(r, str) and len(r.strip()) >= 2 and r.strip().upper() not in standard_set
    }
    if not candidates:
        return []

    try:
        existing_res = await db.execute(
            select(TenantCustomRole.role_name).where(
                TenantCustomRole.tenant_id == tenant_id,
                TenantCustomRole.role_name.in_(candidates),
            )
        )
        existing_names = set(existing_res.scalars().all())
    except Exception:
        existing_names = set()

    created: list[TenantCustomRole] = []
    now_utc = datetime.now(UTC)
    for new_name in sorted(candidates - existing_names):
        new_role = TenantCustomRole(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            role_name=new_name,
            description=description,
            created_at=now_utc,
        )
        db.add(new_role)
        created.append(new_role)
    return created


@router.get("/network-roles", response_model=NetworkRolesListResponse)
async def list_network_roles(
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> NetworkRolesListResponse:
    """Lista todos los roles de red disponibles (estándar + personalizados por la empresa)."""
    tenant_id = uuid.UUID(claims["tid"])
    stmt = select(TenantCustomRole).where(TenantCustomRole.tenant_id == tenant_id).order_by(TenantCustomRole.role_name)
    custom_records = list((await db.execute(stmt)).scalars().all())

    # Sincronizar cualquier network_role presente en routers del tenant que aún no esté en tenant_custom_roles
    try:
        router_roles_res = await db.execute(select(Router.network_role).where(Router.tenant_id == tenant_id).distinct())
        router_roles = {str(r).strip().upper() for r in router_roles_res.scalars().all() if r and isinstance(r, str)}
        known_custom = {cr.role_name for cr in custom_records}
        missing_roles = router_roles - set(DEFAULT_NETWORK_ROLES) - known_custom
        if missing_roles:
            newly_created = await _ensure_custom_network_roles(
                db,
                tenant_id,
                missing_roles,
                description="Rol sincronizado automáticamente desde inventario de routers",
            )
            if newly_created:
                await db.commit()
                custom_records.extend(newly_created)
                custom_records.sort(key=lambda x: x.role_name)
    except Exception:
        pass

    custom_items = [
        CustomNetworkRoleItem(
            id=r.id,
            role_name=r.role_name,
            description=r.description,
            created_at=r.created_at,
        )
        for r in custom_records
    ]

    all_roles = list(DEFAULT_NETWORK_ROLES)
    for cr in custom_records:
        if cr.role_name not in all_roles:
            all_roles.append(cr.role_name)

    return NetworkRolesListResponse(roles=all_roles, custom_roles=custom_items)


@router.post(
    "/network-roles",
    response_model=CustomNetworkRoleItem,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("ROUTER_INVENTORY_CSV"))],
)
async def create_custom_network_role(
    payload: CustomNetworkRoleCreate,
    request: Request,
    claims: dict[str, Any] = Depends(require_roles(SystemRoleEnum.SUPERADMIN_GLOBAL, SystemRoleEnum.TENANT_ADMIN)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> CustomNetworkRoleItem:
    """Crea un rol de red personalizado para la empresa (exclusivo SuperAdmin y TenantAdmin)."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    role_normalized = payload.role_name.strip().upper()

    if role_normalized in DEFAULT_NETWORK_ROLES:
        raise HTTPException(status_code=400, detail="Este rol ya existe como rol estándar del sistema")

    stmt = select(TenantCustomRole).where(
        TenantCustomRole.tenant_id == tenant_id,
        TenantCustomRole.role_name == role_normalized,
    )
    existing = (await db.execute(stmt)).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=400, detail="Ya existe un rol personalizado con este nombre")

    new_role = TenantCustomRole(
        tenant_id=tenant_id,
        role_name=role_normalized,
        description=payload.description,
        created_at=datetime.now(UTC),
    )
    db.add(new_role)
    await flush_or_handle_integrity(db, conflict_detail="Ya existe un rol personalizado con este nombre")

    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=user_id,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "operator"),
        actor_role=claims.get("rol", SystemRoleEnum.TENANT_ADMIN),
        actor_ip=get_client_ip(request),
        event_category="INVENTORY",
        event_action="CUSTOM_NETWORK_ROLE_CREATED",
        after_state={"role_name": role_normalized, "description": payload.description},
    )
    await commit_or_handle_integrity(db, conflict_detail="Ya existe un rol personalizado con este nombre")
    await db.refresh(new_role)

    return CustomNetworkRoleItem(
        id=new_role.id,
        role_name=new_role.role_name,
        description=new_role.description,
        created_at=new_role.created_at,
    )


@router.delete(
    "/network-roles/{role_name}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_action("ROUTER_INVENTORY_CSV"))],
)
async def delete_custom_network_role(
    role_name: str,
    request: Request,
    claims: dict[str, Any] = Depends(require_roles(SystemRoleEnum.SUPERADMIN_GLOBAL, SystemRoleEnum.TENANT_ADMIN)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> None:
    """Elimina un rol de red personalizado de la empresa."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    role_normalized = role_name.strip().upper()

    if role_normalized in DEFAULT_NETWORK_ROLES:
        raise HTTPException(status_code=400, detail="No se pueden eliminar los roles estándar del sistema")

    stmt = select(TenantCustomRole).where(
        TenantCustomRole.tenant_id == tenant_id,
        TenantCustomRole.role_name == role_normalized,
    )
    role_obj = (await db.execute(stmt)).scalar_one_or_none()
    if not role_obj:
        raise HTTPException(status_code=404, detail="Rol personalizado no encontrado")

    await db.delete(role_obj)
    await flush_or_handle_integrity(
        db,
        conflict_detail="No se puede eliminar el rol personalizado porque está en uso",
        fk_detail="No se puede eliminar el rol personalizado porque tiene referencias activas",
    )
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=user_id,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "operator"),
        actor_role=claims.get("rol", SystemRoleEnum.TENANT_ADMIN),
        actor_ip=get_client_ip(request),
        event_category="INVENTORY",
        event_action="CUSTOM_NETWORK_ROLE_DELETED",
        before_state={"role_name": role_normalized},
    )
    await commit_or_handle_integrity(
        db,
        conflict_detail="No se puede eliminar el rol personalizado porque está en uso",
        fk_detail="No se puede eliminar el rol personalizado porque tiene referencias activas",
    )


async def _get_tenant_cpu_thresholds(db: AsyncSession, tenant_id: uuid.UUID) -> tuple[int, int]:
    """Obtiene umbrales warning/critical de CPU del tenant con fallback seguro (75/90)."""
    try:
        tenant = await db.get(Tenant, tenant_id)
        if tenant is not None:
            raw_w = getattr(tenant, "cpu_warning_threshold_pct", None)
            raw_c = getattr(tenant, "cpu_critical_threshold_pct", None)
            warn = raw_w if isinstance(raw_w, int) and not isinstance(raw_w, bool) else 75
            crit = raw_c if isinstance(raw_c, int) and not isinstance(raw_c, bool) else 90
            return warn, crit
    except Exception:
        pass
    return 75, 90


def _validate_effective_router_cpu_thresholds(
    warn_override: int | None,
    crit_override: int | None,
    tenant_warn: int,
    tenant_crit: int,
) -> None:
    eff_warn = warn_override if warn_override is not None else tenant_warn
    eff_crit = crit_override if crit_override is not None else tenant_crit
    if eff_warn >= eff_crit:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"El umbral warning efectivo de CPU ({eff_warn}%) debe ser estrictamente menor "
                f"que el umbral crítico efectivo ({eff_crit}%)."
            ),
        )


async def _check_tenant_router_quota(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    tenant = await db.get(Tenant, tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Empresa no encontrada")
    count_stmt = select(func.count(Router.id)).where(Router.tenant_id == tenant_id)
    current_count = (await db.execute(count_stmt)).scalar() or 0
    if current_count >= tenant.max_routers_quota:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Límite de cuota alcanzado ({tenant.max_routers_quota} routers permitidos para este Tenant)",
        )


def _apply_role_filters(
    query: Any,
    claims: dict[str, Any],
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
) -> Any:
    user_role = claims.get("rol")
    has_all = claims.get("all_r", False)
    if user_role in _GLOBAL_ROUTER_ROLES or has_all:
        return query.where(Router.tenant_id == tenant_id)

    perm_subq = (
        select(UserRouterPermission.router_id)
        .where(
            UserRouterPermission.tenant_id == tenant_id,
            UserRouterPermission.user_id == user_id,
            UserRouterPermission.can_read.is_(True),
        )
        .scalar_subquery()
    )
    return query.where(Router.tenant_id == tenant_id, Router.id.in_(perm_subq))


def _apply_query_search_filters(
    query: Any,
    network_role: str | None = None,
    admin_state: RouterAdminStateEnum | None = None,
    tag: str | None = None,
    search: str | None = None,
) -> Any:
    if network_role:
        query = query.where(Router.network_role == network_role.strip().upper())
    if admin_state:
        query = query.where(Router.admin_state == admin_state)
    if tag:
        tag_subq = select(RouterTag.router_id).where(RouterTag.tag_name == tag.strip().lower()).scalar_subquery()
        query = query.where(Router.id.in_(tag_subq))
    if search:
        term = f"%{search.strip()}%"
        query = query.where(
            or_(
                Router.display_name.ilike(term),
                Router.serial_number.ilike(term),
                Router.ros_identity.ilike(term),
                Router.physical_location.ilike(term),
                Router.api_base_url.ilike(term),
            )
        )
    return query


# ============================================================================
# ENDPOINTS
# ============================================================================


@router.get(
    "/routers",
    response_model=list[RouterResponse],
    dependencies=[Depends(require_action("VIEW_OSM_MAP_NOC_CHARTS", allow_read_only=True))],
)
async def list_routers(
    network_role: str | None = None,
    admin_state: RouterAdminStateEnum | None = None,
    tag: str | None = None,
    search: str | None = None,
    refresh: bool = False,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> list[RouterResponse]:
    """Lista los equipos MikroTik del Tenant con filtros y enriquecimiento en vivo desde Redis."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    redis = get_redis_client()

    query = select(Router).options(selectinload(Router.tags), selectinload(Router.vault))
    query = _apply_role_filters(query, claims, tenant_id, user_id)
    query = _apply_query_search_filters(query, network_role, None, tag, search)
    query = query.order_by(Router.display_name.asc())

    result = await db.execute(query)
    routers = list(result.scalars().all())
    active_mw_router_ids = await resolve_active_maintenance_router_ids(db, tenant_id, routers)

    if refresh and routers:

        async def _probe_router(r: Router) -> None:
            if not r.vault:
                return
            try:
                from src.api.v1.inventory_helpers import discover_and_persist_syslog_status
                from src.api.v1.webfig_common import _create_client_from_vault

                client = _create_client_from_vault(r, tenant_id)
                client.timeout = 2.0
                try:
                    await discover_and_persist_syslog_status(client, tenant_id, r.id, redis)
                finally:
                    await client.close()
            except Exception:
                pass

        await asyncio.gather(*[_probe_router(r) for r in routers], return_exceptions=True)

    t_warn, t_crit = await _get_tenant_cpu_thresholds(db, tenant_id)
    response_items = []
    for r in routers:
        telemetry = await enrich_router_telemetry(redis, tenant_id, r.id)
        item_resp = build_router_response(
            r,
            telemetry,
            in_active_maintenance_window=(r.id in active_mw_router_ids),
            tenant_cpu_warning_pct=t_warn,
            tenant_cpu_critical_pct=t_crit,
        )
        if admin_state is not None and item_resp.admin_state != admin_state:
            continue
        response_items.append(item_resp)
    return response_items


@router.post(
    "/routers/{router_id}/sync-syslog",
    response_model=RouterResponse,
    dependencies=[Depends(require_action("TOPOLOGY_L2_CVE_SYSLOG_MCP", allow_read_only=True))],
)
async def sync_router_syslog(
    router_id: uuid.UUID,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.INVENTORY_MANAGER,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> RouterResponse:
    """Verifica y sincroniza activamente la presencia y configuración de Syslog en el router."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    await _check_router_permission(db, tenant_id, user_id, router_id, claims, require_write=False)
    redis = get_redis_client()
    query = (
        select(Router)
        .options(selectinload(Router.vault), selectinload(Router.tags))
        .where(Router.id == router_id, Router.tenant_id == tenant_id)
    )
    result = await db.execute(query)
    r = result.scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router no encontrado")

    syslog_conf_key = f"rg:{tenant_id}:router:{router_id}:syslog:configured"
    syslog_active_key = f"rg:{tenant_id}:router:{router_id}:syslog:active"

    discovered = False
    if r.vault:
        try:
            from src.api.v1.inventory_helpers import discover_and_persist_syslog_status
            from src.api.v1.webfig_common import _create_client_from_vault

            client = _create_client_from_vault(r, tenant_id)
            client.timeout = 2.5
            try:
                discovered = await discover_and_persist_syslog_status(client, tenant_id, router_id, redis)
            finally:
                await client.close()
        except Exception:
            discovered = False

    if not discovered:
        logger.debug("Syslog no confirmado en router %s (%s); evitando marcado sintético.", router_id, r.display_name)
        if redis is not None:
            try:
                await redis.delete(syslog_active_key)
                await redis.delete(syslog_conf_key)
            except Exception as exc:
                logger.debug("Error limpiando estado Syslog en KeyDB para router %s: %s", router_id, exc)

    t_warn, t_crit = await _get_tenant_cpu_thresholds(db, tenant_id)
    telemetry = await enrich_router_telemetry(redis, tenant_id, r.id)
    return build_router_response(r, telemetry, tenant_cpu_warning_pct=t_warn, tenant_cpu_critical_pct=t_crit)


_ROUTER_CONFLICT_DETAIL = "Ya existe un router con ese nombre, URL base o número de serie en este tenant."
_ROUTER_UNIQUE_CONSTRAINTS = frozenset(
    {
        "uq_routers_tenant_name",
        "uq_routers_tenant_url",
        "uq_routers_tenant_serial",
    }
)


def _normalize_unique_tags(raw_tags: list[str]) -> list[str]:
    seen: set[str] = set()
    unique: list[str] = []
    for tag_name in raw_tags:
        clean_tag = unicodedata.normalize("NFKC", tag_name).strip().lower()
        if clean_tag and clean_tag not in seen:
            seen.add(clean_tag)
            unique.append(clean_tag)
    return unique


def _extract_pg_error_meta(exc: IntegrityError) -> tuple[str | None, str | None, str]:
    orig = getattr(exc, "orig", None)
    cause = getattr(orig, "__cause__", None) if orig is not None else None
    pgcode = (
        getattr(orig, "pgcode", None)
        or getattr(orig, "sqlstate", None)
        or getattr(cause, "pgcode", None)
        or getattr(cause, "sqlstate", None)
    )
    diag = getattr(orig, "diag", None)
    constraint_name = (
        getattr(orig, "constraint_name", None)
        or getattr(cause, "constraint_name", None)
        or getattr(diag, "constraint_name", None)
    )
    err_text = f"{orig or ''} {exc}".lower()
    return pgcode, constraint_name, err_text


def _raise_mapped_integrity_error(exc: IntegrityError) -> NoReturn:
    pgcode, constraint_name, err_text = _extract_pg_error_meta(exc)
    if pgcode is not None and pgcode != "23505":
        raise exc
    if constraint_name in _ROUTER_UNIQUE_CONSTRAINTS or any(c in err_text for c in _ROUTER_UNIQUE_CONSTRAINTS):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_ROUTER_CONFLICT_DETAIL) from exc
    if constraint_name == "uq_router_tag" or "uq_router_tag" in err_text:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Etiqueta duplicada para este router.",
        ) from exc
    if constraint_name is None and ("duplicate key" in err_text or "unique constraint" in err_text):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_ROUTER_CONFLICT_DETAIL) from exc
    raise exc


async def _flush_or_conflict(db: AsyncSession) -> None:
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        _raise_mapped_integrity_error(exc)
    except SQLAlchemyError:
        await db.rollback()
        raise


async def _commit_or_conflict(db: AsyncSession) -> None:
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        _raise_mapped_integrity_error(exc)
    except SQLAlchemyError:
        await db.rollback()
        raise


@router.post(
    "/routers",
    response_model=RouterResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("ROUTER_INVENTORY_CSV"))],
)
async def create_router(
    payload: CreateRouterRequest,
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
) -> RouterResponse:
    """Registra un nuevo router MikroTik, almacena credenciales cifradas y realiza TOFU."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    await _check_tenant_router_quota(db, tenant_id)
    t_warn, t_crit = await _get_tenant_cpu_thresholds(db, tenant_id)
    if payload.cpu_warning_threshold_pct is not None or payload.cpu_critical_threshold_pct is not None:
        _validate_effective_router_cpu_thresholds(
            payload.cpu_warning_threshold_pct, payload.cpu_critical_threshold_pct, t_warn, t_crit
        )
    normalized_role = payload.network_role.strip().upper()
    await _ensure_custom_network_roles(
        db,
        tenant_id,
        {normalized_role},
        description="Rol personalizado creado al dar de alta router",
    )

    new_router = Router(
        tenant_id=tenant_id,
        display_name=payload.display_name.strip(),
        api_base_url=payload.api_base_url.strip(),
        api_port=payload.api_port,
        network_role=normalized_role,
        admin_state=payload.admin_state,
        physical_location=payload.physical_location.strip(),
        latitude=payload.latitude,
        longitude=payload.longitude,
        online_since_date=payload.online_since_date,
        serial_number=payload.serial_number.strip(),
        operational_notes=payload.operational_notes,
        site_contact_info=payload.site_contact_info,
        cpu_warning_threshold_pct=payload.cpu_warning_threshold_pct,
        cpu_critical_threshold_pct=payload.cpu_critical_threshold_pct,
        created_by=user_id,
    )
    db.add(new_router)
    await _flush_or_conflict(db)

    for clean_tag in _normalize_unique_tags(payload.tags):
        db.add(RouterTag(tenant_id=tenant_id, router_id=new_router.id, tag_name=clean_tag))

    aad = f"{tenant_id}:{new_router.id}".encode()
    ct, iv, tag = encrypt_aes_gcm(payload.api_password.encode("utf-8"), aad)
    db.add(
        RouterCredentialsVault(
            router_id=new_router.id,
            tenant_id=tenant_id,
            api_username=payload.api_username.strip(),
            current_password_ciphertext=ct,
            current_password_iv=iv,
            current_password_tag=tag,
            auto_rotate_enabled=payload.auto_rotate_credentials,
            rotation_interval_days=payload.rotation_interval_days,
            updated_by=user_id,
        )
    )

    if payload.connect_and_discover_now:
        host = extract_host_from_target(payload.api_base_url)
        async with MikrotikRestClient(
            host=host,
            port=payload.api_port,
            username=payload.api_username,
            password=payload.api_password,
            timeout=5.0,
        ) as client:
            await perform_discovery(client, new_router)

    await _commit_or_conflict(db)
    await db.refresh(new_router, ["tags"])

    ip_addr = get_client_ip(request)
    ua = request.headers.get("User-Agent")
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=user_id,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "operator"),
        actor_role=claims.get("rol", SystemRoleEnum.TENANT_ADMIN),
        actor_ip=ip_addr,
        actor_user_agent=ua,
        event_category="INVENTORY",
        event_action="ROUTER_CREATED",
        router_id=new_router.id,
        router_display_name=new_router.display_name,
        after_state={"display_name": new_router.display_name, "serial_number": new_router.serial_number},
    )
    await db.commit()

    redis = get_redis_client()
    telemetry = await enrich_router_telemetry(redis, tenant_id, new_router.id)
    return build_router_response(new_router, telemetry, tenant_cpu_warning_pct=t_warn, tenant_cpu_critical_pct=t_crit)


@router.get(
    "/routers/{router_id}",
    response_model=RouterResponse,
    dependencies=[Depends(require_action("VIEW_OSM_MAP_NOC_CHARTS", allow_read_only=True))],
)
async def get_router(
    router_id: uuid.UUID,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> RouterResponse:
    """Consulta la ficha completa de un equipo MikroTik."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    await _check_router_permission(db, tenant_id, user_id, router_id, claims, require_write=False)
    query = (
        select(Router).options(selectinload(Router.tags)).where(Router.id == router_id, Router.tenant_id == tenant_id)
    )
    r = (await db.execute(query)).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Router no encontrado")

    t_warn, t_crit = await _get_tenant_cpu_thresholds(db, tenant_id)
    active_mw_router_ids = await resolve_active_maintenance_router_ids(db, tenant_id, [r])
    redis = get_redis_client()
    telemetry = await enrich_router_telemetry(redis, tenant_id, r.id)
    return build_router_response(
        r,
        telemetry,
        in_active_maintenance_window=(r.id in active_mw_router_ids),
        tenant_cpu_warning_pct=t_warn,
        tenant_cpu_critical_pct=t_crit,
    )


@router.put(
    "/routers/{router_id}",
    response_model=RouterResponse,
    dependencies=[Depends(require_action("ROUTER_INVENTORY_CSV"))],
)
async def update_router(
    router_id: uuid.UUID,
    payload: UpdateRouterRequest,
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
    request: Request = None,  # type: ignore[assignment]
) -> RouterResponse:
    """Actualiza metadatos, ubicación o etiquetas de un router."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    await _check_router_permission(db, tenant_id, user_id, router_id, claims, require_write=True)
    query = (
        select(Router).options(selectinload(Router.tags)).where(Router.id == router_id, Router.tenant_id == tenant_id)
    )
    r = (await db.execute(query)).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Router no encontrado")

    before_snapshot = {
        "display_name": r.display_name,
        "admin_state": r.admin_state.value if hasattr(r.admin_state, "value") else str(r.admin_state),
        "network_role": r.network_role,
    }
    t_warn, t_crit = await _get_tenant_cpu_thresholds(db, tenant_id)
    apply_router_scalar_updates(r, payload)
    if (
        "cpu_warning_threshold_pct" in payload.model_fields_set
        or "cpu_critical_threshold_pct" in payload.model_fields_set
    ):
        _validate_effective_router_cpu_thresholds(
            getattr(r, "cpu_warning_threshold_pct", None),
            getattr(r, "cpu_critical_threshold_pct", None),
            t_warn,
            t_crit,
        )
    if payload.admin_state == RouterAdminStateEnum.PRODUCTION:
        try:
            from src.models.inventory import MaintenanceWindow

            now_utc = datetime.now(UTC)
            mw_stmt = select(MaintenanceWindow).where(
                MaintenanceWindow.tenant_id == tenant_id,
                MaintenanceWindow.router_id == r.id,
                MaintenanceWindow.is_cancelled.is_(False),
                MaintenanceWindow.ends_at > now_utc,
            )
            mw_res = await db.execute(mw_stmt)
            for active_mw in mw_res.scalars().all():
                active_mw.is_cancelled = True
        except Exception:
            pass

    if payload.network_role:
        r.network_role = payload.network_role.strip().upper()
        await _ensure_custom_network_roles(
            db,
            tenant_id,
            {r.network_role},
            description="Rol personalizado registrado al actualizar router",
        )

    if payload.tags is not None:
        await db.execute(delete(RouterTag).where(RouterTag.router_id == r.id))
        for clean_tag in _normalize_unique_tags(payload.tags):
            db.add(RouterTag(tenant_id=tenant_id, router_id=r.id, tag_name=clean_tag))

    await _flush_or_conflict(db)
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=user_id,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "api"),
        actor_role=claims.get("rol"),
        actor_ip=get_client_ip(request) if request is not None else "127.0.0.1",
        actor_user_agent=request.headers.get("User-Agent") if request is not None else None,
        event_category="INVENTORY",
        event_action="ROUTER_UPDATED",
        router_id=r.id,
        router_display_name=r.display_name,
        before_state=before_snapshot,
        after_state=payload.model_dump(exclude_unset=True),
        status_code=200,
    )
    await _commit_or_conflict(db)
    await db.refresh(r, ["tags"])
    active_mw_router_ids = await resolve_active_maintenance_router_ids(db, tenant_id, [r])
    redis = get_redis_client()
    telemetry = await enrich_router_telemetry(redis, tenant_id, r.id)
    return build_router_response(
        r,
        telemetry,
        in_active_maintenance_window=(r.id in active_mw_router_ids),
        tenant_cpu_warning_pct=t_warn,
        tenant_cpu_critical_pct=t_crit,
    )


async def _count_router_dependents(db: AsyncSession, model: Any, tenant_id: uuid.UUID, router_id: uuid.UUID) -> int:
    stmt = select(func.count(model.id)).where(model.tenant_id == tenant_id, model.router_id == router_id)
    val = (await db.execute(stmt)).scalar()
    return val if isinstance(val, int) and not isinstance(val, bool) else 0


async def _ensure_router_has_no_dependents(db: AsyncSession, tenant_id: uuid.UUID, router_id: uuid.UUID) -> None:
    sub_count = await _count_router_dependents(db, SubscriberDevice, tenant_id, router_id)
    box_count = await _count_router_dependents(db, OpticalBox, tenant_id, router_id)
    inc_count = await _count_router_dependents(db, FiberCutIncident, tenant_id, router_id)
    deps: list[str] = []
    if sub_count > 0:
        deps.append(f"{sub_count} abonado(s)")
    if box_count > 0:
        deps.append(f"{box_count} caja(s) NAP")
    if inc_count > 0:
        deps.append(f"{inc_count} incidente(s) de fibra")
    if deps:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"No se puede eliminar el router porque tiene dependencias asociadas ({', '.join(deps)}).",
        )


@router.delete(
    "/routers/{router_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_action("ROUTER_INVENTORY_CSV"))],
)
async def delete_router(
    router_id: uuid.UUID,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.INVENTORY_MANAGER,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
    request: Request = None,  # type: ignore[assignment]
) -> None:
    """Elimina permanentemente un router MikroTik del inventario."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    await _check_router_permission(db, tenant_id, user_id, router_id, claims, require_write=True)
    r = await db.get(Router, router_id)
    if not r or r.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="Router no encontrado")

    await _ensure_router_has_no_dependents(db, tenant_id, router_id)
    deleted_snapshot = {"router_id": str(r.id), "display_name": r.display_name, "api_base_url": r.api_base_url}
    await db.delete(r)
    await flush_or_handle_integrity(
        db,
        conflict_detail="No se puede eliminar el router porque tiene dispositivos, cajas NAP o incidentes asociados.",
        fk_detail="No se puede eliminar el router porque tiene registros dependientes asociados.",
    )
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=user_id,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "api"),
        actor_role=claims.get("rol"),
        actor_ip=get_client_ip(request) if request is not None else "127.0.0.1",
        event_category="INVENTORY",
        event_action="ROUTER_DELETED",
        router_display_name=deleted_snapshot["display_name"],
        before_state=deleted_snapshot,
        status_code=204,
    )
    await commit_or_handle_integrity(
        db,
        conflict_detail="No se puede eliminar el router porque tiene dispositivos, cajas NAP o incidentes asociados.",
        fk_detail="No se puede eliminar el router porque tiene registros dependientes asociados.",
    )


@router.post(
    "/routers/{router_id}/sync-discovery",
    response_model=RouterResponse,
    dependencies=[Depends(require_action("ROUTER_INVENTORY_CSV"))],
)
@router.post(
    "/routers/{router_id}/discover",
    response_model=RouterResponse,
    dependencies=[Depends(require_action("ROUTER_INVENTORY_CSV"))],
)
async def sync_discovery(
    router_id: uuid.UUID,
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
    request: Request = None,  # type: ignore[assignment]
) -> RouterResponse:
    """Fuerza autodescubrimiento y sincronización de versión/hardware con el MikroTik."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    await _check_router_permission(db, tenant_id, user_id, router_id, claims, require_write=True)
    query = (
        select(Router)
        .options(selectinload(Router.tags), selectinload(Router.vault))
        .where(Router.id == router_id, Router.tenant_id == tenant_id)
    )
    r = (await db.execute(query)).scalar_one_or_none()
    if not r or not r.vault:
        raise HTTPException(status_code=404, detail="Router o credenciales no encontradas")

    aad = f"{tenant_id}:{r.id}".encode()
    raw_pass = decrypt_aes_gcm(
        r.vault.current_password_ciphertext,
        r.vault.current_password_iv,
        r.vault.current_password_tag,
        aad,
    ).decode("utf-8")

    host = extract_host_from_target(r.api_base_url)
    async with MikrotikRestClient(
        host=host,
        port=r.api_port,
        username=r.vault.api_username,
        password=raw_pass,
        ssl_pinned_fingerprint=r.ssl_sha256_fingerprint,
        timeout=8.0,
    ) as client:
        try:
            await perform_discovery(client, r)
        except MikrotikSSLFingerprintMismatchError as ssl_exc:
            r.is_reachable = False
            r.ssl_trust_status = SSLTrustStatusEnum.FINGERPRINT_MISMATCH
            r.last_connection_error = str(ssl_exc)
            await write_audit_log(
                session=db,
                tenant_id=tenant_id,
                actor_user_id=user_id,
                actor_username=str(claims.get("preferred_username") or claims.get("username") or "api"),
                actor_role=claims.get("rol"),
                actor_ip=get_client_ip(request) if request is not None else "127.0.0.1",
                actor_user_agent=request.headers.get("User-Agent") if request is not None else None,
                event_category="SECURITY",
                event_action="SSL_MISMATCH_DETECTED",
                router_id=r.id,
                router_display_name=r.display_name,
                error_message=str(ssl_exc),
                status_code=502,
            )
            await db.commit()
            raise

    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=user_id,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "api"),
        actor_role=claims.get("rol"),
        actor_ip=get_client_ip(request) if request is not None else "127.0.0.1",
        event_category="INVENTORY",
        event_action="ROUTER_DISCOVERY_SYNCED",
        router_id=r.id,
        router_display_name=r.display_name,
        after_state={"ros_version": r.ros_version, "ros_identity": r.ros_identity, "board_name": r.board_name},
        status_code=200,
    )
    await db.commit()
    await db.refresh(r, ["tags"])
    redis = get_redis_client()
    t_warn, t_crit = await _get_tenant_cpu_thresholds(db, tenant_id)
    telemetry = await enrich_router_telemetry(redis, tenant_id, r.id)
    return build_router_response(r, telemetry, tenant_cpu_warning_pct=t_warn, tenant_cpu_critical_pct=t_crit)


@inventory_legacy_router.post(
    "/{router_id}/repin-ssl",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_action("ROUTER_INVENTORY_CSV"))],
)
@router.post(
    "/routers/{router_id}/repin-ssl",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_action("ROUTER_INVENTORY_CSV"))],
)
async def repin_ssl(
    router_id: uuid.UUID,
    payload: RePinSSLRequest,
    request: Request,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> dict[str, Any]:
    """Autoriza un nuevo certificado SSL autofirmado (Re-Pin TOFU) tras validar 2FA TOTP."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    user = await db.get(User, user_id)
    if (
        not user
        or not user.totp_enabled
        or not user.totp_secret_ciphertext
        or not user.totp_secret_iv
        or not user.totp_secret_tag
    ):
        raise HTTPException(status_code=400, detail="El administrador no tiene 2FA TOTP configurado")

    user_tenant_id = getattr(user, "tenant_id", None) or tenant_id
    aad_user = f"{user_tenant_id}:{user.id}".encode()
    secret = decrypt_aes_gcm(
        user.totp_secret_ciphertext,
        user.totp_secret_iv,
        user.totp_secret_tag,
        aad_user,
    ).decode("utf-8")

    clean_totp = str(payload.totp_code).strip()
    if not pyotp.TOTP(secret).verify(clean_totp, valid_window=1):
        raise HTTPException(status_code=401, detail="Código 2FA TOTP inválido o expirado")

    was_initialized = (
        redis_client_mod._redis_client is not None or get_redis_client is not redis_client_mod.get_redis_client
    )
    redis = get_redis_client()
    if hasattr(redis, "set"):
        try:
            replay_key = f"rg:{tenant_id}:totp_used:{user.id}:{clean_totp}"
            was_unused = await redis.set(replay_key, "1", nx=True, ex=90)
            if was_unused is False:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Código 2FA TOTP ya utilizado recientemente (anti-replay)",
                )
        except HTTPException:
            raise
        except Exception as exc:
            if was_initialized:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Servicio de validación anti-replay TOTP temporalmente no disponible",
                ) from exc

    r = await db.get(Router, router_id)
    if not r or r.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="Router no encontrado")

    r.ssl_sha256_fingerprint = payload.expected_new_sha256_fingerprint.strip().lower()
    r.ssl_trust_status = SSLTrustStatusEnum.TRUSTED_PINNED
    r.ssl_pinned_at = datetime.now(UTC)

    ip_addr = get_client_ip(request)
    ua = request.headers.get("User-Agent")
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=user_id,
        actor_username=user.username,
        actor_role=user.role,
        actor_ip=ip_addr,
        actor_user_agent=ua,
        event_category="SECURITY",
        event_action="ROUTER_SSL_REPINNED",
        router_id=r.id,
        router_display_name=r.display_name,
        after_state={"ssl_sha256_fingerprint": r.ssl_sha256_fingerprint},
    )
    await db.commit()
    return {"status": "SUCCESS", "fingerprint": r.ssl_sha256_fingerprint}


repin_ssl_legacy_alias = repin_ssl


# ============================================================================
# IMPORTACIÓN MASIVA CSV
# ============================================================================


@router.get("/template-csv")
async def download_inventory_csv_template() -> Response:
    """Descarga la plantilla CSV oficial RFC 4180 para importación masiva de routers."""
    headers = (
        "display_name,ip_address,api_port,ros_username,ros_password,network_role,serial_number,latitude,longitude,tags"
    )
    sample1 = 'CCR2004-Edge-Norte,192.168.10.1,8728,api_admin,ClaveSegura123!,EDGE_BGP,HE4011ABC123,10.4806,-66.9036,"core;zona-norte"'
    sample2 = (
        'RB5009-Tower-Sur,192.168.20.1,8728,api_admin,SuperClave987!,TOWER_AP,RB5009XYZ789,10.4850,-66.9100,"torre;sur"'
    )
    content = f"\ufeff{headers}\r\n{sample1}\r\n{sample2}\r\n"
    return Response(
        content=content.encode("utf-8"),
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="rosgrid-inventario-plantilla.csv"',
            "Content-Type": "text/csv; charset=utf-8",
        },
    )


@router.post(
    "/import-csv/dry-run",
    response_model=CsvDryRunResponse,
    dependencies=[Depends(require_action("ROUTER_INVENTORY_CSV"))],
)
async def import_csv_dry_run(
    file: UploadFile = File(...),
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
) -> CsvDryRunResponse:
    """Paso 1: Validación en seco de archivo CSV para onboarding masivo (máximo 500 filas)."""
    tenant_id = uuid.UUID(claims["tid"])
    try:
        content = await file.read()
    finally:
        await file.close()
    if len(content) > 2 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="El archivo excede el tamaño máximo permitido de 2 MB")

    try:
        decoded = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="El archivo debe tener codificación UTF-8 válida") from exc

    reader = csv.DictReader(io.StringIO(decoded))
    serials_res = await db.execute(select(Router.serial_number).where(Router.tenant_id == tenant_id))
    existing_serials = set(serials_res.scalars().all())

    previews = []
    seen_serials: set[str] = set()
    detected_csv_roles: set[str] = set()
    row_num = 1

    for row in reader:
        row_num += 1
        raw_role = (row.get("network_role") or "").strip().upper()
        if raw_role:
            detected_csv_roles.add(raw_role)
        is_valid, errors = validate_single_csv_row(row, existing_serials, seen_serials)
        name = (row.get("display_name") or row.get("name") or f"Fila {row_num}").strip()
        url = (row.get("api_base_url") or row.get("ip_address") or row.get("ip") or "").strip()
        sn = (row.get("serial_number") or row.get("serial") or "").strip()
        err_msg = "; ".join(errors) if errors else None
        item = CsvDryRunRowPreview(
            line=row_num,
            row_number=row_num,
            display_name=name,
            ip_address=url,
            serial_number=sn,
            is_valid=is_valid,
            error=err_msg,
            errors=errors,
        )
        previews.append(item)
        if row_num > 501:
            raise HTTPException(status_code=400, detail="El archivo excede el límite de 500 filas")

    if detected_csv_roles:
        created_custom = await _ensure_custom_network_roles(
            db,
            tenant_id,
            detected_csv_roles,
            description="Rol detectado e importado automáticamente desde archivo CSV",
        )
        if created_custom:
            await db.commit()

    valid_count = sum(1 for p in previews if p.is_valid)
    invalid_count = len(previews) - valid_count
    return CsvDryRunResponse(
        total_rows=len(previews),
        valid_rows_count=valid_count,
        invalid_rows_count=invalid_count,
        can_proceed=invalid_count == 0 and valid_count > 0,
        rows=previews,
        rows_preview=previews,
    )


@router.post(
    "/import-csv/commit",
    response_model=CsvCommitResponse,
    dependencies=[Depends(require_action("ROUTER_INVENTORY_CSV"))],
)
async def import_csv_commit(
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
) -> CsvCommitResponse:
    """Paso 2: Confirmación e inserción transaccional de routers validados por CSV."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    await _check_tenant_router_quota(db, tenant_id)

    content_type = request.headers.get("content-type", "")
    items: list[CsvCommitRowItem] = []

    if "multipart/form-data" in content_type:
        form = await request.form()
        try:
            upload = form.get("file")
            if upload is None or not hasattr(upload, "read"):
                raise HTTPException(status_code=400, detail="Debe proporcionar un archivo CSV en el campo 'file'")
            content = await upload.read()
        finally:
            if isinstance(form, FormData):
                await form.close()
        if len(content) > 2 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="El archivo excede el tamaño máximo permitido de 2 MB")
        try:
            decoded = content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=400, detail="El archivo debe tener codificación UTF-8 válida") from exc
        reader = csv.DictReader(io.StringIO(decoded))
        serials_res = await db.execute(select(Router.serial_number).where(Router.tenant_id == tenant_id))
        existing_serials = set(serials_res.scalars().all())
        seen_serials: set[str] = set()
        for idx, row in enumerate(reader, start=2):
            if idx > 501:
                raise HTTPException(status_code=400, detail="El archivo excede el límite de 500 filas")
            is_valid, _ = validate_single_csv_row(row, existing_serials, seen_serials)
            if is_valid:
                try:
                    items.append(row_to_commit_item(row))
                except (ValueError, InvalidOperation, ValidationError) as exc:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=f"Fila {idx} inválida en commit CSV: {exc}",
                    ) from exc
        if not items:
            raise HTTPException(status_code=400, detail="El archivo CSV no contiene filas válidas para importar")
    else:
        payload = await parse_csv_commit_json_payload(request, CsvCommitRequest)
        items = payload.rows

    created_ids = []

    # Auto-registrar roles dinámicos presentes en el CSV que no sean estándar
    csv_roles = {item.network_role.strip().upper() for item in items if item.network_role}
    if csv_roles:
        await _ensure_custom_network_roles(
            db,
            tenant_id,
            csv_roles,
            description="Rol detectado e importado automáticamente desde archivo CSV",
        )

    for item in items:
        r, tags, vault = build_router_from_csv(item, tenant_id, user_id)
        db.add(r)
        db.add(vault)
        for t in tags:
            db.add(t)
        created_ids.append(r.id)

        try:
            host = extract_host_from_target(item.api_base_url)
            async with MikrotikRestClient(
                host=host,
                port=item.api_port,
                username=item.api_username,
                password=item.api_password,
                timeout=5.0,
            ) as client:
                await perform_discovery(client, r)
        except Exception as exc:
            logger.debug("Discovery en import_csv para %s: %s", r.display_name, exc)

    await _flush_or_conflict(db)
    ip_addr = get_client_ip(request)
    ua = request.headers.get("User-Agent")
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=user_id,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "operator"),
        actor_role=claims.get("rol", SystemRoleEnum.TENANT_ADMIN),
        actor_ip=ip_addr,
        actor_user_agent=ua,
        event_category="INVENTORY",
        event_action="ROUTER_IMPORT_CSV_COMMITTED",
        after_state={"imported_count": len(created_ids)},
    )
    await _commit_or_conflict(db)
    return CsvCommitResponse(imported_count=len(created_ids), created_router_ids=created_ids)
