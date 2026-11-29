#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Propósito: Script unificado de limpieza y purga de artefactos temporales y cachés (Estándar QA 11X v3.11)

LC_ALL=C
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}" || exit 1

QUIET=false
DEEP_CLEAN=false
for arg in "$@"; do
  case "${arg}" in
    -h | --help)
      echo "Uso: ./scripts/limpieza.sh [-q|--quiet] [--deep|--all]"
      echo "  Limpia contenedores efímeros, artefactos QA temporales y permisos Docker (Regla Cero)."
      echo "  En modo normal preserva .agents/.qa-evidence.json, .agents/.cache/{coverage,trivy,certify_state.json,session_checkpoint.json}, .agents/proposals/ y graphify-out/."
      echo "  Con --deep/--all purga además cachés de cobertura/evidencia/SARIF/Trivy y volúmenes Compose (preservando certify_state.json)."
      exit 0
      ;;
    -q | --quiet) QUIET=true ;;
    --deep | --all) DEEP_CLEAN=true ;;
    *)
      echo "❌ ERROR: Opción no reconocida en limpieza.sh: ${arg}" >&2
      exit 1
      ;;
  esac
done

log_info() {
  if [ "${QUIET}" = false ]; then
    printf '%s\n' "$*"
  fi
}

ALPINE_DOCKER_FLAGS=(--network none --restart=no --security-opt=no-new-privileges:true -v "${REPO_ROOT}:/workspace" alpine:3.21)

clean_with_alpine_if_needed() {
  local any_left=0
  local rel_p=""
  local -a container_paths=()
  for rel_p in "$@"; do
    if [ -e "${REPO_ROOT}/${rel_p}" ]; then
      any_left=1
      container_paths+=("/workspace/${rel_p}")
    fi
  done
  if [ "${any_left}" -eq 1 ]; then
    docker run --rm "${ALPINE_DOCKER_FLAGS[@]}" rm -rf "${container_paths[@]}" 2>/dev/null || true
  fi
}

log_info "=============================================================================="
log_info "          🧹 Limpieza Unificada del Espacio de Trabajo RoSGrid               "
log_info "=============================================================================="

log_info "[1/4] Deteniendo contenedores efímeros y redes de prueba..."
DOWN_FLAGS=(down --remove-orphans)
if [ "${DEEP_CLEAN}" = true ]; then
  DOWN_FLAGS+=(-v)
fi
docker compose -f docker-compose.qa.yml "${DOWN_FLAGS[@]}" 2>/dev/null || true
docker compose -f docker-compose.e2e.yml "${DOWN_FLAGS[@]}" 2>/dev/null || true
docker compose -f docker-compose.e2e.yml --profile api-e2e "${DOWN_FLAGS[@]}" 2>/dev/null || true
docker compose -f fastapi/docker-compose.qa.yml "${DOWN_FLAGS[@]}" 2>/dev/null || true
docker compose -f fastapi/docker-compose.qa.yml --profile chaos "${DOWN_FLAGS[@]}" 2>/dev/null || true
docker compose -f vue3/docker-compose.qa.yml "${DOWN_FLAGS[@]}" 2>/dev/null || true
docker compose -f vue3/docker-compose.qa.yml --profile observability "${DOWN_FLAGS[@]}" 2>/dev/null || true
if [ "${DEEP_CLEAN}" = true ]; then
  log_info "  -> Deteniendo stack local de producción (--deep/--all)..."
  docker compose -f docker-compose.prod.local.yml down --remove-orphans -v 2>/dev/null || true
  docker ps -q --filter "name=rosgrid_.*_local" | xargs -r docker stop 2>/dev/null || true
fi

# Contención CrashLoop acotada al workspace actual (QA-DOCKER-LOOP-01) — portable Bash 3.2
if command -v docker >/dev/null 2>&1; then
  ws_cids=()
  while IFS= read -r cid; do
    [ -n "${cid}" ] && ws_cids+=("${cid}")
  done < <(docker ps -aq --filter status=restarting --filter status=exited --filter status=created --filter status=dead 2>/dev/null || true)
  for cid in "${ws_cids[@]+"${ws_cids[@]}"}"; do
    [ -n "${cid}" ] || continue
    wdir="$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "${cid}" 2>/dev/null || true)"
    case "${wdir}" in
      "${REPO_ROOT}" | "${REPO_ROOT}/"*)
        docker update --restart=no "${cid}" >/dev/null 2>&1 || true
        docker rm -fv "${cid}" >/dev/null 2>&1 || true
        ;;
    esac
  done
fi

log_info "[2/4] Eliminando artefactos temporales y residuos del Backend (fastapi)..."
rm -rf fastapi/.venv fastapi/venv .venv venv 2>/dev/null || true
clean_with_alpine_if_needed fastapi/.venv fastapi/venv .venv venv

rm -f fastapi/.coverage fastapi/.coverage.* 2>/dev/null || true
if [ -n "$(find fastapi -maxdepth 1 -name '.coverage*' -print -quit 2>/dev/null || true)" ]; then
  docker run --rm "${ALPINE_DOCKER_FLAGS[@]}" sh -c "rm -f /workspace/fastapi/.coverage /workspace/fastapi/.coverage.*" 2>/dev/null || true
fi
rm -rf fastapi/.mypy_cache fastapi/.pytest_cache fastapi/.ruff_cache fastapi/htmlcov 2>/dev/null || true
clean_with_alpine_if_needed fastapi/.mypy_cache fastapi/.pytest_cache fastapi/.ruff_cache fastapi/htmlcov
rm -rf fastapi/.hypothesis 2>/dev/null || true
rm -rf fastapi/.schemathesis 2>/dev/null || true
rm -rf fastapi/.tox 2>/dev/null || true
rm -rf fastapi/.uv 2>/dev/null || true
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

# Purgar caché efímera de Graphify preservando GRAPH_REPORT.md, graph.html y graph.json
rm -rf fastapi/graphify-out/cache fastapi/graphify-out/[0-9][0-9][0-9][0-9]-* 2>/dev/null || true
rm -rf vue3/graphify-out/cache vue3/graphify-out/[0-9][0-9][0-9][0-9]-* 2>/dev/null || true
rm -rf graphify-out/cache graphify-out/[0-9][0-9][0-9][0-9]-* 2>/dev/null || true
rm -f fastapi/graphify-out/.graphify_* fastapi/graphify-out/.cloud-cta-shown 2>/dev/null || true
rm -f vue3/graphify-out/.graphify_* vue3/graphify-out/.cloud-cta-shown 2>/dev/null || true
rm -f graphify-out/.graphify_* graphify-out/.cloud-cta-shown 2>/dev/null || true

# Eliminación de bytecode compilado y __pycache__ (solo usa fallback Alpine si quedan residuos)
find fastapi scripts/e2e .agents/scripts -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
find fastapi scripts/e2e .agents/scripts -type f -name "*.py[cod]" -delete 2>/dev/null || true
if [ -n "$(find fastapi scripts/e2e .agents/scripts \( -type d -name '__pycache__' -o -type f -name '*.py[cod]' \) -print -quit 2>/dev/null || true)" ]; then
  docker run --rm "${ALPINE_DOCKER_FLAGS[@]}" sh -c "find /workspace/fastapi /workspace/scripts/e2e /workspace/.agents/scripts -type d -name '__pycache__' -exec rm -rf {} + 2>/dev/null || true; find /workspace/fastapi /workspace/scripts/e2e /workspace/.agents/scripts -type f -name '*.py[cod]' -delete 2>/dev/null || true" 2>/dev/null || true
fi

log_info "[3/4] Eliminando artefactos temporales del Frontend (vue3)..."
rm -rf vue3/.vite vue3/coverage 2>/dev/null || true
clean_with_alpine_if_needed vue3/.vite vue3/coverage
rm -rf vue3/.stryker-tmp 2>/dev/null || true
rm -rf vue3/test-results 2>/dev/null || true
rm -rf vue3/playwright-report 2>/dev/null || true
rm -rf vue3/blob-report 2>/dev/null || true
rm -rf vue3/target 2>/dev/null || true
rm -rf vue3/test/target 2>/dev/null || true
rm -rf vue3/.lighthouseci 2>/dev/null || true
rm -rf vue3/lhci-reports 2>/dev/null || true
rm -rf vue3/.lhcache 2>/dev/null || true
rm -rf vue3/.eslintcache 2>/dev/null || true
rm -f vue3/*.tsbuildinfo 2>/dev/null || true
rm -f vue3/*.log 2>/dev/null || true
rm -rf vue3/prometheus_data 2>/dev/null || true
if [ "${DEEP_CLEAN}" = true ]; then
  rm -rf vue3/dist vue3/reports 2>/dev/null || true
  clean_with_alpine_if_needed vue3/dist vue3/reports
fi

log_info "[4/4] Eliminando archivos temporales en la raíz y normalizando permisos..."
rm -f ./*.log 2>/dev/null || true
rm -f ./trivy-results* 2>/dev/null || true
rm -rf ./.trivycache 2>/dev/null || true
rm -f ./mutmut-*.json 2>/dev/null || true
rm -f ./rosgrid_support_bundle_* 2>/dev/null || true

# En modo normal preserva .agents/.qa-evidence.json, .agents/.cache/{coverage,trivy,certify_state.json,session_checkpoint.json} y .agents/proposals/
rm -rf ./.ruff_cache ./karate.jar ./.agents/tmp ./.agents/artifacts ./.agents/.cache/tmp 2>/dev/null || true
clean_with_alpine_if_needed .ruff_cache karate.jar .agents/tmp .agents/artifacts .agents/.cache/tmp

if [ "${DEEP_CLEAN}" = true ]; then
  rm -rf .agents/backups .agents/proposals .agents/.qa-evidence.json \
    .agents/.cache/coverage .agents/.cache/sarif .agents/.cache/trivy \
    .agents/*.scratchpad.md .task_scratchpad.md 2>/dev/null || true
  find . \( -name ".git" -o -name "node_modules" -o -name ".venv" -o -name "venv" -o -name "vendor" \) -prune \
    -o -type f \( -name "*.11x-backup" -o -name "*.11x-incoming" \) -exec rm -f {} + 2>/dev/null || true
  clean_with_alpine_if_needed .agents/backups .agents/proposals .agents/.qa-evidence.json .agents/.cache/coverage .agents/.cache/sarif .agents/.cache/trivy
fi

# Normalización de permisos solo si existen archivos propiedad de root (0) o contenedor (10001)
CURRENT_UID="$(id -u)"
CURRENT_GID="$(id -g)"
if [ -n "$(find fastapi vue3 scripts .agents \( -name '.git' -o -name 'node_modules' \) -prune -o \( -user 0 -o -user 10001 \) -print -quit 2>/dev/null || true)" ] ||
   [ -n "$(find . -maxdepth 1 -user 0 -print -quit 2>/dev/null || true)" ]; then
  docker run --rm "${ALPINE_DOCKER_FLAGS[@]}" sh -c "find /workspace/fastapi /workspace/vue3 /workspace/scripts /workspace/.agents \( -name '.git' -o -name 'node_modules' \) -prune -o \( -user 0 -o -user 10001 \) -exec chown ${CURRENT_UID}:${CURRENT_GID} {} + 2>/dev/null || true; find /workspace -maxdepth 1 -user 0 -exec chown ${CURRENT_UID}:${CURRENT_GID} {} + 2>/dev/null || true" 2>/dev/null || true
fi

for proj in rosgrid fastapi vue3; do
  if [ "${QUIET}" = true ]; then
    docker container prune -f --filter "label=com.docker.compose.project=${proj}" >/dev/null 2>&1 || true
    docker network prune -f --filter "label=com.docker.compose.project=${proj}" >/dev/null 2>&1 || true
  else
    docker container prune -f --filter "label=com.docker.compose.project=${proj}" 2>/dev/null || true
    docker network prune -f --filter "label=com.docker.compose.project=${proj}" 2>/dev/null || true
  fi
done

if [ "${DEEP_CLEAN}" = true ]; then
  if [ "${QUIET}" = true ]; then
    docker builder prune -f --filter "until=24h" >/dev/null 2>&1 || true
  else
    docker builder prune -f --filter "until=24h" 2>/dev/null || true
  fi
fi

# Verificación de integridad: los reportes de Graphify AST se conservan intactos
if [[ -f fastapi/graphify-out/GRAPH_REPORT.md ]] && [[ -f vue3/graphify-out/GRAPH_REPORT.md ]]; then
  log_info "✔ Reportes de Graphify AST verificados e intactos."
fi

log_info "=============================================================================="
log_info "✔ Limpieza completada exitosamente sin alterar dependencias ni imágenes base."
log_info "=============================================================================="
exit 0
