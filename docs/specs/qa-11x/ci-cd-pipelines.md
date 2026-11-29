# Pipelines de CI/CD en RoSGrid (Integración Continua QA 11X)

Este documento describe la arquitectura real de Integración Continua de **RoSGrid** en `.github/workflows/`, donde los *runners* ejecutan exactamente las mismas compuertas en contenedores Docker efímeros (**Regla Cero**) que en el entorno local.

## 1. Principio de Paridad Local $\leftrightarrow$ CI

* **Cero instalaciones directas en el runner:** No usamos `actions/setup-node` ni `actions/setup-python` para instalar dependencias de RoSGrid en la máquina virtual de GitHub Actions.
* **Mismas imágenes y comandos:** Todo el trabajo ocurre dentro de `sinfallas/rosgrid-backend:local-test`, `sinfallas/base-python-uv:3.15`, `sinfallas/base-node-ionic:26`, `mcr.microsoft.com/playwright:v1.43.0-jammy`, `aquasec/trivy` y `sinfallas/remote-graphify`.

---

## 2. Workflows Reales Vigentes en `.github/workflows/`

RoSGrid divide la validación automatizada en cuatro pipelines dedicados (con acciones fijadas por SHA inmutable):

1. **[`.github/workflows/00-iac-audit.yml`](../../../.github/workflows/00-iac-audit.yml):**
   - Ejecuta `./scripts/verificar-secretos.sh` (detección preventiva de credenciales).
   - Ejecuta `./scripts/auditar-infra.sh` (`Trivy` IaC + vulnerabilidades FS en `uv.lock` y `pnpm-lock.yaml`, exigiendo `0 HIGH/CRITICAL`).
2. **[`.github/workflows/01-backend-qa.yml`](../../../.github/workflows/01-backend-qa.yml):**
   - Lint y tipado (`ruff check`, `ruff format --check`, `mypy --strict`, `bandit`, `radon`) + `lint_test_antipatterns.py`.
   - Pruebas unitarias aisladas (`pytest -m "not integration" --cov=src --cov-fail-under=95`) y build+smoke real de `fastapi/Dockerfile`.
   - Integración real contra PostgreSQL 17.2 + `eqalpha/keydb` + Alembic (`pytest -m integration`).
   - Escenarios BDD Karate API (`fastapi/test/api_test.feature` contra `http://api:8000`).
   - Regeneración efímera de grafos AST Graphify y compuerta `.agents/scripts/certify_task_completion.sh`.
3. **[`.github/workflows/02-frontend-qa.yml`](../../../.github/workflows/02-frontend-qa.yml):**
   - Auditoría de dependencias (`pnpm audit --prod`), `vue-tsc --noEmit`, `pnpm lint` completo (`eslint --max-warnings 0`) y `prettier --check`.
   - Pruebas unitarias Vitest (`>= 95%` lines/statements, `>= 78%` branches, `>= 55%` functions) y verificación de `0` componentes `.vue` huérfanos.
   - Compilación y smoke real de `vue3/Dockerfile` (`nginx -t`, no-root, cabeceras únicas), pruebas E2E + `@axe-core/playwright` (`0` violaciones WCAG 2.1 AA) y Lighthouse CI (`lighthouserc.cjs`, atacando `http://ui-prod:8080`).
4. **[`.github/workflows/03-e2e-real.yml`](../../../.github/workflows/03-e2e-real.yml):**
   - Integración E2E full-stack real (Karate API, Karate UI `@smoke`, Playwright real sobre stack completo con `rosgrid-worker` + `webhook_smtp_sink.py`), suite BATS + ShellCheck (`make qa-bats`) y escaneo `trivy image`.

---

## 3. Flujo de Validación de DAST, Caos y Producción Local

* **DAST (OWASP ZAP Baseline):** Se ejecuta contra el servicio interno de FastAPI en puerto `:8000` (`cd fastapi && make qa-dast`, apuntando a `http://api:8000`).
* **Caos y Carga (`--profile chaos`):** `Pumba` + `Locust` + `Prometheus` (`cd fastapi && make qa-chaos`).
* **Validación de Producción Local (Pre-Release):** Antes de publicar imágenes multi-arquitectura con `./scripts/build.sh`, se ejecuta obligatoriamente `./scripts/probar-prod-local.sh` sobre `docker-compose.prod.local.yml`.
* **Limpieza Segura:** Al cerrar cualquier ejecución en local o CI se invoca `./scripts/limpieza.sh` (o `make clean`) para destruir redes/contenedores temporales y normalizar permisos sin `sudo`.
