# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Recursos MCP de solo lectura (4 URIs rosgrid://) con RLS y UserRouterPermission."""

import json
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.models.core import UserRouterPermission
from src.models.inventory import Router
from src.services.mcp_tools.discovery import _query_maintenance_context
from src.services.mcp_tools.docs_tools import DEFAULT_SKILL_CANDIDATE_PATHS, load_skill_markdown
from src.services.mcp_tools.helpers import serialize_router_summary, should_filter_user_routers

LoadTopologyFn = Callable[[AsyncSession, uuid.UUID, uuid.UUID, dict[str, Any]], Awaitable[dict[str, Any]]]

RESOURCE_URI_SKILL = "rosgrid://skill/noc-operator"
RESOURCE_URI_INVENTORY = "rosgrid://tenant/inventory/summary"
RESOURCE_URI_TOPOLOGY = "rosgrid://tenant/topology/l2"
RESOURCE_URI_MAINTENANCE = "rosgrid://tenant/maintenance/active"

MCP_RESOURCES_CATALOG: list[dict[str, Any]] = [
    {
        "uri": RESOURCE_URI_SKILL,
        "name": "RoSGrid NOC Operator Skill (SKILL.md)",
        "description": "Manual operativo oficial, 36 tools MCP, 12 SOP Playbooks y reglas Maker-Checker / Safe Mode.",
        "mimeType": "text/markdown",
    },
    {
        "uri": RESOURCE_URI_INVENTORY,
        "name": "Resumen de Inventario del Tenant",
        "description": "Flota de routers MikroTik autorizados para el SERVICE_ACCOUNT con estado operativo y TOFU SSL.",
        "mimeType": "application/json",
    },
    {
        "uri": RESOURCE_URI_TOPOLOGY,
        "name": "Topología Física Layer 2 del Tenant",
        "description": "Grafo de adyacencias MNDP/LLDP y PoE filtrado por los routers autorizados del usuario.",
        "mimeType": "application/json",
    },
    {
        "uri": RESOURCE_URI_MAINTENANCE,
        "name": "Ventanas de Mantenimiento Activas y Próximas (24h)",
        "description": "Ventanas de mantenimiento no canceladas activas o programadas en las próximas 24 horas.",
        "mimeType": "application/json",
    },
]


def list_mcp_resources() -> list[dict[str, Any]]:
    """Retorna el catálogo canónico de los 4 Recursos MCP."""
    return MCP_RESOURCES_CATALOG


async def _read_inventory_summary(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any]
) -> dict[str, Any]:
    stmt = select(Router).options(selectinload(Router.tags)).where(Router.tenant_id == tenant_id)
    if should_filter_user_routers(claims):
        perm_sub = select(UserRouterPermission.router_id).where(
            UserRouterPermission.tenant_id == tenant_id,
            UserRouterPermission.user_id == user_id,
            UserRouterPermission.can_read.is_(True),
        )
        stmt = stmt.where(Router.id.in_(perm_sub))
    routers = list((await db.execute(stmt)).scalars().all())
    summaries = [serialize_router_summary(r) for r in routers]
    online_count = sum(1 for r in summaries if r["is_online"])
    return {
        "tenant_id": str(tenant_id),
        "total": len(summaries),
        "online": online_count,
        "offline": len(summaries) - online_count,
        "routers": summaries,
    }


async def read_mcp_resource(
    uri: str,
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    *,
    load_skill_fn: Callable[[], str] | None = None,
    load_topology_fn: LoadTopologyFn | None = None,
) -> dict[str, Any] | None:
    """Lee un recurso MCP permitido por URI aplicando aislamiento multi-tenant y UserRouterPermission."""
    clean_uri = str(uri or "").strip()
    if clean_uri == RESOURCE_URI_SKILL:
        skill_text = load_skill_fn() if load_skill_fn else load_skill_markdown(DEFAULT_SKILL_CANDIDATE_PATHS)
        return {
            "contents": [
                {
                    "uri": RESOURCE_URI_SKILL,
                    "mimeType": "text/markdown",
                    "text": skill_text,
                }
            ]
        }

    if clean_uri == RESOURCE_URI_INVENTORY:
        inv_payload = await _read_inventory_summary(db, tenant_id, user_id, claims)
        return {
            "contents": [
                {
                    "uri": RESOURCE_URI_INVENTORY,
                    "mimeType": "application/json",
                    "text": json.dumps(inv_payload, default=str),
                }
            ]
        }

    if clean_uri == RESOURCE_URI_TOPOLOGY:
        topo_payload = (
            await load_topology_fn(db, tenant_id, user_id, claims)
            if load_topology_fn is not None
            else {"total_nodes": 0, "total_edges": 0, "nodes": [], "edges": []}
        )
        return {
            "contents": [
                {
                    "uri": RESOURCE_URI_TOPOLOGY,
                    "mimeType": "application/json",
                    "text": json.dumps(topo_payload, default=str),
                }
            ]
        }

    if clean_uri == RESOURCE_URI_MAINTENANCE:
        windows = await _query_maintenance_context(db, tenant_id, user_id, claims, router_id=None)
        payload = {
            "tenant_id": str(tenant_id),
            "total": len(windows),
            "active_now": sum(1 for w in windows if w["is_active_now"]),
            "windows": windows,
        }
        return {
            "contents": [
                {
                    "uri": RESOURCE_URI_MAINTENANCE,
                    "mimeType": "application/json",
                    "text": json.dumps(payload, default=str),
                }
            ]
        }

    return None
