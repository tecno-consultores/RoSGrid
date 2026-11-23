# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Helpers puros de parseo, serialización y formateo para herramientas MCP."""

import uuid
from typing import Any

from fastapi import HTTPException

from src.models.core import SystemRoleEnum
from src.models.inventory import Router
from src.schemas.topology_l2 import L2TopologyResponse
from src.services.mcp_tools.catalog import ALLOWED_UPGRADE_CHANNELS


def classify_optical_rx(rx_power: float | None) -> str:
    """Clasifica el nivel de recepción óptica SFP en dBm."""
    if rx_power is None:
        return "OPTIMAL"
    if rx_power < -25.0:
        return "CRITICAL_LOW_LIGHT"
    if rx_power < -20.0:
        return "WARNING"
    return "OPTIMAL"


def parse_rx_power(val: Any) -> float | None:
    """Convierte lecturas ópticas ('-22.5 dBm') a float."""
    if val is None:
        return None
    try:
        return float(str(val).replace("dBm", "").strip())
    except ValueError:
        return None


def extract_metric_by_name(entries: list[dict[str, Any]], keyword: str) -> float | None:
    """Extrae el valor de una métrica /system/health por palabra clave."""
    for item in entries:
        if keyword in item.get("name", ""):
            return float(item.get("value", 0))
    return None


def extract_health_metrics(health_entries: Any) -> tuple[float | None, float | None]:
    """Extrae temperatura y voltaje desde la respuesta de /system/health."""
    if not isinstance(health_entries, list):
        return None, None
    items = [x for x in health_entries if isinstance(x, dict)]
    return extract_metric_by_name(items, "temperature"), extract_metric_by_name(items, "voltage")


def match_pppoe_entry(entry: Any, username: str) -> str | None:
    """Devuelve el identificador de sesión PPPoE si la entrada coincide con username."""
    if not isinstance(entry, dict) or entry.get("name") != username:
        return None
    val = entry.get(".id")
    if val is not None:
        return str(val)
    fallback = entry.get("id")
    return str(fallback) if fallback is not None else ""


def find_pppoe_item_id(active_list: Any, username: str) -> str | None:
    """Busca el .id de una sesión activa en /ppp/active por nombre de usuario."""
    if not isinstance(active_list, list):
        return None
    for entry in active_list:
        matched = match_pppoe_entry(entry, username)
        if matched is not None:
            return matched
    return None


def should_filter_user_routers(claims: dict[str, Any]) -> bool:
    """Determina si el usuario debe filtrar routers por UserRouterPermission."""
    if claims.get("rol") == SystemRoleEnum.SUPERADMIN_GLOBAL.value:
        return False
    return not bool(claims.get("all_r", False))


def matches_status_filter(is_reachable: bool, s_filter: str | None) -> bool:
    """Filtra routers por estado operativo ONLINE/OFFLINE."""
    if not s_filter:
        return True
    return (s_filter == "ONLINE" and is_reachable) or (s_filter == "OFFLINE" and not is_reachable)


def _extract_tag_text(tag_item: Any) -> str:
    raw_tag = getattr(tag_item, "tag_name", None)
    if raw_tag is None:
        raw_tag = getattr(tag_item, "tag", tag_item)
    return str(raw_tag or "").strip().lower()


def matches_role_filter(router: Router, r_filter: str | None) -> bool:
    """Filtra routers por network_role o etiquetas cargadas."""
    if not r_filter:
        return True
    target = str(r_filter).strip().lower()
    if not target:
        return True
    role_val = str(getattr(router, "network_role", "") or "").strip().lower()
    if role_val == target or target in role_val:
        return True
    loaded_tags = getattr(router, "__dict__", {}).get("tags") or []
    return any(target in tag_val for tag_item in loaded_tags if (tag_val := _extract_tag_text(tag_item)))


def serialize_router_summary(r: Router) -> dict[str, Any]:
    """Serializa el resumen de inventario de un router para respuestas MCP."""
    trust_val = r.ssl_trust_status.value if hasattr(r.ssl_trust_status, "value") else str(r.ssl_trust_status)
    return {
        "id": str(r.id),
        "display_name": r.display_name,
        "system_identity": r.ros_identity or r.display_name,
        "model": r.model_name or "MikroTik RouterOS",
        "network_role": getattr(r, "network_role", None),
        "ros_version": r.ros_version or "v7",
        "is_online": r.is_reachable,
        "ssl_tofu_status": trust_val,
    }


def serialize_incident(inc: Any) -> dict[str, Any]:
    """Serializa un incidente de corte de fibra para respuestas MCP."""
    stat = inc.status.value if hasattr(inc.status, "value") else str(inc.status)
    return {
        "id": str(inc.id),
        "router_id": str(inc.router_id),
        "pon_port": inc.pon_port,
        "optical_box": inc.optical_box,
        "affected_onus_count": inc.affected_onus_count,
        "status": stat,
        "incident_summary": inc.incident_summary,
    }


def format_topology_mcp_result(topology: L2TopologyResponse, router_id: uuid.UUID | None) -> dict[str, Any]:
    """Formatea el grafo L2 para la respuesta del servidor MCP."""
    edges = [
        e for e in topology.edges if not router_id or e.source_router_id == router_id or e.target_router_id == router_id
    ]
    return {
        "total_nodes": topology.total_nodes,
        "total_edges": len(edges),
        "nodes": [n.model_dump(mode="json") for n in topology.nodes],
        "edges": [e.model_dump(mode="json") for e in edges],
    }


def filter_topology_by_allowed_routers(formatted: dict[str, Any], allowed_ids: set[str]) -> dict[str, Any]:
    """Filtra nodos y aristas del grafo L2 según los router_ids autorizados."""
    nodes = [n for n in formatted["nodes"] if str(n.get("router_id")) in allowed_ids]
    edges = [
        e
        for e in formatted["edges"]
        if str(e.get("source_router_id")) in allowed_ids and str(e.get("target_router_id")) in allowed_ids
    ]
    return {
        **formatted,
        "nodes": nodes,
        "edges": edges,
        "total_nodes": len(nodes),
        "total_edges": len(edges),
    }


def parse_poe_upgrade_args(args: dict[str, Any]) -> tuple[list[uuid.UUID], str, str | None, bool, bool, float]:
    """Valida y normaliza argumentos de actualización PoE-aware masiva."""
    raw_ids = args.get("router_ids", [])
    if not raw_ids:
        raise HTTPException(status_code=400, detail="router_ids no puede estar vacío")
    rids = list(dict.fromkeys(uuid.UUID(str(x)) for x in raw_ids))
    channel = str(args.get("channel") or "stable").strip().lower()
    if channel not in ALLOWED_UPGRADE_CHANNELS:
        raise HTTPException(status_code=422, detail=f"Canal de actualización inválido: {channel}")
    raw_target = args.get("target_version")
    target_version = str(raw_target).strip() if raw_target else None
    raw_thresh = args.get("safety_stop_threshold_percent", args.get("safety_stop_threshold_pct", 1.0))
    threshold = float(raw_thresh)
    if threshold < 0.1 or threshold > 100.0:
        raise HTTPException(status_code=422, detail="safety_stop_threshold_percent debe estar entre 0.1 y 100.0")
    return (
        rids,
        channel,
        target_version,
        bool(args.get("poe_aware", True)),
        bool(args.get("auto_upgrade_firmware", True)),
        threshold,
    )
