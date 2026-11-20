# Guía de Pruebas y Validación para API (FastAPI — RoSGrid)

Este documento define las instrucciones corporativas **QA 11X** para generar, estructurar y ejecutar pruebas automatizadas en el Backend FastAPI de **RoSGrid** (`fastapi/`), garantizando aislamiento total bajo la **Regla Cero** (100% contenedores Docker efímeros).

## 1. Reglas Estrictas de Ejecución (Docker Efímero y Caché)

**NUNCA** instales dependencias de Python localmente ni ejecutes `pytest`, `ruff`, `mypy` o `uv` en el sistema host. Toda ejecución ocurre de forma efímera y no-root a través de `fastapi/Makefile` y `fastapi/docker-compose.qa.yml` reutilizando el volumen `fastapi_uv_cache`:

* **API, pruebas unitarias, integración y estrés:** `sinfallas/base-python-uv:3.15` (junto con `postgres:17.2-alpine` y `eqalpha/keydb:alpine`).
* **Pruebas BDD de caja negra:** `sinfallas/karatelabs:1.5.1`.
* **Seguridad Dinámica (DAST):** `zaproxy/zap-stable:2.15.0`.
* **Ingeniería del Caos y Observabilidad:** `gaiaadm/pumba:0.10.1` y `prom/prometheus:v2.55.1`.
* **Contexto AST IA:** Script canónico `./scripts/actualizar-grafos-graphify.sh` sobre `sinfallas/remote-graphify`.

## 2. Pila Tecnológica Requerida

1. **Calidad y Tipado:** `ruff` (`check` + `format`) y `mypy --strict`.
2. **Seguridad Estática (SAST):** `pip-audit` (CVEs en dependencias) y `bandit`.
3. **Seguridad Dinámica (DAST):** `OWASP ZAP` (*Baseline Scan* contra `http://api:8000`).
4. **Deuda Técnica:** `radon` (`Average complexity: A` <= 5.0 y MI Grado A/B).
5. **Profiling:** `py-spy` (*Flamegraphs* sobre event loop `uvloop`).
6. **Lógica Unitaria e Intercepción:** `pytest`, `pytest-cov` (`>= 95%`), y `pytest-mock`.
7. **Fuzzing y Contratos:** `schemathesis` (validación sobre OpenAPI en entorno QA).
8. **Comportamiento (BDD):** `Karate Labs` (`fastapi/test/api_test.feature`).
9. **Pruebas de Mutación:** `mutmut`.
10. **Ingeniería del Caos:** `Pumba` + `Locust` + `Prometheus`.
11. **Observabilidad:** `prometheus-fastapi-instrumentator` (`GET /metrics` protegido con `ROSGRID_PROMETHEUS_SCRAPE_TOKEN` en producción/staging).

## 3. Arquitectura de las Pruebas

### A. Observabilidad en Código
En `fastapi/src/main.py`, `Instrumentator().instrument(app).expose(...)` expone `/metrics` protegido mediante `Depends(_verify_metrics_scrape_token)` fuera de desarrollo/QA.

### B. Lógica Interna y Mocking (`pytest` + `AsyncClient` + `pytest-mock`)
* **Frontera Estricta (Tool Boundary):** Todas las pruebas unitarias aisladas DEBEN residir en `fastapi/tests/` siguiendo el patrón `*.unit.py` o `*.spec.py` (ejecutadas con `-m "not integration"`).
* **Pruebas de Integración:** Viven bajo `fastapi/tests/integration/` marcadas con `@pytest.mark.integration` contra PostgreSQL 17 y KeyDB reales (`make qa-integration`).

### C. Comportamiento y Caja Negra (`Karate Labs`)
* Escenarios Gherkin en `fastapi/test/api_test.feature` ejecutados contra `http://api:8000` (`make qa-bdd`).

### D. Ingestión Inteligente (Grafos AST Graphify)
* Antes de refactorizar endpoints o servicios, inspecciona `fastapi/graphify-out/GRAPH_REPORT.md` y ejecuta `.agents/scripts/inspect_blast_radius.py`.

## 4. Comandos de Ejecución en Docker (`fastapi/Makefile`)

```bash
# Paso 0: Actualizar grafo AST de Backend
../scripts/actualizar-grafos-graphify.sh fastapi

# Paso 1: Linting, SAST, Radon y pip-audit
make qa-lint

# Paso 2: Pruebas unitarias (>= 95% cobertura) e integración PostgreSQL/RLS
make qa-unit
make qa-integration

# Paso 3: Contratos BDD Karate API, DAST y Mutación
make qa-bdd
make qa-dast
make qa-mutation

# Paso 4: Caos y Observabilidad
make qa-chaos
```
