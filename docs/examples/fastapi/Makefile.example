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
	@echo "👽 Ejecutando Pruebas de Mutación Acotadas (Mutmut: rbac, redis_layer, safemode)..."
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm -T uv-cache-init >/dev/null
	@docker compose --project-directory "$(PROJECT_DIR)" -f "$(COMPOSE_FILE)" run --rm --no-deps -T -u "$(QA_UID):$(QA_GID)" -e HOME=/tmp -e PYTHONPATH=/tmp/mutmut_shim:/app $(SERVICE_NAME) bash -c "\
		trap 'rm -rf mutants /tmp/mutmut_shim' EXIT && \
		rm -rf mutants /tmp/mutmut_shim && \
		uv sync --frozen --all-extras -q && \
		mkdir -p /tmp/mutmut_shim && \
		printf '%s\n' \
			'from __future__ import annotations' \
			'import mutmut.mutation.trampoline as _tr' \
			'import mutmut.stats as _stats' \
			'_orig_record_trampoline_hit = _stats.record_trampoline_hit' \
			'_orig_get_mutant_under_test = _tr.get_mutant_under_test' \
			'def _patched_record_trampoline_hit(name: str, caller: str | None = None) -> None:' \
			'    if name.startswith(\"src.\"):' \
			'        name = name[4:]' \
			'    if caller is not None and caller.startswith(\"src.\"):' \
			'        caller = caller[4:]' \
			'    return _orig_record_trampoline_hit(name, caller=caller)' \
			'def _patched_get_mutant_under_test() -> str:' \
			'    val = _orig_get_mutant_under_test()' \
			'    if val and \"__mutmut_\" in val and not val.startswith(\"src.\"):' \
			'        return f\"src.{val}\"' \
			'    return val' \
			'_stats.record_trampoline_hit = _patched_record_trampoline_hit' \
			'_tr.record_trampoline_hit = _patched_record_trampoline_hit' \
			'_tr.get_mutant_under_test = _patched_get_mutant_under_test' \
			> /tmp/mutmut_shim/sitecustomize.py && \
		uv run --frozen mutmut run --max-children 2 && \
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
