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
        "description": "Diagnóstico óptico DDM (tx/rx dBm, temperatura, voltaje, bias, longitud de onda y clasificación OPTIMAL/WARNING_LOW_LIGHT/CRITICAL_LOW_LIGHT/WARNING_HIGH_POWER/NO_SIGNAL_OR_UNSUPPORTED). Si se omite interface_name, autodescubre puertos SFP/QSFP.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid", "description": "UUID del router MikroTik"},
                "interface_name": {
                    "type": "string",
                    "description": "Interfaz SFP opcional; si se omite evalúa hasta 16 puertos SFP/QSFP",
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
        "description": "Ejecuta ping o traceroute acotado desde MikroTik con soporte opcional de VRF, src_address, interface, tamaño MTU, DF-bit, max_hops e IPv4/IPv6, devolviendo resumen min/avg/max/jitter/loss.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid", "description": "UUID del router MikroTik"},
                "tool": {"type": "string", "enum": ["ping", "traceroute"], "description": "Herramienta diagnóstica"},
                "target": {"type": "string", "description": "IP o FQDN destino"},
                "count": {"type": "integer", "minimum": 1, "maximum": 5, "default": 4},
                "vrf": {"type": "string", "description": "Tabla de enrutamiento / VRF opcional"},
                "src_address": {"type": "string", "description": "IP origen opcional"},
                "interface": {"type": "string", "description": "Interfaz de salida opcional"},
                "size": {
                    "type": "integer",
                    "minimum": 28,
                    "maximum": 1500,
                    "description": "Tamaño del paquete ICMP (28..1500)",
                },
                "do_not_fragment": {"type": "boolean", "description": "Activa DF-bit para pruebas MTU"},
                "max_hops": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 30,
                    "description": "Máximo de saltos en traceroute",
                },
                "ip_version": {"type": "string", "enum": ["ipv4", "ipv6"], "description": "Familia IP opcional"},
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
        "description": "Obtiene eventos Syslog del RingBuffer KeyDB con filtros (severidad, tópico, texto, ventana) y opción de leer /rest/log local del router.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid", "description": "UUID del router"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 50},
                "severity_min": {"type": "string", "enum": ["debug", "info", "notice", "warning", "error", "critical"]},
                "topic_contains": {"type": "string", "description": "Filtro por subcadena en tópicos"},
                "search_text": {"type": "string", "description": "Filtro de texto libre en mensaje"},
                "since_minutes": {"type": "integer", "minimum": 1, "maximum": 10080},
                "include_router_local_log": {
                    "type": "boolean",
                    "default": False,
                    "description": "Incluye /rest/log local",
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
    {
        "name": "rosgrid_search_subscribers",
        "description": "Busca abonados del tenant por usuario PPPoE, IPv4, serial ONU, MAC, puerto PON o caja NAP devolviendo subscriber_device_id, router_id y perfil QoS.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Texto a buscar (PPPoE, IP, serial, MAC, PON, NAP)"},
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
        "description": "Lista los perfiles de ancho de banda del tenant (bandwidth_profile_id, tasas down/up, burst y prioridad) para operar cambios QoS.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Filtro opcional por nombre del perfil"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
            },
            "required": [],
        },
    },
    {
        "name": "rosgrid_list_router_backups",
        "description": "Lista los respaldos .rsc válidos más recientes de un router (backup_id, fecha, versión y tamaño) para alimentar rosgrid_compare_config_diff.",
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
        "description": "Consolida solicitudes Maker-Checker, ventanas de mantenimiento activas/próximas (24h) y últimos eventos AuditLog WORM sanitizados.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "approval_request_id": {"type": "string", "format": "uuid"},
                "status": {
                    "type": "string",
                    "description": "Estado opcional de ApprovalRequest (PENDING, REJECTED, etc.)",
                },
                "since_hours": {"type": "integer", "minimum": 1, "maximum": 168, "default": 24},
                "limit": {"type": "integer", "minimum": 1, "maximum": 30, "default": 15},
            },
            "required": [],
        },
    },
    {
        "name": "rosgrid_query_routeros_readonly",
        "description": "Consulta universal solo-lectura RouterOS v7 con .query/.proplist, denylist Zero-Trust, guardia anti-OOM y redacción [REDACTED] de secretos.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "ros_path": {
                    "type": "string",
                    "description": "Ruta RouterOS v7 (ej. ip/firewall/nat, queue/simple, routing/bgp/connection)",
                },
                "filters": {"type": "object", "description": "Filtros exactos {atributo: valor} compilados en .query"},
                "proplist": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Columnas a proyectar en .proplist",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
            },
            "required": ["router_id", "ros_path"],
        },
    },
    {
        "name": "rosgrid_inspect_interfaces_and_l1",
        "description": "Inspecciona salud física L1/L2 (CRC/FCS, drops, MTU/L2MTU, velocidad, link-downs, flags automáticas y muestreo monitor-traffic).",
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
        "description": "Analiza conexiones activas para detectar DDoS/abuso (PPS y concurrencia) y evalúa saturación de /ip/firewall/connection/tracking.",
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
        "description": "Inspección unificada de subsistemas ISP por scope (ppp_bras, ipam_pools, qos_queues, sla_history, switching_rogue_dhcp, sdwan_tunnels, wifi_rf, optical_boxes).",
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
        "description": "Perfilado Tier-3 de rendimiento: CPU por núcleo, detección single-core >=90%, FastPath/FastTrack, L3HW Offloading y /tool/profile con guarda CPU>=95%.",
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
        "description": "Inspección profunda de BFD, BGP connections (sanitizado), routing filters, rutas IPv4/IPv6 inactivas, MPLS/LDP/VPLS, RADIUS y prueba DNS.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
                "dns_test_domain": {
                    "type": "string",
                    "description": "Dominio RFC opcional para probar /tool/dns-lookup",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
            },
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_router_triage_snapshot",
        "description": "Snapshot NOC compuesto en 1 llamada: hardware/CPU por núcleo, anomalías L1, BGP/OSPF/BFD degradados, Conntrack, top 5 colas con drops, syslog crítico y contexto operativo.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "router_id": {"type": "string", "format": "uuid"},
            },
            "required": ["router_id"],
        },
    },
    {
        "name": "rosgrid_trace_subscriber_path",
        "description": "Traza extremo a extremo un abonado: IPAM -> caja NAP/PON (aislado vs posible corte) -> sesión PPPoE/DHCP+ARP -> AISLADOS_TECNICO -> cola QoS -> salud BRAS -> syslog.",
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
        "description": "Consulta histórico híbrido (15m/1h/6h/24h/7d): SlaProbeMetric en PostgreSQL, estado KeyDB y series Prometheus/VictoriaMetrics opcionales con allowlist rosgrid_* anti-SSRF.",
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
