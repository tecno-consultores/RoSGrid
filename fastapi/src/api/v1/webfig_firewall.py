# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints WebFig Capa 1: Firewall (Filter, NAT, Mangle, RAW, Address-Lists, Connections y Move)."""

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
from src.core.dispatch_security import assert_no_reserved_internal_keys, validate_ros_item_id
from src.db.session import get_tenant_db_session
from src.mikrotik.safemode import validate_ros_attribute_key
from src.models.core import SystemRoleEnum
from src.models.operations import CriticalActionTypeEnum
from src.redis_layer.client import get_redis_client
from src.schemas.webfig_firewall import (
    AddressListCreateRequest,
    AddressListUpdateRequest,
    FirewallRuleCreateRequest,
    FirewallRuleMoveRequest,
    FirewallRuleUpdateRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/routers/{router_id}/webfig/firewall", tags=["WebFig Firewall"])

_VALID_PROTOS = {"ip", "ipv6"}
_VALID_TABLES = {"filter", "nat", "mangle", "raw"}
_RESERVED_FIREWALL_FIELDS = {"chain", "action", "disabled", ".id", "id"}


def _validate_firewall_params(proto: str, table_type: str) -> None:
    if proto not in _VALID_PROTOS:
        raise HTTPException(status_code=400, detail=f"Protocolo inválido: {proto}. Use 'ip' o 'ipv6'")
    if table_type not in _VALID_TABLES:
        raise HTTPException(
            status_code=400,
            detail=f"Tipo de tabla inválido: {table_type}. Use filter, nat, mangle o raw",
        )


def _check_input_chain_permission(chain: str | None, role: str) -> None:
    if chain and chain.lower() == "input":
        allowed = {
            SystemRoleEnum.SUPERADMIN_GLOBAL.value,
            SystemRoleEnum.TENANT_ADMIN.value,
            SystemRoleEnum.SUPERVISOR.value,
            SystemRoleEnum.SUPPORT_L3.value,
        }
        if role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Modificaciones en la cadena 'input' exigen rol SUPPORT_L3 o aprobación Maker-Checker",
            )


def _validate_extra_firewall_keys(extra_params: dict[str, Any]) -> None:
    """Valida claves dinámicas de extra_params contra inyección CLI RouterOS (REQ-003)."""
    for k in extra_params:
        if k.strip().lower() in _RESERVED_FIREWALL_FIELDS:
            continue
        try:
            validate_ros_attribute_key(k, field_name="extra_params")
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


def _build_firewall_patch_data(payload: FirewallRuleUpdateRequest) -> dict[str, Any]:
    assert_no_reserved_internal_keys(payload.extra_params, field_name="extra_params")
    _validate_extra_firewall_keys(payload.extra_params)
    mapping: dict[str, Any] = {
        "chain": payload.chain,
        "action": payload.action,
        "src-address": payload.src_address,
        "dst-address": payload.dst_address,
        "protocol": payload.protocol,
        "src-port": payload.src_port,
        "dst-port": payload.dst_port,
        "in-interface": payload.in_interface,
        "out-interface": payload.out_interface,
        "to-addresses": payload.to_addresses,
        "to-ports": payload.to_ports,
        "comment": payload.comment,
        "disabled": payload.disabled,
    }
    patch_data = {k: v for k, v in mapping.items() if v is not None}
    for k, v in payload.extra_params.items():
        if k.strip().lower() not in _RESERVED_FIREWALL_FIELDS:
            patch_data[k] = v
    return patch_data


# ============================================================================
# ADDRESS LISTS (registradas ANTES de /{proto}/{table_type} para evitar colisión)
# ============================================================================


@router.get(
    "/{proto}/address-lists", dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS", allow_read_only=True))]
)
@router.get(
    "/{proto}/address-list", dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS", allow_read_only=True))]
)
async def list_address_lists(
    router_id: uuid.UUID,
    proto: str,
    list_name: str | None = Query(default=None, alias="list"),
    address: str | None = Query(default=None),
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista entradas de Address-List del Firewall."""
    if proto not in _VALID_PROTOS:
        raise HTTPException(status_code=400, detail="Protocolo inválido")
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    endpoint = f"/{proto}/firewall/address-list"
    async with client:
        res = await cached_mikrotik_get(redis, tenant_id, router_id, endpoint, client, refresh)
        if isinstance(res, list):
            if list_name:
                res = [item for item in res if item.get("list") == list_name]
            if address:
                res = [item for item in res if item.get("address") == address]
        return res


@router.post(
    "/{proto}/address-lists",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS"))],
)
@router.post(
    "/{proto}/address-list",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS"))],
)
async def create_address_list(
    router_id: uuid.UUID,
    proto: str,
    payload: AddressListCreateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Agrega una IP o prefijo a una Address-List bajo Safe Mode o Maker-Checker (L2)."""
    if proto not in _VALID_PROTOS:
        raise HTTPException(status_code=400, detail="Protocolo inválido")
    body: dict[str, Any] = {"list": payload.list, "address": payload.address}
    if payload.timeout:
        body["timeout"] = payload.timeout
    if payload.comment:
        body["comment"] = payload.comment

    menu = f"{proto}/firewall/address-list"
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Agregar Address-List {payload.list}: {payload.address}",
            ros_rest_method="PUT",
            ros_rest_path=f"/{menu}",
            request_payload=body,
            action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
            requester_justification=payload.comment,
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
        event_action="FIREWALL_ADDRESS_LIST_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint=f"/rest/{menu}",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch(
    "/{proto}/address-lists/{item_id}",
    dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS"))],
)
@router.patch(
    "/{proto}/address-list/{item_id}",
    dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS"))],
)
async def update_address_list(
    router_id: uuid.UUID,
    proto: str,
    item_id: str,
    payload: AddressListUpdateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica una entrada existente de Address-List bajo Safe Mode o Maker-Checker."""
    if proto not in _VALID_PROTOS:
        raise HTTPException(status_code=400, detail="Protocolo inválido")
    item_id = validate_ros_item_id(item_id)
    patch_data: dict[str, Any] = {}
    if payload.list is not None:
        patch_data["list"] = payload.list
    if payload.address is not None:
        patch_data["address"] = payload.address
    if payload.timeout is not None:
        patch_data["timeout"] = payload.timeout
    if payload.disabled is not None:
        patch_data["disabled"] = payload.disabled
    if payload.comment is not None:
        patch_data["comment"] = payload.comment

    menu = f"{proto}/firewall/address-list"
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar entrada Address-List {proto.upper()} ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/{menu}/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
            requester_justification=payload.comment,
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
        event_action="FIREWALL_ADDRESS_LIST_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/{menu}/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.delete(
    "/{proto}/address-lists/{item_id}",
    dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS"))],
)
@router.delete(
    "/{proto}/address-list/{item_id}",
    dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS"))],
)
async def delete_address_list(
    router_id: uuid.UUID,
    proto: str,
    item_id: str,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Elimina una entrada de Address-List bajo Safe Mode o Maker-Checker (L2)."""
    if proto not in _VALID_PROTOS:
        raise HTTPException(status_code=400, detail="Protocolo inválido")
    item_id = validate_ros_item_id(item_id)
    menu = f"{proto}/firewall/address-list"
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar entrada Address-List {proto.upper()} ({item_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/{menu}/{item_id}",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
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
        event_action="FIREWALL_ADDRESS_LIST_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/{menu}/{item_id}",
        before_state=before if isinstance(before, dict) else {".id": item_id},
    )
    return res


# ============================================================================
# CONNECTION TRACKING (registradas ANTES de /{proto}/{table_type})
# ============================================================================


@router.get("/connections", dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS", allow_read_only=True))])
@router.get(
    "/{proto}/connections", dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS", allow_read_only=True))]
)
@router.get(
    "/{proto}/connection", dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS", allow_read_only=True))]
)
async def list_connections(
    router_id: uuid.UUID,
    proto: str = "ip",
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Consulta la tabla de Connection Tracking (IPv4 /ip/firewall/connection o IPv6 /ipv6/firewall/connection)."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    ros_proto = "ipv6" if proto == "ipv6" else "ip"
    async with client:
        return await cached_mikrotik_get(
            redis, tenant_id, router_id, f"/{ros_proto}/firewall/connection", client, refresh
        )


@router.delete(
    "/connections/{conn_id}",
    dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS"))],
)
@router.delete(
    "/{proto}/connections/{conn_id}",
    dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS"))],
)
async def delete_connection(
    router_id: uuid.UUID,
    conn_id: str,
    proto: str = "ip",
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
    """Elimina/cierra una conexión activa de la tabla de Connection Tracking (IPv4 o IPv6)."""
    conn_id = validate_ros_item_id(conn_id, field_name="conn_id")
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    ros_proto = "ipv6" if proto == "ipv6" else "ip"
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Cerrar conexión activa ({ros_proto}/{conn_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/{ros_proto}/firewall/connection/{conn_id}",
            request_payload={"conn_id": conn_id, "proto": ros_proto},
            action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
        )
        if intercepted is not None:
            return intercepted
        res = await client.delete(f"/{ros_proto}/firewall/connection/{conn_id}")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="FIREWALL_CONNECTION_CLOSED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/{ros_proto}/firewall/connection/{conn_id}",
        before_state={"conn_id": conn_id, "proto": ros_proto},
    )
    return res


delete_firewall_connection = delete_connection


# ============================================================================
# REGLAS DE FIREWALL (FILTER, NAT, MANGLE, RAW)
# ============================================================================


@router.get(
    "/{proto}/{table_type}", dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS", allow_read_only=True))]
)
async def list_rules(
    router_id: uuid.UUID,
    proto: str,
    table_type: str,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista reglas de Firewall en orden estricto con contadores de bytes y paquetes."""
    if table_type in {"address-list", "address-lists"}:
        return await list_address_lists(router_id=router_id, proto=proto, refresh=refresh, claims=claims, db=db)
    if table_type in {"connection", "connections"}:
        return await list_connections(router_id=router_id, proto=proto, refresh=refresh, claims=claims, db=db)
    _validate_firewall_params(proto, table_type)
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    endpoint = f"/{proto}/firewall/{table_type}"
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, endpoint, client, refresh)


@router.post(
    "/{proto}/{table_type}",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS"))],
)
async def create_rule(
    router_id: uuid.UUID,
    proto: str,
    table_type: str,
    payload: FirewallRuleCreateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Crea una nueva regla de Firewall protegida por Safe Mode o interceptada por Maker-Checker (L2)."""
    _validate_firewall_params(proto, table_type)

    body: dict[str, Any] = {"chain": payload.chain, "action": payload.action, "disabled": payload.disabled}
    if payload.src_address:
        body["src-address"] = payload.src_address
    if payload.dst_address:
        body["dst-address"] = payload.dst_address
    if payload.protocol:
        body["protocol"] = payload.protocol
    if payload.src_port:
        body["src-port"] = payload.src_port
    if payload.dst_port:
        body["dst-port"] = payload.dst_port
    if payload.in_interface:
        body["in-interface"] = payload.in_interface
    if payload.out_interface:
        body["out-interface"] = payload.out_interface
    if payload.comment:
        body["comment"] = payload.comment
    if payload.place_before:
        body["place-before"] = payload.place_before
    if payload.to_addresses:
        body["to-addresses"] = payload.to_addresses
    if payload.to_ports:
        body["to-ports"] = payload.to_ports
    assert_no_reserved_internal_keys(payload.extra_params, field_name="extra_params")
    _validate_extra_firewall_keys(payload.extra_params)
    for k, v in payload.extra_params.items():
        if k.strip().lower() not in _RESERVED_FIREWALL_FIELDS:
            body[k] = v

    menu = f"{proto}/firewall/{table_type}"
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear regla Firewall {proto.upper()}/{table_type} (chain={payload.chain}, action={payload.action})",
            ros_rest_method="PUT",
            ros_rest_path=f"/{menu}",
            request_payload=body,
            action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        _check_input_chain_permission(str(body.get("chain") or ""), claims.get("rol", ""))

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
        event_action="FIREWALL_RULE_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint=f"/rest/{menu}",
        after_state=body,
        status_code=201,
    )
    return res


@router.post(
    "/{proto}/{table_type}/move",
    dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS"))],
)
async def move_rule(
    router_id: uuid.UUID,
    proto: str,
    table_type: str,
    payload: FirewallRuleMoveRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Reordena una regla de Firewall (Drag & Drop) bajo Safe Mode o Maker-Checker."""
    _validate_firewall_params(proto, table_type)
    menu = f"{proto}/firewall/{table_type}"
    body = {"numbers": payload.numbers, "destination": payload.destination}
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Reordenar regla Firewall {proto.upper()}/{table_type} ({payload.numbers} -> {payload.destination})",
            ros_rest_method="POST",
            ros_rest_path=f"/{menu}/move",
            request_payload=body,
            action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu=menu,
            action="move",
            before_state=body,
            coro_fn=lambda: client.post(f"/{menu}/move", json_data=body),
            allow_noop=True,
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, f"/{menu}")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="FIREWALL_RULE_MOVED",
        ros_rest_method="POST",
        ros_rest_endpoint=f"/rest/{menu}/move",
        after_state=body,
    )
    return res


@router.post(
    "/{proto}/{table_type}/reset-counters",
    dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS"))],
)
async def reset_counters(
    router_id: uuid.UUID,
    proto: str,
    table_type: str,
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
    """Reinicia a cero contadores de bytes y paquetes de las reglas de Firewall."""
    _validate_firewall_params(proto, table_type)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    endpoint = f"/{proto}/firewall/{table_type}/reset-counters-all"
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Reiniciar contadores Firewall {proto.upper()}/{table_type}",
            ros_rest_method="POST",
            ros_rest_path=endpoint,
            request_payload={"proto": proto, "table_type": table_type},
            action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
        )
        if intercepted is not None:
            return intercepted
        res = await client.post(endpoint)
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="FIREWALL_COUNTERS_RESET",
        ros_rest_method="POST",
        ros_rest_endpoint=f"/rest{endpoint}",
        after_state={"proto": proto, "table_type": table_type},
    )
    return res


@router.patch(
    "/{proto}/{table_type}/{rule_id}",
    dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS"))],
)
async def update_rule(
    router_id: uuid.UUID,
    proto: str,
    table_type: str,
    rule_id: str,
    payload: FirewallRuleUpdateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica una regla de Firewall existente bajo Safe Mode o Maker-Checker (L2)."""
    _validate_firewall_params(proto, table_type)
    rule_id = validate_ros_item_id(rule_id, field_name="rule_id")
    patch_data = _build_firewall_patch_data(payload)
    menu = f"{proto}/firewall/{table_type}"

    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar regla Firewall {proto.upper()}/{table_type} ({rule_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/{menu}/{rule_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/{menu}/{rule_id}")
        role = claims.get("rol", "")
        _check_input_chain_permission(payload.chain, role)
        if isinstance(before, dict):
            _check_input_chain_permission(before.get("chain"), role)

        res = await execute_safe_mutation(
            client=client,
            menu=menu,
            action="set",
            item_id=rule_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/{menu}/{rule_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, f"/{menu}")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="FIREWALL_RULE_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/{menu}/{rule_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.delete(
    "/{proto}/{table_type}/{rule_id}",
    dependencies=[Depends(require_action("CRITICAL_NETWORK_ACTIONS"))],
)
async def delete_rule(
    router_id: uuid.UUID,
    proto: str,
    table_type: str,
    rule_id: str,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Elimina una regla de Firewall bajo Safe Mode (deshabilitación preventiva) o Maker-Checker (L2)."""
    if table_type in {"address-list", "address-lists"}:
        return await delete_address_list(
            router_id=router_id,
            proto=proto,
            item_id=rule_id,
            claims=claims,
            db=db,
        )
    _validate_firewall_params(proto, table_type)
    rule_id = validate_ros_item_id(rule_id, field_name="rule_id")
    menu = f"{proto}/firewall/{table_type}"

    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar regla Firewall {proto.upper()}/{table_type} ({rule_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/{menu}/{rule_id}",
            request_payload={".id": rule_id},
            action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/{menu}/{rule_id}")
        if isinstance(before, dict):
            _check_input_chain_permission(before.get("chain"), claims.get("rol", ""))
        res = await execute_safe_mutation(
            client=client,
            menu=menu,
            action="delete",
            item_id=rule_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.delete(f"/{menu}/{rule_id}"),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, f"/{menu}")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="FIREWALL_RULE_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/{menu}/{rule_id}",
        before_state=before if isinstance(before, dict) else {".id": rule_id},
    )
    return res
