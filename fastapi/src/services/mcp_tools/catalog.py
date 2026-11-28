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
        "description": "Lista los routers MikroTik autorizados para el Tenant/Cuenta con su ID, nombre, identidad RouterOS, modelo, versión v7, estado en KeyDB y estado TOFU SSL.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status_filter": {
                    "type": "string",
                    "description": "Filtro opcional de estado (ej. ONLINE, OFFLINE, DEGRADED_HIGH_LOAD)",
                },
                "role_filter": {
                    "type": "string",
                    "description": "Filtro opcional por rol o etiqueta del router",
                },
            },
            "required": [],
        },
    },
    {
        "name": "rosgrid_get_router_health",
        "description": "Consulta el estado efímero en KeyDB y /rest/system/resource + /rest/system/health, devolviendo CPU%, RAM%, Disco, Uptime, Temperatura (°C) y Voltaje (V).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID del router MikroTik a consultar",
                },
            },
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_check_sfp_optical_ddm",
        "description": "Consulta el diagnóstico óptico DDM (tx-power, rx-power en dBm, temperatura láser y clasificación OPTIMAL, WARNING, CRITICAL_LOW_LIGHT).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID del router MikroTik",
                },
                "interface_name": {
                    "type": "string",
                    "description": "Nombre de la interfaz SFP (ej. sfp-sfpplus1)",
                },
            },
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_inspect_routing_bgp_ospf",
        "description": "Devuelve el resumen de sesiones BGP v7 (estado established, prefijos recibidos, uptime) y adyacencias OSPF activas.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID del router MikroTik",
                },
                "protocol": {
                    "type": "string",
                    "enum": ["bgp", "ospf", "all"],
                    "description": "Protocolo a inspeccionar (bgp, ospf o all)",
                    "default": "all",
                },
            },
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_run_live_diagnostic",
        "description": "Ejecuta ping o traceroute acotado desde el MikroTik y devuelve latencia min/avg/max y porcentaje de pérdida de paquetes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID del router MikroTik",
                },
                "tool": {
                    "type": "string",
                    "enum": ["ping", "traceroute"],
                    "description": "Herramienta diagnóstica a ejecutar",
                },
                "target": {
                    "type": "string",
                    "description": "Dirección IP de destino o FQDN",
                },
                "count": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 5,
                    "default": 4,
                    "description": "Número de paquetes de sondeo (1 a 5)",
                },
            },
            "required": ["router_id", "tool", "target"],
        },
    },
    {
        "name": "rosgrid_compare_config_diff",
        "description": "Ejecuta el motor Diff estilo Git (unified_diff) sobre los respaldos .rsc para que la IA identifique qué línea exacta cambió antes de un incidente.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID del router MikroTik",
                },
                "base_backup_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID del respaldo base a comparar",
                },
                "target_backup_id": {
                    "type": "string",
                    "description": "UUID del respaldo objetivo o 'LIVE' para comparar contra la configuración en vivo",
                },
            },
            "required": ["router_id", "base_backup_id"],
        },
    },
    {
        "name": "rosgrid_reconnect_pppoe_client",
        "description": "Verifica la sesión activa en /ppp/active y registra una solicitud gobernada Maker-Checker (AWAITING_APPROVAL / Safe Mode 60s) para su reconexión autorizada.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID del router MikroTik",
                },
                "pppoe_username": {
                    "type": "string",
                    "description": "Nombre de usuario PPPoE de la sesión activa a reiniciar",
                },
                "reason": {
                    "type": "string",
                    "description": "Motivo justificado del reinicio de sesión",
                },
            },
            "required": ["router_id", "pppoe_username", "reason"],
        },
    },
    {
        "name": "rosgrid_propose_network_change",
        "description": "Propone una mutación de red controlada bajo freno obligatorio Maker-Checker (HTTP 202). Inserta la solicitud en approval_requests para autorización humana con Safe Mode (60s).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID del router MikroTik",
                },
                "category": {
                    "type": "string",
                    "description": "Categoría crítica de la acción (ej. FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE, ROUTING_BGP_OSPF_DEFAULT_CHANGE)",
                },
                "ros_path": {
                    "type": "string",
                    "description": "Ruta REST de RouterOS (ej. /ip/firewall/filter)",
                },
                "http_method": {
                    "type": "string",
                    "enum": ["POST", "PATCH", "DELETE", "PUT"],
                    "description": "Método HTTP para la mutación",
                },
                "payload": {
                    "type": "object",
                    "description": "Payload de configuración de RouterOS v7",
                },
                "justification": {
                    "type": "string",
                    "description": "Justificación técnica requerida para la aprobación humana",
                },
            },
            "required": ["router_id", "category", "ros_path", "http_method", "payload", "justification"],
        },
    },
    {
        "name": "rosgrid_run_360_diagnostics",
        "description": "Ejecuta suite de diagnóstico 360° en MikroTik v7: ping multi-MTU (64B, 512B, 1472B con DF-bit), análisis de /log de desconexiones y muestreo Torch de flujos activos.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID del router MikroTik",
                },
                "target_ip": {
                    "type": "string",
                    "description": "Dirección IP del abonado o dispositivo de destino",
                },
                "device_serial": {
                    "type": "string",
                    "description": "Serial de la ONU o equipo de cliente (opcional)",
                },
                "interface": {
                    "type": "string",
                    "description": "Nombre de la interfaz para muestreo Torch (opcional, ej. ether1)",
                },
            },
            "required": ["router_id", "target_ip"],
        },
    },
    {
        "name": "rosgrid_isolate_subscriber",
        "description": "Propone bajo freno obligatorio Maker-Checker (AWAITING_APPROVAL / Safe Mode 60s) el aislamiento técnico de un servicio de red (lista AISLADOS_TECNICO y cola 64k/64k).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "subscriber_device_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID del dispositivo o servicio de abonado",
                },
                "reason": {
                    "type": "string",
                    "description": "Motivo o justificación del aislamiento técnico",
                },
                "idempotency_key": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID opcional de idempotencia",
                },
            },
            "required": ["subscriber_device_id"],
        },
    },
    {
        "name": "rosgrid_restore_subscriber",
        "description": "Propone bajo freno obligatorio Maker-Checker (AWAITING_APPROVAL / Safe Mode 60s) la restauración técnica de un servicio previamente aislado.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "subscriber_device_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID del dispositivo o servicio de abonado",
                },
                "idempotency_key": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID opcional de idempotencia",
                },
            },
            "required": ["subscriber_device_id"],
        },
    },
    {
        "name": "rosgrid_change_rate_limit",
        "description": "Propone bajo freno obligatorio Maker-Checker (AWAITING_APPROVAL / Safe Mode 60s) el cambio de perfil de ancho de banda y QoS del abonado.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "subscriber_device_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID del dispositivo o servicio de abonado",
                },
                "bandwidth_profile_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID del nuevo perfil de ancho de banda a aplicar",
                },
                "idempotency_key": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID opcional de idempotencia",
                },
            },
            "required": ["subscriber_device_id", "bandwidth_profile_id"],
        },
    },
    {
        "name": "rosgrid_query_bgp_looking_glass",
        "description": "Consulta la tabla de rutas BGP v7 o prefijos exportados a un peer en el MikroTik sin requerir acceso interactivo.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID del router MikroTik BGP",
                },
                "query_type": {
                    "type": "string",
                    "enum": ["route", "advertised"],
                    "description": "Tipo de consulta (route o advertised)",
                    "default": "route",
                },
                "prefix": {
                    "type": "string",
                    "description": "Prefijo o CIDR a consultar en la tabla de rutas (ej. 1.1.1.0/24)",
                },
                "peer_session": {
                    "type": "string",
                    "description": "Nombre o IP del peer BGP para consultar prefijos anunciados",
                },
                "refresh": {
                    "type": "boolean",
                    "description": "Evitar caché y consultar directamente en el router",
                    "default": False,
                },
            },
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_check_config_drift",
        "description": "Audita la desviación de configuración (Config Drift) comparando la configuración activa contra la Golden Baseline homologada.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID del router MikroTik a auditar",
                },
            },
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_run_cis_audit",
        "description": "Ejecuta auditoría de seguridad CIS Benchmark para RouterOS v7 evaluando las 36 directivas del catálogo (16 Base, 10 ISP y 10 Corporativas) en vivo con evidencia granular y calculando el Security Score (0-100).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID del router MikroTik a auditar",
                },
            },
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_detect_mass_outage",
        "description": "Motor de correlación para detectar cortes de fibra óptica y caídas masivas agrupando ONUs fuera de línea por puerto PON o caja óptica.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "threshold_onus": {
                    "type": "integer",
                    "minimum": 1,
                    "default": 3,
                    "description": "Mínimo de ONUs caídas en el mismo puerto/caja para considerar corte",
                },
                "tenant_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID opcional del tenant",
                },
            },
            "required": [],
        },
    },
    {
        "name": "rosgrid_get_l2_topology",
        "description": "Obtiene el grafo de topología física Layer 2 (nodos, interfaces, enlaces MNDP/LLDP y alimentación PoE activa) de la flota o centrado en un router.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID opcional de un router para filtrar adyacencias directas",
                },
                "refresh": {
                    "type": "boolean",
                    "default": False,
                    "description": "Forzar sondeo en vivo evadiendo la caché de 60s en KeyDB",
                },
            },
            "required": [],
        },
    },
    {
        "name": "rosgrid_check_fleet_cves",
        "description": "Evalúa vulnerabilidades de seguridad CVE conocidas de MikroTik RouterOS v7 en la flota o en un router individual basándose en su versión instalada.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID opcional de un router específico a evaluar. Si se omite, evalúa toda la flota",
                },
            },
            "required": [],
        },
    },
    {
        "name": "rosgrid_get_recent_syslog",
        "description": "Obtiene los últimos eventos Syslog (enlaces caídos, caídas BGP, fallos de login, etc.) almacenados en el RingBuffer efímero de KeyDB para un router.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "UUID del router a consultar",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 500,
                    "default": 50,
                    "description": "Cantidad máxima de eventos recientes a retornar",
                },
            },
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_execute_poe_aware_upgrade",
        "description": "Propone bajo freno obligatorio Maker-Checker (AWAITING_APPROVAL / Safe Mode 60s) la actualización masiva de RouterOS v7 con ordenamiento PoE-aware (DAG inverso: PD primero, PSE al final) y parada de emergencia de flota.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_ids": {
                    "type": "array",
                    "items": {"type": "string", "format": "uuid"},
                    "description": "Lista de UUIDs de los routers a actualizar",
                },
                "channel": {
                    "type": "string",
                    "enum": ["stable", "long-term", "testing", "development"],
                    "default": "stable",
                    "description": "Canal oficial de actualización de MikroTik RouterOS v7",
                },
                "target_version": {
                    "type": "string",
                    "description": "Versión específica objetivo (ej. '7.18.2'). Si se omite, instala la última del canal",
                },
                "auto_upgrade_firmware": {
                    "type": "boolean",
                    "default": True,
                    "description": "Si es True, actualiza automáticamente el firmware RouterBOOT tras reiniciar",
                },
                "poe_aware": {
                    "type": "boolean",
                    "default": True,
                    "description": "Si es True, procesa en etapas DAG evitando cortes de energía a equipos dependientes",
                },
                "safety_stop_threshold_percent": {
                    "type": "number",
                    "minimum": 0.1,
                    "maximum": 100.0,
                    "default": 1.0,
                    "description": "Porcentaje de fallos permitido antes de abortar la actualización del resto de la flota",
                },
                "safety_stop_threshold_pct": {
                    "type": "number",
                    "minimum": 0.1,
                    "maximum": 100.0,
                    "description": "Alias opcional para safety_stop_threshold_percent",
                },
                "justification": {
                    "type": "string",
                    "description": "Justificación técnica obligatoria para la solicitud de cambio Maker-Checker",
                },
            },
            "required": ["router_ids"],
        },
    },
    {
        "name": "rosgrid_search_mikrotik_docs",
        "description": "Busca en el índice oficial de documentación de MikroTik RouterOS v7 (https://manual.mikrotik.com/llms.txt) para validar sintaxis REST/CLI sin alucinaciones.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Término de búsqueda técnica (ej. 'routing bgp connection', 'rest api', 'firewall raw')",
                },
                "category": {
                    "type": "string",
                    "description": "Filtro opcional de categoría documental",
                },
                "max_results": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 10,
                    "default": 5,
                    "description": "Cantidad máxima de resultados (1 a 10)",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "rosgrid_get_mikrotik_doc_topic",
        "description": "Recupera el contenido Markdown oficial de un tema específico de la documentación de MikroTik RouterOS v7 con protección anti-SSRF.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "doc_path_or_url": {
                    "type": "string",
                    "description": "Ruta relativa o URL oficial en manual.mikrotik.com (ej. '/docs/cli-reference/rest-api.md')",
                },
                "max_characters": {
                    "type": "integer",
                    "minimum": 256,
                    "maximum": 32000,
                    "default": 8000,
                    "description": "Límite máximo de caracteres a retornar",
                },
            },
            "required": ["doc_path_or_url"],
        },
    },
    {
        "name": "rosgrid_get_platform_diagnostics",
        "description": "Obtiene un resumen estructurado y sanitizado [REDACTED] de la salud interna de la plataforma RoSGrid (KeyDB, workers, telemetría de errores UI del frontend, estado SIEM y alertas de backend) acotado estrictamente al tenant de la cuenta de servicio (Read-Only).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "max_events": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 50,
                    "default": 25,
                    "description": "Cantidad máxima de eventos recientes de error o alerta a retornar (1 a 50)",
                },
                "min_level": {
                    "type": "string",
                    "enum": ["WARNING", "ERROR", "CRITICAL"],
                    "default": "WARNING",
                    "description": "Nivel mínimo de severidad a incluir para las alertas del backend",
                },
            },
        },
    },
]
