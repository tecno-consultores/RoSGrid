# Especificación 116: Rehabilitación y Modernización Full-Stack de Karate UI BDD (`ui_business_flow.feature`, 133 → 134 Escenarios) con Chromium Sidecar CDP y Simulador HTTPS/TOFU RouterOS v7 (Hito 30.44 / v1.3.0)

- **Estado:** `✅ COMPLETADA / CERTIFICADA (Hito 30.44)`
- **Hito / Versión Objetivo:** `30.44` (`v1.3.0`)
- **Alcance:** Arquitectura E2E Full-Stack en [`docker-compose.e2e.yml`](../../docker-compose.e2e.yml), orquestación local en [`Makefile`](../../Makefile) y [`scripts/make-docker.sh`](../../scripts/make-docker.sh), proxy CDP [`scripts/e2e/chrome_cdp_proxy.mjs`](../../scripts/e2e/chrome_cdp_proxy.mjs), runner secuencial [`scripts/e2e/SequentialUiTest.java`](../../scripts/e2e/SequentialUiTest.java), mock HTTPS/TOFU [`scripts/e2e/mikrotik_mock_server.py`](../../scripts/e2e/mikrotik_mock_server.py), seeder determinista [`scripts/e2e/seed_e2e_db.py`](../../scripts/e2e/seed_e2e_db.py), helpers [`vue3/test/auth_session.feature`](../../vue3/test/auth_session.feature) / [`vue3/test/browser_auth.js`](../../vue3/test/browser_auth.js) / [`vue3/test/totp_rfc6238.js`](../../vue3/test/totp_rfc6238.js), suite canónica [`ui_business_flow.feature`](../../vue3/test/ui_business_flow.feature) (`133/133` en Hito `30.44`, ampliada a `134/134` y `16/16 @smoke` en `v1.3.0`) y espejos exactos en [`docs/examples/vue3/test/`](../examples/vue3/test/).
- **Referencias Cruzadas:** [Índice Maestro](./00_MASTER_INDEX_AND_11X_GOVERNANCE.md) y [Spec 115](./115_COMPREHENSIVE_REPO_AUDIT_REMEDIATION_SECURITY_TELEMETRY_WCAG_AND_GOVERNANCE.md).

---

## 1. Diagnóstico Previo y Objetivo Arquitectónico

Durante la validación en vivo del Hito `30.43` (`Spec 115`), la suite [`vue3/test/ui_business_flow.feature`](../../vue3/test/ui_business_flow.feature) (`133` escenarios) resultó bloqueada (`0/133`) por cuatro causas estructurales combinadas:
1. La imagen `sinfallas/karatelabs:1.5.1` (y `:latest`) únicamente incluye `Java 17` y `Maven`, sin binario `/usr/bin/google-chrome` ni Chromium instalado.
2. El stack [`vue3/docker-compose.qa.yml`](../../vue3/docker-compose.qa.yml) levanta solo Nginx estático (`ui-prod`) sin backend FastAPI, PostgreSQL 17 ni KeyDB detrás de `/api/` y `/ws/`, mientras `125` de los `133` escenarios navegan a rutas protegidas que exigen cookie `HttpOnly` (`rg_at`), sesión activa en KeyDB y token CSRF.
3. Las operaciones WebFig L1/L2, respaldos, actualizaciones y diagnóstico de `RoSGrid` requieren respuestas de RouterOS v7 sobre HTTPS (`/rest/*`) verificadas mediante *Pinning SSL TOFU* (`SHA-256`) en [`MikrotikRestClient`](../../fastapi/src/mikrotik/client.py).
4. Numerosos escenarios arrastran selectores CSS, textos i18n (`es.json`/`en.json`) y flujos de login anteriores al Hito `30.43` (p. ej. incorporación obligatoria del campo `#tenant-slug` y paso 2FA TOTP).

El objetivo de la **Spec 116** es rehabilitar la suite canónica completa hasta **`133/133` escenarios aprobados** sin eliminar cobertura ni debilitar aserciones, usando una topología Docker efímera 100% determinista bajo Regla Cero.

```mermaid
flowchart LR
    DB["rosgrid-e2e-db (postgres:17.2-alpine)"]
    KDB["rosgrid-e2e-redis (eqalpha/keydb:alpine)"]
    MTK["rosgrid-mikrotik-mock (HTTPS :8443 /rest/* + Cert TLS TOFU)"]
    SEED["rosgrid-e2e-seeder (Alembic + Tenants + UUIDs + TOTP + SHA-256)"]
    API["rosgrid-api (sinfallas/rosgrid-backend:local-test)"]
    UI["ui-prod (sinfallas/rosgrid-frontend:local-test Nginx :8080)"]
    CDP["chrome-sidecar (playwright:v1.43.0-jammy Chromium :9222 + Host Proxy)"]
    KUI["karatelabs-ui (sinfallas/karatelabs:1.5.1 parallel=1)"]

    DB --> SEED
    KDB --> SEED
    MTK --> SEED
    SEED --> API
    DB --> API
    KDB --> API
    API -->|"/rest/* HTTPS+TOFU"| MTK
    UI -->|"/api/ /ws/ /health"| API
    KUI -->|"CDP Remoto :9222"| CDP
    CDP -->|"HTTP :8080"| UI
    KUI -->|"callonce Auth API"| API
```

---

## 2. Decisiones Arquitectónicas Acordadas (`/grill-me`)

1. **Alcance de Cobertura (`133/133`):** Mantener [`vue3/test/ui_business_flow.feature`](../../vue3/test/ui_business_flow.feature) como suite UI canónica única (junto al futuro helper `vue3/test/auth_session.feature`, ambos espejados en `docs/examples/vue3/test/`), organizándola mediante etiquetas de dominio (`@smoke`, `@auth`, `@inventory`, `@webfig`, `@operations`, `@noc`, `@enterprise`, `@i18n`) y llevándola al `100%` (`133/133` escenarios en verde).
2. **Motor de Navegador sin Nuevo `Dockerfile`:** Proveer Chromium mediante contenedor sidecar (`chrome-sidecar`) reutilizando la imagen `mcr.microsoft.com/playwright:v1.43.0-jammy` ya disponible en el entorno local (`Chromium 124`), exponiendo *Chrome DevTools Protocol* (`:9222`) con proxy ligero de cabecera `Host` para compatibilidad de red Docker en Chromium 124+ y bandera `--enable-automation` (`navigator.webdriver === true`, manteniendo el renderizado cartográfico determinista sin dependencia de red externa).
3. **Ejecución Secuencial Determinista:** Debido a que CDP compartido opera sobre una única instancia de navegador por sesión de puerto, el runner Karate UI ejecutará los escenarios de manera secuencial (`parallel(1)`) mediante configuración efímera en el contenedor `karatelabs-ui` sin alterar la imagen base `sinfallas/rosgrid-backend:local-test` ni `sinfallas/karatelabs:1.5.1`.
4. **Stack Full-Stack Real + Mock Exclusivo de RouterOS v7:** Conectar la UI contra PostgreSQL 17.2, KeyDB Multi-Hilo y FastAPI real, aislando únicamente las llamadas salientes a dispositivos MikroTik RouterOS v7 (`/rest/*`).
5. **Orquestador Raíz Dedicado e Imágenes Precompiladas:** Definir la topología en un archivo dedicado `docker-compose.e2e.yml` en la raíz del proyecto, manteniendo livianos [`fastapi/docker-compose.qa.yml`](../../fastapi/docker-compose.qa.yml) y [`vue3/docker-compose.qa.yml`](../../vue3/docker-compose.qa.yml). Los servicios `rosgrid-api` y `ui-prod` consumirán directamente las imágenes inmutables locales `sinfallas/rosgrid-backend:local-test` y `sinfallas/rosgrid-frontend:local-test` (generadas por `make build-local`), evitando compilaciones `vue3/dist` en host y riesgos de OOM por `uv sync`.
6. **Autenticación Real vía `callonce` + Limpieza por Escenario:** Crear `vue3/test/auth_session.feature` invocado con `callonce` para autenticar por API (`POST /api/v1/auth/login` + `POST /api/v1/auth/2fa/verify` con secreto TOTP determinista del usuario `SUPERADMIN_GLOBAL` sembrado), inyectar las cookies reales de sesión (`rg_at`, `rg_csrf`) y el estado mínimo en `localStorage`, restableciendo idioma (`es`), tema (`dark`) y borrando sesión en los escenarios explícitos de `/login`.
7. **Simulador HTTPS/TOFU RouterOS v7 (`rosgrid-mikrotik-mock`):** Micro-servicio Python ligero sobre `sinfallas/rosgrid-backend:local-test` (`Uvicorn` + `FastAPI`) que genera al arrancar un certificado TLS X.509 efímero con `cryptography` y expone su huella `SHA-256` DER al servicio `rosgrid-e2e-seeder`. Proveerá respuestas realistas de `/rest/system/*`, `/rest/interface/*`, `/rest/ip/*`, `/rest/routing/*`, `/rest/ppp/*`, `/rest/queue/*`, `/rest/file*` y `/rest/ping`.
8. **Seeder Determinista de Datos QA (`rosgrid-e2e-seeder`):** Ejecutar `alembic upgrade head` y sembrar las entidades y UUIDs fijos requeridos por los `133` escenarios:
   - `01928000-0000-7000-8000-000000000001` y `01928900-aaaa-7bbb-8ccc-111122223333` (routers principales vinculados al mock HTTPS con `ssl_cert_sha256` exacto y `ssl_trust_status = TRUSTED_PINNED`).
   - `00000000-0000-0000-0000-000000000001` (tenant/entidad base compatible con escenarios heredados).
   - `a2388bbf-f35e-46d0-9626-e4e111757f1a` (router/recurso específico referenciado en escenarios de cumplimiento/flujo).
   - Usuarios RBAC (`SUPERADMIN_GLOBAL`, `TENANT_ADMIN`, `FIELD_TECH`), routers (incluyendo `CCR2004`), cajas NAP, abonados FTTH, prefijos IPAM, respaldos, plantillas Golden Config, aprobaciones Maker-Checker pendientes y alertas CVE.
9. **Integración en `Makefile` (Solo Local):** Incorporar únicamente los objetivos locales `make qa-ui-smoke` (`-Dkarate.options="--tags @smoke"`) y `make qa-ui` (`133/133` escenarios completos), ambos compatibles con `./scripts/make-docker.sh`. No se agregan workflows E2E en `.github/workflows/` durante este hito.
10. **Política de Implementación y Pausa por Aprobación:** Esta especificación registra el diseño consensuado previo a editar código. La ejecución de las sub-fases comenzará tras aprobación explícita del usuario.

---

## 3. Plan de Implementación por Sub-Fases (Hito `30.44`)

- **30.44.1 Infraestructura Compose Full-Stack y Sidecar CDP (`docker-compose.e2e.yml`, `Makefile`):**
  - Crear `docker-compose.e2e.yml` con políticas no-root, `no-new-privileges`, `cap_drop: [ALL]` (permisos estrictos necesarios en PG17 y `999:1000` en `eqalpha/keydb:alpine`), `chrome-sidecar` (`mcr.microsoft.com/playwright:v1.43.0-jammy` en `:9222` con `shm_size: 1gb` y proxy `Host`) y runner `karatelabs-ui` (`parallel(1)`).
  - Añadir `qa-ui-smoke` y `qa-ui` en [`Makefile`](../../Makefile) con ciclo `up` -> `run` -> `down -v`.
- **30.44.2 Simulador HTTPS/TOFU RouterOS v7 y Seeder Multi-Tenant (`scripts/e2e/`):**
  - Implementar micro-servicio mock `/rest/*` (`TLS` + `SHA-256` compartido) e idempotente seeder SQLAlchemy/Alembic con todos los UUIDs y registros esperados por la suite.
- **30.44.3 Helper de Sesión Real y Reparación Completa de Selectores/Textos (`vue3/test/auth_session.feature`, `vue3/test/ui_business_flow.feature`):**
  - Implementar `vue3/test/auth_session.feature` (`callonce` API + inyección real de sesión), actualizar el driver Karate al `chrome-sidecar` CDP remoto, etiquetar todos los escenarios (`@smoke` y dominios) y alinear los `133` escenarios con el DOM, i18n y contratos reales sin rebajar aserciones.
  - Sincronizar réplicas exactas en `docs/examples/vue3/test/`.
- **30.44.4 Validación Full-Stack `133/133`, Regresiones Unitarias y Certificación 11X:**
  - Ejecutar `make build-local`, `make qa-ui-smoke`, `make qa-ui` (`133 passed, 0 failed`), suites unitarias completas (`>= 95%` cobertura en backend y frontend si hubo fixes en aplicación), `make lint`, actualización Graphify AST, `TESTING.md`, `CHANGELOG.md`, `ROADMAP.md` y `./.agents/scripts/certify_task_completion.sh --strict` (`10/10`).

---

## 4. Criterios de Aceptación (Compuertas 11X)

- `make qa-ui` ejecuta contra el stack real (`PG17` + `KeyDB` + `FastAPI` + `Nginx` + `Mock HTTPS RouterOS v7` + `Chromium Sidecar CDP`) con resultado **`scenarios: 133 | passed: 133 | failed: 0`** y `BUILD SUCCESS`.
- Paridad exacta entre `vue3/test/` y `docs/examples/vue3/test/`.
- Cobertura unitaria Backend y Frontend mantenida `>= 95%` (si durante la corrida emergen bugs reales en `fastapi/src/` o `vue3/src/`, se corrigen con prueba unitaria de regresión y reconstrucción `make build-local`).
- Cero archivos `root:root` ni temporales en el host tras finalizar `make qa-ui`, y compuerta `./.agents/scripts/certify_task_completion.sh --strict` en `10/10`.

---

## 5. Registro de Implementación y Resultados Certificados (Hito 30.44)

1. **Infraestructura E2E y Aislamiento CDP ([`docker-compose.e2e.yml`](../../docker-compose.e2e.yml), [`scripts/e2e/chrome_cdp_proxy.mjs`](../../scripts/e2e/chrome_cdp_proxy.mjs), [`scripts/e2e/SequentialUiTest.java`](../../scripts/e2e/SequentialUiTest.java)):**
   - Orquestación completa de 9 servicios en Compose (`rosgrid-e2e-db`, `rosgrid-e2e-redis`, `mikrotik-mock`, `e2e-shared-init`, `rosgrid-e2e-seeder`, `rosgrid-api`, `ui-prod`, `chrome-sidecar` y runner `karatelabs-ui` secuencial `parallel(1)`), integrada en [`Makefile`](../../Makefile) (`qa-ui-smoke` y `qa-ui`) y compatible con `./scripts/make-docker.sh`.
   - Pestaña keepalive `data:text/html` y sanitización activa en `ensureFreshTargetAndFilter` (cierra targets `page` residuales de `DevToolsDriver.quit()` y crea siempre un target limpio `about:blank`), eliminando la condición de carrera HTTP `500`/cuelgue en `Page.enable`.
2. **Simulador RouterOS v7 (`/rest/*`), Seeder Multi-Tenant y Helpers de Sesión:**
   - [`scripts/e2e/mikrotik_mock_server.py`](../../scripts/e2e/mikrotik_mock_server.py): soporte completo para sub-tablas `/rest/*` y huella TLS X.509 SHA-256 exportada para pinning TOFU.
   - [`scripts/e2e/seed_e2e_db.py`](../../scripts/e2e/seed_e2e_db.py): sembrado idempotente PostgreSQL 17.2 + KeyDB (`isp-demo` `00000000-0000-0000-0000-000000000001`, segundo tenant `isp-branch-e2e`, routers con `https://mikrotik-mock-1..4`, plantillas iniciales, NAPs, abonados y políticas/directivas).
   - [`vue3/test/auth_session.feature`](../../vue3/test/auth_session.feature), [`vue3/test/browser_auth.js`](../../vue3/test/browser_auth.js) y [`vue3/test/totp_rfc6238.js`](../../vue3/test/totp_rfc6238.js): autenticación real Paso 1 + 2FA TOTP RFC 6238 vía `callonce`, preservación de cookies rotadas (`auth`) y modos dedicados `unauth`/`clear` para escenarios `/login`.
3. **Corrección Real en Producción — Fuga de Conexiones KeyDB PubSub al Desconectar WebSockets ([`fastapi/src/api/v1/websockets.py`](../../fastapi/src/api/v1/websockets.py), [`fastapi/src/redis_layer/client.py`](../../fastapi/src/redis_layer/client.py)):**
   - Bajo las 133 sesiones secuenciales E2E emergió un agotamiento real del pool Redis/KeyDB (`MaxConnectionsError`) porque las corrutinas WebSocket (`_watch_ws_disconnect`) no cerraban determinísticamente `pubsub.aclose()` ante desconexiones abruptas ni desacoplaban la espera de lectura del socket.
   - Se incorporaron `_watch_ws_disconnect`, `_cancel_task_quietly`, `_close_ws_pubsub` y `_cleanup_telemetry_subscription` (cierre garantizado en `finally` con `aclose()` sin advertencias de deprecación), incremento de `max_connections=256` y `health_check_interval=30` en `client.py`, y prueba unitaria dedicada en [`test_websockets_and_workers_full.unit.py`](../../fastapi/tests/api/test_websockets_and_workers_full.unit.py), reduciendo `MaxConnectionsError` en vivo a `0`.
4. **Métricas Certificadas:**
   - `diff -rq vue3/test docs/examples/vue3/test`: **0 diferencias** (paridad exacta).
   - `./scripts/make-docker.sh qa-ui-smoke`: **`scenarios: 15 | passed: 15 | failed: 0`** (`BUILD SUCCESS`, ampliado a **`16/16 @smoke`** en `v1.3.0`).
   - `./scripts/make-docker.sh qa-ui` (en frío): **`scenarios: 133 | passed: 133 | failed: 0`** (`BUILD SUCCESS`, ampliado a **`134/134`** en `v1.3.0`).
   - `./scripts/make-docker.sh test-backend`: **`846 passed, 2 deselected`**, cobertura **`95.08%`**.
   - `./scripts/make-docker.sh test-frontend`: **`89` archivos / `665` tests**, cobertura **`95.08% lines` / `95.08% statements`** (`79.61% branches`, `57.56% functions`).
   - `./scripts/make-docker.sh lint`, `./scripts/auditar-infra.sh` (`HIGH/CRITICAL = 0`), `./scripts/verificar-secretos.sh` (`0` secretos en `356` archivos) y Graphify AST (`5582` nodos backend, `3062` nodos frontend): **100% PASSED**.
