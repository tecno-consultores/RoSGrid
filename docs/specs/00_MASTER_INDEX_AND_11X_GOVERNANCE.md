# 00 — ÍNDICE MAESTRO, GOBERNANZA ARQUITECTÓNICA Y ESTÁNDAR 11X (RoSGrid)

> **[DIRECTIVA DE SISTEMA PARA AGENTES DE IA / ANTIGRAVITY]:** Actúa como un Principal Systems Architect, Staff Backend/Frontend Engineer y Staff QA Automation Engineer. Lee, analiza y aplica de forma estricta e innegociable todas las especificaciones contenidas en esta enciclopedia documental de 120 archivos ubicada en `docs/specs/` (specs 00 a 119) y sus 8 anexos en `docs/specs/qa-11x/` para construir **RoSGrid**: Plataforma Centralizada Multi-Tenant de Gestión Técnica y Operativa para Flotas MikroTik RouterOS v7+. Procesa la lógica al máximo nivel de razonamiento técnico y genera todo el código, comentarios, commits y documentación en **Español**.

---

## 1. Identidad del Proyecto y Licencia Legal

* **Nombre Oficial del Sistema:** `RoSGrid`
* **Propósito:** Consola web centralizada Multi-Tenant de alta seguridad que permite administrar, diagnosticar, auditar, respaldar y operar flotas de routers MikroTik con **RouterOS v7.13+** exclusivamente a través de su **REST API nativa sobre HTTPS (`/rest/*`)**, replicando la capacidad técnica de WebFig/WinBox sin almacenar métricas históricas en base de datos ni incluir módulos de facturación, e incorporando un conector **MCP Protegido (`/api/v1/mcp`)** para agentes IA (`Hermes Agent`, `Claude`).
* **Licencia Obligatoria:** **GNU General Public License v3.0 (`GPL-3.0-only`)**.
  * Todo archivo de código fuente (`.py`, `.ts`, `.vue`, `.sh`, `Dockerfile`) DEBE incluir el encabezado SPDX estándar en sus primeras líneas:

    ~~~text
    # SPDX-License-Identifier: GPL-3.0-only
    # Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
    ~~~

  * Debe existir un archivo `LICENSE` en la raíz del repositorio con el texto íntegro de la licencia GPLv3.

---

## 2. Leyes Innegociables de Infraestructura y Calidad (Estándar 11X)

Antigravity tiene **estrictamente prohibido** violar cualquiera de los siguientes 10 mandamientos arquitectónicos:

1. **Imágenes Oficiales Inmutables en QA y Empaquetado Multi-Stage de Producción:**
   * Queda prohibido usar la directiva `build:` dentro de `fastapi/docker-compose.qa.yml` y `vue3/docker-compose.qa.yml`.
   * Toda ejecución de desarrollo y pruebas QA DEBE consumir las imágenes oficiales inmutables `sinfallas/base-python-uv:3.15` (Backend FastAPI) y `sinfallas/base-node-ionic:26` + `nginx:alpine` (Frontend Vue 3), junto con los sidecars oficiales (`postgres:17-alpine`, `eqalpha/keydb:alpine` Multi-Hilo por defecto o `DragonflyDB` en alta escala, `sinfallas/karatelabs:latest`, `zaproxy/zap-stable:latest`, `gaiaadm/pumba:latest`, `prom/prometheus:latest`, `sinfallas/remote-graphify:latest`).
   * Para distribución en producción hacia Docker Hub, se utilizan `fastapi/Dockerfile`, `vue3/Dockerfile`, `docker-compose.prod.yml` y `build.sh` generando `sinfallas/rosgrid-backend:latest` y `sinfallas/rosgrid-frontend:latest` con usuario sin privilegios (`non-root`).
2. **Cero Instalaciones en el Host:**
   * Prohibido ejecutar `pip install`, `uv sync`, `npm install` o `pnpm install` directamente en el sistema operativo anfitrión. Todo se ejecuta de manera efímera dentro de contenedores usando las metas de los `Makefile` (`make qa-lint`, `make qa-unit`, `make qa-mutation`, `make qa-all`) y volúmenes nombrados de caché (`uv-cache` y `pnpm-store`).
3. **Cero Almacenamiento de Métricas Históricas en Base de Datos (Zero-Metrics Storage):**
   * PostgreSQL **JAMÁS** almacenará series temporales de CPU, RAM, temperatura, voltaje ni tráfico de interfaces.
   * Las gráficas de recursos y tráfico funcionan **100% en vivo y en memoria RAM** (estilo WinBox): mientras un operador tiene abierta la consola del router, FastAPI hace streaming por WebSocket y Vue 3 acumula los puntos en un `TelemetryRingBuffer` (`shallowRef` + `<canvas>` 2D) en memoria de la pestaña. Al salir del router, las gráficas se reinician.
   * El monitoreo en segundo plano para alertas utiliza una **Máquina de Estados Efímera en KeyDB** (~200 bytes por router actualizados mediante `pipeline()`) que solo evalúa transiciones de estado (`ONLINE` <-> `OFFLINE` o umbral sostenido) sin escribir historial en disco.
4. **Cero Gestión de Conectividad de Red Subyacente y Cero Terminal CLI/SSH Libre:**
   * RoSGrid asume que el administrador de infraestructura ya garantizó la alcanzabilidad IP/enrutamiento entre el contenedor del backend y la IP/URL de la API REST de cada MikroTik.
   * Por diseño de seguridad (ADR), RoSGrid omite deliberadamente terminales interactivas SSH/Telnet/CLI libres para preservar el aislamiento *Split-Credential*, el *Maker-Checker*, el *Safe Mode* y la bitácora inmutable WORM.
5. **Uso de Graphify (En Docker) y Lectura Proactiva de Configuraciones:**
   * Al cerrar la arquitectura de Backend y Frontend, el agente DEBE ejecutar el perfil `--profile graphify` en Docker para generar `fastapi/graphify-out/GRAPH_REPORT.md` y `vue3/graphify-out/GRAPH_REPORT.md`, usándolos como fuente de verdad para la documentación en `docs/` y la certificación QA.
6. **Protocolo de Inicialización y Fusión Quirúrgica No Destructiva desde `docs/examples/`:**
   * En las carpetas `docs/examples/fastapi/` y `docs/examples/vue3/` residen las plantillas originales y archivos `.example` del Estándar 11X. **Trátalos como referencia de solo lectura (no los modifiques ni los elimines).**
   * Al inicializar o auditar los directorios reales `./fastapi/` y `./vue3/` en la raíz del proyecto, une las herramientas de QA 11X con las dependencias de negocio de RoSGrid.
7. **Umbrales de Rechazo Automático ("Fail & Forbid"):**
   * **Cobertura Unitaria:** Mínimo **95%** obligatorio tanto en Backend (`pytest-cov --cov-fail-under=95`) como en Frontend (`Vitest v8` con `95%` en `lines` y `statements`, `78%` en `branches` y `55%` en `functions`).
   * **Complejidad Ciclomática y Deuda Técnica:** En Python (`radon cc --min C` debe dar vacío y `radon mi --min B` debe ser grado `A`, con funciones `CC <= 5`); en Vue 3/TS (`eslint-plugin-sonarjs` sin funciones cognitivamente complejas).
   * **Pruebas de Mutación:** `mutmut` (Backend) y `Stryker` (Frontend) deben ejecutarse sin mutantes sobrevivientes en lógica crítica.
   * **Rendimiento y Accesibilidad UI:** Lighthouse CI (`performance >= 0.90`, `accessibility >= 0.95`, `best-practices >= 0.90`, `seo >= 0.90`) y `@axe-core/playwright` con **0 violaciones WCAG 2.1 A/AA**.
8. **Fronteras Estrictas de Archivos de Prueba (Tool Boundaries):**
   * Pruebas unitarias Backend: `fastapi/tests/**/*.unit.py` o `fastapi/tests/**/*.spec.py` (100% aisladas con `pytest-mock`, prohibido tocar red, Postgres, KeyDB o MikroTik real).
   * Pruebas unitarias Frontend: `vue3/src/**/*.unit.ts` o `vue3/src/**/*.spec.ts` (100% aisladas en `jsdom` con mocks).
   * Pruebas E2E y Accesibilidad Frontend: `vue3/e2e/**/*.e2e.ts` (ejecutadas exclusivamente por Playwright contra `http://ui-prod:8080`).
   * Pruebas BDD Caja Negra: `fastapi/test/*.feature` y `vue3/test/*.feature` (ejecutadas por `sinfallas/karatelabs:latest`).
9. **Observabilidad y Hardening de Producción desde el Primer Commit:**
   * `fastapi/src/main.py` DEBE exponer `/metrics` usando `prometheus-fastapi-instrumentator`, usar `ORJSONResponse` por defecto y desactivar Swagger/ReDoc/OpenAPI cuando `ROSGRID_ENV == "production"`.
   * `vue3/` en Nginx (`ui-prod`) DEBE exponer `/stub_status` para `nginx/nginx-prometheus-exporter`.
10. **Bitácora Viva (`TESTING.md`) y Gobernanza Git (`Lefthook` + `Commitlint` + `Trivy`):**
    * Cada fase de certificación actualiza `TESTING.md`.
    * Todo commit debe seguir Conventional Commits en minúscula con longitud de cabecera `<= 72` caracteres.

---

## 3. Estructura Oficial del Monorepo RoSGrid

~~~text
rosgrid/
├── LICENSE                                  # Texto íntegro GPLv3
├── README.md                                # Documentación general del proyecto RoSGrid y ADR de seguridad
├── SECURITY.md                              # Política de seguridad, criptografía y reporte de vulnerabilidades
├── CONTRIBUTING.md                          # Guía de contribución y umbrales del estándar QA 11X
├── CODE_OF_CONDUCT.md                       # Código de conducta (Contributor Covenant v2.1)
├── CHANGELOG.md                             # Historial de versiones (Keep a Changelog / SemVer)
├── ROADMAP.md                               # Hoja de ruta granular de los Hitos 0 al 31 (archivo histórico en docs/archive/)
├── TESTING.md                               # Bitácora Viva 11X global (flujos cubiertos y comandos)
├── docker-compose.yml                       # Orquestador local / laboratorio EVE-NG (con KeyDB Multi-Hilo)
├── docker-compose.prod.yml                  # Orquestador de producción (Imágenes oficiales en Docker Hub)
├── .env.example                             # Plantilla de variables de entorno (Cero secretos reales)
├── .gitignore                               # Reglas globales de exclusión
├── commitlint.config.js                     # Reglas de Conventional Commits (Estándar 11X)
├── lefthook.yml                             # Barrera Pre-commit, Commit-msg y Pre-push
│
├── scripts/                                 # Scripts de compilación, instalación, AST, QA y utilidades (13 archivos + e2e/)
│   ├── actualizar-grafos-graphify.sh        # Extracción y actualización incremental de grafos AST Graphify
│   ├── auditar-infra.sh                     # Escáner efímero Trivy IaC + FS (CRITICAL/HIGH = Exit 1)
│   ├── auditar-pagespeed.sh                 # Auditoría automatizada de Core Web Vitals / PageSpeed Insights
│   ├── build.sh                             # Script multi-arquitectura buildx para publicación en Docker Hub
│   ├── e2e/                                 # Arneses Java/Node/Python para E2E CDP + RouterOS Mock
│   ├── generar-sbom-cyclonedx.sh            # Generador SBOM CycloneDX 1.7 con Trivy en docs/sbom/
│   ├── instalar-hooks.sh                    # Instalador de hooks Git (Lefthook) bajo Regla Cero
│   ├── instalar-rosgrid.sh                  # Asistente de instalación No-Root para RoSGrid v1.4.1
│   ├── limpieza.sh                          # Limpieza y purga unificada de cachés, temporales y contenedores
│   ├── make-docker.sh                       # Wrapper de objetivos Makefile dentro de Docker efímero (DooD)
│   ├── probar-prod-local.sh                 # Pipeline de validación de producción local en 6 fases
│   ├── validar-flota-real.py                # Guardrail smoke E2E multi-dominio (Syslog, NetFlow, BGP/MPLS, Auth)
│   ├── ver-mapa-arquitectura.sh             # Apertura rápida de mapas interactivos AST (graphify-out/)
│   └── verificar-secretos.sh                # Detección preventiva de credenciales y secretos hardcodeados
│
├── docs/                                    # DOCUMENTACIÓN OFICIAL DE ROSGRID
│   ├── MANUAL_ADMINISTRADOR_E_INSTALADOR.md # Manual integral para Administradores/Instaladores (PDF-ready + Mermaid)
│   ├── MANUAL_USUARIO_Y_OPERADOR_NOC.md     # Manual integral para Usuarios y Operadores NOC (PDF-ready + Mermaid)
│   ├── INSTALL.md                           # Guía paso a paso de instalación, KeyDB vs DragonflyDB y MikroTik
│   ├── FAQ.md                               # Preguntas frecuentes técnicas y operativas
│   ├── RESOURCES.md                         # Catálogo de recursos, imágenes Docker y RFCs
│   ├── archive/                             # Archivo histórico de hitos cerrados (ROADMAP_HITOS_00-29.md, TESTING_HISTORICO.md)
│   ├── specs/                               # PLANOS ARQUITECTÓNICOS Y REGLAS PARA ANTIGRAVITY (00..119 y qa-11x/)
│   │   └── qa-11x/                          # Anexos del estándar QA 11X (8 documentos: AI_MASTER_PROMPT, ARCHITECTURE_C4, FAQ, SECURITY, ai-integration, ci-cd-pipelines, docker-troubleshooting, qa-philosophy)
│   ├── examples/                            # PLANTILLAS BASE 11X Y RÉPLICAS DE REFERENCIA
│   │   ├── fastapi/                         # Archivos .example, README.md y compose base de FastAPI
│   │   ├── vue3/                            # Archivos .example, README.md y compose base de Vue 3
│   │   ├── prometheus/                      # Plantillas prometheus.yml y alertas Alertmanager
│   │   └── grafana/                         # Tablero JSON de flota MikroTik para Grafana
│   ├── 01_GUIA_DESPLIEGUE_Y_ENTORNO.md
│   ├── 02_PREPARACION_MIKROTIK_ROUTEROS_V7.md
│   ├── 03_MANUAL_ADMIN_MULTITENANT_Y_SEGURIDAD.md
│   ├── 04_MANUAL_OPERATIVO_WEBFIG_NOC_Y_BACKUPS.md
│   ├── 05_AUDITORIA_FORENSE_Y_ARQUITECTURA.md
│   ├── 06_REFERENCIA_COMPLETA_API_REST_Y_WEBSOCKETS.md
│   ├── 07_GUIA_INTEGRACION_IA_MCP_HERMES_Y_CLAUDE.md
│   ├── 08_PIPELINE_VALIDACION_LOCAL_PRODUCCION.md
│   ├── 09_PLAN_MAESTRO_PRUEBAS_MANUALES_UAT.md
│   ├── 10_REPORTE_INVESTIGACION_PYTHON_3_15.md
│   ├── 11_REPORTE_INVESTIGACION_NODE_26.md
│   ├── 12_DISENO_TOPOLOGIA_L2_SYSLOG_Y_AUTOMATIZACION.md
│   └── 13_MANUAL_MAPA_RED_BIMODAL_Y_OPERACIONES_CAMPO.md
│
├── fastapi/                                 # ECOSISTEMA BACKEND REAL (Python 3.15 + FastAPI + SQLAlchemy 2.0)
│   ├── Dockerfile                           # Imagen multi-stage no-root para sinfallas/rosgrid-backend
│   ├── docker-compose.qa.yml                # Orquestador efímero 11X para Backend (con KeyDB)
│   ├── Makefile                             # Comandos: qa-lint, qa-unit, qa-mutation, qa-all, clean-cache
│   ├── pyproject.toml                       # Dependencias de producción (uvloop, httptools) + QA 11X
│   ├── tox.ini                              # Matriz de validación y Radon (CC < C, MI >= B)
│   ├── alembic.ini                          # Configuración de migraciones PostgreSQL
│   ├── locustfile.py                        # Pruebas de estrés y caos para RoSGrid
│   ├── scripts/
│   │   └── entrypoint.sh                    # Arranque con pg_advisory_lock + alembic upgrade head + uvicorn (uvloop)
│   ├── migrations/                          # Versiones de esquema Alembic (RLS + WORM + BRIN)
│   ├── src/
│   │   ├── main.py                          # App FastAPI (JSONResponse) + /metrics + Swagger Off en prod
│   │   ├── core/                            # Config, Seguridad, Criptografía AES-256-GCM, CSRF, TOTP, Auditoría
│   │   ├── db/                              # Engine Async SQLAlchemy, Sesión, Contexto RLS Multi-Tenant
│   │   ├── redis_layer/                     # Cliente KeyDB/RESP, Idempotencia, Sesiones Kill-Switch, Pipelines Monitor
│   │   ├── models/                          # Modelos declarativos SQLAlchemy 2.0 (27 tablas: tenants + 26 con RLS incl. tenant_rbac_role_overrides en Alembic 0022)
│   │   ├── schemas/                         # Esquemas Pydantic v2 estrictos (incluyendo mcp.py JSON-RPC 2.0)
│   │   ├── rbac/                            # Matriz de 11 roles, permisos por router e interceptor Maker-Checker
│   │   ├── mikrotik/                        # Conector REST v7 (httpx Keep-Alive TLS), TOFU SSL, Safe Mode Scheduler
│   │   ├── data/                            # Catálogo local soberano de CVEs RouterOS (cve_catalog_ros.json)
│   │   ├── services/                        # Servicios de dominio (cve_matcher, diagnostic_governor, diagnostics_and_siem, network_events, poe_aware_upgrade, telemetry_multiplexer, topology_l2)
│   │   ├── api/                             # Routers FastAPI (Auth, Inventory, Vault, WebFig L1/L2, Ops, WS, MCP)
│   │   └── workers/                         # Tareas asíncronas (Backups, Diff, Monitor Cero-Métricas, Alertas)
│   ├── tests/                               # Suite Unitaria Aislada (*.unit.py)
│   └── test/                                # Suite BDD Caja Negra (Karate Labs *.feature)
│
└── vue3/                                    # ECOSISTEMA FRONTEND REAL (Vue 3 + TypeScript + Vite + Pinia)
    ├── Dockerfile                           # Imagen multi-stage no-root para sinfallas/rosgrid-frontend
    ├── docker-compose.qa.yml                # Orquestador efímero 11X para Frontend (sinfallas/base-node-ionic:26)
    ├── Makefile                             # Comandos: build-ui, qa-lint, qa-unit, qa-mutation, qa-perf, qa-e2e, qa-bdd
    ├── .npmrc                               # Zero-Trust (ignore-scripts=true, engine-strict=false para Node 26)
    ├── package.json                         # Dependencias Vue 3, Leaflet, Pinia + Stack QA 11X (pnpm)
    ├── tsconfig.json                        # Tipado estricto TypeScript
    ├── vite.config.ts                       # Configuración de compilación Vite, chunks y PWA
    ├── vitest.config.ts                     # Frontera *.unit.ts / *.spec.ts y umbrales (95% lines/statements, 78% branches, 55% functions)
    ├── stryker.conf.json                    # Configuración de pruebas de mutación Frontend
    ├── playwright.config.ts                 # Frontera *.e2e.ts, snapshots pixel-perfect y timezone America/Caracas
    ├── lighthouserc.cjs                     # Umbrales obligatorios Lighthouse CI (>= 0.90 / >= 0.95 a11y)
    ├── nginx/
    │   └── default.conf                     # Proxy inverso Nginx non-root (:8080 interno / :8085 host), CSP y /stub_status
    ├── src/                                 # Código fuente Vue 3 (shallowRef, Virtual Scroll, Canvas 2D, KeepAlive)
    ├── e2e/                                 # Pruebas Playwright + @axe-core (*.e2e.ts)
    └── test/                                # Escenarios BDD Karate UI (*.feature)
~~~

---

## 4. Índice Maestro de los 119 Archivos de Especificación (00 a 118) y Anexos QA 11X (`docs/specs/`)

Antigravity DEBE leer y ejecutar los documentos de especificación ubicados en `docs/specs/` siguiendo rigurosamente el orden de los 5 Bloques listados a continuación:

### Bloque 0: Gobernanza, Arquitectura Global y Despliegue Inmutable

* `docs/specs/00_MASTER_INDEX_AND_11X_GOVERNANCE.md` *(Este documento)* — Reglas globales, licencia GPLv3, estructura del monorepo y mandamientos del Estándar 11X.
* `docs/specs/01_DOCKER_INFRASTRUCTURE_AND_IMMUTABLE_IMAGES.md` — Orquestación con imágenes `sinfallas/*`, KeyDB Multi-Hilo por defecto y perfil DragonflyDB, redes IPv4, migraciones automáticas con `pg_advisory_lock`, `Dockerfile` de producción, `build.sh` y cumplimiento de `Trivy`.

### Bloque 1: Base de Datos (PostgreSQL 17) y Estado Efímero (KeyDB Multi-Hilo)

* `docs/specs/02_DB_SCHEMA_CORE_TENANTS_AND_RLS.md` — Tablas Multi-Tenant (`tenants`, `users`, `roles`, `user_router_permissions`) y políticas *Row-Level Security (RLS)*.
* `docs/specs/03_DB_SCHEMA_INVENTORY_VAULT_AND_MAINTENANCE.md` — Tablas de inventario MikroTik, bóveda `AES-256-GCM`, rotación de credenciales, TOFU SSL SHA-256 y ventanas de mantenimiento.
* `docs/specs/04_DB_SCHEMA_OPERATIONS_BACKUPS_AND_IMMUTABLE_AUDIT.md` — Tablas de Maker-Checker, backups `.rsc`/`.backup` con deduplicación SHA-256 (30 días), plantillas, trabajos masivos y `audit_logs` inmutable con índice `BRIN`.
* `docs/specs/05_REDIS_KEYS_IDEMPOTENCY_AND_ZERO_METRICS.md` — Estructura de llaves KeyDB/RESP: idempotencia HTTP, familias de Refresh Tokens, *Kill-Switch* de sesiones, Pub/Sub de gráficas en vivo y máquina de estados *Zero-Metrics* con `pipeline()`.

### Bloque 2: Seguridad, Matriz RBAC (11 Roles) y Conector RouterOS v7

* `docs/specs/06_SECURITY_SPLIT_CREDENTIAL_2FA_AND_STEPUP.md` — Patrón *Split-Credential* con cookies `__Host-`, CSRF firmado, 2FA TOTP, *Step-Up Auth* de 30s para revelar claves y cabeceras HTTP para OWASP ZAP.
* `docs/specs/07_RBAC_11_ROLES_MATRIX_AND_MAKER_CHECKER.md` — Permisos granulares de los 11 roles y catálogo de acciones críticas sujetas a aprobación *Maker-Checker*.
* `docs/specs/08_MIKROTIK_REST_V7_CLIENT_TOFU_AND_SAFEMODE.md` — Conector asíncrono `httpx` con pool TLS `Keep-Alive` para RouterOS v7 (`/rest/*`), pinning SSL TOFU y motor *Dead Man's Switch (Safe Mode)* mediante `/system/scheduler`.

### Bloque 3: Fases de Construcción, Catálogo de Endpoints y Servidor MCP del Backend (`fastapi/`)

* `docs/specs/09_BACKEND_PHASE_1_SKELETON_OBSERVABILITY_AND_MIGRATIONS.md` — Fase 1 Backend: fusión 11X desde `docs/examples/fastapi/`, `/metrics`, `ORJSONResponse`, auto-migración Alembic, middlewares e inyección de dependencias.
* `docs/specs/10_BACKEND_ENDPOINTS_AUTH_TENANTS_USERS_KILLSWITCH.md` — Endpoints de Login Multi-Tenant, 2FA, gestión de usuarios, permisos por equipo y expulsión de sesiones en vivo.
* `docs/specs/11_BACKEND_ENDPOINTS_INVENTORY_CSV_VAULT_AND_ROTATION.md` — Endpoints de inventario, autodescubrimiento, importación masiva CSV en 2 pasos, Bóveda *Step-Up Auth*, rotación de claves y mantenimiento.
* `docs/specs/12_BACKEND_ENDPOINTS_WEBFIG_L1_INTERFACES_AND_IP.md` — Endpoints WebFig Capa 1: Interfaces (Ethernet, SFP DDM, VLAN, Bridge, WireGuard, WiFi) e IP/IPv6 (Addresses, Routes, ARP, DHCP, DNS, Services).
* `docs/specs/13_BACKEND_ENDPOINTS_WEBFIG_L1_FIREWALL_AND_ROUTING.md` — Endpoints WebFig Capa 1: Firewall (`Filter`, `NAT`, `Mangle`, `RAW`, `Address-Lists`, reordenamiento, `Conntrack`) y Routing v7 (`BGP`, `OSPF`, `BFD`).
* `docs/specs/14_BACKEND_ENDPOINTS_WEBFIG_L1_PPP_QUEUES_SYSTEM_TOOLS.md` — Endpoints WebFig Capa 1: PPPoE/VPNs, Queues, System (Users, Scripts, Scheduler, Packages, Reboot) y Tools (`Ping`, `Traceroute`, `Torch`, `Log`).
* `docs/specs/15_BACKEND_ENDPOINTS_WEBFIG_L2_UNIVERSAL_ENGINE.md` — Motor dinámico universal para el 100% restante de menús `/rest/*` de RouterOS v7.
* `docs/specs/16_BACKEND_ENDPOINTS_MAKER_CHECKER_BACKUPS_BULK_UPDATES.md` — Endpoints de aprobaciones Maker-Checker, Backups y Diff Git de `.rsc`, Plantillas/Snippets, Acciones Masivas y Actualizador de RouterOS v7.
* `docs/specs/17_BACKEND_WEBSOCKETS_LIVE_CHARTS_AND_ALERT_WORKERS.md` — Multiplexor WebSocket para gráficas efímeras estilo WinBox y workers de alerta (Telegram, SMTP, Webhook, NOC).
* `docs/specs/30_BACKEND_MCP_PROTECTED_ENDPOINT.md` — Endpoint MCP Protegido (`POST /api/v1/mcp` JSON-RPC 2.0 Streamable HTTP) para agentes IA (`Hermes Agent`, `Claude`) con cuenta `SERVICE_ACCOUNT` + CIDR, Rate-Limit en KeyDB, 8 Tools semánticas y freno obligatorio *Maker-Checker*.

### Bloque 4: Fases de Construcción y Especificación del Frontend (`vue3/`)

* `docs/specs/18_FRONTEND_PHASE_1_SETUP_ZERO_TRUST_AND_INTERCEPTORS.md` — Fase 1 Frontend: fusión `.npmrc` Zero-Trust, stores Pinia con `shallowRef`, interceptores de seguridad/idempotencia/Kill-Switch y arquitectura PWA Mobile/Tablet.
* `docs/specs/19_FRONTEND_DESIGN_SYSTEM_ACCESSIBILITY_AND_PERFORMANCE.md` — Sistema de diseño *Tactical NOC Cyan*, Densidad Dual (`32px`/`44px`), *Virtual Scrolling* nativo, buscador `Ctrl+K`, cumplimiento WCAG 2.1 AA (`@axe-core`) y Lighthouse >= 90.
* `docs/specs/20_FRONTEND_VIEWS_AUTH_USERS_PERMISSIONS_AND_SESSIONS.md` — Pantallas de Login Multi-Tenant + 2FA, gestión de usuarios, asignación de routers y panel de sesiones activas en tiempo real.
* `docs/specs/21_FRONTEND_VIEWS_INVENTORY_OSM_MAP_CSV_AND_VAULT.md` — Pantallas de inventario, mapa **Leaflet + OpenStreetMap**, asistente CSV, modal de Bóveda con temporizador de 30s y ventanas de mantenimiento.
* `docs/specs/22_FRONTEND_VIEWS_WEBFIG_CONSOLE_RINGBUFFER_AND_LAYERS.md` — Consola WebFig: pestañas con memoria `<KeepAlive :max="5">`, gráficas efímeras en RAM (`TelemetryRingBuffer` sobre `<canvas>` 2D), módulos Capa 1 y motor universal Capa 2.
* `docs/specs/23_FRONTEND_VIEWS_APPROVALS_DIFF_BULK_NOC_AND_AUDITOR.md` — Vistas de Maker-Checker, visor Diff de `.rsc`, asistente de Acciones Masivas/Updates, modo **Wallboard NOC** y consola del rol **Auditor**.

### Bloque 5: Suite de Pruebas y Certificación del Estándar 11X

* `docs/specs/24_QA_11X_FASTAPI_INFRA_MAKEFILE_AND_CONFIGS.md` — Orquestador `fastapi/docker-compose.qa.yml`, `Makefile`, `pyproject.toml` y `tox.ini`.
* `docs/specs/25_QA_11X_FASTAPI_UNIT_MUTATION_AND_MOCK_CATALOG.md` — Pruebas unitarias `.unit.py` (>= 95%), pruebas de mutación `mutmut` y catálogo de mocks para RouterOS v7.
* `docs/specs/26_QA_11X_FASTAPI_CONTRACTS_BDD_DAST_AND_CHAOS.md` — Contratos `Schemathesis`, BDD `Karate Labs`, `OWASP ZAP`, profiling `py-spy` y caos con `Pumba + Locust + Prometheus`.
* `docs/specs/27_QA_11X_VUE3_INFRA_UNIT_AND_STRYKER_MUTATION.md` — Orquestador `vue3/docker-compose.qa.yml`, `Makefile`, pruebas unitarias `Vitest` (>= 95%) y mutación con `Stryker`.
* `docs/specs/28_QA_11X_VUE3_PLAYWRIGHT_AXE_LIGHTHOUSE_AND_KARATE.md` — Pruebas E2E `Playwright + @axe-core`, snapshots visuales deterministas, `Lighthouse CI`, `Karate UI` y observabilidad Nginx.
* `docs/specs/29_ANTIGRAVITY_MASTER_EXECUTION_PLAYBOOK_AND_TESTING_MD.md` — Playbook secuencial de construcción, validación y plantilla obligatoria de `TESTING.md`.
* `docs/specs/31_PRODUCTION_BOOTSTRAP_LOCAL_TESTING_AND_DISTRIBUTED_OPS.md` — Procedimiento de bootstrap en DB virgen, arquitectura distribuida Cross-Origin Direct y pipeline de validación local `./scripts/probar-prod-local.sh`.

### Bloque 6: Operaciones ISP, Gestión Corporativa de Flotas y Gobernanza Modular

* `docs/specs/32_ISP_OPERATIONS_TECHNICAL_QOS_AND_FIELD_TOOLKIT.md` — Módulo ISP técnico: QoS con Burst/PCQ, API de aprovisionamiento externa (Isolate/Restore/Rate-limit) con idempotencia, diagnóstico 360°, mapa de ONUs con telemetría efímera, alerta masiva, toolkit de campo responsive con GPS y arquitectura i18n.
* `docs/specs/33_ENTERPRISE_FLEET_MANAGEMENT_AND_SECURITY_COMPLIANCE.md` — Módulo Corporativo / Enterprise: Detección de Desviación de Configuración (Config Drift vs Golden Baseline), Orquestador SD-WAN y Malla WireGuard Hub & Spoke, Auditoría CIS Benchmark (Score 0-100), Detección de Rogue DHCP / Seguridad LAN, Monitor de Cumplimiento de SLA y Gestión Centralizada WiFi (CAPsMAN / WiFiWave2).
* `docs/specs/34_TENANT_FEATURE_FLAGS_AND_GOVERNANCE_PANEL.md` — Panel de Gobernanza de Feature Flags por Empresa: Modelo de datos en `tenants`, control de acceso por SuperAdmin, guardias de API y conmutación dinámica de la interfaz para operar como ISP, Entorno Corporativo o Mixto.
* `docs/specs/35_FLEET_AUTOMATION_TOPOLOGY_L2_SYSLOG_AND_PROMETHEUS.md` — Automatización de Flota, Topología Física L2, Receptor Syslog Efímero y Exportador Prometheus: Actualizaciones PoE-aware, Safety Stop, cruce local de CVEs, receptor UDP 5514 en KeyDB, visualizador L2 MNDP/LLDP, puente de telemetría `/metrics/fleet` sin almacenamiento en Postgres y ampliación MCP.
* `docs/specs/36_MCP_OFFICIAL_MIKROTIK_DOCS_GROUNDING.md` — Integración de Documentación Oficial de MikroTik RouterOS v7 en el Servidor MCP (Grounding IA): Endpoints oficiales `llms.txt` y `docs/*.md`, blindaje anti-SSRF, motor de caché inteligente en KeyDB (TTL 24h/7d) y Tools MCP `#21` (`rosgrid_search_mikrotik_docs`) y `#22` (`rosgrid_get_mikrotik_doc_topic`) para erradicar alucinaciones de sintaxis v6 vs v7.
* `docs/specs/37_BIMODAL_NETWORK_MAP_AND_FTTH_FIELD_OPS.md` — Arquitectura Bimodal del Mapa de Red y Rediseño Táctico de Operaciones de Campo: Soporte dual Empresa (descubrimiento real DHCP, herencia de coordenadas de router, ping 1-Click) vs ISP (planta externa FTTH, Cajas NAP, matriz de puertos 1..16, aprovisionamiento de ONUs y telemetría óptica).
* `docs/specs/38_UNIFIED_NETWORK_MAP_ROOT_CAUSE_AND_OPERATIONAL_LOCKING.md` — Componente Unificado de Mapa de Red Bimodal, Análisis de Causa Raíz (RCA) y Prevención de Colisión Operativa: Unificación de mapa (`UnifiedNetworkMap.vue`), 3 botones de capa independientes con gobernanza por Feature Flags (`isp_module_enabled`), restricción RBAC para ocultar WebFig a personal de campo, supresión inteligente de alarmas hijas/diagnósticos si el router está caído (estilo Zabbix) y cerraduras operativas efímeras en KeyDB para evitar duplicidad de cuadrillas.
* `docs/specs/39_BACKGROUND_SUBSCRIBER_POLLING_AND_REALTIME_STATUS_WEBSOCKET.md` — Sondeo Pasivo Escalonado de Fondo (Worker Jitter) y Notificación Reactiva WebSocket en Tiempo Real: Bucle en `rosgrid-worker` para lectura de tablas nativas (`/ip/dhcp-server/lease` y `/ppp/active`), escalonamiento temporal con jitter anti-pico, optimizador delta sin escrituras redundantes en Postgres, y propagación instantánea de eventos `DEVICE_STATUS_CHANGED` vía WebSocket al mapa.
* `docs/specs/40_LOCAL_VULNERABILITY_AUDIT_AND_SHIFT_LEFT_SECURITY.md` — Auditoría Preventiva de Vulnerabilidades, Seguridad Shift-Left y Gobernanza de Archivos de Bloqueo: Protocolo de detección temprana de CVEs en `uv.lock` y `pnpm-lock.yaml`, orquestación canónica `make audit` (`./scripts/auditar-infra.sh` en Docker efímero), compuerta de certificación `certify_task_completion.sh` y política de hermetic builds inmutables.
* `docs/specs/41_TAB_CLOSE_DETECTION_AND_EPHEMERAL_GRACE_PERIOD_SESSION_CLEANUP.md` — Detección de Cierre de Pestaña o Navegador, Coordinación Multi-Pestaña y Liberación Efímera de Sesión con Período de Gracia: Composable `useTabLifecycleCoordinator` con bus `BroadcastChannel`, despacho `sendBeacon` en `pagehide`, endpoint `/session-closing` con soporte para `session_id="current"` y período de gracia de 35s en KeyDB, cancelación automática ante F5/reconexión, recolección desatendida de sesiones cerradas y prevención de bucle infinito de redirección (*ping-pong*) al reabrir el navegador mediante purga atómica de `localStorage` en `httpClient.ts`, `useAuthStore.ts` y `router/index.ts`.
* `docs/specs/42_ROUTEROS_V7_CIS_HARDENING_PERFORMANCE_AND_BULK_OPS_TEMPLATES.md` — Hardening CIS, Optimización de Rendimiento y Plantillas de Acciones Masivas en MikroTik RouterOS v7: Matriz de 14 directivas parametrizables por empresa (ISP vs Corporativo vs Data Center), resolución de la paradoja FastTrack vs Queue Trees (Selective FastTracking), aceleración L3HW en switches CRS/CCR, plantillas de Golden Config para despliegue masivo y arquitectura de onboarding inicial de Feature Flags.
* `docs/specs/43_REAL_FLEET_SMOKE_TESTS_GROUND_TRUTH_FIXTURES_AND_DETERMINISTIC_SENSING.md` — Suite Unificada de Smoke Tests de Flota Real Multi-Dominio, Fixtures Trimodales y Aserciones Negativas Obligatorias: Erradicación del sesgo de simulación mediante tres estados de prueba (Fábrica, Nominal y Degradado) para los 8 dominios de RouterOS v7 con validación en hardware físico.
* `docs/specs/44_TENANT_SWITCHER_INFLOW_FOOTER_AND_MODULAR_FEATURE_FLAGS.md` — Conmutador Rápido de Contexto de Tenant en Cabecera (SuperAdmin Fast-Switching), Ergonomía de Pie de Página In-Flow (recuperación de 32px verticales) y Sub-pantalla Táctica de Gestión de Feature Flags por Empresa con Arquetipos en 1 Clic y Blindaje de Radio de Impacto.
* `docs/specs/45_TACTICAL_FEATURE_FLAGS_GOVERNANCE_DAG_AND_AUDIT_ROLLBACK.md` — Gobernanza Táctica de Módulos B2B: Grafo de Dependencias Activo (DAG en Cascada / Hard Lock), Blindaje RBAC de Licenciamiento Comercial (Solo SuperAdmin), Modo Contingencia de Emergencia en 1 Clic y Pestaña de Historial de Auditoría con Reversión (Rollback).
* `docs/specs/46_REPORTE_INVESTIGACION_WEBFIG_COMPETITIVIDAD_Y_ROADMAP.md` — Reporte de Investigación: Análisis de Mercado, Competitividad de WebFig (WinBox 4, MKController, Splynx, ISPApp, pfSense), Detección de Brechas Frontend-Backend y Arquitectura de Hitos.
* `docs/specs/47_WEBFIG_V7_FULL_PARITY_FIREWALL_QUEUES_AND_PPPOE.md` — WebFig v7 Capa 1: Paridad Total, Modales Tácticos de Creación/Edición de Reglas de Firewall (Filter/NAT/Mangle/RAW), Simple Queues con Presets de Ancho de Banda y Gestión Operativa PPPoE (Kick Session).
* `docs/specs/48_WEBFIG_V7_IP_STACK_DHCPV4_AND_DHCPV6_DUAL_STACK.md` — WebFig v7 Capa 1: Módulo IP Dedicado, DHCPv4 Server & Client, Leases en Vivo con Make Static, Pila Dual IPv6 Nativa, DHCPv6-PD y Descubrimiento de Vecinos (NDP).
* `docs/specs/49_WEBFIG_V7_ROUTING_DYNAMIC_BGP_OSPF_AND_NAT_WIZARDS.md` — WebFig v7 Capa 1: Rutas Estáticas Dual-Stack IPv4/IPv6 con Check Gateway, BGP v7 Interactivo (Sessions, Connections & Templates), Policy-Based Routing (FIB/Rules) y Asistentes NAT en 1 Clic (Masquerade y Port Forwarding).
* `docs/specs/50_EXPANSION_CIS_BENCHMARK_INTERACTIVO_Y_CATALOGO_PLANTILLAS_COMPLEJAS.md` — Expansión de CIS Benchmark Hardening Interactivo (28 Directivas para ISP y Empresa con Enlaces a Estándares Oficiales y Manual v7), Soberanía Total de Selección de Directivas por Usuario y Catálogo de 10 Nuevas Plantillas Masivas Avanzadas (CoPP, CAKE QoS, BCP38, RPKI y Backups SFTP).
* `docs/specs/51_INTERACTIVE_CAPSMAN_WIFI_V7_CONFIGURATION_AND_FLEET_PROVISIONING.md` — Consola Táctica Interactiva CAPsMAN v7, Aprovisionamiento Masivo de Wi-Fi y Gestión de Clientes en Tiempo Real: Bimodalidad v7.13+ moderno (`/interface/wifi/`) vs legado (`/caps-man/`), control de Manager, gestión de SSIDs y VLAN Datapaths, perfiles de seguridad WPA2/WPA3, aprovisionamiento automático por bandas de frecuencia, reprovisionamiento en caliente, desautenticación forzosa (*Kick Client*), Asistente Quick-Setup en 1 Clic y Safe Mode transaccional de 60s.
* `docs/specs/52_CONTEXTUAL_IN_APP_HELP_DRAWER_AND_DUAL_PDF_READY_MANUALS.md` — Sistema de Ayuda Contextual Transversal en Consola (`RgContextualHelpDrawer.vue` + `helpCatalog.ts`, sin botón PDF en la app operativa), Manuales Duales en Markdown Optimizados para Conversión a PDF con Gráficos Mermaid (`docs/MANUAL_ADMINISTRADOR_E_INSTALADOR.md` y `docs/MANUAL_USUARIO_Y_OPERADOR_NOC.md`) y Exportación Dinámica desde GitHub a PDF en `rosgrid-web`.
* `docs/specs/53_FRONTEND_DESIGN_SYSTEM_METADATA_A11Y_AND_MOBILE_PARITY.md` — Paridad de Sistema de Diseño Frontend con `rosgrid-web`, Persistencia de Tema (`rg_theme`) y Densidad (`rg_table_density`) en `localStorage`, `color-scheme` Nativo, Blindaje Zero-Trust `X-Robots-Tag: noindex`, Título Dinámico con Identidad de Router Activo (`[r1 · 10.250.3.8]`), Contraste WCAG 2.1 AA en Botones de Fila para Tema `light`, Atributo `:data-label="col.label"` y `.num-col` Automáticos en `RgDataTable.vue`, Logo Vectorial Reactivo (`RgBrandLogo.vue`) y Generador de Contexto `llms.txt` en `RgMcpTokenModal.vue`.
* `docs/specs/54_WEBFIG_L2_UNIVERSAL_ENGINE_NEXTGEN_RPC_INSPECT_QUERY_BULK_AND_PROFILES.md` — Evolución Next-Gen del Motor Dinámico Universal WebFig Capa 2 (Hito 27.16): Catálogo Contextual de Acciones RPC por Menú (`POST /rest/<menu>/<acción>`), Introspección Automática de Esquema y Autocompletado con `/rest/console/inspect`, Filtrado Server-Side (`.query`) y Proyección de Columnas (`.proplist`), Operaciones por Lote (`Bulk Enable/Disable/Comment/Remove`) bajo Ventana Única de Safe Mode (60s), Exportación Contextual `.rsc` por Submenú con Diff contra el Último Respaldo Git y Perfiles de Columnas Guardados + Presets de Plantillas Rápidas JSON.
* `docs/specs/55_GRANULAR_USER_PROFILE_FLAGS_TELEMETRY_BEACON_AND_PROMETHEUS_GRAFANA_OBSERVABILITY.md` — Gobernanza Granular de Flags en Perfiles de Usuario (Matriz RBAC de 30 Acciones + 10 Permisos por Router + Overrides Individuales `feature_flags_override`), Telemetría Anónima de Instancias Activas (*Privacy-Preserving Heartbeat Beacon* hacia `rosgrid-web` en Cloudflare Pages Functions + KV con TTL 24h) y Arquitectura Dual de Observabilidad Prometheus (`GET /metrics` Plataforma FastAPI vs `GET /api/v1/metrics/fleet` Flota MikroTik) con Guía de Integración Grafana y Alertmanager (Hitos 27.17, 27.18 y 27.19).
* `docs/specs/56_CVE_REMEDIATION_SMART_OS_FIRMWARE_UPDATE_TEMPLATE_AND_CHR_DETECTION.md` — Remediación Directa de CVEs, Plantilla Masiva Inteligente #15 (`ACTUALIZACION_ROUTEROS_Y_FIRMWARE`), Sondeo en Vivo de Canal (`POST /api/v1/operations/ros-updates/check` con `stable`, `long-term`, `testing`, `development`) mostrando la actualización disponible, y Auto-Detección de CHR vs. RouterBOARD Físico (actualizando RouterOS + Firmware RouterBOOT en hardware físico y solo RouterOS cuando se detecta CHR — Hito 28.1).
* `docs/specs/57_FTTH_NAP_BOX_DETAIL_GREENLET_FIX_AND_SUBSCRIBER_REGISTRATION_CONTRACT.md` — Corrección de Serialización Asíncrona (`MissingGreenlet`) en `GET /api/v1/optical-boxes/{box_id}` y `SubscriberDevice.assigned_ipv4` para el Mapa de Clientes (`/subscribers/map`), Normalización de Alias FTTH (`FTTH_GPON`, `ROUTER_NAT`), Validación de Puerto Libre en Caja NAP (`HTTP 409 Conflict`) y Persistencia Integral de Planta Externa en `POST /api/v1/subscriber-devices` para el Panel del Técnico de Campo (`/field-ops` — Hito 28.2).
* `docs/specs/58_BACKUP_EXPORT_FTP_POLICY_STALE_SESSION_BYPASS_AND_DOC_PARITY.md` — Bypass Automático de Caché de Sesión RouterOS v7 (10m) en Exportación de Respaldos `.rsc` (`fastapi/src/api/v1/backups.py`), Diagnóstico Exacto de Política `ftp` Faltante en `/user/group` y Paridad Documental de `policy=api,rest-api,read,write,ftp,test,reboot,policy,sensitive` en las 6 Guías de Preparación MikroTik y `helpCatalog.ts` (Hito 28.3).
* `docs/specs/59_DHCP_SNOOPING_INTERACTIVE_TOGGLE_TRUSTED_PORTS_AND_BULK_TEMPLATE.md` — Activación/Configuración Interactiva de DHCP Snooping, Option 82 y Puertos Trusted/Untrusted por Bridge bajo Safe Mode (60s) en `EnterpriseComplianceView.vue` (`tab=switching` + `POST /api/v1/switching/dhcp-snooping/enable`) y Plantilla Masiva #16 `SEGURIDAD_L2_DHCP_SNOOPING_Y_OPTION82` en `/bulk-ops` (Hito 28.4).
* `docs/specs/60_ORPHAN_API_ENDPOINTS_AUDIT_AND_FRONTEND_PARITY.md` — Auditoría Integral Bidireccional de las 374 Operaciones OpenAPI frente a los 99 Archivos de `vue3/src/`, Corrección de los 5 Desajustes de Ruta Front ↔ Back (`VaultRevealModal.vue`, `EnterpriseComplianceView.vue` SD-WAN y `webfig_layer2.py`), Conexión en UI de los Endpoints Operativos Huérfanos (Bandwidth Profiles, Acciones de Servicio de Abonados, BGP Looking Glass, Anomalías de Tráfico, Diagnóstico 360°, Telemetría Beacon, Cable Test Ethernet, Conntrack, Queue Tree y OSPF/BFD/Filtros) y Guardrail `.agents/scripts/verify_no_orphan_api_endpoints.py` (Hito 28.5).
* `docs/specs/61_SLA_TELEMETRY_REAL_GATEWAY_DISCOVERY_QUAD9_PRESETS_AND_ROS7_PING_PARSER.md` — Telemetría de SLA Real: Eliminación de IPs Sintéticas Hardcodeadas (`190.202.10.1` y `1.1.1.1` en `sla.py`), Autodescubrimiento en Vivo de Gateways WAN (`0.0.0.0/0` en `/rest/ip/route`) y Servidores DNS (`/rest/ip/dns`) en `GET /api/v1/sla/targets/{router_id}`, Selector Desplegable (`<select>`) con Referencia Predeterminada Quad9 (`9.9.9.9`) + Opción Personalizada y Parser Nativo de RTT en RouterOS v7 (`4ms520us` / `650us` — Hito 28.6).
* `docs/specs/62_SESSION_KILLSWITCH_TARGET_SCOPING_AND_WS_ISOLATION.md` — Aislamiento Estricto de Destinatario en Kill-Switch de Sesiones (`SESSION_KILLED`): Normalización del Payload Pub/Sub en `sessions.py`, Filtrado por `target_session_id`/`target_user_id` en el Multiplexor WebSocket (`websockets.py`) y Verificación de Sesión Propia en `useNocEventsStore.ts` para impedir que la expulsión de un operador cierre colateralmente la sesión del SuperAdmin en otro navegador (Hito 28.7).
* `docs/specs/63_RESPONSIVE_AUTO_FIT_DATA_COLUMNS_AND_INVENTORY_TABLE_ERGONOMICS.md` — Columnas Auto-Ajustables al Contenido (*Content-Hugging* `width: 1%`) en `RgDataTable.vue`, Normalización Compacta de Modelos Virtuales `CHR QEMU (x86_64)` y Cabeceras Concisas en `RouterInventoryView.vue` (`es.json` / `en.json`) para Evitar Solapamiento con la Botonera Fija de Acciones (Hito 28.8).
* `docs/specs/64_RBAC_UI_VISIBILITY_ENFORCEMENT_ZERO_403_DEAD_ENDS.md` — Aplicación Estricta de Visibilidad RBAC en Interfaz (*Zero 403 Dead-Ends*): Matriz `ROLE_POLICY_MATRIX` (11 Roles × 30 Acciones) integrada en `useAuthStore.canUseUserFeature`, Filtrado de Menú Lateral Global (`RgResponsiveShell.vue`), Ocultación de Pestañas y Acciones de Mutación Restringidas en `EnterpriseComplianceView.vue`, `DashboardHomeView.vue`, `RouterInventoryView.vue` y `RouterSidebarMenu.vue`, y Paridad de Roles `READ_ONLY` en `sdwan.py`, `switching.py`, `sla.py` y `wifi.py` (Hito 28.9).
* `docs/specs/65_TELEMETRY_BEACON_RLS_FLEET_COUNT_AND_STATUS_UI_CONTRACT.md` — Corrección de Conteo de Flota con Contexto RLS SuperAdmin (`await set_tenant_context(session, None, is_superadmin=True)` en `_count_active_routers_safe`), Persistencia de `fleet_bucket` y `router_count` en KeyDB (`rg:system:telemetry_beacon_state`) y Alineación del Contrato UI de Telemetría Anónima (`last_heartbeat_at` / `last_sent_at`) en `/admin/tenants` (`TenantsManagementView.vue` — Hito 28.10).
* `docs/specs/66_BOOTSTRAP_UI_STYLING_AND_TENANT_EDIT_MANAGEMENT.md` — Homologación de Estilo Táctico del Botón de Inicialización (*Bootstrap*) en `LoginView.vue` (`#btn-bootstrap-submit` con `.btn-submit.btn.btn-primary`) y Edición Integral de Empresas / Cuotas Multi-Tenant en `/admin/tenants` (`TenantsManagementView.vue` con botón `✏️ Editar`, modal `#modal-edit-tenant` y `PATCH /api/v1/tenants/{tenant_id}` enriquecido con validación de `slug`, conteos reales `active_routers_count`/`active_users_count` y bitácora WORM `TENANT_UPDATED` — Hito 28.11).
* `docs/specs/67_WEBFIG_ROUTER_IDENTITY_CHANGE_SAFEMODE_DB_SYNC_AND_UI_REACTIVITY.md` — Sincronización Integral de Identidad del Router (`system/identity`), Reactividad Pinia en Tiempo Real (`useWebFigStore` + `useInventoryStore` en `RouterLiveDashboardView.vue`, `RouterWebFigLayout.vue` y `DynamicLayer2ResourceView.vue`), Sincronización de `ros_identity` y `display_name` en PostgreSQL (`webfig_system_tools.py` y `webfig_layer2.py`), Invalidación de Caché KeyDB, Auditoría WORM (`SYSTEM_IDENTITY_UPDATED`) y Coherencia en la Columna `Identity` de `RouterInventoryView.vue` (Hito 28.12).
* `docs/specs/68_DISA_ASD_STIG_V6R5_AND_OWASP_DEVGUIDE_COMPLIANCE_HARDENING.md` — Endurecimiento Normativo DISA ASD STIG V6R5 (XCCDF, 286 Reglas) y OWASP Developer Guide v4.2.0: Matriz de Cumplimiento, Bloqueo a los 3 Intentos Fallidos (`V-222432` CAT I), Defensa Anti-Timing Attack (`OWASP 4.3.7 A-20`), Longitud Mínima de 15 Caracteres en Bootstrap (`V-222536` CAT I), Prohibición de Reúso de Contraseña (`V-222545`), Revocación de Sesiones al Cambiar Clave (`OWASP 4.3.7 SM-8`), Timeouts de Inactividad por Rol (`10m` Admin `V-222390` / `15m` Operador `V-222389`), Auditoría WORM de Logout/Refresh (`V-222442`/`V-222443`), `Clear-Site-Data` (`V-222388`), Sanitización Anti-Log Injection (`V-222444`), Cabeceras OSHP y Generador SBOM CycloneDX (`V-222658` — Hito 28.13).
* `docs/specs/69_TENANT_ONBOARDING_COMPLETED_POSTGRES_PERSISTENCE_AND_RESTART_RESILIENCE.md` — Persistencia Relacional de `onboarding_completed` en PostgreSQL (`public.tenants`) y Resiliencia ante Reinicio de Contenedores Docker: Columna `onboarding_completed` en `Tenant` (`models/core.py`), Migración Alembic `0013_tenant_onboarding_flag.py` con Backfill Automático para Empresas Ya Configuradas (`audit_logs` / `routers`), Persistencia en `update_tenant_features` y `complete_tenant_onboarding` (`tenants.py`) e Inclusión en `_extract_tenant_features` (`auth.py` — Hito 28.14).
* `docs/specs/70_FTTH_SUBSCRIBER_PPPOE_IPAM_PAIRING_AND_LIVE_DIAGNOSTIC_RESOLUTION.md` — Emparejamiento de Abonados FTTH (`DHCP`, `PPPOE` e `IP Estática/IPAM`), Reparación de Modales en `/ipam` y Resolución Automática de IP en Diagnóstico de Campo: Desacoplamiento de `service_type` vs `onu_mode` en `FieldTechMobileView.vue`, Exposición de `assigned_ipv4` y Endpoint `GET /api/v1/subscriber-devices/{id}/live-candidates` (`/ip/dhcp-server/lease`, `/ppp/active`, `/ppp/secret` e `IPAMAddress`), Modal Táctico `#modal-pair-subscriber` (`🔗 Emparejar`) + Estilos CSS `.rg-modal-backdrop`/`.rg-modal` en `IpamManagementView.vue`, y Carga Ansiosa `selectinload(SubscriberDevice.ipv4_address)` + Auto-Descubrimiento en Vivo en `POST /api/v1/subscriber-devices/{id}/ping` (`subscribers.py` — Hito 28.15).
* `docs/specs/71_NIST_NVD_REST_API_V2_CONNECTOR_AND_ROS7_CVE_ENRICHMENT.md` — Conector Oficial a la API REST v2.0 de NIST NVD (`https://services.nvd.nist.gov/rest/json/cves/2.0`), Filtrado Determinista para RouterOS v7 (Descarte de Falsos Positivos Legacy v2–v6 y Mocks `CVE-2026-99999`), Fusión Multi-Fuente con MikroTik Security Advisories (RSS), Extracción de Descripciones Oficiales en Español (`lang == "es"`), Vectores CVSS v3.1/v2 y Soporte de API Key Opcional (`ROSGRID_CVE_NVD_API_KEY` — Hito 29).
* `docs/specs/72_DIAGNOSTIC_SUPPORT_BUNDLE_AND_ISP_SIEM_LOG_FORWARDER.md` — Paquete de Soporte y Diagnóstico Unificado (`1-Click Support Bundle` en `.zip` y `.tar.gz` con Ring Buffer de Errores de UI + Logs de Backend + Metadatos de Salud y Sanitización Automática Zero-Leak de Secretos) y Conector SIEM Multi-Protocolo Propio del ISP (`Graylog GELF UDP/HTTP`, `Grafana Loki HTTP Push` y `Syslog RFC 5424 UDP/TCP`) con Botón de Prueba en Vivo en `EnterpriseComplianceView.vue` (`Diagnóstico & SIEM` — Hito 29).
* `docs/specs/73_WEBFIG_LIVE_DASHBOARD_WINDOW_SCALING_AND_REBOOT_RESILIENCE.md` — Escala Proporcional Real por Ventana (`2m`, `15m`, `1h`, `3h`) Anclada a `windowCapacity` (`60`, `450`, `1800`, `5400` puntos) con Tiempo Presente (`Ahora`) en el Borde Derecho, Etiquetas de Referencia en el Eje X y Auto-Escala Dinámica en el Eje Y (`bps`/`kbps`/`Mbps`/`Gbps`) en `RouterLiveDashboardView.vue`, y Corrección del Reinicio de Router (`HTTP 422`) con `reason` Predeterminado y Tolerancia a Desconexión TCP Inmediata en `webfig_system_tools.py` + `webfig_ops.py` (Hito 28.16).
* `docs/specs/74_WEBFIG_TRUE_TWO_PHASE_SAFEMODE_ROLLBACK_LIVE_VERIFICATION_AND_UNIFIED_REFRESH.md` — Motor Safe Mode Transaccional Real de 2 Fases (60s) en RouterOS v7 (`/system/scheduler` persistente durante la ventana de confirmación sin auto-borrado prematuro, filtrado de atributos de solo lectura `_READONLY_ROS_KEYS` en `_build_set_command`, sesión activa en KeyDB y endpoints `GET/POST .../webfig/safemode/{status,confirm,rollback}`), Flujo de Verificación en Vivo sin WinBox en `RgSafeModeBanner.vue` (`🔍 Verificar en Equipo Ahora`, `↩️ Revertir Ahora`, `✓ Confirmar Cambios`), y Botón `🔄 Refrescar` (`?refresh=true`) Unificado + Invalidación de Caché KeyDB en las 9 Vistas WebFig (Hito 28.17).
* `docs/specs/75_WEBFIG_LAYOUT_TABBAR_REMOVAL_AND_VERTICAL_SPACE_OPTIMIZATION.md` — Eliminación de la Barra de Pestañas Redundante (`RouterWorkspaceTabsBar.vue`) en WebFig v7, Recuperación de ~50px Verticales en Escritorio/Móvil, Preservación de Caché en RAM (`<keep-alive :max="5">`) y Reubicación del Toggle Responsivo `.btn-webfig-menu-inline` (`<= 1024px`) en `.webfig-module-help-bar` de `RouterWebFigLayout.vue` (Hito 28.18).
* `docs/specs/76_IPAM_PAIRING_VAULT_GREENLET_FIX_AND_GEOMETRIC_MAP_MARKERS.md` — Corrección de `MissingGreenlet` (`HTTP 500`) en Emparejamiento IPAM (`selectinload(Router.vault)` + `r.__dict__.get("vault")` en `subscribers.py`), Herencia Automática de Coordenadas Caja NAP/Router al Crear Abonados, y Simbología Geométrica Cartográfica (`●` Routers, `■` Cajas NAP, `▲` Clientes) con Estilos CSS Globales y Desplazamiento Orbital Anti-Solapamiento en `UnifiedNetworkMap.vue` (Hito 28.19).
* `docs/specs/77_FTTH_FIELD_MAC_ONBOARDING_NOC_IPAM_MIKROTIK_PROVISIONING_AND_SPLIT_BNG_ARCHITECTURE.md` — Alta de Campo FTTH Centrada en MAC WAN (`FieldTechMobileView.vue` sin campos L3), Aprovisionamiento Automático en MikroTik desde IPAM (`/ip/dhcp-server/lease` para Reserva Estática DHCP y `/ppp/secret` con `caller-id` MAC para ONUs Pre-Configuradas en Almacén) y Arquitectura Desacoplada Nodo Físico L2 Bridge (`r3`) vs. Router Cabecera BNG (`r111`) con Auto-Descubrimiento de Cabecera en `subscribers.py` e `IpamManagementView.vue` (Hito 28.20).
* `docs/specs/78_SUBSCRIBER_HYBRID_STATUS_POLLER_RLS_VAULT_ARP_PING_AND_LIVE_MAP_SYNC.md` — Monitoreo Periódico Híbrido de Abonados FTTH (`StaggeredSessionPoller` en `subscriber_status_poller.py`): Unificación de Sondeo PPPoE (`/ppp/active`) + DHCP (`/ip/dhcp-server/lease`) + Verificación Activa por Ping ICMP Ligero (`POST /rest/ping` `count=1` para detectar ONUs DHCP apagadas sin esperar a que venza el lease), Contexto RLS (`set_tenant_context`) + Precarga Ansiosa `selectinload(Router.vault, SubscriberDevice.ipv4_address)` y Sincronización Reactiva WebSocket (`DEVICE_STATUS_CHANGED`) en Mapa e IPAM (Hito 28.21).
* `docs/specs/79_UNIFIED_HIGH_DETAIL_BRAND_LOGO_ACROSS_HEADER_LOGIN_AND_WALLBOARD.md` — Unificación del Isotipo Vectorial de Alta Definición (`512×512` con Contenedor Redondeado Deep Navy, Retícula, Malla Poligonal `R` Cyber Blue y `G` Electric Orange, y Resplandor `rgNeonGlow`) en `RgBrandLogo.vue` para la Cabecera Global (`RgResponsiveShell.vue` a `28×28px`) y la Pantalla de Acceso (`LoginView.vue` a `64×64px`), Homologándolo con el Logo del NOC Wallboard (Hito 30.1).
* `docs/specs/80_MAINTENANCE_WINDOW_TIMEZONE_ADMIN_STATE_SYNC_AND_NOC_DASHBOARD_VISIBILITY.md` — Sincronización Automática de Ventanas de Mantenimiento con `admin_state` del Router (`resolve_active_maintenance_router_ids` en `inventory_helpers.py` e `inventory.py`), Estado Reactivo `🛠️ En Curso` vs `⏳ Programada` en `MaintenanceWindowsView.vue`, Contador e Insignia `🛠️ MANTENIMIENTO` en `DashboardHomeView.vue` (`Centro de Mando`), Filtro de Mapa `En Mantenimiento` en `UnifiedNetworkMap.vue` y Resolución Humana de Usuarios/Routers + Clasificación Exacta de Eventos en la Cinta de Eventos Críticos de `NocWallboardView.vue` (`audit.py` + `eventFormatter.ts` — Hito 30.2).
* `docs/specs/81_MAKER_CHECKER_REALTIME_WS_PUSH_AUTO_REFRESH_AND_INBOX_REACTIVITY.md` — Reactividad en Tiempo Real de la Bandeja Maker-Checker (`/approvals`): Emisión WebSocket Push (`MAKER_CHECKER_REQUESTED` y `MAKER_CHECKER_RESOLVED` hacia KeyDB Pub/Sub —originalmente `rg:{tenant_id}:events` en Hito 30.3, unificado en `v1.3.0` Hito 30.46 al canal canónico `rg:pubsub:events:{tenant_id}` en `webfig_common.py`, `bulk_and_updates.py` y `mcp.py`), Conexión Automática del WebSocket Global en `RgResponsiveShell.vue`, Bus Reactivo `rosgrid:maker-checker-updated` en `useNocEventsStore.ts`, Auto-Refresco Silencioso cada 15 Segundos (`15000 ms`) y Botón Táctico `[ 🔄 Refrescar ]` (`#btn-refresh-approvals`) en `ApprovalsInboxView.vue` (Hito 30.3).
* `docs/specs/82_TACTICAL_IN_APP_NOTIFICATION_CENTER_BELL_INLINE_TRIAGE_AND_ALERT_DEDUPLICATION.md` — Centro Táctico de Notificaciones In-App en Barra Superior (`RgNotificationCenterBell.vue` en `RgResponsiveShell.vue`): Separación entre Estado de Lectura (*Seen*) y Resolución de Tarea (*Action Required*), Triaje en Línea en 1 Clic (`✓ Aprobar 1-Clic` para Maker-Checker y `👁️ Reconocer (Ack)` para caídas de red), Deduplicación Anti-Fatiga (`[×N]`) y Filtrado de Ruido de Sesión (`SESSION_REFRESHED`), Semáforo de Prioridades (`P1`/`P2`/`P3`), Indicador en Pestaña (`document.title`), Audio Sintetizado `Web Audio API` + Modo `🔕 30m` (*Snooze*), Sincronización Multi-Pestaña (`BroadcastChannel`) y Accesibilidad WCAG 2.1 AA (`Alt+N`, `aria-live="polite"` — Hito 30.4).
* `docs/specs/83_ANTI_SILO_EXISTING_TEST_SUITES_REFACTORING_3_PHASE_TEMPORAL_AND_AUDIT_GUARDRAIL.md` — Refactorización Integral de las Suites de Pruebas Existentes bajo el Criterio Anti-Silo: Helper Canónico `make_asserting_audit_mock` en `conftest.py`, Erradicación de los 49 Mocks Ciegos de `write_audit_log` en 12 Archivos de `fastapi/tests/`, Pruebas de Propagación Transversal sin Mocks Intermedios y Ciclo de Vida de 3 Fases Temporales en Ventanas de Mantenimiento, Safe Mode (60s) y Bóveda Step-Up (30s), y Guardrail Estático `.agents/scripts/verify_anti_silo_test_quality.py` Integrado en `certify_task_completion.sh` (Hito 30.5).
* `docs/specs/84_PPPOE_SESSION_SECURITY_PHANTOM_PREVENTION_KEEPALIVE_CALLERID_AND_SYSLOG.md` — Seguridad de Sesiones PPPoE y Prevención de Sesiones Fantasma en MikroTik RouterOS v7: Soporte Integral de `keepalive-timeout=10` y `one-session-per-host=yes` en Servidores PPPoE (`/interface/pppoe-server/server`), `only-one=yes` Predeterminado en Perfiles PPP (`/ppp/profile`), Candado MAC (`caller-id`) en Secretos PPP (`/ppp/secret`) y `PppAndQueuesView.vue`, Auto-Aprovisionamiento del Tópico Syslog `pppoe,ppp,info,warning,error` (`SYSLOG_CENTRALIZADO_ROSGRID` e `inventory_helpers.py`), y Purga de `pppoe_username` ante Sesiones Fantasma sin Respuesta ICMP en `subscriber_status_poller.py` (Hito 30.6).
* `docs/specs/85_ROUTEROS_CHR_UPDATE_RESILIENCE_EXTENDED_TIMEOUT_AND_FETCH_NPK_FALLBACK.md` — Resiliencia en Actualización de RouterOS/CHR con Timeout Extendido y Fallback de Descarga `.npk` (Hito 30.8).
* `docs/specs/86_BULK_TEMPLATE_SYSTEM_CLOCK_TIMEZONE_CONFIGURATION.md` — Plantilla Masiva de Configuración de Reloj del Sistema, Zona Horaria y Cliente NTP (Hito 30.9).
* `docs/specs/87_ROUTER_BACKUP_PRE_UPGRADE_RSC_EXPORT_BINARY_PCAP_FILE_FILTER_AND_CORRUPT_CLEANUP.md` — Exportación `.rsc` Pre-Actualización, Filtrado de Archivos Binarios/PCAP y Limpieza de Respaldos Corruptos (Hito 30.10).
* `docs/specs/88_TENANT_ADMIN_INITIAL_ONBOARDING_RBAC_USER_TENANT_ASSIGNMENT_AND_WS_DISCONNECT_GUARD.md` — Onboarding Inicial de `TENANT_ADMIN`, Reasignación Multi-Tenant de Usuarios y Guardián de Desconexión WebSocket (Hito 30.11).
* `docs/specs/89_BATCH_MULTI_ROUTER_BACKUPS_AND_IPAM_SUBSCRIBER_IPV4_PAIRING_PERSISTENCE.md` — Respaldos por Lote Multi-Router y Persistencia de Emparejamiento IPv4 de Abonados en IPAM (Hito 30.12).
* `docs/specs/90_FIELD_TECH_SIGNATURE_WORM_AUDIT_PERSISTENCE_AND_DHCP_SNOOPING_ROS7_MUTATION.md` — Persistencia Forense WORM de Firma de Conformidad en Campo y Mutación Real de DHCP Snooping en RouterOS v7 (Hito 30.13).
* `docs/specs/91_TRAFFIC_ANOMALY_FALSE_POSITIVE_0000_FILTER_AND_SLA_PING_REALTIME_PROBING.md` — Filtrado de Falsos Positivos `0.0.0.0` en Anomalías de Tráfico y Sondeo ICMP SLA en Tiempo Real (Hito 30.14).
* `docs/specs/92_NOTIFICATION_CHANNELS_REAL_SMTP_TELEGRAM_WEBHOOK_DISPATCH_AND_EDIT_MODAL.md` — Despacho Real Multicanal (SMTP, Telegram, Webhooks Firmados) y Modal de Edición de Canales (Hito 30.15).
* `docs/specs/93_ENTERPRISE_COMPLIANCE_FULL_ENGLISH_I18N_PARITY_CIS_SWITCHING_SLA_NOTIFICATIONS_SIEM.md` — Paridad Integral i18n ES/EN en Cumplimiento Corporativo (CIS, Switching, SLA, Notificaciones y SIEM — Hito 30.16).
* `docs/specs/94_FIELD_OPS_CERTIFY_SIGNATURE_SVG_ALEMBIC_MIGRATION_COLUMN_PARITY_AND_FULL_I18N.md` — Migración Alembic de Firma SVG de Certificación en Campo (`signature_svg`) y Paridad i18n (Hito 30.17).
* `docs/specs/95_NOTIFICATION_CENTER_MARK_ALL_AS_READ_BUTTON_NEXT_TO_SOUND_AND_UNREAD_STATE.md` — Botón de Marcar Todo como Leído junto al Control de Audio y Estado No Leído en el Centro de Notificaciones (Hito 30.18).
* `docs/specs/96_WEBFIG_INTERFACES_WIREGUARD_TYPE_WG_PARITY_AND_CACHE_INVALIDATION.md` — Paridad de Tipo `wg`/`wireguard` en Interfaces WebFig e Invalidación de Caché KeyDB (Hito 30.19).
* `docs/specs/97_WEBFIG_IP_DHCP_SERVERS_DEFAULT_SUBTAB_PARALLEL_LOAD_AND_STATIC_LEASE_CREATE.md` — Subpestaña Predeterminada de Servidores DHCP, Carga Paralela y Creación de Leases Estáticos en WebFig IP (Hito 30.20).
* `docs/specs/98_WEBFIG_FIREWALL_DUAL_STACK_IPV4_IPV6_SELECTOR_AND_CRUD_PARITY.md` — Selector Dual-Stack IPv4/IPv6 y Paridad CRUD en Firewall WebFig (Hito 30.21).
* `docs/specs/99_WEBFIG_LAYER2_CATALOG_ACTIVE_PACKAGE_FILTER_AND_MISSING_PACKAGE_GRACEFUL_DEGRADATION.md` — Filtrado por Paquetes Activos en el Catálogo WebFig Capa 2 y Degradación Elegante ante Paquetes No Instalados (Hito 30.22).
* `docs/specs/100_SUBSCRIBERS_BULK_CSV_IMPORT_DRY_RUN_TEMPLATE_AND_ADMIN_RBAC.md` — Importación Masiva CSV de Clientes/ONUs con Simulación *Dry-Run*, Plantilla Descargable y RBAC (Hito 30.23).
* `docs/specs/101_NOC_WALLBOARD_AND_UNIFIED_MAP_L2_TOPOLOGY_LAYER_INTEGRATION.md` — Integración de la Capa de Topología Física L2 (MNDP/LLDP/PoE) en el Mapa Unificado y NOC Wallboard (Hito 30.24).
* `docs/specs/102_MAPS_AUTO_FIT_BOUNDS_DYNAMIC_CENTER_ON_FLEET_COORDINATES_AND_ROUTER_FALLBACK.md` — Auto-Encuadre Cartográfico (*Auto-Fit Bounds*) y Centrado Dinámico sobre Coordenadas de la Flota (Hito 30.25).
* `docs/specs/103_OPTICAL_BOXES_BULK_CSV_IMPORT_UPSERT_AND_SUBSCRIBER_CSV_AUTO_CREATE_MISSING_BOXES.md` — Importación Masiva CSV (*Upsert*) de Cajas NAP FTTH y Auto-Creación de Cajas Faltantes al Importar Abonados (Hito 30.26).
* `docs/specs/104_TENANT_HEADQUARTERS_GPS_COORDINATES_ON_CREATE_EDIT_AND_MAP_DEFAULT_CENTER.md` — Coordenadas GPS de Sede Principal (*HQ Coordinates*) por Empresa en Alta/Edición y Centro Predeterminado de Mapas (Hito 30.27).
* `docs/specs/105_TENANT_UPDATE_DECIMAL_JSONB_AUDIT_SERIALIZATION_FIX_AND_HQ_MAP_FALLBACK.md` — Serialización Segura de `Decimal` en Columnas `JSONB` de Auditoría WORM y Fallback de Coordenadas HQ (Hito 30.28).
* `docs/specs/106_OPTICAL_BOXES_CSV_BUTTON_VISIBILITY_PARITY_AND_AUTH_HQ_COORDINATES_SYNC.md` — Visibilidad del Importador CSV de Cajas NAP y Sincronización de Coordenadas HQ en Autenticación (Hito 30.29).
* `docs/specs/107_WEBFIG_FIREWALL_HEADER_ZERO_CLS_FIXED_SUBTABS_LAYOUT_AND_PROTO_QUERY_SYNC.md` — Cabecera Zero-CLS en Firewall WebFig, Subpestañas Fijas y Sincronización de `proto` en Query (Hito 30.30).
* `docs/specs/108_NOC_WALLBOARD_FULL_WIDTH_MAP_AND_FLOATING_TRANSLUCENT_EVENTS_HUD_OVERLAY.md` — Mapa de Ancho Completo en NOC Wallboard y Superposición Flotante Translúcida (`.wallboard-events-overlay`) de Eventos (Hito 30.31).
* `docs/specs/109_LOGIN_VIEW_SAFE_VERTICAL_SCROLL_ZERO_LOGO_CLIPPING_AND_2COL_BOOTSTRAP_REGISTER_GRID.md` — Scroll Vertical Seguro sin Recorte de Logo y Cuadrícula de 2 Columnas en Bootstrap/Registro de `LoginView.vue` (Hito 30.32).
* `docs/specs/110_SHELL_HEADER_DROPDOWN_STACKING_CONTEXT_ISOLATION_AND_WALLBOARD_HUD_ZERO_OVERLAP.md` — Aislamiento de Contexto de Apilamiento (`.rg-header` `z-index: 3000` sobre `.rg-main` `z-index: 1`) sin Solapamiento con el HUD del Wallboard (Hito 30.33).
* `docs/specs/111_NOC_WALLBOARD_AND_UNIFIED_MAP_DYNAMIC_THEME_TOKENS_PARITY.md` — Paridad de Tokens Dinámicos de Tema (`dark`, `light`, `noc-high-contrast`) en NOC Wallboard y Mapa Unificado (Hito 30.34).
* `docs/specs/112_LOGIN_VIEW_2COL_PASSWORD_FIELDS_BASELINE_ALIGNMENT_AND_SINGLE_LINE_LABELS.md` — Alineación de Línea Base y Etiquetas de Una Línea en Campos de Contraseña de 2 Columnas en `LoginView.vue` (Hito 30.35).
* `docs/specs/113_MCP_ZERO_TRUST_MAKER_CHECKER_28_CIS_FIELD_MAP_AND_DOC_UNIFICATION.md` — Gobernanza Zero-Trust MCP (6 Tools de Mutación bajo Maker-Checker), 28 Directivas CIS en Vivo, RBAC en Capa de Servicio y Unificación Documental (Hito 30.37; el cierre integral `v1.0.0` corresponde a `30.36`).
* `docs/specs/114_COMPREHENSIVE_SECURITY_WORM_RLS_WCAG_AND_INFRA_REMEDIATION.md` — Remediación Integral de los 65 Hallazgos de Auditoría: Validación Fail-Fast de Secretos en Producción, Listener `after_begin` para Persistencia PostgreSQL RLS Multi-Transacción, Secuencia Monótona `seq_num` y Lock Transaccional en Cadena WORM, Aislamiento `mcp_only`, Cierre Garantizado de Pools HTTPX, Endurecimiento Anti-SSRF/XSS/CSRF, Accesibilidad WCAG 2.1 AA, Paridad i18n, Nginx Non-Root, Defaults STIG y Pipelines CI/CD 11X (Hitos 30.38 y 30.41; complementado en `ROADMAP.md`/`TESTING.md` por `30.39` v1.2.0, `30.40` Bootstrap/2FA y `30.42` v1.3.0 con Tool MCP #23).
* `docs/specs/115_COMPREHENSIVE_REPO_AUDIT_REMEDIATION_SECURITY_TELEMETRY_WCAG_AND_GOVERNANCE.md` — Remediación Integral de Auditoría de Repositorio: Endurecimiento Safe Mode Anti-Inyección, Anti-SSRF/WORM/Workers/RLS (`0019`), Seguridad API/MCP/WebSockets/Schemathesis, Aislamiento Multi-Tenant RAM en Vue 3 + WCAG 2.1 AA + Nginx/PWA, Gobernanza QA 11X (`pnpm`, Trivy, CI/CD) y Unificación Documental (Hito 30.43).
* `docs/specs/116_KARATE_UI_E2E_FULLSTACK_CDP_AND_ROUTEROS_MOCK.md` — Rehabilitación y Modernización Full-Stack de Karate UI BDD (`ui_business_flow.feature`, 134 Escenarios) con Chromium Sidecar CDP (`playwright` `:9222`), `docker-compose.e2e.yml`, Autenticación Real `callonce`, Seeder Multi-Tenant y Simulador HTTPS/TOFU RouterOS v7 (Hito 30.44 — Completada y Certificada).
* `docs/specs/117_COMPREHENSIVE_REPO_AUDIT_REMEDIATION_WAVE2_SECURITY_SAFEMODE_AND_QA.md` — Remediación Integral de Auditoría del Repositorio (Oleada 2): Seguridad Zero-Trust WebFig L2/RBAC/2FA/IDOR/WORM/CSRF, Safe Mode en 2 Fases, Confiabilidad Workers/SSRF CGNAT+NAT64/STIG, Infraestructura Non-Root + `/metrics` Auth + SBOM CycloneDX 1.7 + WCAG 2.1 AA, y Paridad Documental/AST Graphify (Hito 30.45 — Olas 1, 2, 3 y 4.1 Completadas; Ola 4.2 diferida a `Spec 118`).
* `docs/specs/118_cpu_alerts_cis36_cve4_y_remediacion_integral.md` — Alertas Configurables de CPU (`Alembic 0021`, `27` claves `TENANT_FEATURE_DEFAULTS`, métrica Prometheus #9), Expansión CIS Benchmark a `36` Directivas (anti-lockout D4), Evaluación CVE con **CVSS v4.0** (`cvss_version`, `attack_vector`, `unanalyzed_cves`) y Remediación Integral `v1.3.0` (`Alembic 0022` + `tenant_rbac_role_overrides` + `FORCE RLS`, STIG `X-RoSGrid-Passive-Poll`, Step-Up `STEP_UP_2FA_INVALID`, IPAM `reserve-next`, FTP D5, Pub/Sub canónico `rg:pubsub:events:{tenant_id}`, Playwright/Leaflet/Canvas reales, BATS/ShellCheck y paridad documental Hito `30.46`).

### Anexos del Estándar Corporativo QA 11X (`docs/specs/qa-11x/` — 8 Documentos)

* `docs/specs/qa-11x/AI_MASTER_PROMPT.md` — Prompt maestro de ingeniería y auditoría para agentes IA bajo Estándar 11X.
* `docs/specs/qa-11x/ARCHITECTURE_C4.md` — Diagramas arquitectónicos C4 y flujos de contenedores efímeros.
* `docs/specs/qa-11x/FAQ.md` — Preguntas frecuentes técnicas de ejecución QA 11X en RoSGrid.
* `docs/specs/qa-11x/SECURITY.md` — Política de seguridad específica para entornos efímeros QA 11X.
* `docs/specs/qa-11x/ai-integration.md` — Guía de integración de agentes IA con AST Graphify y compuertas de calidad.
* `docs/specs/qa-11x/ci-cd-pipelines.md` — Arquitectura de pipelines CI/CD en `.github/workflows/`.
* `docs/specs/qa-11x/docker-troubleshooting.md` — Guía de diagnóstico y solución de problemas Docker en RoSGrid.
* `docs/specs/qa-11x/qa-philosophy.md` — Fundamentos filosóficos y reglas de calidad corporativa QA 11X.


---


## 5. Políticas Complementarias de Gobernanza 11X (Linters, Smoke Test --no-dev y UAT)

1. **Política Innegociable de Cero Diagnósticos de IDE y Linters Estáticos:**
   * Todo archivo versionado en el repositorio debe mantener 0 errores y 0 advertencias en:
     * **Pyrefly / IDE:** Analizador estático tipado de Python con búsqueda configurada en `pyrefly.toml`.
     * **SonarLint / Radon:** Complejidad cognitiva máxima de 15 por función y complejidad ciclomática Grado A (`< 5`).
     * **Hadolint / Docker Linter:** Prohibición de comodines (*globs*) en instrucciones `COPY` (ej. `COPY uv.lock*`) para prevenir fugas de ficheros no previstos.
     * **ShellCheck (`koalaman/shellcheck:stable`):** Cero advertencias y cero errores en la totalidad de scripts `.sh` del monorepo.

2. **Protocolo de Dependencias Inmutables y Validación de Arranque en Producción (`--no-dev`):**
   * El contenedor de producción instala estrictamente mediante `uv sync --frozen --no-dev --compile-bytecode` en `/app/.venv`.
   * Se prohíbe terminantemente la presencia de paquetes de prueba o desarrollo (`pytest`, `radon`, `freezegun`, `unittest.mock`) en el código fuente de `src/`.
   * **Compuertas de Verificación:**
     * Test unitario AST [test_production_no_dev_cleanliness.unit.py](../../fastapi/tests/core/test_production_no_dev_cleanliness.unit.py) ejecutado en la suite de `pytest`.
     * Smoke test inmutable [test_production_boot_smoke.py](../../fastapi/scripts/test_production_boot_smoke.py) ejecutado dentro del contenedor de producción verificando los submódulos de `src/` sin paquetes dev.

3. **Plan Maestro de Pruebas Manuales y Aceptación de Usuario (UAT 11X):**
   * Antes de cada pase a producción o liberación de release con `./scripts/build.sh`, es requisito mandatorio ejecutar y registrar la bitácora de aceptación formal definida en [docs/09_PLAN_MAESTRO_PRUEBAS_MANUALES_UAT.md](../09_PLAN_MAESTRO_PRUEBAS_MANUALES_UAT.md), evaluando el comportamiento en hardware MikroTik v7+ físico o CHR.
