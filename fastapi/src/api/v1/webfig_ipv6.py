# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints WebFig Capa 1: Pila Dual IPv6, DHCPv6-PD, Pools y Descubrimiento NDP."""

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
from src.schemas.webfig_l1_net import (
    Ipv6AddressCreateRequest,
    Ipv6AddressUpdateRequest,
    Ipv6DhcpClientCreateRequest,
    Ipv6DhcpClientUpdateRequest,
    Ipv6DhcpServerCreateRequest,
    Ipv6DhcpServerUpdateRequest,
    Ipv6PoolCreateRequest,
    Ipv6PoolUpdateRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/routers/{router_id}/webfig/ipv6", tags=["WebFig IPv6"])


# ============================================================================
# IPv6 ADDRESSES
# ============================================================================


@router.get("/addresses", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_ipv6_addresses(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista direcciones IPv6 configuradas o aprendidas por SLAAC."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/ipv6/address", client, refresh)


@router.post(
    "/addresses",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def create_ipv6_address(
    router_id: uuid.UUID,
    payload: Ipv6AddressCreateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Asigna una dirección IPv6 estática o activa EUI-64 en una interfaz."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body: dict[str, Any] = {
        "address": payload.address,
        "interface": payload.interface,
        "advertise": "yes" if payload.advertise else "no",
        "eui-64": "yes" if payload.eui_64 else "no",
        "disabled": payload.disabled,
    }
    if payload.comment:
        body["comment"] = payload.comment

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear dirección IPv6 {payload.address} en {payload.interface}",
            ros_rest_method="PUT",
            ros_rest_path="/ipv6/address",
            request_payload=body,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="ipv6/address",
            action="create",
            before_state=body,
            coro_fn=lambda: client.put("/ipv6/address", json_data=body),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ipv6/address")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IPV6_ADDRESS_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/ipv6/address",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/addresses/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_ipv6_address(
    router_id: uuid.UUID,
    item_id: str,
    payload: Ipv6AddressUpdateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica una dirección IPv6 existente bajo Safe Mode."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data: dict[str, Any] = {}
    if payload.address is not None:
        patch_data["address"] = payload.address
    if payload.interface is not None:
        patch_data["interface"] = payload.interface
    if payload.advertise is not None:
        patch_data["advertise"] = "yes" if payload.advertise else "no"
    if payload.eui_64 is not None:
        patch_data["eui-64"] = "yes" if payload.eui_64 else "no"
    if payload.disabled is not None:
        patch_data["disabled"] = payload.disabled
    if payload.comment is not None:
        patch_data["comment"] = payload.comment

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar dirección IPv6 ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/ipv6/address/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ipv6/address/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ipv6/address",
            action="update",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/ipv6/address/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ipv6/address")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IPV6_ADDRESS_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/ipv6/address/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.delete("/addresses/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def delete_ipv6_address(
    router_id: uuid.UUID,
    item_id: str,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Elimina una dirección IPv6."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar dirección IPv6 ({item_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/ipv6/address/{item_id}",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ipv6/address/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ipv6/address",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.delete(f"/ipv6/address/{item_id}"),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ipv6/address")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IPV6_ADDRESS_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/ipv6/address/{item_id}",
        before_state=before if isinstance(before, dict) else {".id": item_id},
    )
    return res


# ============================================================================
# DHCPv6 CLIENT & PREFIX DELEGATION (PD)
# ============================================================================


@router.get("/dhcp-clients", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_ipv6_dhcp_clients(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista clientes DHCPv6 configurados para solicitud de prefijo WAN."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/ipv6/dhcp-client", client, refresh)


@router.post(
    "/dhcp-clients",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def create_ipv6_dhcp_client(
    router_id: uuid.UUID,
    payload: Ipv6DhcpClientCreateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Crea un cliente DHCPv6 solicitando prefijo (PD) al proveedor."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body: dict[str, Any] = {
        "interface": payload.interface,
        "request": payload.request,
        "pool-prefix-length": payload.pool_prefix_length,
        "add-default-route": "yes" if payload.add_default_route else "no",
        "disabled": payload.disabled,
    }
    if payload.pool_name:
        body["pool-name"] = payload.pool_name
    if payload.comment:
        body["comment"] = payload.comment

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear cliente DHCPv6 en {payload.interface}",
            ros_rest_method="PUT",
            ros_rest_path="/ipv6/dhcp-client",
            request_payload=body,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="ipv6/dhcp-client",
            action="create",
            before_state=body,
            coro_fn=lambda: client.put("/ipv6/dhcp-client", json_data=body),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ipv6/dhcp-client")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IPV6_DHCP_CLIENT_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/ipv6/dhcp-client",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/dhcp-clients/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_ipv6_dhcp_client(
    router_id: uuid.UUID,
    item_id: str,
    payload: Ipv6DhcpClientUpdateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica opciones de un cliente DHCPv6 WAN bajo Safe Mode."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data: dict[str, Any] = {}
    if payload.interface is not None:
        patch_data["interface"] = payload.interface
    if payload.request is not None:
        patch_data["request"] = payload.request
    if payload.pool_name is not None:
        patch_data["pool-name"] = payload.pool_name
    if payload.pool_prefix_length is not None:
        patch_data["pool-prefix-length"] = payload.pool_prefix_length
    if payload.add_default_route is not None:
        patch_data["add-default-route"] = "yes" if payload.add_default_route else "no"
    if payload.use_peer_dns is not None:
        patch_data["use-peer-dns"] = "yes" if payload.use_peer_dns else "no"
    if payload.disabled is not None:
        patch_data["disabled"] = payload.disabled
    if payload.comment is not None:
        patch_data["comment"] = payload.comment

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar cliente DHCPv6 ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/ipv6/dhcp-client/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ipv6/dhcp-client/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ipv6/dhcp-client",
            action="update",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/ipv6/dhcp-client/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ipv6/dhcp-client")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IPV6_DHCP_CLIENT_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/ipv6/dhcp-client/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.delete("/dhcp-clients/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def delete_ipv6_dhcp_client(
    router_id: uuid.UUID,
    item_id: str,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Elimina una instancia de cliente DHCPv6."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar cliente DHCPv6 ({item_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/ipv6/dhcp-client/{item_id}",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ipv6/dhcp-client/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ipv6/dhcp-client",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.delete(f"/ipv6/dhcp-client/{item_id}"),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ipv6/dhcp-client")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IPV6_DHCP_CLIENT_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/ipv6/dhcp-client/{item_id}",
        before_state=before if isinstance(before, dict) else {".id": item_id},
    )
    return res


# ============================================================================
# DHCPv6 SERVER
# ============================================================================


@router.get("/dhcp-servers", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_ipv6_dhcp_servers(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista servidores DHCPv6 activos."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/ipv6/dhcp-server", client, refresh)


@router.post(
    "/dhcp-servers",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def create_ipv6_dhcp_server(
    router_id: uuid.UUID,
    payload: Ipv6DhcpServerCreateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Crea un servidor DHCPv6 para delegación de prefijos LAN."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body: dict[str, Any] = {
        "name": payload.name,
        "interface": payload.interface,
        "address-pool": payload.address_pool,
        "lease-time": payload.lease_time,
        "disabled": payload.disabled,
    }
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear servidor DHCPv6 '{payload.name}'",
            ros_rest_method="PUT",
            ros_rest_path="/ipv6/dhcp-server",
            request_payload=body,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="ipv6/dhcp-server",
            action="create",
            before_state=body,
            coro_fn=lambda: client.put("/ipv6/dhcp-server", json_data=body),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ipv6/dhcp-server")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IPV6_DHCP_SERVER_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/ipv6/dhcp-server",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/dhcp-servers/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_ipv6_dhcp_server(
    router_id: uuid.UUID,
    item_id: str,
    payload: Ipv6DhcpServerUpdateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica un servidor DHCPv6 existente bajo Safe Mode."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data: dict[str, Any] = {}
    if payload.name is not None:
        patch_data["name"] = payload.name
    if payload.interface is not None:
        patch_data["interface"] = payload.interface
    if payload.address_pool is not None:
        patch_data["address-pool"] = payload.address_pool
    if payload.lease_time is not None:
        patch_data["lease-time"] = payload.lease_time
    if payload.disabled is not None:
        patch_data["disabled"] = payload.disabled
    if payload.comment is not None:
        patch_data["comment"] = payload.comment

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar servidor DHCPv6 ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/ipv6/dhcp-server/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ipv6/dhcp-server/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ipv6/dhcp-server",
            action="update",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/ipv6/dhcp-server/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ipv6/dhcp-server")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IPV6_DHCP_SERVER_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/ipv6/dhcp-server/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.delete("/dhcp-servers/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def delete_ipv6_dhcp_server(
    router_id: uuid.UUID,
    item_id: str,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Elimina una instancia de servidor DHCPv6."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar servidor DHCPv6 ({item_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/ipv6/dhcp-server/{item_id}",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ipv6/dhcp-server/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ipv6/dhcp-server",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.delete(f"/ipv6/dhcp-server/{item_id}"),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ipv6/dhcp-server")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IPV6_DHCP_SERVER_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/ipv6/dhcp-server/{item_id}",
        before_state=before if isinstance(before, dict) else {".id": item_id},
    )
    return res


# ============================================================================
# IPv6 POOLS
# ============================================================================


@router.get("/pools", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_ipv6_pools(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista pools de prefijos IPv6."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/ipv6/pool", client, refresh)


@router.post(
    "/pools",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def create_ipv6_pool(
    router_id: uuid.UUID,
    payload: Ipv6PoolCreateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Crea un nuevo pool de prefijos IPv6."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body: dict[str, Any] = {
        "name": payload.name,
        "prefix": payload.prefix,
        "prefix-length": payload.prefix_length,
    }
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear pool IPv6 '{payload.name}' ({payload.prefix})",
            ros_rest_method="PUT",
            ros_rest_path="/ipv6/pool",
            request_payload=body,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="ipv6/pool",
            action="create",
            before_state=body,
            coro_fn=lambda: client.put("/ipv6/pool", json_data=body),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ipv6/pool")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IPV6_POOL_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/ipv6/pool",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/pools/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_ipv6_pool(
    router_id: uuid.UUID,
    item_id: str,
    payload: Ipv6PoolUpdateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica un pool de prefijos IPv6 bajo Safe Mode."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data: dict[str, Any] = {}
    if payload.name is not None:
        patch_data["name"] = payload.name
    if payload.prefix is not None:
        patch_data["prefix"] = payload.prefix
    if payload.prefix_length is not None:
        patch_data["prefix-length"] = payload.prefix_length
    if payload.comment is not None:
        patch_data["comment"] = payload.comment

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar pool IPv6 ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/ipv6/pool/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ipv6/pool/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ipv6/pool",
            action="update",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/ipv6/pool/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ipv6/pool")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IPV6_POOL_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/ipv6/pool/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.delete("/pools/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def delete_ipv6_pool(
    router_id: uuid.UUID,
    item_id: str,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Elimina un pool IPv6."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar pool IPv6 ({item_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/ipv6/pool/{item_id}",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ipv6/pool/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ipv6/pool",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.delete(f"/ipv6/pool/{item_id}"),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ipv6/pool")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IPV6_POOL_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/ipv6/pool/{item_id}",
        before_state=before if isinstance(before, dict) else {".id": item_id},
    )
    return res


# ============================================================================
# IPv6 NEIGHBORS (NDP) & ROUTER ADVERTISEMENT (ND)
# ============================================================================


@router.get("/neighbors", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_ipv6_neighbors(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Descubre vecinos IPv6 en la red local mediante Neighbor Discovery Protocol."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/ipv6/neighbor", client, refresh)


@router.get("/nd", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_ipv6_nd_settings(
    router_id: uuid.UUID,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Consulta configuración de Neighbor Discovery (RA / SLAAC) en interfaces."""
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await client.get("/ipv6/nd")
