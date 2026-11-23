# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints WebFig Capa 1: Control de Ancho de Banda (Simple Queues, Queue Tree y Queue Types)."""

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
    QueueMoveRequest,
    QueueSimpleCreateRequest,
    QueueSimpleUpdateRequest,
    QueueTreeCreateRequest,
    QueueTreeUpdateRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/routers/{router_id}/webfig/queues", tags=["WebFig Queues"])

_QUEUE_WRITE_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L3,
    SystemRoleEnum.SUPPORT_L2,
)


# ============================================================================
# SIMPLE QUEUES (CON REORDENAMIENTO MOVE)
# ============================================================================


@router.get("/simple", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_simple_queues(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista Simple Queues con límites de velocidad, contadores de bytes y tasa instantánea."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/queue/simple", client, refresh)


@router.post(
    "/simple",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def create_simple_queue(
    router_id: uuid.UUID,
    payload: QueueSimpleCreateRequest,
    claims: dict[str, Any] = Depends(require_roles(*_QUEUE_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Crea una nueva Simple Queue."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body: dict[str, Any] = {
        "name": payload.name,
        "target": payload.target,
        "max-limit": payload.max_limit,
        "disabled": payload.disabled,
    }
    if payload.limit_at:
        body["limit-at"] = payload.limit_at
    if payload.burst_limit:
        body["burst-limit"] = payload.burst_limit
    if payload.comment:
        body["comment"] = payload.comment
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear Simple Queue '{payload.name}' ({payload.max_limit})",
            ros_rest_method="PUT",
            ros_rest_path="/queue/simple",
            request_payload=body,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="queue/simple",
            action="create",
            before_state=body,
            coro_fn=lambda: client.put("/queue/simple", json_data=body),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/queue/simple")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="QUEUE_SIMPLE_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/queue/simple",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/simple/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_simple_queue(
    router_id: uuid.UUID,
    item_id: str,
    payload: QueueSimpleUpdateRequest,
    claims: dict[str, Any] = Depends(require_roles(*_QUEUE_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica límites de velocidad o estado de una Simple Queue."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data: dict[str, Any] = {}
    if payload.name:
        patch_data["name"] = payload.name
    if payload.target:
        patch_data["target"] = payload.target
    if payload.max_limit:
        patch_data["max-limit"] = payload.max_limit
    if payload.limit_at:
        patch_data["limit-at"] = payload.limit_at
    if payload.burst_limit:
        patch_data["burst-limit"] = payload.burst_limit
    if payload.comment is not None:
        patch_data["comment"] = payload.comment
    if payload.disabled is not None:
        patch_data["disabled"] = payload.disabled
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar Simple Queue ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/queue/simple/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            requester_justification=payload.comment,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/queue/simple/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="queue/simple",
            action="set",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/queue/simple/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/queue/simple")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="QUEUE_SIMPLE_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/queue/simple/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.delete("/simple/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def delete_simple_queue(
    router_id: uuid.UUID,
    item_id: str,
    claims: dict[str, Any] = Depends(require_roles(*_QUEUE_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Elimina una Simple Queue."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar Simple Queue ({item_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/queue/simple/{item_id}",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/queue/simple/{item_id}")
        await execute_safe_mutation(
            client=client,
            menu="queue/simple",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.delete(f"/queue/simple/{item_id}"),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/queue/simple")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="QUEUE_SIMPLE_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/queue/simple/{item_id}",
        before_state=before if isinstance(before, dict) else {".id": item_id},
    )
    return {}


@router.post("/simple/move", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def move_simple_queue(
    router_id: uuid.UUID,
    payload: QueueMoveRequest,
    claims: dict[str, Any] = Depends(require_roles(*_QUEUE_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Reordena la prioridad de evaluación de Simple Queues (Drag & Drop)."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body = {"numbers": payload.numbers, "destination": payload.destination}
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Reordenar Simple Queue ({payload.numbers} -> {payload.destination})",
            ros_rest_method="POST",
            ros_rest_path="/queue/simple/move",
            request_payload=body,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="queue/simple",
            action="move",
            before_state=body,
            coro_fn=lambda: client.post("/queue/simple/move", json_data=body),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/queue/simple")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="QUEUE_SIMPLE_MOVED",
        ros_rest_method="POST",
        ros_rest_endpoint="/rest/queue/simple/move",
        after_state=body,
    )
    return res


# ============================================================================
# QUEUE TREE & QUEUE TYPES
# ============================================================================


@router.get("/tree", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_queue_trees(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista árbol jerárquico HTB de Queue Tree."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/queue/tree", client, refresh)


@router.post(
    "/tree",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))],
)
async def create_queue_tree(
    router_id: uuid.UUID,
    payload: QueueTreeCreateRequest,
    claims: dict[str, Any] = Depends(require_roles(*_QUEUE_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Crea un nodo en el árbol Queue Tree."""
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    body: dict[str, Any] = {
        "name": payload.name,
        "parent": payload.parent,
        "queue": payload.queue,
        "priority": payload.priority,
    }
    if payload.packet_mark:
        body["packet-mark"] = payload.packet_mark
    if payload.max_limit:
        body["max-limit"] = payload.max_limit
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear Queue Tree '{payload.name}'",
            ros_rest_method="PUT",
            ros_rest_path="/queue/tree",
            request_payload=body,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        res = await execute_safe_mutation(
            client=client,
            menu="queue/tree",
            action="create",
            before_state=body,
            coro_fn=lambda: client.put("/queue/tree", json_data=body),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/queue/tree")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="QUEUE_TREE_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/queue/tree",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/tree/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def update_queue_tree(
    router_id: uuid.UUID,
    item_id: str,
    payload: QueueTreeUpdateRequest,
    claims: dict[str, Any] = Depends(require_roles(*_QUEUE_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica un nodo en Queue Tree."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    patch_data: dict[str, Any] = {}
    if payload.parent:
        patch_data["parent"] = payload.parent
    if payload.packet_mark:
        patch_data["packet-mark"] = payload.packet_mark
    if payload.queue:
        patch_data["queue"] = payload.queue
    if payload.max_limit:
        patch_data["max-limit"] = payload.max_limit
    if payload.priority:
        patch_data["priority"] = payload.priority
    if payload.disabled is not None:
        patch_data["disabled"] = payload.disabled
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Modificar Queue Tree ({item_id})",
            ros_rest_method="PATCH",
            ros_rest_path=f"/queue/tree/{item_id}",
            request_payload=patch_data,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/queue/tree/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="queue/tree",
            action="set",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.patch(f"/queue/tree/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/queue/tree")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="QUEUE_TREE_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/queue/tree/{item_id}",
        before_state=before if isinstance(before, dict) else None,
        after_state=patch_data,
    )
    return res


@router.delete("/tree/{item_id}", dependencies=[Depends(require_action("CONFIG_STANDARD_L1"))])
async def delete_queue_tree(
    router_id: uuid.UUID,
    item_id: str,
    claims: dict[str, Any] = Depends(require_roles(*_QUEUE_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Elimina un nodo de Queue Tree."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    async with client:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar Queue Tree ({item_id})",
            ros_rest_method="DELETE",
            ros_rest_path=f"/queue/tree/{item_id}",
            request_payload={".id": item_id},
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        )
        if intercepted is not None:
            return intercepted

        before = await client.get(f"/queue/tree/{item_id}")
        await execute_safe_mutation(
            client=client,
            menu="queue/tree",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            coro_fn=lambda: client.delete(f"/queue/tree/{item_id}"),
        )
    await invalidate_webfig_cache(get_redis_client(), uuid.UUID(claims["tid"]), router_id, "/queue/tree")
    await _audit_webfig_mutation(
        db,
        claims,
        router_id=router_id,
        event_action="QUEUE_TREE_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/queue/tree/{item_id}",
        before_state=before if isinstance(before, dict) else {".id": item_id},
    )
    return {}


@router.get("/types", dependencies=[Depends(require_action("CONFIG_STANDARD_L1", allow_read_only=True))])
async def list_queue_types(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista disciplinas de encolamiento (PCQ, CAKE, FQ-CoDel, SFQ, FIFO)."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/queue/type", client, refresh)
