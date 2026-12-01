# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Catálogo de 12 Prompts MCP (SOP-1 a SOP-12) para diagnóstico NOC autónomo."""

from typing import Any

from src.core.audit import sanitize_log_string


def _arg_spec(name: str, description: str, required: bool = False) -> dict[str, Any]:
    return {"name": name, "description": description, "required": required}


MCP_PROMPTS_CATALOG: list[dict[str, Any]] = [
    {
        "name": "sop_subscriber_degradation_triage",
        "description": "SOP-1: Diagnóstico extremo a extremo de lentitud, pérdida de paquetes o cortes en un abonado.",
        "arguments": [
            _arg_spec("subscriber_query", "Usuario PPPoE, IP, serial ONU o MAC del abonado", required=True),
        ],
    },
    {
        "name": "sop_mass_fiber_outage_correlation",
        "description": "SOP-2: Correlación de cortes masivos PON/NAP y evaluación de radio de impacto.",
        "arguments": [
            _arg_spec("threshold_onus", "Mínimo de ONUs offline para clasificar corte (default 3)"),
        ],
    },
    {
        "name": "sop_wan_routing_bgp_ospf_instability",
        "description": "SOP-3: Triaje de inestabilidad WAN, flapping BGP/OSPF/BFD y pérdida de prefijos.",
        "arguments": [
            _arg_spec("router_id", "UUID del router de borde o core", required=True),
            _arg_spec("prefix", "Prefijo CIDR afectado (opcional)"),
        ],
    },
    {
        "name": "sop_security_audit_and_config_drift",
        "description": "SOP-4: Auditoría CIS Benchmark (36 directivas), Config Drift y comparación .rsc histórica.",
        "arguments": [
            _arg_spec("router_id", "UUID del router a auditar", required=True),
        ],
    },
    {
        "name": "sop_governed_remediation_maker_checker",
        "description": "SOP-5: Flujo gobernado de propuesta de cambio Maker-Checker (AWAITING_APPROVAL + Safe Mode 60s).",
        "arguments": [
            _arg_spec("router_id", "UUID del router objetivo", required=True),
            _arg_spec("change_goal", "Descripción técnica del cambio a proponer", required=True),
        ],
    },
    {
        "name": "sop_topology_l2_and_poe_upgrade",
        "description": "SOP-6: Inspección de topología L2 MNDP/LLDP/PoE y planificación de actualización PoE-aware.",
        "arguments": [
            _arg_spec("router_id", "UUID del router o switch central (opcional)"),
        ],
    },
    {
        "name": "sop_cve_and_syslog_incident_response",
        "description": "SOP-7: Evaluación de vulnerabilidades CVE de flota y correlación forense con Syslog/AuditLog.",
        "arguments": [
            _arg_spec("router_id", "UUID del router (opcional; si se omite evalúa toda la flota)"),
        ],
    },
    {
        "name": "sop_mikrotik_docs_grounding",
        "description": "SOP-8: Grounding oficial contra manual.mikrotik.com/llms.txt para validar sintaxis RouterOS v7.",
        "arguments": [
            _arg_spec("topic_query", "Tema técnico RouterOS v7 a verificar", required=True),
        ],
    },
    {
        "name": "sop_cpu_saturation_triage",
        "description": "SOP-9: Triaje de saturación de CPU/single-core, FastTrack/L3HW y perfilado seguro /tool/profile.",
        "arguments": [
            _arg_spec("router_id", "UUID del router con CPU elevada", required=True),
        ],
    },
    {
        "name": "sop_cgnat_conntrack_exhaustion",
        "description": "SOP-10: Diagnóstico de agotamiento de tabla Conntrack, CGNAT, ataques DDoS y pools IPAM.",
        "arguments": [
            _arg_spec("router_id", "UUID del router CGNAT/BRAS", required=True),
        ],
    },
    {
        "name": "sop_radius_pppoe_storm",
        "description": "SOP-11: Diagnóstico de tormentas de reconexión PPPoE, timeouts RADIUS y colas QoS en BRAS.",
        "arguments": [
            _arg_spec("router_id", "UUID del router BRAS", required=True),
        ],
    },
    {
        "name": "sop_mpls_vpls_transport_check",
        "description": "SOP-12: Verificación profunda de transporte MPLS/LDP/VPLS, BFD, MTU L1 y rutas inactivas.",
        "arguments": [
            _arg_spec("router_id", "UUID del router PE/P MPLS", required=True),
        ],
    },
]

_PROMPT_TEMPLATES: dict[str, str] = {
    "sop_subscriber_degradation_triage": (
        "Ejecuta SOP-1 para el abonado '{subscriber_query}' sin adivinar UUIDs:\n"
        "1. Llama a `rosgrid_search_subscribers(query='{subscriber_query}')`.\n"
        "2. Ejecuta `rosgrid_trace_subscriber_path` para correlacionar NAP/PON, sesión BRAS, aislamiento y QoS.\n"
        "3. Si es aislado, corre `rosgrid_run_360_diagnostics` y `rosgrid_check_sfp_optical_ddm`.\n"
        "4. Si requieres mitigación, usa exclusivamente tools Maker-Checker (AWAITING_APPROVAL)."
    ),
    "sop_mass_fiber_outage_correlation": (
        "Ejecuta SOP-2 de correlación de cortes masivos (umbral={threshold_onus}):\n"
        "1. Llama a `rosgrid_detect_mass_outage(threshold_onus={threshold_onus})`.\n"
        "2. Cruza cajas afectadas con `rosgrid_inspect_isp_services(scope='optical_boxes')`.\n"
        "3. Verifica mantenimiento activo vía `rosgrid_get_operational_context` y salud SFP del OLT/agregador."
    ),
    "sop_wan_routing_bgp_ospf_instability": (
        "Ejecuta SOP-3 sobre router '{router_id}' (prefijo='{prefix}'):\n"
        "1. Ejecuta `rosgrid_router_triage_snapshot(router_id='{router_id}')`.\n"
        "2. Llama a `rosgrid_inspect_routing_deep(router_id='{router_id}')` para BFD, filtros y rutas inactivas.\n"
        "3. Consulta `rosgrid_query_bgp_looking_glass` y `rosgrid_list_router_backups` + `rosgrid_compare_config_diff`."
    ),
    "sop_security_audit_and_config_drift": (
        "Ejecuta SOP-4 de seguridad y deriva sobre router '{router_id}':\n"
        "1. Llama a `rosgrid_run_cis_audit(router_id='{router_id}')` (36 directivas).\n"
        "2. Verifica `rosgrid_check_config_drift(router_id='{router_id}')` y `rosgrid_list_router_backups`.\n"
        "3. Correlaciona cambios recientes en `rosgrid_get_operational_context(router_id='{router_id}')`."
    ),
    "sop_governed_remediation_maker_checker": (
        "Ejecuta SOP-5 para proponer el cambio '{change_goal}' en router '{router_id}':\n"
        "1. Valida sintaxis v7 con `rosgrid_search_mikrotik_docs` y `rosgrid_get_mikrotik_doc_topic`.\n"
        "2. Inspecciona estado actual con `rosgrid_query_routeros_readonly`.\n"
        "3. Registra la propuesta vía `rosgrid_propose_network_change` (AWAITING_APPROVAL + Safe Mode 60s)."
    ),
    "sop_topology_l2_and_poe_upgrade": (
        "Ejecuta SOP-6 de topología L2 y upgrades PoE-aware (router='{router_id}'):\n"
        "1. Consulta `rosgrid_get_l2_topology` y `rosgrid_inspect_interfaces_and_l1`.\n"
        "2. Valida CVEs y respaldos previos con `rosgrid_check_fleet_cves` y `rosgrid_list_router_backups`.\n"
        "3. Si corresponde upgrade, usa `rosgrid_execute_poe_aware_upgrade` (Maker-Checker)."
    ),
    "sop_cve_and_syslog_incident_response": (
        "Ejecuta SOP-7 de respuesta a incidentes CVE y Syslog (router='{router_id}'):\n"
        "1. Ejecuta `rosgrid_check_fleet_cves` y `rosgrid_get_recent_syslog(include_router_local_log=true)`.\n"
        "2. Correlaciona eventos en `rosgrid_get_operational_context` y `rosgrid_get_platform_diagnostics`."
    ),
    "sop_mikrotik_docs_grounding": (
        "Ejecuta SOP-8 de grounding oficial RouterOS v7 sobre '{topic_query}':\n"
        "1. Busca con `rosgrid_search_mikrotik_docs(query='{topic_query}')`.\n"
        "2. Recupera el documento exacto con `rosgrid_get_mikrotik_doc_topic` antes de emitir sintaxis CLI/REST."
    ),
    "sop_cpu_saturation_triage": (
        "Ejecuta SOP-9 de saturación de CPU sobre router '{router_id}':\n"
        "1. Llama a `rosgrid_profile_router_performance(router_id='{router_id}')` (respetando guarda CPU>=95%).\n"
        "2. Revisa FastTrack/L3HW, desbalance single-core y `rosgrid_detect_traffic_anomalies`.\n"
        "3. Correlaciona tendencia con `rosgrid_query_historical_metrics(router_id='{router_id}', window='6h', metric='cpu')`."
    ),
    "sop_cgnat_conntrack_exhaustion": (
        "Ejecuta SOP-10 de agotamiento Conntrack/CGNAT en router '{router_id}':\n"
        "1. Ejecuta `rosgrid_detect_traffic_anomalies(router_id='{router_id}')` revisando porcentaje de Conntrack.\n"
        "2. Inspecciona pools con `rosgrid_inspect_isp_services(router_id='{router_id}', scope='ipam_pools')`.\n"
        "3. Revisa reglas NAT con `rosgrid_query_routeros_readonly(router_id='{router_id}', ros_path='ip/firewall/nat')`."
    ),
    "sop_radius_pppoe_storm": (
        "Ejecuta SOP-11 de tormenta PPPoE y salud RADIUS en BRAS '{router_id}':\n"
        "1. Ejecuta `rosgrid_inspect_isp_services(router_id='{router_id}', scope='ppp_bras')` y `scope='qos_queues'`.\n"
        "2. Inspecciona timeouts/bad-replies en `rosgrid_inspect_routing_deep(router_id='{router_id}')`.\n"
        "3. Filtra logs de desconexión en `rosgrid_get_recent_syslog(router_id='{router_id}', topic_contains='ppp', include_router_local_log=true)`."
    ),
    "sop_mpls_vpls_transport_check": (
        "Ejecuta SOP-12 de transporte MPLS/LDP/VPLS en router '{router_id}':\n"
        "1. Llama a `rosgrid_inspect_routing_deep(router_id='{router_id}')` (LDP, VPLS, BFD y rutas inactivas).\n"
        "2. Verifica MTU/L2MTU y errores CRC con `rosgrid_inspect_interfaces_and_l1(router_id='{router_id}')`.\n"
        "3. Comprueba reachability con `rosgrid_run_live_diagnostic(router_id='{router_id}', tool='ping', size=1472, do_not_fragment=true)`."
    ),
}


def list_mcp_prompts() -> list[dict[str, Any]]:
    """Retorna el catálogo canónico de los 12 Prompts MCP."""
    return MCP_PROMPTS_CATALOG


def get_mcp_prompt(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Renderiza un Prompt MCP específico sanitizando cualquier argumento proporcionado."""
    template = _PROMPT_TEMPLATES.get(name)
    if template is None:
        return None
    meta = next((p for p in MCP_PROMPTS_CATALOG if p["name"] == name), None)
    raw_args = arguments if isinstance(arguments, dict) else {}
    safe_ctx: dict[str, str] = {
        "subscriber_query": str(sanitize_log_string(str(raw_args.get("subscriber_query") or "<abonado>"), 128)),
        "threshold_onus": str(sanitize_log_string(str(raw_args.get("threshold_onus") or "3"), 16)),
        "router_id": str(sanitize_log_string(str(raw_args.get("router_id") or "<router_id>"), 64)),
        "prefix": str(sanitize_log_string(str(raw_args.get("prefix") or "0.0.0.0/0"), 64)),
        "change_goal": str(sanitize_log_string(str(raw_args.get("change_goal") or "<objetivo>"), 256)),
        "topic_query": str(sanitize_log_string(str(raw_args.get("topic_query") or "rest api"), 128)),
    }
    rendered = template.format(**safe_ctx)
    return {
        "description": meta["description"] if meta else name,
        "messages": [
            {
                "role": "user",
                "content": {"type": "text", "text": rendered},
            }
        ],
    }
