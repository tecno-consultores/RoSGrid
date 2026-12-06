# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Handlers MCP de flota, cumplimiento, topología L2, CVE, Syslog y diagnóstico de plataforma."""

import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.models.core import SystemRoleEnum, UserRouterPermission
from src.models.inventory import Router
from src.schemas.diagnostics_360 import Endpoint360Request
from src.schemas.topology_l2 import L2TopologyResponse
from src.services import diagnostics_and_siem
from src.services.cve_matcher import evaluate_fleet_cves, evaluate_router_cves
from src.services.mcp_tools.catalog import ALLOWED_DIAG_LEVELS
from src.services.mcp_tools.helpers import (
    filter_syslog_events,
    filter_topology_by_allowed_routers,
    format_topology_mcp_result,
    normalize_router_local_log,
    parse_bool_arg,
    parse_int_arg,
    serialize_incident,
    should_filter_user_routers,
)
from src.services.topology_l2 import process_topology_graph

logger = logging.getLogger(__name__)

GetRouterClientFn = Callable[[uuid.UUID, dict[str, Any], AsyncSession], Awaitable[tuple[Any, Any]]]
VerifyOwnershipFn = Callable[[AsyncSession, type[Any], uuid.UUID, uuid.UUID, str], Awaitable[Any]]
VerifyRouterPermFn = Callable[[AsyncSession, uuid.UUID, uuid.UUID, dict[str, Any], uuid.UUID], Awaitable[None]]
CollectTopologyFn = Callable[
    [uuid.UUID, list[Router]], Awaitable[tuple[dict[uuid.UUID, list[dict[str, Any]]], dict[uuid.UUID, dict[str, Any]]]]
]
GetCachedTopologyFn = Callable[[uuid.UUID], Awaitable[L2TopologyResponse | None]]
SaveCachedTopologyFn = Callable[[uuid.UUID, L2TopologyResponse], Awaitable[None]]
FetchLiveTopologyFn = Callable[[AsyncSession, uuid.UUID], Awaitable[L2TopologyResponse]]
LoadAllowedIdsFn = Callable[[AsyncSession, uuid.UUID, uuid.UUID], Awaitable[set[uuid.UUID]]]
GetSyslogFn = Callable[..., Awaitable[list[Any]]]


async def handle_run_360_diagnostics(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    run_360_fn: Callable[[Endpoint360Request, dict[str, Any], AsyncSession], Awaitable[Any]],
) -> dict[str, Any]:
    """Ejecuta diagnóstico 360° (ping multi-MTU, logs de desconexión y Torch)."""
    req = Endpoint360Request(
        router_id=uuid.UUID(str(args["router_id"])),
        target_ip=str(args["target_ip"]),
        device_serial=args.get("device_serial"),
        interface=args.get("interface"),
    )
    res = await run_360_fn(req, claims, db)
    return dict(res.model_dump(mode="json"))


async def handle_query_bgp_looking_glass(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    get_route_fn: Callable[[uuid.UUID, str, bool, dict[str, Any], AsyncSession], Awaitable[Any]],
    get_advertised_fn: Callable[[uuid.UUID, str, bool, dict[str, Any], AsyncSession], Awaitable[Any]],
) -> dict[str, Any]:
    """Consulta rutas BGP v7 o prefijos anunciados a un peer desde Looking Glass."""
    router_id = uuid.UUID(str(args["router_id"]))
    qtype = str(args.get("query_type", "route")).lower()
    refresh = parse_bool_arg(args.get("refresh"), "refresh", False)
    if qtype == "advertised":
        peer = str(args.get("peer_session") or args.get("peer") or "")
        return dict((await get_advertised_fn(router_id, peer, refresh, claims, db)).model_dump(mode="json"))
    prefix = str(args.get("prefix", "0.0.0.0/0"))
    return dict((await get_route_fn(router_id, prefix, refresh, claims, db)).model_dump(mode="json"))


async def handle_check_config_drift(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    check_drift_fn: Callable[[uuid.UUID, AsyncSession, dict[str, Any]], Awaitable[Any]],
) -> dict[str, Any]:
    """Audita desviación de configuración (.rsc) contra la Golden Baseline del router."""
    return dict((await check_drift_fn(uuid.UUID(str(args["router_id"])), db, claims)).model_dump(mode="json"))


async def handle_run_cis_audit(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    run_cis_fn: Callable[[uuid.UUID, AsyncSession, dict[str, Any]], Awaitable[Any]],
) -> dict[str, Any]:
    """Ejecuta la auditoría CIS Benchmark (36 directivas) sobre un router."""
    return dict((await run_cis_fn(uuid.UUID(str(args["router_id"])), db, claims)).model_dump(mode="json"))


async def handle_detect_mass_outage(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    detect_fiber_cuts_fn: Callable[..., Awaitable[list[Any]]],
) -> dict[str, Any]:
    """Correlaciona cortes masivos de fibra óptica agrupando ONUs offline por PON/NAP."""
    threshold = parse_int_arg(args.get("threshold_onus"), "threshold_onus", 3)
    if threshold < 1:
        raise HTTPException(status_code=422, detail="threshold_onus debe ser >= 1")
    effective_claims = claims
    requested_tid = args.get("tenant_id")
    if requested_tid:
        parsed_tid = uuid.UUID(str(requested_tid))
        if str(claims.get("rol") or "") != SystemRoleEnum.SUPERADMIN_GLOBAL.value and parsed_tid != tenant_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Solo SUPERADMIN_GLOBAL puede consultar cortes masivos de otro Tenant.",
            )
        effective_claims = {**claims, "tid": str(parsed_tid)}
    incidents = await detect_fiber_cuts_fn(threshold_onus=threshold, db=db, claims=effective_claims)
    serialized = [serialize_incident(i) for i in incidents]
    return {"total_incidents": len(serialized), "incidents": serialized}


async def fetch_and_cache_live_topology(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    collect_live_topology_fn: CollectTopologyFn,
    save_cached_topology_fn: SaveCachedTopologyFn,
) -> L2TopologyResponse:
    """Recopila topología L2 viva de los routers del tenant y la guarda en caché."""
    query = select(Router).options(selectinload(Router.vault)).where(Router.tenant_id == tenant_id)
    routers = list((await db.execute(query)).scalars().all())
    neighbors_map, poe_map = await collect_live_topology_fn(tenant_id, routers)
    topology = process_topology_graph(routers, neighbors_map, poe_map)
    await save_cached_topology_fn(tenant_id, topology)
    return topology


async def load_allowed_mcp_router_ids(db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID) -> set[uuid.UUID]:
    """Retorna el conjunto de UUIDs de routers autorizados para lectura por un SERVICE_ACCOUNT."""
    stmt = select(UserRouterPermission.router_id).where(
        UserRouterPermission.tenant_id == tenant_id,
        UserRouterPermission.user_id == user_id,
        UserRouterPermission.can_read.is_(True),
    )
    return set((await db.execute(stmt)).scalars().all())


async def handle_get_l2_topology(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    verify_ownership_fn: VerifyOwnershipFn,
    verify_router_perm_fn: VerifyRouterPermFn,
    get_cached_topology_fn: GetCachedTopologyFn,
    fetch_live_topology_fn: FetchLiveTopologyFn,
    load_allowed_router_ids_fn: LoadAllowedIdsFn,
) -> dict[str, Any]:
    """Obtiene el grafo de topología física L2 filtrado por tenant y UserRouterPermission."""
    router_id_str = args.get("router_id")
    router_id = uuid.UUID(str(router_id_str)) if router_id_str else None
    if router_id is not None:
        await verify_ownership_fn(db, Router, router_id, tenant_id, "Router")
        await verify_router_perm_fn(db, tenant_id, user_id, claims, router_id)
    topology = (
        None if parse_bool_arg(args.get("refresh"), "refresh", False) else await get_cached_topology_fn(tenant_id)
    )
    if not topology:
        topology = await fetch_live_topology_fn(db, tenant_id)
    formatted = format_topology_mcp_result(topology, router_id)
    if should_filter_user_routers(claims):
        allowed_ids = {str(rid) for rid in await load_allowed_router_ids_fn(db, tenant_id, user_id)}
        return filter_topology_by_allowed_routers(formatted, allowed_ids)
    return formatted


async def handle_check_fleet_cves(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    verify_router_perm_fn: VerifyRouterPermFn,
    load_cve_catalog_fn: Callable[[], Awaitable[Any]],
    load_unanalyzed_cves_fn: Callable[[], Awaitable[Any]],
) -> dict[str, Any]:
    """Evalúa vulnerabilidades CVE RouterOS v7 sobre un router específico o la flota autorizada."""
    catalog = await load_cve_catalog_fn()
    router_id_str = args.get("router_id")
    if router_id_str:
        rid = uuid.UUID(str(router_id_str))
        r = (
            await db.execute(select(Router).where(Router.id == rid, Router.tenant_id == tenant_id))
        ).scalar_one_or_none()
        if not r:
            raise HTTPException(status_code=404, detail=f"Router {rid} no encontrado")
        await verify_router_perm_fn(db, tenant_id, user_id, claims, rid)
        return dict(evaluate_router_cves(r.id, r.display_name, r.ros_version, catalog=catalog).model_dump(mode="json"))

    fleet_stmt = select(Router).where(Router.tenant_id == tenant_id)
    if should_filter_user_routers(claims):
        perm_sub = select(UserRouterPermission.router_id).where(
            UserRouterPermission.tenant_id == tenant_id,
            UserRouterPermission.user_id == user_id,
            UserRouterPermission.can_read.is_(True),
        )
        fleet_stmt = fleet_stmt.where(Router.id.in_(perm_sub))
    routers = list((await db.execute(fleet_stmt)).scalars().all())
    routers_data = [{"id": r.id, "display_name": r.display_name, "ros_version": r.ros_version} for r in routers]
    unanalyzed = await load_unanalyzed_cves_fn()
    return dict(evaluate_fleet_cves(routers_data, catalog=catalog, unanalyzed_cves=unanalyzed).model_dump(mode="json"))


async def _attach_router_local_syslog(
    response: dict[str, Any],
    rid: uuid.UUID,
    claims: dict[str, Any],
    db: AsyncSession,
    *,
    limit: int,
    severity_min: str | None,
    topic_contains: str | None,
    search_text: str | None,
    get_router_and_client_fn: GetRouterClientFn,
) -> None:
    try:
        _, client = await get_router_and_client_fn(rid, claims, db)
        try:
            raw_local = await client.get("/log") or []
        finally:
            await client.close()
    except HTTPException:
        raise
    except Exception as exc:
        logger.debug("Lectura /rest/log degradada en router %s: %s", rid, exc)
        response["router_local_events_count"] = 0
        response["router_local_events"] = []
        response["router_local_log_error"] = "Router inaccesible para lectura de /rest/log"
    else:
        local_norm = normalize_router_local_log(raw_local, limit=limit)
        local_filtered = filter_syslog_events(
            local_norm,
            severity_min=severity_min,
            topic_contains=topic_contains,
            search_text=search_text,
            since_minutes=None,
        )
        response["router_local_events_count"] = len(local_filtered)
        response["router_local_events"] = local_filtered


async def handle_get_recent_syslog(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    verify_ownership_fn: VerifyOwnershipFn,
    verify_router_perm_fn: VerifyRouterPermFn,
    get_syslog_fn: GetSyslogFn,
    get_router_and_client_fn: GetRouterClientFn,
) -> dict[str, Any]:
    """Obtiene eventos Syslog del RingBuffer KeyDB y opcionalmente /rest/log local del router."""
    router_id_str = args.get("router_id")
    if not router_id_str:
        raise HTTPException(status_code=400, detail="router_id es requerido")
    rid = uuid.UUID(str(router_id_str))
    limit = parse_int_arg(args.get("limit"), "limit", 50)
    if limit < 1 or limit > 500:
        raise HTTPException(status_code=422, detail="limit debe estar entre 1 y 500")
    since_minutes: int | None = None
    if args.get("since_minutes") is not None:
        since_minutes = parse_int_arg(args["since_minutes"], "since_minutes", 0)
        if since_minutes < 1 or since_minutes > 10080:
            raise HTTPException(status_code=422, detail="since_minutes debe estar entre 1 y 10080")
    await verify_ownership_fn(db, Router, rid, tenant_id, "Router")
    await verify_router_perm_fn(db, tenant_id, user_id, claims, rid)
    severity_min = str(args["severity_min"]) if args.get("severity_min") else None
    topic_contains = str(args["topic_contains"]) if args.get("topic_contains") else None
    search_text = str(args["search_text"]) if args.get("search_text") else None
    include_local = parse_bool_arg(args.get("include_router_local_log"), "include_router_local_log", False)

    events = await get_syslog_fn(tenant_id, rid, limit=limit)
    serialized = [e.model_dump(mode="json") for e in events]
    filtered = filter_syslog_events(
        serialized,
        severity_min=severity_min,
        topic_contains=topic_contains,
        search_text=search_text,
        since_minutes=since_minutes,
    )
    response: dict[str, Any] = {
        "router_id": str(rid),
        "total_events": len(filtered),
        "events": filtered,
    }
    if include_local:
        await _attach_router_local_syslog(
            response,
            rid,
            claims,
            db,
            limit=limit,
            severity_min=severity_min,
            topic_contains=topic_contains,
            search_text=search_text,
            get_router_and_client_fn=get_router_and_client_fn,
        )
    return response


async def handle_get_platform_diagnostics(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
) -> dict[str, Any]:
    """Obtiene el resumen sanitizado [REDACTED] de salud interna de la plataforma RoSGrid."""
    max_events = min(max(parse_int_arg(args.get("max_events"), "max_events", 25), 1), 50)
    min_level = str(args.get("min_level") or "WARNING").strip().upper()
    if min_level not in ALLOWED_DIAG_LEVELS:
        raise HTTPException(
            status_code=422,
            detail=f"min_level inválido: {min_level} (use WARNING, ERROR o CRITICAL)",
        )
    return await diagnostics_and_siem.get_tenant_platform_diagnostics_summary(
        tenant_id=str(tenant_id), max_events=max_events, min_level=min_level
    )
