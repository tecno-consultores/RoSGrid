# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Catálogo de herramientas MCP, acciones críticas y constantes de validación."""

from typing import Any

from src.models.operations import CriticalActionTypeEnum

MCP_MUTATION_TOOLS: frozenset[str] = frozenset(
    {
        "rosgrid_reconnect_pppoe_client",
        "rosgrid_propose_network_change",
        "rosgrid_isolate_subscriber",
        "rosgrid_restore_subscriber",
        "rosgrid_change_rate_limit",
        "rosgrid_change_subscriber_rate_limit",
        "rosgrid_execute_poe_aware_upgrade",
    }
)

CRITICAL_ACTIONS_MAP: dict[str, CriticalActionTypeEnum] = {
    "ROUTER_REBOOT_OR_SHUTDOWN": CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN,
    "BULK_MULTI_ROUTER_EXECUTION": CriticalActionTypeEnum.BULK_MULTI_ROUTER_EXECUTION,
    "ROUTING_BGP_OSPF_DEFAULT_CHANGE": CriticalActionTypeEnum.ROUTING_BGP_OSPF_DEFAULT_CHANGE,
    "FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE": CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
    "WAN_TRUNK_INTERFACE_OR_IP_CHANGE": CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
    "BACKUP_RESTORE_OR_CUSTOM_SCRIPT": CriticalActionTypeEnum.BACKUP_RESTORE_OR_CUSTOM_SCRIPT,
    "ROUTER_INTERNAL_USER_CHANGE": CriticalActionTypeEnum.ROUTER_INTERNAL_USER_CHANGE,
}

RESERVED_MCP_PAYLOAD_KEYS: frozenset[str] = frozenset(
    {
        "mcp_tool",
        "router_ids",
        "subscriber_device_id",
        "bandwidth_profile_id",
        "rosgrid_deferred_op",
        "__encrypted_fields__",
        "__rosgrid_dispatch_sig__",
    }
)

ALLOWED_MCP_PROPOSE_HTTP_METHODS: frozenset[str] = frozenset({"POST", "PATCH", "PUT", "DELETE"})

ALLOWED_DIAG_LEVELS: frozenset[str] = frozenset({"WARNING", "ERROR", "CRITICAL"})

ALLOWED_UPGRADE_CHANNELS: frozenset[str] = frozenset({"stable", "long-term", "testing", "development"})


def resolve_critical_action(category: str) -> CriticalActionTypeEnum:
    """Resuelve la categoría crítica de Maker-Checker con fallback seguro."""
    return CRITICAL_ACTIONS_MAP.get(category.upper(), CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE)


MCP_TOOLS_CATALOG: list[dict[str, Any]] = [
    {
        "name": "rosgrid_list_inventory",
        "description": "Lista routers MikroTik autorizados con estado operativo y TOFU SSL.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status_filter": {"type": "string"},
                "role_filter": {"type": "string"},
            },
            "required": [],
        },
    },
    {
        "name": "rosgrid_get_router_health",
        "description": "Consulta CPU%, RAM, uptime, temperatura y voltaje del router.",
        "inputSchema": {
            "type": "object",
            "properties": {"router_id": {"type": "string", "format": "uuid"}},
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_check_sfp_optical_ddm",
        "description": "Diagnóstico óptico DDM SFP/QSFP (autodescubre hasta 16 puertos si se omite interface_name).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "interface_name": {"type": "string"},
            },
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_inspect_routing_bgp_ospf",
        "description": "Inspecciona sesiones BGP v7 y adyacencias OSPF activas.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "protocol": {"type": "string", "enum": ["bgp", "ospf", "all"], "default": "all"},
            },
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_run_live_diagnostic",
        "description": "Ejecuta ping o traceroute acotado (VRF, src_address, interface, MTU/DF, max_hops) con resumen RTT/loss.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "tool": {"type": "string", "enum": ["ping", "traceroute"]},
                "target": {"type": "string"},
                "count": {"type": "integer", "minimum": 1, "maximum": 5, "default": 4},
                "vrf": {"type": "string"},
                "src_address": {"type": "string"},
                "interface": {"type": "string"},
                "size": {"type": "integer", "minimum": 28, "maximum": 1500},
                "do_not_fragment": {"type": "boolean"},
                "max_hops": {"type": "integer", "minimum": 1, "maximum": 30},
                "ip_version": {"type": "string", "enum": ["ipv4", "ipv6"]},
            },
            "required": ["router_id", "tool", "target"],
        },
    },
    {
        "name": "rosgrid_compare_config_diff",
        "description": "Ejecuta diff unificado (.rsc) entre un respaldo base y otro respaldo o LIVE.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "base_backup_id": {"type": "string", "format": "uuid"},
                "target_backup_id": {"type": "string"},
            },
            "required": ["router_id", "base_backup_id"],
        },
    },
    {
        "name": "rosgrid_reconnect_pppoe_client",
        "description": "Propone Maker-Checker (AWAITING_APPROVAL / Safe Mode 60s) para reconectar una sesión PPPoE.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "pppoe_username": {"type": "string"},
                "reason": {"type": "string"},
            },
            "required": ["router_id", "pppoe_username", "reason"],
        },
    },
    {
        "name": "rosgrid_propose_network_change",
        "description": "Propone mutación controlada bajo Maker-Checker (AWAITING_APPROVAL / Safe Mode 60s).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "category": {"type": "string"},
                "ros_path": {"type": "string"},
                "http_method": {"type": "string", "enum": ["POST", "PATCH", "PUT", "DELETE"]},
                "payload": {"type": "object"},
                "justification": {"type": "string"},
            },
            "required": ["router_id", "category", "ros_path", "http_method", "payload", "justification"],
        },
    },
    {
        "name": "rosgrid_run_360_diagnostics",
        "description": "Diagnóstico 360° (ping multi-MTU 64/512/1472B DF, /log desconexiones y Torch dinámico).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "target_ip": {"type": "string"},
                "device_serial": {"type": "string"},
                "interface": {"type": "string"},
            },
            "required": ["router_id", "target_ip"],
        },
    },
    {
        "name": "rosgrid_isolate_subscriber",
        "description": "Propone Maker-Checker (AWAITING_APPROVAL) para aislar un abonado (AISLADOS_TECNICO + 64k/64k).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "subscriber_device_id": {"type": "string", "format": "uuid"},
                "reason": {"type": "string"},
                "idempotency_key": {"type": "string", "format": "uuid"},
            },
            "required": ["subscriber_device_id"],
        },
    },
    {
        "name": "rosgrid_restore_subscriber",
        "description": "Propone Maker-Checker (AWAITING_APPROVAL) para restaurar un abonado aislado.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "subscriber_device_id": {"type": "string", "format": "uuid"},
                "idempotency_key": {"type": "string", "format": "uuid"},
            },
            "required": ["subscriber_device_id"],
        },
    },
    {
        "name": "rosgrid_change_rate_limit",
        "description": "Propone Maker-Checker (AWAITING_APPROVAL) para cambiar el perfil QoS del abonado.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "subscriber_device_id": {"type": "string", "format": "uuid"},
                "bandwidth_profile_id": {"type": "string", "format": "uuid"},
                "idempotency_key": {"type": "string", "format": "uuid"},
            },
            "required": ["subscriber_device_id", "bandwidth_profile_id"],
        },
    },
    {
        "name": "rosgrid_query_bgp_looking_glass",
        "description": "Consulta rutas BGP v7 o prefijos anunciados a un peer.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "query_type": {"type": "string", "enum": ["route", "advertised"], "default": "route"},
                "prefix": {"type": "string"},
                "peer_session": {"type": "string"},
                "refresh": {"type": "boolean", "default": False},
            },
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_check_config_drift",
        "description": "Audita desviación de configuración (Config Drift) contra la Golden Baseline.",
        "inputSchema": {
            "type": "object",
            "properties": {"router_id": {"type": "string", "format": "uuid"}},
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_run_cis_audit",
        "description": "Ejecuta auditoría CIS Benchmark RouterOS v7 (36 directivas con evidence[] y score 0-100).",
        "inputSchema": {
            "type": "object",
            "properties": {"router_id": {"type": "string", "format": "uuid"}},
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_detect_mass_outage",
        "description": "Correlaciona cortes masivos de fibra óptica agrupando ONUs offline por PON/caja NAP.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "threshold_onus": {"type": "integer", "minimum": 1, "default": 3},
                "tenant_id": {"type": "string", "format": "uuid"},
            },
            "required": [],
        },
    },
    {
        "name": "rosgrid_get_l2_topology",
        "description": "Obtiene grafo de topología física L2 (MNDP/LLDP y PoE-Out).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "refresh": {"type": "boolean", "default": False},
            },
            "required": [],
        },
    },
    {
        "name": "rosgrid_check_fleet_cves",
        "description": "Evalúa CVEs conocidos de RouterOS v7 en un router o en toda la flota.",
        "inputSchema": {
            "type": "object",
            "properties": {"router_id": {"type": "string", "format": "uuid"}},
            "required": [],
        },
    },
    {
        "name": "rosgrid_get_recent_syslog",
        "description": "Obtiene Syslog del RingBuffer KeyDB filtrable y opción de /rest/log local.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 50},
                "severity_min": {"type": "string", "enum": ["debug", "info", "notice", "warning", "error", "critical"]},
                "topic_contains": {"type": "string"},
                "search_text": {"type": "string"},
                "since_minutes": {"type": "integer", "minimum": 1, "maximum": 10080},
                "include_router_local_log": {"type": "boolean", "default": False},
            },
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_execute_poe_aware_upgrade",
        "description": "Propone Maker-Checker (AWAITING_APPROVAL) para upgrade masivo PoE-aware (DAG inverso + Safety Stop).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_ids": {"type": "array", "items": {"type": "string", "format": "uuid"}},
                "channel": {
                    "type": "string",
                    "enum": ["stable", "long-term", "testing", "development"],
                    "default": "stable",
                },
                "target_version": {"type": "string"},
                "auto_upgrade_firmware": {"type": "boolean", "default": True},
                "poe_aware": {"type": "boolean", "default": True},
                "safety_stop_threshold_percent": {"type": "number", "minimum": 0.1, "maximum": 100.0, "default": 1.0},
                "safety_stop_threshold_pct": {"type": "number", "minimum": 0.1, "maximum": 100.0},
                "justification": {"type": "string"},
            },
            "required": ["router_ids"],
        },
    },
    {
        "name": "rosgrid_search_mikrotik_docs",
        "description": "Busca en el índice oficial MikroTik v7 (manual.mikrotik.com/llms.txt).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "category": {"type": "string"},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5},
            },
            "required": ["query"],
        },
    },
    {
        "name": "rosgrid_get_mikrotik_doc_topic",
        "description": "Recupera el Markdown oficial de un tópico de manual.mikrotik.com/docs/ (anti-SSRF).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "doc_path_or_url": {"type": "string"},
                "max_characters": {"type": "integer", "minimum": 256, "maximum": 32000, "default": 8000},
            },
            "required": ["doc_path_or_url"],
        },
    },
    {
        "name": "rosgrid_get_platform_diagnostics",
        "description": "Resumen sanitizado [REDACTED] de salud interna RoSGrid aislado por tenant.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "max_events": {"type": "integer", "minimum": 1, "maximum": 50, "default": 25},
                "min_level": {"type": "string", "enum": ["WARNING", "ERROR", "CRITICAL"], "default": "WARNING"},
            },
        },
    },
    {
        "name": "rosgrid_search_subscribers",
        "description": "Busca abonados por PPPoE, IPv4, serial, MAC, PON o caja NAP resolviendo UUIDs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "router_id": {"type": "string", "format": "uuid"},
                "status": {"type": "string", "enum": ["ACTIVE", "PENDING_INSTALL", "SUSPENDED", "TERMINATED"]},
                "reachability_status": {"type": "string", "enum": ["ONLINE", "OFFLINE", "UNKNOWN"]},
                "optical_box": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
            },
            "required": [],
        },
    },
    {
        "name": "rosgrid_list_bandwidth_profiles",
        "description": "Lista perfiles de ancho de banda del tenant (bandwidth_profile_id, tasas, burst, prioridad).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
            },
            "required": [],
        },
    },
    {
        "name": "rosgrid_list_router_backups",
        "description": "Lista respaldos .rsc válidos de un router para alimentar rosgrid_compare_config_diff.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
            },
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_get_operational_context",
        "description": "Consolida aprobaciones Maker-Checker, ventanas de mantenimiento (24h) y AuditLog WORM sanitizado.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "approval_request_id": {"type": "string", "format": "uuid"},
                "status": {"type": "string"},
                "since_hours": {"type": "integer", "minimum": 1, "maximum": 168, "default": 24},
                "limit": {"type": "integer", "minimum": 1, "maximum": 30, "default": 15},
            },
            "required": [],
        },
    },
    {
        "name": "rosgrid_query_routeros_readonly",
        "description": "Consulta universal solo-lectura RouterOS v7 (.query/.proplist, denylist Zero-Trust, anti-OOM y [REDACTED]).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "ros_path": {"type": "string"},
                "filters": {"type": "object"},
                "proplist": {"type": "array", "items": {"type": "string"}},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
            },
            "required": ["router_id", "ros_path"],
        },
    },
    {
        "name": "rosgrid_inspect_interfaces_and_l1",
        "description": "Contadores L1/L2 (CRC/FCS, drops, MTU/L2MTU, velocidad, link-downs, flags) y monitor-traffic.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "interface_names": {"type": "array", "items": {"type": "string"}},
                "include_traffic_sample": {"type": "boolean", "default": True},
                "only_anomalies": {"type": "boolean", "default": False},
            },
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_detect_traffic_anomalies",
        "description": "Detecta tráfico anómalo/DDoS (PPS/concurrencia) y saturación Conntrack (utilization_pct).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "threshold_pps": {"type": "integer", "minimum": 100, "maximum": 1000000, "default": 1000},
                "threshold_conns": {"type": "integer", "minimum": 50, "maximum": 100000, "default": 500},
            },
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_inspect_isp_services",
        "description": "Inspecciona subsistemas ISP por scope con feature-flag dinámico y degradación CHR.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "scope": {
                    "type": "string",
                    "enum": [
                        "ppp_bras",
                        "ipam_pools",
                        "qos_queues",
                        "sla_history",
                        "switching_rogue_dhcp",
                        "sdwan_tunnels",
                        "wifi_rf",
                        "optical_boxes",
                    ],
                },
                "router_id": {"type": "string", "format": "uuid"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
            },
            "required": ["scope"],
        },
    },
    {
        "name": "rosgrid_profile_router_performance",
        "description": "Perfila CPU por núcleo (>=90%), FastPath/FastTrack, L3HW y /tool/profile (guarda CPU>=95%).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "include_profile": {"type": "boolean", "default": True},
                "duration_seconds": {"type": "integer", "minimum": 1, "maximum": 3, "default": 2},
                "force_on_high_cpu": {"type": "boolean", "default": False},
            },
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_inspect_routing_deep",
        "description": "Inspección profunda: BFD, BGP sanitizado, filtros v7, rutas inactivas v4/v6, MPLS/LDP/VPLS, RADIUS y DNS.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "dns_test_domain": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
            },
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_router_triage_snapshot",
        "description": "Snapshot NOC 1-llamada: hardware/CPU, anomalías L1, BGP/OSPF/BFD, Conntrack, colas, syslog y ops.",
        "inputSchema": {
            "type": "object",
            "properties": {"router_id": {"type": "string", "format": "uuid"}},
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_trace_subscriber_path",
        "description": "Traza abonado: IPAM -> NAP/PON -> PPPoE/DHCP/ARP -> AISLADOS_TECNICO -> QoS -> BRAS -> syslog.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "subscriber_device_id": {"type": "string", "format": "uuid"},
                "pppoe_username": {"type": "string"},
                "target_ip": {"type": "string"},
            },
            "required": [],
        },
    },
    {
        "name": "rosgrid_query_historical_metrics",
        "description": "Histórico híbrido (15m..7d): SlaProbeMetric PG, estado KeyDB y Prometheus opcional anti-SSRF.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "window": {"type": "string", "enum": ["15m", "1h", "6h", "24h", "7d"], "default": "1h"},
                "metric": {
                    "type": "string",
                    "enum": [
                        "all",
                        "sla",
                        "cpu",
                        "memory",
                        "temperature",
                        "voltage",
                        "uptime",
                        "status",
                        "syslog_critical",
                    ],
                    "default": "all",
                },
            },
            "required": [],
        },
    },
]
