# 🛡️ Bitácora Viva de Calidad y Certificación 11X — RoSGrid

**Licencia:** GPL-3.0-only  
**Estándar Aplicado:** QA Testing Blueprints (Nivel 11X)  
**Versión Vigente:** `1.5.0` (`2026-12-13`)  
**Estado Actual:** Hitos 0 al 29, **Hito 31 (`Spec 119` / `v1.4.0`)**, **Parche EVE-NG (`v1.4.1`)** y **Hito 32.1–32.2 (`SPEC-OLA0-HARDENING-RLS-QA` — Ola 0A + Ola 0B, `14/14` requisitos `PASS` + remediación `orjson` `PYSEC-2026-4403..4406` en `v1.5.0`)** COMPLETADOS y certificados en Docker efímero. En el **Hito 30 (`v1.3.0`)**, Olas 1–4 y las compuertas principales de Gate 4 están **PASSED**; en **Hito 32**, permanecen planificadas las Olas 1A, 1B y 1C.
> **Archivo Histórico de Certificación (`Hitos 15 al 29`):** Consulta los reportes históricos detallados en [`docs/archive/TESTING_HISTORICO.md`](docs/archive/TESTING_HISTORICO.md).

---

## 1. Resumen de Flujos de Negocio Certificados

1. **Aislamiento Multi-Tenant y Seguridad Split-Credential:**
   - Login en 2 pasos (`tenant_slug` vía consulta RLS segura en PostgreSQL 17, migraciones `0001–0020` + credenciales Argon2id + 2FA TOTP obligatorio).
   - Emisión de cookies `__Host-rg_at` (`Path=/`) y `__Secure-rg_rt` (`Path=/api/v1/auth/refresh`) (`HttpOnly; Secure; SameSite=Strict`) + protección `X-CSRF-Token` (HMAC-SHA256) e `Idempotency-Key` (UUIDv7) en KeyDB con liberación Lua atómica.
   - Políticas PostgreSQL *Row-Level Security (RLS)* activas en todas las tablas del dominio con rol `rosgrid_app` (`NOSUPERUSER NOBYPASSRLS`) y listener `after_begin` multi-transacción.
2. **Matriz RBAC (11 Roles), Segmentación por Equipo y Kill-Switch en Tiempo Real:**
   - Evaluación declarativa de los 11 perfiles cruzada con `user_router_permissions` y defensa contra escalación vertical/horizontal en `PATCH /api/v1/users/{id}`.
   - Revocación instantánea de sesiones activas en KeyDB y cierre forzoso de WebSockets (`SESSION_KILLED`).
3. **Inventario MikroTik RouterOS v7.13+, Bóveda AES-256-GCM (*Step-Up Auth* 30s) y Pinning SSL TOFU:**
   - Alta individual e importación masiva por CSV en 2 pasos (*Dry-Run* + ejecución) con defensa anti-SSRF.
   - Verificación de huella SHA-256 de certificados autofirmados (TOFU), rotación automática de claves API y pool TCP reutilizable en `MikrotikRestClient`.
   - Revelación de claves restringida a los 2 roles superiores (`SUPERADMIN_GLOBAL` y `TENANT_ADMIN`) con validación TOTP en vivo y autodestrucción en memoria a los 30s.
4. **Consola Centralizada WebFig (Capa 1 + Capa 2), Safe Mode Anti-Bloqueo y Maker-Checker:**
   - Módulos nativos Capa 1 (Interfaces, SFP DDM, VLAN, Bridge, WireGuard, WiFi, IP/IPv6, Firewall Dual-Stack con Drag & Drop, Routing BGP/OSPF/BFD, PPPoE, Queues, System, Tools) y motor dinámico universal Capa 2 (`/rest/*`).
   - Protocolo *Dead Man's Switch* vía `/system/scheduler` (reversión automática en 60s si un cambio corta la red).
   - Intercepción de las 7 categorías de acciones críticas hacia bandeja de aprobación *Maker-Checker* con segregación estricta de funciones y aislamiento por tenant.
5. **Gráficas Efímeras Estilo WinBox (Cero Métricas en DB), Alertas Zero-Storage y Backups Diff Git:**
   - Multiplexor WebSocket en vivo + `TelemetryRingBuffer` en RAM del navegador (5400 puntos a 1 tick/2s, se reinicia al salir).
   - Máquina de estados en KeyDB (~200 bytes/router) con alertas a Telegram, SMTP, Webhook y Wallboard NOC.
   - Backups `.rsc`/`.backup` con deduplicación SHA-256, retención de 30 días, comparador visual Diff estilo Git y Auditoría Inmutable WORM (`audit_logs` con secuencia monotónica `audit_logs_seq_num_seq` y `pg_advisory_xact_lock`).
6. **Endpoint MCP v2 Protegido para Agentes IA (`POST /api/v1/mcp`):**
   - Protocolo JSON-RPC 2.0 Streamable HTTP para Hermes Agent y Claude con autenticación exclusiva `SERVICE_ACCOUNT` (`mcp_only`), filtrado CIDR obligatorio y rate-limiting diferenciado en KeyDB (`60 req/min` lecturas, `15 req/min` mutaciones).
   - Exposición de **36 herramientas semánticas** (30 Read-Only/Audit/Grounding/Tier-3/Composite + 6 Maker-Checker), **12 Playbooks SOP** (`prompts/list`, `prompts/get` + `GET /api/v1/mcp/skill`) y **4 Resources** (`resources/list`, `resources/read` con RLS y `UserRouterPermission`), manteniendo intercepción mandatoria *Maker-Checker* y *Safe Mode* de 60s en las 6 mutaciones Nivel 3.

---

## 2. Umbrales Innegociables de Aprobación ("Fail & Forbid")

- **Cobertura de Pruebas Unitarias Aisladas:**
  - Backend (`fastapi/pyproject.toml`): `>= 95%` en `pytest-cov` (`88` archivos `*.unit.py` + `tests/governance/test_agents_scripts.unit.py`, `COVERAGE_FILE=/tmp/.coverage`, `-m "not integration"`).
  - Frontend (`vue3/vitest.config.ts`): **`lines >= 95%`**, **`statements >= 95%`**, **`branches >= 85%`** y **`functions >= 80%`** sobre `97` suites `*.unit.ts` (`0` componentes `.vue` huérfanos).
- **Pruebas de Mutación:**
  - Backend (`make -C fastapi qa-mutation` con `mutmut 3.8.0` acotado): configurado en `fastapi/pyproject.toml` sobre `src/rbac/*.py`, `src/redis_layer/*.py` y `src/mikrotik/safemode.py` (sin mutantes críticos sobrevivientes).
  - Frontend (`make -C vue3 qa-mutation` / `make qa-mutation` con Stryker): **`12` targets críticos** declarados en `vue3/stryker.conf.json` (`httpClient.ts`, `useTelemetryRingBuffer.ts`, `router/index.ts`, `useAuthStore.ts`, `useLiveTelemetryStore.ts`, `useNocEventsStore.ts`, `useWebFigStore.ts`, `security.ts`, `RbacRoleMatrixPanel.vue`, `RgSafeModeBanner.vue`, `VaultRevealModal.vue`, `UnifiedNetworkMap.vue`) con umbral **`break: 80` (`>= 80%` MSI)**.
- **Complejidad Ciclomática y Deuda Técnica:**
  - Backend (`fastapi/`): Grado A/B prioritario en lógica de negocio central (`radon cc -a --total-average src/` en Grado A), `ruff check`, `ruff format --check`, `mypy --strict`, `bandit -lll` y `pip-audit`.
  - Frontend (`vue3/`): `pnpm audit --prod`, `vue-tsc --noEmit`, `prettier --check` y `eslint` (`sonarjs` y `security`, `--max-warnings 0`) con 0 errores y 0 advertencias.
- **Accesibilidad y Rendimiento UI (`vue3/lighthouserc.cjs` y Playwright):**
  - `@axe-core/playwright` (`vue3/e2e/`): 0 violaciones WCAG 2.1 A/AA, un único hito `<main>` por vista, etiquetas `aria-label` y `scope="col"`.
  - **Lighthouse CI (`7` rutas):** `/`, `/login`, `/inventory`, `/noc-wallboard`, `/enterprise/compliance`, `/ipam` y `/audit-logs` con `Performance >= 0.90`, `Accessibility >= 0.95`, `Best-Practices >= 0.90` y `SEO >= 0.90`.
- **Integración Real, E2E Full-Stack y Caos:**
  - **Integración PostgreSQL 17 + KeyDB + ASGI (`make qa-integration` / `make -C fastapi qa-integration`, `6` archivos / `26` pruebas en `fastapi/tests/integration/`):** `alembic downgrade base && upgrade head` (`0001`–`0023`), rol runtime dedicado `rosgrid_runtime` (`LOGIN NOSUPERUSER NOBYPASSRLS`), `FORCE RLS` en **`27/27` tablas multi-tenant** (incluyendo `tenants`) + `2` tablas globales (`system_cve_catalog`, `system_runtime_settings`), rehidratación tras `FLUSHALL` KeyDB, contención Lua + reconciliación `PENDING` de Bóveda, rechazo post-Kill-Switch en `IdempotencyMiddleware`, socket TLS efímero TOFU (`0` bytes antes de abortar), flujo HTTP `SEC-16` (`/login → /2fa → /me → /refresh → /logout`) con rechazo XFF `10.0.0.5` auditado en `audit_logs`, socket UDP Syslog real (`<= 2048 B` con TTL en KeyDB `volatile-lru`) y auditoría WORM.
  - **Playwright Real sin Mocks API/WS (`make qa-e2e-real`, `vue3/playwright.real.config.ts`, `10/10` pruebas):** `real_stack_wcag_matrix.e2e.ts` (`@axe-core/playwright` `0` violaciones WCAG 2.1 AA y `0` overflow horizontal en `3` viewports × `3` temas × `4` rutas = `36` combinaciones vivas) + `real_stack_workflows.e2e.ts` (`Flows 1–8` contra stack completo con `rosgrid_runtime`, `rosgrid-worker`, `mikrotik-mock` y `webhook-smtp-sink`).
  - **Karate Labs BDD (`make qa-api-e2e` / `make -C fastapi qa-bdd` y `make qa-ui` / `make qa-ui-smoke`):** `r1_r2`, `v130`, `api_test.feature` (`216/216` escenarios activos en `docker-compose.e2e.yml`) y `ui_business_flow.feature` (`136` escenarios programados además en `.github/workflows/04-nightly-full-qa.yml`).
  - **Ingeniería del Caos (`make -C fastapi qa-chaos`):** Pumba + Prometheus + Locust sobre `fastapi/docker-compose.qa.yml`.
- **Regla Cero de Host:** Cero ejecuciones de entornos en el host local; ejecución 100% encapsulada en contenedores Docker efímeros (`sinfallas/rosgrid-backend:local-test` y `sinfallas/base-node-ionic:26`).
- **Auditoría Estática y Funcional de Scripts Bash (`make qa-bats`):** `36` pruebas funcionales BATS (`tests/bats/*.bats` en `8` suites, incluyendo `15_rosgrid_csp_envsh.bats`) + **0** errores/advertencias en `ShellCheck` (`sinfallas/base-bash-qa:latest` sobre `scripts/*.sh`, `fastapi/scripts/*.sh`, `vue3/scripts/*.sh`, `vue3/nginx/15-rosgrid-csp.envsh` y `.agents/scripts/*.sh`).
- **CI Endurecido (`.github/workflows/`):** `persist-credentials: false` en los 4 workflows, smoke real de `rosgrid-worker` (latido dual archivo+KeyDB y socket UDP `5514`) + `verify_spec_conformance.py` en `01-backend-qa.yml` y ejecución Nightly/push-to-main completa de `make qa-ui` en `04-nightly-full-qa.yml`.
- **Salud Topológica, Cobertura Diferencial y Gobernanza 11X:** `verify_topological_health.py` (Graphify AST), `validate_calm_architecture.sh`, `verify_alembic_orm_parity.py --exit-skipped-code 1`, `verify_no_orphan_api_endpoints.py`, `make diff-coverage`, `make blast-select`, `make release-gate` y `./.agents/scripts/certify_task_completion.sh --strict` (`10/10` sin skips).
- **Compuerta de Validación Integral de Producción Local (`probar-prod-local.sh`):** Ejecución obligatoria de las 6 fases de validación pre-publicación (`./scripts/probar-prod-local.sh`) y de [docs/09_PLAN_MAESTRO_PRUEBAS_MANUALES_UAT.md](docs/09_PLAN_MAESTRO_PRUEBAS_MANUALES_UAT.md).

---

## 3. Comandos Oficiales de Ejecución Efímera (Cero Instalación Local)

### A. Auditoría Global de Infraestructura, Secretos, Grafos AST y Scripts en Bash

```bash
# 1. Auditoría de Infraestructura como Código (IaC), Vulnerabilidades y Secretos (Trivy)
./scripts/auditar-infra.sh
./scripts/verificar-secretos.sh --all

# 2. Auditoría Estática ShellCheck + Suite BATS (36 pruebas en Docker sinfallas/base-bash-qa)
make qa-bats

# 3. Actualización Incremental de Grafos de Conocimiento AST (Graphify en Docker) y SBOM
make graphify
./scripts/generar-sbom-cyclonedx.sh

# 4. Compuertas de Cobertura Diferencial, Radio de Impacto AST y Release Gate en Docker
make diff-coverage
make blast-radius
make blast-select
make release-gate

# 5. Compuerta Integral de Certificación 11X (10 Etapas en Docker Efímero, 0 skips)
./.agents/scripts/certify_task_completion.sh --strict

# 6. Pipeline de Validación Integral de Imágenes de Producción en Local (incl. Syslog UDP 5514/5515)
./scripts/probar-prod-local.sh
```

> Consulta el manual operativo completo en [docs/08_PIPELINE_VALIDACION_LOCAL_PRODUCCION.md](docs/08_PIPELINE_VALIDACION_LOCAL_PRODUCCION.md).

### B. Ecosistema Backend y Frontend (`Makefile` Canónico — Regla Cero)

```bash
# Ejecutar linters y verificación de tipos en contenedores efímeros (ruff, mypy --strict, vue-tsc, eslint)
make lint

# Ejecutar suites unitarias Backend (>=95%) y Frontend (95/95/85/80) en contenedor efímero
make test-backend
make test-frontend

# Pipelines completos por stack (Backend: lint + unit + integration + bdd + mutmut 3.8.0; Frontend: lint + unit + Stryker 12 targets + LHCI 7 rutas + Playwright + Karate UI)
make -C fastapi qa-all
make -C vue3 qa-all

# Pruebas de integración PG17/KeyDB/ASGI, Caos (Pumba+Locust), Karate API/UI y Playwright real (sin mocks API/WS)
make -C fastapi qa-integration
make -C fastapi qa-chaos
make qa-api-e2e
make qa-ui-smoke
make qa-ui
make qa-e2e-real
```

---

## 4. Registro Histórico de Certificación por Hitos

| Hito | Módulo Certificado | Cobertura Unitaria | SAST / DAST / A11y | Estado |
| :---: | :--- | :---: | :---: | :---: |
| **Hito 0–14** | Monorepo, PostgreSQL RLS, KeyDB, Auth 2FA, WebFig L1/L2, WS, Vue 3 y Docs | >= 95% | Trivy IaC/FS + Ruff + Mypy Strict + Radon A | ✅ Certificado |
| **Hito 15–15B** | Certificación Integral QA 11X y Estabilización en Hardware Real RouterOS v7 | 95.22% Back / 99.93% Front | Axe 0 Violaciones + LHCI >= 0.95 + ZAP 0 Fallos | ✅ Certificado |
| **Hito 16–22** | Feature Flags, Idempotencia, Diagnóstico 360°, Mapas, CIS, MCP y BDD 100% | >= 95% | ShellCheck 0 err + Hadolint 0 err + Karate BDD | ✅ Certificado |
| **Hito 23–27** | Topología L2, Syslog UDP, CVEs, Fixtures Trimodales, DAG B2B y WebFig v7 Total | >= 95% | 6 Routers Reales Evaluados + 28 Directivas CIS | ✅ Certificado |
| **Hito 28** | Estabilización UAT Fase I, Safe Mode 2 Fases, Paridad 0 Huérfanos y STIG V6R5 | >= 95% | STIG V6R5 + OWASP v4.2 + CycloneDX SBOM | ✅ Certificado |
| **Hito 29** | Conector NIST NVD v2.0, Support Bundle 1-Click Sanitizado y Conector SIEM ISP | >= 95% | Zero-Leak Bundle + Multi-Protocol SIEM | ✅ Certificado |
| **Hito 30** | Refinamientos UAT Fase II, Gobernanza MCP Zero-Trust, Karate `195`/`134`, Auditoría Pre-Prod (`0020`) | 95.03% Back (`908`) / 95.68% Front (`744`) | RLS + WORM + WCAG 2.1 AA (`52/52`) + SBOM `1.7` + Certify `10/10` | ✅ **Certificado** |
| **Hito 32 (Ola 0A+0B)** | Remediación Auditoría Adversarial QA-11X (`SPEC-OLA0-HARDENING-RLS-QA` `14/14`, PG17 `rosgrid_runtime` + RLS `27/27`, XFF borde directo, QA real sin mocks) | **95.18%** Back (`1,111` unit + `26/26` int) / **119/119** Front (`917`) | `mypy --strict 0` + `ruff 0` + `eslint 0` + `BATS 36/36` + `Karate API 216/216` + `Playwright Real 10/10` (`36` WCAG 2.1 AA) | ✅ **Certificado** |

---

## 5. Desglose de Certificación — Hito 30 (`Specs 79 a 117`)

14. **Hito 30.1: Unificación del Isotipo de Alta Definición (`512×512` Mesh + Glow) en `RgBrandLogo.vue` para Cabecera Global y Login (`docs/specs/79`):**
    - **Frontend Vue 3 (`RgBrandLogo.vue`, `RgResponsiveShell.vue`, `RgBrandLogo.unit.ts`):**
      - Reemplazo del SVG simplificado de 15 líneas por el arte vectorial de alta definición `viewBox="0 0 512 512"`.
      - Incorporación del contenedor táctico deep navy redondeado (`rx="96"`, `ry="96"`), retícula táctica de fondo, malla poligonal de constelación `R` (`rgCyberBlue`) y `G` (`rgElectricOrange`), degradados enriquecidos y filtro `rgNeonGlow` con resplandor `drop-shadow(0 0 8px rgba(0, 240, 255, 0.45))`.
      - Ajuste del tamaño del logo en la cabecera global (`RgResponsiveShell.vue`) a `:size="28"` para máxima nitidez y paridad visual con la consola del NOC Wallboard.
      - Cobertura: `RgBrandLogo.unit.ts` ampliado a 2 tests dedicados (100% aprobado).

15. **Hito 30.2: Sincronización Automática de Ventanas de Mantenimiento con `admin_state` del Router, Estado Reactivo `🛠️ En Curso` / `⏳ Programada`, Botón `[ 🔄 Refrescar ]` en Mapas NOC / Clientes, Visibilidad en Centro de Mando y Resolución Humana de Actores/Routers en Cinta de Eventos WORM (`docs/specs/80`):**
    - **Backend FastAPI (`inventory_helpers.py`, `inventory.py`, `audit.py`):**
      - Evaluación dinámica en `resolve_active_maintenance_router_ids` purgando ventanas vencidas y proyectando `admin_state = MAINTENANCE` en `list_routers`, `get_router` y `update_router`.
      - Cancelación automática de ventanas en curso asociadas cuando el operador restablece manualmente `admin_state = PRODUCTION` en `update_router`.
      - Resolución de `User.username` y `Router.display_name` en `write_audit_log` cuando se proporcionan UUIDs crudos o valores omitidos, erradicando filtración de identificadores crudos en auditoría WORM.
      - Cobertura: `test_inventory_and_vault_endpoints_full.unit.py` ampliado con pruebas de 3 fases temporales y resolución de actores.
    - **Frontend Vue 3 (`MaintenanceWindowsView.vue`, `DashboardHomeView.vue`, `eventFormatter.ts`, `NocWallboardView.vue`, `UnifiedNetworkMap.vue`, `SubscribersMapView.vue`):**
      - Reloj reactivo de 15s y helper `getWindowStatusLabel` (`🛠️ En Curso` vs `⏳ Programada`) con sincronización inmediata `inventoryStore.fetchRouters(true)` en `MaintenanceWindowsView.vue`.
      - Cálculo de `maintenanceRouters`, exclusión del pool activo para disponibilidad real, desglose en tarjeta KPI de flota e insignia `🛠️ MANTENIMIENTO` en lista de acceso rápido en `DashboardHomeView.vue`.
      - Filtrado de UUIDs crudos en `formatEventMessage` y catálogo extendido de eventos (`SESSION_TOKEN_RENEWED`, `MAINTENANCE_WINDOW_EXPIRED_AUTO_DELETED`) en `eventFormatter.ts`.
      - Clasificación multi-categoría (`CAÍDA`, `MANTENIMIENTO`, `RESPALDO`, `OPERATIVO`, `OPERACIÓN`) y botón táctico `#btn-wallboard-refresh` con `forceProbe` en `NocWallboardView.vue`.
      - Opción `MAINTENANCE` en filtro de estado de mapa, exclusión de falsos positivos en alerta RCA y filtrado de routers en `UnifiedNetworkMap.vue`.
      - Auto-refresco de 30s y botón `#btn-subscribers-map-refresh` (`.btn-refresh-map`) en `SubscribersMapView.vue`.
      - Cobertura: suites unitarias co-localizadas `maintenanceWindowsView.unit.ts`, `DashboardHomeView.unit.ts`, `eventFormatter.unit.ts` y `UnifiedNetworkMap.unit.ts` aprobadas al 100%.

16. **Hito 30.3 y Hito 30.4: Reactividad en Tiempo Real de la Bandeja Maker-Checker (`/approvals`) y Centro Táctico de Notificaciones In-App (`RgNotificationCenterBell.vue`) (`docs/specs/81` y `docs/specs/82`):**
    - **Backend FastAPI (`webfig_common.py`, `bulk_and_updates.py`, `mcp.py`, `approvals.py`):**
      - Emisión automática de eventos `MAKER_CHECKER_REQUESTED` y `MAKER_CHECKER_RESOLVED` hacia KeyDB Pub/Sub (`rg:{tenant_id}:events`).
    - **Frontend Vue 3 (`RgNotificationCenterBell.vue`, `RgResponsiveShell.vue`, `ApprovalsInboxView.vue`, `useNocEventsStore.ts`, `RgNotificationCenterBell.unit.ts`):**
      - Conexión global del WebSocket de eventos en `RgResponsiveShell.vue`, auto-refresco de 15s y botón `[ 🔄 Refrescar ]` (`#btn-refresh-approvals`) en `ApprovalsInboxView.vue`.
      - Centro Táctico de Notificaciones In-App en barra superior con 4 pestañas, separación de estado leído (`lastReadIso`) vs. acción pendiente (`requiresAction`), triaje en línea en 1 clic (`✓ Aprobar 1-Clic` y `👁️ Reconocer (Ack)`), deduplicación `[×N]` y modo Snooze 30m.

17. **Hito 30.5: Refactorización Sistemática de Suites Preexistentes bajo el Estándar Anti-Silo, Ciclo de Vida Temporal de 3 Fases y Guardrail Estático `verify_anti_silo_test_quality.py` (`docs/specs/83`):**
    - **Backend FastAPI Tests (`conftest.py`, 12 suites `*.unit.py`, `test_safemode_deadman_switch.unit.py`):**
      - Helper global `make_asserting_audit_mock` en `fastapi/tests/conftest.py` validando en tiempo de ejecución la integridad semántica de cada llamada a `write_audit_log` y rechazando UUIDs crudos.
      - Erradicación de los 49 mocks ciegos de `write_audit_log` en los 12 archivos de pruebas existentes (reducción de 49 a **0 mocks ciegos**).
      - Ciclo de vida temporal de 3 fases en `test_reveal_and_rotate_credentials` (30s Step-Up Vault) y `test_safemode_three_phase_temporal_lifecycle_and_rollback` (60s Safe Mode Dead-Man Switch), más propagación cruzada sin mocks intermedios en `test_maintenance_window_endpoints`.
    - **Guardrail Estático e Integración CI/CD (`.agents/scripts/verify_anti_silo_test_quality.py`, `certify_task_completion.sh`):**
      - Validador estático integrado en el paso `[4/9]` de `certify_task_completion.sh`, certificando 0 mocks ciegos y 100% de suites 3-Fases / Anti-Silo, junto con el Escenario 159 de Karate Labs API sincronizado en `docs/examples/`.

18. **Hito 30.6: Seguridad de Sesiones PPPoE, Prevención de Sesiones Fantasma (*"already active"*), `keepalive-timeout=10`, Candado MAC (`caller-id`), Tópico Syslog `pppoe,ppp` y Evicción Híbrida ICMP (`docs/specs/84`):**
    - **Backend FastAPI (`schemas/webfig_ops.py`, `api/v1/webfig_ppp.py`, `api/v1/bulk_and_updates.py`, `api/v1/inventory_helpers.py`, `workers/subscriber_status_poller.py`):**
      - Soporte para `caller_id` (candado MAC WAN) en creación/edición de secretos PPP (`PppSecretCreateRequest`, `PppSecretUpdateRequest`, `_build_secret_create_body`, `_build_secret_patch_data`).
      - Endurecimiento por defecto `only_one="yes"` en perfiles PPP (`PppProfileCreateRequest`), y `one_session_per_host=True` + `keepalive_timeout=10` (10s conforme al estándar MikroTik/EVANGIT) en servidores PPPoE (`PppoeServerCreateRequest`, `PppoeServerUpdateRequest`, `_format_keepalive_timeout`, `_build_pppoe_server_patch_data`).
      - Incorporación de la regla #11 `/system logging add topics=pppoe,ppp,info,warning,error action="rosgridsyslog"` en la plantilla maestra `SYSLOG_CENTRALIZADO_ROSGRID` y en el auto-aprovisionador `discover_and_persist_syslog_status`.
      - Evicción híbrida de sesiones PPPoE fantasma en `_probe_devices_icmp` (`_discard_device_identifiers`) dentro de `subscriber_status_poller.py`, descartando `pppoe_username` y `endpoint_identifier` de `active_identifiers` cuando falla el sondeo ICMP para transicionar abonados fantasma a `OFFLINE`.
      - Cobertura: `test_webfig_crud_and_maintenance_expiry.unit.py`, `test_operations_endpoints_full.unit.py`, `test_compliance_cis_expanded.unit.py` y `test_subscriber_status_poller.unit.py` (`test_poller_icmp_probe_marks_phantom_pppoe_session_offline`) aprobados al 100%.
    - **Frontend Vue 3 (`PppAndQueuesView.vue`, `webfigViews.unit.ts`):**
      - Columna y campos de formulario `caller_id` (`#sec-caller-id`, `#edit-sec-caller-id`) en la pestaña Secretos PPP.
      - Selector `#prof-only-one` con valor predeterminado `yes (Recomendado Anti-Clonación)` en creación de Perfiles PPP.
      - Columnas y campos `keepalive_timeout` (`#srv-keepalive`, `#edit-srv-keepalive`) y `one_session_per_host` (`#srv-one-session`, `#edit-srv-one-session`) en creación y edición de Servidores PPPoE.
      - Cobertura: `webfigViews.unit.ts` ampliado (27/27 tests aprobados al 100%) + Escenario 160 Karate API y Escenario 98 Karate UI sincronizados en `docs/examples/`.

19. **Hito 30.8: Resiliencia de Actualización RouterOS v7 en CHR y RouterBOARD — Timeout Extendido (`180s`), Fallback Directo `/tool/fetch` `.npk`, Tolerancia `/system/routerboard` y Verificación Real por Equipo en UI (`docs/specs/85`):**
    - **Backend FastAPI (`mikrotik/client.py`, `api/v1/bulk_and_updates.py`, `api/v1/webfig_system_tools.py`):**
      - Soporte de `timeout: float | None = None` por petición en `MikrotikRestClient` (`30.0s` para `check-for-updates`, `180.0s` para `system/package/update/install` y descargas `/tool/fetch` de paquetes `.npk`).
      - Limpieza automática de paquetes `.npk` truncados de `0 bytes` (`_cleanup_corrupted_npk_downloads`), consulta HTTP directa a `upgrade.mikrotik.com/routeros/NEWESTa7.<channel>` (`_fetch_latest_version_via_http_fallback`) y descarga e instalación vía `/tool/fetch` + `/system/reboot` (`_install_routeros_via_fetch_fallback`) ante el bug `ERROR: bad HTTP response` de RouterOS `7.25`.
      - Tolerancia a `HTTP 400: no such command or directory (routerboard)` en equipos CHR mediante `_probe_routerboard_safe` (`bulk_and_updates.py`) y `_fetch_system_routerboard` (`webfig_system_tools.py`).
      - Cobertura: `test_rest_client_v7.unit.py` y `test_smart_os_firmware_update_chr.unit.py` ampliados y aprobados al 100%.
    - **Frontend Vue 3 (`BulkOperationsAndUpdatesView.vue`, `operationsViews.unit.ts`):**
      - Verificación estricta de `res.data.results[]` en `triggerRosUpdate` y `triggerFleetPoeUpdate`, presentando alerta `.alert--error` y evitando marcar `upgraded_in_session = true` cuando el router reporta `FAILED`.
      - Cobertura: `operationsViews.unit.ts` ampliado + Escenario 161 Karate API, Escenario 99 Karate UI y fase `[SMOKE TEST 5/5]` en `scripts/validar-flota-real.py`.

24. **Hito 30.14: Eliminación del Falso Positivo `0.0.0.0` en Detección de Anomalías de Tráfico, Paridad de Columnas en UI y Sondeo Real `/rest/ping` en Telemetría SLA (`docs/specs/91`):**
    - **Backend FastAPI (`api/v1/traffic_flow.py`, `api/v1/sla.py`):**
      - Validador `_is_valid_anomaly_source_ip` mediante `ipaddress` descartando `0.0.0.0`, broadcast `255.255.255.255`, loopback, link-local, multicast, reservadas e IPs propias del router (`local_router_ips` de `/ip/address`).
      - Desacople de falsos positivos de `HIGH_PPS_BURST` en `_aggregate_connection_stats` y `_analyze_connections` ante sesiones únicas acumulativas históricas (`_extract_item_pps`, CC <= 5 Radon Grado A).
      - Guardrail `HTTP 422 Unprocessable Content` en `mitigate_traffic_anomaly` ante direcciones no enrutables.
      - Acotación de sondeo ICMP a `actual_count = min(count, 5)` en `run_sla_probe` para `/rest/ping` y tolerancia a `time`/`avg-rtt`.
      - Cobertura: `fastapi/tests/api/test_traffic_flow.unit.py` (11 pruebas) y `fastapi/tests/api/test_sla_tracker.unit.py` (6 pruebas) pasando al 100% (746 pruebas backend totales).
    - **Frontend Vue 3 (`EnterpriseComplianceView.vue`, `enterpriseComplianceView.unit.ts`):**
      - Paridad de columnas `connection_count` y `estimated_pps` en la tabla de anomalías de SLA.
      - Deshabilitación reactiva del botón `#btn-mitigate-traffic-anomaly` ante ausencia de anomalías y validación defensiva en `handleMitigateAnomaly`.
      - Cobertura: `enterpriseComplianceView.unit.ts` ampliado (18/18 pruebas aprobadas al 100%, 571 pruebas frontend totales).
      - Escenario 167 Karate API y Escenario 105 Karate UI sincronizados en `docs/examples/`.

25. **Hito 30.15: Despacho Real de Prueba y Alertas en Canales de Notificación (SMTP `to_emails`/`from_email`/TLS/SSL, Telegram y Webhook) y Edición Interactiva de Canales (`✏️ Editar`) (`docs/specs/92`):**
    - **Backend FastAPI (`workers/alert_dispatcher_worker.py`, `schemas/notifications.py`, `api/v1/notification_channels.py`):**
      - `_resolve_smtp_recipients` resolviendo `to_emails` (lista o string delimitado por comas), `to_addresses` y fallback resiliente a `from_email`/`smtp_user`.
      - Soporte dual de `smtplib.SMTP_SSL` en puerto 465 y `smtplib.SMTP` con `starttls()` en puerto 587, saneamiento de contraseñas de Google con espacios intermedios, personalización de asunto/cuerpo con `custom_message` y soporte de cabecera `Authorization` en webhooks.
      - Despacho real en `POST /api/v1/operations/notification-channels/{channel_id}/test` invocando el canal correspondiente con reporte estructurado de fallos (`status="FAILED"` explicativo) ante credenciales o red inalcanzable.
      - `config_summary` sanitizado en `NotificationChannelResponse` y fusión de secretos previos en `PATCH /{channel_id}` preservando tokens/contraseñas existentes.
      - Cobertura: `fastapi/tests/workers/test_workers_full.unit.py`, `fastapi/tests/api/test_operations_endpoints_full.unit.py` y `fastapi/tests/api/test_inventory_and_vault_endpoints_full.unit.py` pasando al 100% (746 pruebas backend totales).
    - **Frontend Vue 3 (`NotificationChannelsPanel.vue`, `types/index.ts`, `NotificationChannelsPanel.unit.ts`):**
      - Botón `✏️ Editar` (`#btn-edit-channel-<id>`) en tarjetas de canal, precarga de datos y eventos desde `config_summary`, y modal dual Crear/Editar despachando `PATCH` o `POST`.
      - Cobertura: `NotificationChannelsPanel.unit.ts` ampliado (5 pruebas aprobadas al 100%, 572 pruebas frontend totales en 83 suites).
      - Escenario 168 Karate API y Escenario 106 Karate UI sincronizados en `docs/examples/`.

26. **Hito 30.16: Paridad Total de Internacionalización (i18n Español / Inglés) en CIS Hardening, Seguridad L2 & Rogue DHCP, Telemetría SLA, Canales de Alerta y Diagnóstico & SIEM (`docs/specs/93`):**
    - **Frontend Vue 3 (`locales/es.json`, `locales/en.json`, `EnterpriseComplianceView.vue`, `NotificationChannelsPanel.vue`, `DiagnosticsAndSiemPanel.vue`):**
      - Extensión exhaustiva de más de 60 claves técnicas en diccionarios `es.json` y `en.json` (CIS directivas con `finding_passed`/`finding_failed`, `notifications_channels.*`, `diagnostics_siem.*`). Integridad validada con `verify_json_no_duplicate_keys.py`.
      - Proyección dinámica de estados y hallazgos en CIS Benchmark mediante helper `getDirectiveFinding(d)`.
      - Internacionalización de DHCP Snooping, Option 82, modal `#modal-dhcp-snooping-config`, grupos de servidores SLA y anomalías FastDrop.
      - Reactividad bilingüe con `computed` en `availableEvents` y `getEventLabel`, insignias traducidas de canal y soporte bilingüe en paquete de diagnóstico y SIEM.
      - Cobertura: `enterpriseComplianceView.unit.ts`, `NotificationChannelsPanel.unit.ts` y `DiagnosticsAndSiemPanel.unit.ts` ampliados con pruebas de conmutación `setLocale('en')` (575 pruebas frontend Vitest en 83 suites aprobadas al 100%).
      - Escenario 107 Karate UI sincronizados en `docs/examples/`.

    > **Nota de Trazabilidad (Hitos 30.17 al 30.36):** Los detalles granulares de aseguramiento de calidad de los sub-hitos `30.17` a `30.36` (Specs `94` a `112`: motor WebFig Layer 2 Next-Gen, caché `<KeepAlive>`, agrupación cartográfica `<= 25m`, ayuda contextual, centro de notificaciones `Alt+N`, temas dinámicos `var(--rg-*)`, alineación `.form-row-2col` y auditoría STIG/OWASP de cierre `v1.0.0`) se encuentran documentados en `ROADMAP.md` (sección Hito 30) y en `docs/archive/TESTING_HISTORICO.md`.

27. **Hito 30.37: Gobernanza Zero-Trust MCP (Maker-Checker en las 6 Herramientas de Mutación), Defensa RBAC en Capa de Servicio, Catálogo de 22 Tools, Auditoría CIS Viva de 28 Directivas, Telemetría Opt-In y Centrado Cartográfico de Técnico de Campo (`docs/specs/113`):**
    - **Backend FastAPI (`mcp.py`, `approvals.py`, `network_services.py`, `bulk_and_updates.py`, `compliance.py`, `config.py`):**
      - Freno Maker-Checker (`status: "AWAITING_APPROVAL"`, `safe_mode_timeout_seconds: 60`) en las 6 herramientas de mutación Nivel 3 y ejecución diferida en `_execute_mcp_deferred_tool` al aprobar el `Checker`.
      - Restricción exclusiva de `/api/v1/mcp` a `SERVICE_ACCOUNT` con `allowed_cidr_list` no vacía, remoción de `NOC_MONITOR` de `_PROVISIONING_ROLES` y validación explícita de rol en Python en las funciones de servicio.
      - Incorporación de `#21 rosgrid_search_mikrotik_docs` y `#22 rosgrid_get_mikrotik_doc_topic` (22 tools MCP), sondeo en vivo de `CIS-1.9` y `CIS-1.6` (28 directivas CIS) y `ROSGRID_TELEMETRY_BEACON_ENABLED=false` por defecto.
    - **Frontend Vue 3 (`RgResponsiveShell.vue`, `FieldTechMobileView.vue`, `UnifiedNetworkMap.vue`):**
      - Sincronización de `authStore.tenantHqCoordinates` al montar y centrado reactivo en `FieldTechMobileView.vue`.
      - Escenario 180 Karate API y Escenario 128 Karate UI sincronizados en `docs/examples/`.

28. **Hito 30.38: Remediación Integral de Seguridad Zero-Trust, Aislamiento RLS Multi-Transacción, Cadena WORM Determinista, Accesibilidad WCAG 2.1 AA e Infraestructura 11X (`docs/specs/114`):**
    - **Backend FastAPI (`users.py`, `auth.py`, `approvals.py`, `mcp.py`, `deps.py`, `db/session.py`, `core/audit.py`, `mikrotik/client.py`, `redis_layer/idempotency.py`, `migrations/versions/0016_rls_worm_seq_and_fk_idx.py`):**
      - Migración Alembic `0016` con rol `rosgrid_app` (`NOSUPERUSER NOBYPASSRLS`), función `SECURITY DEFINER` `fn_resolve_tenant_by_slug` *(reemplazada y eliminada posteriormente en migración `0018`)*, secuencia monotónica `audit_logs_seq_num_seq` + bloqueo transaccional `pg_advisory_xact_lock`, e índice compuesto `ix_users_tenant_role_active`.
      - Listener SQLAlchemy `after_begin` en `AsyncSession` que re-aplica `app.current_tenant_id` y `app.is_superadmin_global` automáticamente tras cada `await db.commit()` intermedio.
      - Bloqueo de escalación vertical/horizontal en `PATCH /api/v1/users/{id}`, aislamiento de tokens `mcp_only` en `deps.py`, filtro por `tenant_id` en `approvals.py` y pool TCP compartido `httpx.AsyncClient` en `MikrotikRestClient`.
    - **Frontend Vue 3, Nginx e Infraestructura CI/CD (`vue3/src/`, `vue3/nginx/default.conf`, `.github/workflows/01-backend-qa.yml`, `02-frontend-qa.yml`, `Makefile`):**
      - Mitigación de XSS en `OsmRouterMap.vue` y `UnifiedNetworkMap.vue`, validación de origen en `httpClient.ts` y `LoginView.vue`, remediación de `<main>` anidados, atributos WCAG 2.1 AA (`aria-label`, `role="button"`, `scope="col"`), paridad i18n (`es.json`/`en.json`), y workflows CI/CD con acciones ancladas por SHA.
      - Escenario 181 Karate API y Escenario 129 Karate UI sincronizados en `docs/examples/`.

29. **Hito 30.39: Remediación Integral de Auditoría de Repositorio v1.2.0 — Homologación RLS 25 Tablas (`0017`), Validador Anti-SSRF Unificado (`ssrf.py`), Canon de 10 Tópicos Syslog, Aislamiento `<keep-alive>` WebFig por Router, Reconexión WS y Pirámide QA 11X:**
    - **Backend FastAPI (`migrations/versions/0016_*.py`, `0017_homologate_rls_policies.py`, `core/ssrf.py`, `core/config.py`, `api/v1/approvals.py`, `api/v1/mcp.py`, `api/v1/syslog.py`, `redis_layer/sessions.py`, `workers/runner.py`):**
      - Homologación de las 25 tablas multi-tenant reales con `ENABLE/FORCE ROW LEVEL SECURITY` y bypass `app.is_superadmin_global = 'true'` en `0016` y `0017`.
      - Validador centralizado `src/core/ssrf.py` (con `ROSGRID_OUTBOUND_ALLOWED_CIDRS` y `is_safe_smtp_target`), sufijo `/{inferred_id}` para `PATCH`/`DELETE` diferidos y persistencia de `EXPIRED` en `approvals.py`, guardias de feature flags y ownership en `mcp.py`, índices secundarios en KeyDB (`rg:sess_idx:*` y `rg:closing_tenants_set`) y latido `/tmp/worker_heartbeat`.
    - **Frontend Vue 3 y Suites QA 11X (`RouterWebFigLayout.vue`, `router/index.ts`, `templatePresets.ts`, `themes.css`, `UnifiedNetworkMap.vue`, `test_postgres_rls_and_alembic.unit.py`, `test_spec114_security_and_rls.unit.py`):**
      - Aislamiento `<keep-alive>` con `:key="`${routerId}:${String(route.name)}`"` y reconexión exponencial WS en `RouterWebFigLayout.vue`, preservación de estado previo en errores de sondeo en 7 vistas, 10 tópicos Syslog canónicos en `templatePresets.ts`, 20 alias `--rg-*` en `themes.css`, eliminación del componente muerto `OsmOnuMap.vue`, y nueva suite `@pytest.mark.integration` contra PostgreSQL 17.
      - **Métricas Vigentes Certificadas (v1.2.0 / Hito 30.41):** **789 pruebas unitarias Backend Pytest** (`>= 95%` cobertura: `95.03%`) + **1 suite de integración PostgreSQL/Alembic/RLS**, **608 pruebas unitarias Frontend Vitest** en **83 suites** (`100% pass`), **suite Front-Back (76 verificaciones HTTP)**, y **185 escenarios BDD Karate API** + **132 escenarios BDD Karate UI** espejados en `docs/examples/`.

30. **Hito 30.40: Corrección del Flujo de Creación de Super Administrador Inicial (`Bootstrap`) y Confirmación 2FA TOTP en Tiempo Real, Supresión de Tormenta `401` en Pre-Auth y Tolerancia CSWSH de Proxy Inverso Nginx:**
    - **Backend FastAPI (`api/v1/auth.py`, `redis_layer/idempotency.py`, `core/csrf.py`, `api/v1/websockets.py`):**
      - Corrección de `rg:preauth_idx:{challenge_id}` en `bootstrap_initial_admin` almacenando `str(tenant.id)` y normalización defensiva en `_fetch_preauth_state`, eliminando el error `HTTP 401 ("Desafío 2FA inválido o expirado")` al confirmar el QR TOTP del administrador inicial.
      - Inclusión de `/api/v1/auth/2fa/confirm-enrollment` en `_EXCLUDED_PATHS` de `IdempotencyMiddleware` y `CSRFProtectionMiddleware`, y tolerancia de puertos de proxy inverso en `_verify_ws_origin` con captura limpia de `WebSocketDisconnect`.
    - **Frontend Vue 3 y Proxy Nginx (`api/httpClient.ts`, `composables/useDiagnosticsCollector.ts`, `views/LoginView.vue`, `vue3/nginx/default.conf`):**
      - Inclusión de `/api/v1/auth/2fa/confirm-enrollment`, `/api/v1/auth/bootstrap`, `/api/v1/auth/register` y `/api/v1/system/diagnostics/ui-error` en `isAuthEndpoint`, omisión de reportes `ui-error` ante errores `401`, purga de sesión residual cuando `is_bootstrapped === false`, y uso de `proxy_set_header Host $http_host;` en Nginx.
      - Escenario 183 Karate API y Escenario 131 Karate UI sincronizados en `docs/examples/`.

31. **Hito 30.41: Remediación Integral de Seguridad WORM, RLS, WCAG, Nginx Non-Root y Deuda de Infraestructura (`docs/specs/114`):**
    - **Backend FastAPI (`migrations/versions/0018_*.py`, `core/audit.py`, `workers/vault_rotation_worker.py`, `workers/health_monitor_worker.py`, `workers/runner.py`, `schemas/*.py`):**
      - Migración `0018_harden_rls_and_worm_seq.py` para asegurar que `audit_logs_seq_num_seq` sea la secuencia canónica WORM en PostgreSQL 17.
      - Saneamiento de llaves sensibles en `audit.py`, aislamiento por router en rotación de bóveda, `effective_reachable` con `syslog:heartbeat` y semáforo de concurrencia en health monitor.
      - Normalización canónica Unicode NFKC en esquemas Pydantic (`auth`, `inventory`, `tenants`, `webfig_layer2`) para mitigar homoglyph bypass.
    - **Frontend Vue 3, Nginx e Infraestructura Docker (`vue3/nginx/default.conf`, `docker-compose*.yml`, `Makefile`, `scripts/*.sh`):**
      - Nginx en puerto `:8080` (non-root), `client_max_body_size 32m`, timeouts de 190s y `connect-src 'self' ws: wss:` en CSP.
      - Mapeo de puerto frontend canónico `:8085` (`${ROSGRID_WEB_PORT:-8085}:8080`) y parámetros STIG por defecto en compose.
      - Atributos `aria-labelledby` e `id` en 9 modales Vue 3 (WCAG 2.1 AA) y tokens `--rg-*` para paridad completa en temas (`dark`, `light`, `noc-high-contrast`).
      - Cobertura backend 95.03% (789 tests unitarios) y 608 tests frontend en Vitest (83 suites).

32. **Hito 30.42: Plan Maestro Quirúrgico Flash-Ready QA 11X — Endurecimiento MCP, Comprobador Pasivo de Versiones, Glass HUD y Tool #23 (`rosgrid_get_platform_diagnostics`):**
    - **Backend FastAPI (`mcp.py`, `approvals.py`, `system.py`, `core/config.py`, `workers/version_check_worker.py`, `services/diagnostics_and_siem.py`):**
      - Validación de propiedad multi-tenant, permisos y canal/versión en `_handle_execute_poe_aware_upgrade` (`mcp.py`).
      - Resolución en vivo del `.id` efímero PPPoE en `/ppp/active` por username en `_execute_deferred_pppoe_reconnect` y propagación íntegra de `channel`/`target_version` en `_execute_deferred_upgrade` (`approvals.py`).
      - Worker pasivo `VersionCheckWorker` con lectura canónica SSOT de versión vía `tomllib`, verificación fail-silent y cooldown en KeyDB de 60s (`rg:system:version_check:manual_cooldown`). Endpoints `GET /version-check` y `POST /version-check/refresh`.
      - Herramienta MCP #23 (`rosgrid_get_platform_diagnostics`): Resumen de salud global del tenant, CPU/RAM, KeyDB, heartbeat y logs en RAM filtrados por `tenant_id` con sanitización forzosa.
    - **Frontend Vue 3 y Wallboard NOC (`themes.css`, `NocWallboardView.vue`, `useVersionCheckStore.ts`, `RgResponsiveShell.vue`, `RgNotificationCenterBell.vue`, `RgMcpTokenModal.vue`):**
      - Restauración de semitransparencia táctica real (Glass HUD) en la cinta de eventos críticos del Wallboard NOC (`backdrop-filter: blur(5px) saturate(130%)`, tokens semánticos `--rg-hud-glass-*` y `text-shadow` protector de contraste).
      - Store Pinia reactivo `useVersionCheckStore.ts` con control de visibilidad RBAC (`canSeeUpdateNotice`, `canTriggerManualCheck`), píldora táctica en cabecera global y soporte en centro de notificaciones.
      - Catálogo de token MCP actualizado a 23 herramientas en `RgMcpTokenModal.vue`.
    - **Métricas Vigentes Certificadas (v1.3.0 / Hito 30.42):**
      - **807 pruebas unitarias Backend Pytest** con cobertura `>= 95%` (`95.05%` verificado en Docker efímero).
      - **616 pruebas unitarias Frontend Vitest** en **84 suites** (`100% pass` verificado en Docker efímero).
      - **185 escenarios BDD Karate API** + **132 escenarios BDD Karate UI** espejados en `docs/examples/`.
      - **23 herramientas MCP** registradas y verificadas con paridad idéntica byte a byte en `SKILL.md`.

33. **Hito 30.43: Remediación Integral de Auditoría de Repositorio (`docs/specs/115_COMPREHENSIVE_REPO_AUDIT_REMEDIATION_SECURITY_TELEMETRY_WCAG_AND_GOVERNANCE.md`):**
    - **Backend FastAPI (`core/`, `mikrotik/`, `api/v1/`, `services/`, `workers/`, `migrations/versions/0019_*.py`):**
      - Eliminación de acoplamientos inversos hacia la capa API mediante `src/mikrotik/vault_client.py`, script Lua `register_script` en `diagnostic_governor.py`, validación SSRF/IPv6/SMTP fail-closed, protección CSWSH y revalidación de sesión en `websockets.py`, consumo atómico 2FA `SEC-16`, Safe Mode anti-`$[...]`, y migración `0019_fk_indexes_and_role_grants.py`.
      - Permisos legibles `0644` en `fastapi/src/data/cve_catalog_ros.json` y usuario no-root idempotente `10001:10001` en `fastapi/Dockerfile`.
    - **Frontend Vue 3, Nginx, Empaquetado y Documentación (`vue3/`, `docs/`, `.github/`, `.agents/`):**
      - Sellado privado (`"private": true`, `pnpm-workspace.yaml`, `Private :: Do Not Upload`), `vue3/README.md` y `fastapi/README.md`, registro `sessionResetRegistry.ts`, preservación de `Idempotency-Key` en refresh `401`, WCAG 2.1 AA en tablas/modales/switchers, canvas bajo demanda y paridad i18n `1867 == 1867` claves sin duplicados.
      - Reparación de 346 enlaces `file://` locales en `docs/`, sincronización completa de `docs/examples/` y SBOM CycloneDX `v1.3.0`.
    - **Métricas Vigentes Certificadas (Hito 30.43 / Spec 115):**
      - **845 pruebas unitarias Backend Pytest** ejecutadas en Docker (`2` pruebas de integración excluidas por marcador `-m "not integration"`), `0` fallos, cobertura **`95.04%`** (`20564` sentencias / `1019` sin cubrir), `ruff check` (`0` issues), `ruff format --check` (`206` archivos), y `mypy` (`126` archivos, `0` errores).
      - **Integración viva PostgreSQL 17.2 + Alembic (`0001`–`0019`) + RLS (`-m integration`):** **`2 passed`**, validando la migración `0019_fk_indexes_and_role_grants.py` (`REVOKE DELETE ON TABLE tenants FROM rosgrid_app`, preservando `INSERT` para bootstrap y creación de empresas bajo `SET LOCAL ROLE rosgrid_app`).
      - **Karate API BDD en vivo (`fastapi/test/api_test.feature`):** **`189 passed, 0 failed`** (`BUILD SUCCESS`), ejecutando el flujo completo `@multi_tenant_e2e` contra PostgreSQL 17, KeyDB (`eqalpha/keydb:alpine`) y FastAPI.
      - **661 pruebas unitarias Frontend Vitest** en **89 suites** (`0` fallos), cobertura **`95.01% lines`** / **`95.01% statements`** / `79.41% branches` / `57.42% functions`, `vue-tsc --noEmit` (`0` errores) y `eslint --max-warnings 0` (`0` warnings).
      - **Playwright E2E + Axe WCAG 2.1 AA en vivo (`vue3/e2e/`):** **`10 passed, 0 failed`** (`7/7` rutas críticas con `0` violaciones WCAG 2.1 AA y `3/3` flujos funcionales E2E tras corregir prioridad LIFO en `page.route()` y los 6 hallazgos de accesibilidad/contraste en Vue 3).
      - **Estado documentado de Karate UI BDD (`vue3/test/ui_business_flow.feature` — 133 escenarios):** Bloqueo estructural de entorno en la imagen `sinfallas/karatelabs:1.5.1` (y `:latest`), que no incluye binario `/usr/bin/google-chrome`/Chromium, sumado a la ausencia de servicio backend/autenticación activa en `vue3/docker-compose.qa.yml` y deriva de textos heredados respecto a la UI i18n actual (planificado para refactor en hito dedicado).
      - **23 herramientas MCP** verificadas y paridad exacta byte a byte entre `.agents/skills/rosgrid-noc-operator/SKILL.md` y `fastapi/src/api/v1/SKILL.md`.

34. **Hito 30.44: Rehabilitación Full-Stack de Karate UI BDD (`133/133`) con Chromium Sidecar CDP, Mock HTTPS/TOFU RouterOS v7 y Corrección de Fuga PubSub en WebSockets (`docs/specs/116_KARATE_UI_E2E_FULLSTACK_CDP_AND_ROUTEROS_MOCK.md`):**
    - **Infraestructura E2E y CDP (`docker-compose.e2e.yml`, `Makefile`, `scripts/e2e/chrome_cdp_proxy.mjs`, `scripts/e2e/SequentialUiTest.java`, `scripts/e2e/mikrotik_mock_server.py`, `scripts/e2e/seed_e2e_db.py`):**
      - Stack efímero de 9 servicios en Compose con Chromium CDP `:9222` (`mcr.microsoft.com/playwright:v1.43.0-jammy`), pestaña keepalive `data:text/html` y cierre explícito de targets residuales antes de crear pestaña limpia `about:blank`, simulador RouterOS v7 (`/rest/*` + huella TLS X.509 SHA-256 TOFU) y sembrado determinista multi-tenant (`isp-demo` / `isp-branch-e2e`).
      - Validación viva mediante `./scripts/make-docker.sh qa-ui-smoke`: **`15 passed, 0 failed`** (`BUILD SUCCESS`).
      - Validación viva en frío mediante `./scripts/make-docker.sh qa-ui`: **`scenarios: 133 | passed: 133 | failed: 0`** (`BUILD SUCCESS`) sobre [`vue3/test/ui_business_flow.feature`](vue3/test/ui_business_flow.feature), con helpers [`auth_session.feature`](vue3/test/auth_session.feature), [`browser_auth.js`](vue3/test/browser_auth.js) y [`totp_rfc6238.js`](vue3/test/totp_rfc6238.js) y paridad exacta en `docs/examples/vue3/test/` (`diff -rq` 0 diferencias).
    - **Corrección Real de Producción y Regresiones Unitarias (`fastapi/src/api/v1/websockets.py`, `fastapi/src/redis_layer/client.py`, `vue3/src/composables/useTabLifecycleCoordinator.unit.ts`, `vue3/src/stores/useFieldOpsStore.unit.ts`):**
      - Mitigación de fuga de conexiones Redis/KeyDB PubSub ante desconexiones WebSocket mediante `_watch_ws_disconnect`, `_cancel_task_quietly`, `_close_ws_pubsub` (`pubsub.aclose()` garantizado), `_cleanup_telemetry_subscription`, `max_connections=256` y `health_check_interval=30` (`MaxConnectionsError = 0` en vivo).
    - **Métricas Vigentes Certificadas (Hito 30.44 / Spec 116):**
      - **Backend (`./scripts/make-docker.sh test-backend`):** **`846 passed, 2 deselected`**, cobertura **`95.08%`** (`20617` sentencias / `1015` sin cubrir), `ruff check` (`0` issues), `ruff format --check` (`205` archivos) y `mypy` (`126` archivos, `0` errores).
      - **Frontend (`./scripts/make-docker.sh test-frontend`):** **`89` archivos / `665 passed`** (`0` fallos), cobertura **`95.08% lines`** / **`95.08% statements`** / `79.61% branches` / `57.56% functions`, `vue-tsc --noEmit` (`0` errores) y `eslint --max-warnings 0` (`0` warnings).
      - **Seguridad y AST:** `./scripts/auditar-infra.sh` (`Trivy HIGH/CRITICAL = 0`), `./scripts/verificar-secretos.sh` (`0` secretos en `356` archivos) y Graphify AST actualizado (`5582` nodos / `19843` aristas backend; `3062` nodos / `5502` aristas frontend).

35. **Hito 30.45: Remediación Integral de Auditoría de Repositorio (Oleada 2) — Seguridad Zero-Trust, Safe Mode 2 Fases, Workers, Infraestructura Non-Root, SBOM Dual y Cierre Documental ([`docs/specs/117_COMPREHENSIVE_REPO_AUDIT_REMEDIATION_WAVE2_SECURITY_SAFEMODE_AND_QA.md`](docs/specs/117_COMPREHENSIVE_REPO_AUDIT_REMEDIATION_WAVE2_SECURITY_SAFEMODE_AND_QA.md)):**
    - **Olas 1, 2, 3 y 4.1 completadas (`Ola 4.2` diferida a `Spec 118`):**
      - **Ola 1 (`6d1d963`):** Endurecimiento WebFig L2 (traversal/parent bypass/flags), bloqueo recursivo en plantillas masivas, `CIS-CORP-8` aleatorio, RBAC *fail-closed*, re-cifrado TOTP AAD, cierre IDOR, lectura `X-Forwarded-For` derecha-a-izquierda, redacción WORM, límite `413` en idempotencia, CSRF y CIDR estricto en Syslog.
      - **Ola 2 (`43e33d9`):** Cierre Step-Up 2FA UI$\leftrightarrow$Backend (`admin_totp_code`), Safe Mode 2 fases determinista (`SafeModeRollbackTriggeredError`), canal Pub/Sub unificado, liberación de sesiones DB antes de I/O en workers, rotación de bóveda en 2 fases, SSRF CGNAT/NAT64 asíncrono, sesiones STIG con heartbeat `NOC_MONITOR` y Lua atómico, erradicación de telemetría sintética y migración de 57 mutaciones Vue 3 a `handleMutationResponse`.
      - **Ola 3 (`aae43a4`):** `GET /metrics` protegido con `ROSGRID_PROMETHEUS_SCRAPE_TOKEN`, `$forwarded_proto` en Nginx, SBOM CycloneDX `1.7` dual, eliminación de 3 scripts obsoletos en `.agents/scripts/`, `lint_test_antipatterns.py` (`0` antipatrones) y validación completa E2E/BDD.
      - **Ola 4.1:** Documentación maestra (`Spec 117`, `06_REFERENCIA...`, `SECURITY.md`, `CONTRIBUTING.md`, `ROADMAP.md`, `CHANGELOG.md`, `docs/examples/**`, `.agents/` y grafos AST raíz/backend/frontend).
    - **Métricas Vigentes Certificadas (Hito 30.45 / Spec 117):**
      - **Backend (`make test-backend`):** **`868 passed`**, cobertura **`95.03%`**; integración PostgreSQL 17 RLS/Alembic (`make qa-integration`): **`2/2 passed`**.
      - **Frontend (`make test-frontend`):** **`90 archivos / 680 passed`**, cobertura **`95.05%`** (`lines`/`statements`, `>= 78%` branches, `>= 55%` functions).
      - **BDD y E2E en Docker Efímero:** Karate API (`fastapi/test/api_test.feature`): **`193/193 passed`** (`~@ignore`); Karate UI (`vue3/test/ui_business_flow.feature`): **`134/134 passed`**; Playwright E2E + Axe WCAG 2.1 AA (`vue3/e2e/`): **`19/19 passed`** (`0` violaciones); Lighthouse CI: **OK** (`Perf >= 0.90`, `A11y >= 0.95`).
      - **Producción Local y Seguridad:** `./scripts/probar-prod-local.sh`: **`29/29 passed`**; `./scripts/auditar-infra.sh` (`Trivy`): **`0 HIGH/CRITICAL`**; SBOM CycloneDX `1.7` (`Trivy 0.76.2`): **`140 pkg:pypi/ + 58 pkg:npm/`**; `verify_no_orphan_api_endpoints.py`: **`0 huérfanos`** sobre `403` rutas; `lint_test_antipatterns.py`: **`0 antipatrones`**; y `./.agents/scripts/certify_task_completion.sh --strict`: **`10/10 PASSED`**.

36. **Auditoría Integral Pre-Producción `v1.3.0` (`M1` Backend + `M2` Frontend + `M3` Documentación/Infra + `E2E` Tier 1–4):**
    - **Backend (`M1` — Alembic `0001..0020`):** **`908 passed`** (`95.03%` cobertura en `src/`), integración PostgreSQL 17 RLS/Alembic **`2/2 passed`**, `ruff`/`mypy --strict` (`143` archivos)/`radon cc` Grado A (`4.79`)/`bandit`/`pip-audit` `0` fallos, y Karate API canónico **`195/195 passed`** (`~@ignore`) + **`149`** escenarios E2E opacos Tier 1–4 (`r1_r2_opaque_audit.feature` + `v130_tier1_4_gaps.feature`).
    - **Frontend (`M2`):** **`93 archivos / 744 passed`**, **`95.68%` Stmts / `95.68%` Lines / `81.66%` Branches / `65.92%` Funcs**, `0` componentes `.vue` huérfanos, paridad `11×30` RBAC FE/BE (`0` alias heredados), Playwright + Axe **`52/52 passed`** (`0` violaciones WCAG 2.1 AA), Lighthouse CI **OK** (`Perf >= 0.90`, `A11y >= 0.95`), y Karate UI BDD **`134/134 passed`** (`@smoke 16/16`).

37. **Endurecimiento Adversarial Tier 5 (`M5`: `L1`–`L8-3`, `G1`–`G37`, `NulByteGuardMiddleware`) y Certificación Final Pre-Release `v1.3.0`:**
    - **Cobertura de Endurecimiento (`fastapi/src/core/nul_guard.py`, `deps.py`, `main.py`, `dispatch_security.py`, `mikrotik/client.py`, `rbac/checker.py`, `schemas/`, `api/v1/`, `services/mcp_tools/approvals.py`):**
      - Neutralización de prefijos repetidos `rest/` y ruta desnuda `rest` en WebFig L2, MCP, Bulk y Approvals (`G19`, `G22`), ordenamiento canónico `NFKC(unquote(...))` (`G21`), validación defensa-en-profundidad de CSV Preview/Commit y escape de scripts RouterOS CLI/Queues (`G20`, `G23`, `G24`, `G26`), verificación de pertenencia FK multi-tenant y mapeo limpio de `IntegrityError` (`G25`, `G28`, `G30`), límites estrictos `int32`/`int64`/enum/longitud/etiquetas y guardia anti-bypass de alias duales (`G27`, `G29`, `G32`, `G34`), IPAM `next-available` saltando `DEPRECATED` + carrera de unicidad (`G31`), verificación de `Router.tenant_id` en Backups/Topología L2 (`G33`), `AUTOFLUSH_BEFORE_AUDIT` + soft-revoke acotado (`G35`, `G36`), y guardia ASGI puro `NulByteGuardMiddleware` + manejador `DBAPIError` devolviendo `HTTP 422` ante `\x00`/`%00`/`\u0000` (`G37`).
    - **Métricas Vigentes Certificadas en Docker Efímero (`Rule Zero`):**
      - **Lint y SAST Backend (`fastapi` `qa-lint`):** `ruff check`, `ruff format --check`, `mypy --strict`, `radon cc` Grado A (`<= 5.0`), `bandit -lll` y `pip-audit` **`0` errores / `0` vulnerabilidades**.
      - **Pruebas Unitarias Backend (`fastapi` `qa-unit`):** **`970 passed, 2 deselected`** (`0` warnings), cobertura **`95.11%`** en `src/`.
      - **Integración Real PG17 + Alembic (`0001..0020`) + RLS (`fastapi` `qa-integration`):** **`2/2 passed`**.
      - **Karate API BDD (`fastapi/test/api_test.feature` + `docs/examples/fastapi/test/api_test.feature`):** **`197/197 passed`** (`0` fallos, incorporando Escenarios `194` y `195` sobre `NulByteGuardMiddleware`).
      - **Validación Local de Producción (`./scripts/probar-prod-local.sh`):** **`29/29 passed`** (`76/76` verificaciones Front-Back, imágenes `local-test` certificadas, logs API/Worker limpios y aislamiento de red verificado).

38. **Actualización de Gobernanza QA 11X `v3.11.0` (Tier `enterprise`), Validación FINOS CALM, Endurecimiento de Scripts y Reparación de Stryker:**
    - **Pilares Enterprise y Compuertas Estáticas (`Rule Zero` en Docker Efímero):**
      - `.qa-11x.json` (`schemaVersion: 3`, `tier: "enterprise"`, `tierConfirmedByUser: true`), [`architecture/rosgrid.calm.json`](architecture/rosgrid.calm.json) validado 100% offline con `@finos/calm-cli --strict` y `validate_calm_architecture(profile="auto"|"generic")` (`6` nodos, `7` relaciones, `6` controles `rosgrid-*`), [`.agents/boundaries.json`](.agents/boundaries.json) (`0` violaciones topológicas en `verify_topological_health.py`), [`docs/adr/0001-record-architecture-decisions.md`](docs/adr/0001-record-architecture-decisions.md) y [`.github/CODEOWNERS`](.github/CODEOWNERS).
      - `koalaman/shellcheck:stable` (`0` alertas en todos los scripts `.sh`), `lint_workflows.py` (`3` workflows sin hallazgos), `lint_docs_gate.py` (`OK`), `lint_test_antipatterns.py` (`0` antipatrones en `419` archivos + Zero-Hardcoded-Pass dict/tuple/negated-skip), `verify_json_no_duplicate_keys.py` (`43` JSON sin duplicados), `./scripts/verificar-secretos.sh` (`0` secretos en `807` archivos rastreados del repositorio + detección de contraseñas con símbolos/puntos, claves JSON/comillas en producción, YAML sin comillas, comentarios en línea, `secret-scan-ignore` estricto y bloqueo canónico de path traversal), `./scripts/auditar-infra.sh` (`QA-CI-ESCAPE-01`, `QA-MAKE-CURDIR-01`, `QA-DOCKER-LOOP-01` y Trivy `0 HIGH/CRITICAL`), y `./.agents/scripts/certify_task_completion.sh --strict` (`10/10 PASSED`).
    - **Regresión Lint y Unitaria en Docker Efímero:**
      - `run_ephemeral_qa(stage="lint")` y `vue-tsc`/`prettier`/`eslint`: **PASSED** (`ruff check`, `ruff format --check`, `mypy --strict`, `vue-tsc --noEmit`, `prettier --check`, `eslint --max-warnings 0`).
      - `run_ephemeral_qa(stage="unit")`: **PASSED** (Backend `pytest` **`970 passed, 2 deselected`** / **`95.20%`** cobertura incluyendo `test_vulnerability_audit_gate.unit.py`; Frontend `vitest` **`93 suites / 744 passed`** / **`>= 95%`** cobertura con `scripts/**` excluido en `vue3/vitest.config.ts`).
    - **Reparación de Stryker Frontend (`vue3/stryker.conf.json`, `vue3/package.json`, `vue3/Makefile`, `vue3/docker-compose.qa.yml`, `vue3/vitest.config.ts`, [`vue3/scripts/qa-ps-shim.sh`](vue3/scripts/qa-ps-shim.sh), [`vue3/scripts/stryker-dynamic-import-ignorer.mjs`](vue3/scripts/stryker-dynamic-import-ignorer.mjs)):**
      - Eliminado el fallo `tree-kill@1.2.2` (`ps --ppid` y `--ppid=`) dentro de `sinfallas/base-node-ionic:26` mediante shim POSIX basado en `/proc/[0-9]*/stat` (inyectado automáticamente desde `pnpm run mutate` y `vue3/Makefile` con passthrough `STRYKER_ARGS`), y cerrado el hallazgo `QA-STRYKER-CFG-01` (`ignoreStatic: true`, `incremental: true`, `ignorePatterns`, exclusiones de pruebas, umbrales `enterprise` `high: 90 / low: 80 / break: 80`, `concurrency: 4` / `cpus: 4.0` / `4g`).
      - Incorporado el plugin `PluginKind.Ignore` (`dynamicImport`) para evitar que `@stryker-mutator/instrumenter@8.7.1` mute los literales de `import('@/...')` (que rompían `vite:import-analysis` y omitían silenciosamente `13` suites / `155` tests): el dry-run offline ejecuta ahora **`744/744` pruebas en `93/93` suites** (`0` suites faltantes) sobre los `6` archivos (`2,162` mutantes instrumentados).
      - **Línea base real medida (diagnóstico de mutación):** ejecución end-to-end verificada en `src/composables/useTelemetryRingBuffer.ts` (`78.41%` MSI: `67` killed, `2` timeout, `19` survived, `0` no cov, `1m42s` vía `./scripts/make-docker.sh qa-mutation STRYKER_ARGS=...`) y `src/utils/security.ts` (`47.98%` MSI: `150` killed, `4` timeout, `131` survived, `36` no cov, `2m11s`), por lo que alcanzar el umbral `enterprise` `>= 80%` en los 6 archivos requiere un frente dedicado de fortalecimiento de pruebas unitarias frontend.

39. **Certificación de Mutación Stryker Frontend >= 80% (Tier `enterprise` — Sin Modificar Código Productivo):**
    - **Refuerzo Exclusivo de las 6 Suites Unitarias Críticas (`*.unit.ts`):** Ampliación de aserciones de frontera, manejo de errores, temporizadores, fallback en memoria, cobertura de constantes top-level en módulo fresco (`vi.resetModules()` + `await import(...)`) y casos negativos en [`httpClient.unit.ts`](vue3/src/api/httpClient.unit.ts), [`vaultRevealModal.unit.ts`](vue3/src/components/inventory/vaultRevealModal.unit.ts), [`useTelemetryRingBuffer.unit.ts`](vue3/src/composables/useTelemetryRingBuffer.unit.ts), [`useAuthStore.unit.ts`](vue3/src/stores/useAuthStore.unit.ts), [`useWebFigStore.unit.ts`](vue3/src/stores/useWebFigStore.unit.ts) y [`security.unit.ts`](vue3/src/utils/security.unit.ts).
    - **Unitarias y Cobertura (`run_ephemeral_qa(stage="unit")`):** **`93 suites / 761 passed`** (`95.37%` cobertura en `vue3`, `970 passed, 2 deselected` en Backend).
    - **Mutación Stryker (`./scripts/make-docker.sh qa-mutation`, umbral `break: 80`):** **`EXIT 0` — `82.41%` MSI global** (`1,463` killed, `8` timeout, `301` survived, `13` no cov, `1` runtime error sobre `2,162` mutantes instrumentados / `376` estáticos ignorados):
      - [`security.ts`](vue3/src/utils/security.ts): `47.98%` $\rightarrow$ **`92.83%`** (`294` killed, `4` timeout, `22` survived, `1` no cov).
      - [`useTelemetryRingBuffer.ts`](vue3/src/composables/useTelemetryRingBuffer.ts): `78.41%` $\rightarrow$ **`89.77%`** (`77` killed, `2` timeout, `9` survived, `0` no cov).
      - [`useWebFigStore.ts`](vue3/src/stores/useWebFigStore.ts): `53.53%` $\rightarrow$ **`87.14%`** (`210` killed, `0` timeout, `31` survived, `0` no cov).
      - [`httpClient.ts`](vue3/src/api/httpClient.ts): `63.11%` $\rightarrow$ **`79.78%`** (`424` killed, `2` timeout, `101` survived, `7` no cov).
      - [`useAuthStore.ts`](vue3/src/stores/useAuthStore.ts): `56.30%` $\rightarrow$ **`77.48%`** (`313` killed, `0` timeout, `87` survived, `4` no cov, `1` runtime error).
      - [`VaultRevealModal.vue`](vue3/src/components/inventory/VaultRevealModal.vue): `50.25%` $\rightarrow$ **`73.60%`** (`145` killed, `0` timeout, `51` survived, `1` no cov).

40. **Evolución Operativa y Ciberseguridad `v1.3.0` (Hito 30.46 — Alertas Configurables de CPU `Alembic 0021`, CIS Benchmark `36` Directivas y Motor CVE CVSS `v4.0`):**
    - **Bloque 1 — Alertas Configurables de CPU y Homologación Multi-Canal (`0021_cpu_alert_thresholds.py`, `zero_metrics_monitor.py`, `health_monitor_worker.py`, `alert_dispatcher_worker.py`, `fleet_metrics.py`, `tenants.py`, `inventory.py`, `RouterInventoryView.vue`, `RouterLiveDashboardView.vue`, `RgFeatureFlagsGrid.vue`, `NotificationChannelsPanel.vue`):**
      - Migración Alembic `0021_cpu_alert_thresholds` verificada en vivo contra PostgreSQL 17 (`tenants.{cpu_warning_threshold_pct,cpu_critical_threshold_pct,cpu_sustained_cycles}` NOT NULL y `routers.{cpu_warning_threshold_pct,cpu_critical_threshold_pct}` NULLABLE + `CHECK` constraints).
      - Histéresis anti-flapping (`max(warning_pct, critical_pct - 5)`), supresión de alertas `HIGH_CPU`/`CPU_RECOVERED` en mantenimiento, alias simétricos de eventos en despachador Telegram/SMTP/Webhook, gauge Prometheus `rosgrid_router_cpu_threshold_percent{level="warning"|"critical"}`, semáforo WCAG 2.1 AA y línea umbral en `<canvas>`.
    - **Bloque 2 — CIS Benchmark `36` Directivas (`16 Base + 10 ISP + 10 CORP`) y Motor CVE NIST NVD v2.0 con CVSS `v4.0` (`cis_catalog.py`, `cis_probes.py`, `cis_evaluator.py`, `cis_hardening.py`, `cve_matcher.py`, `EnterpriseComplianceView.vue`, `FleetCveMatrix.vue`):**
      - Sondas `v7.24+` (`available-from`), exclusión `dynamic=true`, triple MAC-Server, SNMP + `/snmp/community`, exención CHR en `CIS-1.13`, 8 nuevas directivas (`CIS-1.11..1.14`, `CIS-ISP-9..10`, `CIS-CORP-9..10`), evidencia granular sanitizada `evidence[]`, auto-fusión de cachés KeyDB `28 -> 36`, 6 remediadores Safe Mode (omitiendo `CIS-1.12`/`CIS-ISP-10` anti-lockout).
      - Prioridad CVSS `v4.0 -> v3.1 -> v3.0 -> v2.0` + `attack_vector`, parseo resiliente (`7.16.2 (stable)`, CPE `parts[6]` `rc`/`beta`), descarte de cotas de fecha corruptas (`2021-01-04`), sincronización dual NVD persistiendo `unanalyzed_cves` en KeyDB (`rg:system:cve_unanalyzed`) y panel colapsable en UI.
    - **Métricas Vigentes Certificadas en Docker Efímero (`Rule Zero`):**
      - **Linters y Tipos:** `ruff check`, `ruff format --check`, `mypy --strict` (`145` archivos), `vue-tsc --noEmit` y `eslint --max-warnings 0` — **`0` errores / `0` advertencias**.
      - **Backend Unitarias (`pytest --cov=src --cov-fail-under=95`):** **`978 passed, 2 deselected`** (`0` fallos), cobertura **`95.09%`** (`25,878` sentencias / `1,270` sin cubrir).
      - **Integración Real PostgreSQL 17 + Alembic (`0001..0021`) + RLS (`-m integration`):** **`2/2 passed`**.
      - **Frontend Unitarias (`vitest run --coverage`):** **`93 suites / 765 passed`** (`0` fallos), cobertura **`95.31%` statements / `95.31%` lines / `82.58%` branches / `63.48%` functions**.
      - **Mutación Frontend (`Stryker incremental`):** **`EXIT 0` — `82.52%` MSI total / `83.13%` cubierto** (`1,465` killed, `8` timeout, `299` survived, `13` no cov, umbral `break: 80`).
      - **Karate UI BDD Full-Stack (`qa-ui-smoke` con Chromium CDP e imágenes `local-test`):** **`17/17 passed`** (`0` fallos, incluyendo Escenario `134` de umbrales CPU + semáforo Dashboard + 36 directivas CIS, junto al Escenario API `196`, ambos espejados en `docs/examples/`).
      - **Blindaje Anti-Regresión Syslog UDP `5514` (2 Capas):** Prueba de contrato IaC `test_compose_syslog_udp_bind_contract_and_db_isolation` (`41/41` en `test_hito23_cve_and_syslog.unit.py`, validando `ROSGRID_SYSLOG_BIND_IP:-0.0.0.0` y aislamiento de `5432`/`6379` en los 3 `docker-compose*.yml` y `.env.example`), `ShellCheck` `0` alertas en `scripts/probar-prod-local.sh` y sonda viva E2E UDP (`<IP_NO_LOOPBACK>:5514 -> rosgrid_worker_local -> KeyDB syslog:ring`) verificada en `./scripts/probar-prod-local.sh --skip-build` (`29/29` + `76/76` Front-Back).

---

## 6. Certificación del Plan Maestro Olas 1–4 (`v1.3.0` — Base `86c9d71` $\rightarrow$ `e8c989c` + Ola 4 P3)

### 6.1 Compuertas Ya Certificadas en Docker Efímero (Gates 1, 2 y 3)

| Compuerta | Commit Local | Alcance Verificado | Resultados Reales Certificados | Estado |
| :--- | :---: | :--- | :--- | :---: |
| **Gate 1 (Ola 1 — P0)** | `20344cb` | Proxy Nginx/TLS/Syslog `5514`/`5515`, seguridad FastAPI, RouterOS/SafeMode/CIS/CVE/Maker-Checker, STIG Idle + UI P0 | `make -C fastapi qa-lint`, `qa-unit` (**`95.46%`**) y `qa-integration` **PASS**; `make -C vue3 qa-lint` y `qa-unit` (**`95.95%`**) **PASS**; `make build-local` + `probar-prod-local.sh --skip-build` (`5514` y `5515`, `0` cabeceras duplicadas, `0` residuales) **PASS**; `bash -n scripts/instalar-rosgrid.sh` **PASS**. | ✅ **PASS** |
| **Gate 2 (Ola 2 — P1)** | `fa9da93` | Contenedores, Alembic `0022` / `FORCE RLS`, `POLICY_MATRIX`, `MikrotikRestClient`, WS + 10 workers, Leaflet/Canvas reales, PG17/KeyDB/ASGI, Playwright real, Karate, Caos | `fastapi qa-lint` **PASS**; `fastapi qa-unit` (**`1044/1044`**, **`95.32%`**) **PASS**; `fastapi qa-integration` (**`17/17`**: `alembic downgrade base && upgrade head`, `26/26` tablas RLS, KeyDB Lua/PubSub, ASGI WS/Idempotency, WORM) **PASS**; `qa-api-e2e` (**`116/116` + `34/34`**) **PASS**; `qa-chaos` (**`2743` reqs, `0%` fallos**) **PASS**; `vue3 qa-lint` **PASS**; `vue3 qa-unit` (**`97` suites / `822` tests, `95.9%` Lines/Stmts, `82.16%` Branch, `67.01%` Funcs**) **PASS**; `qa-ui` (**`135/135`**) **PASS**; `qa-e2e-real` (**`8/8` Flows 1–8**: 0 mocks API/WS, `.leaflet-pane`/`.leaflet-popup`, 3 `<canvas>` con píxeles no vacíos, CPU spike $\rightarrow$ `webhook-smtp-sink` + WS) **PASS**; 6 validadores estáticos Python **PASS**. | ✅ **PASS** |
| **Gate 3 (Ola 3 — P2)** | `e8c989c` | Hardening scripts Bash/Python, suite BATS + ShellCheck, `Spec 94` (`verify_dropped_columns_not_in_orm()`), `.qa-11x.json`, `rosgrid.calm.json`, `verify_rosgrid_docs_invariants.py`, manuales y `docs/examples/` | `ShellCheck` (**`0` warnings**) + `BATS` (**`29/29 PASS`** en `7` archivos `tests/bats/*.bats`) **PASS**; `pytest` gobernanza/auditoría (**`24/24 PASS`**: `test_agents_scripts.unit.py` `16/16` + `test_vulnerability_audit_gate.unit.py` `8/8`) **PASS**; `Graphify AST` (**`3/3` grafos**) **PASS**; `probar-prod-local.sh --skip-build` (**`19/19`** / `29/29` Front-Back / Syslog UDP `5514`) **PASS**; `certify_task_completion.sh --strict` (**`10/10` sin skips**, incl. `[8/10]` sobre `rosgrid_api_local` `read_only: true`) **PASS**. | ✅ **PASS** |

### 6.2 Inventario Real de Suites Integradas para Ola 4 (`P3`, sobre `e8c989c`)

- **BATS + ShellCheck (`make qa-bats`):** `7` suites en `tests/bats/` (`29` pruebas funcionales) y verificación estática `ShellCheck` sobre todos los `.sh` del repositorio.
- **Backend FastAPI (`fastapi/tests/`):** `88` archivos `*.unit.py`, `5` archivos en `fastapi/tests/integration/` (PG17 RLS `26/26` + Alembic, KeyDB Lua/PubSub, ASGI WebSockets/Idempotency, WORM), `fastapi/tests/governance/test_agents_scripts.unit.py` (`16` pruebas), configuración **`mutmut 3.8.0` acotado** (`make -C fastapi qa-mutation` sobre `src/rbac/*.py`, `src/redis_layer/*.py`, `src/mikrotik/safemode.py`), Karate API (`fastapi/test/api_test.feature`, `fastapi/e2e/*.feature`) y `qa-chaos` (Pumba + Prometheus + Locust).
- **Frontend Vue 3 (`vue3/`):** `97` suites `*.unit.ts` con umbrales **`lines: 95`, `statements: 95`, `branches: 85`, `functions: 80`** (`vue3/vitest.config.ts`), **Stryker incremental ampliado a `12` targets** (`vue3/stryker.conf.json`, umbral `break: 80`), **Lighthouse CI ampliado a `7` rutas** (`vue3/lighthouserc.cjs`), **`5` suites Playwright (`vue3/e2e/*.e2e.ts`)** incluyendo `real_stack_workflows.e2e.ts` (`make qa-e2e-real`, `0` mocks de API/WS) + `@axe-core/playwright`, y Karate UI (`vue3/test/ui_business_flow.feature`).
- **Compuertas AST/Diferenciales en `Makefile`:** `make diff-coverage` (`verify_diff_coverage.py`), `make blast-radius` (`inspect_blast_radius.py`), `make blast-select` (`select_tests_by_blast_radius.py`), `make release-gate` (`release_readiness_gate.py` + `generate_pr_verdict.py`) y `./.agents/scripts/certify_task_completion.sh --strict`.

### 6.3 Compuerta Final Pendiente: Suites Pesadas Restantes de Gate 4 (`qa-verifier`)

> **Nota de Integridad:** Las compuertas principales de Gate 4 ya fueron ejecutadas en Docker efímero junto con Hito 31 (`Spec 119`, ver Sección 7). Permanecen pendientes únicamente las suites pesadas opcionales de mutación y navegador completo:

1. `make -C fastapi qa-mutation`: `mutmut 3.8.0` acotado (`rbac`, `redis_layer`, `safemode`).
2. `make -C vue3 qa-mutation`, `qa-perf`, `qa-e2e`, `qa-bdd`: Stryker `12` targets (`>= 80%` MSI), LHCI `7` rutas, Playwright + Axe y Karate UI.

---

## 7. Certificación del Hito 31 / `Spec 119` — Servidor MCP v2 (`36 Tools`, `12 Prompts`, `4 Resources`)

| Compuerta / Suite Ejecutada en Docker Efímero (`Rule Zero`) | Alcance Verificado | Resultado Real Medido | Estado |
| :--- | :--- | :--- | :---: |
| **Backend Lint & SAST (`fastapi qa-lint`)** | `ruff check`, `ruff format --check`, `mypy --strict` (`151` archivos), `radon cc`, `bandit -lll`, `pip-audit` | `0` errores, `Radon` Grado A (`4.9544`), `0` hallazgos SAST/CVE | ✅ **PASS** |
| **Backend Unitarias (`fastapi qa-unit`)** | `pytest -m 'not integration' --cov=src --cov-fail-under=95` (incl. `test_spec119_mcp_isp_diagnostics.unit.py`) | **`1093 passed, 0 failed`** — cobertura **`95.45%`** | ✅ **PASS** |
| **Integración Real (`fastapi qa-integration`)** | PG17 Alembic `0001..0022` + `26/26` `FORCE RLS`, KeyDB Lua/PubSub, ASGI WS/Idempotency, WORM + `test_mcp_v2_rls_integration.unit.py` (`all_r=False` y `all_r=True`) | **`18/18 passed`** | ✅ **PASS** |
| **Karate API BDD (`fastapi qa-bdd`)** | `fastapi/test/api_test.feature` (+ espejo `docs/examples/`) incl. Escenarios `65`, `181`, `200`, `201`, `202` | **`216/216 passed`** (`0` fallos) | ✅ **PASS** |
| **Karate API E2E (`qa-api-e2e`)** | `r1_r2_opaque_audit.feature` + `v130_tier1_4_gaps.feature` (incl. `T1-V130-F15-01` -> `36 Tools`, `SOP-12`) | **`116/116` + `34/34` passed** | ✅ **PASS** |
| **Frontend Lint & Unit (`vue3 qa-lint` + `qa-unit`)** | `audit:deps`, `vue-tsc --noEmit`, `prettier --check`, `eslint --max-warnings 0`, `vitest --coverage` | **`119 suites / 916 passed`** — **`97.67%` Lines/Stmts, `86.46%` Branches, `85.85%` Funcs** | ✅ **PASS** |
| **ShellCheck & BATS (`qa-bats`)** | Todos los `.sh` + `tests/bats/*.bats` en `sinfallas/base-bash-qa` | **`0` warnings + `29/29 passed`** | ✅ **PASS** |
| **Secretos, Trivy & SBOM** | `verificar-secretos.sh --all`, `auditar-infra.sh` (IaC/FS/imágenes `local-test`), `generar-sbom-cyclonedx.sh` | **`0` secretos (`874` archivos)**, **Trivy `0 HIGH/CRITICAL`**, **SBOM `140 pypi + 58 npm`** | ✅ **PASS** |
| **Producción Local (`probar-prod-local.sh --skip-build`)** | 6 fases sobre imágenes `local-test`, MCP JSON-RPC, Front-Back `29/29`, Syslog UDP `5514`, logs limpios | **`19/19 passed`** (`0` tracebacks) | ✅ **PASS** |
| **AST Graphify & Certificación 11X (`--strict`)** | `actualizar-grafos-graphify.sh --all` + `certify_task_completion.sh --strict` (`CALM`, `boundaries`, Front-Back vivo, docs invariants, roadmap, anti-silo) | **`3/3` grafos AST** + compuerta **`10/10 PASSED`** (`0` skips) | ✅ **PASS** |

---

## 8. Certificación Integral de Flujo 2-CSV y Flota Real Conectada (`local-test-data/` + 7 Routers MikroTik)

> **Higiene de Seguridad:** Los archivos CSV reales con credenciales/IPs de laboratorio viven exclusivamente en `local-test-data/` (excluida en `.gitignore` con permisos `700`). Todas las pruebas versionadas en Git utilizan exclusivamente fixtures sintéticos RFC 5737 (`fake-*`), y la validación contra los CSV locales se ejecuta vía `scripts/validar-flota-csv-completa.py` dentro del stack efímero `docker-compose.prod.local.yml`.

| Compuerta / Suite Ejecutada en Docker Efímero (`Rule Zero`) | Alcance Verificado | Resultado Real Medido | Estado |
| :--- | :--- | :--- | :---: |
| **Backend Lint & SAST (`fastapi qa-lint`)** | `ruff check/format`, `mypy --strict` (`153` archivos), `radon` Grado A (`4.92`), `bandit -lll`, `pip-audit` (`filelock 4.3.3`) | **`0` errores / `0` CVEs** | ✅ **PASS** |
| **Backend Unitarias (`fastapi qa-unit`)** | Suite completa + `test_csv_fleet_and_subscribers_workflow.unit.py` + `test_mcp_router_and_fleet_ops.unit.py` (regresión `INET`, `MultipleResultsFound` Golden Drift, modularización MCP `router_ops`/`fleet_ops` y guardia AST `0 services->api`) | **`1103/1103 passed`**, **`95.47%` cobertura** | ✅ **PASS** |
| **Integración Real (`fastapi qa-integration`)** | PG17 `FORCE RLS` + KeyDB + `test_csv_fleet_subscribers_live_db.unit.py` (2 CSV, propagación entre módulos, WORM `VERIFIED_INTACT`, exportación forense JSON+CSV con `INET` real, 2 Golden Templates mismo rol sin `MultipleResultsFound` y aislamiento Tenant B) | **`19/19 passed`** | ✅ **PASS** |
| **UAT Integral Día-0 + Backups/Drift + Upgrade CHR + UI Interactiva en EVE-NG** | Arranque limpio `--wizard` (`is_bootstrapped=false`) → registro SuperAdmin + enrolamiento 2FA QR + re-login 2FA + Onboarding modal + importación CSV UI `7/7` CHR + `policy=ftp` en `7/7` CHR + Backups `.rsc` reales (`10.5 KB`, dedup SHA-256, Batch Backup, Git Diff `b1→b2`/`b1→LIVE`, Config Drift HTTP `200`, Safe Mode 60s, IPAM, Maintenance, RBAC `SUPPORT_L2` + HTTP `202`, MCP `compare_config_diff`/`check_config_drift` HTTP `200`) + **Upgrade real RouterOS CHR `caps1` (`7.25.1 → 7.25.2`, `18.9 MiB`, reinicio y reconexión `TRUSTED_PINNED`)** + recorrido Chromium interactivo completo (Vault 2FA modal, Umbrales CPU, `<canvas>` telemetría WS, aprobación Maker-Checker 2FA en `/approvals`, Kill-Switch en `/sessions`, `0` HTTP 5xx/502, `0` console/page errors) | **`38/38` UI Interactiva + Upgrade CHR `7.25.2` + `100%` Backups/Drift/MCP** | ✅ **PASS** |
| **Karate API BDD + API E2E + UI CDP + Playwright Real** | `fastapi qa-bdd`, `qa-api-e2e`, `qa-e2e-real` (0 mocks), `qa-ui` (Chromium CDP) | **`216/216`**, **`116+34`**, **`8/8`**, **`136/136 passed`** | ✅ **PASS** |
| **Frontend Lint & Unit + BATS + Trivy** | `vue3 qa-lint`, `vue3 qa-unit`, `qa-bats`, `auditar-infra.sh` | **`119 suites / 916 passed` (`97.67%`)**, **`31/31 BATS` (`0` ShellCheck)**, **Trivy `0 HIGH/CRITICAL`** | ✅ **PASS** |
| **Validación Viva EVE-NG con Mutaciones Reversibles (`validar-flota-csv-completa.py --include-mutations`)** | Importación viva de `local-test-data/{routers,clientes}.csv` (`7/7` routers CHR `ONLINE` + SSL TOFU, `2/2` ONUs + `NAP-NORTE-01`), Vault Step-Up 2FA (`401`/`200` `ttl=30s`), CRUD reversible WebFig L1/L2 (firewall, queues, DNS, scripts, layer2 `.rsc`), aprovisionamiento ISP QoS + cuarentena `AISLADOS_TECNICO` + restauración en `r1`, ciclo Maker-Checker completo (`AWAITING_APPROVAL` -> `APPROVE` 2FA -> `APPROVED_AND_EXECUTED` en `r1` -> reversión), 36 tools/12 SOPs/4 recursos MCP v2 (6 mutantes + guardia PPPoE `404`), exportación forense WORM JSON/CSV, WebSocket (`1991B`) e integridad SHA-256 (`89` registros) | **`196/196 passed` (`0` fallos)** | ✅ **PASS** |
| **E2E Navegador Chromium Real sobre UI Conectada a EVE-NG** | Recorrido real en Chromium headless (`http://localhost:8085`) sobre las `31` rutas operativas: Login + 2FA TOTP, Dashboard, Inventario (`caps1 + r1..r6`), `13` vistas WebFig en `r1`, Mapa FTTH (Leaflet + CSV), Topología L2, IPAM, Field Ops, CIS/Compliance (guardia FTP `502` documentada), CVE, Approvals, Audit WORM + exportación JSON (`44,682 B`) y CSV (`21,117 B`), Wallboard, Bulk Ops, Mantenimiento, Usuarios/RBAC, Sesiones y Tenants | **`36/36 passed` (`0` pageerror / `0` console error / `0` HTTP 5xx inesperados)** | ✅ **PASS** |
| **Smoke Test Oficial Flota Real (`validar-flota-real.py`)** | Syslog (`r1..r3` activos / `r4..r6, caps1` fábrica), CAPsMAN negativa `r4`, Topología L2 (`7` nodos/`12` aristas), IPAM (`7` prefijos), Updates CHR (`caps1` `7.25.1 -> 7.25.2`) | **`5/5 dominios (100% pasado)`** | ✅ **PASS** |
