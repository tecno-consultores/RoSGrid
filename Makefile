# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Makefile canónico para desarrollo local, automatización y gobernanza Level-11X

.PHONY: help audit test test-backend test-frontend qa-lint qa-unit qa-mutation qa-integration qa-ui qa-ui-smoke smoke-fleet lint certify graphify map build build-local release clean

help:
	@echo "Comandos canónicos de desarrollo y gobernanza para RoSGrid:"
	@echo "  make audit         - Ejecuta escaneo preventivo de seguridad (Trivy IaC & Vulnerabilidades en Docker)"
	@echo "  make test          - Ejecuta todas las pruebas unitarias (Backend >=95% y Frontend en Docker)"
	@echo "  make qa-unit       - Alias QA-11X de make test (Backend >=95% y Frontend en Docker)"
	@echo "  make test-backend  - Ejecuta pruebas unitarias de FastAPI con cobertura >=95% en Docker"
	@echo "  make test-frontend - Ejecuta pruebas unitarias Vitest en Docker"
	@echo "  make qa-mutation   - Ejecuta pruebas de mutación Frontend (Stryker incremental) en Docker"
	@echo "  make qa-integration - Ejecuta pruebas de integración PostgreSQL RLS y Alembic en Docker"
	@echo "  make qa-ui-smoke   - Ejecuta la suite @smoke Karate UI BDD contra el stack full-stack y sidecar Chromium CDP"
	@echo "  make qa-ui         - Ejecuta los 134 escenarios Karate UI BDD contra el stack full-stack y sidecar Chromium CDP"
	@echo "  make smoke-fleet   - Ejecuta Smoke Test de Flota Real (Negative Invariants) en Docker"
	@echo "  make lint          - Ejecuta linters y chequeo de tipos (ruff, mypy, vue-tsc, eslint)"
	@echo "  make qa-lint       - Alias QA-11X de make lint"
	@echo "  make certify       - Ejecuta el gate de certificación 11X (.agents/scripts/certify_task_completion.sh)"
	@echo "  make graphify      - Extrae y actualiza los grafos AST de Graphify (Backend y Frontend en Docker)"
	@echo "  make map           - Abre los mapas interactivos AST de arquitectura en el navegador"
	@echo "  make build-local   - Construye imágenes locales de prueba (sinfallas/rosgrid-*:local-test)"
	@echo "  make release       - Publica imágenes multi-arquitectura oficiales en Docker Hub (./scripts/build.sh)"
	@echo "  make clean         - Limpia artefactos temporales y contenedores de prueba"

audit:
	@echo "🔒 [Audit] Iniciando escaneo preventivo de vulnerabilidades y seguridad (Shift-Left)..."
	@./scripts/auditar-infra.sh

test-backend:
	@echo "🧪 [Test Backend] Ejecutando pytest (>=95% cobertura) en contenedor efímero..."
	@docker run --rm --restart=no --security-opt=no-new-privileges:true --entrypoint uv -e UV_PROJECT_ENVIRONMENT=/tmp/venv -e UV_CACHE_DIR=/tmp/uv-cache -e COVERAGE_FILE=/tmp/.coverage -e PYTHONPATH=/app/src -v $(CURDIR)/fastapi:/app -v $(CURDIR):/workspace:ro -w /app sinfallas/rosgrid-backend:local-test run --frozen --with pytest --with pytest-asyncio --with pytest-cov pytest -o addopts="" -o cache_dir=/tmp/pytest-cache --import-mode=importlib -m "not integration" --cov=src --cov-fail-under=95 tests/

test-frontend:
	@echo "🧪 [Test Frontend] Ejecutando vitest con cobertura en contenedor efímero..."
	@docker run --rm --restart=no --security-opt=no-new-privileges:true -u "$$(id -u):$$(id -g)" -e HOME=/tmp -e PNPM_HOME=/tmp/pnpm -e pnpm_config_store_dir=/tmp/.pnpm-store -v $(CURDIR)/vue3:/app -w /app sinfallas/base-node-ionic:26 sh -c "([ -d node_modules ] || pnpm install --frozen-lockfile) && npx vitest run --coverage"

qa-mutation:
	@$(MAKE) -C vue3 qa-mutation $(if $(STRYKER_ARGS),STRYKER_ARGS="$(STRYKER_ARGS)",)

qa-integration:
	@echo "🧪 [QA Integration] Ejecutando pruebas de integración PostgreSQL RLS y Alembic en Docker..."
	@bash -lc 'set -euo pipefail; cleanup() { QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f fastapi/docker-compose.qa.yml down -v --remove-orphans >/dev/null 2>&1 || true; }; trap cleanup EXIT; cleanup; QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f fastapi/docker-compose.qa.yml up -d --wait --wait-timeout 60 rosgrid-db; DB_NET=$$(docker inspect fastapi_qa_db --format "{{json .NetworkSettings.Networks}}" | sed "s/^{\"//; s/\":.*//"); docker run --rm --restart=no --security-opt=no-new-privileges:true --network "$$DB_NET" --entrypoint uv -e UV_PROJECT_ENVIRONMENT=/tmp/venv -e UV_CACHE_DIR=/tmp/uv-cache -e COVERAGE_FILE=/tmp/.coverage -e PYTHONPATH=/app/src -e ROSGRID_DATABASE_URL="postgresql+asyncpg://rosgrid_user:cambiar_en_entorno_local@rosgrid_db:5432/rosgrid" -e ROSGRID_SYNC_DATABASE_URL="postgresql://rosgrid_user:cambiar_en_entorno_local@rosgrid_db:5432/rosgrid" -v "$(CURDIR)/fastapi:/app" -w /app sinfallas/rosgrid-backend:local-test run --frozen --with pytest --with pytest-asyncio --with pytest-cov pytest -o addopts="--strict-markers --import-mode=importlib" -o cache_dir=/tmp/pytest-cache -m "integration" --no-cov tests/integration/'

qa-ui-smoke:
	@echo "🧪 [QA UI Smoke] Ejecutando escenarios @smoke Karate UI BDD contra stack full-stack + Chromium CDP..."
	@bash -lc 'set -euo pipefail; cleanup() { QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f docker-compose.e2e.yml down -v --remove-orphans >/dev/null 2>&1 || true; }; trap cleanup EXIT; cleanup; QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f docker-compose.e2e.yml up -d --wait --wait-timeout 60 ui-prod chrome-sidecar; QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f docker-compose.e2e.yml run --rm -T -e KARATE_TAGS="@smoke" karatelabs-ui mvn -B test -Dkarate.tags="@smoke"'

qa-ui:
	@echo "🧪 [QA UI] Ejecutando suite completa Karate UI BDD (134/134) contra stack full-stack + Chromium CDP..."
	@bash -lc 'set -euo pipefail; cleanup() { QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f docker-compose.e2e.yml down -v --remove-orphans >/dev/null 2>&1 || true; }; trap cleanup EXIT; cleanup; QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f docker-compose.e2e.yml up -d --wait --wait-timeout 60 ui-prod chrome-sidecar; QA_UID=$$(id -u) QA_GID=$$(id -g) docker compose -f docker-compose.e2e.yml run --rm -T -e KARATE_TAGS="~@ignore" karatelabs-ui mvn -B test -Dkarate.tags="~@ignore"'

smoke-fleet:
	@echo "🔍 [Smoke Fleet] Ejecutando Smoke Test de Flota Real (Negative Invariants) en Docker..."
	@docker cp scripts/validar-flota-real.py rosgrid_api_local:/app/scripts/validar-flota-real.py && docker exec -e ROSGRID_API_URL=http://localhost:8000 rosgrid_api_local python /app/scripts/validar-flota-real.py

test: test-backend test-frontend

qa-unit: test

lint:
	@echo "🔍 [Lint] Ejecutando ruff, mypy, vue-tsc y eslint..."
	@docker run --rm --restart=no --network none --security-opt=no-new-privileges:true --entrypoint ruff -v $(CURDIR)/fastapi:/app -w /app sinfallas/rosgrid-backend:local-test check --no-cache src/ tests/
	@docker run --rm --restart=no --network none --security-opt=no-new-privileges:true --entrypoint ruff -v $(CURDIR)/fastapi:/app -w /app sinfallas/rosgrid-backend:local-test format --check --no-cache src/ tests/
	@docker run --rm --restart=no --security-opt=no-new-privileges:true --entrypoint uv -e UV_PROJECT_ENVIRONMENT=/tmp/venv -e UV_CACHE_DIR=/tmp/uv-cache -v $(CURDIR)/fastapi:/app -w /app sinfallas/rosgrid-backend:local-test run --frozen --with mypy mypy --strict --cache-dir=/tmp/mypy src/
	@docker run --rm --restart=no --security-opt=no-new-privileges:true -u "$$(id -u):$$(id -g)" -e HOME=/tmp -e PNPM_HOME=/tmp/pnpm -e pnpm_config_store_dir=/tmp/.pnpm-store -v $(CURDIR)/vue3:/app -w /app sinfallas/base-node-ionic:26 sh -c "([ -d node_modules ] || pnpm install --frozen-lockfile) && npx vue-tsc --noEmit && npx eslint src --ext .ts,.vue --max-warnings 0"

qa-lint: lint

certify:
	@./.agents/scripts/certify_task_completion.sh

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
