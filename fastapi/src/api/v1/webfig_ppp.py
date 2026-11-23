# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints WebFig Capa 1: PPPoE, Perfiles, Secrets, Reconexión Rápida L1 y VPNs."""

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import get_current_user_claims, require_action, require_roles
from src.api.v1.webfig_common import (
    _audit_webfig_mutation,
    cached_mikrotik_get,
    execute_safe_mutation,
    get_router_and_client,
    intercept_maker_checker_if_needed,
    invalidate_webfig_cache,
)
from src.core.dispatch_security import validate_ros_item_id
from src.db.session import get_tenant_db_session
from src.models.core import SystemRoleEnum
from src.models.operations import CriticalActionTypeEnum
from src.redis_layer.client import get_redis_client
from src.schemas.webfig_ops import (
    PppoeServerCreateRequest,
    PppoeServerUpdateRequest,
    PppProfileCreateRequest,
    PppProfileUpdateRequest,
    PppSecretCreateRequest,
    PppSecretUpdateRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/routers/{router_id}/webfig/ppp", tags=["WebFig PPP"])

_ADMIN_ROLES = {SystemRoleEnum.SUPERADMIN_GLOBAL.value, SystemRoleEnum.TENANT_ADMIN.value}
_PPP_WRITE_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L3,
    SystemRoleEnum.SUPPORT_L2,
)


def _sanitize_secrets(raw_list: Any, role: str) -> Any:
    if not isinstance(raw_list, list):
        return raw_list
    if role in _ADMIN_ROLES:
        return raw_list
    sanitized = []
    for item in raw_list:
        if isinstance(item, dict):
            copy_item = dict(item)
            if "password" in copy_item:
                copy_item["password"] = "[REDACTED]"  # nosec B105
            sanitized.append(copy_item)
        else:
            sanitized.append(item)
    return sanitized


# ============================================================================
# ACTIVE SESSIONS (CONEXIONES Y RECONEXIÓN L1)
# ============================================================================


@router.get("/active", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_active_sessions(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista sesiones PPPoE/VPN activas (caller-id, IP asignada, uptime y encoding)."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/ppp/active", client, refresh)


@router.delete("/active/{session_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def disconnect_active_session(
    router_id: uuid.UUID,
    session_id: str,
    claims: dict[str, Any] = Depends(require_roles(*_PPP_WRITE_ROLES, SystemRoleEnum.SUPPORT_L1)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Reconexión Rápida L1: Desconecta una sesión PPP activa para forzar reconexión del CPE."""
    session_id = validate_ros_item_id(session_id, field_name="session_id")
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        res = await client.delete(f"/ppp/active/{session_id}")
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ppp/active")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="PPP_ACTIVE_SESSION_DISCONNECTED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/ppp/active/{session_id}",
        before_state={"session_id": session_id},
    )
    return res


# ============================================================================
# PPP SECRETS & PROFILES
# ============================================================================


@router.get("/secrets", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_secrets(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista cuentas de usuarios PPP con clave ofuscada a roles no administrativos."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        raw = await cached_mikrotik_get(redis, tenant_id, router_id, "/ppp/secret", client, refresh)
        return _sanitize_secrets(raw, claims.get("rol", ""))


def _build_secret_create_body(payload: PppSecretCreateRequest) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": payload.name,
        "password": payload.password,
        "service": payload.service,
        "profile": payload.profile,
        "disabled": payload.disabled,
    }
    optional_fields = {
        "local-address": payload.local_address,
        "remote-address": payload.remote_address,
        "caller-id": payload.caller_id,
        "comment": payload.comment,
    }
    body.update({k: v for k, v in optional_fields.items() if v})
    return body


def _build_secret_patch_data(payload: PppSecretUpdateRequest) -> dict[str, Any]:
    truthy_fields = {
        "name": payload.name,
        "password": payload.password,
        "service": payload.service,
        "profile": payload.profile,
        "local-address": payload.local_address,
        "remote-address": payload.remote_address,
    }
    patch_data: dict[str, Any] = {k: v for k, v in truthy_fields.items() if v}
    nullable_fields = {
        "caller-id": payload.caller_id,
        "routes": payload.routes,
        "comment": payload.comment,
        "disabled": payload.disabled,
    }
    patch_data.update({k: v for k, v in nullable_fields.items() if v is not None})
    return patch_data


def _format_keepalive_timeout(val: int | None) -> str | None:
    if val is None:
        return None
    return str(val) if val > 0 else "disabled"


def _build_pppoe_server_patch_data(payload: PppoeServerUpdateRequest) -> dict[str, Any]:
    direct_fields = {
        "service-name": payload.service_name,
        "interface": payload.interface,
        "default-profile": payload.default_profile,
        "authentication": payload.authentication,
        "max-mtu": payload.max_mtu,
        "max-mru": payload.max_mru,
        "disabled": payload.disabled,
    }
    patch_data: dict[str, Any] = {k: v for k, v in direct_fields.items() if v is not None}
    if payload.one_session_per_host is not None:
        patch_data["one-session-per-host"] = "yes" if payload.one_session_per_host else "no"
    if payload.keepalive_timeout is not None:
        patch_data["keepalive-timeout"] = _format_keepalive_timeout(payload.keepalive_timeout)
    return patch_data


@router.post(
    "/secrets",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def create_secret(
    router_id: uuid.UUID,
    payload: PppSecretCreateRequest,
    claims: dict[str, Any] = Depends(require_roles(*_PPP_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Crea una nueva cuenta de usuario PPP/VPN."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body = _build_secret_create_body(payload)
    safe_body = {**body, "password": "[REDACTED]"}
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear cuenta PPP secret '{payload.name}'",
            ros_rest_method="PUT",
            ros_rest_path="/ppp/secret",
            request_payload=body,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="ppp/secret",
            action="create",
            before_state=safe_body,
            coro_fn=lambda: client.put("/ppp/secret", json_data=body),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ppp/secret")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="PPP_SECRET_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/ppp/secret",
        after_state=safe_body,
        status_code=201,
    )
    return res


@router.patch("/secrets/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_secret(
    router_id: uuid.UUID,
    item_id: str,
    payload: PppSecretUpdateRequest,
    claims: dict[str, Any] = Depends(require_roles(*_PPP_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica perfil de velocidad, IP, caller-id o estado de un secret PPP."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data = _build_secret_patch_data(payload)
    safe_patch = {k: ("[REDACTED]" if k == "password" else v) for k, v in patch_data.items()}
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar cuenta PPP secret ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/ppp/secret/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ppp/secret/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ppp/secret",
            action="set",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/ppp/secret/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ppp/secret")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="PPP_SECRET_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/ppp/secret/{item_id}",
        after_state=safe_patch,
    )
    return res


@router.delete("/secrets/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def delete_secret(
    router_id: uuid.UUID,
    item_id: str,
    claims: dict[str, Any] = Depends(require_roles(*_PPP_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Elimina una cuenta PPP."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar cuenta PPP secret ({item_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/ppp/secret/{item_id}",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ppp/secret/{item_id}")
        await execute_safe_mutation(
            client=client,
            menu="ppp/secret",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.delete(f"/ppp/secret/{item_id}"),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ppp/secret")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="PPP_SECRET_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/ppp/secret/{item_id}",
        before_state={".id": item_id},
    )
    return {}


@router.get("/profiles", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_profiles(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista perfiles PPP (límites de velocidad, DNS y pools)."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/ppp/profile", client, refresh)


@router.post(
    "/profiles",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def create_profile(
    router_id: uuid.UUID,
    payload: PppProfileCreateRequest,
    claims: dict[str, Any] = Depends(require_roles(*_PPP_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Crea un nuevo perfil PPP."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body: dict[str, Any] = {"name": payload.name}
    if payload.local_address:
        body["local-address"] = payload.local_address
    if payload.remote_address:
        body["remote-address"] = payload.remote_address
    if payload.rate_limit:
        body["rate-limit"] = payload.rate_limit
    if payload.dns_server:
        body["dns-server"] = payload.dns_server
    if payload.address_list:
        body["address-list"] = payload.address_list
    if payload.only_one:
        body["only-one"] = payload.only_one
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear perfil PPP '{payload.name}'",
            ros_rest_method="PUT",
            ros_rest_path="/ppp/profile",
            request_payload=body,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="ppp/profile",
            action="create",
            before_state=body,
            coro_fn=lambda: client.put("/ppp/profile", json_data=body),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ppp/profile")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="PPP_PROFILE_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/ppp/profile",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/profiles/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_profile(
    router_id: uuid.UUID,
    item_id: str,
    payload: PppProfileUpdateRequest,
    claims: dict[str, Any] = Depends(require_roles(*_PPP_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica un perfil PPP existente."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data: dict[str, Any] = {}
    if payload.name:
        patch_data["name"] = payload.name
    if payload.local_address is not None:
        patch_data["local-address"] = payload.local_address
    if payload.remote_address is not None:
        patch_data["remote-address"] = payload.remote_address
    if payload.rate_limit is not None:
        patch_data["rate-limit"] = payload.rate_limit
    if payload.dns_server is not None:
        patch_data["dns-server"] = payload.dns_server
    if payload.address_list is not None:
        patch_data["address-list"] = payload.address_list
    if payload.only_one:
        patch_data["only-one"] = payload.only_one
    if payload.comment is not None:
        patch_data["comment"] = payload.comment
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar perfil PPP ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/ppp/profile/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ppp/profile/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ppp/profile",
            action="set",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/ppp/profile/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ppp/profile")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="PPP_PROFILE_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/ppp/profile/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.delete("/profiles/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def delete_profile(
    router_id: uuid.UUID,
    item_id: str,
    claims: dict[str, Any] = Depends(require_roles(*_PPP_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Elimina un perfil PPP personalizado."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar perfil PPP ({item_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/ppp/profile/{item_id}",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ppp/profile/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ppp/profile",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.delete(f"/ppp/profile/{item_id}"),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ppp/profile")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="PPP_PROFILE_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/ppp/profile/{item_id}",
        before_state=before if isinstance(before, dict) else {".id": item_id},
    )
    return res


# ============================================================================
# PPPoE SERVERS & IPSEC
# ============================================================================


@router.get("/pppoe-servers", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_pppoe_servers(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista servidores concentradores PPPoE configurados por interfaz."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/interface/pppoe-server/server", client, refresh)


@router.post(
    "/pppoe-servers",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def create_pppoe_server(
    router_id: uuid.UUID,
    payload: PppoeServerCreateRequest,
    claims: dict[str, Any] = Depends(require_roles(*_PPP_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Crea un servidor concentrador PPPoE bajo Safe Mode."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body: dict[str, Any] = {
        "service-name": payload.service_name,
        "interface": payload.interface,
        "default-profile": payload.default_profile,
        "max-mtu": payload.max_mtu,
        "disabled": payload.disabled,
    }
    if payload.max_mru is not None:
        body["max-mru"] = payload.max_mru
    if payload.one_session_per_host is not None:
        body["one-session-per-host"] = "yes" if payload.one_session_per_host else "no"
    if payload.keepalive_timeout is not None:
        body["keepalive-timeout"] = _format_keepalive_timeout(payload.keepalive_timeout)
    menu = "interface/pppoe-server/server"
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear servidor PPPoE '{payload.service_name}' en {payload.interface}",
            ros_rest_method="PUT",
            ros_rest_path=f"/{menu}",
            request_payload=body,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu=menu,
            action="create",
            before_state=body,
            coro_fn=lambda: client.put(f"/{menu}", json_data=body),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, f"/{menu}")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="PPPOE_SERVER_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint=f"/rest/{menu}",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/pppoe-servers/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_pppoe_server(
    router_id: uuid.UUID,
    item_id: str,
    payload: PppoeServerUpdateRequest,
    claims: dict[str, Any] = Depends(require_roles(*_PPP_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica un servidor concentrador PPPoE existente bajo Safe Mode."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data = _build_pppoe_server_patch_data(payload)

    menu = "interface/pppoe-server/server"
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar servidor PPPoE ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/{menu}/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/{menu}/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu=menu,
            action="update",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/{menu}/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, f"/{menu}")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="PPPOE_SERVER_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/{menu}/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.delete("/pppoe-servers/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def delete_pppoe_server(
    router_id: uuid.UUID,
    item_id: str,
    claims: dict[str, Any] = Depends(require_roles(*_PPP_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Elimina una instancia de servidor concentrador PPPoE bajo Safe Mode."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    menu = "interface/pppoe-server/server"
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar servidor PPPoE ({item_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/{menu}/{item_id}",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/{menu}/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu=menu,
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.delete(f"/{menu}/{item_id}"),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, f"/{menu}")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="PPPOE_SERVER_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/{menu}/{item_id}",
        before_state=before if isinstance(before, dict) else {".id": item_id},
    )
    return res


@router.get("/ipsec/active-peers", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_ipsec_peers(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista túneles IPsec activos."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/ip/ipsec/active-peers", client, refresh)
