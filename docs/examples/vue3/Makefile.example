.PHONY: qa-lint qa-unit qa-mutation qa-perf qa-e2e qa-e2e-real qa-bdd qa-obs qa-all build-ui clean-cache

COMPOSE_FILE = docker-compose.qa.yml
SERVICE_NAME = qa-vue3
E2E_SERVICE = ui-e2e
PROJECT_DIR ?= $(CURDIR)
QA_UID ?= $(shell id -u)
QA_GID ?= $(shell id -g)
STRYKER_ARGS ?=
export QA_UID QA_GID

build-ui:
	@echo "🏗️ Compilando la aplicación RoSGrid (Vue 3 / Vite) para entorno E2E/Producción..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f $(COMPOSE_FILE) run --rm -T -u "$(QA_UID):$(QA_GID)" $(SERVICE_NAME) bash -c "([ -d node_modules ] || pnpm install --frozen-lockfile) && pnpm run build"
	@docker compose --project-directory "$(PROJECT_DIR)" -f $(COMPOSE_FILE) up -d --wait --wait-timeout 60 ui-prod

qa-lint:
	@echo "🔍 Ejecutando Auditoría de CVEs, ESLint (SonarJS + Security), Vue-TSC y Prettier..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f $(COMPOSE_FILE) run --rm -T -u "$(QA_UID):$(QA_GID)" $(SERVICE_NAME) bash -c "([ -d node_modules ] || pnpm install --frozen-lockfile) && pnpm run audit:deps && pnpm run type-check && pnpm run format:check && pnpm lint"

qa-unit:
	@echo "🧪 Ejecutando Pruebas Unitarias Aisladas (Vitest >= 95% lines/stmts, >= 78% branches, >= 55% functions)..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f $(COMPOSE_FILE) run --rm -T -u "$(QA_UID):$(QA_GID)" $(SERVICE_NAME) bash -c "([ -d node_modules ] || pnpm install --frozen-lockfile) && pnpm run test:coverage"

qa-mutation:
	@echo "👽 Ejecutando Pruebas de Mutación Frontend (Stryker incremental + shim /tmp/qa-bin/ps)..."
	@bash -lc 'set -euo pipefail; cleanup() { QA_UID=$(QA_UID) QA_GID=$(QA_GID) docker compose --project-directory "$(PROJECT_DIR)" -f $(COMPOSE_FILE) down --remove-orphans >/dev/null 2>&1 || true; }; trap cleanup EXIT; QA_UID=$(QA_UID) QA_GID=$(QA_GID) docker compose --project-directory "$(PROJECT_DIR)" -f $(COMPOSE_FILE) run --rm -T -u "$(QA_UID):$(QA_GID)" $(SERVICE_NAME) bash -c "([ -d node_modules ] || pnpm install --frozen-lockfile) && pnpm run mutate $(STRYKER_ARGS)"'

qa-perf: build-ui
	@echo "⚡ Ejecutando Auditoría de Rendimiento (Lighthouse CI >= 90 / >= 95 a11y)..."
	@bash -lc 'set -euo pipefail; cleanup() { QA_UID=$(QA_UID) QA_GID=$(QA_GID) docker compose --project-directory "$(PROJECT_DIR)" -f $(COMPOSE_FILE) down --remove-orphans >/dev/null 2>&1 || true; }; trap cleanup EXIT; QA_UID=$(QA_UID) QA_GID=$(QA_GID) docker compose --project-directory "$(PROJECT_DIR)" -f $(COMPOSE_FILE) run --rm -T -u "$(QA_UID):$(QA_GID)" $(E2E_SERVICE) bash -c "([ -d node_modules ] || pnpm install --frozen-lockfile) && npx lhci autorun --config=./lighthouserc.cjs"'

qa-e2e: build-ui
	@echo "🎭 Ejecutando Regresión Visual, E2E y Accesibilidad WCAG 2.1 AA (Playwright + Axe)..."
	@bash -lc 'set -euo pipefail; cleanup() { QA_UID=$(QA_UID) QA_GID=$(QA_GID) docker compose --project-directory "$(PROJECT_DIR)" -f $(COMPOSE_FILE) down --remove-orphans >/dev/null 2>&1 || true; }; trap cleanup EXIT; QA_UID=$(QA_UID) QA_GID=$(QA_GID) docker compose --project-directory "$(PROJECT_DIR)" -f $(COMPOSE_FILE) run --rm -T -u "$(QA_UID):$(QA_GID)" $(E2E_SERVICE) bash -c "([ -d node_modules ] || pnpm install --frozen-lockfile) && ./node_modules/.bin/playwright test"'

qa-e2e-real:
	@echo "🌐 Ejecutando Suite E2E Real contra Stack Full-Stack (playwright.real.config.ts)..."
	@$(MAKE) -C .. qa-e2e-real

qa-bdd:
	@echo "📚 Ejecutando Pruebas de Aceptación BDD (Karate UI Full-Stack)..."
	@docker build -t sinfallas/rosgrid-frontend:local-test .
	@$(MAKE) -C .. qa-ui

qa-obs: build-ui
	@echo "📊 Levantando Stack de Observabilidad Frontend (Nginx Exporter + Prometheus)..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f $(COMPOSE_FILE) --profile observability up -d --wait --wait-timeout 60 prometheus nginx-exporter

qa-all: qa-lint qa-unit qa-mutation qa-perf qa-e2e qa-bdd
	@echo "✅ Pipeline QA Frontend (Vue 3 RoSGrid) completado."

clean-cache:
	@echo "🧹 Limpiando volúmenes de caché de pnpm y apagando redes..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f $(COMPOSE_FILE) down -v --remove-orphans || true
	@docker compose --project-directory "$(PROJECT_DIR)" -f $(COMPOSE_FILE) --profile observability down -v --remove-orphans || true
