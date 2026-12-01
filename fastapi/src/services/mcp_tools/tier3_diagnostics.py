# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Herramientas MCP Tier-3 ISP profundo, snapshots compuestos e histórico (Fase 3: #32-#36)."""

import ipaddress
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import HTTPException, status
from sqlalchemy import String, cast, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.core.config import settings
from src.core.ssrf import is_safe_outbound_url_async
from src.models.core import UserRouterPermission
from src.models.inventory import Router
from src.models.ipam import IPAMAddress, SubscriberDevice
from src.models.operations import ApprovalStatusEnum, SlaProbeMetric
from src.redis_layer.client import get_redis_client
from src.services.mcp_tools.discovery import (
    _query_approvals_context,
    _query_audit_context,
    _query_maintenance_context,
)
from src.services.mcp_tools.helpers import (
    extract_health_metrics,
    parse_bool_arg,
    parse_bool_flag,
    serialize_subscriber_summary,
    should_filter_user_routers,
)
from src.services.mcp_tools.isp_diagnostics import (
    GetRouterClientFn,
    _close_if_needed,
    _merge_interface_l1_record,
    _parse_queue_dropped,
    _safe_get,
    _safe_int,
    evaluate_conntrack_summary,
)
from src.services.mcp_tools.readonly_query import (
    clamp_readonly_limit,
    sanitize_ros_readonly_payload,
)
from src.services.mcp_tools.security import (
    verify_mcp_router_permission,
    verify_tenant_resource_ownership,
)

logger = logging.getLogger(__name__)

GetSyslogFn = Callable[..., Awaitable[list[Any]]]

_RFC_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
    r"(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)*$"
)

_HISTORY_WINDOW_SECONDS: dict[str, tuple[int, int]] = {
    "15m": (900, 30),
    "1h": (3600, 60),
    "6h": (21600, 300),
    "24h": (86400, 900),
    "7d": (604800, 3600),
}

_PROMQL_METRIC_ALLOWLIST: dict[str, str] = {
    "cpu": "rosgrid_router_cpu_percent",
    "memory": "rosgrid_router_memory_usage_ratio",
    "temperature": "rosgrid_router_temperature_celsius",
    "voltage": "rosgrid_router_voltage_volts",
    "uptime": "rosgrid_router_uptime_seconds",
    "status": "rosgrid_router_status",
    "syslog_critical": "rosgrid_router_syslog_critical_events_total",
}

_ALLOWED_HISTORY_METRICS: frozenset[str] = frozenset({"all", "sla", *_PROMQL_METRIC_ALLOWLIST})


def _parse_cpu_cores(raw_cpus: Any) -> tuple[list[dict[str, Any]], int, bool]:
    cores: list[dict[str, Any]] = []
    max_load = 0
    for idx, entry in enumerate(raw_cpus if isinstance(raw_cpus, list) else []):
        if not isinstance(entry, dict):
            continue
        load = _safe_int(entry.get("load"))
        max_load = max(max_load, load)
        cores.append(
            {
                "cpu": str(entry.get("cpu") or f"cpu{idx}"),
                "load_pct": load,
                "irq_pct": _safe_int(entry.get("irq")),
                "disk_pct": _safe_int(entry.get("disk")),
            }
        )
    return cores, max_load, max_load >= 90


def _extract_fastpath_summary(ip_settings: Any) -> dict[str, Any]:
    data = (
        ip_settings[0]
        if isinstance(ip_settings, list) and ip_settings
        else (ip_settings if isinstance(ip_settings, dict) else {})
    )
    return {
        "allow_fast_path": parse_bool_flag(data.get("allow-fast-path")),
        "ipv4_fast_path_active": parse_bool_flag(data.get("ipv4-fast-path-active")),
        "ipv4_fasttrack_active": parse_bool_flag(data.get("ipv4-fasttrack-active")),
        "ipv4_fasttrack_packets": _safe_int(data.get("ipv4-fasttrack-packets")),
        "ipv4_fasttrack_bytes": _safe_int(data.get("ipv4-fasttrack-bytes")),
    }


def _extract_l3hw_summary(switches: Any) -> dict[str, Any]:
    if not isinstance(switches, list) or not switches:
        return {"supported": False, "l3_hw_offloading_enabled": False, "switches": []}
    items = [
        {
            "name": str(s.get("name") or ""),
            "type": s.get("type"),
            "l3_hw_offloading": parse_bool_flag(s.get("l3-hw-offloading")),
        }
        for s in switches
        if isinstance(s, dict)
    ]
    return {
        "supported": True,
        "l3_hw_offloading_enabled": any(i["l3_hw_offloading"] is True for i in items),
        "switches": items,
    }


def _parse_profile_usage(entry: dict[str, Any]) -> float:
    raw = str(entry.get("usage") or "0").replace("%", "").strip()
    try:
        return float(raw)
    except ValueError:
        return 0.0


async def _run_bounded_tool_profile(
    client: Any,
    *,
    cpu_load: int,
    include_profile: bool,
    duration_seconds: int,
    force_on_high_cpu: bool,
) -> tuple[list[dict[str, Any]], str | None]:
    if not include_profile:
        return [], "DISABLED_BY_CALLER"
    if cpu_load >= 95 and not force_on_high_cpu:
        return [], "CPU_SATURATION_GUARD_ACTIVE"
    try:
        raw = await client.post("tool/profile", {"duration": f"{duration_seconds}s"})
    except Exception as exc:
        logger.debug("/tool/profile no disponible en router: %s", exc)
        return [], "TOOL_PROFILE_UNAVAILABLE"
    rows = [r for r in (raw if isinstance(raw, list) else []) if isinstance(r, dict)]
    rows.sort(key=_parse_profile_usage, reverse=True)
    return sanitize_ros_readonly_payload(rows[:15]), None


async def handle_profile_router_performance(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    get_router_and_client_fn: GetRouterClientFn,
) -> dict[str, Any]:
    """Tool #32: Perfilado de rendimiento CPU/núcleos/FastTrack/L3HW y /tool/profile con guarda >=95%."""
    router_id = uuid.UUID(str(args["router_id"]))
    include_profile = parse_bool_arg(args.get("include_profile"), "include_profile", True)
    duration = clamp_readonly_limit(args.get("duration_seconds"), default=2, maximum=3, field_name="duration_seconds")
    force_on_high_cpu = parse_bool_arg(args.get("force_on_high_cpu"), "force_on_high_cpu", False)

    _, client = await get_router_and_client_fn(router_id, claims, db)
    try:
        resource = await _safe_get(client, "system/resource", {})
        raw_cpus = await _safe_get(client, "system/resource/cpu", [])
        ip_settings = await _safe_get(client, "ip/settings", {})
        switches = await _safe_get(client, "interface/ethernet/switch", [])
        res_dict = resource if isinstance(resource, dict) else {}
        cpu_load = _safe_int(res_dict.get("cpu-load"))
        profile_top, skip_reason = await _run_bounded_tool_profile(
            client,
            cpu_load=cpu_load,
            include_profile=include_profile,
            duration_seconds=duration,
            force_on_high_cpu=force_on_high_cpu,
        )
    finally:
        await _close_if_needed(client)

    cores, max_core_load, single_core_sat = _parse_cpu_cores(raw_cpus)
    total_mem = _safe_int(res_dict.get("total-memory"))
    free_mem = _safe_int(res_dict.get("free-memory"))
    mem_used_pct = round(((total_mem - free_mem) / total_mem) * 100.0, 2) if total_mem > 0 else 0.0
    return {
        "router_id": str(router_id),
        "cpu_load_pct": cpu_load,
        "cpu_count": _safe_int(res_dict.get("cpu-count"), default=len(cores) or 1),
        "memory_used_pct": mem_used_pct,
        "uptime": res_dict.get("uptime"),
        "single_core_saturation": single_core_sat,
        "max_core_load_pct": max_core_load,
        "cpu_cores": cores,
        "fastpath_fasttrack": _extract_fastpath_summary(ip_settings),
        "l3_hw_offloading": _extract_l3hw_summary(switches),
        "profile_skipped_reason": skip_reason,
        "profile_top_consumers": profile_top,
    }


async def _fetch_inactive_routes(client: Any, path: str, limit: int) -> list[dict[str, Any]]:
    try:
        rows = await client.post(
            f"{path}/print",
            {
                ".query": ["active=false"],
                ".proplist": ["dst-address", "gateway", "routing-table", "distance", "active", "inactive", "blackhole"],
            },
        )
    except Exception as exc:
        logger.debug("Consulta de rutas inactivas '%s' degradada: %s", path, exc)
        return []
    if not isinstance(rows, list):
        return []
    sanitized = sanitize_ros_readonly_payload([r for r in rows if isinstance(r, dict)][:limit])
    return sanitized if isinstance(sanitized, list) else []


async def _fetch_mpls_transport(client: Any) -> dict[str, Any]:
    try:
        ldp = await client.get("mpls/ldp/neighbor")
        vpls = await client.get("interface/vpls")
    except Exception as exc:
        logger.debug("Paquete MPLS no instalado o no disponible: %s", exc)
        return {"mpls_package_installed": False, "ldp_neighbors": [], "vpls_interfaces": []}
    return {
        "mpls_package_installed": True,
        "ldp_neighbors": sanitize_ros_readonly_payload(ldp) if isinstance(ldp, list) else [],
        "vpls_interfaces": sanitize_ros_readonly_payload(vpls) if isinstance(vpls, list) else [],
    }


async def _fetch_radius_health(client: Any) -> dict[str, Any]:
    servers = await _safe_get(client, "radius", [])
    sanitized_servers = sanitize_ros_readonly_payload(servers) if isinstance(servers, list) else []
    monitors: list[dict[str, Any]] = []
    if sanitized_servers:
        ids = ",".join(str(s.get(".id")) for s in sanitized_servers[:8] if isinstance(s, dict) and s.get(".id"))
        if ids:
            try:
                mon = await client.post("radius/monitor", {"numbers": ids, "once": "true"})
                if isinstance(mon, list):
                    monitors = sanitize_ros_readonly_payload(mon)
                elif isinstance(mon, dict):
                    monitors = [sanitize_ros_readonly_payload(mon)]
            except Exception as exc:
                logger.debug("/radius/monitor degradado: %s", exc)
    total_timeouts = sum(_safe_int(m.get("timeouts")) for m in monitors if isinstance(m, dict))
    total_bad = sum(_safe_int(m.get("bad-replies")) for m in monitors if isinstance(m, dict))
    return {
        "servers_count": len(sanitized_servers),
        "servers": sanitized_servers,
        "monitor_stats": monitors,
        "total_timeouts": total_timeouts,
        "total_bad_replies": total_bad,
    }


def _is_valid_dns_payload(res: Any) -> bool:
    if isinstance(res, list):
        return bool(res) and not all(isinstance(item, dict) and "error" in item for item in res)
    if isinstance(res, dict):
        return bool(res) and "error" not in res
    if isinstance(res, str):
        return bool(res.strip())
    return False


async def _fallback_dns_cache_lookup(client: Any, clean: str, primary_error: str) -> dict[str, Any]:
    try:
        cache_res = await client.post("ip/dns/cache/print", {".query": [f"name={clean}"]})
    except Exception as cache_exc:
        logger.debug("Fallback ip/dns/cache/print degradado para '%s': %s", clean, cache_exc)
        return {"domain": clean, "resolved": False, "source": "ip/dns/cache", "error": primary_error}
    if not _is_valid_dns_payload(cache_res):
        return {"domain": clean, "resolved": False, "source": "ip/dns/cache", "error": primary_error}
    payload_list = cache_res if isinstance(cache_res, list) else [cache_res]
    return {
        "domain": clean,
        "resolved": True,
        "source": "ip/dns/cache",
        "result": sanitize_ros_readonly_payload(payload_list),
    }


async def _run_optional_dns_lookup(client: Any, domain: str | None) -> dict[str, Any] | None:
    if not domain:
        return None
    clean = str(domain).strip().lower()
    if not _RFC_HOSTNAME_RE.fullmatch(clean):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"dns_test_domain inválido según RFC 1123: {clean}",
        )
    try:
        res = await client.post("tool/dns-lookup", {"name": clean})
    except Exception as exc:
        return await _fallback_dns_cache_lookup(client, clean, str(exc))
    if _is_valid_dns_payload(res):
        return {
            "domain": clean,
            "resolved": True,
            "source": "tool/dns-lookup",
            "result": sanitize_ros_readonly_payload(res),
        }
    primary_err = (
        str(res.get("detail") or res.get("message") or "tool/dns-lookup devolvió error")
        if isinstance(res, dict) and "error" in res
        else "tool/dns-lookup devolvió respuesta vacía"
    )
    return await _fallback_dns_cache_lookup(client, clean, primary_err)


async def handle_inspect_routing_deep(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    get_router_and_client_fn: GetRouterClientFn,
) -> dict[str, Any]:
    """Tool #33: Enrutamiento profundo (BFD, BGP connections, filters, rutas inactivas, MPLS, RADIUS, DNS)."""
    router_id = uuid.UUID(str(args["router_id"]))
    limit = clamp_readonly_limit(args.get("limit"), default=50, maximum=100)
    dns_domain = args.get("dns_test_domain")
    if dns_domain and not _RFC_HOSTNAME_RE.fullmatch(str(dns_domain).strip()):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"dns_test_domain inválido según RFC 1123: {dns_domain}",
        )

    _, client = await get_router_and_client_fn(router_id, claims, db)
    try:
        bfd = await _safe_get(client, "routing/bfd/session", [])
        bgp_conn = await _safe_get(client, "routing/bgp/connection", [])
        filters = await _safe_get(client, "routing/filter/rule", [])
        inactive_v4 = await _fetch_inactive_routes(client, "ip/route", limit)
        inactive_v6 = await _fetch_inactive_routes(client, "ipv6/route", limit)
        mpls = await _fetch_mpls_transport(client)
        radius = await _fetch_radius_health(client)
        dns_probe = await _run_optional_dns_lookup(client, str(dns_domain) if dns_domain else None)
    finally:
        await _close_if_needed(client)

    return {
        "router_id": str(router_id),
        "bfd_sessions": sanitize_ros_readonly_payload(bfd) if isinstance(bfd, list) else [],
        "bgp_connections": sanitize_ros_readonly_payload(bgp_conn) if isinstance(bgp_conn, list) else [],
        "routing_filter_rules": (sanitize_ros_readonly_payload(filters) if isinstance(filters, list) else [])[:limit],
        "inactive_ipv4_routes": inactive_v4,
        "inactive_ipv6_routes": inactive_v6,
        "mpls_transport": mpls,
        "radius_health": radius,
        "dns_probe": dns_probe,
    }


def _collect_triage_findings(
    cpu_load: int,
    single_core_sat: bool,
    iface_anomalies: list[dict[str, Any]],
    degraded_routing: dict[str, Any],
    conntrack: dict[str, Any],
    top_drop_queues: list[dict[str, Any]],
) -> tuple[str, list[str]]:
    findings: list[str] = []
    severity = "HEALTHY"
    if cpu_load >= 90 or single_core_sat:
        severity = "CRITICAL"
        findings.append(f"Saturación de CPU detectada (global={cpu_load}%, single_core_sat={single_core_sat})")
    elif cpu_load >= 75:
        severity = "WARNING"
        findings.append(f"Carga de CPU elevada ({cpu_load}%)")
    if conntrack["status"] == "CRITICAL":
        severity = "CRITICAL"
        findings.append(f"Conntrack crítico al {conntrack['utilization_pct']}%")
    elif conntrack["status"] == "WARNING" and severity == "HEALTHY":
        severity = "WARNING"
        findings.append(f"Conntrack elevado al {conntrack['utilization_pct']}%")
    if iface_anomalies:
        if severity == "HEALTHY":
            severity = "WARNING"
        findings.append(f"{len(iface_anomalies)} interfaz(ces) con anomalías L1/L2")
    degraded_total = (
        len(degraded_routing["bgp_down"]) + len(degraded_routing["ospf_degraded"]) + len(degraded_routing["bfd_down"])
    )
    if degraded_total > 0:
        severity = "CRITICAL"
        findings.append(f"{degraded_total} sesión(es) de enrutamiento BGP/OSPF/BFD degradadas")
    if top_drop_queues:
        if severity == "HEALTHY":
            severity = "WARNING"
        findings.append(f"{len(top_drop_queues)} cola(s) QoS con descartes activos")
    return severity, findings


def _extract_degraded_routing(bgp: Any, ospf: Any, bfd: Any) -> dict[str, Any]:
    bgp_down = [
        sanitize_ros_readonly_payload(s)
        for s in (bgp if isinstance(bgp, list) else [])
        if isinstance(s, dict)
        and str(s.get("state") or "").lower() != "established"
        and not parse_bool_flag(s.get("established"))
    ]
    ospf_bad = [
        sanitize_ros_readonly_payload(o)
        for o in (ospf if isinstance(ospf, list) else [])
        if isinstance(o, dict) and str(o.get("state") or "").lower() != "full"
    ]
    bfd_down = [
        sanitize_ros_readonly_payload(b)
        for b in (bfd if isinstance(bfd, list) else [])
        if isinstance(b, dict) and str(b.get("state") or "").lower() != "up"
    ]
    return {"bgp_down": bgp_down, "ospf_degraded": ospf_bad, "bfd_down": bfd_down}


async def _safe_fetch_syslog(
    get_syslog_fn: GetSyslogFn, tenant_id: uuid.UUID, router_id: uuid.UUID, *, limit: int
) -> list[Any]:
    try:
        events = await get_syslog_fn(tenant_id, router_id, limit=limit)
        return list(events) if isinstance(events, list) else []
    except Exception as exc:
        logger.debug("Lectura Syslog KeyDB degradada para router %s: %s", router_id, exc)
        return []


async def handle_router_triage_snapshot(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    get_router_and_client_fn: GetRouterClientFn,
    get_syslog_fn: GetSyslogFn,
) -> dict[str, Any]:
    """Tool #34: Snapshot NOC compuesto (1 llamada = hardware, L1, routing, conntrack, QoS, syslog y ops)."""
    router_id = uuid.UUID(str(args["router_id"]))
    r_obj, client = await get_router_and_client_fn(router_id, claims, db)
    try:
        resource = await _safe_get(client, "system/resource", {})
        health = await _safe_get(client, "system/health", [])
        raw_cpus = await _safe_get(client, "system/resource/cpu", [])
        raw_ifaces = await _safe_get(client, "interface", [])
        raw_eths = await _safe_get(client, "interface/ethernet", [])
        bgp = await _safe_get(client, "routing/bgp/session", [])
        ospf = await _safe_get(client, "routing/ospf/neighbor", [])
        bfd = await _safe_get(client, "routing/bfd/session", [])
        tracking = await _safe_get(client, "ip/firewall/connection/tracking", {})
        simple_q = await _safe_get(client, "queue/simple", [])
        tree_q = await _safe_get(client, "queue/tree", [])
    finally:
        await _close_if_needed(client)

    res_dict = resource if isinstance(resource, dict) else {}
    cpu_load = _safe_int(res_dict.get("cpu-load"))
    cores, max_core_load, single_core_sat = _parse_cpu_cores(raw_cpus)
    temp, volt = extract_health_metrics(health)

    eth_map = {
        str(e.get("name") or ""): e for e in (raw_eths if isinstance(raw_eths, list) else []) if isinstance(e, dict)
    }
    all_ifaces = [
        _merge_interface_l1_record(i, eth_map.get(str(i.get("name") or "")))
        for i in (raw_ifaces if isinstance(raw_ifaces, list) else [])
        if isinstance(i, dict)
    ]
    iface_anomalies = [i for i in all_ifaces if i["flags"]][:10]
    degraded_routing = _extract_degraded_routing(bgp, ospf, bfd)
    conntrack = evaluate_conntrack_summary(tracking)

    all_queues = [
        q
        for q in (*(simple_q if isinstance(simple_q, list) else []), *(tree_q if isinstance(tree_q, list) else []))
        if isinstance(q, dict)
    ]
    top_drop_queues = sanitize_ros_readonly_payload(
        sorted([q for q in all_queues if _parse_queue_dropped(q) > 0], key=_parse_queue_dropped, reverse=True)[:5]
    )

    syslog_raw = await _safe_fetch_syslog(get_syslog_fn, tenant_id, router_id, limit=50)
    critical_syslog = [
        e.model_dump(mode="json") if hasattr(e, "model_dump") else dict(e)
        for e in syslog_raw
        if getattr(e, "is_critical", False) or (isinstance(e, dict) and e.get("is_critical"))
    ][:15]

    maintenance = await _query_maintenance_context(db, tenant_id, user_id, claims, router_id=router_id)
    pending_approvals = await _query_approvals_context(
        db,
        tenant_id,
        user_id,
        claims,
        approval_id=None,
        router_id=router_id,
        approval_status=ApprovalStatusEnum.PENDING,
        limit=10,
    )
    recent_audits = await _query_audit_context(
        db, tenant_id, user_id, claims, router_id=router_id, since_hours=24, limit=10
    )

    severity, findings = _collect_triage_findings(
        cpu_load, single_core_sat, iface_anomalies, degraded_routing, conntrack, top_drop_queues
    )
    return {
        "router_id": str(router_id),
        "router_name": getattr(r_obj, "display_name", str(router_id)),
        "triage_severity": severity,
        "detected_findings": findings,
        "hardware": {
            "cpu_load_pct": cpu_load,
            "max_core_load_pct": max_core_load,
            "single_core_saturation": single_core_sat,
            "cores_count": len(cores),
            "free_memory_mb": round(_safe_int(res_dict.get("free-memory")) / (1024 * 1024), 2),
            "total_memory_mb": round(_safe_int(res_dict.get("total-memory")) / (1024 * 1024), 2),
            "uptime": res_dict.get("uptime"),
            "temperature_c": temp,
            "voltage_v": volt,
        },
        "interface_anomalies": iface_anomalies,
        "degraded_routing": degraded_routing,
        "conntrack": conntrack,
        "top_queues_with_drops": top_drop_queues,
        "critical_syslog_events": critical_syslog,
        "operational_context": {
            "active_or_upcoming_maintenance": maintenance,
            "pending_approvals": pending_approvals,
            "recent_audit_events": recent_audits,
        },
    }


async def _resolve_target_subscriber(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
) -> SubscriberDevice:
    sub_id_str = args.get("subscriber_device_id")
    username = str(args.get("pppoe_username") or "").strip()
    target_ip = str(args.get("target_ip") or "").strip()
    if not sub_id_str and not username and not target_ip:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Debe indicar subscriber_device_id, pppoe_username o target_ip",
        )
    stmt = (
        select(SubscriberDevice)
        .options(
            selectinload(SubscriberDevice.ipv4_address),
            selectinload(SubscriberDevice.bandwidth_profile),
            selectinload(SubscriberDevice.optical_box_rel),
        )
        .where(SubscriberDevice.tenant_id == tenant_id)
    )
    if sub_id_str:
        stmt = stmt.where(SubscriberDevice.id == uuid.UUID(str(sub_id_str)))
    else:
        if should_filter_user_routers(claims):
            perm_sub = select(UserRouterPermission.router_id).where(
                UserRouterPermission.tenant_id == tenant_id,
                UserRouterPermission.user_id == user_id,
                UserRouterPermission.can_read.is_(True),
            )
            stmt = stmt.where(SubscriberDevice.router_id.in_(perm_sub))
        if username:
            stmt = stmt.where(SubscriberDevice.endpoint_identifier == username)
        else:
            try:
                ipaddress.ip_address(target_ip)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"target_ip inválido: {target_ip}",
                ) from exc
            stmt = stmt.join(IPAMAddress, SubscriberDevice.ipv4_address_id == IPAMAddress.id).where(
                or_(
                    cast(IPAMAddress.address, String) == target_ip,
                    cast(IPAMAddress.address, String).like(f"{target_ip}/%"),
                )
            )
    found = (await db.execute(stmt.limit(1))).scalar_one_or_none()
    if found is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Abonado no encontrado en el tenant actual")
    return found


async def _correlate_nap_pon_neighbors(db: AsyncSession, tenant_id: uuid.UUID, sub: SubscriberDevice) -> dict[str, Any]:
    stmt = select(SubscriberDevice).where(
        SubscriberDevice.tenant_id == tenant_id,
        SubscriberDevice.router_id == sub.router_id,
    )
    if sub.optical_box_id is not None:
        stmt = stmt.where(SubscriberDevice.optical_box_id == sub.optical_box_id)
        scope_label = f"optical_box_id:{sub.optical_box_id}"
    elif sub.optical_box:
        stmt = stmt.where(SubscriberDevice.optical_box == sub.optical_box)
        scope_label = f"optical_box:{sub.optical_box}"
    elif sub.pon_port:
        stmt = stmt.where(SubscriberDevice.pon_port == sub.pon_port)
        scope_label = f"pon_port:{sub.pon_port}"
    else:
        return {
            "correlation_scope": "NONE",
            "total_in_group": 1,
            "offline_in_group": 1 if str(sub.last_reachability_status).upper() != "ONLINE" else 0,
            "classification": "ISOLATED_SUBSCRIBER",
        }
    peers = list((await db.execute(stmt.limit(128))).scalars().all())
    offline = sum(1 for p in peers if str(getattr(p, "last_reachability_status", "")).upper() != "ONLINE")
    total = len(peers)
    is_mass = offline >= 3 or (total >= 3 and (offline / total) >= 0.5)
    return {
        "correlation_scope": scope_label,
        "total_in_group": total,
        "offline_in_group": offline,
        "classification": "POSSIBLE_NAP_OR_PON_OUTAGE" if is_mass else "ISOLATED_SUBSCRIBER",
    }


def _queue_matches_subscriber(q: dict[str, Any], ip_addr: str, uname: str) -> bool:
    if ip_addr:
        raw_targets = str(q.get("target") or "")
        target_ips = {tok.split("/")[0].strip() for tok in raw_targets.split(",") if tok.strip()}
        if ip_addr in target_ips:
            return True
    if uname:
        q_name = str(q.get("name") or "").strip()
        if q_name in {uname, f"q-{uname}", f"<pppoe-{uname}>", f"pppoe-{uname}"}:
            return True
    return False


def _match_subscriber_bras_artifacts(
    sub: SubscriberDevice,
    ppp_active: Any,
    dhcp_leases: Any,
    arp_entries: Any,
    addr_list: Any,
    queues: Any,
) -> dict[str, Any]:
    uname = str(sub.endpoint_identifier or "").strip()
    ip_addr = _clean_ip_token(sub.assigned_ipv4)

    ppp_match = next(
        (
            sanitize_ros_readonly_payload(p)
            for p in (ppp_active if isinstance(ppp_active, list) else [])
            if isinstance(p, dict)
            and ((uname and str(p.get("name") or "") == uname) or (ip_addr and str(p.get("address") or "") == ip_addr))
        ),
        None,
    )
    if not ip_addr and isinstance(ppp_match, dict):
        ip_addr = _clean_ip_token(ppp_match.get("address"))
    dhcp_match = next(
        (
            sanitize_ros_readonly_payload(d)
            for d in (dhcp_leases if isinstance(dhcp_leases, list) else [])
            if isinstance(d, dict) and ip_addr and str(d.get("address") or "") == ip_addr
        ),
        None,
    )
    arp_match = next(
        (
            sanitize_ros_readonly_payload(a)
            for a in (arp_entries if isinstance(arp_entries, list) else [])
            if isinstance(a, dict) and ip_addr and str(a.get("address") or "") == ip_addr
        ),
        None,
    )
    quarantined = any(
        isinstance(e, dict)
        and str(e.get("list") or "") == "AISLADOS_TECNICO"
        and ip_addr
        and str(e.get("address") or "").split("/")[0] == ip_addr
        for e in (addr_list if isinstance(addr_list, list) else [])
    )
    queue_match = next(
        (
            sanitize_ros_readonly_payload(q)
            for q in (queues if isinstance(queues, list) else [])
            if isinstance(q, dict) and _queue_matches_subscriber(q, ip_addr, uname)
        ),
        None,
    )
    return {
        "ppp_session": ppp_match,
        "dhcp_lease": dhcp_match,
        "arp_entry": arp_match,
        "is_quarantined_aislados_tecnico": quarantined,
        "qos_queue": queue_match,
    }


def _build_subscriber_diagnosis(
    sub: SubscriberDevice, nap_corr: dict[str, Any], bras: dict[str, Any]
) -> dict[str, Any]:
    findings: list[str] = []
    if bras["is_quarantined_aislados_tecnico"]:
        findings.append("Abonado en lista de aislamiento técnico AISLADOS_TECNICO")
    if nap_corr["classification"] == "POSSIBLE_NAP_OR_PON_OUTAGE":
        findings.append(
            f"Posible corte compartido ({nap_corr['offline_in_group']}/{nap_corr['total_in_group']} vecinos offline)"
        )
    has_session = bool(bras["ppp_session"] or bras["dhcp_lease"])
    if not has_session:
        findings.append("Sin sesión PPPoE activa ni lease DHCP en el BRAS")
    if bras["qos_queue"] and _parse_queue_dropped(bras["qos_queue"]) > 0:
        findings.append("Descartes activos en cola QoS (posible saturación del plan contratado)")
    if not findings:
        return {"status": "ONLINE_NOMINAL", "findings": ["Sesión activa sin aislamiento ni corte masivo"]}
    return {"status": "DEGRADED_OR_OFFLINE", "findings": findings}


def _clean_query_token(raw_val: Any) -> str:
    clean = str(raw_val or "").strip()
    if not clean or any(ch in clean for ch in ("\x00", "\r", "\n")):
        return ""
    return clean


def _clean_ip_token(raw_val: Any) -> str:
    clean = _clean_query_token(raw_val)
    return clean.split("/", 1)[0].strip() if clean else ""


def _extract_live_ppp_ip(ppp_active: list[Any], uname: str) -> str:
    if not uname:
        return ""
    for row in ppp_active:
        if isinstance(row, dict) and str(row.get("name") or "").strip() == uname:
            live_ip = _clean_ip_token(row.get("address"))
            if live_ip:
                return live_ip
    return ""


def _or_query(terms: list[str]) -> list[str]:
    if len(terms) <= 1:
        return terms
    return [*terms, *("#|" for _ in range(len(terms) - 1))]


async def _safe_query_filtered(client: Any, path: str, query_terms: list[str]) -> list[Any]:
    """Ejecuta POST <path>/print con .query server-side y aplica fallback a GET solo si /print falla."""
    if not query_terms:
        return []
    try:
        res = await client.post(f"{path}/print", {".query": query_terms})
        if isinstance(res, list):
            return res
    except Exception as exc:
        logger.debug("Consulta filtrada '%s/print' degradada; aplicando fallback GET: %s", path, exc)
    raw = await _safe_get(client, path, [])
    return raw if isinstance(raw, list) else []


def _build_subscriber_bras_queries(uname: str, ip_addr: str) -> dict[str, list[str]]:
    ppp_terms = [t for t in (f"name={uname}" if uname else "", f"address={ip_addr}" if ip_addr else "") if t]
    ip_only = [f"address={ip_addr}"] if ip_addr else []
    addr_list_terms = (
        ["list=AISLADOS_TECNICO", f"address={ip_addr}", f"address={ip_addr}/32", "#|", "#&"] if ip_addr else []
    )
    queue_terms: list[str] = []
    if ip_addr:
        queue_terms.extend([f"target={ip_addr}/32", f"target={ip_addr}"])
    if uname:
        queue_terms.extend([f"name={uname}", f"name=q-{uname}", f"name=<pppoe-{uname}>", f"name=pppoe-{uname}"])
    return {
        "ppp/active": _or_query(ppp_terms),
        "ip/dhcp-server/lease": ip_only,
        "ip/arp": ip_only,
        "ip/firewall/address-list": addr_list_terms,
        "queue/simple": _or_query(queue_terms),
    }


async def _fetch_subscriber_bras_tables(
    client: Any, sub: SubscriberDevice
) -> tuple[list[Any], list[Any], list[Any], list[Any], list[Any]]:
    uname = _clean_query_token(sub.endpoint_identifier)
    ip_addr = _clean_ip_token(sub.assigned_ipv4)
    initial_queries = _build_subscriber_bras_queries(uname, ip_addr)
    ppp_active = await _safe_query_filtered(client, "ppp/active", initial_queries["ppp/active"])
    if not ip_addr:
        ip_addr = _extract_live_ppp_ip(ppp_active, uname)
    queries = _build_subscriber_bras_queries(uname, ip_addr)
    dhcp_leases = await _safe_query_filtered(client, "ip/dhcp-server/lease", queries["ip/dhcp-server/lease"])
    arp_entries = await _safe_query_filtered(client, "ip/arp", queries["ip/arp"])
    addr_list = await _safe_query_filtered(client, "ip/firewall/address-list", queries["ip/firewall/address-list"])
    queues = await _safe_query_filtered(client, "queue/simple", queries["queue/simple"])
    return ppp_active, dhcp_leases, arp_entries, addr_list, queues


async def handle_trace_subscriber_path(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    get_router_and_client_fn: GetRouterClientFn,
    get_syslog_fn: GetSyslogFn,
) -> dict[str, Any]:
    """Tool #35: Correlación extremo a extremo de un abonado (IPAM -> NAP/PON -> BRAS -> QoS -> Syslog)."""
    sub = await _resolve_target_subscriber(db, tenant_id, user_id, claims, args)
    await verify_mcp_router_permission(db, tenant_id, user_id, claims, sub.router_id)
    nap_corr = await _correlate_nap_pon_neighbors(db, tenant_id, sub)

    r_obj, client = await get_router_and_client_fn(sub.router_id, claims, db)
    try:
        ppp_active, dhcp_leases, arp_entries, addr_list, queues = await _fetch_subscriber_bras_tables(client, sub)
        resource = await _safe_get(client, "system/resource", {})
    finally:
        await _close_if_needed(client)

    bras = _match_subscriber_bras_artifacts(sub, ppp_active, dhcp_leases, arp_entries, addr_list, queues)
    live_ppp_ip = (
        _clean_ip_token(bras["ppp_session"].get("address")) if isinstance(bras.get("ppp_session"), dict) else ""
    )
    needles = [
        tok.lower()
        for tok in (sub.endpoint_identifier, sub.assigned_ipv4 or live_ppp_ip, sub.device_serial)
        if tok and str(tok).strip()
    ]
    syslog_raw = await _safe_fetch_syslog(get_syslog_fn, tenant_id, sub.router_id, limit=100)
    matched_syslog = [
        e.model_dump(mode="json") if hasattr(e, "model_dump") else dict(e)
        for e in syslog_raw
        if any(
            n in str(getattr(e, "message", "") or (e.get("message", "") if isinstance(e, dict) else "")).lower()
            for n in needles
        )
    ][:15]

    res_dict = resource if isinstance(resource, dict) else {}
    return {
        "subscriber": serialize_subscriber_summary(sub),
        "nap_pon_correlation": nap_corr,
        "bras_router": {
            "router_id": str(sub.router_id),
            "display_name": getattr(r_obj, "display_name", str(sub.router_id)),
            "cpu_load_pct": _safe_int(res_dict.get("cpu-load")),
            "uptime": res_dict.get("uptime"),
        },
        "bras_session": bras,
        "recent_syslog": matched_syslog,
        "diagnosis_summary": _build_subscriber_diagnosis(sub, nap_corr, bras),
    }


def _decode_redis_hash(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        k_str = k.decode("utf-8", errors="ignore") if isinstance(k, bytes) else str(k)
        v_str = v.decode("utf-8", errors="ignore") if isinstance(v, bytes) else str(v)
        out[k_str] = v_str
    return out


async def _fetch_keydb_current_state(
    tenant_id: uuid.UUID, router_id: uuid.UUID | None, redis_factory: Callable[[], Any] | None
) -> dict[str, Any]:
    if router_id is None:
        return {}
    try:
        redis = (redis_factory or get_redis_client)()
        mon = _decode_redis_hash(await redis.hgetall(f"rg:{tenant_id}:mon_state:{router_id}"))
        telem = _decode_redis_hash(await redis.hgetall(f"rg:{tenant_id}:router:{router_id}:state"))
        return {"monitoring_state": mon, "telemetry_state": telem}
    except Exception as exc:
        logger.debug("KeyDB state lookup degradado en query_historical_metrics: %s", exc)
        return {}


async def _query_sla_history_layer1(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    router_id: uuid.UUID | None,
    cutoff: datetime,
) -> dict[str, Any]:
    stmt = select(SlaProbeMetric).where(
        SlaProbeMetric.tenant_id == tenant_id,
        SlaProbeMetric.recorded_at >= cutoff,
    )
    if router_id is not None:
        stmt = stmt.where(SlaProbeMetric.router_id == router_id)
    elif should_filter_user_routers(claims):
        perm_sub = select(UserRouterPermission.router_id).where(
            UserRouterPermission.tenant_id == tenant_id,
            UserRouterPermission.user_id == user_id,
            UserRouterPermission.can_read.is_(True),
        )
        stmt = stmt.where(SlaProbeMetric.router_id.in_(perm_sub))
    rows = list((await db.execute(stmt.order_by(SlaProbeMetric.recorded_at.desc()).limit(200))).scalars().all())
    if not rows:
        return {"samples_count": 0, "summary": None, "recent_samples": []}
    return {
        "samples_count": len(rows),
        "summary": {
            "avg_latency_ms": round(sum(float(r.avg_latency_ms) for r in rows) / len(rows), 2),
            "max_p95_latency_ms": round(max(float(r.p95_latency_ms) for r in rows), 2),
            "avg_packet_loss_pct": round(sum(float(r.packet_loss_pct) for r in rows) / len(rows), 2),
            "min_uptime_percent": round(min(float(r.uptime_percent) for r in rows), 2),
        },
        "recent_samples": [
            {
                "router_id": str(r.router_id),
                "target_host": r.target_host,
                "avg_latency_ms": float(r.avg_latency_ms),
                "p95_latency_ms": float(r.p95_latency_ms),
                "packet_loss_pct": float(r.packet_loss_pct),
                "uptime_percent": float(r.uptime_percent),
                "recorded_at": r.recorded_at.isoformat() if r.recorded_at else None,
            }
            for r in rows[:25]
        ],
    }


def _summarize_prom_series(data_result: Any) -> dict[str, Any]:
    if not isinstance(data_result, list) or not data_result:
        return {"points_count": 0, "min": None, "avg": None, "max": None, "latest": None}
    values: list[float] = []
    for series in data_result:
        if not isinstance(series, dict):
            continue
        for pair in series.get("values") or []:
            if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                try:
                    values.append(float(pair[1]))
                except (ValueError, TypeError):
                    continue
    if not values:
        return {"points_count": 0, "min": None, "avg": None, "max": None, "latest": None}
    return {
        "points_count": len(values),
        "min": round(min(values), 3),
        "avg": round(sum(values) / len(values), 3),
        "max": round(max(values), 3),
        "latest": round(values[-1], 3),
    }


def _build_prom_selector(
    tenant_id: uuid.UUID,
    router_id: uuid.UUID | None,
    allowed_router_ids: list[uuid.UUID] | None,
) -> str | None:
    label_parts = [f'tenant_id="{tenant_id}"']
    if router_id is not None:
        label_parts.append(f'router_id="{router_id}"')
    elif allowed_router_ids is not None:
        if not allowed_router_ids:
            return None
        joined = "|".join(str(rid) for rid in allowed_router_ids)
        label_parts.append(f'router_id=~"{joined}"')
    return ",".join(label_parts)


async def _query_prometheus_layer2(
    tenant_id: uuid.UUID,
    router_id: uuid.UUID | None,
    metric: str,
    window_seconds: int,
    step_seconds: int,
    http_client_factory: Callable[[], Any] | None,
    *,
    allowed_router_ids: list[uuid.UUID] | None = None,
) -> dict[str, Any]:
    base_url = (settings.ROSGRID_PROMETHEUS_QUERY_URL or "").strip().rstrip("/")
    if not base_url:
        return {"status": "NOT_CONFIGURED", "series": {}}
    if not await is_safe_outbound_url_async(base_url):
        return {"status": "BLOCKED_BY_SSRF_POLICY", "series": {}}

    selected_keys = (
        list(_PROMQL_METRIC_ALLOWLIST) if metric == "all" else ([metric] if metric in _PROMQL_METRIC_ALLOWLIST else [])
    )
    if not selected_keys:
        return {"status": "SKIPPED_FOR_SLA_ONLY", "series": {}}

    selector = _build_prom_selector(tenant_id, router_id, allowed_router_ids)
    if selector is None:
        return {"status": "NO_AUTHORIZED_ROUTERS", "series": {}}

    now_epoch = int(datetime.now(UTC).timestamp())
    start_epoch = now_epoch - window_seconds
    headers: dict[str, str] = {}
    if settings.ROSGRID_PROMETHEUS_QUERY_TOKEN:
        headers["Authorization"] = f"Bearer {settings.ROSGRID_PROMETHEUS_QUERY_TOKEN}"

    series_out: dict[str, Any] = {}
    client_cm = http_client_factory() if http_client_factory else httpx.AsyncClient(timeout=5.0, follow_redirects=False)
    try:
        async with client_cm as client:
            for key in selected_keys:
                prom_metric = _PROMQL_METRIC_ALLOWLIST[key]
                promql = f"{prom_metric}{{{selector}}}"
                resp = await client.get(
                    f"{base_url}/api/v1/query_range",
                    params={"query": promql, "start": start_epoch, "end": now_epoch, "step": step_seconds},
                    headers=headers,
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    series_out[prom_metric] = _summarize_prom_series(payload.get("data", {}).get("result"))
    except Exception as exc:
        logger.debug("Consulta opcional Prometheus degradada: %s", exc)
        return {"status": "UNAVAILABLE", "series": series_out}
    return {"status": "OK", "series": series_out}


async def _load_authorized_router_ids_for_prom(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, claims: dict[str, Any], router_id: uuid.UUID | None
) -> list[uuid.UUID] | None:
    if router_id is not None or not should_filter_user_routers(claims):
        return None
    if not (settings.ROSGRID_PROMETHEUS_QUERY_URL or "").strip():
        return None
    stmt = select(UserRouterPermission.router_id).where(
        UserRouterPermission.tenant_id == tenant_id,
        UserRouterPermission.user_id == user_id,
        UserRouterPermission.can_read.is_(True),
    )
    return list((await db.execute(stmt)).scalars().all())


async def handle_query_historical_metrics(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    redis_factory: Callable[[], Any] | None = None,
    http_client_factory: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Tool #36: Histórico de métricas híbrido (SlaProbeMetric PG + KeyDB + Prometheus opcional anti-SSRF)."""
    window = str(args.get("window") or "1h").strip().lower()
    if window not in _HISTORY_WINDOW_SECONDS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"window inválido '{window}'. Use uno de: 15m, 1h, 6h, 24h, 7d",
        )
    metric = str(args.get("metric") or "all").strip().lower()
    if metric not in _ALLOWED_HISTORY_METRICS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"metric inválido '{metric}'. Valores permitidos: {', '.join(sorted(_ALLOWED_HISTORY_METRICS))}",
        )
    router_id: uuid.UUID | None = None
    if args.get("router_id"):
        router_id = uuid.UUID(str(args["router_id"]))
        await verify_tenant_resource_ownership(db, Router, router_id, tenant_id, "Router")
        await verify_mcp_router_permission(db, tenant_id, user_id, claims, router_id)

    window_secs, step_secs = _HISTORY_WINDOW_SECONDS[window]
    cutoff = datetime.now(UTC) - timedelta(seconds=window_secs)

    sla_history = await _query_sla_history_layer1(db, tenant_id, user_id, claims, router_id, cutoff)
    keydb_state = await _fetch_keydb_current_state(tenant_id, router_id, redis_factory)
    allowed_prom_rids = await _load_authorized_router_ids_for_prom(db, tenant_id, user_id, claims, router_id)
    prometheus_data = await _query_prometheus_layer2(
        tenant_id,
        router_id,
        metric,
        window_secs,
        step_secs,
        http_client_factory,
        allowed_router_ids=allowed_prom_rids,
    )
    return {
        "router_id": str(router_id) if router_id else None,
        "window": window,
        "metric": metric,
        "sla_history": sla_history,
        "keydb_current_state": keydb_state,
        "prometheus": prometheus_data,
    }
