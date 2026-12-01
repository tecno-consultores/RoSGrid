# Especificación 119 — Evolución del Servidor MCP de RoSGrid para Diagnóstico ISP Completo (`23 -> 36 Tools`, `12 Prompts`, `4 Resources`)

**Hito:** Hito 31 (`v1.4.0` — compatible con línea `v1.3.0`)  
**Ruta QA-11X:** `FULL_11X` (Tier `enterprise`)  
**Licencia:** GPL-3.0-only

---

## 1. Problema y Motivación

El servidor MCP inicial (`23` herramientas y únicamente `tools/list` + `tools/call`) cubría el triaje básico, pero bloqueaba a agentes IA NOC en incidentes ISP reales por cuatro brechas verificadas:

1. **Cadenas rotas de descubrimiento y falsos positivos:** faltaban herramientas para resolver `subscriber_device_id`, `bandwidth_profile_id`, `base_backup_id` y contexto operativo (`approvals`, `maintenance_windows`, `audit_logs`); `classify_optical_rx(None)` retornaba `"OPTIMAL"` en vez de `"NO_SIGNAL_OR_UNSUPPORTED"`; `rosgrid_check_sfp_optical_ddm` no autodescubría puertos SFP/QSFP; `rosgrid_run_live_diagnostic` no soportaba `vrf`, `src_address`, `interface`, `size`, `do_not_fragment`, `max_hops` ni `ip_version`; `run_endpoint_360_diagnostics` caía a `"ether1"` para Torch; y `rosgrid_get_recent_syslog` carecía de filtros y lectura opcional de `/rest/log`.
2. **Brecha de exposición de subsistemas internos:** FastAPI ya implementaba WebFig Layer 2 (`.query`/`.proplist`), detección de anomalías/DDoS, PPP/BRAS, IPAM/NAPs, Queues, Switching/Rogue DHCP, SLA Tracker, SD-WAN WireGuard y Wi-Fi CAPsMAN sin exposición MCP.
3. **Ausencia de diagnóstico Tier-3 ISP y snapshots compuestos:** faltaban perfilado CPU por núcleo + FastTrack/L3HW + `/tool/profile` con guarda anti-saturación (`>= 95%`), enrutamiento profundo (BFD, MPLS/LDP/VPLS, RADIUS, rutas inactivas, DNS), triage compuesto de 1 llamada (`rosgrid_router_triage_snapshot`), trazabilidad extremo a extremo de abonado (`rosgrid_trace_subscriber_path`) e histórico híbrido (`rosgrid_query_historical_metrics`).
4. **Protocolo MCP v1 y cuota única:** `initialize` no anunciaba `prompts` ni `resources`, y un rate-limit único de `30 req/min` restringía triajes multi-router.

---

## 2. Arquitectura Zero-Trust y Fronteras Topológicas

- **Invariante Topológica (`.agents/boundaries.json`):** Ningún módulo en `fastapi/src/services/mcp_tools/` importa desde `fastapi/src/api/`. Las dependencias de `api/v1/` (`get_router_and_client`, `_analyze_connections`, `_handle_get_l2_topology`) se inyectan como *callbacks* desde `fastapi/src/api/v1/mcp.py`.
- **Cero nuevas mutaciones:** Las 6 herramientas mutantes (`MCP_MUTATION_TOOLS`) conservan intacto el freno obligatorio **Maker-Checker (`AWAITING_APPROVAL`) + Safe Mode 60s**. Todas las 13 herramientas nuevas (`#24`–`#36`) son estrictamente de solo lectura.
- **Barreras de `rosgrid_query_routeros_readonly` (`#28`):**
  1. **Denylist estricta (`MCP_FORBIDDEN_ROS_PATHS`):** bloquea (`HTTP 403`) `user`, `certificate`, `file`, `snmp/community`, `container/envs`, `ip/ipsec/key`, `system/script`, `system/scheduler`, `system/license`, `system/reset-configuration`, `system/reboot`, `system/shutdown`, `system/backup`, `system/package`, `system/routerboard/settings`, `disk/format-drive`, `ip/ssh`, `ip/cloud`, `ip/service`, `tool/fetch`, `tool/sniffer`, `tool/e-mail`, `tool/user-manager`, `tool/sms`, `tool/bandwidth-test`, `tool/flood-ping`, `tool/traffic-generator`, `tool/mac-scan`, `tool/ping-speed`, `import`, `export`, `console` y verbos mutantes (`/add`, `/set`, `/remove`, `/reset-counters`, `/flush`, `/make-static`, etc.).
  2. **Sanitizador dedicado RouterOS v7 (`sanitize_ros_readonly_payload`) + refuerzo en `core/audit.py`:** redacta `[REDACTED]` en claves con guion o guion bajo (`password`, `passphrase`, `secret`, `private-key`, `preshared-key`, `pre-shared-key`, `tcp-md5-key`, `auth-key`, `encryption-key`, `wpa-pre-shared-key`, `wpa2-pre-shared-key`, `community`, `psk`, `token`, `api-key`).
  3. **Guardia anti-OOM (`HIGH_CARDINALITY_ROS_PATHS`):** fuerza `POST <path>/print` con `.query`/`.proplist` y tope duro `limit <= 100` en tablas masivas (`ip/route`, `ipv6/route`, `ip/firewall/connection`, `ppp/active`, `ip/arp`, `ipv6/neighbor`, `ip/dhcp-server/lease`, `interface/bridge/host`, `ip/firewall/address-list`).
- **Histórico híbrido anti-SSRF (`#36`):** combina `SlaProbeMetric` en PostgreSQL + estado KeyDB + consulta opcional a `ROSGRID_PROMETHEUS_QUERY_URL` validada con `is_safe_outbound_url_async` y **plantillas PromQL cerradas** sobre `rosgrid_*` acotadas obligatoriamente a `tenant_id` y `router_id`.
- **Rate Limit diferenciado en KeyDB:** `mcp:ratelimit:read:{tid}:{uid}` (`ROSGRID_MCP_READ_RATE_LIMIT_PER_MIN=60`) vs `mcp:ratelimit:mut:{tid}:{uid}` (`ROSGRID_MCP_MUTATION_RATE_LIMIT_PER_MIN=15`), preservando retrocompatibilidad con `ROSGRID_MCP_RATE_LIMIT_PER_MIN`.

---

## 3. Catálogo de Extensiones (`23 -> 36 Tools`, `12 Prompts`, `4 Resources`)

### 3.1 Fase 1 — Cierre de Cadenas Rotas (`#24`–`#27` + Fixes)
- **Fixes:** `classify_optical_rx` (`NO_SIGNAL_OR_UNSUPPORTED`, `CRITICAL_LOW_LIGHT < -27.0`, `WARNING_LOW_LIGHT < -22.0`, `WARNING_HIGH_POWER > -3.0`, `OPTIMAL`); autodescubrimiento SFP/QSFP (hasta 16 puertos); `rosgrid_run_live_diagnostic` con VRF/src-address/interface/size/DF/max_hops/ip_version + `summary`; `_resolve_torch_interface` dinámico en `diagnostics_360.py`; filtros + `/rest/log` local en `rosgrid_get_recent_syslog`.
- **`#24 rosgrid_search_subscribers`** (`isp_module_enabled`), **`#25 rosgrid_list_bandwidth_profiles`** (`isp_module_enabled`), **`#26 rosgrid_list_router_backups`**, **`#27 rosgrid_get_operational_context`**.

### 3.2 Fase 2 — Capacidades Backend y Read-Only Universal (`#28`–`#31`)
- **`#28 rosgrid_query_routeros_readonly`**, **`#29 rosgrid_inspect_interfaces_and_l1`**, **`#30 rosgrid_detect_traffic_anomalies`** (`ipfix_analytics_enabled` + Conntrack), **`#31 rosgrid_inspect_isp_services`** (8 scopes con feature-flag dinámico y respeto a invariantes negativos).

### 3.3 Fase 3 — Diagnóstico Tier-3 ISP y Snapshots Compuestos (`#32`–`#36`)
- **`#32 rosgrid_profile_router_performance`** (guarda CPU `>= 95%`), **`#33 rosgrid_inspect_routing_deep`** (`bgp_looking_glass_enabled`, BFD/MPLS/RADIUS/DNS), **`#34 rosgrid_router_triage_snapshot`**, **`#35 rosgrid_trace_subscriber_path`** (`isp_module_enabled`), **`#36 rosgrid_query_historical_metrics`**.

### 3.4 Fase 4 — Protocolo MCP v2 (`Prompts` y `Resources`)
- **`prompts/list` & `prompts/get` (12 SOP Playbooks):** `sop_subscriber_degradation_triage` (`SOP-1`) a `sop_mpls_vpls_transport_check` (`SOP-12`), con auditoría WORM.
- **`resources/list` & `resources/read` (4 URIs con RLS + `UserRouterPermission`):** `rosgrid://skill/noc-operator`, `rosgrid://tenant/inventory/summary`, `rosgrid://tenant/topology/l2`, `rosgrid://tenant/maintenance/active`.

---

## 4. Criterios de Verificación QA 11X

- Unitarias + adversariales: `test_spec119_mcp_isp_diagnostics.unit.py`, `test_mcp_endpoint.unit.py`, `test_hito23_mcp_tools.unit.py`, `test_m2_batch1_decoupling.unit.py` (`>= 95%` cobertura, `0` mocks ciegos de `write_audit_log`).
- Estático y Seguridad: `ruff`, `mypy --strict`, `radon cc` Grado A, `bandit -lll`, `verify_topological_health.py` (`0` violaciones `services -> api`).
- Contratos BDD Karate: `Scenario: 181` actualizado (`36 Tools`, `SOP-12`) + Escenarios `200`–`202` sincronizados en `fastapi/test/api_test.feature` y `docs/examples/fastapi/test/api_test.feature`.
