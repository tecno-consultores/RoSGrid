# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

# Especificación 118: Alertas Configurables de CPU, CIS Benchmark 36 Directivas, CVE CVSS v4.0 y Remediación Integral `v1.3.0` (Hito 30.46)

- **Estado:** `✅ EN EJECUCIÓN / CERRANDO OLA 3 (P2)`
- **Hito / Versión Objetivo:** `30.46` (`v1.3.0`)
- **Alcance:** Cierre arquitectónico, de seguridad, confiabilidad en mundo real y paridad documental de las Olas 0–3 de `v1.3.0` sobre migraciones Alembic `0001`–`0022`, catálogo de `27` claves en `TENANT_FEATURE_DEFAULTS`, `36` directivas CIS Benchmark, métricas CVSS v4.0, `9` métricas Prometheus en `/api/v1/metrics/fleet` y sincronización documental integral.
- **Referencias Cruzadas:** [Índice Maestro](./00_MASTER_INDEX_AND_11X_GOVERNANCE.md), [Spec 117](./117_COMPREHENSIVE_REPO_AUDIT_REMEDIATION_WAVE2_SECURITY_SAFEMODE_AND_QA.md), [`docs/06_REFERENCIA_COMPLETA_API_REST_Y_WEBSOCKETS.md`](../06_REFERENCIA_COMPLETA_API_REST_Y_WEBSOCKETS.md), [`docs/03_MANUAL_ADMIN_MULTITENANT_Y_SEGURIDAD.md`](../03_MANUAL_ADMIN_MULTITENANT_Y_SEGURIDAD.md) y [`SECURITY.md`](../../SECURITY.md).

---

## 1. Alertas Configurables de CPU, `TENANT_FEATURE_DEFAULTS` (27 Claves) y Métrica Prometheus #9

### 1.1 Esquema Relacional (`Alembic 0021_cpu_alert_thresholds.py`) y Contrato `TENANT_FEATURE_DEFAULTS`

- **Tablas Afectadas:** `tenants` (`fastapi/src/models/core.py`) y `routers` (`fastapi/src/models/inventory.py`).
- **27 Claves Exactas (`fastapi/src/schemas/tenants.py`):** Los `19` módulos licenciables booleanos + `mass_outage_threshold` + `default_locale` + `onboarding_completed` + `hq_latitude` + `hq_longitude` + los **3 parámetros de umbrales CPU**:
  1. `cpu_warning_threshold_pct` (`30..98`, default `75`, estrictamente `< cpu_critical_threshold_pct`).
  2. `cpu_critical_threshold_pct` (`31..99`, default `90`).
  3. `cpu_sustained_cycles` (default `4` ciclos sostenidos en `health_monitor_worker.py`).
- **Permisos Self-Service para `TENANT_ADMIN` (D7):** En `PATCH/PUT /api/v1/tenants/{tenant_id}/features` (`tenants.py`), `TENANT_ADMIN` puede actualizar únicamente los 3 umbrales CPU, `hq_latitude`, `hq_longitude`, `default_locale` y `onboarding_completed` (durante el onboarding inicial), mientras que los 19 módulos licenciables permanecen bajo control exclusivo de `SUPERADMIN_GLOBAL`.
- **Override por Router:** `CreateRouterRequest`, `UpdateRouterRequest` y `RouterResponse` (`schemas/inventory.py`) exponen `cpu_warning_threshold_pct` y `cpu_critical_threshold_pct` opcionales junto a `effective_cpu_warning_pct`, `effective_cpu_critical_pct` y `cpu_severity`.

### 1.2 Novena Métrica Prometheus (`/api/v1/metrics/fleet`)

`fastapi/src/api/v1/fleet_metrics.py` expone **9 métricas OpenMetrics** para todos los routers `PRODUCTION` pertenecientes a tenants `ACTIVE`:

1. `rosgrid_router_status`
2. `rosgrid_router_cpu_percent`
3. **`rosgrid_router_cpu_threshold_percent{tenant_id, router_id, identity, model, ros_version, level="warning|critical"}`** *(nueva métrica #9)*
4. `rosgrid_router_memory_usage_ratio`
5. `rosgrid_router_uptime_seconds`
6. `rosgrid_router_temperature_celsius`
7. `rosgrid_router_voltage_volts`
8. `rosgrid_router_active_cves_count`
9. `rosgrid_router_syslog_critical_events_total`

---

## 2. Expansión CIS Benchmark a 36 Directivas y Anti-Lockout D4

- **Catálogo (`cis_catalog.py` / `cis_evaluator.py`):** `36` directivas (`16` Base `CIS-1.x`/`CIS-2.x` + `10` `CIS-ISP-*` + `10` `CIS-CORP-*`; distribución por `profile_target`: `13 ALL`, `12 ISP`, `11 CORPORATE`).
- **Hardening Seguro en RouterOS v7 (`cis_hardening.py`, `cis_probes.py`, `compliance.py`):**
  - Excluye del auto-hardening silencioso `CIS-1.12` y `CIS-ISP-10`, así como `CIS-2.1` y `CIS-ISP-3` (BGP MD5) salvo que `CisHardenSecrets.bgp_md5_key` venga provisto explícitamente (eliminando el parche destructivo `{"tcp-md5-key": "yes"}`).
  - Prevalida `mgmt-vrf`, `bogons`, `WAN` e interfaz de gestión antes de `CIS-ISP-5`, `CIS-1.7`, `CIS-ISP-1` y `CIS-1.10`, devolviendo `REQUIERE_PRECONDICION` si faltan.
  - Marca `wifi_applicable=False` / `poe_applicable=False` ante HTTP `400` en routers sin radio o PoE, paraleliza sondas con `asyncio.Semaphore(4)` y re-ejecuta `run_cis_audit` real tras auto-harden.

---

## 3. Evaluación CVE Multi-Versión con CVSS v4.0

- **Esquemas (`fastapi/src/schemas/cve.py`) y Matcher (`cve_matcher.py`):**
  - Soporte completo para **CVSS v4.0**, v3.1, v3.0 y v2.0 mediante los campos `cvss_version` y `attack_vector` en `CveItem`.
  - Exposición separada de vulnerabilidades pendientes de puntuación oficial en `unanalyzed_cves` (`UnanalyzedCveItem` + `unanalyzed_cves_count`).
  - Manejo correcto de cotas inclusivas `versionEndIncluding` (`end_exc=False` $\rightarrow$ `fixed_in_version = f">{fixed_ver}"`), preservación de rangos CPE disjuntos y caché `_CACHED_CATALOG` con TTL de 5 minutos.

---

## 4. Contratos Consolidados de Remediación Integral (Olas 1–3)

```mermaid
flowchart LR
    P0["Ola 1 (20344cb)<br>Proxy/TLS/Syslog 5514, STIG Passive-Poll,<br>Step-Up 2FA, SafeMode 2F, FTP D5, UI P0"] --> P1["Ola 2 (fa9da93)<br>Alembic 0022 FORCE RLS, POLICY_MATRIX,<br>WS/Workers, Leaflet/Canvas Real, Sink E2E"]
    P1 --> P2["Ola 3 (Hito 30.46)<br>Scripts/BATS + ShellCheck, Spec 94 Parity,<br>CALM/Governance, Docs & Spec 118"]
```

1. **Seguridad de Red, Proxy y Syslog:**
   - Listener `/stub_status` aislado en `:8081` interno en Nginx, cero cabeceras duplicadas entre Nginx y `SecurityHeadersMiddleware`, HSTS condicional solo sobre HTTPS real, resolución `X-Forwarded-For` derecha-a-izquierda e inyección dinámica `VITE_API_BASE_URL` vía `envsubst` (D3).
   - Mapeo UDP Syslog parametrizado (`${ROSGRID_SYSLOG_BIND_IP:-0.0.0.0}:${ROSGRID_SYSLOG_PORT:-5514}:${ROSGRID_SYSLOG_PORT:-5514}/udp`), separación del hash `rg:{tid}:router:{rid}:syslog_stats` (TTL 86400s) y validación de IP origen salvo whitelist NAT por tenant.
2. **Sesiones STIG, Step-Up 2FA, IPAM e Idempotencia:**
   - Cabecera `X-RoSGrid-Passive-Poll: 1` (valida timeout STIG sin refrescar `last_activity_at`), excepción exclusiva `POST /api/v1/sessions/heartbeat` para `NOC_MONITOR` en `/noc-wallboard`, y parámetro `?reason=...` en `DELETE /api/v1/sessions/*`.
   - Cabecera `X-Auth-Error-Code: STEP_UP_2FA_INVALID` en `401` de Step-Up (`{ skipAuthRefresh: true }` en `httpClient.ts`) y TTL oficial `display_ttl_seconds` en `VaultRevealModal.vue`.
   - `GET /api/v1/ipam/prefixes/{id}/next-available` estrictamente solo lectura + `POST /api/v1/ipam/prefixes/{id}/reserve-next` atómico (`SOFT_LOCKED` 5 min, D6), y `service_type` canónico `"PPPOE" | "DHCP" | "STATIC"`.
   - `IdempotencyMiddleware`: clave `rg:{tenant_id}:idemp:{user_id}:{idemp_key}` con liberación Lua atómica, exclusión de rutas sensibles (`/vault/reveal`, `/mcp-token`, `/auth/2fa/*`, `/reset-2fa`, `Cache-Control: no-store`) y replay seguro en `204`/`205`/`304`.
3. **Alembic `0022`, RBAC Unificado, Workers y Canal Pub/Sub Canónico:**
   - Migración `0022_rbac_overrides_and_schema_hardening.py`: crea `tenant_rbac_role_overrides` con `ENABLE/FORCE ROW LEVEL SECURITY`, repara `downgrade()`/`FORCE RLS` en `0005`–`0020` y añade índice parcial `SOFT_LOCKED`.
   - Canal `rg:pubsub:events:{tenant_id}` con envelope canónico `{"type", "tenant_id", "router_id", "payload", "timestamp"}`, verificación WORM en `ORDER BY seq_num ASC, created_at ASC, id ASC`, filtro `event_category`, `limit 1..500` en Syslog/MCP y reporte `"version"` en `GET /health` y `GET /api/v1/health`.
4. **Calidad Real-World, BATS y Gobernanza Documental:**
   - Validación real sobre PG17 (`26/26` tablas RLS + `downgrade base && upgrade head`), KeyDB real, WebSockets ASGI, `webhook_smtp_sink.py` + Playwright real (`.leaflet-pane` y `<canvas>` verificados), suite BATS + ShellCheck (`make qa-bats`), restauración de `verify_dropped_columns_not_in_orm()` (`Spec 94`), validador `verify_rosgrid_docs_invariants.py` y sincronización integral de los 13 manuales, `README.md`, `SECURITY.md`, `CONTRIBUTING.md` y `docs/specs/**`.
