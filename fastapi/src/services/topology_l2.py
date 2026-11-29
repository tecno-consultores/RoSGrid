# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import logging
import re
import urllib.parse
import uuid
from datetime import datetime, timezone
from typing import Any

from src.models.inventory import Router
from src.redis_layer.client import get_redis_client
from src.schemas.topology_l2 import L2TopologyResponse, TopologyEdge, TopologyNode

logger = logging.getLogger(__name__)

TOPOLOGY_CACHE_TTL_SECONDS = 60


def _extract_router_host(api_base_url: str | None) -> str:
    raw = str(api_base_url or "").strip()
    if not raw:
        return ""
    candidate = raw if "://" in raw else f"https://{raw}"
    parsed = urllib.parse.urlparse(candidate)
    if parsed.hostname:
        return parsed.hostname
    return raw.split("://")[-1].split("/")[0].strip("[]")


def _normalize_interface_name(name: str) -> str:
    """Normaliza nombres compuestos de RouterOS (ej. 'ether3,bridge-anillo' o 'bridge-anillo/sfp-sfpplus1') al identificador físico base."""
    if not name:
        return "unknown"
    m = re.search(
        r"(ether\d+|sfp-sfpplus\d+|sfp28-\d+|qsfpplus\d+|qsfp28-\d+|sfp\d+|qsfp\d+|wlan\d+|wifi\d+)",
        name,
        re.IGNORECASE,
    )
    if m:
        return m.group(1).lower()
    return name.split(",")[0].split("/")[-1].strip().lower()


def _build_canonical_edge_id(r1: uuid.UUID, if1: str, r2: uuid.UUID, if2: str) -> str:
    """Genera un identificador canónico determinista para una arista bidireccional."""
    p1 = f"{r1}:{if1}"
    p2 = f"{r2}:{if2}"
    return f"edge_{p1}__{p2}" if p1 < p2 else f"edge_{p2}__{p1}"


def _match_neighbor_to_router(
    neighbor: dict[str, Any],
    routers_by_identity: dict[str, Router],
    routers_by_ip: dict[str, Router],
) -> Router | None:
    """Coteja un registro de vecino contra el mapa de routers adoptados en el tenant."""
    ident = neighbor.get("identity")
    if ident and ident in routers_by_identity:
        return routers_by_identity[ident]

    addr = neighbor.get("address")
    if addr and addr in routers_by_ip:
        return routers_by_ip[addr]

    return None


def _extract_poe_status(neighbor: dict[str, Any], poe_map: dict[str, Any]) -> tuple[bool, float | None]:
    """Determina si el puerto local entrega energía PoE al equipo vecino."""
    local_if = _normalize_interface_name(neighbor.get("interface", ""))
    poe_info = poe_map.get(local_if, {})
    is_delivering = poe_info.get("poe-out-status") == "delivering-power"
    if not is_delivering:
        return False, None
    raw_power = str(poe_info.get("poe-out-power") or "").strip()
    m_pwr = re.search(r"[-+]?\d+(?:\.\d+)?", raw_power)
    power = float(m_pwr.group(0)) if m_pwr else 0.0
    return True, power


def _process_single_neighbor(
    src_id: uuid.UUID,
    n: dict[str, Any],
    router_poe: dict[str, Any],
    routers_by_identity: dict[str, Router],
    routers_by_ip: dict[str, Router],
    pse_nodes: set[uuid.UUID],
) -> tuple[str, TopologyEdge] | None:
    """Procesa un registro de vecino determinando adyacencia y PoE."""
    target_router = _match_neighbor_to_router(n, routers_by_identity, routers_by_ip)
    if not target_router or target_router.id == src_id:
        return None

    raw_src_if = n.get("interface", "unknown")
    raw_tgt_if = n.get("interface-name", "unknown")
    src_if = _normalize_interface_name(raw_src_if)
    tgt_if = _normalize_interface_name(raw_tgt_if)
    edge_id = _build_canonical_edge_id(src_id, src_if, target_router.id, tgt_if)

    is_poe, watts = _extract_poe_status(n, router_poe)
    if is_poe:
        pse_nodes.add(src_id)

    disc = str(n.get("discovered-by", "")).lower()
    proto = "LLDP" if "lldp" in disc else n.get("discovery-protocol", "MNDP")

    edge = TopologyEdge(
        id=edge_id,
        source_router_id=src_id,
        source_interface=src_if,
        target_router_id=target_router.id,
        target_interface=tgt_if,
        link_speed=n.get("link-speed"),
        protocol=proto,
        is_poe_delivering=is_poe,
        poe_power_watts=watts,
    )
    return edge_id, edge


def _merge_topology_edge(existing: TopologyEdge, candidate: TopologyEdge) -> TopologyEdge:
    """Combina ambos sentidos de un enlace L2 preservando entrega PoE y mayor consumo."""
    is_poe = existing.is_poe_delivering or candidate.is_poe_delivering
    watts = existing.poe_power_watts if existing.poe_power_watts is not None else candidate.poe_power_watts
    if candidate.is_poe_delivering and candidate.poe_power_watts is not None:
        if not existing.is_poe_delivering or (existing.poe_power_watts or 0.0) < candidate.poe_power_watts:
            watts = candidate.poe_power_watts
    updates: dict[str, Any] = {
        "is_poe_delivering": is_poe,
        "poe_power_watts": watts,
        "link_speed": existing.link_speed or candidate.link_speed,
        "protocol": "LLDP" if "LLDP" in (existing.protocol, candidate.protocol) else existing.protocol,
    }
    if candidate.is_poe_delivering and not existing.is_poe_delivering:
        updates["source_router_id"] = candidate.source_router_id
        updates["source_interface"] = candidate.source_interface
        updates["target_router_id"] = candidate.target_router_id
        updates["target_interface"] = candidate.target_interface
    return existing.model_copy(update=updates)


def _build_topology_nodes(routers: list[Router], pse_nodes: set[uuid.UUID]) -> list[TopologyNode]:
    """Genera la lista de nodos del grafo con su rol PoE detectado."""
    return [
        TopologyNode(
            id=r.id,
            display_name=r.display_name,
            ros_identity=r.ros_identity,
            model_name=r.model_name,
            board_name=r.board_name,
            ros_version=r.ros_version,
            status="ONLINE" if r.is_reachable else "OFFLINE",
            ip_address=_extract_router_host(r.api_base_url),
            is_pse=(r.id in pse_nodes),
        )
        for r in routers
    ]


def process_topology_graph(
    routers: list[Router],
    neighbors_by_router_id: dict[uuid.UUID, list[dict[str, Any]]],
    poe_by_router_id: dict[uuid.UUID, dict[str, Any]] | None = None,
) -> L2TopologyResponse:
    """Construye el grafo topológico L2 a partir del inventario y las tablas de vecinos."""
    poe_data = poe_by_router_id or {}
    routers_by_identity = {r.ros_identity: r for r in routers if r.ros_identity}
    routers_by_ip = {_extract_router_host(r.api_base_url): r for r in routers if _extract_router_host(r.api_base_url)}

    seen_edges: dict[str, TopologyEdge] = {}
    pse_nodes: set[uuid.UUID] = set()

    for src_id, neighbor_list in neighbors_by_router_id.items():
        router_poe = poe_data.get(src_id, {})
        # Evaluar LLDP por router origen (no globalmente en toda la flota)
        router_has_lldp = any("lldp" in str(n.get("discovered-by", "")).lower() for n in neighbor_list)
        for n in neighbor_list:
            disc = str(n.get("discovered-by", "")).lower()

            # Si el router cuenta con LLDP, priorizar enlaces LLDP para evitar mallas falsas MNDP
            if router_has_lldp and "lldp" not in disc:
                continue

            res = _process_single_neighbor(src_id, n, router_poe, routers_by_identity, routers_by_ip, pse_nodes)
            if not res:
                continue
            edge_id, edge = res
            if edge_id not in seen_edges:
                seen_edges[edge_id] = edge
            else:
                seen_edges[edge_id] = _merge_topology_edge(seen_edges[edge_id], edge)

    nodes = _build_topology_nodes(routers, pse_nodes)

    return L2TopologyResponse(
        nodes=nodes,
        edges=list(seen_edges.values()),
        total_nodes=len(nodes),
        total_edges=len(seen_edges),
        timestamp=datetime.now(timezone.utc),
    )


async def get_cached_topology(tenant_id: uuid.UUID) -> L2TopologyResponse | None:
    """Recupera la topología de la memoria volátil de KeyDB si no ha expirado."""
    try:
        redis = get_redis_client()
        raw = await redis.get(f"rg:{tenant_id}:topology:l2:cache")
        if raw:
            return L2TopologyResponse.model_validate_json(raw)
    except Exception as exc:
        logger.warning("Fallo al leer caché de topología L2: %s", exc)
    return None


async def save_cached_topology(tenant_id: uuid.UUID, topology: L2TopologyResponse) -> None:
    """Guarda el grafo de topología en KeyDB con TTL corto (60s) sin tocar Postgres."""
    try:
        redis = get_redis_client()
        await redis.set(
            f"rg:{tenant_id}:topology:l2:cache",
            topology.model_dump_json(),
            ex=TOPOLOGY_CACHE_TTL_SECONDS,
        )
    except Exception as exc:
        logger.warning("Fallo al almacenar caché de topología L2: %s", exc)
