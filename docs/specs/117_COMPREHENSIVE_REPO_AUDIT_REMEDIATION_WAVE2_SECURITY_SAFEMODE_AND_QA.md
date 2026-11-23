# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

# Especificación 117: Remediación Integral de Auditoría del Repositorio (Oleada 2) — Seguridad Zero-Trust, Safe Mode en 2 Fases, Infraestructura Non-Root, QA 11X y Paridad Documental (Hito 30.45)

- **Estado:** `✅ COMPLETADA (Olas 1, 2, 3 y 4.1 — Ola 4.2 diferida explícitamente a Spec 118)`
- **Hito / Versión Objetivo:** `30.45` (`v1.3.0`)
- **Alcance:** Remediación transversal ejecutada en 4 oleadas progresivas (`Ola 1`: commit `6d1d963`; `Ola 2`: commit `43e33d9`; `Ola 3`: commit `aae43a4`; `Ola 4.1`: cierre documental, `docs/examples/`, `.agents/`, AST Graphify y certificación `10/10`).
- **Referencias Cruzadas:** [Índice Maestro](./00_MASTER_INDEX_AND_11X_GOVERNANCE.md), [Spec 115](./115_COMPREHENSIVE_REPO_AUDIT_REMEDIATION_SECURITY_TELEMETRY_WCAG_AND_GOVERNANCE.md), [Spec 116](./116_KARATE_UI_E2E_FULLSTACK_CDP_AND_ROUTEROS_MOCK.md), [`ROADMAP.md`](../../ROADMAP.md) y [`TESTING.md`](../../TESTING.md).

---

## 1. Contexto y Arquitectura de Remediación por Oleadas

Tras certificar el Hito `30.44` (`Spec 116`) con ejecución full-stack de Karate UI (`133/133`), una segunda auditoría forense integral del repositorio identificó brechas residuales de seguridad Zero-Trust, confiabilidad operativa en workers/Safe Mode, endurecimiento Docker/Nginx/QA y desincronización documental en manuales, `docs/examples/` y referencias de gobernanza.

Para garantizar estabilidad continua y aislamiento de regresiones, la remediación del **Hito `30.45`** se estructuró en cinco bloques, completando las **Olas 1, 2, 3 y 4.1** y difiriendo la **Ola 4.2** hacia una especificación dedicada (`Spec 118`):

```mermaid
flowchart LR
    W1["Ola 1 (6d1d963)<br>Seguridad Crítica, RBAC/2FA,<br>WebFig L2, RLS/WORM/CSRF & XSS"] --> W2["Ola 2 (43e33d9)<br>Confiabilidad Operativa, Safe Mode 2F,<br>SSRF CGNAT/NAT64, Workers & 57 Mutaciones UI"]
    W2 --> W3["Ola 3 (aae43a4)<br>Docker/Nginx Non-Root, /metrics Auth,<br>WCAG 2.1 AA, SBOM 1.7 Dual & QA 11X"]
    W3 --> W41["Ola 4.1 (Cierre Spec 117)<br>Spec 117, Docs, Prometheus/SECURITY,<br>docs/examples/**, .agents/ & Graphify AST"]
    W41 -.->|"Deferencia controlada"| W42["Ola 4.2 -> Spec 118<br>Refactors estructurales de mayor radio"]
```

---

## 2. Decisiones de Diseño Acordadas (9 Pilares de Remediación)

1. **Particionamiento Progresivo y Deferencia Explícita (`Ola 4.2` $\rightarrow$ `Spec 118`):** Aislar las correcciones críticas de seguridad, confiabilidad, infraestructura/QA y documentación (Olas 1, 2, 3 y 4.1) respecto de refactorizaciones estructurales de mayor alcance (p. ej. consolidación definitiva entre los 11 roles RBAC de Backend y los 2 alias heredados `SECURITY_OFFICER`/`BILLING_ADMIN` en Frontend, *resuelta posteriormente durante la auditoría `M2` de `v1.3.0` con paridad exacta `11×30` FE/BE*), evitando alterar contratos funcionales antes del cierre inicial de `Spec 117`.
2. **Autorización *Fail-Closed* y Pre-Validación Antes de Maker-Checker:** Reordenar las comprobaciones de pertenencia al tenant, matriz por router (`UserRouterPermission`) y flags granulares de perfil *antes* de crear solicitudes `approval_requests`, manteniendo la inmutabilidad de `SUPERADMIN_GLOBAL` y cerrando vectores IDOR, escalación de privilegios y omisiones de Step-Up 2FA (`admin_totp_code`).
3. **Blindaje WebFig L1/L2, Reordenamiento Seguro y *Safe Mode* Determinista:** Neutralizar *path traversal* y *parent-bypass* en WebFig Capa 2 (`webfig_layer2.py`), proteger la cadena `input` en Firewall y rutas críticas, conservar el *Dead Man's Switch* cuando ocurre un timeout de red (`SafeModeRollbackTriggeredError`), aplicar selector determinista de reversión en creación (`before_state` y filtro de `passphrase` en WiFi), y bloquear expansión recursiva de variables en plantillas masivas.
4. **Integridad Forense WORM, Sesiones STIG, CSRF e Idempotencia Endurecida:** Evaluar `X-Forwarded-For` de derecha a izquierda sobre proxies confiables, sanitizar secretos en `audit_logs`, rechazar con `HTTP 413` cargas excesivas en `IdempotencyMiddleware`, reforzar exclusiones `CSRFProtectionMiddleware`, e implantar timeout de inactividad STIG con heartbeat `NOC_MONITOR`, rotación atómica en Lua para `refresh_token` y purga `ZREMRANGEBYSCORE` en KeyDB.
5. **Confiabilidad de Workers, Liberación de Pool DB y Latido Dual:** Cerrar sesiones SQLAlchemy antes de ejecutar I/O externo (HTTP/SMTP) en `health_monitor_worker.py`, `subscriber_status_poller.py`, `alert_dispatcher_worker.py` y `nightly_backup_worker.py`; aplicar rotación de bóveda en 2 fases anti-lockout; y supervisar loops hermanos en `runner.py` con latido dual (`/tmp/worker_heartbeat` + KeyDB).
6. **Defensa Anti-SSRF Dual-Stack y TLS *Fail-Closed*:** Bloquear rangos CGNAT (`100.64.0.0/10`) y NAT64 (`64:ff9b::/96`), validar DNS de forma asíncrona sin bloquear el bucle `uvloop`, encapsular literales IPv6 en salidas SIEM, exigir verificación TLS/TOFU estricta en `/tool/fetch` y `MikrotikRestClient`, y restringir el receptor Syslog a IPs/CIDR autorizados.
7. **Eliminación de Telemetría Sintética y Propagación Uniforme en Vue 3:** Erradicar valores fabricados de latencia/pérdida en `RouterContextHeader.vue`, `SubscribersMapView.vue` y `CorporateIpv6ManagerModal.vue`; romper recursiones en `ConfigTemplateEditorModal.vue`; migrar las 57 mutaciones WebFig al helper unificado `handleMutationResponse` (manejando `HTTP 202` Maker-Checker y Safe Mode en 2 fases); aislar `<KeepAlive>`; y completar Step-Up 2FA UI$\leftrightarrow$Backend en los 4 flujos críticos.
8. **Infraestructura Non-Root, Observabilidad Autenticada y Pirámide QA 11X en Docker:** Exigir `Authorization: Bearer <ROSGRID_PROMETHEUS_SCRAPE_TOKEN>` en `GET /metrics` fuera de desarrollo/QA, ajustar Nginx (`client_max_body_size 4m`, `$forwarded_proto` para proxies internos confiables con fallback `$scheme`), generar SBOM dual CycloneDX `1.7` (`Trivy 0.76.2`), mantener `0` vulnerabilidades `HIGH/CRITICAL`, y certificar Playwright (`19/19`) + Axe (`0` violaciones WCAG 2.1 AA) + LHCI + Karate API (`193/193`) + Karate UI (`134/134`) + `probar-prod-local.sh` (`29/29`).
9. **Paridad Documental 1:1, `docs/examples/**`, Gobernanza `.agents/` y Grafos AST Graphify:** Sincronizar manuales operativos, referencia REST/WS (`403` rutas reales, sin endpoints fantasma), `SECURITY.md`, `CONTRIBUTING.md`, plantillas `docs/examples/**`, parámetros reales de MCP en `mcp_tools.md` contra `mcp.py`, los 19 scripts vigentes en `.agents/scripts/` y los grafos AST raíz/backend/frontend (`graphify-out/`).

---

## 3. Trazabilidad de Hallazgos Remediados por Oleada

### 3.1 Ola 1 — Seguridad Crítica, Multi-Tenant e Integridad Forense (`6d1d963`)

- **WebFig Capa 2 y Bulk/Updates (`webfig_layer2.py`, `bulk_and_updates.py`):** Bloqueo de traversal en `ros_path`, prevención de bypass parental en RPCs, validación de flags granulares de escritura por router, bloqueo de sustitución recursiva en `_render_template_steps`, verificación de propiedad de tenant en trabajos masivos y verificación TLS en `/tool/fetch`.
- **CIS Benchmark, RBAC, 2FA, IDOR y Sesiones (`compliance.py`, `rbac/checker.py`, `users.py`, `sessions.py`, `auth.py`, `deps.py`):** Generación criptográfica aleatoria en remediación `CIS-CORP-8`, evaluación *fail-closed* con `HTTP 503` cuando corresponda, inmutabilidad de `SUPERADMIN_GLOBAL`, re-cifrado AAD de secretos TOTP ante cambios de contexto, y cierre de accesos IDOR en endpoints de inventario, IPAM, abonados, cajas ópticas, SD-WAN, WiFi y mantenimiento.
- **Cadena Forense WORM, CSRF, Idempotencia y Syslog (`audit.py`, `csrf.py`, `idempotency.py`, `syslog_collector.py`):** Resolución derecha-a-izquierda de `X-Forwarded-For` sobre proxies de confianza, redacción recursiva de secretos en bitácoras WORM, rechazo `413` en cuerpos sobredimensionados en idempotencia, aislamiento estricto de pre-autenticación en CSRF, y validación CIDR estricta en colector Syslog.
- **Frontend Forense, XSS y Stores (`security.ts`, `httpClient.ts`, `useAuthStore.ts`, `ImmutableAuditLogsView.vue`, `RgStepUp2FAModal.vue`):** Endurecimiento de sanitización HTML/URLs, manejo seguro de cookies/tokens CSRF y pruebas unitarias dedicadas en [`test_spec117_security_and_reliability.unit.py`](../../fastapi/tests/api/test_spec117_security_and_reliability.unit.py).

### 3.2 Ola 2 — Confiabilidad Operativa, Safe Mode 2 Fases, Workers y Estabilidad UI (`43e33d9`)

- **Cierre Step-Up 2FA UI$\leftrightarrow$Backend:** Envío efectivo del código TOTP de 6 dígitos (`admin_totp_code` / verificación previa) desde `VaultRevealModal.vue`, `RgMcpTokenModal.vue`, `UsersAndPermissionsView.vue` y `BulkOperationsAndUpdatesView.vue`.
- **Safe Mode 2 Fases y Pub/Sub:** Preservación de tareas de rollback en RouterOS ante timeouts (`SafeModeRollbackTriggeredError`), selector determinista para recursos recién creados sin filtrar `passphrase` en `wifi.py`, envío de `before_state` en `webfig_layer2.py`, y unificación del canal Pub/Sub `rg:pubsub:events:{tenant_id}` en `webfig_common.py`.
- **Workers, Pool DB, SSRF y Sesiones STIG:** Cierre de sesiones de base de datos antes de I/O HTTP/SMTP en los 4 workers principales, rotación de bóveda en 2 fases anti-lockout, supervisión con reinicio y latido dual en `runner.py`, bloqueo CGNAT + NAT64 y validación DNS asíncrona en `ssrf.py`, compatibilidad `bytes`/`str` en `diagnostic_governor.py`, encapsulado IPv6 SIEM en `diagnostics_and_siem.py`, timeout de inactividad STIG con heartbeat `NOC_MONITOR`, rotación Lua atómica y `ZREMRANGEBYSCORE` en `sessions.py`.
- **Telemetría Real y Estabilidad Vue 3:** Eliminación de métricas sintéticas en `RouterContextHeader.vue`, `SubscribersMapView.vue` y `CorporateIpv6ManagerModal.vue`; ruptura de recursión en `ConfigTemplateEditorModal.vue`; soporte completo de `to_ports` para `src-nat` en `RgFirewallRuleModal.vue`; protección `<KeepAlive>`, buffer circular O(1) en `useLiveTelemetryStore.ts`, RBAC *fail-closed* y migración de 57 mutaciones WebFig a `handleMutationResponse`, cubiertos por [`test_spec117_ola2_reliability.unit.py`](../../fastapi/tests/api/test_spec117_ola2_reliability.unit.py) y [`spec117Ola2Frontend.unit.ts`](../../vue3/src/views/spec117Ola2Frontend.unit.ts).

### 3.3 Ola 3 — Infraestructura Docker/Nginx, Observabilidad, WCAG 2.1 AA, SBOM Dual y Blindaje QA (`aae43a4`)

- **Hardening Infraestructura, Nginx y Observabilidad:** Protección obligatoria de `GET /metrics` con `ROSGRID_PROMETHEUS_SCRAPE_TOKEN` en producción/staging (`main.py`), mapeo `$forwarded_proto` en Nginx (`vue3/nginx/default.conf`), alineación de puertos Syslog y variables en `docker-compose*.yml` y `.env.example`, y verificación de `0` vulnerabilidades `HIGH/CRITICAL` con Trivy (`auditar-infra.sh`).
- **SBOM Dual CycloneDX `1.7` y Gobernanza `.agents/`:** Regeneración del SBOM unificado (`140 pkg:pypi/` + `58 pkg:npm/`) en [`docs/sbom/rosgrid-sbom.cdx.json`](../sbom/rosgrid-sbom.cdx.json) con Trivy `0.76.2`, poda de los 3 scripts obsoletos en `.agents/scripts/` y endurecimiento de `lint_test_antipatterns.py`, `verify_anti_silo_test_quality.py`, `verify_no_orphan_api_endpoints.py` y `certify_task_completion.sh`.
- **Calidad E2E, Accesibilidad y Suites Certificadas:** Ampliación de pruebas unitarias, BDD y E2E Playwright/Axe (`19/19`), Lighthouse CI, Karate API (`193/193`) y Karate UI (`134/134`), más validación completa `probar-prod-local.sh` (`29/29`).

### 3.4 Ola 4.1 — Documentación, `docs/examples/**`, Gobernanza `.agents/` y Cierre AST Graphify

- **Referencia API y Observabilidad:** Corrección de autenticación de `GET /metrics` (`Authorization: Bearer <ROSGRID_PROMETHEUS_SCRAPE_TOKEN>`), aclaración contractual de `POST /api/v1/operations/bulk-jobs` y `GET /api/v1/operations/bulk-jobs/{job_id}` (sin listado global `GET /bulk-jobs`), corrección de firma `DELETE .../webfig/layer2/resource/{ros_path}/{item_id}`, alineación a `403` rutas FastAPI y `195` escenarios BDD activos en [`docs/06_REFERENCIA_COMPLETA_API_REST_Y_WEBSOCKETS.md`](../06_REFERENCIA_COMPLETA_API_REST_Y_WEBSOCKETS.md), más actualización de [`docs/examples/prometheus/prometheus.yml`](../examples/prometheus/prometheus.yml), manuales maestros (`version: "1.3.0"`) y [`scripts/generar-sbom-cyclonedx.sh`](../../scripts/generar-sbom-cyclonedx.sh) (`CycloneDX 1.7`).
- **Políticas y Contribución:** Sincronización de [`SECURITY.md`](../../SECURITY.md) (límite HTTP `4MB` / CSV `2MB`, matriz RBAC unificada `11 Roles × 30 Acciones FE/BE`, cookies `__Host-rg_at` (`Path=/`) y `__Secure-rg_rt` (`Path=/api/v1/auth/refresh`), `$forwarded_proto` y detección de secretos vía `./scripts/verificar-secretos.sh` en `lefthook.yml`) y [`CONTRIBUTING.md`](../../CONTRIBUTING.md) (excepción `SPDX-License-Identifier: MIT` para utilitarios compartidos con `@sinfallas/mcp-qa-11x`, hooks `lefthook`/`instalar-hooks.sh` y umbrales reales de Vitest `95%` lines/statements, `78%` branches, `55%` functions).
- **Resincronización `docs/examples/**`, `docs/specs/` y `.agents/`:** Actualización de plantillas en `docs/examples/vue3/` (incluyendo `lighthouserc.cjs.example`), `docs/examples/fastapi/`, `docs/specs/qa-11x/`, documentación raíz (`README.md`, `TESTING.md`, `ROADMAP.md`, `CHANGELOG.md`, `fastapi/README.md`, `vue3/README.md`), manuales `01`, `05`, `07`, `10`, `11`, `12`, `INSTALL.md`, `RESOURCES.md`, estados de `docs/specs/` (`00`, `01`, `65`, `80`, `88`, `93`, `99`, `112`, `116`), catálogo real MCP en [`.agents/skills/rosgrid-noc-operator/references/mcp_tools.md`](../../.agents/skills/rosgrid-noc-operator/references/mcp_tools.md) y lista exacta de 19 scripts vigentes en [`AGENTS.md`](../../AGENTS.md) / [`.agents/README.md`](../../.agents/README.md).
- **Reconstrucción AST Graphify y Compuerta Final:** Ejecución completa de `./scripts/actualizar-grafos-graphify.sh --all`, actualización de conteos en [`docs/05_AUDITORIA_FORENSE_Y_ARQUITECTURA.md`](../05_AUDITORIA_FORENSE_Y_ARQUITECTURA.md), cero enlaces rotos en Markdown y cierre `10/10` en `./.agents/scripts/certify_task_completion.sh --strict`.

---

## 4. Métricas de Certificación Verificadas (Cierre Hito `30.45`)

| Capa / Compuerta | Resultado Certificado en Docker (Regla Cero) |
| :--- | :--- |
| **Backend Unit (`make test-backend`)** | **`868 passed`** (`95.03%` cobertura en `src/`) |
| **Frontend Unit (`make test-frontend`)** | **`90 archivos / 680 passed`** (`95.05%` lines/statements, `78%` branches, `55%` functions) |
| **Integración PostgreSQL 17 + RLS + Alembic (`make qa-integration`)** | **`2 passed`** |
| **Karate API BDD (`fastapi/test/api_test.feature`)** | **`193 passed, 0 failed`** (`~@ignore`) |
| **Karate UI BDD (`vue3/test/ui_business_flow.feature`)** | **`134 passed, 0 failed`** |
| **Playwright E2E + Axe WCAG 2.1 AA (`vue3/e2e/`)** | **`19 passed, 0 failed`** (`0` violaciones WCAG 2.1 AA) |
| **Lighthouse CI (`vue3/lighthouserc.cjs`)** | **OK** (`Perf >= 0.90`, `A11y >= 0.95`, `BP >= 0.90`, `SEO >= 0.90`) |
| **Validación Producción Local (`./scripts/probar-prod-local.sh`)** | **`29/29`** aserciones aprobadas |
| **Seguridad IaC/FS (`./scripts/auditar-infra.sh`) y SBOM** | **`0 HIGH/CRITICAL`** · CycloneDX `1.7` (**`140 pkg:pypi/` + `58 pkg:npm/`**) |
| **Compuertas `.agents/scripts/` (`certify_task_completion.sh --strict`)** | **`10/10 PASSED`** (`0` endpoints huérfanos sobre `403` rutas, `0` antipatrones, `0` secretos) |

---

## 5. Alcance Diferido (`Ola 4.2` $\rightarrow$ `Spec 118`)

Quedan explícitamente diferidas a la futura **Especificación 118 (`Ola 4.2`)** las mejoras arquitectónicas y refactorizaciones de mayor radio de impacto que no bloquean la seguridad ni la estabilidad de `v1.3.0`:

- Armonización unificada de roles legacy en Frontend (`SECURITY_OFFICER` / `BILLING_ADMIN`) frente al enum canónico de Backend (`SystemRoleEnum`, 11 roles): **completada en la auditoría `M2` de `v1.3.0` (`0` alias heredados, paridad `11×30` FE/BE)**.
- Desacoplamiento modular adicional y optimizaciones estructurales identificadas fuera del perímetro crítico de las Olas 1–4.1.

---

## 6. Actualización Post-Auditoría Pre-Producción `v1.3.0` (`M1` / `M2` / `M3` / `E2E`)

- **Backend (`M1` — Alembic `0001..0020`):** **`908 passed`** (`95.03%` cobertura), **`2/2` integración PG17 RLS**, **`195/195` Karate API canónico (`~@ignore`)** + **`149` escenarios E2E opacos Tier 1–4**.
- **Frontend (`M2`):** **`93 archivos / 744 passed`** (`95.68%` Stmts/Lines, `81.66%` Branches, `65.92%` Funcs), **`52/52` Playwright + Axe (`0` violaciones WCAG 2.1 AA)**, **`134/134` Karate UI (`16/16 @smoke`)**, paridad `11×30` RBAC FE/BE y `/topology/l2` dual.
