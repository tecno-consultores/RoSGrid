# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Handlers MCP orientados a router individual (inventario, salud, SFP, routing, ping/traceroute, diff y PPPoE)."""

import ipaddress
import uuid
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.mikrotik.rsc_export import clean_rsc_export_comments
from src.models.core import UserRouterPermission
from src.models.inventory import Router
from src.models.operations import CriticalActionTypeEnum, RouterBackup
from src.services.mcp_tools.approvals import create_mcp_approval_request
from src.services.mcp_tools.helpers import (
    extract_health_metrics,
    find_pppoe_item_id,
    is_sfp_interface_entry,
    matches_role_filter,
    matches_status_filter,
    parse_bool_arg,
    parse_int_arg,
    parse_sfp_monitor_entry,
    serialize_router_summary,
    should_filter_user_routers,
    summarize_ping_results,
    summarize_traceroute_results,
)

GetRouterClientFn = Callable[[uuid.UUID, dict[str, Any], AsyncSession], Awaitable[tuple[Any, Any]]]
ExportRscFn = Callable[[Any], Awaitable[str]]
DecryptBackupFn = Callable[[RouterBackup, uuid.UUID], str]
ComputeDiffStatsFn = Callable[[list[str], list[str]], tuple[int, int, list[str]]]
VerifyRouterPermFn = Callable[[AsyncSession, uuid.UUID, uuid.UUID, dict[str, Any], uuid.UUID], Awaitable[None]]


async def fetch_live_rsc(
    router_id: uuid.UUID,
    claims: dict[str, Any],
    db: AsyncSession,
    *,
    get_router_and_client_fn: GetRouterClientFn,
    managed_client_fn: Callable[[Any], AbstractAsyncContextManager[Any]],
    export_rsc_fn: ExportRscFn,
) -> str:
    """Obtiene y normaliza el script .rsc vivo desde un router MikroTik."""
    _, client = await get_router_and_client_fn(router_id, claims, db)
    async with managed_client_fn(client) as active_client:
        live = await export_rsc_fn(active_client)
        return clean_rsc_export_comments(live)


async def fetch_backup_rsc_from_db(
    target_backup_id: str,
    router_id: uuid.UUID,
    tenant_id: uuid.UUID,
    db: AsyncSession,
    *,
    decrypt_backup_rsc_fn: DecryptBackupFn,
) -> str:
    """Recupera y descifra el contenido .rsc de un respaldo persistido validando tenant y router."""
    target_backup = await db.get(RouterBackup, uuid.UUID(target_backup_id))
    if not target_backup or target_backup.tenant_id != tenant_id or target_backup.router_id != router_id:
        raise HTTPException(status_code=404, detail="Respaldo objetivo no encontrado")
    return clean_rsc_export_comments(decrypt_backup_rsc_fn(target_backup, tenant_id))


async def fetch_target_rsc(
    target_backup_id: str | None,
    router_id: uuid.UUID,
    tenant_id: uuid.UUID,
    claims: dict[str, Any],
    db: AsyncSession,
    *,
    get_router_and_client_fn: GetRouterClientFn,
    managed_client_fn: Callable[[Any], AbstractAsyncContextManager[Any]],
    export_rsc_fn: ExportRscFn,
    decrypt_backup_rsc_fn: DecryptBackupFn,
) -> str:
    """Resuelve el destino del diff (.rsc vivo del router o respaldo histórico en DB)."""
    if not target_backup_id or target_backup_id.upper() == "LIVE":
        return await fetch_live_rsc(
            router_id,
            claims,
            db,
            get_router_and_client_fn=get_router_and_client_fn,
            managed_client_fn=managed_client_fn,
            export_rsc_fn=export_rsc_fn,
        )
    return await fetch_backup_rsc_from_db(
        target_backup_id,
        router_id,
        tenant_id,
        db,
        decrypt_backup_rsc_fn=decrypt_backup_rsc_fn,
    )


async def handle_list_inventory(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
) -> dict[str, Any]:
    """Lista routers autorizados del tenant aplicando RLS, UserRouterPermission y filtros opcionales."""
    stmt = select(Router).options(selectinload(Router.tags)).where(Router.tenant_id == tenant_id)
    if should_filter_user_routers(claims):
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
        serialize_router_summary(r)
        for r in routers
        if matches_status_filter(r.is_reachable, s_filter) and matches_role_filter(r, r_filter)
    ]
    return {"total": len(result), "routers": result}


async def handle_get_router_health(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    get_router_and_client_fn: GetRouterClientFn,
) -> dict[str, Any]:
    """Consulta CPU, RAM, uptime, temperatura y voltaje en vivo de un router."""
    router_id = uuid.UUID(str(args["router_id"]))
    r, client = await get_router_and_client_fn(router_id, claims, db)
    try:
        resource = await client.get("system/resource") or {}
        health = await client.get("system/health") or []
    finally:
        await client.close()
    temp, volt = extract_health_metrics(health)
    return {
        "router_id": str(r.id),
        "cpu_load": resource.get("cpu-load"),
        "free_memory_mb": round(int(resource.get("free-memory", 0)) / (1024 * 1024), 2),
        "total_memory_mb": round(int(resource.get("total-memory", 0)) / (1024 * 1024), 2),
        "uptime": resource.get("uptime"),
        "temperature_c": temp,
        "voltage_v": volt,
    }


async def monitor_single_sfp(client: Any, ifname: str) -> dict[str, Any]:
    """Ejecuta interface/ethernet/monitor once=true sobre un puerto óptico SFP/QSFP."""
    mon = await client.post("interface/ethernet/monitor", {"numbers": ifname, "once": "true"}) or {}
    data = mon[0] if isinstance(mon, list) and mon else (mon if isinstance(mon, dict) else {})
    return parse_sfp_monitor_entry(ifname, data)


async def handle_check_sfp(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    get_router_and_client_fn: GetRouterClientFn,
) -> dict[str, Any]:
    """Inspecciona óptica DDM de un puerto SFP específico o autodescubre hasta 16 interfaces SFP."""
    router_id = uuid.UUID(str(args["router_id"]))
    _, client = await get_router_and_client_fn(router_id, claims, db)
    ifname = str(args.get("interface_name") or "").strip()
    try:
        if ifname:
            entry = await monitor_single_sfp(client, ifname)
            return {"router_id": str(router_id), **entry}
        eth_list = await client.get("interface/ethernet") or []
        sfp_names = [
            str(e.get("name"))
            for e in (eth_list if isinstance(eth_list, list) else [])
            if is_sfp_interface_entry(e) and e.get("name")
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
        results = [await monitor_single_sfp(client, name) for name in sfp_names]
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


async def handle_inspect_routing(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    get_router_and_client_fn: GetRouterClientFn,
) -> dict[str, Any]:
    """Inspecciona sesiones BGP v7 y adyacencias OSPF activas en un router."""
    router_id = uuid.UUID(str(args["router_id"]))
    _, client = await get_router_and_client_fn(router_id, claims, db)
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


def validate_ros_diag_token(raw_val: Any, field_name: str) -> str:
    """Valida tokens de diagnóstico RouterOS (vrf, interface) contra inyección o saltos de línea."""
    clean = str(raw_val).strip()
    if not clean or len(clean) > 64 or any(ch in clean for ch in ("\x00", "\r", "\n", " ", "\t")):
        raise HTTPException(status_code=422, detail=f"{field_name} inválido")
    return clean


def validate_ip_family_consistency(target: str, src_addr: str | None, ip_ver: str | None) -> None:
    """Valida coherencia de familia IP (IPv4/IPv6) entre target, src_address e ip_version."""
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


def _apply_optional_size_and_df(body: dict[str, Any], diag_tool: str, args: dict[str, Any]) -> None:
    if args.get("size") is not None:
        size = parse_int_arg(args["size"], "size", 0)
        if size < 28 or size > 1500:
            raise HTTPException(status_code=422, detail="size debe estar entre 28 y 1500 bytes")
        body["size"] = str(size)
    if args.get("do_not_fragment") is not None:
        if parse_bool_arg(args["do_not_fragment"], "do_not_fragment", False):
            body["do-not-fragment"] = "yes"
        elif diag_tool == "ping":
            body["do-not-fragment"] = "no"
    if diag_tool == "traceroute" and args.get("max_hops") is not None:
        max_hops = parse_int_arg(args["max_hops"], "max_hops", 0)
        if max_hops < 1 or max_hops > 30:
            raise HTTPException(status_code=422, detail="max_hops debe estar entre 1 y 30")
        body["max-hops"] = str(max_hops)


def build_live_diag_payload(diag_tool: str, target: str, cnt: int, args: dict[str, Any]) -> dict[str, Any]:
    """Construye y valida el payload REST RouterOS v7 para /ping o /tool/traceroute."""
    body: dict[str, Any] = {"address": target, "count": str(cnt)}
    if args.get("vrf"):
        body["vrf"] = validate_ros_diag_token(args["vrf"], "vrf")
    src_addr: str | None = None
    if args.get("src_address"):
        src_addr = str(args["src_address"]).strip()
        try:
            ipaddress.ip_address(src_addr)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"src_address inválido: {src_addr}") from exc
        body["src-address"] = src_addr
    if args.get("interface"):
        body["interface"] = validate_ros_diag_token(args["interface"], "interface")
    _apply_optional_size_and_df(body, diag_tool, args)
    if args.get("ip_version"):
        ip_ver = str(args["ip_version"]).strip().lower()
        if ip_ver not in {"ipv4", "ipv6"}:
            raise HTTPException(status_code=422, detail="ip_version debe ser 'ipv4' o 'ipv6'")
        validate_ip_family_consistency(target, src_addr, ip_ver)
    return body


async def handle_live_diagnostic(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    get_router_and_client_fn: GetRouterClientFn,
) -> dict[str, Any]:
    """Ejecuta ping o traceroute acotado en un router MikroTik con resumen RTT/pérdida."""
    router_id = uuid.UUID(str(args["router_id"]))
    diag_tool = str(args["tool"]).strip().lower()
    if diag_tool not in {"ping", "traceroute"}:
        raise HTTPException(status_code=422, detail="tool debe ser 'ping' o 'traceroute'")
    target = str(args["target"]).strip()
    if not target or any(ch in target for ch in ("\x00", "\r", "\n", " ")):
        raise HTTPException(status_code=422, detail="target inválido")
    cnt = max(1, min(parse_int_arg(args.get("count"), "count", 4), 5))
    ros_body = build_live_diag_payload(diag_tool, target, cnt, args)
    ep = "/ping" if diag_tool == "ping" else "/tool/traceroute"
    _, client = await get_router_and_client_fn(router_id, claims, db)
    try:
        res = await client.post(ep, ros_body)
    finally:
        await client.close()
    summary = summarize_ping_results(res, cnt) if diag_tool == "ping" else summarize_traceroute_results(res)
    return {
        "router_id": str(router_id),
        "tool": diag_tool,
        "target": target,
        "count": cnt,
        "parameters": ros_body,
        "summary": summary,
        "results": res,
    }


async def handle_config_diff(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    verify_router_perm_fn: VerifyRouterPermFn,
    decrypt_backup_rsc_fn: DecryptBackupFn,
    compute_diff_stats_fn: ComputeDiffStatsFn,
    get_router_and_client_fn: GetRouterClientFn,
    managed_client_fn: Callable[[Any], AbstractAsyncContextManager[Any]],
    export_rsc_fn: ExportRscFn,
) -> dict[str, Any]:
    """Calcula diff unificado .rsc entre un respaldo base y otro respaldo o el estado LIVE."""
    router_id = uuid.UUID(str(args["router_id"]))
    await verify_router_perm_fn(db, tenant_id, user_id, claims, router_id)
    base_id = uuid.UUID(str(args["base_backup_id"]))
    base_backup = await db.get(RouterBackup, base_id)
    if not base_backup or base_backup.tenant_id != tenant_id or base_backup.router_id != router_id:
        raise HTTPException(status_code=404, detail="Respaldo base no encontrado")
    base_rsc = clean_rsc_export_comments(decrypt_backup_rsc_fn(base_backup, tenant_id))
    target_rsc = await fetch_target_rsc(
        args.get("target_backup_id"),
        router_id,
        tenant_id,
        claims,
        db,
        get_router_and_client_fn=get_router_and_client_fn,
        managed_client_fn=managed_client_fn,
        export_rsc_fn=export_rsc_fn,
        decrypt_backup_rsc_fn=decrypt_backup_rsc_fn,
    )
    added, removed, diff_lines = compute_diff_stats_fn(base_rsc.splitlines(), target_rsc.splitlines())
    return {
        "router_id": str(router_id),
        "base_backup_id": str(base_id),
        "lines_added": added,
        "lines_removed": removed,
        "unified_diff": diff_lines,
    }


async def handle_reconnect_pppoe(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    args: dict[str, Any],
    *,
    get_router_and_client_fn: GetRouterClientFn,
) -> dict[str, Any]:
    """Verifica sesión PPPoE activa en RouterOS y crea propuesta Maker-Checker (AWAITING_APPROVAL)."""
    router_id = uuid.UUID(str(args["router_id"]))
    _, client = await get_router_and_client_fn(router_id, claims, db)
    user_target = str(args["pppoe_username"])
    try:
        active = await client.get("ppp/active") or []
    finally:
        await client.close()
    item_id = find_pppoe_item_id(active, user_target)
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
