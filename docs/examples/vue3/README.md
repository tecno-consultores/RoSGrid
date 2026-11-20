# Guía de Pruebas y QA para Frontend (Vue 3 — RoSGrid)

Este documento define las reglas arquitectónicas corporativas (**QA 11X**) para generar, mantener y ejecutar pruebas automatizadas en el Frontend de **RoSGrid** (`vue3/`), utilizando exclusivamente contenedores Docker efímeros (**Regla Cero**).

## 1. Reglas Estrictas de Ejecución (Contenedores y Caché)

**NUNCA** instales dependencias de Node directamente en el host ni ejecutes comandos globales locales (`pnpm`, `npm`, `vitest`, `eslint`). Toda ejecución ocurre en contenedores efímeros usando el orquestador aislado `vue3/docker-compose.qa.yml` y el volumen de caché persistente (`vue3_pnpm_store_cache`).

* **Gestor de Paquetes y Zero-Trust:** `pnpm` sobre **Node 26 LTS** (`sinfallas/base-node-ionic:26`) con auditoría `pnpm audit --prod` y `.npmrc` con `ignore-scripts=true`.
* **Pruebas Unitarias, Linting y Mutación:** Contenedor `qa-vue3` (`sinfallas/base-node-ionic:26`).
* **Lighthouse CI y Playwright E2E:** Contenedor `ui-e2e` (`mcr.microsoft.com/playwright:v1.43.0-jammy`) apuntando a `http://ui-prod:8080` (`lighthouserc.cjs`).
* **Pruebas BDD (Caja Negra):** Contenedor `karatelabs` / topología full-stack `docker-compose.e2e.yml` (`make qa-ui` desde la raíz).
* **Observabilidad:** Contenedores `nginx/nginx-prometheus-exporter` (`:8080/stub_status`) y `prom/prometheus`.
* **Contexto AST IA:** Script canónico `./scripts/actualizar-grafos-graphify.sh` con `sinfallas/remote-graphify`.

## 2. Pila Tecnológica y Separación de Responsabilidades

### A. Lógica y Componentes Aislados (`Vitest` + `jsdom`)
* **Frontera Estricta (Tool Boundary):** Todas las pruebas unitarias aisladas DEBEN ubicarse en `src/` respetando el patrón `.unit.ts` o `.spec.ts`.
* **Regla:** Mockea todas las llamadas a la red. Umbrales mínimos en `vitest.config.ts`: `lines >= 95%`, `statements >= 95%`, `branches >= 78%`, `functions >= 55%` (reflejando lambdas sintéticas de eventos en plantillas Vue 3 SFC).

### B. Calidad de Código, Complejidad y SAST (`ESLint` + `Prettier` + `SonarJS`)
* `Prettier` formatea `.vue` y `.ts`.
* `eslint-plugin-sonarjs` (`cognitive-complexity <= 15`), `eslint-plugin-security` y `@typescript-eslint/no-explicit-any: error` con `--max-warnings 0`.

### C. Pruebas de Mutación Frontend (`Stryker`)
* Evalúa la solidez de las aserciones de Vitest sobre módulos críticos (`stryker.conf.json`, umbral `break: 75`).

### D. Regresión Visual, Accesibilidad y Rendimiento (`Playwright` + `@axe-core` + `Lighthouse CI`)
* **Frontera Estricta:** Las pruebas E2E viven en `e2e/*.e2e.ts` apuntando a `http://ui-prod:8080`.
* **Playwright / Axe:** `0` violaciones WCAG 2.1 A/AA.
* **Lighthouse CI (`lighthouserc.cjs`):** Performance `>= 0.90`, Accessibility `>= 0.95`, Best-Practices `>= 0.90`, SEO `>= 0.90`.

### E. Flujos de Negocio BDD (`Karate Labs`)
* Escenarios en `vue3/test/ui_business_flow.feature` ejecutados contra el stack full-stack (`docker-compose.e2e.yml`).

### F. Observabilidad (`Nginx Prometheus Exporter`)
* Scrape de métricas del servidor Nginx sin privilegios (`:8080/stub_status`) bajo `--profile observability`.

### G. Ingestión Inteligente (Grafos AST Graphify)
* Antes de modificar vistas o stores, consulta `vue3/graphify-out/GRAPH_REPORT.md` y lee `package.json`, `vitest.config.ts` y `.eslintrc.json`.

## 3. Comandos de Ejecución en Docker (`vue3/Makefile`)

```bash
# Paso 0: Actualizar grafo AST de Frontend
../scripts/actualizar-grafos-graphify.sh vue3

# Paso 1: Validación estática y pruebas unitarias
make qa-lint
make qa-unit
make qa-mutation

# Paso 2: Compilación y suites End-to-End (apuntando a http://ui-prod:8080)
make qa-perf
make qa-e2e
make qa-bdd

# Paso 3: Observabilidad
make qa-obs
```
