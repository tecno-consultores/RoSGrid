# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Helpers puros de parseo, serialización y formateo para herramientas MCP."""

import math
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException

from src.models.core import SystemRoleEnum
from src.models.inventory import Router
from src.schemas.topology_l2 import L2TopologyResponse
from src.services.mcp_tools.catalog import ALLOWED_UPGRADE_CHANNELS
from src.services.mcp_tools.readonly_query import sanitize_ros_readonly_payload

_SYSLOG_SEVERITY_RANK: dict[str, int] = {
    "debug": 0,
    "info": 1,
    "informational": 1,
    "notice": 2,
    "warning": 3,
    "warn": 3,
    "error": 4,
    "err": 4,
    "critical": 5,
    "crit": 5,
    "alert": 6,
    "emergency": 7,
    "emerg": 7,
}

_RTT_UNIT_RE = re.compile(r"^\s*<?\s*([0-9]+(?:\.[0-9]+)?)\s*(us|ms|s)?\s*$", re.IGNORECASE)
_RTT_COMPOUND_FULL_RE = re.compile(r"^\s*<?\s*(?:[0-9]+(?:\.[0-9]+)?\s*(?:us|ms|s)\s*)+$", re.IGNORECASE)
_RTT_COMPOUND_PART_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*(us|ms|s)", re.IGNORECASE)
_RTT_CLOCK_RE = re.compile(r"^(?:(\d+):)?(\d+):(\d+(?:\.\d+)?)$")
_PING_OK_STATUSES: frozenset[str] = frozenset({"", "ok", "received"})


def classify_optical_rx(rx_power: float | None) -> str:
    """Clasifica el nivel de recepción óptica SFP en dBm alineado con SOP-1."""
    if rx_power is None or not math.isfinite(rx_power):
        return "NO_SIGNAL_OR_UNSUPPORTED"
    if rx_power < -27.0:
        return "CRITICAL_LOW_LIGHT"
    if rx_power < -22.0:
        return "WARNING_LOW_LIGHT"
    if rx_power > -3.0:
        return "WARNING_HIGH_POWER"
    return "OPTIMAL"


def parse_rx_power(val: Any) -> float | None:
    """Convierte lecturas ópticas ('-22.5 dBm') a float finito."""
    if val is None or isinstance(val, bool):
        return None
    try:
        parsed = float(str(val).replace("dBm", "").strip())
    except ValueError:
        return None
    return parsed if math.isfinite(parsed) else None


def parse_float_metric(val: Any, suffixes: tuple[str, ...] = ()) -> float | None:
    """Convierte valores numéricos RouterOS con unidades ('42C', '3.3V', '14mA', '1310nm') a float finito."""
    if val is None or isinstance(val, bool):
        return None
    raw = str(val).strip()
    for suf in suffixes:
        if raw.lower().endswith(suf.lower()):
            raw = raw[: -len(suf)].strip()
    try:
        parsed = float(raw)
    except ValueError:
        return None
    return parsed if math.isfinite(parsed) else None


def parse_bool_flag(val: Any) -> bool | None:
    """Normaliza banderas booleanas RouterOS ('true'/'yes'/True -> True)."""
    if isinstance(val, bool):
        return val
    if val is None:
        return None
    lower = str(val).strip().lower()
    if lower in {"true", "yes", "1"}:
        return True
    if lower in {"false", "no", "0"}:
        return False
    return None


def parse_int_arg(raw_val: Any, field_name: str, default: int) -> int:
    """Valida un entero estricto rechazando bool, float, NaN/Inf y cadenas no enteras con HTTP 422."""
    if raw_val is None:
        return default
    if isinstance(raw_val, (bool, float)):
        raise HTTPException(status_code=422, detail=f"{field_name} debe ser un número entero")
    try:
        return int(raw_val)
    except (ValueError, TypeError, OverflowError) as exc:
        raise HTTPException(status_code=422, detail=f"{field_name} debe ser un número entero") from exc


def parse_bool_arg(raw_val: Any, field_name: str, default: bool) -> bool:
    """Valida un booleano estricto evitando que cadenas como 'false' se evalúen como True."""
    if raw_val is None:
        return default
    if isinstance(raw_val, bool):
        return raw_val
    if isinstance(raw_val, str):
        parsed = parse_bool_flag(raw_val)
        if parsed is not None:
            return parsed
    raise HTTPException(status_code=422, detail=f"{field_name} debe ser un valor booleano")


def is_sfp_interface_entry(entry: Any) -> bool:
    """Determina si una entrada de /interface/ethernet corresponde a un puerto óptico SFP/QSFP."""
    if not isinstance(entry, dict):
        return False
    name = str(entry.get("name") or entry.get("default-name") or "").lower()
    if any(tok in name for tok in ("sfp", "qsfp", "combo")):
        return True
    return any(k in entry for k in ("sfp-rate-select", "sfp-shutdown-temperature", "sfp-ignore-rx-los"))


def parse_sfp_monitor_entry(ifname: str, data: dict[str, Any]) -> dict[str, Any]:
    """Normaliza la salida de /interface/ethernet/monitor (once=true) para diagnóstico DDM."""
    rx_val = parse_rx_power(data.get("sfp-rx-power"))
    tx_val = parse_rx_power(data.get("sfp-tx-power"))
    return {
        "interface": ifname,
        "sfp_rx_power_dbm": rx_val,
        "sfp_tx_power_dbm": tx_val,
        "sfp_temperature_c": parse_float_metric(data.get("sfp-temperature"), ("C", "°C")),
        "sfp_voltage_v": parse_float_metric(data.get("sfp-supply-voltage"), ("V",)),
        "sfp_tx_bias_ma": parse_float_metric(data.get("sfp-tx-bias-current"), ("mA",)),
        "sfp_wavelength_nm": parse_float_metric(data.get("sfp-wavelength"), ("nm",)),
        "link_status": data.get("status"),
        "rate": data.get("rate"),
        "sfp_module_present": parse_bool_flag(data.get("sfp-module-present")),
        "sfp_rx_loss": parse_bool_flag(data.get("sfp-rx-loss")),
        "sfp_tx_fault": parse_bool_flag(data.get("sfp-tx-fault")),
        "optical_status": classify_optical_rx(rx_val),
    }


def _unit_to_ms(num: float, unit: str) -> float:
    low = unit.lower()
    if low == "us":
        return num / 1000.0
    if low == "s":
        return num * 1000.0
    return num


def parse_ros_rtt_ms(raw_rtt: Any) -> float | None:
    """Convierte tiempos RTT de RouterOS ('2ms', '1ms234us', '450us', '<1ms', '00:00:00.012') a milisegundos."""
    if raw_rtt is None or isinstance(raw_rtt, bool):
        return None
    if isinstance(raw_rtt, (int, float)):
        val = float(raw_rtt)
        return round(val, 3) if math.isfinite(val) else None
    text = str(raw_rtt).strip()
    if not text:
        return None
    if _RTT_COMPOUND_FULL_RE.match(text):
        total_ms = sum(_unit_to_ms(float(n), u) for n, u in _RTT_COMPOUND_PART_RE.findall(text))
        return round(total_ms, 3)
    unit_match = _RTT_UNIT_RE.match(text)
    if unit_match:
        return round(_unit_to_ms(float(unit_match.group(1)), unit_match.group(2) or "ms"), 3)
    clock_match = _RTT_CLOCK_RE.match(text)
    if clock_match:
        hours = int(clock_match.group(1) or 0)
        minutes = int(clock_match.group(2))
        seconds = float(clock_match.group(3))
        return round(((hours * 3600) + (minutes * 60) + seconds) * 1000.0, 3)
    return None


def _safe_nonneg_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(str(val).strip())
    except ValueError:
        return None


def _is_ping_reply_ok(entry: dict[str, Any]) -> bool:
    status_str = str(entry.get("status") or "").strip().lower()
    if status_str not in _PING_OK_STATUSES:
        return False
    if parse_ros_rtt_ms(entry.get("time")) is not None or parse_ros_rtt_ms(entry.get("rtt")) is not None:
        return True
    rec = _safe_nonneg_int(entry.get("received"))
    if rec is not None:
        return rec > 0
    return status_str in {"ok", "received"} or parse_ros_rtt_ms(entry.get("avg-rtt")) is not None


def _extract_ping_entry_rtt(entry: dict[str, Any]) -> float | None:
    if not _is_ping_reply_ok(entry):
        return None
    for key in ("time", "rtt"):
        parsed = parse_ros_rtt_ms(entry.get(key))
        if parsed is not None:
            return parsed
    if entry.get("seq") is None:
        return parse_ros_rtt_ms(entry.get("avg-rtt"))
    return None


def summarize_ping_results(raw: Any, sent_expected: int) -> dict[str, Any]:
    """Resume resultados de /ping (min/avg/max RTT, jitter y pérdida de paquetes)."""
    entries = [e for e in raw if isinstance(e, dict)] if isinstance(raw, list) else []
    rtts = [rtt for e in entries if (rtt := _extract_ping_entry_rtt(e)) is not None]
    received = sum(1 for e in entries if _is_ping_reply_ok(e))
    sent = max(sent_expected, len(entries)) if entries else sent_expected
    received = min(received, sent)
    loss_pct = round(((sent - received) / sent) * 100.0, 2) if sent > 0 else 100.0
    jitter = (
        round(sum(abs(rtts[i] - rtts[i - 1]) for i in range(1, len(rtts))) / (len(rtts) - 1), 3)
        if len(rtts) > 1
        else 0.0
    )
    return {
        "sent": sent,
        "received": received,
        "packet_loss_pct": loss_pct,
        "min_rtt_ms": min(rtts) if rtts else None,
        "avg_rtt_ms": round(sum(rtts) / len(rtts), 3) if rtts else None,
        "max_rtt_ms": max(rtts) if rtts else None,
        "jitter_ms": jitter if rtts else None,
    }


def summarize_traceroute_results(raw: Any) -> dict[str, Any]:
    """Resume saltos de /tool/traceroute detectando saltos con pérdida o timeouts."""
    hops = [e for e in raw if isinstance(e, dict)] if isinstance(raw, list) else []
    responding = [h for h in hops if str(h.get("address") or "").strip() not in {"", "*", "0.0.0.0"}]
    return {
        "total_hops": len(hops),
        "responding_hops": len(responding),
        "timeout_hops": len(hops) - len(responding),
        "last_hop_address": str(responding[-1].get("address")) if responding else None,
    }


def _parse_event_timestamp(raw_ts: Any) -> datetime | None:
    if isinstance(raw_ts, datetime):
        return raw_ts if raw_ts.tzinfo else raw_ts.replace(tzinfo=UTC)
    if not isinstance(raw_ts, str) or not raw_ts.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw_ts.strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _event_matches_filters(
    ev: dict[str, Any],
    *,
    min_rank: int | None,
    topic_needle: str | None,
    search_needle: str | None,
    cutoff_dt: datetime | None,
) -> bool:
    if min_rank is not None:
        ev_rank = _SYSLOG_SEVERITY_RANK.get(str(ev.get("severity") or "info").strip().lower(), 1)
        if ev_rank < min_rank:
            return False
    if topic_needle and topic_needle not in str(ev.get("topics") or "").lower():
        return False
    if search_needle:
        haystack = f"{ev.get('topics', '')} {ev.get('message', '')}".lower()
        if search_needle not in haystack:
            return False
    if cutoff_dt is not None:
        ev_dt = _parse_event_timestamp(ev.get("timestamp"))
        if ev_dt is not None and ev_dt < cutoff_dt:
            return False
    return True


def filter_syslog_events(
    events: list[dict[str, Any]],
    *,
    severity_min: str | None = None,
    topic_contains: str | None = None,
    search_text: str | None = None,
    since_minutes: int | None = None,
) -> list[dict[str, Any]]:
    """Filtra eventos Syslog por severidad mínima, tópico, texto libre y ventana temporal."""
    min_rank: int | None = None
    if severity_min:
        key = str(severity_min).strip().lower()
        if key not in _SYSLOG_SEVERITY_RANK:
            raise HTTPException(status_code=422, detail=f"severity_min inválido: {severity_min}")
        min_rank = _SYSLOG_SEVERITY_RANK[key]
    cutoff_dt: datetime | None = None
    if since_minutes is not None:
        if isinstance(since_minutes, (bool, float)) or since_minutes < 1 or since_minutes > 10080:
            raise HTTPException(status_code=422, detail="since_minutes debe estar entre 1 y 10080")
        cutoff_dt = datetime.now(UTC) - timedelta(minutes=since_minutes)
    topic_needle = str(topic_contains).strip().lower() if topic_contains else None
    search_needle = str(search_text).strip().lower() if search_text else None
    return [
        ev
        for ev in events
        if _event_matches_filters(
            ev,
            min_rank=min_rank,
            topic_needle=topic_needle,
            search_needle=search_needle,
            cutoff_dt=cutoff_dt,
        )
    ]


def _infer_local_log_severity(topics: str) -> str:
    lower = topics.lower()
    for sev in ("critical", "error", "warning", "debug"):
        if sev in lower:
            return sev
    return "info"


def normalize_router_local_log(raw_logs: Any, limit: int = 50) -> list[dict[str, Any]]:
    """Normaliza entradas de /rest/log de RouterOS v7 al esquema de eventos Syslog MCP."""
    if not isinstance(raw_logs, list):
        return []
    entries = [e for e in raw_logs if isinstance(e, dict)][-limit:]
    normalized: list[dict[str, Any]] = []
    for entry in reversed(entries):
        topics = str(entry.get("topics") or "system")
        severity = _infer_local_log_severity(topics)
        msg = str(sanitize_ros_readonly_payload(str(entry.get("message") or "")) or "")
        normalized.append(
            {
                "source": "router_local_log",
                "timestamp": str(entry.get("time") or ""),
                "topics": topics,
                "severity": severity,
                "message": msg,
                "is_critical": severity in {"warning", "error", "critical"},
            }
        )
    return normalized


def _enum_str(val: Any) -> str | None:
    if val is None:
        return None
    return str(val.value) if hasattr(val, "value") else str(val)


def serialize_subscriber_summary(sub: Any) -> dict[str, Any]:
    """Serializa un SubscriberDevice para herramientas MCP sin exponer secretos de bóveda."""
    profile = getattr(sub, "__dict__", {}).get("bandwidth_profile")
    box = getattr(sub, "__dict__", {}).get("optical_box_rel")
    return {
        "subscriber_device_id": str(sub.id),
        "router_id": str(sub.router_id),
        "endpoint_identifier": sub.endpoint_identifier,
        "service_type": _enum_str(getattr(sub, "service_type", None)),
        "status": _enum_str(getattr(sub, "status", None)),
        "reachability_status": getattr(sub, "last_reachability_status", None),
        "assigned_ipv4": getattr(sub, "assigned_ipv4", None),
        "ipv6_delegated_prefix": str(sub.ipv6_delegated_prefix)
        if getattr(sub, "ipv6_delegated_prefix", None)
        else None,
        "device_serial": getattr(sub, "device_serial", None),
        "onu_mac_address": getattr(sub, "onu_mac_address", None),
        "cpe_wifi_mac_address": getattr(sub, "cpe_wifi_mac_address", None),
        "pon_port": getattr(sub, "pon_port", None),
        "optical_box": getattr(box, "box_code", None) if box is not None else getattr(sub, "optical_box", None),
        "optical_box_id": str(sub.optical_box_id) if getattr(sub, "optical_box_id", None) else None,
        "optical_box_port": getattr(sub, "optical_box_port", None),
        "rx_optical_power_dbm": (
            float(sub.rx_optical_power_dbm) if getattr(sub, "rx_optical_power_dbm", None) is not None else None
        ),
        "bandwidth_profile_id": str(sub.bandwidth_profile_id) if getattr(sub, "bandwidth_profile_id", None) else None,
        "bandwidth_profile_name": getattr(profile, "name", None) if profile is not None else None,
        "last_seen_at": sub.last_seen_at.isoformat()
        if isinstance(getattr(sub, "last_seen_at", None), datetime)
        else None,
    }


def serialize_bandwidth_profile(prof: Any) -> dict[str, Any]:
    """Serializa un BandwidthProfile del tenant para descubrimiento MCP."""
    return {
        "bandwidth_profile_id": str(prof.id),
        "name": prof.name,
        "rate_down_kbps": int(prof.rate_down_kbps),
        "rate_up_kbps": int(prof.rate_up_kbps),
        "burst_down_kbps": int(getattr(prof, "burst_down_kbps", 0) or 0),
        "burst_up_kbps": int(getattr(prof, "burst_up_kbps", 0) or 0),
        "priority": int(getattr(prof, "priority", 8) or 8),
        "queue_type": getattr(prof, "queue_type", "pcq-download-default"),
    }


def serialize_backup_summary(bkp: Any) -> dict[str, Any]:
    """Serializa metadatos de un RouterBackup válido para herramientas Diff MCP."""
    return {
        "backup_id": str(bkp.id),
        "router_id": str(bkp.router_id),
        "backup_type": getattr(bkp, "backup_type", "AUTOMATIC_NIGHTLY"),
        "ros_version_at_backup": getattr(bkp, "ros_version_at_backup", ""),
        "rsc_sha256_hash": getattr(bkp, "rsc_sha256_hash", ""),
        "rsc_size_bytes": int(getattr(bkp, "rsc_size_bytes", 0) or 0),
        "diff_lines_added": int(getattr(bkp, "diff_lines_added", 0) or 0),
        "diff_lines_removed": int(getattr(bkp, "diff_lines_removed", 0) or 0),
        "created_at": bkp.created_at.isoformat() if isinstance(getattr(bkp, "created_at", None), datetime) else None,
    }


def serialize_approval_summary(req: Any) -> dict[str, Any]:
    """Serializa una solicitud Maker-Checker con payload sanitizado."""
    return {
        "approval_request_id": str(req.id),
        "router_id": str(req.router_id) if getattr(req, "router_id", None) else None,
        "action_type": _enum_str(getattr(req, "action_type", None)),
        "status": _enum_str(getattr(req, "status", None)),
        "summary": getattr(req, "summary", ""),
        "ros_rest_method": getattr(req, "ros_rest_method", ""),
        "ros_rest_path": getattr(req, "ros_rest_path", ""),
        "request_payload": sanitize_ros_readonly_payload(getattr(req, "request_payload", {}) or {}),
        "review_comment": getattr(req, "review_comment", None),
        "created_at": req.created_at.isoformat() if isinstance(getattr(req, "created_at", None), datetime) else None,
        "expires_at": req.expires_at.isoformat() if isinstance(getattr(req, "expires_at", None), datetime) else None,
        "executed_at": req.executed_at.isoformat() if isinstance(getattr(req, "executed_at", None), datetime) else None,
    }


def serialize_maintenance_window(win: Any) -> dict[str, Any]:
    """Serializa una ventana de mantenimiento activa o próxima."""
    now = datetime.now(UTC)
    starts = getattr(win, "starts_at", None)
    ends = getattr(win, "ends_at", None)
    if isinstance(starts, datetime) and starts.tzinfo is None:
        starts = starts.replace(tzinfo=UTC)
    if isinstance(ends, datetime) and ends.tzinfo is None:
        ends = ends.replace(tzinfo=UTC)
    is_active = bool(starts and ends and starts <= now <= ends)
    return {
        "window_id": str(win.id),
        "title": getattr(win, "title", ""),
        "reason": getattr(win, "reason", ""),
        "router_id": str(win.router_id) if getattr(win, "router_id", None) else None,
        "target_tag": getattr(win, "target_tag", None),
        "suppress_alerts": bool(getattr(win, "suppress_alerts", True)),
        "is_active_now": is_active,
        "starts_at": starts.isoformat() if isinstance(starts, datetime) else None,
        "ends_at": ends.isoformat() if isinstance(ends, datetime) else None,
    }


def serialize_audit_log_summary(row: Any) -> dict[str, Any]:
    """Serializa un evento WORM de AuditLog redactando cualquier dato sensible."""
    return {
        "audit_id": str(row.id),
        "seq_num": getattr(row, "seq_num", None),
        "actor_username": getattr(row, "actor_username", ""),
        "actor_role": _enum_str(getattr(row, "actor_role", None)),
        "event_category": getattr(row, "event_category", ""),
        "event_action": getattr(row, "event_action", ""),
        "router_id": str(row.router_id) if getattr(row, "router_id", None) else None,
        "ros_rest_method": getattr(row, "ros_rest_method", None),
        "ros_rest_endpoint": getattr(row, "ros_rest_endpoint", None),
        "status_code": int(getattr(row, "status_code", 200) or 200),
        "after_state": sanitize_ros_readonly_payload(getattr(row, "after_state", None)),
        "created_at": row.created_at.isoformat() if isinstance(getattr(row, "created_at", None), datetime) else None,
    }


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
    if raw_thresh is None:
        raw_thresh = 1.0
    if isinstance(raw_thresh, bool):
        raise HTTPException(status_code=422, detail="safety_stop_threshold_percent debe ser un número")
    try:
        threshold = float(raw_thresh)
    except (ValueError, TypeError, OverflowError) as exc:
        raise HTTPException(status_code=422, detail="safety_stop_threshold_percent debe ser un número") from exc
    if not math.isfinite(threshold) or threshold < 0.1 or threshold > 100.0:
        raise HTTPException(status_code=422, detail="safety_stop_threshold_percent debe estar entre 0.1 y 100.0")
    return (
        rids,
        channel,
        target_version,
        parse_bool_arg(args.get("poe_aware"), "poe_aware", True),
        parse_bool_arg(args.get("auto_upgrade_firmware"), "auto_upgrade_firmware", True),
        threshold,
    )
