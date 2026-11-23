# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints WebFig Capa 1: Direccionamiento IPv4/IPv6, Rutas ECMP, ARP, Pools, DHCP, DNS y Servicios."""

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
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
from src.mikrotik.client import MikrotikApiError, MikrotikRestClient
from src.models.core import SystemRoleEnum
from src.models.operations import CriticalActionTypeEnum
from src.redis_layer.client import get_redis_client
from src.schemas.webfig_l1_net import (
    DhcpClientCreateRequest,
    DhcpClientUpdateRequest,
    DhcpLeaseCreateRequest,
    DhcpLeaseUpdateRequest,
    DhcpNetworkCreateRequest,
    DhcpNetworkUpdateRequest,
    DhcpServerCreateRequest,
    DhcpServerUpdateRequest,
    DnsSettingsUpdateRequest,
    DnsStaticCreateRequest,
    DnsStaticUpdateRequest,
    IpAddressCreateRequest,
    IpAddressUpdateRequest,
    IpArpCreateRequest,
    IpArpUpdateRequest,
    IpPoolCreateRequest,
    IpPoolUpdateRequest,
    IpRouteCreateRequest,
    IpRouteUpdateRequest,
    IpServiceUpdateRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/routers/{router_id}/webfig/ip", tags=["WebFig IP"])


async def _verify_anti_suicide_rule(
    client: MikrotikRestClient,
    item_id: str,
    payload: IpServiceUpdateRequest,
) -> None:
    svc_data = await client.get(f"/ip/service/{item_id}")
    if not isinstance(svc_data, dict):
        return
    name = str(svc_data.get("name", "")).strip().lower()
    if name == "www-ssl":
        if payload.disabled is True or (payload.port is not None and payload.port != svc_data.get("port")):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Operación bloqueada: No puedes deshabilitar el servicio www-ssl a través del cual RoSGrid administra este MikroTik.",
            )


# ============================================================================
# IP ADDRESSES
# ============================================================================


@router.get("/addresses", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_ip_addresses(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista direcciones IP configuradas en el router."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/ip/address", client, refresh)


@router.post(
    "/addresses",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def create_ip_address(
    router_id: uuid.UUID,
    payload: IpAddressCreateRequest,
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
    """Asigna una nueva dirección IP a una interfaz bajo Safe Mode."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body: dict[str, Any] = {
        "address": payload.address,
        "interface": payload.interface,
        "disabled": payload.disabled,
    }
    if payload.network:
        body["network"] = payload.network
    if payload.comment:
        body["comment"] = payload.comment
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear dirección IP {payload.address} en {payload.interface}",
            ros_rest_method="PUT",
            ros_rest_path="/ip/address",
            request_payload=body,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="ip/address",
            action="create",
            before_state=body,
            coro_fn=lambda: client.put("/ip/address", json_data=body),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/address")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IP_ADDRESS_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/ip/address",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/addresses/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_ip_address(
    router_id: uuid.UUID,
    item_id: str,
    payload: IpAddressUpdateRequest,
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
    """Modifica una dirección IP existente bajo Safe Mode."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data: dict[str, Any] = {}
    if payload.address:
        patch_data["address"] = payload.address
    if payload.network:
        patch_data["network"] = payload.network
    if payload.interface:
        patch_data["interface"] = payload.interface
    if payload.disabled is not None:
        patch_data["disabled"] = payload.disabled
    if payload.comment is not None:
        patch_data["comment"] = payload.comment

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar dirección IP ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/ip/address/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ip/address/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ip/address",
            action="set",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/ip/address/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/address")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IP_ADDRESS_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/ip/address/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.delete("/addresses/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def delete_ip_address(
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
    """Elimina una dirección IP existente bajo Safe Mode."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar dirección IP ({item_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/ip/address/{item_id}",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ip/address/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ip/address",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.delete(f"/ip/address/{item_id}"),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/address")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IP_ADDRESS_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/ip/address/{item_id}",
        before_state=before if isinstance(before, dict) else {".id": item_id},
    )
    return res


# ============================================================================
# IP ROUTES (ECMP SUPPORT)
# ============================================================================


@router.get("/routes", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_routes(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista la tabla de enrutamiento IPv4 del router."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/ip/route", client, refresh)


@router.post(
    "/routes",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def create_route(
    router_id: uuid.UUID,
    payload: IpRouteCreateRequest,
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
    """Crea una ruta estática o balanceada ECMP bajo Safe Mode."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body: dict[str, Any] = {
        "dst-address": payload.dst_address,
        "gateway": payload.gateway,
        "distance": payload.distance,
        "routing-table": payload.routing_table,
        "disabled": payload.disabled,
    }
    if payload.check_gateway:
        body["check-gateway"] = payload.check_gateway
    if payload.comment:
        body["comment"] = payload.comment
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear ruta IP {payload.dst_address} -> {payload.gateway}",
            ros_rest_method="PUT",
            ros_rest_path="/ip/route",
            request_payload=body,
            action_type=CriticalActionTypeEnum.ROUTING_BGP_OSPF_DEFAULT_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="ip/route",
            action="create",
            before_state=body,
            coro_fn=lambda: client.put("/ip/route", json_data=body),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/route")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IP_ROUTE_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/ip/route",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/routes/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_route(
    router_id: uuid.UUID,
    item_id: str,
    payload: IpRouteUpdateRequest,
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
    """Modifica una ruta existente bajo Safe Mode."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data: dict[str, Any] = {}
    if payload.dst_address:
        patch_data["dst-address"] = payload.dst_address
    if payload.gateway:
        patch_data["gateway"] = payload.gateway
    if payload.distance is not None:
        patch_data["distance"] = payload.distance
    if payload.routing_table:
        patch_data["routing-table"] = payload.routing_table
    if payload.check_gateway is not None:
        patch_data["check-gateway"] = payload.check_gateway
    if payload.disabled is not None:
        patch_data["disabled"] = payload.disabled
    if payload.comment is not None:
        patch_data["comment"] = payload.comment

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar ruta IP ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/ip/route/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.ROUTING_BGP_OSPF_DEFAULT_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ip/route/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ip/route",
            action="set",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/ip/route/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/route")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IP_ROUTE_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/ip/route/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.delete("/routes/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def delete_route(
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
    """Elimina una ruta bajo Safe Mode."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar ruta IP ({item_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/ip/route/{item_id}",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.ROUTING_BGP_OSPF_DEFAULT_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ip/route/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ip/route",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.delete(f"/ip/route/{item_id}"),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/route")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IP_ROUTE_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/ip/route/{item_id}",
        before_state=before if isinstance(before, dict) else {".id": item_id},
    )
    return res


# ============================================================================
# ARP TABLE
# ============================================================================


@router.get("/arp", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_arp(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista la tabla ARP del router."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/ip/arp", client, refresh)


@router.post(
    "/arp",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def create_arp(
    router_id: uuid.UUID,
    payload: IpArpCreateRequest,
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
    """Crea un amarre ARP estático."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body: dict[str, Any] = {
        "address": payload.address,
        "mac-address": payload.mac_address,
        "interface": payload.interface,
    }
    if payload.comment:
        body["comment"] = payload.comment
    async with client:
        res = await client.put("/ip/arp", json_data=body)
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/arp")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IP_ARP_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/ip/arp",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/arp/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_arp(
    router_id: uuid.UUID,
    item_id: str,
    payload: IpArpUpdateRequest,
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
    """Modifica una entrada ARP estática existente."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data: dict[str, Any] = {}
    if payload.address is not None:
        patch_data["address"] = payload.address
    if payload.mac_address is not None:
        patch_data["mac-address"] = payload.mac_address
    if payload.interface is not None:
        patch_data["interface"] = payload.interface
    if payload.disabled is not None:
        patch_data["disabled"] = payload.disabled
    if payload.comment is not None:
        patch_data["comment"] = payload.comment
    async with client:
        res = await client.patch(f"/ip/arp/{item_id}", json_data=patch_data)
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/arp")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IP_ARP_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/ip/arp/{item_id}",
        after_state=patch_data,
    )
    return res


@router.delete("/arp/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def delete_arp(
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
    """Limpia o elimina una entrada ARP."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        res = await client.delete(f"/ip/arp/{item_id}")
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/arp")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IP_ARP_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/ip/arp/{item_id}",
        before_state={".id": item_id},
    )
    return res


# ============================================================================
# IP POOLS
# ============================================================================


@router.get("/pools", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_pools(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista pools de direcciones IP."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/ip/pool", client, refresh)


@router.post(
    "/pools",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def create_pool(
    router_id: uuid.UUID,
    payload: IpPoolCreateRequest,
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
    """Crea o actualiza de forma idempotente un pool de direcciones IP."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body: dict[str, Any] = {"name": payload.name, "ranges": payload.ranges}
    if payload.next_pool:
        body["next-pool"] = payload.next_pool

    async def _upsert_pool() -> Any:
        try:
            return await client.put("/ip/pool", json_data=body)
        except MikrotikApiError:
            existing_pools = await client.get("/ip/pool")
            existing = (
                next(
                    (
                        p
                        for p in existing_pools
                        if isinstance(p, dict) and p.get("name") == payload.name and p.get(".id")
                    ),
                    None,
                )
                if isinstance(existing_pools, list)
                else None
            )
            if existing is None:
                raise
            return await client.patch(f"/ip/pool/{existing['.id']}", json_data=body)

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear/actualizar IP Pool '{payload.name}' ({payload.ranges})",
            ros_rest_method="PUT",
            ros_rest_path="/ip/pool",
            request_payload=body,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="ip/pool",
            action="create",
            before_state=body,
            coro_fn=_upsert_pool,
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/pool")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IP_POOL_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/ip/pool",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/pools/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_pool(
    router_id: uuid.UUID,
    item_id: str,
    payload: IpPoolUpdateRequest,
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
    """Modifica los rangos, nombre o next-pool de un pool IP existente."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data: dict[str, Any] = {}
    if payload.name is not None:
        patch_data["name"] = payload.name
    if payload.ranges is not None:
        patch_data["ranges"] = payload.ranges
    if payload.next_pool is not None:
        patch_data["next-pool"] = payload.next_pool
    if payload.comment is not None:
        patch_data["comment"] = payload.comment

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar IP Pool ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/ip/pool/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ip/pool/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ip/pool",
            action="update",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/ip/pool/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/pool")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IP_POOL_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/ip/pool/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.delete("/pools/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def delete_pool(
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
    """Elimina un pool de conexiones IP bajo Safe Mode."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar IP Pool ({item_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/ip/pool/{item_id}",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ip/pool/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ip/pool",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.delete(f"/ip/pool/{item_id}"),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/pool")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IP_POOL_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/ip/pool/{item_id}",
        before_state=before if isinstance(before, dict) else {".id": item_id},
    )
    return res


# ============================================================================
# DHCP SERVER LEASES
# ============================================================================


@router.get("/dhcp-server/leases", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_dhcp_leases(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista concesiones de clientes DHCP."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/ip/dhcp-server/lease", client, refresh)


@router.post(
    "/dhcp-server/leases",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def create_dhcp_lease(
    router_id: uuid.UUID,
    payload: DhcpLeaseCreateRequest,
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
    """Crea una reservación DHCP estática en el router bajo Safe Mode."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body: dict[str, Any] = {
        "address": payload.address,
        "mac-address": payload.mac_address,
        "server": payload.server or "all",
        "disabled": payload.disabled,
    }
    if payload.rate_limit:
        body["rate-limit"] = payload.rate_limit
    if payload.comment:
        body["comment"] = payload.comment

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear DHCP Lease estático {payload.address} ({payload.mac_address})",
            ros_rest_method="PUT",
            ros_rest_path="/ip/dhcp-server/lease",
            request_payload=body,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="ip/dhcp-server/lease",
            action="create",
            before_state=body,
            coro_fn=lambda: client.put("/ip/dhcp-server/lease", json_data=body),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/dhcp-server/lease")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="DHCP_LEASE_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/ip/dhcp-server/lease",
        after_state=body,
        status_code=201,
    )
    return res


@router.post(
    "/dhcp-server/leases/{item_id}/make-static",
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def make_dhcp_lease_static(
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
    """Convierte un lease DHCP dinámico en reservación estática."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        res = await client.post("/ip/dhcp-server/lease/make-static", json_data={"numbers": item_id})
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/dhcp-server/lease")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="DHCP_LEASE_MADE_STATIC",
        ros_rest_method="POST",
        ros_rest_endpoint="/rest/ip/dhcp-server/lease/make-static",
        after_state={"numbers": item_id},
    )
    return res


@router.patch("/dhcp-server/leases/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_dhcp_lease(
    router_id: uuid.UUID,
    item_id: str,
    payload: DhcpLeaseUpdateRequest,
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
    """Modifica una reservación estática DHCP."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data: dict[str, Any] = {}
    if payload.address:
        patch_data["address"] = payload.address
    if payload.mac_address:
        patch_data["mac-address"] = payload.mac_address
    if payload.server:
        patch_data["server"] = payload.server
    if payload.rate_limit is not None:
        patch_data["rate-limit"] = payload.rate_limit
    if payload.comment is not None:
        patch_data["comment"] = payload.comment
    if payload.disabled is not None:
        patch_data["disabled"] = payload.disabled
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar DHCP Lease ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/ip/dhcp-server/lease/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ip/dhcp-server/lease/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ip/dhcp-server/lease",
            action="set",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/ip/dhcp-server/lease/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/dhcp-server/lease")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="DHCP_LEASE_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/ip/dhcp-server/lease/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.delete("/dhcp-server/leases/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def delete_dhcp_lease(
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
    """Libera o elimina una concesión DHCP."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar DHCP Lease ({item_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/ip/dhcp-server/lease/{item_id}",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ip/dhcp-server/lease/{item_id}")
        await execute_safe_mutation(
            client=client,
            menu="ip/dhcp-server/lease",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.delete(f"/ip/dhcp-server/lease/{item_id}"),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/dhcp-server/lease")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="DHCP_LEASE_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/ip/dhcp-server/lease/{item_id}",
        before_state=before if isinstance(before, dict) else {".id": item_id},
    )
    return {}


# ============================================================================
# DHCP SERVERS & NETWORKS
# ============================================================================


@router.get("/dhcp-servers", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_dhcp_servers(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista servidores DHCP configurados en el router."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/ip/dhcp-server", client, refresh)


@router.post(
    "/dhcp-servers",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def create_dhcp_server(
    router_id: uuid.UUID,
    payload: DhcpServerCreateRequest,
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
    """Crea o actualiza de forma idempotente una instancia de servidor DHCP en una interfaz."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body: dict[str, Any] = {
        "name": payload.name,
        "interface": payload.interface,
        "address-pool": payload.address_pool,
        "lease-time": payload.lease_time,
        "disabled": payload.disabled,
    }
    if payload.comment:
        body["comment"] = payload.comment

    async def _upsert_server() -> Any:
        try:
            return await client.put("/ip/dhcp-server", json_data=body)
        except MikrotikApiError:
            existing_srvs = await client.get("/ip/dhcp-server")
            existing = (
                next(
                    (
                        s
                        for s in existing_srvs
                        if isinstance(s, dict)
                        and s.get(".id")
                        and (s.get("name") == payload.name or s.get("interface") == payload.interface)
                    ),
                    None,
                )
                if isinstance(existing_srvs, list)
                else None
            )
            if existing is None:
                raise
            return await client.patch(f"/ip/dhcp-server/{existing['.id']}", json_data=body)

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear/actualizar servidor DHCP '{payload.name}' en {payload.interface}",
            ros_rest_method="PUT",
            ros_rest_path="/ip/dhcp-server",
            request_payload=body,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="ip/dhcp-server",
            action="create",
            before_state=body,
            coro_fn=_upsert_server,
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/dhcp-server")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="DHCP_SERVER_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/ip/dhcp-server",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/dhcp-servers/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_dhcp_server(
    router_id: uuid.UUID,
    item_id: str,
    payload: DhcpServerUpdateRequest,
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
    """Actualiza configuración de un servidor DHCP."""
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
    if payload.comment is not None:
        patch_data["comment"] = payload.comment
    if payload.disabled is not None:
        patch_data["disabled"] = payload.disabled

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar servidor DHCP ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/ip/dhcp-server/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ip/dhcp-server/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ip/dhcp-server",
            action="update",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/ip/dhcp-server/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/dhcp-server")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="DHCP_SERVER_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/ip/dhcp-server/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.delete("/dhcp-servers/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def delete_dhcp_server(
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
    """Elimina una instancia de servidor DHCP."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar servidor DHCP ({item_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/ip/dhcp-server/{item_id}",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ip/dhcp-server/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ip/dhcp-server",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.delete(f"/ip/dhcp-server/{item_id}"),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/dhcp-server")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="DHCP_SERVER_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/ip/dhcp-server/{item_id}",
        before_state=before if isinstance(before, dict) else {".id": item_id},
    )
    return res


@router.get("/dhcp-server/networks", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_dhcp_networks(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista las redes DHCP configuradas."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/ip/dhcp-server/network", client, refresh)


@router.post(
    "/dhcp-server/networks",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def create_dhcp_network(
    router_id: uuid.UUID,
    payload: DhcpNetworkCreateRequest,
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
    """Crea o actualiza de forma idempotente una red para el servidor DHCP."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body: dict[str, Any] = {"address": payload.address}
    if payload.gateway:
        body["gateway"] = payload.gateway
    if payload.dns_server:
        body["dns-server"] = payload.dns_server
    if payload.domain:
        body["domain"] = payload.domain
    if payload.ntp_server:
        body["ntp-server"] = payload.ntp_server
    if payload.comment:
        body["comment"] = payload.comment

    async def _upsert_network() -> Any:
        try:
            return await client.put("/ip/dhcp-server/network", json_data=body)
        except MikrotikApiError:
            existing_nets = await client.get("/ip/dhcp-server/network")
            existing = (
                next(
                    (
                        n
                        for n in existing_nets
                        if isinstance(n, dict) and n.get("address") == payload.address and n.get(".id")
                    ),
                    None,
                )
                if isinstance(existing_nets, list)
                else None
            )
            if existing is None:
                raise
            patch_body = {k: v for k, v in body.items() if k != "address"}
            return await client.patch(f"/ip/dhcp-server/network/{existing['.id']}", json_data=patch_body)

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear/actualizar red DHCP '{payload.address}'",
            ros_rest_method="PUT",
            ros_rest_path="/ip/dhcp-server/network",
            request_payload=body,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="ip/dhcp-server/network",
            action="create",
            before_state=body,
            coro_fn=_upsert_network,
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/dhcp-server/network")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="DHCP_NETWORK_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/ip/dhcp-server/network",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/dhcp-server/networks/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_dhcp_network(
    router_id: uuid.UUID,
    item_id: str,
    payload: DhcpNetworkUpdateRequest,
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
    """Modifica una red existente del servidor DHCP."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data: dict[str, Any] = {}
    if payload.address is not None:
        patch_data["address"] = payload.address
    if payload.gateway is not None:
        patch_data["gateway"] = payload.gateway
    if payload.dns_server is not None:
        patch_data["dns-server"] = payload.dns_server
    if payload.domain is not None:
        patch_data["domain"] = payload.domain
    if payload.ntp_server is not None:
        patch_data["ntp-server"] = payload.ntp_server
    if payload.comment is not None:
        patch_data["comment"] = payload.comment

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar red DHCP ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/ip/dhcp-server/network/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ip/dhcp-server/network/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ip/dhcp-server/network",
            action="update",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/ip/dhcp-server/network/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/dhcp-server/network")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="DHCP_NETWORK_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/ip/dhcp-server/network/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.delete("/dhcp-server/networks/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def delete_dhcp_network(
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
    """Elimina una subred del servidor DHCP."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar red DHCP ({item_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/ip/dhcp-server/network/{item_id}",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ip/dhcp-server/network/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ip/dhcp-server/network",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.delete(f"/ip/dhcp-server/network/{item_id}"),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/dhcp-server/network")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="DHCP_NETWORK_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/ip/dhcp-server/network/{item_id}",
        before_state=before if isinstance(before, dict) else {".id": item_id},
    )
    return res


# ============================================================================
# DHCP CLIENTS (WAN)
# ============================================================================


@router.get("/dhcp-clients", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_dhcp_clients(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista clientes DHCP WAN configurados."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/ip/dhcp-client", client, refresh)


@router.post(
    "/dhcp-clients",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def create_dhcp_client(
    router_id: uuid.UUID,
    payload: DhcpClientCreateRequest,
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
    """Crea un nuevo cliente DHCP en una interfaz WAN."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body: dict[str, Any] = {
        "interface": payload.interface,
        "add-default-route": "yes" if payload.add_default_route else "no",
        "use-peer-dns": "yes" if payload.use_peer_dns else "no",
        "use-peer-ntp": "yes" if payload.use_peer_ntp else "no",
        "disabled": payload.disabled,
    }
    if payload.comment:
        body["comment"] = payload.comment

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear DHCP Client WAN en {payload.interface}",
            ros_rest_method="PUT",
            ros_rest_path="/ip/dhcp-client",
            request_payload=body,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="ip/dhcp-client",
            action="create",
            before_state=body,
            coro_fn=lambda: client.put("/ip/dhcp-client", json_data=body),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/dhcp-client")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="DHCP_CLIENT_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/ip/dhcp-client",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/dhcp-clients/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_dhcp_client(
    router_id: uuid.UUID,
    item_id: str,
    payload: DhcpClientUpdateRequest,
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
    """Modifica opciones de un cliente DHCP WAN."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data: dict[str, Any] = {}
    if payload.interface is not None:
        patch_data["interface"] = payload.interface
    if payload.add_default_route is not None:
        patch_data["add-default-route"] = "yes" if payload.add_default_route else "no"
    if payload.use_peer_dns is not None:
        patch_data["use-peer-dns"] = "yes" if payload.use_peer_dns else "no"
    if payload.use_peer_ntp is not None:
        patch_data["use-peer-ntp"] = "yes" if payload.use_peer_ntp else "no"
    if payload.default_route_distance is not None:
        patch_data["default-route-distance"] = payload.default_route_distance
    if payload.disabled is not None:
        patch_data["disabled"] = payload.disabled
    if payload.comment is not None:
        patch_data["comment"] = payload.comment

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar DHCP Client WAN ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/ip/dhcp-client/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ip/dhcp-client/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ip/dhcp-client",
            action="update",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/ip/dhcp-client/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/dhcp-client")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="DHCP_CLIENT_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/ip/dhcp-client/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.delete("/dhcp-clients/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def delete_dhcp_client(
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
    """Elimina un cliente DHCP WAN."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar DHCP Client WAN ({item_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/ip/dhcp-client/{item_id}",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ip/dhcp-client/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ip/dhcp-client",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.delete(f"/ip/dhcp-client/{item_id}"),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/dhcp-client")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="DHCP_CLIENT_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/ip/dhcp-client/{item_id}",
        before_state=before if isinstance(before, dict) else {".id": item_id},
    )
    return res


@router.post("/dhcp-clients/{item_id}/renew", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def renew_dhcp_client(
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
    """Renueva concesión WAN del cliente DHCP."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        res = await client.post("/ip/dhcp-client/renew", json_data={"numbers": item_id})
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/dhcp-client")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="DHCP_CLIENT_RENEWED",
        ros_rest_method="POST",
        ros_rest_endpoint="/rest/ip/dhcp-client/renew",
        after_state={"numbers": item_id},
    )
    return res


@router.post("/dhcp-clients/{item_id}/release", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def release_dhcp_client(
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
    """Libera concesión WAN del cliente DHCP."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        res = await client.post("/ip/dhcp-client/release", json_data={"numbers": item_id})
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/dhcp-client")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="DHCP_CLIENT_RELEASED",
        ros_rest_method="POST",
        ros_rest_endpoint="/rest/ip/dhcp-client/release",
        after_state={"numbers": item_id},
    )
    return res


# ============================================================================
# DNS & NEIGHBORS
# ============================================================================


@router.get("/dns", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def get_dns_info(
    router_id: uuid.UUID,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Consulta configuración DNS y registros estáticos del MikroTik."""
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        dns_config = await client.get("/ip/dns")
        static_records = await client.get("/ip/dns/static")
        return {
            "config": dns_config if isinstance(dns_config, dict) else {},
            "static_records": static_records if isinstance(static_records, list) else [],
        }


@router.patch("/dns", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
@router.post("/dns/set", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_dns_settings(
    router_id: uuid.UUID,
    payload: DnsSettingsUpdateRequest,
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
    """Actualiza los parámetros globales del resolver DNS del router (menú singleton /ip/dns/set)."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data: dict[str, Any] = {}
    if payload.servers is not None:
        patch_data["servers"] = payload.servers
    if payload.allow_remote_requests is not None:
        patch_data["allow-remote-requests"] = "yes" if payload.allow_remote_requests else "no"
    if payload.max_udp_packet_size is not None:
        patch_data["max-udp-packet-size"] = payload.max_udp_packet_size
    if payload.cache_size is not None:
        patch_data["cache-size"] = payload.cache_size
    if payload.cache_max_ttl is not None:
        patch_data["cache-max-ttl"] = payload.cache_max_ttl
    if payload.use_doh_server is not None:
        patch_data["use-doh-server"] = payload.use_doh_server
    if payload.verify_doh_cert is not None:
        patch_data["verify-doh-cert"] = "yes" if payload.verify_doh_cert else "no"

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary="Actualizar configuración DNS del router",
            ros_rest_method="POST",
            ros_rest_path="/ip/dns/set",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get("/ip/dns")
        res = await execute_safe_mutation(
            client=client,
            menu="ip/dns",
            action="set",
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.post("/ip/dns/set", json_data=patch_data),
        )
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IP_DNS_SETTINGS_UPDATED",
        ros_rest_method="POST",
        ros_rest_endpoint="/rest/ip/dns/set",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.post(
    "/dns/static",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def create_dns_static(
    router_id: uuid.UUID,
    payload: DnsStaticCreateRequest,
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
    """Crea un registro DNS estático local en el router."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body: dict[str, Any] = {
        "name": payload.name,
        "type": payload.type,
        "ttl": payload.ttl,
        "disabled": payload.disabled,
    }
    if payload.address:
        body["address"] = payload.address
    if payload.cname:
        body["cname"] = payload.cname
    if payload.comment:
        body["comment"] = payload.comment

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear registro DNS estático '{payload.name}'",
            ros_rest_method="PUT",
            ros_rest_path="/ip/dns/static",
            request_payload=body,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="ip/dns/static",
            action="create",
            before_state=body,
            coro_fn=lambda: client.put("/ip/dns/static", json_data=body),
        )
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IP_DNS_STATIC_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/ip/dns/static",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/dns/static/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_dns_static(
    router_id: uuid.UUID,
    item_id: str,
    payload: DnsStaticUpdateRequest,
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
    """Modifica un registro DNS estático existente."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data: dict[str, Any] = {}
    if payload.name is not None:
        patch_data["name"] = payload.name
    if payload.address is not None:
        patch_data["address"] = payload.address
    if payload.cname is not None:
        patch_data["cname"] = payload.cname
    if payload.type is not None:
        patch_data["type"] = payload.type
    if payload.ttl is not None:
        patch_data["ttl"] = payload.ttl
    if payload.disabled is not None:
        patch_data["disabled"] = payload.disabled
    if payload.comment is not None:
        patch_data["comment"] = payload.comment

    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar registro DNS estático ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/ip/dns/static/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ip/dns/static/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ip/dns/static",
            action="update",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/ip/dns/static/{item_id}", json_data=patch_data),
        )
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IP_DNS_STATIC_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/ip/dns/static/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.delete("/dns/static/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def delete_dns_static(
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
    """Elimina un registro DNS estático."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar registro DNS estático ({item_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/ip/dns/static/{item_id}",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ip/dns/static/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ip/dns/static",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.delete(f"/ip/dns/static/{item_id}"),
        )
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IP_DNS_STATIC_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/ip/dns/static/{item_id}",
        before_state=before if isinstance(before, dict) else {".id": item_id},
    )
    return res


@router.post("/dns/flush-cache", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def flush_dns_cache(
    router_id: uuid.UUID,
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
    """Vacía la caché DNS del router."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        res = await client.post("/ip/dns/cache/flush")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IP_DNS_CACHE_FLUSHED",
        ros_rest_method="POST",
        ros_rest_endpoint="/rest/ip/dns/cache/flush",
    )
    return res


@router.get("/neighbors", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_neighbors(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Descubre equipos vecinos conectados mediante MNDP/CDP/LLDP."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/ip/neighbor", client, refresh)


# ============================================================================
# IP SERVICES (CON REGLA ANTI-SUICIDIO)
# ============================================================================


@router.get("/services", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_services(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista servicios activos del router (www-ssl, winbox, ssh, api, etc.)."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/ip/service", client, refresh)


@router.patch("/services/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_service(
    router_id: uuid.UUID,
    item_id: str,
    payload: IpServiceUpdateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica puerto o IPs permitidas de un servicio con regla anti-suicidio en www-ssl y Maker-Checker."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data: dict[str, Any] = {}
    if payload.port is not None:
        patch_data["port"] = payload.port
    if payload.address is not None:
        patch_data["address"] = payload.address
    if payload.disabled is not None:
        patch_data["disabled"] = payload.disabled

    async with client:
        await _verify_anti_suicide_rule(client, item_id, payload)
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar servicio de gestión IP ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/ip/service/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/ip/service/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="ip/service",
            action="set",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/ip/service/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/ip/service")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="IP_SERVICE_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/ip/service/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res
