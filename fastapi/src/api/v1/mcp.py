# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoint MCP Protegido (/api/v1/mcp JSON-RPC 2.0 Streamable HTTP) para agentes IA."""

import ipaddress
import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.api.deps import get_current_user_claims
from src.api.v1.backups import (
    _compute_diff_stats,
    _decrypt_backup_rsc,
    _managed_client,
    clean_rsc_export_comments,
)
from src.api.v1.bgp_looking_glass import (
    get_looking_glass_advertised,
    get_looking_glass_route,
)
from src.api.v1.bulk_and_updates import _resolve_upgrade_stages
from src.api.v1.compliance import check_config_drift, run_cis_audit
from src.api.v1.diagnostics_360 import run_endpoint_360_diagnostics
from src.api.v1.field_ops import detect_fiber_cuts_engine
from src.api.v1.topology_l2 import _collect_live_topology_data
from src.api.v1.traffic_flow import _analyze_connections
from src.api.v1.webfig_common import get_router_and_client
from src.core.audit import write_audit_log
from src.core.config import settings
from src.db.session import get_tenant_db_session, set_tenant_context
from src.mikrotik.rsc_export import export_router_rsc
from src.models.core import SystemRoleEnum, UserRouterPermission
from src.models.inventory import Router
from src.models.operations import CriticalActionTypeEnum, RouterBackup
from src.redis_layer.client import get_redis_client
from src.schemas.diagnostics_360 import Endpoint360Request
from src.schemas.mcp import McpJsonRpcRequest, McpJsonRpcResponse
from src.schemas.topology_l2 import L2TopologyResponse
from src.services.cve_matcher import (
    evaluate_fleet_cves,
    evaluate_router_cves,
    load_cve_catalog_async,
    load_unanalyzed_cves_async,
)
from src.services.mcp_tools.approvals import (
    create_mcp_approval_request,
    handle_change_rate_limit,
    handle_execute_poe_aware_upgrade,
    handle_isolate_subscriber,
    handle_propose_network_change,
    handle_restore_subscriber,
)
from src.services.mcp_tools.catalog import (
    ALLOWED_DIAG_LEVELS as _ALLOWED_DIAG_LEVELS,
)
from src.services.mcp_tools.catalog import (
    MCP_MUTATION_TOOLS,
    MCP_TOOLS_CATALOG,
)
from src.services.mcp_tools.catalog import (
    resolve_critical_action as _resolve_critical_action,
)
from src.services.mcp_tools.discovery import (
    handle_get_operational_context,
    handle_list_bandwidth_profiles,
    handle_list_router_backups,
    handle_search_subscribers,
)
from src.services.mcp_tools.docs_tools import (
    DEFAULT_SKILL_CANDIDATE_PATHS as _SKILL_CANDIDATE_PATHS,
)
from src.services.mcp_tools.docs_tools import (
    load_skill_markdown as _svc_load_skill_markdown,
)
from src.services.mcp_tools.docs_tools import (
    normalize_mikrotik_doc_path as _normalize_mikrotik_doc_path,
)
from src.services.mcp_tools.helpers import (
    classify_optical_rx as _classify_optical_rx,
)
from src.services.mcp_tools.helpers import (
    extract_health_metrics as _extract_health_metrics,
)
from src.services.mcp_tools.helpers import (
    extract_metric_by_name as _extract_metric_by_name,
)
from src.services.mcp_tools.helpers import (
    filter_syslog_events as _filter_syslog_events,
)
from src.services.mcp_tools.helpers import (
    filter_topology_by_allowed_routers as _filter_topology_by_allowed_routers,
)
from src.services.mcp_tools.helpers import (
    find_pppoe_item_id as _find_pppoe_item_id,
)
from src.services.mcp_tools.helpers import (
    format_topology_mcp_result as _format_topology_mcp_result,
)
from src.services.mcp_tools.helpers import (
    is_sfp_interface_entry as _is_sfp_interface_entry,
)
from src.services.mcp_tools.helpers import (
    match_pppoe_entry as _match_pppoe_entry,
)
from src.services.mcp_tools.helpers import (
    matches_role_filter as _matches_role_filter,
)
from src.services.mcp_tools.helpers import (
    matches_status_filter as _matches_status_filter,
)
from src.services.mcp_tools.helpers import (
    normalize_router_local_log as _normalize_router_local_log,
)
from src.services.mcp_tools.helpers import (
    parse_rx_power as _parse_rx_power,
)
from src.services.mcp_tools.helpers import (
    parse_sfp_monitor_entry as _parse_sfp_monitor_entry,
)
from src.services.mcp_tools.helpers import (
    serialize_incident as _serialize_incident,
)
from src.services.mcp_tools.helpers import (
    serialize_router_summary as _serialize_router_summary,
)
from src.services.mcp_tools.helpers import (
    should_filter_user_routers as _should_filter_user_routers,
)
from src.services.mcp_tools.helpers import (
    summarize_ping_results as _summarize_ping_results,
)
from src.services.mcp_tools.helpers import (
    summarize_traceroute_results as _summarize_traceroute_results,
)
from src.services.mcp_tools.isp_diagnostics import (
    handle_detect_traffic_anomalies,
    handle_inspect_interfaces_and_l1,
    handle_inspect_isp_services,
    handle_query_routeros_readonly,
)
from src.services.mcp_tools.protocol import (
    McpToolHandler,
    dispatch_mcp_method,
    record_mcp_audit,
)
from src.services.mcp_tools.security import (
    check_mcp_rate_limit,
    verify_mcp_feature_flag,
    verify_mcp_role,
    verify_mcp_tenant_enabled,
    verify_mcp_user_access,
)
from src.services.mcp_tools.security import (
    extract_client_ip as _extract_client_ip,
)
from src.services.mcp_tools.security import (
    is_trusted_proxy_peer as _is_trusted_proxy_peer,
)
from src.services.mcp_tools.security import (
    verify_ip_in_cidrs as _verify_ip_in_cidrs,
)
from src.services.mcp_tools.security import (
    verify_mcp_router_permission as _verify_mcp_router_permission,
)
from src.services.mcp_tools.security import (
    verify_mcp_tenant_feature as _verify_mcp_tenant_feature,
)
from src.services.mcp_tools.security import (
    verify_tenant_resource_ownership as _verify_tenant_resource_ownership,
)
from src.services.mcp_tools.tier3_diagnostics import (
    handle_inspect_routing_deep,
    handle_profile_router_performance,
    handle_query_historical_metrics,
    handle_router_triage_snapshot,
    handle_trace_subscriber_path,
)
from src.services.topology_l2 import (
    get_cached_topology,
    process_topology_graph,
    save_cached_topology,
)
from src.workers.syslog_collector import get_router_syslog_events

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/mcp", tags=["Model Context Protocol (MCP)"])


async def _fetch_live_rsc(router_id: uuid.UUID, claims: dict[str, Any], db: AsyncSession) -> str:
    _, client = await get_router_and_client(router_id, claims, db)
    async with _managed_client(client) as active_client:
        live = await export_router_rsc(active_client)
        return clean_rsc_export_comments(live)


async def _fetch_backup_rsc_from_db(
    target_backup_id: str,
    router_id: uuid.UUID,
    tenant_id: uuid.UUID,
    db: AsyncSession,
) -> str:
    target_backup = await db.get(RouterBackup, uuid.UUID(target_backup_id))
    if not target_backup or target_backup.tenant_id != tenant_id or target_backup.router_id != router_id:
        raise HTTPException(status_code=404, detail="Respaldo objetivo no encontrado")
    return clean_rsc_export_comments(_decrypt_backup_rsc(target_backup, tenant_id))


async def _fetch_target_rsc(
    target_backup_id: str | None,
    router_id: uuid.UUID,
    tenant_id: uuid.UUID,
    claims: dict[str, Any],
    db: AsyncSession,
) -> str:
    if not target_backup_id or target_backup_id.upper() == "LIVE":
        return await _fetch_live_rsc(router_id, claims, db)
    return await _fetch_backup_rsc_from_db(target_backup_id, router_id, tenant_id, db)


async def _handle_list_inventory(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    stmt = select(Router).options(selectinload(Router.tags)).where(Router.tenant_id == tenant_id)
    if _should_filter_user_routers(claims):
        perm_sub = select(UserRouterPermission.router_id).where(
            UserRouterPermission.tenant_id == tenant_id,
            UserRouterPermission.user_id == user_id,
            UserRouterPermission.can_read.is_(True),
        )
        stmt = stmt.where(Router.id.in_(perm_sub))
    routers = (await db.execute(stmt)).scalars().all()
    s_filter = args.get("status_filter")
    r_filter = args.get("role_filter")
    result = [
        _serialize_router_summary(r)
        for r in routers
        if _matches_status_filter(r.is_reachable, s_filter) and _matches_role_filter(r, r_filter)
    ]
    return {"total": len(result), "routers": result}


async def _handle_get_router_health(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    router_id = uuid.UUID(str(args["router_id"]))
    r, client = await get_router_and_client(router_id, claims, db)
    try:
        resource = await client.get("system/resource") or {}
        health = await client.get("system/health") or []
    finally:
        await client.close()
    temp, volt = _extract_health_metrics(health)
    return {
        "router_id": str(r.id),
        "cpu_load": resource.get("cpu-load"),
        "free_memory_mb": round(int(resource.get("free-memory", 0)) / (1024 * 1024), 2),
        "total_memory_mb": round(int(resource.get("total-memory", 0)) / (1024 * 1024), 2),
        "uptime": resource.get("uptime"),
        "temperature_c": temp,
        "voltage_v": volt,
    }


async def _monitor_single_sfp(client: Any, ifname: str) -> dict[str, Any]:
    mon = await client.post("interface/ethernet/monitor", {"numbers": ifname, "once": "true"}) or {}
    data = mon[0] if isinstance(mon, list) and mon else (mon if isinstance(mon, dict) else {})
    return _parse_sfp_monitor_entry(ifname, data)


async def _handle_check_sfp(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    router_id = uuid.UUID(str(args["router_id"]))
    _, client = await get_router_and_client(router_id, claims, db)
    ifname = str(args.get("interface_name") or "").strip()
    try:
        if ifname:
            entry = await _monitor_single_sfp(client, ifname)
            return {"router_id": str(router_id), **entry}
        eth_list = await client.get("interface/ethernet") or []
        sfp_names = [
            str(e.get("name"))
            for e in (eth_list if isinstance(eth_list, list) else [])
            if _is_sfp_interface_entry(e) and e.get("name")
        ][:16]
        if not sfp_names:
            return {
                "router_id": str(router_id),
                "auto_discovered": True,
                "status": "NO_SFP_INTERFACES_FOUND",
                "total_sfp_interfaces": 0,
                "alerts_count": 0,
                "interfaces": [],
            }
        results = [await _monitor_single_sfp(client, name) for name in sfp_names]
    finally:
        await client.close()
    alerts = [
        r
        for r in results
        if r["optical_status"] != "OPTIMAL" or r.get("sfp_rx_loss") is True or r.get("sfp_tx_fault") is True
    ]
    return {
        "router_id": str(router_id),
        "auto_discovered": True,
        "total_sfp_interfaces": len(results),
        "alerts_count": len(alerts),
        "interfaces": results,
    }


async def _handle_inspect_routing(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    router_id = uuid.UUID(str(args["router_id"]))
    _, client = await get_router_and_client(router_id, claims, db)
    proto = args.get("protocol", "all")
    bgp_data: Any = []
    ospf_data: Any = []
    try:
        if proto in ("bgp", "all"):
            bgp_data = await client.get("routing/bgp/session") or []
        if proto in ("ospf", "all"):
            ospf_data = await client.get("routing/ospf/neighbor") or []
    finally:
        await client.close()
    return {
        "router_id": str(router_id),
        "protocol": proto,
        "bgp_sessions": bgp_data,
        "ospf_neighbors": ospf_data,
    }


def _parse_int_arg(raw_val: Any, field_name: str, default: int) -> int:
    if raw_val is None:
        return default
    if isinstance(raw_val, bool):
        raise HTTPException(status_code=422, detail=f"{field_name} debe ser un número entero")
    try:
        return int(raw_val)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=f"{field_name} debe ser un número entero") from exc


def _validate_ros_diag_token(raw_val: Any, field_name: str) -> str:
    clean = str(raw_val).strip()
    if not clean or len(clean) > 64 or any(ch in clean for ch in ("\x00", "\r", "\n", " ", "\t")):
        raise HTTPException(status_code=422, detail=f"{field_name} inválido")
    return clean


def _validate_ip_family_consistency(target: str, src_addr: str | None, ip_ver: str | None) -> None:
    if ip_ver is None:
        return
    expected_version = 4 if ip_ver == "ipv4" else 6
    for label, candidate in (("target", target), ("src_address", src_addr)):
        if not candidate:
            continue
        try:
            ip_obj = ipaddress.ip_address(candidate)
        except ValueError:
            continue
        if ip_obj.version != expected_version:
            raise HTTPException(
                status_code=422,
                detail=f"{label} '{candidate}' no coincide con ip_version='{ip_ver}'",
            )


def _build_live_diag_payload(diag_tool: str, target: str, cnt: int, args: dict[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = {"address": target, "count": str(cnt)}
    if args.get("vrf"):
        body["vrf"] = _validate_ros_diag_token(args["vrf"], "vrf")
    src_addr: str | None = None
    if args.get("src_address"):
        src_addr = str(args["src_address"]).strip()
        try:
            ipaddress.ip_address(src_addr)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"src_address inválido: {src_addr}") from exc
        body["src-address"] = src_addr
    if args.get("interface"):
        body["interface"] = _validate_ros_diag_token(args["interface"], "interface")
    if args.get("size") is not None:
        size = _parse_int_arg(args["size"], "size", 0)
        if size < 28 or size > 1500:
            raise HTTPException(status_code=422, detail="size debe estar entre 28 y 1500 bytes")
        body["size"] = str(size)
    if args.get("do_not_fragment") is not None:
        if bool(args["do_not_fragment"]):
            body["do-not-fragment"] = "yes"
        elif diag_tool == "ping":
            body["do-not-fragment"] = "no"
    if diag_tool == "traceroute" and args.get("max_hops") is not None:
        max_hops = _parse_int_arg(args["max_hops"], "max_hops", 0)
        if max_hops < 1 or max_hops > 30:
            raise HTTPException(status_code=422, detail="max_hops debe estar entre 1 y 30")
        body["max-hops"] = str(max_hops)
    if args.get("ip_version"):
        ip_ver = str(args["ip_version"]).strip().lower()
        if ip_ver not in {"ipv4", "ipv6"}:
            raise HTTPException(status_code=422, detail="ip_version debe ser 'ipv4' o 'ipv6'")
        _validate_ip_family_consistency(target, src_addr, ip_ver)
    return body


async def _handle_live_diagnostic(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    router_id = uuid.UUID(str(args["router_id"]))
    diag_tool = str(args["tool"]).strip().lower()
    if diag_tool not in {"ping", "traceroute"}:
        raise HTTPException(status_code=422, detail="tool debe ser 'ping' o 'traceroute'")
    target = str(args["target"]).strip()
    if not target or any(ch in target for ch in ("\x00", "\r", "\n", " ")):
        raise HTTPException(status_code=422, detail="target inválido")
    cnt = max(1, min(_parse_int_arg(args.get("count"), "count", 4), 5))
    ros_body = _build_live_diag_payload(diag_tool, target, cnt, args)
    ep = "/ping" if diag_tool == "ping" else "/tool/traceroute"
    _, client = await get_router_and_client(router_id, claims, db)
    try:
        res = await client.post(ep, ros_body)
    finally:
        await client.close()
    summary = _summarize_ping_results(res, cnt) if diag_tool == "ping" else _summarize_traceroute_results(res)
    return {
        "router_id": str(router_id),
        "tool": diag_tool,
        "target": target,
        "count": cnt,
        "parameters": ros_body,
        "summary": summary,
        "results": res,
    }


async def _handle_config_diff(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    router_id = uuid.UUID(str(args["router_id"]))
    await _verify_mcp_router_permission(db, tenant_id, user_id, claims, router_id)
    base_id = uuid.UUID(str(args["base_backup_id"]))
    base_backup = await db.get(RouterBackup, base_id)
    if not base_backup or base_backup.tenant_id != tenant_id or base_backup.router_id != router_id:
        raise HTTPException(status_code=404, detail="Respaldo base no encontrado")
    base_rsc = clean_rsc_export_comments(_decrypt_backup_rsc(base_backup, tenant_id))
    target_rsc = await _fetch_target_rsc(args.get("target_backup_id"), router_id, tenant_id, claims, db)
    added, removed, diff_lines = _compute_diff_stats(base_rsc.splitlines(), target_rsc.splitlines())
    return {
        "router_id": str(router_id),
        "base_backup_id": str(base_id),
        "lines_added": added,
        "lines_removed": removed,
        "unified_diff": diff_lines,
    }


async def _handle_reconnect_pppoe(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    router_id = uuid.UUID(str(args["router_id"]))
    _, client = await get_router_and_client(router_id, claims, db)
    user_target = str(args["pppoe_username"])
    try:
        active = await client.get("ppp/active") or []
    finally:
        await client.close()
    item_id = _find_pppoe_item_id(active, user_target)
    if not item_id:
        raise HTTPException(status_code=404, detail=f"Sesión PPPoE para {user_target} no encontrada")
    reason = str(args.get("reason", "Operator request"))
    return await create_mcp_approval_request(
        db=db,
        tenant_id=tenant_id,
        user_id=user_id,
        router_id=router_id,
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        summary=f"MCP AI Reconnect PPPoE: {user_target}",
        justification=reason,
        ros_rest_method="POST",
        ros_rest_path="/ppp/active/remove",
        request_payload={
            ".id": item_id,
            "pppoe_username": user_target,
            "mcp_tool": "rosgrid_reconnect_pppoe_client",
        },
        extra_fields={"router_id": str(router_id), "pppoe_username": user_target, "reason": reason},
        publish_event_fn=None,
    )


async def _handle_propose_network_change(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_propose_network_change(db, tenant_id, user_id, claims, args, publish_event_fn=None)


async def _handle_run_360_diagnostics(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    req = Endpoint360Request(
        router_id=uuid.UUID(str(args["router_id"])),
        target_ip=str(args["target_ip"]),
        device_serial=args.get("device_serial"),
        interface=args.get("interface"),
    )
    res = await run_endpoint_360_diagnostics(req, claims, db)
    return res.model_dump(mode="json")


async def _handle_isolate_subscriber(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_isolate_subscriber(db, tenant_id, user_id, claims, args, publish_event_fn=None)


async def _handle_restore_subscriber(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_restore_subscriber(db, tenant_id, user_id, claims, args, publish_event_fn=None)


async def _handle_change_rate_limit(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_change_rate_limit(db, tenant_id, user_id, claims, args, publish_event_fn=None)


async def _handle_query_bgp_looking_glass(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    router_id = uuid.UUID(str(args["router_id"]))
    qtype = str(args.get("query_type", "route")).lower()
    refresh = bool(args.get("refresh", False))
    if qtype == "advertised":
        peer = str(args.get("peer_session") or args.get("peer") or "")
        return (await get_looking_glass_advertised(router_id, peer, refresh, claims, db)).model_dump(mode="json")
    prefix = str(args.get("prefix", "0.0.0.0/0"))
    return (await get_looking_glass_route(router_id, prefix, refresh, claims, db)).model_dump(mode="json")


async def _handle_check_config_drift(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return (await check_config_drift(uuid.UUID(str(args["router_id"])), db, claims)).model_dump(mode="json")


async def _handle_run_cis_audit(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return (await run_cis_audit(uuid.UUID(str(args["router_id"])), db, claims)).model_dump(mode="json")


async def _handle_detect_mass_outage(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    threshold = _parse_int_arg(args.get("threshold_onus"), "threshold_onus", 3)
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
    incidents = await detect_fiber_cuts_engine(threshold_onus=threshold, db=db, claims=effective_claims)
    serialized = [_serialize_incident(i) for i in incidents]
    return {"total_incidents": len(serialized), "incidents": serialized}


async def _fetch_and_cache_live_topology(db: AsyncSession, tenant_id: uuid.UUID) -> L2TopologyResponse:
    query = select(Router).options(selectinload(Router.vault)).where(Router.tenant_id == tenant_id)
    routers = list((await db.execute(query)).scalars().all())
    neighbors_map, poe_map = await _collect_live_topology_data(tenant_id, routers)
    topology = process_topology_graph(routers, neighbors_map, poe_map)
    await save_cached_topology(tenant_id, topology)
    return topology


async def _load_allowed_mcp_router_ids(db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID) -> set[uuid.UUID]:
    stmt = select(UserRouterPermission.router_id).where(
        UserRouterPermission.tenant_id == tenant_id,
        UserRouterPermission.user_id == user_id,
        UserRouterPermission.can_read.is_(True),
    )
    return set((await db.execute(stmt)).scalars().all())


async def _handle_get_l2_topology(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    router_id_str = args.get("router_id")
    router_id = uuid.UUID(str(router_id_str)) if router_id_str else None
    if router_id is not None:
        await _verify_mcp_router_permission(db, tenant_id, user_id, claims, router_id)
    topology = None if bool(args.get("refresh", False)) else await get_cached_topology(tenant_id)
    if not topology:
        topology = await _fetch_and_cache_live_topology(db, tenant_id)
    formatted = _format_topology_mcp_result(topology, router_id)
    if _should_filter_user_routers(claims):
        allowed_ids = {str(rid) for rid in await _load_allowed_mcp_router_ids(db, tenant_id, user_id)}
        return _filter_topology_by_allowed_routers(formatted, allowed_ids)
    return formatted


async def _handle_check_fleet_cves(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    catalog = await load_cve_catalog_async()
    router_id_str = args.get("router_id")
    if router_id_str:
        rid = uuid.UUID(str(router_id_str))
        await _verify_mcp_router_permission(db, tenant_id, user_id, claims, rid)
        r = (
            await db.execute(select(Router).where(Router.id == rid, Router.tenant_id == tenant_id))
        ).scalar_one_or_none()
        if not r:
            raise HTTPException(status_code=404, detail=f"Router {rid} no encontrado")
        return evaluate_router_cves(r.id, r.display_name, r.ros_version, catalog=catalog).model_dump(mode="json")

    fleet_stmt = select(Router).where(Router.tenant_id == tenant_id)
    if _should_filter_user_routers(claims):
        perm_sub = select(UserRouterPermission.router_id).where(
            UserRouterPermission.tenant_id == tenant_id,
            UserRouterPermission.user_id == user_id,
            UserRouterPermission.can_read.is_(True),
        )
        fleet_stmt = fleet_stmt.where(Router.id.in_(perm_sub))
    routers = list((await db.execute(fleet_stmt)).scalars().all())
    routers_data = [{"id": r.id, "display_name": r.display_name, "ros_version": r.ros_version} for r in routers]
    unanalyzed = await load_unanalyzed_cves_async()
    return evaluate_fleet_cves(routers_data, catalog=catalog, unanalyzed_cves=unanalyzed).model_dump(mode="json")


async def _handle_get_recent_syslog(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    router_id_str = args.get("router_id")
    if not router_id_str:
        raise HTTPException(status_code=400, detail="router_id es requerido")
    rid = uuid.UUID(str(router_id_str))
    limit = _parse_int_arg(args.get("limit"), "limit", 50)
    if limit < 1 or limit > 500:
        raise HTTPException(status_code=422, detail="limit debe estar entre 1 y 500")
    since_minutes: int | None = None
    if args.get("since_minutes") is not None:
        since_minutes = _parse_int_arg(args["since_minutes"], "since_minutes", 0)
        if since_minutes < 1 or since_minutes > 10080:
            raise HTTPException(status_code=422, detail="since_minutes debe estar entre 1 y 10080")
    await _verify_tenant_resource_ownership(db, Router, rid, tenant_id, "Router")
    await _verify_mcp_router_permission(db, tenant_id, user_id, claims, rid)
    severity_min = args.get("severity_min")
    topic_contains = args.get("topic_contains")
    search_text = args.get("search_text")
    include_local = bool(args.get("include_router_local_log", False))

    events = await get_router_syslog_events(tenant_id, rid, limit=limit)
    serialized = [e.model_dump(mode="json") for e in events]
    filtered = _filter_syslog_events(
        serialized,
        severity_min=str(severity_min) if severity_min else None,
        topic_contains=str(topic_contains) if topic_contains else None,
        search_text=str(search_text) if search_text else None,
        since_minutes=since_minutes,
    )
    response: dict[str, Any] = {
        "router_id": str(rid),
        "total_events": len(filtered),
        "events": filtered,
    }
    if include_local:
        try:
            _, client = await get_router_and_client(rid, claims, db)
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
            local_norm = _normalize_router_local_log(raw_local, limit=limit)
            local_filtered = _filter_syslog_events(
                local_norm,
                severity_min=str(severity_min) if severity_min else None,
                topic_contains=str(topic_contains) if topic_contains else None,
                search_text=str(search_text) if search_text else None,
                since_minutes=None,
            )
            response["router_local_events_count"] = len(local_filtered)
            response["router_local_events"] = local_filtered
    return response


async def _handle_execute_poe_aware_upgrade(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_execute_poe_aware_upgrade(
        db,
        tenant_id,
        user_id,
        claims,
        args,
        resolve_upgrade_stages_fn=_resolve_upgrade_stages,
        publish_event_fn=None,
    )


async def _handle_search_mikrotik_docs(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    from src.services.mcp_tools.docs_tools import handle_search_mikrotik_docs_async

    return await handle_search_mikrotik_docs_async(args)


async def _handle_get_mikrotik_doc_topic(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    from src.services.mcp_tools.docs_tools import handle_get_mikrotik_doc_topic_async

    return await handle_get_mikrotik_doc_topic_async(args)


async def _handle_get_platform_diagnostics(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    from src.services.diagnostics_and_siem import get_tenant_platform_diagnostics_summary

    max_events = min(max(_parse_int_arg(args.get("max_events"), "max_events", 25), 1), 50)
    min_level = str(args.get("min_level") or "WARNING").strip().upper()
    if min_level not in _ALLOWED_DIAG_LEVELS:
        raise HTTPException(
            status_code=422,
            detail=f"min_level inválido: {min_level} (use WARNING, ERROR o CRITICAL)",
        )
    return await get_tenant_platform_diagnostics_summary(
        tenant_id=str(tenant_id), max_events=max_events, min_level=min_level
    )


async def _handle_search_subscribers(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_search_subscribers(db, tenant_id, user_id, claims, args)


async def _handle_list_bandwidth_profiles(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_list_bandwidth_profiles(db, tenant_id, user_id, claims, args)


async def _handle_list_router_backups(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_list_router_backups(db, tenant_id, user_id, claims, args)


async def _handle_get_operational_context(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_get_operational_context(db, tenant_id, user_id, claims, args)


async def _handle_query_routeros_readonly(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_query_routeros_readonly(
        db, tenant_id, user_id, claims, args, get_router_and_client_fn=get_router_and_client
    )


async def _handle_inspect_interfaces_and_l1(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_inspect_interfaces_and_l1(
        db, tenant_id, user_id, claims, args, get_router_and_client_fn=get_router_and_client
    )


async def _handle_detect_traffic_anomalies(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_detect_traffic_anomalies(
        db,
        tenant_id,
        user_id,
        claims,
        args,
        get_router_and_client_fn=get_router_and_client,
        analyze_connections_fn=_analyze_connections,
    )


async def _handle_inspect_isp_services(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_inspect_isp_services(
        db,
        tenant_id,
        user_id,
        claims,
        args,
        get_router_and_client_fn=get_router_and_client,
        verify_feature_flag_fn=verify_mcp_feature_flag,
    )


async def _handle_profile_router_performance(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_profile_router_performance(
        db, tenant_id, user_id, claims, args, get_router_and_client_fn=get_router_and_client
    )


async def _handle_inspect_routing_deep(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_inspect_routing_deep(
        db, tenant_id, user_id, claims, args, get_router_and_client_fn=get_router_and_client
    )


async def _handle_router_triage_snapshot(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_router_triage_snapshot(
        db,
        tenant_id,
        user_id,
        claims,
        args,
        get_router_and_client_fn=get_router_and_client,
        get_syslog_fn=get_router_syslog_events,
    )


async def _handle_trace_subscriber_path(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_trace_subscriber_path(
        db,
        tenant_id,
        user_id,
        claims,
        args,
        get_router_and_client_fn=get_router_and_client,
        get_syslog_fn=get_router_syslog_events,
    )


async def _handle_query_historical_metrics(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_query_historical_metrics(db, tenant_id, user_id, claims, args, redis_factory=get_redis_client)


async def _load_resource_l2_topology(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any]
) -> dict[str, Any]:
    await verify_mcp_feature_flag(db, tenant_id, "l2_topology_enabled")
    return await _handle_get_l2_topology(db, tenant_id, user_id, claims, {"refresh": False})


TOOL_HANDLERS_MAP: dict[str, McpToolHandler] = {
    "rosgrid_list_inventory": _handle_list_inventory,
    "rosgrid_get_router_health": _handle_get_router_health,
    "rosgrid_check_sfp_optical_ddm": _handle_check_sfp,
    "rosgrid_inspect_routing_bgp_ospf": _handle_inspect_routing,
    "rosgrid_run_live_diagnostic": _handle_live_diagnostic,
    "rosgrid_compare_config_diff": _handle_config_diff,
    "rosgrid_reconnect_pppoe_client": _handle_reconnect_pppoe,
    "rosgrid_propose_network_change": _handle_propose_network_change,
    "rosgrid_run_360_diagnostics": _handle_run_360_diagnostics,
    "rosgrid_isolate_subscriber": _handle_isolate_subscriber,
    "rosgrid_restore_subscriber": _handle_restore_subscriber,
    "rosgrid_change_rate_limit": _handle_change_rate_limit,
    "rosgrid_change_subscriber_rate_limit": _handle_change_rate_limit,
    "rosgrid_query_bgp_looking_glass": _handle_query_bgp_looking_glass,
    "rosgrid_check_config_drift": _handle_check_config_drift,
    "rosgrid_run_cis_audit": _handle_run_cis_audit,
    "rosgrid_detect_mass_outage": _handle_detect_mass_outage,
    "rosgrid_get_l2_topology": _handle_get_l2_topology,
    "rosgrid_check_fleet_cves": _handle_check_fleet_cves,
    "rosgrid_get_recent_syslog": _handle_get_recent_syslog,
    "rosgrid_execute_poe_aware_upgrade": _handle_execute_poe_aware_upgrade,
    "rosgrid_search_mikrotik_docs": _handle_search_mikrotik_docs,
    "rosgrid_get_mikrotik_doc_topic": _handle_get_mikrotik_doc_topic,
    "rosgrid_get_platform_diagnostics": _handle_get_platform_diagnostics,
    "rosgrid_search_subscribers": _handle_search_subscribers,
    "rosgrid_list_bandwidth_profiles": _handle_list_bandwidth_profiles,
    "rosgrid_list_router_backups": _handle_list_router_backups,
    "rosgrid_get_operational_context": _handle_get_operational_context,
    "rosgrid_query_routeros_readonly": _handle_query_routeros_readonly,
    "rosgrid_inspect_interfaces_and_l1": _handle_inspect_interfaces_and_l1,
    "rosgrid_detect_traffic_anomalies": _handle_detect_traffic_anomalies,
    "rosgrid_inspect_isp_services": _handle_inspect_isp_services,
    "rosgrid_profile_router_performance": _handle_profile_router_performance,
    "rosgrid_inspect_routing_deep": _handle_inspect_routing_deep,
    "rosgrid_router_triage_snapshot": _handle_router_triage_snapshot,
    "rosgrid_trace_subscriber_path": _handle_trace_subscriber_path,
    "rosgrid_query_historical_metrics": _handle_query_historical_metrics,
}


async def _record_mcp_audit(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    client_ip: str,
    tool_name: str,
    args: dict[str, Any],
) -> None:
    await record_mcp_audit(db, tenant_id, user_id, claims, client_ip, tool_name, args, audit_writer=write_audit_log)


@router.post("", response_model=McpJsonRpcResponse)
async def mcp_endpoint(
    request: Request,
    body: McpJsonRpcRequest,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> McpJsonRpcResponse:
    """Punto de enlace MCP Streamable HTTP (JSON-RPC 2.0 v2) protegido por RBAC, CIDR y WORM audit."""
    if not settings.ROSGRID_MCP_ENABLED:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="MCP endpoint is disabled")
    verify_mcp_role(claims)
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    client_ip = _extract_client_ip(request)
    await verify_mcp_user_access(db, tenant_id, user_id, client_ip)
    await verify_mcp_tenant_enabled(db, tenant_id)
    is_mutation = body.method == "tools/call" and str(body.params.get("name") or "") in MCP_MUTATION_TOOLS
    await check_mcp_rate_limit(tenant_id, user_id, redis_factory=get_redis_client, is_mutation=is_mutation)
    await set_tenant_context(db, tenant_id, is_superadmin=False)
    return await dispatch_mcp_method(
        body,
        db,
        tenant_id,
        user_id,
        claims,
        client_ip,
        handlers_map=TOOL_HANDLERS_MAP,
        feature_verifier=_verify_mcp_tenant_feature,
        audit_recorder=_record_mcp_audit,
        load_skill_fn=_load_skill_markdown,
        load_topology_fn=_load_resource_l2_topology,
    )


def _load_skill_markdown() -> str:
    return _svc_load_skill_markdown(_SKILL_CANDIDATE_PATHS)


@router.get("/skill", summary="Consulta pública de la Skill oficial rosgrid-noc-operator")
async def get_mcp_skill(format: str | None = None) -> Response:
    """Retorna las instrucciones operativas (SKILL.md) de la Skill oficial rosgrid-noc-operator."""
    if not settings.ROSGRID_MCP_ENABLED:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="MCP endpoint is disabled")
    skill_text = _load_skill_markdown()
    if format == "json":
        return JSONResponse(
            content={"name": "rosgrid-noc-operator", "version": settings.VERSION, "content": skill_text}
        )
    return Response(
        content=skill_text,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": "inline; filename=SKILL.md"},
    )


__all__ = [
    "CriticalActionTypeEnum",
    "MCP_MUTATION_TOOLS",
    "MCP_TOOLS_CATALOG",
    "TOOL_HANDLERS_MAP",
    "_SKILL_CANDIDATE_PATHS",
    "_classify_optical_rx",
    "_extract_client_ip",
    "_extract_health_metrics",
    "_extract_metric_by_name",
    "_find_pppoe_item_id",
    "_format_topology_mcp_result",
    "_is_trusted_proxy_peer",
    "_load_skill_markdown",
    "_match_pppoe_entry",
    "_matches_role_filter",
    "_matches_status_filter",
    "_normalize_mikrotik_doc_path",
    "_parse_rx_power",
    "_record_mcp_audit",
    "_resolve_critical_action",
    "_serialize_incident",
    "_serialize_router_summary",
    "_should_filter_user_routers",
    "_verify_ip_in_cidrs",
    "_verify_mcp_router_permission",
    "_verify_mcp_tenant_feature",
    "_verify_tenant_resource_ownership",
    "get_mcp_skill",
    "mcp_endpoint",
    "router",
]
