# Especificación 115: Remediación Integral de Auditoría de Repositorio — Seguridad, Telemetría, Accesibilidad WCAG 2.1 AA y Gobernanza 11X (Hito 30.43)

- **Estado:** COMPLETADA / CERTIFICADA (Hito `30.43` — Estándar QA 11X)
- **Versión Objetivo:** `1.3.0`
- **Alcance:** Arquitectura transversal multi-oleada (`W1-A`, `W1-B`, `W1-C1`, `W1-C2`, `W1-D1`, `W1-D2` y `Wave 2`) sobre Backend FastAPI, Frontend Vue 3, Infraestructura Docker/CI-CD y Enciclopedia Documental (`docs/`).
- **Referencias Cruzadas:** [Índice Maestro](./00_MASTER_INDEX_AND_11X_GOVERNANCE.md), [Spec 113](./113_MCP_ZERO_TRUST_MAKER_CHECKER_28_CIS_FIELD_MAP_AND_DOC_UNIFICATION.md) y [Spec 114](./114_COMPREHENSIVE_SECURITY_WORM_RLS_WCAG_AND_INFRA_REMEDIATION.md).

---

## 1. Contexto y Objetivo Arquitectónico

Tras la auditoría integral previa al cierre de la versión `1.3.0`, se definió el **Plan Maestro del Hito `30.43` (`Spec 115`)** para erradicar hallazgos residuales en cinco dimensiones simultáneas sin introducir regresiones funcionales:

1. **Seguridad de Núcleo Backend y Red MikroTik (`W1-A` / `W1-B`)**
2. **Aislamiento de Memoria, Nginx, PWA y Accesibilidad WCAG 2.1 AA en Frontend (`W1-C1` / `W1-C2`)**
3. **Endurecimiento de Gobernanza DevSecOps, Docker y CI/CD (`W1-D1`)**
4. **Unificación y Veracidad Documental, API REST, Ejemplos y Portabilidad de Enlaces (`W1-D2`)**
5. **Integración, Certificación Efímera Docker y SBOM (`Wave 2`)**

```mermaid
flowchart LR
    subgraph "Oleada 1 (Particiones Paralelas)"
        W1A["W1-A: Core, MikroTik, Workers & DB/RLS/CVE"]
        W1B["W1-B: API v1, MCP, Schemas & Tests"]
        W1C1["W1-C1: Store Isolation, HTTP, Nginx, PWA & E2E"]
        W1C2["W1-C2: Vistas, KeepAlive, WCAG 2.1 AA & i18n"]
        W1D1["W1-D1: Gobernanza 11X, Compose, CI/CD & Scripts"]
        W1D2["W1-D2: Manuales, API Ref, Examples & Specs"]
    end

    subgraph "Oleada 2 (Integración y Certificación)"
        W2["Wave 2: Réplicas BDD/E2E, SBOM v1.3.0, Graphify AST,<br>make lint/test/build-local y Certify 10/10"]
    end

    W1A --> W2
    W1B --> W2
    W1C1 --> W2
    W1C2 --> W2
    W1D1 --> W2
    W1D2 --> W2
```

---

## 2. Remediación de Seguridad Backend, Workers y Base de Datos (`W1-A` y `W1-B`)

### 2.1 Núcleo Criptográfico, Safe Mode y Workers (`W1-A`)
- **Safe Mode Anti-Inyección ([`safemode.py`](../../fastapi/src/mikrotik/safemode.py)):** Validación y neutralización estricta de parámetros al construir comandos de rollback en `/system/scheduler` y `/system/script`.
- **Defensa Anti-SSRF Unificada ([`ssrf.py`](../../fastapi/src/core/ssrf.py)):** Consolidación del filtrado de destinos hacia rangos privados RFC 1918, loopback, link-local, multicast y metadatos cloud, respetando `ROSGRID_OUTBOUND_ALLOWED_CIDRS`.
- **Cadena Forense WORM y Sesiones ([`audit.py`](../../fastapi/src/core/audit.py), [`sessions.py`](../../fastapi/src/redis_layer/sessions.py)):** Reforzamiento de sanitización de secretos en bitácoras y consistencia en los índices efímeros de sesión en KeyDB.
- **Resiliencia de Workers y Diagnóstico ([`vault_rotation_worker.py`](../../fastapi/src/workers/vault_rotation_worker.py), [`health_monitor_worker.py`](../../fastapi/src/workers/health_monitor_worker.py), [`syslog_collector.py`](../../fastapi/src/workers/syslog_collector.py), [`diagnostics_and_siem.py`](../../fastapi/src/services/diagnostics_and_siem.py)):** Endurecimiento de manejo de errores, concurrencia y aislamiento por tenant en tareas asíncronas y reenvío SIEM.
- **Migración RLS/DB y Catálogo CVE:** Evolución de esquema PostgreSQL 17 (migración `0019` planificada en el hito) y depuración del catálogo local de vulnerabilidades ([`cve_catalog_ros.json`](../../fastapi/src/data/cve_catalog_ros.json)).

### 2.2 Endurecimiento de Endpoints API v1, MCP y Pruebas (`W1-B`)
- **Validación de Capas API v1 y RBAC:** Revisión de [`field_ops.py`](../../fastapi/src/api/v1/field_ops.py), [`tenants.py`](../../fastapi/src/api/v1/tenants.py), [`auth.py`](../../fastapi/src/api/v1/auth.py) (`SEC-16`), [`users.py`](../../fastapi/src/api/v1/users.py), [`subscribers.py`](../../fastapi/src/api/v1/subscribers.py), [`websockets.py`](../../fastapi/src/api/v1/websockets.py), [`fleet_metrics.py`](../../fastapi/src/api/v1/fleet_metrics.py) y [`mcp.py`](../../fastapi/src/api/v1/mcp.py), junto con los esquemas Pydantic en [`fastapi/src/schemas/`](../../fastapi/src/schemas).
- **Calidad de Pruebas Anti-Silo:** Erradicación de mocks ciegos en suites unitarias, sincronización de [`api_test.feature`](../../fastapi/test/api_test.feature) y actualización de escenarios de carga en [`locustfile.py`](../../fastapi/locustfile.py).

---

## 3. Remediación Frontend, Aislamiento Multi-Tenant, PWA y WCAG 2.1 AA (`W1-C1` y `W1-C2`)

### 3.1 Núcleo Frontend, Empaquetado Privado, Nginx QA y PWA (`W1-C1`)
- **Empaquetado Privado y Tooling Node 26:** Incorporación de `"private": true` en [`vue3/package.json`](../../vue3/package.json), espacio de trabajo [`vue3/pnpm-workspace.yaml`](../../vue3/pnpm-workspace.yaml), bandera `--max-warnings 0` en ESLint, actualización de [`vue3/.npmrc`](../../vue3/.npmrc) para Node 26 y guía operativa [`vue3/README.md`](../../vue3/README.md).
- **Homologación de Puerto `:8080` en Entorno QA:** Ajuste en [`vue3/docker-compose.qa.yml`](../../vue3/docker-compose.qa.yml) (`8085:8080` en `ui-prod`, `UI_BASE_URL=http://ui-prod:8080` en `karatelabs`, y `:8080` en `nginx-exporter`), [`vue3/lighthouserc.cjs`](../../vue3/lighthouserc.cjs) y [`vue3/playwright.config.ts`](../../vue3/playwright.config.ts) para alinear los servicios QA con el puerto interno no privilegiado `listen 8080;` de [`vue3/nginx/default.conf`](../../vue3/nginx/default.conf).
- **Activos PWA (`UI-11X-03`):** Incorporación de iconos raster `192x192` y `512x512` (`any` y `maskable`) y actualización de [`manifest.webmanifest`](../../vue3/public/manifest.webmanifest) e [`index.html`](../../vue3/index.html) con el token de color `#0B0F19`.
- **Aislamiento RAM Multi-Tenant y Resiliencia HTTP:** Limpieza determinista de stores Pinia en memoria al cerrar sesión o cambiar de tenant, manejo uniforme de Safe Mode / HTTP `202` en [`httpClient.ts`](../../vue3/src/api/httpClient.ts), internacionalización de [`helpCatalog.ts`](../../vue3/src/data/helpCatalog.ts) y cobertura E2E/BDD (`vue3/e2e/`, [`ui_business_flow.feature`](../../vue3/test/ui_business_flow.feature)).

### 3.2 Vistas, Ciclo `<keep-alive>` y Accesibilidad WCAG 2.1 AA (`W1-C2`)
- **Ciclo de Vida `<keep-alive>` en Vistas WebFig:** Mantenimiento de coherencia de estado entre activaciones (`onActivated`) en las 8 vistas WebFig y en `ConfigTemplateEditorModal.vue`.
- **Contraste, Landmarks y Controles:** Ajuste de contraste en [`themes.css`](../../vue3/src/assets/themes.css), verificación de landmarks y etiquetas ARIA WCAG 2.1 AA, botón de refresco manual en [`MaintenanceWindowsView.vue`](../../vue3/src/views/MaintenanceWindowsView.vue) y paridad de claves en `es.json` / `en.json`.

---

## 4. Gobernanza 11X, Infraestructura Docker y CI/CD (`W1-D1`)

- Estandarización de ejecución con `pnpm --frozen-lockfile` en [`vue3/Makefile`](../../vue3/Makefile) y [`Makefile`](../../Makefile) raíz.
- Endurecimiento de [`docker-compose.yml`](../../docker-compose.yml), [`docker-compose.prod.yml`](../../docker-compose.prod.yml), [`docker-compose.prod.local.yml`](../../docker-compose.prod.local.yml), [`fastapi/pyproject.toml`](../../fastapi/pyproject.toml), scripts operativos (`scripts/*.sh`), workflows `.github/workflows/*` y gobernanza de agentes (`.agents/*`, `AGENTS.md`, `SECURITY.md`, `CONTRIBUTING.md`, `commitlint.config.js`).

---

## 5. Unificación Documental, Ejemplos y Portabilidad de Enlaces (`W1-D2`)

1. **Manuales Operativos y de Despliegue (`docs/*.md`):**
   - Corrección de nombres reales de secretos (`ROSGRID_MASTER_VAULT_KEY`, `ROSGRID_JWT_SECRET_KEY`, `ROSGRID_CSRF_HMAC_SECRET`) y puerto web `:8085` (`ROSGRID_WEB_PORT`) en [`MANUAL_ADMINISTRADOR_E_INSTALADOR.md`](../MANUAL_ADMINISTRADOR_E_INSTALADOR.md), [`01_GUIA_DESPLIEGUE_Y_ENTORNO.md`](../01_GUIA_DESPLIEGUE_Y_ENTORNO.md), [`INSTALL.md`](../INSTALL.md), [`05_AUDITORIA_FORENSE_Y_ARQUITECTURA.md`](../05_AUDITORIA_FORENSE_Y_ARQUITECTURA.md) y [`08_PIPELINE_VALIDACION_LOCAL_PRODUCCION.md`](../08_PIPELINE_VALIDACION_LOCAL_PRODUCCION.md).
   - Documentación de puerto `5514/UDP` Syslog (`ROSGRID_SYSLOG_PORT`), `ROSGRID_VERSION_CHECK_ENABLED`, `ROSGRID_GITHUB_RELEASES_API_URL`, `ROSGRID_VERSION_CHECK_INTERVAL_SECONDS`, `ROSGRID_SUBSCRIBER_ICMP_PROBE_ENABLED`, `ROSGRID_BACKGROUND_POLL_INTERVAL_SECONDS`, `ROSGRID_PROMETHEUS_SCRAPE_TOKEN` y parámetros STIG (`ROSGRID_MAX_LOGIN_ATTEMPTS`, `ROSGRID_LOGIN_LOCKOUT_SECONDS`, `ROSGRID_ADMIN_IDLE_TIMEOUT_SECONDS`, `ROSGRID_USER_IDLE_TIMEOUT_SECONDS`, `ROSGRID_PASSWORD_HISTORY_GENERATIONS`, `ROSGRID_REFRESH_TOKEN_GRACE_PERIOD_SECONDS`, `ROSGRID_FORWARDED_ALLOW_IPS`).
   - Actualización de 16 a **19 Feature Flags** en [`03_MANUAL_ADMIN_MULTITENANT_Y_SEGURIDAD.md`](../03_MANUAL_ADMIN_MULTITENANT_Y_SEGURIDAD.md) incorporando los 5 omitidos (`l2_topology_enabled`, `syslog_collector_enabled`, `cve_scanner_enabled`, `prometheus_fleet_exporter_enabled`, `rogue_dhcp_enabled`).
   - Homologación completa de [`06_REFERENCIA_COMPLETA_API_REST_Y_WEBSOCKETS.md`](../06_REFERENCIA_COMPLETA_API_REST_Y_WEBSOCKETS.md): alineación estricta con las rutas reales de `fastapi/src/api/v1/`, renumeración secuencial (`## 1.` a `## 6.`), corrección de erratas y documentación de `POST /api/v1/auth/2fa/confirm-enrollment` y los 4 endpoints `/api/v1/routers/{router_id}/webfig/system/safemode/{status,verify,confirm,rollback}`.
   - Actualización de [`09_PLAN_MAESTRO_PRUEBAS_MANUALES_UAT.md`](../09_PLAN_MAESTRO_PRUEBAS_MANUALES_UAT.md) (`RouterOS v7.13+`, **88 casos UAT** `UAT-01`–`UAT-88`, bloqueo STIG de 3 intentos), [`FAQ.md`](../FAQ.md) y [`RESOURCES.md`](../RESOURCES.md) (**23 herramientas MCP**, **76 verificaciones** front-back, manuales `08`–`13`, specs `00`–`115` y enlaces oficiales `https://manual.mikrotik.com/docs/`).
2. **Plantillas `docs/examples/` y Observabilidad:**
   - Eliminación del volcado accidental `docs/examples/vue3/changelog`.
   - Actualización de `docs/examples/vue3/` a Node 26 (`sinfallas/base-node-ionic:26`), `"private": true`, `pnpm audit --prod`, carpeta `e2e/`, separación de puerto `:8080` sin colisión con `graphify` (`8081:8080`) y corrección de `graphifyy` -> `graphify`.
   - Actualización de `docs/examples/fastapi/` a `version = "1.3.0"`, `requires-python = ">=3.13"`, `zaproxy/zap-stable:latest`, servicios `postgres:17.2-alpine` y `eqalpha/keydb:alpine`, y corrección de `graphifyy` -> `graphify`.
   - Reemplazo del token Bearer hardcodeado en [`prometheus.yml`](../examples/prometheus/prometheus.yml) por `<TU_PROMETHEUS_SCRAPE_TOKEN>`.
   - En [`rosgrid_mikrotik_fleet_dashboard.json`](../examples/grafana/rosgrid_mikrotik_fleet_dashboard.json): variable de plantilla `$tenant_id`, filtros `{tenant_id=~"$tenant_id", identity=~"$router"}` en paneles 1–10 y `increase(rosgrid_router_syslog_critical_events_total{...}[5m])` en el panel 10.
3. **Especificaciones y Archivo Histórico (`docs/specs/**`, `docs/archive/**`):**
   - Actualización de [`00_MASTER_INDEX_AND_11X_GOVERNANCE.md`](./00_MASTER_INDEX_AND_11X_GOVERNANCE.md) a **116 documentos (`00` a `115`)**, alineación exacta de sub-hitos `30.x` con `ROADMAP.md` y `TESTING.md`, y limpieza de referencias a `fastapi/limpieza.sh` y `vue3/limpieza.sh`.
   - Traducción a español de las directivas en [`AI_MASTER_PROMPT.md`](./qa-11x/AI_MASTER_PROMPT.md) y [`ai-integration.md`](./qa-11x/ai-integration.md), retirando stacks inexistentes y corrigiendo `graphifyy`.
   - Conversión de los **346 enlaces absolutos locales no portables** (`file://` con rutas locales del host) a rutas Markdown relativas verificables, reparando los 8 enlaces rotos y las referencias históricas en [`TESTING_HISTORICO.md`](../archive/TESTING_HISTORICO.md).
   - Verificación automatizada dentro de contenedor `sinfallas/base-python-uv:3.15` confirmando cero ocurrencias de prefijos absolutos locales de escritorio en `docs/` y `100%` de enlaces Markdown relativos apuntando a archivos existentes.

---

## 6. Criterios de Aceptación y Compuertas QA 11X (`Wave 2`)

- **Cero enlaces no portables ni rotos en `docs/`:** Verificación automatizada dentro de contenedor `sinfallas/base-python-uv:3.15` confirmando `0` rutas locales no portables y `100%` de enlaces Markdown relativos apuntando a archivos existentes.
- **Suites Completas bajo Regla Cero:** Ejecución en Docker efímero de `make build-local`, `make lint`, `make test` (`845/845` Pytest con **`95.04%`** cobertura; `89/89` suites / `661/661` Vitest con **`95.01%`** lines/statements), regeneración de [`rosgrid-sbom.cdx.json`](../sbom/rosgrid-sbom.cdx.json) (`v1.3.0`), `./scripts/actualizar-grafos-graphify.sh`, `./.agents/scripts/certify_task_completion.sh --strict` (10/10), `certify_11x_gate` y `clean_workspace_11x`.
- **Verificación Viva E2E y Remediación (`PostgreSQL 17` / `KeyDB` / `Karate API` / `Playwright + Axe`):**
  - Integración `PostgreSQL 17.2` + `Alembic` (`0001`–`0019`) + RLS (`-m integration`): **`2/2 passed`** tras corregir [`0019_fk_indexes_and_role_grants.py`](../../fastapi/migrations/versions/0019_fk_indexes_and_role_grants.py) a `REVOKE DELETE ON TABLE tenants FROM rosgrid_app;` (preservando `INSERT` para bootstrap y creación de tenants bajo `SET LOCAL ROLE rosgrid_app`).
  - Infraestructura Compose validada (`docker compose config -q` en los 8 archivos): uso de `eqalpha/keydb:alpine` con `user: "999:1000"` y `1536m` / `--no-dev` en `fastapi/docker-compose.qa.yml`.
  - Karate API BDD en vivo ([`api_test.feature`](../../fastapi/test/api_test.feature)): **`189/189 passed`** (`0 failed`, `@multi_tenant_e2e` actualizado a correos `@rosgrid-qa.net` y códigos `201`/`204`).
  - Playwright E2E + Axe WCAG 2.1 AA en vivo (`vue3/e2e/`): **`10/10 passed`** (`7/7` rutas con 0 violaciones WCAG 2.1 AA tras corregir contraste en `.btn-reject`/`.btn--verify`/`.btn-layer-l2`, subrayado `.footer-link`, `role="application"` en mapa, contenedor `role="log"` en `NocWallboardView.vue` y orden LIFO en `page.route()`).
  - **Bloqueo Estructural Documentado de Karate UI BDD ([`ui_business_flow.feature`](../../vue3/test/ui_business_flow.feature)):** No ejecutable en el entorno actual debido a ausencia de binario Chrome/Chromium en `sinfallas/karatelabs:1.5.1` (y `:latest`), falta de backend/auth activo en `vue3/docker-compose.qa.yml` y deriva de selectores/textos heredados.
