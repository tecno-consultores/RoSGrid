# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints de Detección de Tráfico Anómalo y Mitigación Rápida con Safe Mode (Hito 18.3)."""

import collections
import ipaddress
import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import require_action, require_feature, require_roles, resolve_claim_actor
from src.api.v1.webfig_common import execute_safe_mutation, get_router_and_client
from src.core.audit import extract_client_ip, write_audit_log
from src.db.session import get_tenant_db_session
from src.models.core import SystemRoleEnum
from src.schemas.traffic_flow import (
    TrafficAnomaliesResponse,
    TrafficAnomalyItem,
    TrafficMitigationRequest,
    TrafficMitigationResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/traffic-flow",
    tags=["Traffic Flow & Anomalies"],
    dependencies=[Depends(require_feature("ipfix_analytics_enabled"))],
)

_TRAFFIC_READ_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L1,
    SystemRoleEnum.SUPPORT_L2,
    SystemRoleEnum.SUPPORT_L3,
    SystemRoleEnum.NOC_MONITOR,
)

_TRAFFIC_WRITE_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L2,
    SystemRoleEnum.SUPPORT_L3,
)


def _extract_ip_from_address(addr_str: str) -> str:
    """Extrae la dirección IP pura eliminando corchetes IPv6, puertos y máscaras CIDR."""
    clean = addr_str.strip()
    if not clean:
        return ""
    if "/" in clean:
        base_part = clean.split("/", 1)[0].strip()
        if base_part.startswith("[") and "]" in base_part:
            return base_part[1 : base_part.index("]")].strip()
        return base_part
    if clean.startswith("[") and "]" in clean:
        return clean[1 : clean.index("]")].strip()
    try:
        ipaddress.ip_address(clean.split("%", 1)[0])
        return clean
    except ValueError:
        pass
    if clean.count(":") == 1:
        return clean.split(":", 1)[0].strip()
    return clean


def _is_valid_anomaly_source_ip(
    ip_str: str,
    local_router_ips: set[str] | None = None,
) -> bool:
    """Descarta 0.0.0.0, broadcast, loopback, link-local, multicast, reservadas e IPs propias del router."""
    if not ip_str:
        return False
    clean_ip = ip_str.split("%")[0].strip()
    if clean_ip in {"0.0.0.0", "255.255.255.255", "::", "::1"}:
        return False
    if local_router_ips and clean_ip in local_router_ips:
        return False
    try:
        ip_obj = ipaddress.ip_address(clean_ip)
    except ValueError:
        return False
    is_invalid = any(
        (
            ip_obj.is_unspecified,
            ip_obj.is_loopback,
            ip_obj.is_multicast,
            ip_obj.is_link_local,
            ip_obj.is_reserved,
        )
    )
    return not is_invalid


def _evaluate_anomaly_severity(cnt: int, pps: int, threshold_pps: int, protocols: list[str]) -> tuple[str, str]:
    """Determina tipo y severidad del patrón anómalo detectado."""
    if cnt > 1000 or pps > (threshold_pps * 2):
        atype = "POSSIBLE_SYN_FLOOD" if "tcp" in protocols else "HIGH_PPS_BURST"
        return atype, "CRITICAL"
    if pps >= threshold_pps:
        return "HIGH_PPS_BURST", "HIGH"
    return "HIGH_CONNECTION_COUNT", "HIGH"


def _extract_item_pps(item: dict[str, Any]) -> tuple[int, bool]:
    """Extrae paquetes o tasa instantánea de una conexión individual."""
    raw_rate = item.get("orig-rate") or item.get("rate")
    if raw_rate is not None:
        try:
            rate_val = int(raw_rate)
            if rate_val > 0:
                return max(1, rate_val // (8 * 512)), True
        except (ValueError, TypeError):
            pass
    try:
        orig_packets = int(item.get("orig-packets") or item.get("packets") or 1)
    except (ValueError, TypeError):
        orig_packets = 1
    return max(1, orig_packets // 10), False


def _aggregate_connection_stats(
    conns_list: list[Any],
    local_router_ips: set[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Agrupa conexiones por dirección IP de origen descartando direcciones RFC no enrutables."""
    ip_stats: dict[str, dict[str, Any]] = collections.defaultdict(
        lambda: {"count": 0, "pps": 0, "protocols": set(), "has_rate": False}
    )
    for item in conns_list:
        if not isinstance(item, dict):
            continue
        src = str(item.get("src-address", ""))
        ip = _extract_ip_from_address(src)
        if not _is_valid_anomaly_source_ip(ip, local_router_ips):
            continue

        stats = ip_stats[ip]
        stats["count"] += 1
        stats["protocols"].add(str(item.get("protocol", "tcp")).lower())
        pps_val, has_rate = _extract_item_pps(item)
        stats["pps"] += pps_val
        if has_rate:
            stats["has_rate"] = True
    return ip_stats


def _analyze_connections(
    raw_conns: Any,
    threshold_pps: int,
    threshold_conns: int,
    local_router_ips: set[str] | None = None,
) -> list[TrafficAnomalyItem]:
    """Agrupa conexiones de Firewall / IPFIX y detecta patrones de abuso o DDoS."""
    conns_list = raw_conns if isinstance(raw_conns, list) else []
    ip_stats = _aggregate_connection_stats(conns_list, local_router_ips=local_router_ips)

    anomalies: list[TrafficAnomalyItem] = []
    for ip, data in ip_stats.items():
        cnt = data["count"]
        has_rate = data.get("has_rate", False)
        effective_pps = 0 if (cnt < 3 and not has_rate) else data["pps"]
        if cnt < threshold_conns and effective_pps < threshold_pps:
            continue

        protocols = sorted(data["protocols"])
        atype, severity = _evaluate_anomaly_severity(cnt, effective_pps, threshold_pps, protocols)
        anomalies.append(
            TrafficAnomalyItem(
                ip_address=ip,
                connection_count=cnt,
                estimated_pps=effective_pps or data["pps"],
                protocols=protocols,
                anomaly_type=atype,
                severity=severity,
            )
        )

    anomalies.sort(key=lambda a: (a.connection_count, a.estimated_pps), reverse=True)
    return anomalies


@router.get(
    "/anomalies",
    response_model=TrafficAnomaliesResponse,
    dependencies=[Depends(require_action("BGP_LOOKING_GLASS_IPFIX", allow_read_only=True))],
)
async def detect_traffic_anomalies(
    router_id: uuid.UUID = Query(..., description="ID del router a escanear"),
    threshold_pps: int = Query(default=1000, ge=100, le=1000000, description="Umbral de paquetes por segundo"),
    threshold_conns: int = Query(default=500, ge=50, le=100000, description="Umbral de conexiones concurrentes"),
    claims: dict[str, Any] = Depends(require_roles(*_TRAFFIC_READ_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> TrafficAnomaliesResponse:
    """Escanea la tabla de conexiones de RouterOS para identificar hosts maliciosos o saturación."""
    _, client = await get_router_and_client(router_id, claims, db)

    local_ips: set[str] = set()
    async with client:
        raw_conns = await client.get("/ip/firewall/connection")
        try:
            raw_addrs = await client.get("/ip/address")
            if isinstance(raw_addrs, list):
                for addr_item in raw_addrs:
                    if isinstance(addr_item, dict) and "address" in addr_item:
                        ip_str = str(addr_item["address"]).split("/")[0].strip()
                        if ip_str:
                            local_ips.add(ip_str)
        except Exception as exc:
            logger.debug("Fallback sin IPs locales en detección de tráfico anómalo: %s", exc)

    items = _analyze_connections(raw_conns, threshold_pps, threshold_conns, local_router_ips=local_ips)
    return TrafficAnomaliesResponse(
        router_id=router_id,
        threshold_pps=threshold_pps,
        threshold_conns=threshold_conns,
        anomalies_detected=len(items),
        items=items,
    )


def _normalize_mitigation_target(raw_target: str) -> tuple[str, str, int]:
    """Normaliza IP/CIDR/host:port y devuelve (address_str, prefix_cidr_str, ip_version)."""
    cleaned = raw_target.strip()
    if "/" in cleaned:
        try:
            net = ipaddress.ip_network(cleaned, strict=False)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Dirección IP reservada o inválida para mitigación FastDrop/Blackhole.",
            ) from exc
        net_ip = str(net.network_address)
        if not _is_valid_anomaly_source_ip(net_ip):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Dirección IP reservada o inválida para mitigación FastDrop/Blackhole.",
            )
        norm_cidr = str(net)
        return norm_cidr, norm_cidr, net.version

    target_ip_clean = _extract_ip_from_address(cleaned)
    if not _is_valid_anomaly_source_ip(target_ip_clean):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Dirección IP reservada o inválida para mitigación FastDrop/Blackhole.",
        )
    ip_obj = ipaddress.ip_address(target_ip_clean.split("%", 1)[0].strip())
    clean_ip = str(ip_obj)
    prefix_len = 128 if ip_obj.version == 6 else 32
    return clean_ip, f"{clean_ip}/{prefix_len}", ip_obj.version


@router.post(
    "/mitigate",
    response_model=TrafficMitigationResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_action("BGP_LOOKING_GLASS_IPFIX"))],
)
async def mitigate_traffic_anomaly(
    payload: TrafficMitigationRequest,
    request: Request,
    claims: dict[str, Any] = Depends(require_roles(*_TRAFFIC_WRITE_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> TrafficMitigationResponse:
    """Aplica mitigación FastDrop o Blackhole en el MikroTik bajo Safe Mode con auditoría inmutable."""
    clean_address, clean_prefix, ip_version = _normalize_mitigation_target(payload.target_ip)

    router_obj, client = await get_router_and_client(payload.router_id, claims, db, require_write=True)
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    actor_username = resolve_claim_actor(claims, "operator")
    actor_role = claims.get("rol", SystemRoleEnum.SUPPORT_L2)
    actor_ip = extract_client_ip(request)

    rule_id = f"mitig-{uuid.uuid4().hex[:8]}"

    async with client:
        if payload.action == "fast_drop":
            menu_path = "ipv6/firewall/address-list" if ip_version == 6 else "ip/firewall/address-list"
            body = {
                "list": "BLACKHOLE_MITIGATION",
                "address": clean_address,
                "timeout": f"{payload.duration_seconds}s",
                "comment": payload.comment,
            }
            await execute_safe_mutation(
                client=client,
                menu=menu_path,
                action="create",
                before_state=body,
                coro_fn=lambda: client.put(f"/{menu_path}", json_data=body),
            )
        else:
            route_menu = "ipv6/route" if ip_version == 6 else "ip/route"
            route_body = {
                "dst-address": clean_prefix,
                "type": "blackhole",
                "comment": payload.comment,
            }
            await execute_safe_mutation(
                client=client,
                menu=route_menu,
                action="create",
                before_state=route_body,
                coro_fn=lambda: client.put(f"/{route_menu}", json_data=route_body),
            )

    # Registro forense inmutable en PostgreSQL WORM
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=user_id,
        actor_username=actor_username,
        actor_role=actor_role,
        actor_ip=actor_ip,
        actor_user_agent=request.headers.get("User-Agent"),
        event_category="SECURITY",
        event_action="TRAFFIC_ANOMALY_MITIGATED",
        router_id=router_obj.id,
        router_display_name=router_obj.display_name,
        before_state={"target_ip": payload.target_ip, "action": payload.action},
        after_state={"status": "APPLIED", "rule_id": rule_id, "duration": payload.duration_seconds},
    )
    await db.commit()

    return TrafficMitigationResponse(
        status="MITIGATED",
        router_id=payload.router_id,
        target_ip=payload.target_ip,
        action_taken=payload.action,
        rule_or_list_id=rule_id,
        safemode_applied=True,
        audit_event="TRAFFIC_ANOMALY_MITIGATED",
    )
