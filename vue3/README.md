<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores) -->

# RoSGrid Frontend — Consola WebFig Multi-Tenant (Vue 3 + TypeScript)

Interfaz web táctica de alta densidad para la gestión centralizada multi-tenant de flotas **MikroTik RouterOS v7+** (`REST API /rest/*`), monitoreo NOC 24/7, inventario criptográfico Zero-Trust y gobernanza humana.

---

## Arquitectura

- **Núcleo SPA:** Vue 3 (`<script setup lang="ts">`), TypeScript estricto (`strict: true`), Vite 5 y Pinia (`shallowRef` para colecciones masivas de red).
- **Consola WinBox WebFig & KeepAlive:** Espacio de trabajo por router con caché en memoria `<KeepAlive :max="5">` (cola FIFO/LRU de hasta 5 pestañas activas).
- **Safe Mode Transaccional (60s):** Mecanismo Dead Man's Switch en dos fases (`confirm` / `rollback` / `verify`) para prevenir bloqueos remotos en RouterOS.
- **Gobernanza Maker-Checker (`HTTP 202`):** Intercepción automática de mutaciones sensibles y sincronización en tiempo real mediante eventos WebSocket y bandeja de aprobaciones.
- **Telemetría Efímera en RAM:** Buffers circulares `Float32Array` (`useTelemetryRingBuffer`) y renderizado Canvas 2D sin saturación del DOM ni almacenamiento persistente en navegador.
- **Cliente HTTP Zero-Trust (`src/api/httpClient.ts`):** Inyección automática de `X-CSRF-Token`, claves `Idempotency-Key` UUIDv7 (preservadas en reintentos tras refresh `401` singleton) y normalización de errores (`extractApiErrorMessage`).
- **Aislamiento Multi-Tenant:** Limpieza determinista de stores en memoria mediante `sessionResetRegistry` / `resetTenantStores` al cerrar sesión o conmutar de empresa (`switchTenant`).
- **Bóveda Step-Up Auth:** Revelación efímera de credenciales (30s) con auto-purga en memoria.

---

## Comandos Docker bajo Regla Cero

> **Regla Cero:** Prohibido ejecutar `node`, `npm`, `pnpm`, `npx`, `vitest` o `eslint` directamente en el host. Todas las tareas de desarrollo y QA se ejecutan dentro de contenedores efímeros.

### Desde la raíz del repositorio (`Makefile` principal)

```bash
# Pruebas unitarias Vitest en Docker (sinfallas/base-node-ionic:26)
make test-frontend

# Chequeo de tipos (vue-tsc) y linting (eslint --max-warnings 0)
make lint

# Construcción de imagen Docker endurecida (Nginx non-root UID 101)
make build-local
```

### Desde `vue3/` (`vue3/Makefile` + `vue3/docker-compose.qa.yml`)

```bash
cd vue3

# Auditoría de dependencias, type-check, prettier y eslint (--max-warnings 0)
make qa-lint

# Pruebas unitarias y cobertura (>= 95% lines/statements, >= 78% branches, >= 55% functions)
make qa-unit

# Pruebas de mutación (Stryker)
make qa-mutation

# Pruebas E2E y accesibilidad WCAG 2.1 AA (Playwright + Axe en mcr.microsoft.com/playwright:v1.43.0-jammy)
make qa-e2e

# Auditoría Lighthouse CI (Performance >= 0.90, Accessibility >= 0.95)
make qa-perf

# Pruebas BDD Karate UI
make qa-bdd
```

### Ejecución efímera directa

```bash
docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp -v "$(pwd)/vue3:/app" -w /app sinfallas/base-node-ionic:26 \
  bash -c "npx vue-tsc --noEmit && npx eslint src e2e --ext .ts,.vue --max-warnings 0 && npx vitest run"
```

---

## Accesibilidad WCAG 2.1 AA

- **0 violaciones garantizadas:** Validación automática en rutas críticas mediante `@axe-core/playwright` (`wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa`) y Lighthouse CI (`>= 0.95` en Accesibilidad).
- **3 Temas Semánticos:** Oscuro táctico (`dark`), Claro (`light`) y Alto Contraste NOC (`noc-high-contrast`) definidos con tokens `--rg-*`.
- **Navegación y Semántica:** Landmarks únicos (`<header>`, `<nav>`, `<main id="main-content">`, `<footer>`), atajos de teclado (`Ctrl+K`, `F1` / `Alt+H`, `Escape`), etiquetas ARIA explícitas y respeto a `prefers-reduced-motion`.

---

## Estructura del Directorio

```text
vue3/
├── Dockerfile                  # Build multi-stage (Node 26 -> Nginx 1.27 Alpine non-root UID 101)
├── Makefile                    # Orquestación QA frontend en contenedores
├── docker-compose.qa.yml       # Servicios QA (ui-prod :8080, qa-vue3, ui-e2e, karatelabs, observabilidad)
├── nginx/default.conf          # Proxy inverso (/api/, /ws/, /health), CSP, HSTS, COOP y caché SPA
├── public/                     # Iconos PWA (192x192, 512x512), manifest.webmanifest y robots.txt
├── e2e/                        # Suites Playwright + Axe-Core (.e2e.ts)
├── test/                       # Escenarios de aceptación BDD Karate UI (.feature)
└── src/
    ├── api/                    # Cliente HTTP Zero-Trust e interceptores (httpClient.ts)
    ├── assets/                 # Tokens de diseño y temas CSS (themes.css)
    ├── components/             # Componentes reutilizables por dominio (admin, common, webfig, ipam, etc.)
    ├── composables/            # Lógica reactiva (useI18n, useContextualHelp, useDiagnosticsCollector, etc.)
    ├── data/                   # Catálogos bilingües de ayuda contextual y presets Capa 2
    ├── locales/                # Diccionarios i18n (es.json, en.json)
    ├── router/                 # Enrutador Vue Router con guards RBAC, feature flags y títulos dinámicos
    ├── stores/                 # Stores Pinia + sessionResetRegistry / resetTenantStores
    ├── types/                  # Contratos TypeScript estrictos
    ├── utils/                  # Utilidades de seguridad XSS/Prototype Pollution y formateadores
    └── views/                  # Vistas de página (Login, Dashboard, Inventario, WebFig, NOC, IPAM, etc.)
```
