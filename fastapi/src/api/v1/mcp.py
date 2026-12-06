# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoint MCP Protegido (/api/v1/mcp JSON-RPC 2.0 Streamable HTTP) para agentes IA.

Fachada delgada de enrutamiento e inyección de adaptadores: toda la lógica de negocio
vive modularizada en ``src.services.mcp_tools`` respetando límites de capas (0 ``services -> api``).
"""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import get_current_user_claims
from src.api.v1.backups import (
    _compute_diff_stats,
    _decrypt_backup_rsc,
    _managed_client,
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
from src.models.operations import CriticalActionTypeEnum
from src.redis_layer.client import get_redis_client
from src.schemas.mcp import McpJsonRpcRequest, McpJsonRpcResponse
from src.schemas.topology_l2 import L2TopologyResponse
from src.services.cve_matcher import (
    load_cve_catalog_async,
    load_unanalyzed_cves_async,
)
from src.services.mcp_tools.approvals import (
    handle_change_rate_limit,
    handle_execute_poe_aware_upgrade,
    handle_isolate_subscriber,
    handle_propose_network_change,
    handle_restore_subscriber,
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
    handle_get_mikrotik_doc_topic_async,
    handle_search_mikrotik_docs_async,
)
from src.services.mcp_tools.docs_tools import (
    load_skill_markdown as _svc_load_skill_markdown,
)
from src.services.mcp_tools.docs_tools import (
    normalize_mikrotik_doc_path as _normalize_mikrotik_doc_path,
)
from src.services.mcp_tools.fleet_ops import (
    fetch_and_cache_live_topology as _svc_fetch_and_cache_live_topology,
)
from src.services.mcp_tools.fleet_ops import (
    handle_check_config_drift,
    handle_check_fleet_cves,
    handle_detect_mass_outage,
    handle_get_l2_topology,
    handle_get_platform_diagnostics,
    handle_get_recent_syslog,
    handle_query_bgp_looking_glass,
    handle_run_360_diagnostics,
    handle_run_cis_audit,
)
from src.services.mcp_tools.fleet_ops import (
    load_allowed_mcp_router_ids as _svc_load_allowed_mcp_router_ids,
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
    find_pppoe_item_id as _find_pppoe_item_id,
)
from src.services.mcp_tools.helpers import (
    format_topology_mcp_result as _format_topology_mcp_result,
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
    parse_rx_power as _parse_rx_power,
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
from src.services.mcp_tools.router_ops import (
    fetch_backup_rsc_from_db as _svc_fetch_backup_rsc_from_db,
)
from src.services.mcp_tools.router_ops import (
    fetch_live_rsc as _svc_fetch_live_rsc,
)
from src.services.mcp_tools.router_ops import (
    handle_check_sfp,
    handle_config_diff,
    handle_get_router_health,
    handle_inspect_routing,
    handle_list_inventory,
    handle_live_diagnostic,
    handle_reconnect_pppoe,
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
    save_cached_topology,
)
from src.workers.syslog_collector import get_router_syslog_events

router = APIRouter(prefix="/mcp", tags=["Model Context Protocol (MCP)"])


async def _fetch_live_rsc(router_id: uuid.UUID, claims: dict[str, Any], db: AsyncSession) -> str:
    return await _svc_fetch_live_rsc(
        router_id,
        claims,
        db,
        get_router_and_client_fn=get_router_and_client,
        managed_client_fn=_managed_client,
        export_rsc_fn=export_router_rsc,
    )


async def _fetch_backup_rsc_from_db(
    target_backup_id: str, router_id: uuid.UUID, tenant_id: uuid.UUID, db: AsyncSession
) -> str:
    return await _svc_fetch_backup_rsc_from_db(
        target_backup_id, router_id, tenant_id, db, decrypt_backup_rsc_fn=_decrypt_backup_rsc
    )


async def _fetch_and_cache_live_topology(db: AsyncSession, tenant_id: uuid.UUID) -> L2TopologyResponse:
    return await _svc_fetch_and_cache_live_topology(
        db,
        tenant_id,
        collect_live_topology_fn=_collect_live_topology_data,
        save_cached_topology_fn=save_cached_topology,
    )


async def _load_allowed_mcp_router_ids(db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID) -> set[uuid.UUID]:
    return await _svc_load_allowed_mcp_router_ids(db, tenant_id, user_id)


async def _handle_list_inventory(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_list_inventory(db, tenant_id, user_id, claims, args)


async def _handle_get_router_health(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_get_router_health(
        db, tenant_id, user_id, claims, args, get_router_and_client_fn=get_router_and_client
    )


async def _handle_check_sfp(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_check_sfp(db, tenant_id, user_id, claims, args, get_router_and_client_fn=get_router_and_client)


async def _handle_inspect_routing(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_inspect_routing(
        db, tenant_id, user_id, claims, args, get_router_and_client_fn=get_router_and_client
    )


async def _handle_live_diagnostic(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_live_diagnostic(
        db, tenant_id, user_id, claims, args, get_router_and_client_fn=get_router_and_client
    )


async def _handle_config_diff(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_config_diff(
        db,
        tenant_id,
        user_id,
        claims,
        args,
        verify_router_perm_fn=_verify_mcp_router_permission,
        decrypt_backup_rsc_fn=_decrypt_backup_rsc,
        compute_diff_stats_fn=_compute_diff_stats,
        get_router_and_client_fn=get_router_and_client,
        managed_client_fn=_managed_client,
        export_rsc_fn=export_router_rsc,
    )


async def _handle_reconnect_pppoe(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_reconnect_pppoe(
        db, tenant_id, user_id, claims, args, get_router_and_client_fn=get_router_and_client
    )


async def _handle_propose_network_change(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_propose_network_change(db, tenant_id, user_id, claims, args, publish_event_fn=None)


async def _handle_run_360_diagnostics(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_run_360_diagnostics(
        db, tenant_id, user_id, claims, args, run_360_fn=run_endpoint_360_diagnostics
    )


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
    return await handle_query_bgp_looking_glass(
        db,
        tenant_id,
        user_id,
        claims,
        args,
        get_route_fn=get_looking_glass_route,
        get_advertised_fn=get_looking_glass_advertised,
    )


async def _handle_check_config_drift(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_check_config_drift(db, tenant_id, user_id, claims, args, check_drift_fn=check_config_drift)


async def _handle_run_cis_audit(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_run_cis_audit(db, tenant_id, user_id, claims, args, run_cis_fn=run_cis_audit)


async def _handle_detect_mass_outage(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_detect_mass_outage(
        db, tenant_id, user_id, claims, args, detect_fiber_cuts_fn=detect_fiber_cuts_engine
    )


async def _handle_get_l2_topology(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_get_l2_topology(
        db,
        tenant_id,
        user_id,
        claims,
        args,
        verify_ownership_fn=_verify_tenant_resource_ownership,
        verify_router_perm_fn=_verify_mcp_router_permission,
        get_cached_topology_fn=get_cached_topology,
        fetch_live_topology_fn=_fetch_and_cache_live_topology,
        load_allowed_router_ids_fn=_load_allowed_mcp_router_ids,
    )


async def _handle_check_fleet_cves(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_check_fleet_cves(
        db,
        tenant_id,
        user_id,
        claims,
        args,
        verify_router_perm_fn=_verify_mcp_router_permission,
        load_cve_catalog_fn=load_cve_catalog_async,
        load_unanalyzed_cves_fn=load_unanalyzed_cves_async,
    )


async def _handle_get_recent_syslog(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_get_recent_syslog(
        db,
        tenant_id,
        user_id,
        claims,
        args,
        verify_ownership_fn=_verify_tenant_resource_ownership,
        verify_router_perm_fn=_verify_mcp_router_permission,
        get_syslog_fn=get_router_syslog_events,
        get_router_and_client_fn=get_router_and_client,
    )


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
    return await handle_search_mikrotik_docs_async(args)


async def _handle_get_mikrotik_doc_topic(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_get_mikrotik_doc_topic_async(args)


async def _handle_get_platform_diagnostics(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    return await handle_get_platform_diagnostics(db, tenant_id, user_id, claims, args)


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
