# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Herramientas MCP de capacidades ISP del backend y consulta universal Read-Only (Fase 2: #28-#31)."""

import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.models.core import UserRouterPermission
from src.models.inventory import Router
from src.models.ipam import IPAMPrefix, OpticalBox
from src.models.operations import SdwanSpokeTunnel, SlaProbeMetric
from src.services.mcp_tools.helpers import parse_bool_arg, parse_bool_flag, should_filter_user_routers
from src.services.mcp_tools.readonly_query import (
    clamp_readonly_limit,
    execute_readonly_ros_query,
    sanitize_ros_readonly_payload,
    validate_mcp_readonly_ros_path,
)
from src.services.mcp_tools.security import (
    verify_mcp_router_permission,
    verify_tenant_resource_ownership,
)

logger = logging.getLogger(__name__)

GetRouterClientFn = Callable[[uuid.UUID, dict[str, Any], AsyncSession], Awaitable[tuple[Any, Any]]]
AnalyzeConnectionsFn = Callable[..., list[Any]]
VerifyFeatureFlagFn = Callable[[AsyncSession, uuid.UUID, str], Awaitable[None]]

ISP_SERVICE_SCOPE_FEATURES: dict[str, str | None] = {
    "ppp_bras": "isp_module_enabled",
    "ipam_pools": "isp_module_enabled",
    "qos_queues": None,
    "sla_history": "sla_tracker_enabled",
    "switching_rogue_dhcp": "rogue_dhcp_enabled",
    "sdwan_tunnels": "sdwan_orchestrator_enabled",
    "wifi_rf": "capsman_wifi_enabled",
    "optical_boxes": "isp_module_enabled",
}

_DEGRADED_SPEED_RE = re.compile(r"^(?:10|100)Mbps\b", re.IGNORECASE)


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(str(val).strip()) if val is not None else default
    except (ValueError, TypeError):
        return default


def _parse_queue_dropped(entry: dict[str, Any]) -> int:
    raw = str(entry.get("dropped") or "0")
    return sum(_safe_int(part) for part in raw.split("/") if part.strip())


def _safe_close_client(client: Any) -> Any:
    if client is not None and hasattr(client, "close"):
        return client.close()
    return None


async def _close_if_needed(client: Any) -> None:
    coro = _safe_close_client(client)
    if coro is not None:
        await coro


async def _safe_get(client: Any, path: str, default: Any) -> Any:
    try:
        res = await client.get(path)
        return res if res is not None else default
    except Exception as exc:
        logger.debug("Lectura opcional RouterOS '%s' degradada: %s", path, exc)
        return default


async def handle_query_routeros_readonly(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    get_router_and_client_fn: GetRouterClientFn,
) -> dict[str, Any]:
    """Tool #28: Consulta universal solo-lectura RouterOS v7 con .query/.proplist y redacción Zero-Trust."""
    router_id = uuid.UUID(str(args["router_id"]))
    raw_path = str(args.get("ros_path") or "")
    # Validar ruta antes de abrir sesión contra el router (fail-closed)
    validate_mcp_readonly_ros_path(raw_path)
    _, client = await get_router_and_client_fn(router_id, claims, db)
    try:
        payload = await execute_readonly_ros_query(
            client,
            raw_path,
            filters=args.get("filters"),
            proplist=args.get("proplist"),
            limit=args.get("limit", 50),
        )
    finally:
        await _close_if_needed(client)
    return {"router_id": str(router_id), **payload}


def _compute_interface_flags(item: dict[str, Any]) -> list[str]:
    flags: list[str] = []
    if not item["disabled"] and not item["running"]:
        flags.append("LINK_DOWN")
    if item["rx_fcs_error"] > 0 or item["rx_align_error"] > 0 or item["rx_code_error"] > 0:
        flags.append("CRC_ERRORS")
    if item["rx_drop"] > 0 or item["tx_drop"] > 0:
        flags.append("PACKET_DROPS")
    speed = str(item.get("speed") or "")
    if item["running"] and speed and _DEGRADED_SPEED_RE.match(speed):
        flags.append("SPEED_DEGRADED_100M")
    if item["link_downs"] >= 5:
        flags.append("FLAPPING_HIGH_LINK_DOWNS")
    return flags


def _merge_interface_l1_record(iface: dict[str, Any], eth: dict[str, Any] | None) -> dict[str, Any]:
    e = eth or {}
    rec: dict[str, Any] = {
        "name": str(iface.get("name") or e.get("name") or ""),
        "type": str(iface.get("type") or ("ether" if eth else "unknown")),
        "running": bool(parse_bool_flag(iface.get("running"))),
        "disabled": bool(parse_bool_flag(iface.get("disabled"))),
        "mtu": _safe_int(iface.get("actual-mtu") or iface.get("mtu")),
        "l2mtu": _safe_int(iface.get("l2mtu") or e.get("l2mtu")),
        "speed": e.get("speed") or e.get("rate") or iface.get("speed"),
        "link_downs": _safe_int(iface.get("link-downs")),
        "rx_fcs_error": _safe_int(e.get("rx-fcs-error")),
        "rx_align_error": _safe_int(e.get("rx-align-error")),
        "rx_code_error": _safe_int(e.get("rx-code-error")),
        "rx_drop": _safe_int(iface.get("rx-drop") or e.get("rx-drop")),
        "tx_drop": _safe_int(iface.get("tx-drop") or e.get("tx-drop")),
        "rx_pause": _safe_int(e.get("rx-pause")),
        "tx_pause": _safe_int(e.get("tx-pause")),
        "comment": iface.get("comment"),
    }
    rec["flags"] = _compute_interface_flags(rec)
    return rec


async def _attach_traffic_samples(client: Any, records: list[dict[str, Any]]) -> None:
    prioritized = sorted(
        [r for r in records if r["running"] or r["flags"]],
        key=lambda r: (len(r["flags"]) > 0, r["running"]),
        reverse=True,
    )[:8]
    if not prioritized:
        return
    names = ",".join(r["name"] for r in prioritized if r["name"])
    if not names:
        return
    try:
        samples = await client.post("interface/monitor-traffic", {"interface": names, "once": "true"})
    except Exception as exc:
        logger.debug("Muestreo monitor-traffic omitido por error no crítico: %s", exc)
        return
    if not isinstance(samples, list):
        return
    by_name = {str(s.get("name") or ""): s for s in samples if isinstance(s, dict)}
    for rec in records:
        sample = by_name.get(rec["name"])
        if sample:
            rec["traffic_sample"] = {
                "rx_bits_per_second": _safe_int(sample.get("rx-bits-per-second")),
                "tx_bits_per_second": _safe_int(sample.get("tx-bits-per-second")),
                "rx_packets_per_second": _safe_int(sample.get("rx-packets-per-second")),
                "tx_packets_per_second": _safe_int(sample.get("tx-packets-per-second")),
            }


async def handle_inspect_interfaces_and_l1(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    get_router_and_client_fn: GetRouterClientFn,
) -> dict[str, Any]:
    """Tool #29: Inspección física L1/L2 (CRC, drops, MTU, velocidad, link-downs y tráfico instantáneo)."""
    router_id = uuid.UUID(str(args["router_id"]))
    requested = args.get("interface_names")
    filter_names = {str(n).strip() for n in requested if str(n).strip()} if isinstance(requested, list) else set()
    include_traffic = parse_bool_arg(args.get("include_traffic_sample"), "include_traffic_sample", True)
    only_anomalies = parse_bool_arg(args.get("only_anomalies"), "only_anomalies", False)

    _, client = await get_router_and_client_fn(router_id, claims, db)
    try:
        raw_ifaces = await _safe_get(client, "interface", [])
        raw_eths = await _safe_get(client, "interface/ethernet", [])
        ifaces_list = [i for i in raw_ifaces if isinstance(i, dict)] if isinstance(raw_ifaces, list) else []
        eth_by_name = {
            str(e.get("name") or ""): e for e in (raw_eths if isinstance(raw_eths, list) else []) if isinstance(e, dict)
        }
        records = [
            _merge_interface_l1_record(iface, eth_by_name.get(str(iface.get("name") or "")))
            for iface in ifaces_list
            if not filter_names or str(iface.get("name") or "") in filter_names
        ]
        if include_traffic:
            await _attach_traffic_samples(client, records)
    finally:
        await _close_if_needed(client)

    anomalies_count = sum(1 for r in records if r["flags"])
    output = [r for r in records if r["flags"]] if only_anomalies else records
    return {
        "router_id": str(router_id),
        "total_interfaces": len(output),
        "anomalies_count": anomalies_count,
        "interfaces": output,
    }


def evaluate_conntrack_summary(tracking: Any) -> dict[str, Any]:
    """Evalúa saturación de /ip/firewall/connection/tracking (CGNAT/DDoS)."""
    data = tracking[0] if isinstance(tracking, list) and tracking else (tracking if isinstance(tracking, dict) else {})
    total = _safe_int(data.get("total-entries"))
    max_entries = _safe_int(data.get("max-entries"))
    util_pct = round((total / max_entries) * 100.0, 2) if max_entries > 0 else 0.0
    if util_pct >= 90.0:
        ct_status = "CRITICAL"
    elif util_pct >= 75.0:
        ct_status = "WARNING"
    else:
        ct_status = "OPTIMAL"
    return {
        "enabled": data.get("enabled"),
        "total_entries": total,
        "max_entries": max_entries,
        "utilization_pct": util_pct,
        "status": ct_status,
    }


async def handle_detect_traffic_anomalies(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    get_router_and_client_fn: GetRouterClientFn,
    analyze_connections_fn: AnalyzeConnectionsFn,
) -> dict[str, Any]:
    """Tool #30: Detecta tráfico anómalo/DDoS sobre conntrack y evalúa saturación de tabla."""
    router_id = uuid.UUID(str(args["router_id"]))
    threshold_pps = clamp_readonly_limit(
        args.get("threshold_pps"), default=1000, maximum=1_000_000, field_name="threshold_pps"
    )
    threshold_conns = clamp_readonly_limit(
        args.get("threshold_conns"), default=500, maximum=100_000, field_name="threshold_conns"
    )
    if threshold_pps < 100:
        raise HTTPException(status_code=422, detail="threshold_pps debe ser >= 100")
    if threshold_conns < 50:
        raise HTTPException(status_code=422, detail="threshold_conns debe ser >= 50")

    _, client = await get_router_and_client_fn(router_id, claims, db)
    local_ips: set[str] = set()
    try:
        raw_conns = await _safe_get(client, "/ip/firewall/connection", [])
        raw_addrs = await _safe_get(client, "/ip/address", [])
        raw_tracking = await _safe_get(client, "/ip/firewall/connection/tracking", {})
    finally:
        await _close_if_needed(client)

    if isinstance(raw_addrs, list):
        for addr_item in raw_addrs:
            if isinstance(addr_item, dict) and addr_item.get("address"):
                ip_part = str(addr_item["address"]).split("/")[0].strip()
                if ip_part:
                    local_ips.add(ip_part)

    items = analyze_connections_fn(raw_conns, threshold_pps, threshold_conns, local_router_ips=local_ips)
    serialized = [item.model_dump(mode="json") if hasattr(item, "model_dump") else dict(item) for item in items]
    return {
        "router_id": str(router_id),
        "threshold_pps": threshold_pps,
        "threshold_conns": threshold_conns,
        "anomalies_detected": len(serialized),
        "items": serialized,
        "conntrack": evaluate_conntrack_summary(raw_tracking),
    }


def _require_router_id(args: dict[str, Any], scope: str) -> uuid.UUID:
    raw = args.get("router_id")
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"router_id es obligatorio para el scope '{scope}'",
        )
    return uuid.UUID(str(raw))


async def _inspect_scope_ppp_bras(
    db: AsyncSession,
    claims: dict[str, Any],
    router_id: uuid.UUID,
    limit: int,
    get_router_and_client_fn: GetRouterClientFn,
) -> dict[str, Any]:
    _, client = await get_router_and_client_fn(router_id, claims, db)
    try:
        active = await _safe_get(client, "ppp/active", [])
        servers = await _safe_get(client, "interface/pppoe-server/server", [])
        profiles = await _safe_get(client, "ppp/profile", [])
    finally:
        await _close_if_needed(client)
    active_list = sanitize_ros_readonly_payload(active) if isinstance(active, list) else []
    return {
        "router_id": str(router_id),
        "active_sessions_total": len(active_list),
        "active_sessions": active_list[:limit],
        "pppoe_servers": sanitize_ros_readonly_payload(servers) if isinstance(servers, list) else [],
        "ppp_profiles": sanitize_ros_readonly_payload(profiles) if isinstance(profiles, list) else [],
    }


async def _inspect_scope_ipam_pools(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    claims: dict[str, Any],
    router_id: uuid.UUID | None,
    limit: int,
    get_router_and_client_fn: GetRouterClientFn,
) -> dict[str, Any]:
    prefixes = list(
        (await db.execute(select(IPAMPrefix).where(IPAMPrefix.tenant_id == tenant_id).limit(limit))).scalars().all()
    )
    prefix_items = [
        {
            "prefix_id": str(p.id),
            "prefix": str(p.prefix),
            "role": p.role.value if hasattr(p.role, "value") else str(p.role),
            "status": p.status.value if hasattr(p.status, "value") else str(p.status),
            "is_pool": bool(p.is_pool),
            "utilization_pct": float(p.utilization_pct),
        }
        for p in prefixes
    ]
    router_pools: dict[str, Any] = {}
    if router_id is not None:
        _, client = await get_router_and_client_fn(router_id, claims, db)
        try:
            pools = await _safe_get(client, "ip/pool", [])
            used = await _safe_get(client, "ip/pool/used", [])
            dhcp_servers = await _safe_get(client, "ip/dhcp-server", [])
            ipv6_pools = await _safe_get(client, "ipv6/pool", [])
        finally:
            await _close_if_needed(client)
        used_by_pool: dict[str, int] = {}
        for u in used if isinstance(used, list) else []:
            if isinstance(u, dict):
                pname = str(u.get("pool") or "")
                used_by_pool[pname] = used_by_pool.get(pname, 0) + 1
        router_pools = {
            "ip_pools": [
                {
                    **sanitize_ros_readonly_payload(p),
                    "used_count": used_by_pool.get(str(p.get("name") or ""), 0),
                }
                for p in (pools if isinstance(pools, list) else [])
                if isinstance(p, dict)
            ][:limit],
            "dhcp_servers": sanitize_ros_readonly_payload(dhcp_servers) if isinstance(dhcp_servers, list) else [],
            "ipv6_pools": sanitize_ros_readonly_payload(ipv6_pools) if isinstance(ipv6_pools, list) else [],
        }
    return {
        "router_id": str(router_id) if router_id else None,
        "ipam_prefixes_count": len(prefix_items),
        "ipam_prefixes": prefix_items,
        **router_pools,
    }


async def _inspect_scope_qos_queues(
    db: AsyncSession,
    claims: dict[str, Any],
    router_id: uuid.UUID,
    limit: int,
    get_router_and_client_fn: GetRouterClientFn,
) -> dict[str, Any]:
    _, client = await get_router_and_client_fn(router_id, claims, db)
    try:
        simple = await _safe_get(client, "queue/simple", [])
        tree = await _safe_get(client, "queue/tree", [])
    finally:
        await _close_if_needed(client)
    simple_list = [q for q in (simple if isinstance(simple, list) else []) if isinstance(q, dict)]
    tree_list = [q for q in (tree if isinstance(tree, list) else []) if isinstance(q, dict)]
    simple_sorted = sorted(simple_list, key=_parse_queue_dropped, reverse=True)
    tree_sorted = sorted(tree_list, key=_parse_queue_dropped, reverse=True)
    return {
        "router_id": str(router_id),
        "simple_queues_total": len(simple_sorted),
        "simple_queues_with_drops": sum(1 for q in simple_sorted if _parse_queue_dropped(q) > 0),
        "simple_queues": sanitize_ros_readonly_payload(simple_sorted[:limit]),
        "queue_tree_total": len(tree_sorted),
        "queue_tree": sanitize_ros_readonly_payload(tree_sorted[:limit]),
    }


async def _inspect_scope_sla_history(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    router_id: uuid.UUID | None,
    limit: int,
) -> dict[str, Any]:
    stmt = select(SlaProbeMetric).where(SlaProbeMetric.tenant_id == tenant_id)
    if router_id is not None:
        await verify_tenant_resource_ownership(db, Router, router_id, tenant_id, "Router")
        await verify_mcp_router_permission(db, tenant_id, user_id, claims, router_id)
        stmt = stmt.where(SlaProbeMetric.router_id == router_id)
    elif should_filter_user_routers(claims):
        perm_sub = select(UserRouterPermission.router_id).where(
            UserRouterPermission.tenant_id == tenant_id,
            UserRouterPermission.user_id == user_id,
            UserRouterPermission.can_read.is_(True),
        )
        stmt = stmt.where(SlaProbeMetric.router_id.in_(perm_sub))
    rows = list((await db.execute(stmt.order_by(SlaProbeMetric.recorded_at.desc()).limit(limit))).scalars().all())
    return {
        "router_id": str(router_id) if router_id else None,
        "total_probes": len(rows),
        "probes": [
            {
                "router_id": str(r.router_id),
                "target_host": r.target_host,
                "target_name": r.target_name,
                "uptime_percent": float(r.uptime_percent),
                "avg_latency_ms": float(r.avg_latency_ms),
                "p95_latency_ms": float(r.p95_latency_ms),
                "jitter_ms": float(r.jitter_ms),
                "packet_loss_pct": float(r.packet_loss_pct),
                "compliance_status": r.compliance_status,
                "recorded_at": r.recorded_at.isoformat() if r.recorded_at else None,
            }
            for r in rows
        ],
    }


async def _inspect_scope_switching_rogue_dhcp(
    db: AsyncSession,
    claims: dict[str, Any],
    router_id: uuid.UUID,
    get_router_and_client_fn: GetRouterClientFn,
) -> dict[str, Any]:
    _, client = await get_router_and_client_fn(router_id, claims, db)
    try:
        bridges = await _safe_get(client, "/interface/bridge", [])
        ports = await _safe_get(client, "/interface/bridge/port", [])
        alerts = await _safe_get(client, "/ip/dhcp-server/alert", [])
    finally:
        await _close_if_needed(client)
    bridge_list = [b for b in (bridges if isinstance(bridges, list) else []) if isinstance(b, dict)]
    port_list = [p for p in (ports if isinstance(ports, list) else []) if isinstance(p, dict)]
    states = []
    any_snooping = False
    for b in bridge_list:
        b_name = str(b.get("name") or "")
        snoop = bool(parse_bool_flag(b.get("dhcp-snooping")))
        any_snooping = any_snooping or snoop
        b_ports = [p for p in port_list if str(p.get("bridge") or "") == b_name]
        states.append(
            {
                "bridge": b_name,
                "dhcp_snooping_enabled": snoop,
                "trusted_ports": [str(p.get("interface")) for p in b_ports if parse_bool_flag(p.get("trusted"))],
                "untrusted_ports": [str(p.get("interface")) for p in b_ports if not parse_bool_flag(p.get("trusted"))],
            }
        )
    # Invariante negativo: no emitir falsos positivos de Rogue DHCP si dhcp-snooping está inactivo
    rogue_alerts = sanitize_ros_readonly_payload(alerts) if (any_snooping and isinstance(alerts, list)) else []
    return {
        "router_id": str(router_id),
        "snooping_active": any_snooping,
        "bridges": states,
        "rogue_alerts": rogue_alerts,
    }


async def _inspect_scope_sdwan_tunnels(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    router_id: uuid.UUID | None,
    limit: int,
    get_router_and_client_fn: GetRouterClientFn,
) -> dict[str, Any]:
    stmt = select(SdwanSpokeTunnel).where(SdwanSpokeTunnel.tenant_id == tenant_id)
    if router_id is not None:
        await verify_tenant_resource_ownership(db, Router, router_id, tenant_id, "Router")
        await verify_mcp_router_permission(db, tenant_id, user_id, claims, router_id)
        stmt = stmt.where(
            (SdwanSpokeTunnel.hub_router_id == router_id) | (SdwanSpokeTunnel.spoke_router_id == router_id)
        )
    elif should_filter_user_routers(claims):
        perm_sub = select(UserRouterPermission.router_id).where(
            UserRouterPermission.tenant_id == tenant_id,
            UserRouterPermission.user_id == user_id,
            UserRouterPermission.can_read.is_(True),
        )
        stmt = stmt.where(
            (SdwanSpokeTunnel.hub_router_id.in_(perm_sub)) | (SdwanSpokeTunnel.spoke_router_id.in_(perm_sub))
        )
    tunnels = list((await db.execute(stmt.limit(limit))).scalars().all())
    result: dict[str, Any] = {
        "router_id": str(router_id) if router_id else None,
        "sdwan_tunnels_count": len(tunnels),
        "sdwan_tunnels": [
            {
                "tunnel_id": str(t.id),
                "spoke_name": t.spoke_name,
                "hub_router_id": str(t.hub_router_id),
                "spoke_router_id": str(t.spoke_router_id),
                "interface_name": t.interface_name,
                "allocated_subnet": t.allocated_subnet,
                "routing_protocol": t.routing_protocol,
                "status": t.status,
            }
            for t in tunnels
        ],
    }
    if router_id is not None:
        _, client = await get_router_and_client_fn(router_id, claims, db)
        try:
            wg_peers = await _safe_get(client, "interface/wireguard/peers", [])
            ipsec_peers = await _safe_get(client, "ip/ipsec/active-peers", [])
        finally:
            await _close_if_needed(client)
        result["wireguard_peers"] = sanitize_ros_readonly_payload(wg_peers) if isinstance(wg_peers, list) else []
        result["ipsec_active_peers"] = (
            sanitize_ros_readonly_payload(ipsec_peers) if isinstance(ipsec_peers, list) else []
        )
    return result


async def _inspect_scope_wifi_rf(
    db: AsyncSession,
    claims: dict[str, Any],
    router_id: uuid.UUID,
    limit: int,
    get_router_and_client_fn: GetRouterClientFn,
) -> dict[str, Any]:
    _, client = await get_router_and_client_fn(router_id, claims, db)
    try:
        radios = await _safe_get(client, "interface/wifi", [])
        regs = await _safe_get(client, "interface/wifi/registration-table", [])
        if not radios and not regs:
            regs = await _safe_get(client, "caps-man/registration-table", [])
    finally:
        await _close_if_needed(client)
    radio_list = sanitize_ros_readonly_payload(radios) if isinstance(radios, list) else []
    reg_list = sanitize_ros_readonly_payload(regs) if isinstance(regs, list) else []
    if not radio_list and not reg_list:
        return {
            "router_id": str(router_id),
            "status": "NO_WIRELESS_INTERFACES",
            "radios": [],
            "registrations": [],
        }
    return {
        "router_id": str(router_id),
        "status": "ACTIVE",
        "radios_count": len(radio_list),
        "radios": radio_list[:limit],
        "registrations_count": len(reg_list),
        "registrations": reg_list[:limit],
    }


async def _inspect_scope_optical_boxes(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    router_id: uuid.UUID | None,
    limit: int,
) -> dict[str, Any]:
    stmt = select(OpticalBox).options(selectinload(OpticalBox.subscribers)).where(OpticalBox.tenant_id == tenant_id)
    if router_id is not None:
        await verify_tenant_resource_ownership(db, Router, router_id, tenant_id, "Router")
        await verify_mcp_router_permission(db, tenant_id, user_id, claims, router_id)
        stmt = stmt.where(OpticalBox.router_id == router_id)
    elif should_filter_user_routers(claims):
        perm_sub = select(UserRouterPermission.router_id).where(
            UserRouterPermission.tenant_id == tenant_id,
            UserRouterPermission.user_id == user_id,
            UserRouterPermission.can_read.is_(True),
        )
        stmt = stmt.where(OpticalBox.router_id.in_(perm_sub))
    boxes = list((await db.execute(stmt.limit(limit))).scalars().all())
    items = []
    for box in boxes:
        subs = getattr(box, "subscribers", None) or []
        online = sum(1 for s in subs if str(getattr(s, "last_reachability_status", "")).upper() == "ONLINE")
        offline = len(subs) - online
        items.append(
            {
                "optical_box_id": str(box.id),
                "router_id": str(box.router_id),
                "box_code": box.box_code,
                "capacity_ports": int(box.capacity_ports),
                "splitter_ratio": box.splitter_ratio,
                "status": box.status,
                "subscribers_total": len(subs),
                "subscribers_online": online,
                "subscribers_offline": offline,
            }
        )
    return {"router_id": str(router_id) if router_id else None, "total_boxes": len(items), "optical_boxes": items}


async def _dispatch_isp_scope(
    scope: str,
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    limit: int,
    get_router_and_client_fn: GetRouterClientFn,
) -> dict[str, Any]:
    opt_rid = uuid.UUID(str(args["router_id"])) if args.get("router_id") else None
    if scope == "ppp_bras":
        return await _inspect_scope_ppp_bras(
            db, claims, _require_router_id(args, scope), limit, get_router_and_client_fn
        )
    if scope == "ipam_pools":
        return await _inspect_scope_ipam_pools(db, tenant_id, claims, opt_rid, limit, get_router_and_client_fn)
    if scope == "qos_queues":
        return await _inspect_scope_qos_queues(
            db, claims, _require_router_id(args, scope), limit, get_router_and_client_fn
        )
    if scope == "sla_history":
        return await _inspect_scope_sla_history(db, tenant_id, user_id, claims, opt_rid, limit)
    if scope == "switching_rogue_dhcp":
        return await _inspect_scope_switching_rogue_dhcp(
            db, claims, _require_router_id(args, scope), get_router_and_client_fn
        )
    if scope == "sdwan_tunnels":
        return await _inspect_scope_sdwan_tunnels(
            db, tenant_id, user_id, claims, opt_rid, limit, get_router_and_client_fn
        )
    if scope == "wifi_rf":
        return await _inspect_scope_wifi_rf(
            db, claims, _require_router_id(args, scope), limit, get_router_and_client_fn
        )
    return await _inspect_scope_optical_boxes(db, tenant_id, user_id, claims, opt_rid, limit)


async def handle_inspect_isp_services(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    get_router_and_client_fn: GetRouterClientFn,
    verify_feature_flag_fn: VerifyFeatureFlagFn,
) -> dict[str, Any]:
    """Tool #31: Inspección unificada de subsistemas ISP por scope con feature-flag dinámico."""
    scope = str(args.get("scope") or "").strip().lower()
    if scope not in ISP_SERVICE_SCOPE_FEATURES:
        allowed = ", ".join(sorted(ISP_SERVICE_SCOPE_FEATURES))
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"scope inválido '{scope}'. Valores permitidos: {allowed}",
        )
    req_feature = ISP_SERVICE_SCOPE_FEATURES[scope]
    if req_feature:
        await verify_feature_flag_fn(db, tenant_id, req_feature)
    limit = clamp_readonly_limit(args.get("limit"), default=50, maximum=100)
    data = await _dispatch_isp_scope(scope, db, tenant_id, user_id, claims, args, limit, get_router_and_client_fn)
    return {"scope": scope, **data}
