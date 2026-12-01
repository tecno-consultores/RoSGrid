# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints WebFig Capa 1: System (Live-Status, Identity, Users, Scheduler) y Tools de Diagnóstico en Vivo."""

import json
import logging
import time
import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import (
    commit_or_handle_integrity,
    flush_or_handle_integrity,
    get_current_user_claims,
    require_action,
    require_roles,
)
from src.api.v1.webfig_common import (
    _audit_webfig_mutation,
    cached_mikrotik_get,
    execute_safe_mutation,
    get_router_and_client,
    intercept_maker_checker_if_needed,
    invalidate_webfig_cache,
)
from src.core.audit import extract_client_ip, write_audit_log
from src.core.dispatch_security import validate_ros_item_id, validate_ros_item_id_value
from src.db.session import get_tenant_db_session
from src.mikrotik.client import (
    MikrotikConnectionError,
    MikrotikRestClient,
    MikrotikTimeoutError,
)
from src.models.core import SystemRoleEnum
from src.models.operations import CriticalActionTypeEnum
from src.redis_layer.client import get_redis_client
from src.schemas.webfig_ops import (
    RouterPingRequest,
    RouterPingResponse,
    RouterTorchRequest,
    RouterTracerouteRequest,
    SystemIdentityUpdateRequest,
    SystemRebootRequest,
    SystemScriptCreateRequest,
    SystemUserCreateRequest,
    SystemUserUpdateRequest,
)

logger = logging.getLogger(__name__)

system_router = APIRouter(prefix="/routers/{router_id}/webfig/system", tags=["WebFig System"])
tools_router = APIRouter(prefix="/routers/{router_id}/webfig/tools", tags=["WebFig Tools"])

_SYSTEM_ADMIN_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L3,
)


def _filter_schedulers(raw_schedulers: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_schedulers, list):
        return []
    filtered = []
    for s in raw_schedulers:
        if isinstance(s, dict):
            name = str(s.get("name", "")).lower()
            if not name.startswith("rosgrid-safemode-") and not name.startswith("rosgrid_safemode_"):
                filtered.append(s)
    return filtered


def _parse_ping_results(address: str, raw_results: Any, count: int) -> RouterPingResponse:
    items = raw_results if isinstance(raw_results, list) else []
    received = sum(1 for r in items if isinstance(r, dict) and r.get("status") in (None, "ok", 0))
    loss_pct = round(((count - received) / max(1, count)) * 100.0, 2)
    return RouterPingResponse(
        target=address,
        sent=count,
        received=received,
        packet_loss_pct=loss_pct,
        min_rtt_ms=None,
        avg_rtt_ms=None,
        max_rtt_ms=None,
        results=items,
    )


async def _fetch_system_health(client: MikrotikRestClient) -> dict[str, Any]:
    try:
        health = await client.get("/system/health")
        return health if isinstance(health, dict) else {}
    except Exception as exc:
        logger.debug("Lectura opcional /system/health omitida: %s", exc)
        return {}


async def _fetch_system_clock(client: MikrotikRestClient) -> dict[str, Any]:
    try:
        clock = await client.get("/system/clock")
        return clock if isinstance(clock, dict) else {}
    except Exception as exc:
        logger.debug("Lectura opcional /system/clock omitida: %s", exc)
        return {}


async def _fetch_system_routerboard(client: MikrotikRestClient) -> dict[str, Any]:
    try:
        routerboard = await client.get("/system/routerboard")
        return routerboard if isinstance(routerboard, dict) else {}
    except Exception as exc:
        logger.debug("Lectura opcional /system/routerboard omitida: %s", exc)
        return {}


# ============================================================================
# SYSTEM ENDPOINTS (LIVE-STATUS, IDENTITY, USERS, SCRIPTS, SCHEDULER, REBOOT)
# ============================================================================


@system_router.get(
    "/live-status", dependencies=[Depends(require_action("VIEW_OSM_MAP_NOC_CHARTS", allow_read_only=True))]
)
async def get_live_status(
    router_id: uuid.UUID,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> dict[str, Any]:
    """Consulta estado en vivo del router (Cero persistencia en PostgreSQL)."""
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        resource = await client.get("/system/resource")
        routerboard = await _fetch_system_routerboard(client)
        health = await _fetch_system_health(client)
        clock = await _fetch_system_clock(client)
        return {
            "resource": resource if isinstance(resource, dict) else {},
            "routerboard": routerboard,
            "health": health,
            "clock": clock,
        }


@system_router.patch("/identity", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_identity(
    router_id: uuid.UUID,
    payload: SystemIdentityUpdateRequest,
    request: Request,
    claims: dict[str, Any] = Depends(require_roles(*_SYSTEM_ADMIN_ROLES, SystemRoleEnum.SUPPORT_L2)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Cambia el identity interno del MikroTik y sincroniza ros_identity y display_name en la DB de RoSGrid."""
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    new_name = payload.name.strip()
    previous_identity = getattr(router_obj, "ros_identity", None)
    previous_display_name = getattr(router_obj, "display_name", None)

    async with client:
        try:
            res = await client.post("/system/identity/set", json_data={"name": new_name})
        except Exception as exc:
            logger.debug("Fallback PATCH /system/identity tras fallo en /set: %s", exc)
            res = await client.patch("/system/identity", json_data={"name": new_name})

    router_obj.ros_identity = new_name[:128]
    if payload.sync_display_name:
        router_obj.display_name = new_name[:120]

    await flush_or_handle_integrity(
        db,
        conflict_detail="Ya existe otro router con ese nombre visible en la empresa",
    )

    tenant_id = uuid.UUID(str(claims["tid"]))
    try:
        redis = get_redis_client()
        await invalidate_webfig_cache(redis, tenant_id, router_id, "system/identity")
    except Exception as exc:
        logger.debug("Invalidación caché system/identity omitida para router %s: %s", router_id, exc)

    actor_sub = claims.get("sub")
    actor_uid = uuid.UUID(str(actor_sub)) if actor_sub else None
    client_host = extract_client_ip(request)
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=actor_uid,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "operator"),
        actor_role=str(claims.get("rol", SystemRoleEnum.TENANT_ADMIN.value)),
        actor_ip=client_host,
        event_category="WEBFIG_SYSTEM",
        event_action="SYSTEM_IDENTITY_UPDATED",
        router_id=getattr(router_obj, "id", router_id),
        router_display_name=getattr(router_obj, "display_name", new_name),
        ros_rest_method="POST",
        ros_rest_endpoint="/rest/system/identity/set",
        before_state={"ros_identity": previous_identity, "display_name": previous_display_name},
        after_state={"ros_identity": router_obj.ros_identity, "display_name": router_obj.display_name},
        status_code=200,
    )
    await commit_or_handle_integrity(
        db,
        conflict_detail="Ya existe otro router con ese nombre visible en la empresa",
    )
    return res or {
        "name": new_name,
        "ros_identity": router_obj.ros_identity,
        "display_name": router_obj.display_name,
    }


@system_router.get("/users", dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS", allow_read_only=True))])
async def list_system_users(
    router_id: uuid.UUID,
    claims: dict[str, Any] = Depends(require_roles(*_SYSTEM_ADMIN_ROLES, SystemRoleEnum.SUPPORT_L2)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista usuarios internos y sesiones activas en el MikroTik."""
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        users = await client.get("/user")
        active = await client.get("/user/active")
        return {
            "users": users if isinstance(users, list) else [],
            "active_sessions": active if isinstance(active, list) else [],
        }


_DIAGNOSTIC_ALLOWED_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L3,
    SystemRoleEnum.SUPPORT_L2,
    SystemRoleEnum.SUPPORT_L1,
    SystemRoleEnum.FIELD_TECH,
)


@system_router.post(
    "/users",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS"))],
)
async def create_system_user(
    router_id: uuid.UUID,
    payload: SystemUserCreateRequest,
    claims: dict[str, Any] = Depends(require_roles(*_SYSTEM_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Crea un usuario interno en el MikroTik bajo Safe Mode y Maker-Checker."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body: dict[str, Any] = {
        "name": payload.name,
        "password": payload.password,
        "group": payload.group,
    }
    if payload.address:
        body["address"] = payload.address
    if payload.comment:
        body["comment"] = payload.comment
    safe_before_state = {**body, "password": "[REDACTED]"}
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear usuario RouterOS '{payload.name}' (grupo {payload.group})",
            ros_rest_method="PUT",
            ros_rest_path="/user",
            request_payload=body,
            action_type=CriticalActionTypeEnum.ROUTER_INTERNAL_USER_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="user",
            action="create",
            before_state=safe_before_state,
            coro_fn=lambda: client.put("/user", json_data=body),
        )
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="ROUTEROS_USER_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/user",
        after_state=safe_before_state,
        status_code=201,
    )
    return res


def _build_user_patch_data(payload: SystemUserUpdateRequest) -> dict[str, Any]:
    mapping: dict[str, Any] = {
        "password": payload.password,
        "group": payload.group,
        "address": payload.address,
        "comment": payload.comment,
        "disabled": payload.disabled,
    }
    return {k: v for k, v in mapping.items() if v is not None}


def _check_disabling_api_user(router_obj: Any, before: Any, disabled: bool | None) -> None:
    if isinstance(before, dict) and router_obj.vault:
        if before.get("name") == router_obj.vault.api_username and disabled is True:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Operación bloqueada: No puedes deshabilitar el usuario API de RoSGrid.",
            )


@system_router.patch("/users/{item_id}", dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS"))])
async def update_system_user(
    router_id: uuid.UUID,
    item_id: str,
    payload: SystemUserUpdateRequest,
    claims: dict[str, Any] = Depends(require_roles(*_SYSTEM_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica permisos o clave de un usuario interno bajo Safe Mode y Maker-Checker."""
    item_id = validate_ros_item_id(item_id)
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data = _build_user_patch_data(payload)
    redacted_patch = {k: ("[REDACTED]" if k == "password" else v) for k, v in patch_data.items()}

    async with client:
        before = await client.get(f"/user/{item_id}")
        _check_disabling_api_user(router_obj, before, payload.disabled)
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar usuario RouterOS ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/user/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.ROUTER_INTERNAL_USER_CHANGE,
            previous_state_snapshot=before if isinstance(before, dict) else None,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="user",
            action="set",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/user/{item_id}", json_data=patch_data),
        )
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="ROUTEROS_USER_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/user/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=redacted_patch,
    )
    return res


@system_router.get("/scripts", dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS", allow_read_only=True))])
async def list_scripts(
    router_id: uuid.UUID,
    claims: dict[str, Any] = Depends(require_roles(*_SYSTEM_ADMIN_ROLES, SystemRoleEnum.SUPPORT_L2)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista scripts guardados en el router."""
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await client.get("/system/script")


@system_router.post(
    "/scripts",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS"))],
)
async def create_script(
    router_id: uuid.UUID,
    payload: SystemScriptCreateRequest,
    claims: dict[str, Any] = Depends(require_roles(*_SYSTEM_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Crea un script en el MikroTik bajo Safe Mode y Maker-Checker."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body = {"name": payload.name, "source": payload.source, "policy": payload.policy}
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear script RouterOS '{payload.name}'",
            ros_rest_method="PUT",
            ros_rest_path="/system/script",
            request_payload=body,
            action_type=CriticalActionTypeEnum.BACKUP_RESTORE_OR_CUSTOM_SCRIPT,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="system/script",
            action="create",
            before_state=body,
            coro_fn=lambda: client.put("/system/script", json_data=body),
        )
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="ROUTEROS_SCRIPT_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/system/script",
        after_state={"name": payload.name, "policy": payload.policy},
        status_code=201,
    )
    return res


@system_router.post("/scripts/{item_id}/run", dependencies=[Depends(require_action("RESTORE_BACKUP_CUSTOM_SCRIPT"))])
async def run_script(
    router_id: uuid.UUID,
    item_id: str,
    claims: dict[str, Any] = Depends(require_roles(*_SYSTEM_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Ejecuta un script interno bajo Safe Mode y Maker-Checker."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Ejecutar script RouterOS ({item_id})",
            ros_rest_method="POST",
            ros_rest_path="/system/script/run",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.BACKUP_RESTORE_OR_CUSTOM_SCRIPT,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="system/script",
            action="run",
            coro_fn=lambda: client.post("/system/script/run", json_data={".id": item_id}),
            allow_noop=True,
        )
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="ROUTEROS_SCRIPT_EXECUTED",
        ros_rest_method="POST",
        ros_rest_endpoint="/rest/system/script/run",
        after_state={"script_id": item_id},
    )
    return res


@system_router.get("/scheduler", dependencies=[Depends(require_action("L1_OPERATIONS", allow_read_only=True))])
async def list_schedulers(
    router_id: uuid.UUID,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista tareas programadas filtrando los schedulers internos de Safe Mode."""
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        raw = await client.get("/system/scheduler")
        return _filter_schedulers(raw)


@system_router.get("/packages", dependencies=[Depends(require_action("L1_OPERATIONS", allow_read_only=True))])
async def list_packages(
    router_id: uuid.UUID,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista paquetes instalados y consulta disponibilidad de actualizaciones."""
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        packages = await client.get("/system/package")
        update_info = None
        try:
            update_info = await client.post("/system/package/update/check-for-updates")
        except Exception as exc:
            logger.debug("Error check-for-updates: %s", exc)
        return {
            "packages": packages if isinstance(packages, list) else [],
            "update_check": update_info if isinstance(update_info, (dict, list)) else {},
        }


@system_router.post("/reboot", dependencies=[Depends(require_action("REBOOT_SHUTDOWN"))])
async def reboot_router(
    router_id: uuid.UUID,
    request: Request,
    payload: SystemRebootRequest | None = Body(default=None),
    claims: dict[str, Any] = Depends(
        require_roles(
            *_SYSTEM_ADMIN_ROLES,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
            SystemRoleEnum.FIELD_TECH,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Reinicia el router registrando el motivo en auditoría inmutable o intercepta en Maker-Checker (L1/L2/FIELD_TECH)."""
    if isinstance(request, SystemRebootRequest):
        # Compatibilidad con invocaciones posicionales (router_id, payload, request)
        actual_payload = request
        actual_request: Any = payload if hasattr(payload, "client") else request
        payload = actual_payload
        request = actual_request

    effective_reason = (
        payload.reason.strip()
        if payload is not None and getattr(payload, "reason", None) and payload.reason.strip()
        else "Reinicio manual desde consola WebFig Live"
    )
    router_obj, client = await get_router_and_client(
        router_id, claims, db, require_write=True, required_perm_flag="can_reboot"
    )
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Reinicio remoto de router ({effective_reason})",
            ros_rest_method="POST",
            ros_rest_path="/system/reboot",
            request_payload={"reason": effective_reason},
            action_type=CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN,
            requester_justification=effective_reason,
            action_key="REBOOT_SHUTDOWN",
        )
        if intercepted is not None:
            return intercepted

        tenant_id = uuid.UUID(claims["tid"])
        user_id = uuid.UUID(claims["sub"])
        ip_addr = extract_client_ip(request)

        await write_audit_log(
            session=db,
            tenant_id=tenant_id,
            actor_user_id=user_id,
            actor_username=str(claims.get("preferred_username") or claims.get("username") or "operator"),
            actor_role=claims.get("rol", SystemRoleEnum.SUPPORT_L3),
            actor_ip=ip_addr,
            actor_user_agent=request.headers.get("User-Agent") if hasattr(request, "headers") else None,
            event_category="SYSTEM",
            event_action="ROUTER_REBOOT_TRIGGERED",
            router_id=router_obj.id,
            router_display_name=router_obj.display_name,
            before_state={"reason": effective_reason},
        )
        await db.commit()

        try:
            await client.post("/system/reboot")
        except (MikrotikConnectionError, MikrotikTimeoutError) as exc:
            logger.info(
                "Router %s cerró la conexión TCP al iniciar /system/reboot (comportamiento esperado): %s",
                router_obj.display_name,
                exc,
            )
    return {"status": "REBOOT_INITIATED", "reason": effective_reason}


# ============================================================================
# CICLO DE VIDA SAFE MODE 2 FASES (STATUS, VERIFY, CONFIRM, ROLLBACK)
# ============================================================================


async def _load_active_safemode_job(
    redis: Any,
    router_id: uuid.UUID,
    host: str,
    tenant_id: uuid.UUID | str | None = None,
) -> dict[str, Any] | None:
    if not redis:
        return None
    tid_prefix = str(tenant_id) if tenant_id is not None else "default"
    for key in (f"rg:{tid_prefix}:safemode:router:{router_id}", f"rg:{tid_prefix}:safemode:host:{host}"):
        raw = await redis.get(key)
        if raw:
            try:
                loaded = json.loads(raw)
                if isinstance(loaded, dict):
                    return loaded
            except (json.JSONDecodeError, TypeError, ValueError) as exc:
                logger.debug("Entrada JSON corrupta omitida en SafeMode KeyDB (%s): %s", key, exc)
                continue
    return None


async def _clear_active_safemode_job(
    redis: Any,
    router_id: uuid.UUID,
    host: str,
    tenant_id: uuid.UUID | str | None = None,
) -> None:
    if not redis:
        return
    tid_prefix = str(tenant_id) if tenant_id is not None else "default"
    for key in (
        f"rg:{tid_prefix}:safemode:router:{router_id}",
        f"rg:{tid_prefix}:safemode:host:{host}",
        f"rg:{tid_prefix}:safemode_lock:{router_id}",
    ):
        try:
            await redis.delete(key)
        except Exception as exc:
            logger.debug("No se pudo eliminar clave SafeMode %s en KeyDB: %s", key, exc)


_SAFEMODE_OVERRIDE_ROLES: frozenset[str] = frozenset(
    {
        SystemRoleEnum.SUPERADMIN_GLOBAL.value,
        SystemRoleEnum.TENANT_ADMIN.value,
        SystemRoleEnum.SUPERVISOR.value,
    }
)


def _assert_safemode_owner_or_supervisor(job: dict[str, Any] | None, claims: dict[str, Any]) -> None:
    """Valida que solo el propietario de la sesión Safe Mode o un rol superior pueda confirmarla o revertirla."""
    if not job:
        return
    owner_user_id = job.get("owner_user_id")
    if not owner_user_id:
        return
    actor_user_id = str(claims.get("sub") or "")
    actor_role = str(claims.get("rol") or claims.get("role") or "")
    if actor_user_id == str(owner_user_id) or actor_role in _SAFEMODE_OVERRIDE_ROLES:
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Solo el propietario de la sesión Safe Mode o un rol superior (SUPERVISOR+) puede confirmarla o revertirla.",
    )


async def _check_safemode_job_live(client: MikrotikRestClient, job: dict[str, Any]) -> tuple[bool, Any]:
    job_name = job.get("job_name")
    menu = job.get("menu")
    item_id = job.get("item_id")
    scheduler_armed = False
    live_item: Any = None
    if job_name:
        scheds = await client.get("/system/scheduler", params={"name": job_name})
        scheduler_armed = bool(isinstance(scheds, list) and len(scheds) > 0)
    if menu and item_id:
        try:
            clean_item_id = validate_ros_item_id_value(str(item_id))
            live_item = await client.get(f"/{menu}/{clean_item_id}")
        except Exception as exc:
            logger.debug("No se pudo leer estado live de ítem SafeMode %s/%s: %s", menu, item_id, exc)
            live_item = None
    return scheduler_armed, live_item


async def _cleanup_active_schedulers(client: MikrotikRestClient, job_name: str | None) -> None:
    from src.mikrotik.safemode import remove_deadmans_switch

    if job_name:
        await remove_deadmans_switch(client, job_name)
        return
    scheds = await client.get("/system/scheduler")
    if isinstance(scheds, list):
        for s in scheds:
            if isinstance(s, dict) and str(s.get("name", "")).startswith("rosgrid-safemode-"):
                await remove_deadmans_switch(client, str(s["name"]))


@system_router.get(
    "/safemode/status", dependencies=[Depends(require_action("VIEW_OSM_MAP_NOC_CHARTS", allow_read_only=True))]
)
async def get_safemode_status(
    router_id: uuid.UUID,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> dict[str, Any]:
    """Consulta el estado real del Safe Mode activo en KeyDB y en el router MikroTik."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    try:
        job = await _load_active_safemode_job(redis, router_id, client.host, tenant_id=tenant_id)
    finally:
        await client.close()
    if not job:
        return {"active": False, "job_name": None, "remaining_seconds": 0}
    return {
        "active": True,
        "job_name": job.get("job_name"),
        "menu": job.get("menu"),
        "action": job.get("action"),
        "item_id": job.get("item_id"),
        "summary": job.get("summary"),
        "rollback_cli": job.get("rollback_cli"),
        "expires_at": job.get("expires_at"),
    }


@system_router.post("/safemode/verify", dependencies=[Depends(require_action("L1_OPERATIONS", allow_read_only=True))])
async def verify_safemode_live_on_router(
    router_id: uuid.UUID,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> dict[str, Any]:
    """Verifica en vivo en el MikroTik (sin caché) que el cambio se aplicó y que el script/scheduler de rollback está armado."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    job = await _load_active_safemode_job(redis, router_id, client.host, tenant_id=tenant_id)
    t0 = time.perf_counter()
    async with client:
        identity = await client.get("/system/identity")
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        live_item: Any = None
        scheduler_armed = False
        if job:
            scheduler_armed, live_item = await _check_safemode_job_live(client, job)
            menu = job.get("menu")
            if menu:
                await invalidate_webfig_cache(redis, tenant_id, router_id, f"/{menu}")

    return {
        "verified": True,
        "latency_ms": latency_ms,
        "router_identity": identity.get("name") if isinstance(identity, dict) else None,
        "scheduler_armed": scheduler_armed,
        "job_name": job.get("job_name") if job else None,
        "summary": job.get("summary") if job else None,
        "rollback_cli": job.get("rollback_cli") if job else None,
        "live_item": live_item,
    }


_SAFEMODE_WRITE_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.INVENTORY_MANAGER,
    SystemRoleEnum.SUPPORT_L3,
    SystemRoleEnum.SUPPORT_L2,
    SystemRoleEnum.SUPPORT_L1,
)


@system_router.post("/safemode/confirm", dependencies=[Depends(require_action("L1_OPERATIONS"))])
async def confirm_safemode_changes(
    router_id: uuid.UUID,
    claims: dict[str, Any] = Depends(require_roles(*_SAFEMODE_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> dict[str, Any]:
    """Confirma los cambios en curso eliminando el script y scheduler de rollback en el router MikroTik."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    job = await _load_active_safemode_job(redis, router_id, client.host, tenant_id=tenant_id)
    _assert_safemode_owner_or_supervisor(job, claims)
    job_name = job.get("job_name") if job else None
    menu = job.get("menu") if job else None

    async with client:
        await _cleanup_active_schedulers(client, job_name)

    await _clear_active_safemode_job(redis, router_id, client.host, tenant_id=tenant_id)
    if menu:
        await invalidate_webfig_cache(redis, tenant_id, router_id, f"/{menu}")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="SAFEMODE_CHANGES_CONFIRMED",
        ros_rest_method="DELETE",
        ros_rest_endpoint="/rest/system/scheduler",
        after_state={"job_name": job_name, "menu": menu},
    )
    return {"status": "CONFIRMED", "job_name": job_name}


@system_router.post("/safemode/rollback", dependencies=[Depends(require_action("L1_OPERATIONS"))])
async def rollback_safemode_changes(
    router_id: uuid.UUID,
    claims: dict[str, Any] = Depends(require_roles(*_SAFEMODE_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> dict[str, Any]:
    """Ejecuta el rollback inmediato del cambio en el router MikroTik (al expirar los 60s o pulsar Revertir Ahora)."""
    from src.mikrotik.safemode import execute_rollback_on_router, remove_deadmans_switch

    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    job = await _load_active_safemode_job(redis, router_id, client.host, tenant_id=tenant_id)
    _assert_safemode_owner_or_supervisor(job, claims)
    job_name = job.get("job_name") if job else None
    menu = job.get("menu") if job else None

    reverted = False
    async with client:
        if job and job_name and menu:
            reverted = await execute_rollback_on_router(
                client=client,
                job_name=str(job_name),
                menu=str(menu),
                action=str(job.get("action", "set")),
                item_id=job.get("item_id"),
                before_state=job.get("before_state"),
                mutated_keys=job.get("mutated_keys"),
            )
        elif job_name:
            await remove_deadmans_switch(client, str(job_name))

    await _clear_active_safemode_job(redis, router_id, client.host, tenant_id=tenant_id)
    if menu:
        await invalidate_webfig_cache(redis, tenant_id, router_id, f"/{menu}")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/ethernet")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="SAFEMODE_CHANGES_REVERTED",
        ros_rest_method="POST",
        ros_rest_endpoint="/rest/system/script/run",
        after_state={"job_name": job_name, "reverted": reverted, "menu": menu},
    )
    return {
        "status": "REVERTED",
        "reverted": reverted,
        "job_name": job_name,
        "rollback_cli": job.get("rollback_cli") if job else None,
    }


# ============================================================================
# DIAGNÓSTICO EN VIVO (TOOLS)
# ============================================================================


@tools_router.post(
    "/ping",
    response_model=RouterPingResponse,
    dependencies=[
        Depends(require_roles(*_DIAGNOSTIC_ALLOWED_ROLES)),
        Depends(require_action("LIVE_DIAGNOSTICS")),
    ],
)
async def run_ping(
    router_id: uuid.UUID,
    payload: RouterPingRequest,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> RouterPingResponse:
    """Ejecuta comando Ping desde el MikroTik."""
    _, client = await get_router_and_client(router_id, claims, db, required_perm_flag="can_execute_diagnostics")
    body: dict[str, Any] = {
        "address": payload.address,
        "count": payload.count,
        "size": payload.size,
    }
    if payload.routing_table and payload.routing_table != "main":
        body["vrf"] = payload.routing_table
    if payload.src_address:
        body["src-address"] = payload.src_address
    if payload.interface:
        body["interface"] = payload.interface
    if payload.do_not_fragment:
        body["do-not-fragment"] = True

    async with client:
        raw_res = await client.post("/ping", json_data=body)
        return _parse_ping_results(payload.address, raw_res, payload.count)


@tools_router.post(
    "/traceroute",
    dependencies=[
        Depends(require_roles(*_DIAGNOSTIC_ALLOWED_ROLES)),
        Depends(require_action("LIVE_DIAGNOSTICS")),
    ],
)
async def run_traceroute(
    router_id: uuid.UUID,
    payload: RouterTracerouteRequest,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Ejecuta Traceroute desde el MikroTik hacia un destino."""
    _, client = await get_router_and_client(router_id, claims, db, required_perm_flag="can_execute_diagnostics")
    body = {
        "address": payload.address,
        "count": payload.count,
        "max-hops": payload.max_hops,
        "timeout": payload.timeout,
    }
    async with client:
        return await client.post("/tool/traceroute", json_data=body)


@tools_router.post(
    "/torch",
    dependencies=[
        Depends(require_roles(*_DIAGNOSTIC_ALLOWED_ROLES)),
        Depends(require_action("LIVE_DIAGNOSTICS")),
    ],
)
async def run_torch(
    router_id: uuid.UUID,
    payload: RouterTorchRequest,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Captura y analiza flujos de consumo en vivo en una interfaz."""
    _, client = await get_router_and_client(router_id, claims, db, required_perm_flag="can_execute_diagnostics")
    body: dict[str, Any] = {"interface": payload.interface, "duration": payload.duration_seconds}
    if payload.src_address:
        body["src-address"] = payload.src_address
    if payload.dst_address:
        body["dst-address"] = payload.dst_address
    if payload.port:
        body["port"] = payload.port
    if payload.protocol:
        body["protocol"] = payload.protocol
    async with client:
        return await client.post("/tool/torch", json_data=body)


@tools_router.get("/logs", dependencies=[Depends(require_action("LIVE_DIAGNOSTICS", allow_read_only=True))])
async def get_router_logs(
    router_id: uuid.UUID,
    topics: str | None = Query(default=None),
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Obtiene las últimas líneas del log de memoria del MikroTik."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        raw_logs = await cached_mikrotik_get(redis, tenant_id, router_id, "/log", client, refresh)
        if isinstance(raw_logs, list) and topics:
            t_filter = topics.lower()
            return [line for line in raw_logs if t_filter in str(line.get("topics", "")).lower()]
        return raw_logs
