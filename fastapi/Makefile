.PHONY: qa-lint qa-unit qa-integration qa-mutation qa-bdd qa-dast qa-chaos qa-all clean-cache

COMPOSE_FILE ?= docker-compose.qa.yml
SERVICE_NAME ?= qa-backend
PROJECT_DIR ?= $(CURDIR)
QA_UID ?= $(shell id -u)
QA_GID ?= $(shell id -g)
export QA_UID QA_GID

qa-lint:
	@echo "🔍 Ejecutando Ruff, Mypy Strict, Radon (CC promedio Grado A <= 5.0), Bandit SAST y Auditoría CVE..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" -e HOME=/tmp $(SERVICE_NAME) bash -c "\
		uv sync --frozen --all-extras -q && \
		uv run --frozen ruff check --no-cache src/ tests/ && \
		uv run --frozen ruff format --check --no-cache src/ tests/ && \
		uv run --frozen mypy --strict --cache-dir=/tmp/mypy src/ && \
		uv run --frozen python -c \"import subprocess, sys; out = subprocess.check_output(['radon', 'cc', '-a', '--total-average', 'src/'], text=True); print(out.splitlines()[-1]); sys.exit(0 if 'Average complexity: A' in out else 1)\" && \
		uv run --frozen bandit -c pyproject.toml -q -r src/ -lll && \
		uv run --frozen pip-audit --ignore-vuln CVE-2026-4539"

qa-unit:
	@echo "🧪 Ejecutando Pruebas Unitarias Aisladas y Cobertura Innegociable >= 95% (Pytest)..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" -e HOME=/tmp -e COVERAGE_FILE=/tmp/.coverage -e PYTHONPATH=/app/src $(SERVICE_NAME) bash -c "\
		uv sync --frozen --all-extras -q && \
		uv run --frozen pytest -o cache_dir=/tmp/pytest-cache -o addopts='--strict-markers --import-mode=importlib' -m 'not integration' --cov=src --cov-fail-under=95 --cov-report=term-missing"

qa-integration:
	@echo "🗄️ Ejecutando Pruebas de Integración Real PostgreSQL 17 / Alembic / RLS..."
	@bash -c 'trap "docker compose --project-directory \"$(PROJECT_DIR)\" -f \"$(COMPOSE_FILE)\" down -v >/dev/null 2>&1 || true" EXIT; \
		docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" up -d --wait --wait-timeout 60 rosgrid-db rosgrid-redis && \
		docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" -e HOME=/tmp -e COVERAGE_FILE=/tmp/.coverage -e PYTHONPATH=/app/src $(SERVICE_NAME) bash -c "\
			uv sync --frozen --all-extras -q && \
			uv run --frozen alembic upgrade head && \
			uv run --frozen pytest -o cache_dir=/tmp/pytest-cache -m integration --no-cov --import-mode=importlib tests/integration/"'

qa-bdd:
	@echo "📚 Ejecutando Pruebas de Aceptación BDD (Karate API)..."
	@bash -c 'trap "docker compose --project-directory \"$(PROJECT_DIR)\" -f \"$(COMPOSE_FILE)\" down -v >/dev/null 2>&1 || true" EXIT; \
		docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" up -d --wait --wait-timeout 60 rosgrid-db rosgrid-redis api && \
		docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T karatelabs mvn -B clean test'

qa-mutation:
	@echo "👽 Ejecutando Pruebas de Mutación (Mutmut)..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" -e HOME=/tmp $(SERVICE_NAME) bash -c "\
		uv sync --frozen --all-extras -q && \
		uv run --frozen mutmut run && \
		uv run --frozen mutmut results"

qa-dast:
	@echo "🛡️ Ejecutando Auditoría Dinámica DAST (OWASP ZAP)..."
	@bash -c 'trap "docker compose --project-directory \"$(PROJECT_DIR)\" -f \"$(COMPOSE_FILE)\" down -v >/dev/null 2>&1 || true" EXIT; \
		docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" up -d --wait --wait-timeout 60 rosgrid-db rosgrid-redis api && \
		docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T -u "$(QA_UID):$(QA_GID)" -e HOME=/tmp zap zap-baseline.py -t http://api:8000 -r zap-report.html'

qa-chaos:
	@echo "💥 Ejecutando Ingeniería del Caos (Pumba + Prometheus + Locust)..."
	@bash -c 'trap "docker compose --project-directory \"$(PROJECT_DIR)\" -f \"$(COMPOSE_FILE)\" --profile chaos down -v --remove-orphans >/dev/null 2>&1 || true" EXIT; \
		docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" up -d --wait --wait-timeout 90 uv-cache-init rosgrid-db rosgrid-redis api && \
		docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" --profile chaos up -d --no-deps pumba prometheus && \
		docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" --profile chaos run --rm --no-deps -T stress_test'

qa-all: qa-lint qa-unit qa-integration qa-bdd qa-mutation
	@echo "✅ Pipeline QA Backend (FastAPI RoSGrid) completado exitosamente."

clean-cache:
	@echo "🧹 Limpiando volúmenes de caché de uv y contenedores efímeros..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" down -v >/dev/null 2>&1 || true
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" --profile chaos down -v >/dev/null 2>&1 || true
