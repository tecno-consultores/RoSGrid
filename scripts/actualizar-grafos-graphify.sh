#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Propósito: Extracción y actualización canónica e incremental de grafos semánticos AST (Graphify)
# para los stacks presentes en el proyecto (FastAPI, Python, Node, Vue 3, React, PHP, MCP, Backend, Frontend o Raíz).
# Cumple estrictamente con la Regla Cero (ejecución en contenedor Docker efímero) y salida Pass-Quiet (1 línea).

LC_ALL=C
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
IMAGE_NAME="sinfallas/remote-graphify@sha256:08aa6a6fc5e72f25bb6a37da632932fe295ba0d72fd971ae5b365eeea3f778b0"
FORCE_ALL=false
TARGET_STACK=""

usage() {
  echo "Uso: ./scripts/actualizar-grafos-graphify.sh [--all|--force] [stack]"
  echo "  Actualiza incrementalmente los grafos AST Graphify en Docker efímero (Regla Cero)."
}

while [ $# -gt 0 ]; do
  case "$1" in
    --all | --force)
      FORCE_ALL=true
      shift
      ;;
    -h | --help)
      usage
      exit 0
      ;;
    -*)
      echo "❌ Error: Opción no reconocida: $1" >&2
      usage >&2
      exit 1
      ;;
    *)
      if [ -n "${TARGET_STACK}" ]; then
        echo "❌ Error: Demasiados argumentos posicionales: $1" >&2
        exit 1
      fi
      TARGET_STACK="$1"
      shift
      ;;
  esac
done

if ! command -v docker &>/dev/null; then
  echo "❌ Error: Docker no está instalado o no se encuentra en el PATH." >&2
  exit 1
fi

if ! docker image inspect "${IMAGE_NAME}" >/dev/null 2>&1; then
  docker pull -q "${IMAGE_NAME}" >/dev/null 2>&1 || true
fi

extract_graph_in_dir() {
  local target_dir="$1"
  local log_file=""
  log_file="$(mktemp /tmp/graphify_ast.XXXXXX.log)"
  trap 'rm -f "${log_file}"' RETURN
  if ! docker run --rm --restart=no --network none \
    --security-opt=no-new-privileges:true \
    -u "$(id -u):$(id -g)" \
    -e HOME=/tmp \
    -e OLLAMA_BASE_URL="" \
    -v "${target_dir}:/app" \
    -w /app \
    "${IMAGE_NAME}" \
    sh -c "graphify extract . --code-only --allow-dedup-shrink && graphify cluster-only ." >"${log_file}" 2>&1; then
    echo "❌ [Graphify AST] Error al extraer el grafo en '${target_dir}':" >&2
    cat "${log_file}" >&2
    return 1
  fi
  docker run --rm --restart=no --network none \
    --security-opt=no-new-privileges:true \
    -u "$(id -u):$(id -g)" \
    -e HOME=/tmp \
    -v "${target_dir}:/work" \
    "${IMAGE_NAME}" \
    sh -c "rm -rf /work/graphify-out/cache /work/graphify-out/20* /work/graphify-out/.graphify_* /work/graphify-out/.cloud-cta-shown 2>/dev/null || true" >/dev/null 2>&1 || true
}

stack_needs_update() {
  local target_dir="$1"
  local rel_name="$2"
  local graph_file="${target_dir}/graphify-out/graph.json"

  if [ "${FORCE_ALL}" = true ] || [ ! -f "${graph_file}" ]; then
    return 0
  fi

  # 1. Revisar si existen archivos de código más recientes que graph.json
  local newer_files
  newer_files=$(find "${target_dir}" -maxdepth 7 \
    \( -name node_modules -o -name .git -o -name dist -o -name coverage -o -name graphify-out -o -name .venv -o -name vendor \) -prune \
    -o -type f \( -name '*.ts' -o -name '*.tsx' -o -name '*.js' -o -name '*.mjs' -o -name '*.cjs' -o -name '*.jsx' -o -name '*.py' -o -name '*.vue' -o -name '*.php' -o -name '*.sh' \) \
    -newer "${graph_file}" -print -quit 2>/dev/null || true)
  if [ -n "${newer_files}" ]; then
    return 0
  fi

  # 2. Revisar git status para cambios de código (excluyendo *.md y graphify-out)
  if command -v git &>/dev/null && [ -e "${REPO_ROOT}/.git" ]; then
    local git_code_changes
    git_code_changes=$(git -c core.quotePath=false -C "${REPO_ROOT}" status --porcelain --untracked-files=all "${rel_name}" 2>/dev/null |
      grep -vE '(\.md$|graphify-out/)' || true)
    if [ -n "${git_code_changes}" ]; then
      return 0
    fi
  fi

  # 3. Verificar frescura del commit registrado en GRAPH_REPORT.md frente a HEAD
  local report_file="${target_dir}/graphify-out/GRAPH_REPORT.md"
  if [ -f "${report_file}" ] && command -v git &>/dev/null && [ -e "${REPO_ROOT}/.git" ]; then
    local built_sha head_sha
    built_sha=$(sed -n 's/^- Built from commit: [^0-9a-f]*\([0-9a-f][0-9a-f]*\).*$/\1/p' "${report_file}" | head -n 1)
    head_sha=$(git -C "${REPO_ROOT}" rev-parse HEAD 2>/dev/null || true)
    if [ -n "${built_sha}" ] && [ -n "${head_sha}" ] && [[ "${head_sha}" != "${built_sha}"* ]]; then
      return 0
    fi
  fi

  return 1
}

if [ -n "${TARGET_STACK}" ]; then
  case "${TARGET_STACK}" in
    /* | .. | ../* | */../* | */..)
      echo "❌ Error: TARGET_STACK inválido o fuera de REPO_ROOT: ${TARGET_STACK}" >&2
      exit 1
      ;;
  esac
  if [ ! -d "${REPO_ROOT}/${TARGET_STACK}" ]; then
    echo "❌ Error: Directorio de stack inexistente: ${TARGET_STACK}" >&2
    exit 1
  fi
  RESOLVED_STACK="$(cd "${REPO_ROOT}/${TARGET_STACK}" 2>/dev/null && pwd -P)" || {
    echo "❌ Error: No se pudo resolver TARGET_STACK: ${TARGET_STACK}" >&2
    exit 1
  }
  case "${RESOLVED_STACK}" in
    "${REPO_ROOT}" | "${REPO_ROOT}/"*)
      :
      ;;
    *)
      echo "❌ Error: Ruta TARGET_STACK escapa de REPO_ROOT: ${TARGET_STACK}" >&2
      exit 1
      ;;
  esac
  extract_graph_in_dir "${RESOLVED_STACK}"
  echo "✔ [Graphify AST] Grafo semántico actualizado para '${TARGET_STACK}' -> ${TARGET_STACK}/graphify-out/graph.json."
  exit 0
fi

is_active_code_stack() {
  local dir="$1"
  [ -d "${dir}" ] || return 1
  if [ -f "${dir}/package.json" ] || [ -f "${dir}/pyproject.toml" ] || [ -f "${dir}/composer.json" ]; then
    return 0
  fi
  if [ -d "${dir}/src" ] || [ -d "${dir}/app" ]; then
    return 0
  fi
  if [ -n "$(find "${dir}" -maxdepth 2 -type f \( -name '*.py' -o -name '*.ts' -o -name '*.sh' \) -print -quit 2>/dev/null)" ]; then
    return 0
  fi
  return 1
}

STACKS=()
for s in fastapi python node-backend vue3 react-frontend php mcp-server ai-evals mobile-appium vibe-rescue bash-scripts backend frontend; do
  if is_active_code_stack "${REPO_ROOT}/${s}"; then
    STACKS+=("${s}")
  fi
done

UPDATED=()
SKIPPED=()

# Si existen scripts o validadores en la raíz (.agents/scripts o scripts), mantener también el grafo raíz al día
if [ -d "${REPO_ROOT}/scripts" ] || [ -d "${REPO_ROOT}/.agents/scripts" ] || [ "${#STACKS[@]}" -eq 0 ]; then
  if stack_needs_update "${REPO_ROOT}" "."; then
    extract_graph_in_dir "${REPO_ROOT}"
    UPDATED+=("root")
  else
    SKIPPED+=("root")
  fi
fi

for s in "${STACKS[@]}"; do
  if stack_needs_update "${REPO_ROOT}/${s}" "${s}"; then
    extract_graph_in_dir "${REPO_ROOT}/${s}"
    UPDATED+=("${s}")
  else
    SKIPPED+=("${s}")
  fi
done

echo "✔ [Graphify AST] Actualizados: ${#UPDATED[@]} (${UPDATED[*]:-ninguno}) | Omitidos sin cambios de código: ${#SKIPPED[@]} (${SKIPPED[*]:-ninguno})."
