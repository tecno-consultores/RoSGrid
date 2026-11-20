#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Propósito: Script unificado de limpieza y purga de artefactos temporales y cachés (Estándar QA 11X)

LC_ALL=C
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

echo "=============================================================================="
echo "          🧹 Limpieza Unificada del Espacio de Trabajo RoSGrid               "
echo "=============================================================================="

echo "[1/4] Deteniendo contenedores efímeros y redes de prueba..."
DOWN_FLAGS=(down --remove-orphans)
if [[ "${1:-}" == "--deep" || "${1:-}" == "--all" ]]; then
  DOWN_FLAGS+=(-v)
fi
docker compose -f docker-compose.qa.yml "${DOWN_FLAGS[@]}" 2>/dev/null || true
docker compose -f docker-compose.e2e.yml "${DOWN_FLAGS[@]}" 2>/dev/null || true
docker compose -f fastapi/docker-compose.qa.yml "${DOWN_FLAGS[@]}" 2>/dev/null || true
docker compose -f fastapi/docker-compose.qa.yml --profile chaos "${DOWN_FLAGS[@]}" 2>/dev/null || true
docker compose -f vue3/docker-compose.qa.yml "${DOWN_FLAGS[@]}" 2>/dev/null || true
docker compose -f vue3/docker-compose.qa.yml --profile observability "${DOWN_FLAGS[@]}" 2>/dev/null || true
if [[ "${1:-}" == "--deep" || "${1:-}" == "--all" ]]; then
  echo "  -> Deteniendo stack local de producción (--deep/--all)..."
  docker compose -f docker-compose.prod.local.yml down --remove-orphans -v 2>/dev/null || true
  docker ps -q --filter "name=rosgrid_.*_local" | xargs -r docker stop 2>/dev/null || true
fi

echo "[2/4] Eliminando artefactos temporales y residuos del Backend (fastapi)..."
# Residuos de entornos virtuales generados por montajes Docker
rm -rf fastapi/.venv fastapi/venv .venv venv 2>/dev/null || docker run --rm --network none -v "${REPO_ROOT}:/workspace" alpine:3.21 rm -rf /workspace/fastapi/.venv /workspace/fastapi/venv /workspace/.venv /workspace/venv 2>/dev/null || true

# Cachés de pruebas, cobertura y linters
rm -f fastapi/.coverage fastapi/.coverage.* 2>/dev/null || docker run --rm --network none -v "${REPO_ROOT}:/workspace" alpine:3.21 rm -rf /workspace/fastapi/.coverage /workspace/fastapi/.coverage.* 2>/dev/null || true
rm -rf fastapi/.mypy_cache 2>/dev/null || docker run --rm --network none -v "${REPO_ROOT}:/workspace" alpine:3.21 rm -rf /workspace/fastapi/.mypy_cache 2>/dev/null || true
rm -rf fastapi/.pytest_cache 2>/dev/null || docker run --rm --network none -v "${REPO_ROOT}:/workspace" alpine:3.21 rm -rf /workspace/fastapi/.pytest_cache 2>/dev/null || true
rm -rf fastapi/.ruff_cache 2>/dev/null || docker run --rm --network none -v "${REPO_ROOT}:/workspace" alpine:3.21 rm -rf /workspace/fastapi/.ruff_cache 2>/dev/null || true
rm -rf fastapi/.hypothesis 2>/dev/null || true
rm -rf fastapi/.schemathesis 2>/dev/null || true
rm -rf fastapi/.tox 2>/dev/null || true
rm -rf fastapi/.uv 2>/dev/null || true
rm -rf fastapi/htmlcov 2>/dev/null || docker run --rm --network none -v "${REPO_ROOT}:/workspace" alpine:3.21 rm -rf /workspace/fastapi/htmlcov 2>/dev/null || true
rm -rf fastapi/mutants 2>/dev/null || true
rm -rf fastapi/.mutmut-cache 2>/dev/null || true
rm -rf fastapi/target 2>/dev/null || true
rm -rf fastapi/test/target 2>/dev/null || true
rm -f fastapi/zap-report.html 2>/dev/null || true
rm -f fastapi/zap.yaml 2>/dev/null || true
rm -f fastapi/chaos-report.html 2>/dev/null || true
rm -f fastapi/profile.svg 2>/dev/null || true
rm -f fastapi/*.log 2>/dev/null || true
rm -rf fastapi/prometheus_data 2>/dev/null || true

# Purgar caché de Graphify preservando GRAPH_REPORT.md, graph.html y graph.json
rm -rf fastapi/graphify-out/cache fastapi/graphify-out/[0-9][0-9][0-9][0-9]-* 2>/dev/null || true
rm -rf vue3/graphify-out/cache vue3/graphify-out/[0-9][0-9][0-9][0-9]-* 2>/dev/null || true
rm -rf graphify-out/cache graphify-out/[0-9][0-9][0-9][0-9]-* 2>/dev/null || true
rm -f fastapi/graphify-out/.graphify_* fastapi/graphify-out/.cloud-cta-shown 2>/dev/null || true
rm -f vue3/graphify-out/.graphify_* vue3/graphify-out/.cloud-cta-shown 2>/dev/null || true
rm -f graphify-out/.graphify_* graphify-out/.cloud-cta-shown 2>/dev/null || true

# Eliminación de bytecode compilado y __pycache__ (con fallback Docker para carpetas creadas como root)
find fastapi scripts/e2e .agents/scripts -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
find fastapi scripts/e2e .agents/scripts -type f -name "*.py[cod]" -delete 2>/dev/null || true
docker run --rm --network none -v "${REPO_ROOT}:/workspace" alpine:3.21 sh -c "find /workspace/fastapi /workspace/scripts/e2e /workspace/.agents/scripts -type d -name '__pycache__' -exec rm -rf {} + 2>/dev/null || true; find /workspace/fastapi /workspace/scripts/e2e /workspace/.agents/scripts -type f -name '*.py[cod]' -delete 2>/dev/null || true" 2>/dev/null || true

echo "[3/4] Eliminando artefactos temporales del Frontend (vue3)..."
rm -rf vue3/dist 2>/dev/null || docker run --rm --network none -v "${REPO_ROOT}:/workspace" alpine:3.21 rm -rf /workspace/vue3/dist 2>/dev/null || true
rm -rf vue3/.vite 2>/dev/null || docker run --rm --network none -v "${REPO_ROOT}:/workspace" alpine:3.21 rm -rf /workspace/vue3/.vite 2>/dev/null || true
rm -rf vue3/coverage 2>/dev/null || docker run --rm --network none -v "${REPO_ROOT}:/workspace" alpine:3.21 rm -rf /workspace/vue3/coverage 2>/dev/null || true
rm -rf vue3/.stryker-tmp 2>/dev/null || true
rm -rf vue3/test-results 2>/dev/null || true
rm -rf vue3/playwright-report 2>/dev/null || true
rm -rf vue3/blob-report 2>/dev/null || true
rm -rf vue3/target 2>/dev/null || true
rm -rf vue3/test/target 2>/dev/null || true
rm -rf vue3/.lighthouseci 2>/dev/null || true
rm -rf vue3/lhci-reports 2>/dev/null || true
rm -rf vue3/.lhcache 2>/dev/null || true
rm -rf vue3/reports 2>/dev/null || true
rm -rf vue3/.eslintcache 2>/dev/null || true
rm -f vue3/*.tsbuildinfo 2>/dev/null || true
rm -f vue3/*.log 2>/dev/null || true
rm -rf vue3/prometheus_data 2>/dev/null || true

echo "[4/4] Eliminando archivos temporales en la raíz y normalizando permisos..."
rm -f ./*.log 2>/dev/null || true
rm -f ./trivy-results* 2>/dev/null || true
rm -rf ./.trivycache 2>/dev/null || true
rm -f ./mutmut-*.json 2>/dev/null || true
rm -f ./rosgrid_support_bundle_* 2>/dev/null || true

# Residuos y cachés en la raíz y .agents/.cache (incluyendo carpetas creadas por Docker como root)
rm -rf ./.ruff_cache ./karate.jar ./.agents/.cache 2>/dev/null || true
if [[ -e ./.ruff_cache ]] || [[ -e ./karate.jar ]] || [[ -e ./.agents/.cache ]]; then
    docker run --rm --network none -v "${REPO_ROOT}:/workspace" alpine:3.21 rm -rf /workspace/.ruff_cache /workspace/karate.jar /workspace/.agents/.cache 2>/dev/null || true
fi

# Normalización de permisos para evitar candados (root:root) en el entorno gráfico (Nautilus)
CURRENT_UID="$(id -u)"
CURRENT_GID="$(id -g)"
docker run --rm --network none -v "${REPO_ROOT}:/workspace" alpine:3.21 sh -c "chown -R ${CURRENT_UID}:${CURRENT_GID} /workspace/fastapi /workspace/vue3 /workspace/scripts /workspace/.agents 2>/dev/null || true; find /workspace -maxdepth 1 -user 0 -exec chown ${CURRENT_UID}:${CURRENT_GID} {} + 2>/dev/null || true" 2>/dev/null || true

docker container prune -f --filter "label=com.docker.compose.project=rosgrid" 2>/dev/null || true
docker network prune -f --filter "label=com.docker.compose.project=rosgrid" 2>/dev/null || true
docker builder prune -f --filter "until=24h" 2>/dev/null || true

# Verificación de integridad: los reportes de Graphify AST se conservan intactos
if [[ -f fastapi/graphify-out/GRAPH_REPORT.md ]] && [[ -f vue3/graphify-out/GRAPH_REPORT.md ]]; then
    echo "✔ Reportes de Graphify AST verificados e intactos."
fi

echo "=============================================================================="
echo "✔ Limpieza completada exitosamente sin alterar dependencias ni imágenes base."
echo "=============================================================================="
exit 0
