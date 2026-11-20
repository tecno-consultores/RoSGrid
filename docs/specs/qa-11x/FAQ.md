# Preguntas Frecuentes (FAQ) — QA 11X en RoSGrid

Este documento resuelve las dudas técnicas y operativas más comunes al ejecutar los flujos de pruebas y certificación QA 11X dentro del monorepo **RoSGrid** (complementario a [`docs/FAQ.md`](../../FAQ.md)).

## 🏗️ Filosofía y Ejecución

### ¿Por qué no puedo ejecutar `pnpm install`, `uv sync` o `pytest` directamente en el host?
Por la **Regla Cero**: garantiza inmutabilidad y paridad absoluta con los contenedores de producción (`sinfallas/rosgrid-backend` y `sinfallas/rosgrid-frontend`). Toda compilación, linting y prueba corre en contenedores efímeros (`make test`, `make lint`, `./scripts/make-docker.sh`).

### Lefthook o los hooks de Git bloquearon mi `git commit`, ¿qué hago?
Nuestra política es **"Fail & Forbid"**. Si el hook pre-commit (`./scripts/verificar-secretos.sh`, `ruff`, `eslint`, `shellcheck`) o `commitlint` rechazó el commit, **no uses `--no-verify`**. Corrige el formato, secreto o cabecera Conventional Commits en minúsculas (`<= 72` caracteres) y vuelve a intentar.

### La cobertura supera el 95%, ¿por qué sigue fallando `qa-lint` o `certify`?
Además de la cobertura, el pipeline audita:
1. Complejidad ciclomática (`Radon` Grado A promedio en Python) y cognitiva (`sonarjs/cognitive-complexity <= 15` en Vue 3/TS).
2. Reglas de formato y tipado (`ruff format --check`, `mypy --strict`, `vue-tsc --noEmit`, `prettier`, `eslint --max-warnings 0`).
3. Seguridad estática (`bandit`, `pip-audit`, `pnpm audit --prod`, `eslint-plugin-security`, `Trivy`).
4. Rendimiento y accesibilidad (`Lighthouse CI >= 90 / >= 95 A11y`, `@axe-core/playwright` 0 violaciones).
5. Guardrails arquitectónicos en `.agents/scripts/` (paridad ORM/Alembic, 0 endpoints huérfanos, 0 componentes Vue huérfanos, Anti-Silo y salud topológica AST).

### ¿Qué significa "contenedor efímero" y cómo se preservan los reportes?
Un contenedor efímero se crea con `--rm` y se destruye al finalizar. Los reportes y artefactos útiles (como cobertura o `graphify-out/`) se montan en volúmenes *bind* o se almacenan en `/tmp` dentro del contenedor para no contaminar el árbol Git.

## 🛡️ Herramientas y Casos Específicos

### ¿Por qué debo mockear la red en pruebas unitarias (`*.unit.py`, `*.unit.ts`)?
Para garantizar **determinismo, velocidad y aislamiento (`--network none`)**. Las pruebas unitarias usan `pytest-mock` y `vi.mock` para simular MikroTik RouterOS v7, PostgreSQL y KeyDB sin latencia ni dependencias externas. Las pruebas reales contra PostgreSQL 17 RLS viven separadas en `make qa-integration`, y el E2E contra el simulador HTTPS/TOFU en `make qa-ui`.

### ¿Qué diferencia hay entre SAST (`Bandit`/`ESLint`) y DAST (`OWASP ZAP`)?
* **SAST (Estático):** Analiza el código fuente en reposo antes de ejecutarlo (`bandit`, `eslint-plugin-security`, `ruff`).
* **DAST (Dinámico):** Ataca el contenedor FastAPI vivo en `http://api:8000` enviando peticiones reales para detectar cabeceras ausentes o fallos en tiempo de ejecución (`make qa-dast` en `fastapi/`).

### ¿Qué son las Pruebas de Mutación (`mutmut` / `Stryker`)?
Evalúan la calidad real de tus aserciones introduciendo fallos sintéticos (mutantes) en el código fuente y comprobando si las pruebas unitarias los detectan.

### ¿Para qué usar Karate Labs (BDD) si ya existen Pytest y Vitest?
Pytest y Vitest prueban lógica interna en aislamiento (caja blanca). **Karate Labs** ejecuta escenarios Gherkin de caja negra contra los servicios reales: API REST (`fastapi/test/api_test.feature`) y navegador real Chromium CDP en `docker-compose.e2e.yml` (`vue3/test/ui_business_flow.feature`).

### ¿Por qué FastAPI expone `/metrics` y Nginx `/stub_status`?
Permiten recopilar métricas RED y de proxy durante pruebas de carga/caos (`Locust + Pumba`) y en observabilidad de producción con Prometheus/Grafana sin almacenar series temporales en PostgreSQL (*Zero-Metrics Storage*).

### ¿Por qué Pumba (Caos) accede a `/var/run/docker.sock` en `fastapi/docker-compose.qa.yml`?
Solo se habilita bajo el perfil explícito `--profile chaos` en QA para inyectar latencia/jitter de red en contenedores de prueba. Nunca existe en manifiestos de producción (`docker-compose.prod.yml` ni `docker-compose.yml`).

## 🚨 Resolución de Problemas (Troubleshooting)

### ZAP (`qa-dast`) o contenedores QA reportan "Permission Denied"
Verifica que exportas `QA_UID=$(id -u)` y `QA_GID=$(id -g)` (los `Makefile` de `fastapi/` y `vue3/` ya lo hacen automáticamente) para evitar archivos propiedad de `root:root`. Si algún caché previo quedó bloqueado, ejecuta sin `sudo`:
```bash
./scripts/limpieza.sh
```

### Docker se quedó sin espacio o hay redes/contenedores colgados
Ejecuta el limpiador unificado no-root del repositorio:
```bash
./scripts/limpieza.sh --deep
```
*(Usa `--deep` o `--all` solo cuando quieras desmontar también los volúmenes y el stack local de pruebas).*

### El entorno E2E de Vue 3 falla por target de Nginx o Chromium
* Para Playwright y Lighthouse en `vue3/`: utiliza `cd vue3 && make qa-e2e` o `make qa-perf` (levantan automáticamente `ui-prod` en `:8080`).
* Para Karate UI BDD full-stack: utiliza desde la raíz `./scripts/make-docker.sh qa-ui-smoke` o `./scripts/make-docker.sh qa-ui` (orquesta `docker-compose.e2e.yml` con Chromium CDP sidecar `:9222` y simulador RouterOS v7).
