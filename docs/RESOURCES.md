# 📚 Recursos Técnicos, Estándares e Imágenes Oficiales (RoSGrid)

Este documento centraliza las referencias técnicas, imágenes oficiales de Docker, estándares criptográficos y guías internas utilizadas en el desarrollo y operación de **RoSGrid**.

---

## 1. Documentación Interna del Repositorio

### Manuales Operativos, de Despliegue y Referencia de API (`docs/`)

- [`docs/MANUAL_ADMINISTRADOR_E_INSTALADOR.md`](./MANUAL_ADMINISTRADOR_E_INSTALADOR.md) — Manual integral para administradores de sistemas, DevOps e instaladores (PDF-ready).
- [`docs/MANUAL_USUARIO_Y_OPERADOR_NOC.md`](./MANUAL_USUARIO_Y_OPERADOR_NOC.md) — Manual integral para operadores NOC, ingenieros de red y técnicos de campo (PDF-ready).
- [`docs/01_GUIA_DESPLIEGUE_Y_ENTORNO.md`](./01_GUIA_DESPLIEGUE_Y_ENTORNO.md) — Variables `.env`, generación de llaves criptográficas, motor **KeyDB Multi-Hilo** predeterminado vs. perfil **DragonflyDB** de alta escala, despliegue Docker Compose, auto-migración con `pg_advisory_lock` y compilación con `./scripts/build.sh`.
- [`docs/02_PREPARACION_MIKROTIK_ROUTEROS_V7.md`](./02_PREPARACION_MIKROTIK_ROUTEROS_V7.md) — Configuración paso a paso de RouterOS v7.13+ (`www-ssl`, certificados autofirmados para TOFU, permisos API y funcionamiento del *Safe Mode*).
- [`docs/03_MANUAL_ADMIN_MULTITENANT_Y_SEGURIDAD.md`](./03_MANUAL_ADMIN_MULTITENANT_Y_SEGURIDAD.md) — Gestión de empresas (Tenants), **19 Feature Flags**, los 11 roles RBAC, matriz de permisos por router, Bóveda *Step-Up Auth* (30s) y *Kill-Switch*.
- [`docs/04_MANUAL_OPERATIVO_WEBFIG_NOC_Y_BACKUPS.md`](./04_MANUAL_OPERATIVO_WEBFIG_NOC_Y_BACKUPS.md) — Operación de Capa 1 y Capa 2, gráficas efímeras `RingBuffer` sobre `<canvas>` 2D, *Maker-Checker*, comparador Diff `.rsc` estilo Git, importador CSV y Wallboard NOC.
- [`docs/05_AUDITORIA_FORENSE_Y_ARQUITECTURA.md`](./05_AUDITORIA_FORENSE_Y_ARQUITECTURA.md) — Guía del rol `AUDITOR`, verificación criptográfica WORM, ADR sobre la exclusión deliberada de terminal CLI/SSH libre y diagramas de arquitectura AST generados con Graphify.
- [`docs/06_REFERENCIA_COMPLETA_API_REST_Y_WEBSOCKETS.md`](./06_REFERENCIA_COMPLETA_API_REST_Y_WEBSOCKETS.md) — Especificación completa de todos los endpoints `/api/v1/*` (incluyendo `/api/v1/mcp`) y canales `/ws/v1/*` (cabeceras `X-CSRF-Token`, `Idempotency-Key`, payloads JSON y uso de `SERVICE_ACCOUNT`), supliendo a Swagger/ReDoc en producción.
- [`docs/07_GUIA_INTEGRACION_IA_MCP_HERMES_Y_CLAUDE.md`](./07_GUIA_INTEGRACION_IA_MCP_HERMES_Y_CLAUDE.md) — Manual técnico del servidor MCP v2 protegido (`POST /api/v1/mcp` JSON-RPC 2.0 Streamable HTTP) para conectar **Hermes Agent** y **Claude**, con catálogo de las **36 Tools semánticas**, **12 Playbooks SOP** (`prompts/*`), **4 Resources** (`resources/*`) y gobierno Maker-Checker.
- [`docs/08_PIPELINE_VALIDACION_LOCAL_PRODUCCION.md`](./08_PIPELINE_VALIDACION_LOCAL_PRODUCCION.md) — Pipeline de validación de producción local en 6 fases (`./scripts/probar-prod-local.sh`) y suite Front-Back (**76 verificaciones** UI-API).
- [`docs/09_PLAN_MAESTRO_PRUEBAS_MANUALES_UAT.md`](./09_PLAN_MAESTRO_PRUEBAS_MANUALES_UAT.md) — Plan Maestro de Pruebas Manuales UAT 11X (**88 casos UAT**, `UAT-01` a `UAT-88`, sobre hardware RouterOS v7.13+).
- [`docs/10_REPORTE_INVESTIGACION_PYTHON_3_15.md`](./10_REPORTE_INVESTIGACION_PYTHON_3_15.md) — Reporte técnico de migración a Python 3.15 (`sinfallas/base-python-uv:3.15`).
- [`docs/11_REPORTE_INVESTIGACION_NODE_26.md`](./11_REPORTE_INVESTIGACION_NODE_26.md) — Reporte técnico de migración a Node.js 26 LTS (`sinfallas/base-node-ionic:26`).
- [`docs/12_DISENO_TOPOLOGIA_L2_SYSLOG_Y_AUTOMATIZACION.md`](./12_DISENO_TOPOLOGIA_L2_SYSLOG_Y_AUTOMATIZACION.md) — Topología física L2 (MNDP/LLDP/PoE), colector Syslog UDP `5514`, matriz CVE y actualizaciones PoE-Aware.
- [`docs/13_MANUAL_MAPA_RED_BIMODAL_Y_OPERACIONES_CAMPO.md`](./13_MANUAL_MAPA_RED_BIMODAL_Y_OPERACIONES_CAMPO.md) — Operación del mapa bimodal (Corporativo vs. ISP/FTTH), cajas NAP y flujo móvil de técnicos de campo.

### Enciclopedia de Especificaciones (`docs/specs/`)

- [`docs/specs/00_MASTER_INDEX_AND_11X_GOVERNANCE.md`](./specs/00_MASTER_INDEX_AND_11X_GOVERNANCE.md) — Índice maestro, reglas globales, licencia GPLv3 y gobernanza QA 11X (**120 documentos**, Specs `00` a `119`).
- `docs/specs/01` a `docs/specs/08` — Infraestructura Docker inmutable, esquema PostgreSQL 17 RLS/WORM/BRIN, KeyDB/RESP, criptografía, RBAC de 11 roles y cliente RouterOS v7 TOFU/Safe Mode con pool TLS Keep-Alive.
- `docs/specs/09` a `docs/specs/17` — Arquitectura Backend FastAPI (`ORJSONResponse` + `uvloop`), endpoints de Capa 1, motor universal de Capa 2, Maker-Checker, Backups Diff Git, WebSockets de telemetría efímera y Workers asíncronos.
- `docs/specs/18` a `docs/specs/23` — Arquitectura Frontend Vue 3 Zero-Trust (`shallowRef`), sistema de diseño táctico NOC (`WCAG 2.1 AA` + *Virtual Scrolling*), mapa OpenStreetMap (`Leaflet`), consola WebFig con `<KeepAlive :max="5">` y `TelemetryRingBuffer` sobre `<canvas>` 2D.
- `docs/specs/24` a `docs/specs/29` — Suites de certificación del Estándar Corporativo **QA 11X** y directorio `docs/specs/qa-11x/`.
- `docs/specs/30` a `docs/specs/55` — Servidor MCP protegido, despliegue distribuido, módulo ISP, suite corporativa, 27 claves de configuración por tenant (19 Feature Flags booleanos), automatización de flota, grounding oficial MikroTik, WebFig L1/L2 Next-Gen, **36 directivas CIS**, ayuda contextual y observabilidad Prometheus/Grafana (9 métricas).
- `docs/specs/56` a `docs/specs/78` — Remediación CVE + actualización CHR/RouterBOARD, paridad FTTH/NAP/IPAM/BNG, Zero 403 Dead-Ends, endurecimiento DISA ASD STIG V6R5 / OWASP v4.2 (`Spec 68`), conector NIST NVD v2.0 (`Spec 71`), Support Bundle & SIEM (`Spec 72`), Safe Mode en 2 fases (`Spec 74`) y poller híbrido de abonados (`Spec 78`).
- `docs/specs/79` a `docs/specs/112` — Evolución integral del Hito 30 (`30.1`–`30.35`): unificación visual, notificaciones in-app (`Alt+N`), pruebas Anti-Silo, prevención PPPoE fantasma, importación masiva CSV, coordenadas HQ por tenant, paridad Dual-Stack IPv4/IPv6, Wallboard HUD translúcido y temas `var(--rg-*)`.
- `docs/specs/113` a `docs/specs/119` — Gobernanza Zero-Trust MCP (`Spec 113`), remediación integral de seguridad/RLS/WORM/WCAG (`Spec 114`), cierre de auditoría v1.3.0 ([`Spec 115`](./specs/115_COMPREHENSIVE_REPO_AUDIT_REMEDIATION_SECURITY_TELEMETRY_WCAG_AND_GOVERNANCE.md)), rehabilitación E2E full-stack Karate UI ([`Spec 116`](./specs/116_KARATE_UI_E2E_FULLSTACK_CDP_AND_ROUTEROS_MOCK.md)), remediación Oleada 2 / Hito `30.45` ([`Spec 117`](./specs/117_COMPREHENSIVE_REPO_AUDIT_REMEDIATION_WAVE2_SECURITY_SAFEMODE_AND_QA.md)), alertas CPU + 36 CIS + CVSS v4.0 + remediación integral Hito `30.46` ([`Spec 118`](./specs/118_cpu_alerts_cis36_cve4_y_remediacion_integral.md)) y evolución del Servidor MCP v2 a 36 Tools + 12 Prompts + 4 Resources ([`Spec 119`](./specs/119_MCP_ISP_FULL_DIAGNOSTICS_PROTOCOL_V2.md)).

### Herramientas y Scripts Canónicos de Automatización (`scripts/`)

- `scripts/actualizar-grafos-graphify.sh` — Extracción y reclustering de grafos AST para Backend y Frontend en contenedores Docker efímeros (`sinfallas/remote-graphify:latest`).
- `scripts/auditar-infra.sh` — Escaneo preventivo de vulnerabilidades y configuraciones erróneas IaC con Trivy en Docker.
- `scripts/verificar-secretos.sh` — Auditoría preventiva contra fuga de credenciales o tokens hardcodeados en Git.
- `scripts/validar-flota-real.py` — Pruebas de humo de alcanzabilidad e invariantes negativos contra routers MikroTik físicos reales.

---

## 2. Catálogo de Imágenes Oficiales y Motores en Memoria

| Imagen en Docker Hub / Registro | Rol en el Ecosistema RoSGrid |
| :--- | :--- |
| `sinfallas/rosgrid-backend:latest` | Imagen oficial inmutable de producción para `rosgrid-api` y `rosgrid-worker` (usuario no-root `10001`, `uvloop` + `orjson`). |
| `sinfallas/rosgrid-frontend:latest` | Imagen oficial inmutable de producción para `rosgrid-ui` sobre Nginx endurecido no-root (`8080`). |
| `eqalpha/keydb:alpine` | Motor en memoria **Multi-Hilo predeterminado** (`--server-threads 2`, ~35 MB RAM, licencia BSD-3-Clause). |
| `docker.dragonflydb.io/dragonflydb/dragonfly:v1.26.2` | Perfil opcional de **Alto Rendimiento** (*Shared-Nothing* `io_uring`) para flotas masivas ISP (> 300–500 routers). |
| `sinfallas/base-python-uv:3.15` | Imagen base de Python 3.15 + `uv` para desarrollo, construcción multi-stage y suite QA Backend. |
| `sinfallas/base-node-ionic:26` | Imagen base de Node 26 + `pnpm` para etapa builder de Frontend y validación estática/unitaria. |
| `sinfallas/karatelabs:latest` | Ejecutor de pruebas funcionales BDD Gherkin de caja negra para API y UI. |
| `sinfallas/remote-graphify:latest` | Extracción de grafos semánticos AST (`GRAPH_REPORT.md`) en Docker efímero vía `./scripts/actualizar-grafos-graphify.sh`. |

---

## 3. Documentación Oficial de MikroTik RouterOS v7+

- **Portal Oficial de Documentación RouterOS v7:** [https://manual.mikrotik.com/docs/introduction/](https://manual.mikrotik.com/docs/introduction/)
- **Índice Semántico Abierto (`llms.txt`):** [https://manual.mikrotik.com/llms.txt](https://manual.mikrotik.com/llms.txt)
- **Referencia CLI y REST API Oficial (`/rest/*`):** [https://manual.mikrotik.com/docs/cli-reference/](https://manual.mikrotik.com/docs/cli-reference/)
- **Documentación General RouterOS v7 (Routing, REST API, SFP, Certificados):** [https://manual.mikrotik.com/docs/](https://manual.mikrotik.com/docs/)
- **Endurecimiento y Certificados TLS (`www-ssl`):** [https://manual.mikrotik.com/docs/getting-started/securing-your-router.md](https://manual.mikrotik.com/docs/getting-started/securing-your-router.md)

---

## 4. Estándares Técnicos, RFCs y Normativas Aplicadas

- **Model Context Protocol (MCP) Specification:** Protocolo estándar abierto JSON-RPC 2.0 para la comunicación segura entre agentes LLM (Hermes, Claude) y servidores de contexto/herramientas ([modelcontextprotocol.io](https://modelcontextprotocol.io)).
- **Estándar Corporativo QA 11X:** [https://github.com/tecno-consultores/qa-testing-blueprints](https://github.com/tecno-consultores/qa-testing-blueprints)
- **NIST SP 800-38D:** Especificación de cifrado autenticado `AES-256-GCM` con `AAD` utilizado en la bóveda `router_credentials_vault`.
- **RFC 9106:** Algoritmo `Argon2id` para almacenamiento seguro de contraseñas resistentes a ataques por GPU/ASIC.
- **RFC 6238:** *Time-Based One-Time Password (TOTP)* para autenticación multifactor y desafíos *Step-Up Auth*.
- **RFC 9562 (UUIDv7):** Identificadores únicos ordenables temporalmente para llaves primarias y cabeceras `Idempotency-Key`.
- **W3C WCAG 2.1 Nivel AA:** Directrices de accesibilidad web validadas automáticamente mediante `@axe-core/playwright`.
- **OpenStreetMap & Leaflet:** Cartografía libre utilizada para la georreferenciación de nodos sin dependencia de servicios propietarios de pago.

---

## 5. Laboratorio Recomendado para Pruebas (EVE-NG + MikroTik CHR)

Para validar RoSGrid en entornos de pre-producción se recomienda una topología en **EVE-NG** con al menos 3 nodos **MikroTik Cloud Hosted Router (CHR) v7.13+**:

1. **`R1-CORE-EVENG`:** Enrutador de borde con sesiones BGP e interfaces de subida ECMP.
2. **`R2-BORDE-EVENG`:** Enrutador de distribución con adyacencias OSPF, VLANs 802.1Q y reglas de Firewall/Mangle.
3. **`R3-BRAS-EVENG`:** Concentrador de última milla con servidor PPPoE activo, `Simple Queues` y perfiles de clientes.
