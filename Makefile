# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Makefile canónico para desarrollo local, automatización y gobernanza Level-11X

.PHONY: help audit test test-backend test-frontend qa-lint qa-unit qa-mutation qa-integration qa-api-e2e qa-ui qa-ui-smoke qa-e2e-real qa-bats smoke-fleet lint certify diff-coverage blast-radius blast-select release-gate graphify map build build-local release clean

help:
	@echo "Comandos canónicos de desarrollo y gobernanza para RoSGrid:"
	@echo "  make audit          - Ejecuta escaneo preventivo de seguridad (Trivy IaC & Vulnerabilidades en Docker)"
	@echo "  make test           - Ejecuta todas las pruebas unitarias (Backend >=95% y Frontend en Docker)"
	@echo "  make qa-unit        - Alias QA-11X de make test (Backend >=95% y Frontend en Docker)"
	@echo "  make test-backend   - Ejecuta pruebas unitarias de FastAPI con cobertura >=95% en Docker"
	@echo "  make test-frontend  - Ejecuta pruebas unitarias Vitest en Docker"
	@echo "  make qa-mutation    - Ejecuta pruebas de mutación Frontend (Stryker incremental) en Docker"
	@echo "  make qa-integration - Ejecuta pruebas de integración PostgreSQL RLS, KeyDB y Alembic en Docker"
	@echo "  make qa-api-e2e     - Ejecuta pruebas Karate API BDD (r1_r2 y v130) contra stack E2E en Docker"
	@echo "  make qa-ui-smoke    - Ejecuta la suite @smoke Karate UI BDD contra el stack full-stack y sidecar Chromium CDP"
	@echo "  make qa-ui          - Ejecuta los escenarios Karate UI BDD contra el stack full-stack y sidecar Chromium CDP"
	@echo "  make qa-e2e-real    - Ejecuta Playwright real (sin mocks API/WS) contra el stack E2E completo"
	@echo "  make qa-bats        - Ejecuta ShellCheck y suite BATS sobre scripts operativos en Docker"
	@echo "  make smoke-fleet    - Ejecuta Smoke Test de Flota Real (Negative Invariants) en Docker"
	@echo "  make lint           - Ejecuta linters y chequeo de tipos (ruff, mypy, vue-tsc, eslint)"
	@echo "  make qa-lint        - Alias QA-11X de make lint"
	@echo "  make certify        - Ejecuta el gate de certificación 11X (.agents/scripts/certify_task_completion.sh)"
	@echo "  make diff-coverage  - Audita cobertura diferencial (verify_diff_coverage.py) en Docker"
	@echo "  make blast-radius   - Inspecciona radio de impacto AST / señales Git (inspect_blast_radius.py) en Docker"
	@echo "  make blast-select   - Selecciona suites QA por radio de impacto AST (select_tests_by_blast_radius.py) en Docker"
	@echo "  make release-gate   - Evalúa compuerta multi-señal de preparación de release (release_readiness_gate.py) en Docker"
	@echo "  make graphify       - Extrae y actualiza los grafos AST de Graphify (Backend y Frontend en Docker)"
	@echo "  make map            - Abre los mapas interactivos AST de arquitectura en el navegador"
	@echo "  make build-local    - Construye imágenes locales de prueba (sinfallas/rosgrid-*:local-test)"
	@echo "  make release        - Publica imágenes multi-arquitectura oficiales en Docker Hub (./scripts/build.sh)"
	@echo "  make clean          - Limpia artefactos temporales y contenedores de prueba"

audit:
	@echo "🔒 [Audit] Iniciando escaneo preventivo de vulnerabilidades y seguridad (Shift-Left)..."
	@./scripts/auditar-infra.sh

test-backend: build-local
	@echo "🧪 [Test Backend] Ejecutando pytest (>=95% cobertura) en contenedor efímero..."
	@docker run --rm --restart=no --security-opt=no-new-privileges:true -u "$$(id -u):$$(id -g)" -e HOME=/tmp --entrypoint uv -e UV_PROJECT_ENVIRONMENT=/tmp/venv -e UV_CACHE_DIR=/tmp/uv-cache -e COVERAGE_FILE=/tmp/.coverage -e PYTHONPATH=/app/src -v $(CURDIR)/fastapi:/app -v $(CURDIR):/workspace:ro -w /app sinfallas/rosgrid-backend:local-test run --frozen --all-extras pytest -o addopts="" -o cache_dir=/tmp/pytest-cache --import-mode=importlib -m "not integration" --cov=src --cov-fail-under=95 tests/

test-frontend:
	@echo "🧪 [Test Frontend] Ejecutando vitest con cobertura en contenedor efímero..."
	@docker run --rm --restart=no --security-opt=no-new-privileges:true -u "$$(id -u):$$(id -g)" -e HOME=/tmp -e PNPM_HOME=/tmp/pnpm -e pnpm_config_store_dir=/tmp/.pnpm-store -v $(CURDIR)/vue3:/app -w /app sinfallas/base-node-ionic:26 sh -c "([ -d node_modules ] || pnpm install --frozen-lockfile) && npx vitest run --coverage"

qa-mutation:
	@$(MAKE) -C vue3 qa-mutation $(if $(STRYKER_ARGS),STRYKER_ARGS="$(STRYKER_ARGS)",)

qa-integration: build-local
	@echo "🗄️ [QA Integration] Ejecutando pruebas de integración PostgreSQL RLS (rosgrid_runtime NOSUPERUSER), KeyDB y Alembic en Docker..."
	@bash -lc 'set -euo pipefail; cleanup() { QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f fastapi/docker-compose.qa.yml down -v --remove-orphans >/dev/null 2>&1 || true; }; trap cleanup EXIT; cleanup; QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f fastapi/docker-compose.qa.yml up -d --wait --wait-timeout 60 rosgrid-db rosgrid-redis; DB_NET=$$(docker inspect fastapi_qa_db --format "{{json .NetworkSettings.Networks}}" | sed "s/^{\"//; s/\":.*//"); docker run --rm --restart=no --security-opt=no-new-privileges:true -u "$$(id -u):$$(id -g)" -e HOME=/tmp --network "$$DB_NET" --entrypoint sh -e UV_PROJECT_ENVIRONMENT=/tmp/venv -e UV_CACHE_DIR=/tmp/uv-cache -e COVERAGE_FILE=/tmp/.coverage -e PYTHONPATH=/app/src -e ROSGRID_DATABASE_URL="postgresql+asyncpg://rosgrid_runtime:cambiar_en_entorno_local@rosgrid_db:5432/rosgrid" -e ROSGRID_SYNC_DATABASE_URL="postgresql://rosgrid_user:cambiar_en_entorno_local@rosgrid_db:5432/rosgrid" -e ROSGRID_REDIS_URL="redis://:cambiar_en_entorno_local@rosgrid-redis:6379/0" -v "$(CURDIR)/fastapi:/app" -w /app sinfallas/rosgrid-backend:local-test -ec "uv sync --frozen --all-extras -q && uv run --frozen alembic upgrade head && uv run --frozen python scripts/provision_runtime_role.py && uv run --frozen pytest -o addopts=\"--strict-markers --import-mode=importlib\" -o cache_dir=/tmp/pytest-cache -m \"integration\" --no-cov tests/integration/"'

qa-api-e2e: build-local
	@echo "🧪 [QA API E2E] Ejecutando Karate API BDD (r1_r2 y v130) contra stack full-stack..."
	@bash -lc 'set -euo pipefail; cleanup() { QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f docker-compose.e2e.yml --profile api-e2e down -v --remove-orphans >/dev/null 2>&1 || true; }; trap cleanup EXIT; cleanup; QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f docker-compose.e2e.yml up -d --wait --wait-timeout 90 rosgrid-api mikrotik-mock; QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f docker-compose.e2e.yml --profile api-e2e run --rm -T karatelabs-api'

qa-ui-smoke: build-local
	@echo "🧪 [QA UI Smoke] Ejecutando escenarios @smoke Karate UI BDD contra stack full-stack + Chromium CDP..."
	@bash -lc 'set -euo pipefail; cleanup() { QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f docker-compose.e2e.yml down -v --remove-orphans >/dev/null 2>&1 || true; }; trap cleanup EXIT; cleanup; QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f docker-compose.e2e.yml up -d --wait --wait-timeout 90 ui-prod chrome-sidecar webhook-smtp-sink; QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f docker-compose.e2e.yml run --rm -T -e KARATE_TAGS="@smoke" karatelabs-ui mvn -B test -Dkarate.tags="@smoke"'

qa-ui: build-local
	@echo "🧪 [QA UI] Ejecutando suite completa Karate UI BDD contra stack full-stack + Chromium CDP..."
	@bash -lc 'set -euo pipefail; cleanup() { QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f docker-compose.e2e.yml down -v --remove-orphans >/dev/null 2>&1 || true; }; trap cleanup EXIT; cleanup; QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f docker-compose.e2e.yml up -d --wait --wait-timeout 90 ui-prod chrome-sidecar webhook-smtp-sink; QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f docker-compose.e2e.yml run --rm -T -e KARATE_TAGS="~@ignore" karatelabs-ui mvn -B test -Dkarate.tags="~@ignore"'

qa-e2e-real: build-local
	@echo "🌐 [QA E2E Real] Ejecutando Playwright real contra stack full-stack (Worker + Mock v7 + Webhook/SMTP Sink)..."
	@bash -lc 'set -euo pipefail; cleanup() { QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f docker-compose.e2e.yml --profile api-e2e down -v --remove-orphans >/dev/null 2>&1 || true; }; trap cleanup EXIT; cleanup; if [ ! -x "$(CURDIR)/vue3/node_modules/.bin/playwright" ]; then docker run --rm --restart=no --security-opt=no-new-privileges:true -u "$$(id -u):$$(id -g)" -e HOME=/tmp -e PNPM_HOME=/tmp/pnpm -e pnpm_config_store_dir=/tmp/.pnpm-store -v "$(CURDIR)/vue3:/app" -w /app sinfallas/base-node-ionic:26 pnpm install --frozen-lockfile; fi; QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f docker-compose.e2e.yml up -d --wait --wait-timeout 90 ui-prod rosgrid-worker webhook-smtp-sink mikrotik-mock; E2E_NET=$$(docker inspect rosgrid_e2e_ui --format "{{json .NetworkSettings.Networks}}" | sed "s/^{\"//; s/\":.*//"); docker run --rm --restart=no --security-opt=no-new-privileges:true --shm-size=1g -u "$$(id -u):$$(id -g)" -e HOME=/tmp -e CI=true -e UI_BASE_URL=http://ui-prod:8080 -e API_BASE_URL=http://rosgrid-api:8000 -e MOCK_BASE_URL=https://mikrotik-mock:8443 -e SINK_BASE_URL=http://webhook-smtp-sink:8095 -e SINK_SMTP_HOST=webhook-smtp-sink -e SINK_SMTP_PORT=1025 -e E2E_ADMIN_USERNAME=e2e_superadmin -e E2E_ADMIN_PASSWORD="$${E2E_ADMIN_PASSWORD:-MockE2eAdminPass2026!}" -e E2E_TOTP_SECRET="$${E2E_TOTP_SECRET:-JBSWY3DPEHPK3PXP}" --network "$$E2E_NET" -v "$(CURDIR)/vue3:/app" -w /app mcr.microsoft.com/playwright:v1.43.0-jammy bash -c "./node_modules/.bin/playwright test --config=playwright.real.config.ts"'

qa-bats:
	@echo "🐚 [QA BATS] Ejecutando ShellCheck y pruebas BATS sobre scripts operativos en Docker..."
	@docker run --rm --restart=no --network none --security-opt=no-new-privileges:true -u "$$(id -u):$$(id -g)" -e HOME=/tmp -v "$(CURDIR):/workspace:ro" -w /workspace sinfallas/base-bash-qa:latest bash -c "shellcheck -x scripts/*.sh fastapi/scripts/*.sh vue3/scripts/*.sh vue3/nginx/15-rosgrid-csp.envsh .agents/scripts/*.sh && bats tests/bats/"

smoke-fleet:
	@echo "🔍 [Smoke Fleet] Ejecutando Smoke Test de Flota Real (Negative Invariants) en Docker..."
	@docker cp scripts/validar-flota-real.py rosgrid_api_local:/app/scripts/validar-flota-real.py && docker exec -e ROSGRID_API_URL=http://localhost:8000 rosgrid_api_local python /app/scripts/validar-flota-real.py

test: test-backend test-frontend

qa-unit: test

lint: build-local
	@echo "🔍 [Lint] Ejecutando ruff, mypy, vue-tsc y eslint..."
	@docker run --rm --restart=no --network none --security-opt=no-new-privileges:true -u "$$(id -u):$$(id -g)" -e HOME=/tmp --entrypoint ruff -v $(CURDIR)/fastapi:/app -w /app sinfallas/rosgrid-backend:local-test check --no-cache src/ tests/
	@docker run --rm --restart=no --network none --security-opt=no-new-privileges:true -u "$$(id -u):$$(id -g)" -e HOME=/tmp --entrypoint ruff -v $(CURDIR)/fastapi:/app -w /app sinfallas/rosgrid-backend:local-test format --check --no-cache src/ tests/
	@docker run --rm --restart=no --security-opt=no-new-privileges:true -u "$$(id -u):$$(id -g)" -e HOME=/tmp --entrypoint uv -e UV_PROJECT_ENVIRONMENT=/tmp/venv -e UV_CACHE_DIR=/tmp/uv-cache -v $(CURDIR)/fastapi:/app -w /app sinfallas/rosgrid-backend:local-test run --frozen --all-extras mypy --strict --cache-dir=/tmp/mypy src/
	@docker run --rm --restart=no --security-opt=no-new-privileges:true -u "$$(id -u):$$(id -g)" -e HOME=/tmp -e PNPM_HOME=/tmp/pnpm -e pnpm_config_store_dir=/tmp/.pnpm-store -v $(CURDIR)/vue3:/src:ro -w /tmp sinfallas/base-node-ionic:26 sh -c "mkdir -p /tmp/fe && cp -a /src/. /tmp/fe/ && rm -rf /tmp/fe/node_modules && cd /tmp/fe && pnpm install --frozen-lockfile && pnpm run type-check && pnpm lint"

qa-lint: lint

certify:
	@./.agents/scripts/certify_task_completion.sh

diff-coverage:
	@echo "📏 [Diff Coverage] Verificando cobertura diferencial QA 11X en Docker..."
	@docker run --rm --restart=no --network none --security-opt=no-new-privileges:true -u "$$(id -u):$$(id -g)" -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -v "$(CURDIR):/workspace:ro" -w /workspace sinfallas/base-python-uv:3.15 python3 .agents/scripts/verify_diff_coverage.py --workspace /workspace $(DIFF_COV_ARGS)

blast-radius:
	@echo "🕸️ [Blast Radius] Calculando radio de impacto AST Graphify en Docker..."
	@docker run --rm --restart=no --network none --security-opt=no-new-privileges:true -u "$$(id -u):$$(id -g)" -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -v "$(CURDIR):/workspace:ro" -w /workspace sinfallas/base-python-uv:3.15 python3 .agents/scripts/inspect_blast_radius.py $(if $(QUERY),$(QUERY),--git-signals) --workspace /workspace --allow-missing

blast-select:
	@echo "🎯 [Blast Select] Seleccionando suites QA según radio de impacto AST en Docker..."
	@docker run --rm --restart=no --network none --security-opt=no-new-privileges:true -u "$$(id -u):$$(id -g)" -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -v "$(CURDIR):/workspace:ro" -w /workspace sinfallas/base-python-uv:3.15 python3 .agents/scripts/select_tests_by_blast_radius.py --base-ref "$(or $(BASE_REF),HEAD~1)" $(BLAST_SELECT_ARGS)

release-gate:
	@echo "🚦 [Release Gate] Evaluando compuerta multi-señal de release (dry-run) en Docker..."
	@docker run --rm --restart=no --network none --security-opt=no-new-privileges:true -u "$$(id -u):$$(id -g)" -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -v "$(CURDIR):/workspace:ro" -w /workspace sinfallas/base-python-uv:3.15 sh -ec 'python3 .agents/scripts/release_readiness_gate.py --workspace-root /workspace --dry-run && python3 .agents/scripts/generate_pr_verdict.py --help >/dev/null'

graphify:
	@./scripts/actualizar-grafos-graphify.sh

map:
	@./scripts/ver-mapa-arquitectura.sh

build-local:
	@echo "🐳 [Build Local] Construyendo imágenes locales de prueba (local-test)..."
	@docker build -t sinfallas/rosgrid-backend:local-test ./fastapi
	@docker build -t sinfallas/rosgrid-frontend:local-test ./vue3

build: build-local

release:
	@./scripts/build.sh

clean:
	@./scripts/limpieza.sh
