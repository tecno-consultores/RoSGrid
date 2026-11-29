#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

LC_ALL=C
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
STRICT_MODE=false
SKIP_ARGS=()
if [[ "${1:-}" == "--strict" ]]; then
  STRICT_MODE=true
  SKIP_ARGS=(--exit-skipped-code 1)
fi

PYTHON_QA_IMAGE="sinfallas/base-python-uv:3.15"
if command -v docker >/dev/null 2>&1 && docker image inspect sinfallas/rosgrid-backend:local-test >/dev/null 2>&1; then
  PYTHON_QA_IMAGE="sinfallas/rosgrid-backend:local-test"
fi

run_py_in_docker() {
  if [ -f "/.dockerenv" ]; then
    python3 "$@"
    return $?
  fi
  docker run --rm --restart=no --network none --security-opt=no-new-privileges:true --entrypoint python3 \
    -u "$(id -u):$(id -g)" \
    -e HOME=/tmp \
    -e PYTHONDONTWRITEBYTECODE=1 \
    -v "${REPO_ROOT}:/workspace:ro" \
    -w /workspace \
    "${PYTHON_QA_IMAGE}" "$@"
}

echo "══════════════════════════════════════════════════════════════════════"
echo "   🤖 RoSGrid Agent Certification Gate (Regla Cero & QA 11X)        "
echo "══════════════════════════════════════════════════════════════════════"

# 1. Auditoría de Secretos
echo -e "\n🔒 [1/10] Verificando que no existan secretos expuestos en Git..."
"${REPO_ROOT}/scripts/verificar-secretos.sh"
echo "✔ Cero secretos detectados."

# 2. Auditoría Preventiva de Vulnerabilidades y Misconfiguraciones IaC (Trivy)
echo -e "\n🛡️ [2/10] Ejecutando escaneo preventivo de vulnerabilidades y seguridad (Trivy)..."
"${REPO_ROOT}/scripts/auditar-infra.sh"
echo "✔ Cero vulnerabilidades críticas o de alto impacto detectadas."

# 3. Integridad de Diccionarios i18n (Anti-Colisión de Claves JSON)
echo -e "\n🌐 [3/10] Verificando integridad de diccionarios i18n (anti-colisión de claves)..."
run_py_in_docker .agents/scripts/verify_json_no_duplicate_keys.py ${SKIP_ARGS[@]+"${SKIP_ARGS[@]}"}
echo "✔ Diccionarios i18n validados sin claves duplicadas."

# 4. Invariante de Cero Componentes Vue Huérfanos y Calidad Anti-Silo / Anti-Patrones
echo -e "\n🧩 [4/10] Verificando cobertura de componentes Vue, calidad Anti-Silo y linter de anti-patrones..."
run_py_in_docker .agents/scripts/verify_zero_orphan_vue_components.py ${SKIP_ARGS[@]+"${SKIP_ARGS[@]}"}
run_py_in_docker .agents/scripts/verify_anti_silo_test_quality.py ${SKIP_ARGS[@]+"${SKIP_ARGS[@]}"}
run_py_in_docker .agents/scripts/lint_test_antipatterns.py ${SKIP_ARGS[@]+"${SKIP_ARGS[@]}"}
echo "✔ Todos los componentes Vue, suites Anti-Silo (0 mocks ciegos / 3 fases) y anti-patrones verificados."

# 5. Salud Topológica, Límites de Capas (Graphify AST) y Arquitectura FINOS CALM
echo -e "\n🧠 [5/10] Auditando salud topológica, límites de capas (Graphify AST) y modelo FINOS CALM..."
run_py_in_docker .agents/scripts/verify_topological_health.py ${SKIP_ARGS[@]+"${SKIP_ARGS[@]}"}
"${REPO_ROOT}/.agents/scripts/validate_calm_architecture.sh"
echo "✔ Salud topológica, límites de capas y arquitectura FINOS CALM certificados (0 acoplamientos indebidos)."

# 6. Invariante de Cero Endpoints de API Huérfanos
echo -e "\n🔗 [6/10] Verificando paridad de endpoints API e invariante cero huérfanos..."
run_py_in_docker .agents/scripts/verify_no_orphan_api_endpoints.py ${SKIP_ARGS[@]+"${SKIP_ARGS[@]}"}
echo "✔ Paridad bidireccional API certificada (0 llamadas 404/405)."

# 7. Paridad ORM vs Alembic en Docker
echo -e "\n🗄️ [7/10] Verificando paridad entre modelos ORM y migraciones Alembic..."
run_py_in_docker .agents/scripts/verify_alembic_orm_parity.py ${SKIP_ARGS[@]+"${SKIP_ARGS[@]}"}
echo "✔ Paridad ORM vs Alembic certificada."

# 8. Contratos de Integración Front-Back
echo -e "\n🧪 [8/10] Ejecutando suite de Contratos Front-Back (76 verificaciones)..."
if docker ps --format '{{.Names}}' | grep -q "^rosgrid_api_local$"; then
    if curl -fsS http://127.0.0.1:8000/api/v1/auth/bootstrap-status 2>/dev/null | grep -q '"is_bootstrapped":false'; then
        if [ "${STRICT_MODE}" = true ]; then
            echo "❌ ERROR [--strict]: Contenedor rosgrid_api_local en modo Wizard limpio (is_bootstrapped: false); el paso [8/10] no puede omitirse en modo estricto." >&2
            exit 1
        fi
        echo "ℹ️ Contenedor rosgrid_api_local en modo Wizard limpio (is_bootstrapped: false); omitiendo validación autenticada para preservar estado virgen."
    elif [ -z "${ROSGRID_ADMIN_PASSWORD:-}" ]; then
        if [ "${STRICT_MODE}" = true ]; then
            echo "❌ ERROR [--strict]: ROSGRID_ADMIN_PASSWORD no definido en entorno; el paso [8/10] no puede omitirse en modo estricto." >&2
            exit 1
        fi
        echo "ℹ️ ROSGRID_ADMIN_PASSWORD no definido en entorno; omitiendo validación en vivo de contratos front-back."
    else
        docker exec -i \
            -e "ROSGRID_ADMIN_PASSWORD=${ROSGRID_ADMIN_PASSWORD}" \
            -e "PYTHONPATH=/app" \
            rosgrid_api_local sh -c 'trap "rm -f /tmp/validar_comunicacion_front_back.py" EXIT; cat > /tmp/validar_comunicacion_front_back.py && python3 /tmp/validar_comunicacion_front_back.py' \
            < "${REPO_ROOT}/fastapi/scripts/validar_comunicacion_front_back.py"
    fi
else
    if [ "${STRICT_MODE}" = true ]; then
        echo "❌ ERROR [--strict]: Contenedor rosgrid_api_local inactivo (stack apagado); el paso [8/10] no puede omitirse en modo estricto." >&2
        exit 1
    fi
    echo "ℹ️ Contenedor rosgrid_api_local inactivo (stack apagado); omitiendo validación en vivo de contratos front-back."
fi

# 9. Consistencia Documental 11X (Docs, ROADMAP, ACTIVE_TASK, Invariantes RoSGrid y Workflows CI)
echo -e "\n🗺️  [9/10] Verificando workflows CI y compuerta documental 11X (incluye ROADMAP, ACTIVE_TASK e invariantes RoSGrid)..."
run_py_in_docker .agents/scripts/lint_workflows.py ${SKIP_ARGS[@]+"${SKIP_ARGS[@]}"}
run_py_in_docker .agents/scripts/lint_docs_gate.py ${SKIP_ARGS[@]+"${SKIP_ARGS[@]}"}

# 10. Verificación de Sincronización Documental y Pruebas Obligatorias
echo -e "\n📚 [10/10] Verificando sincronización de documentación y pruebas obligatorias..."
DIFF_BASE="HEAD"
_list_changed_files() {
  local base="$1"
  if [ "${base}" = "HEAD" ]; then
    { git -C "${REPO_ROOT}" diff --name-only HEAD 2>/dev/null || true; git -C "${REPO_ROOT}" ls-files --others --exclude-standard 2>/dev/null || true; } | sort -u
  else
    git -C "${REPO_ROOT}" diff --name-only "${base}..HEAD" 2>/dev/null | sort -u || true
  fi
}

CHANGED_FILES=$(_list_changed_files "HEAD")
if [ -z "${CHANGED_FILES}" ]; then
  DIFF_BASE="HEAD~1"
  CHANGED_FILES=$(_list_changed_files "HEAD~1")
fi

SRC_CODE_CHANGES=$(printf '%s\n' "${CHANGED_FILES}" | grep -E '^(fastapi/src|vue3/src)/' | grep -Ev '\.(unit|spec|test)\.(ts|tsx|js|jsx|vue)$' | grep -Ev '\.md$' || true)
INFRA_CODE_CHANGES=$(printf '%s\n' "${CHANGED_FILES}" | grep -E '^(fastapi/migrations/|docker-compose.*\.yml$|scripts/)' || true)
CODE_CHANGES=$(printf '%s\n%s\n' "${SRC_CODE_CHANGES}" "${INFRA_CODE_CHANGES}" | sed '/^$/d' | sort -u || true)

if [ -n "${CODE_CHANGES}" ]; then
  echo "Se detectaron cambios en código/infraestructura (base=${DIFF_BASE}):"
  while IFS= read -r line; do
    [ -n "${line}" ] && echo "  - ${line}"
  done <<< "${CODE_CHANGES}"

  TEST_CHANGES=$(printf '%s\n' "${CHANGED_FILES}" | grep -E '^(fastapi/tests/|vue3/src/.*\.unit\.ts|tests/bats/)' || true)
  if [ -z "${TEST_CHANGES}" ]; then
    echo "⚠️ ADVERTENCIA: Se modificó código/infraestructura pero NO se detectan pruebas unitarias/BATS nuevas o modificadas (fastapi/tests/, vue3/src/*.unit.ts o tests/bats/)."
    [ "${STRICT_MODE}" = true ] && exit 1
  else
    echo "✔ Pruebas unitarias / BATS 11X detectadas en paralelo:"
    while IFS= read -r t_line; do
      [ -n "${t_line}" ] && echo "  - ${t_line}"
    done <<< "${TEST_CHANGES}"
  fi

  if [ -n "${SRC_CODE_CHANGES}" ]; then
    KARATE_CHANGES=$(printf '%s\n' "${CHANGED_FILES}" | grep -E '^(fastapi/test/.*\.feature|vue3/test/.*\.feature|docs/examples/fastapi/test/|docs/examples/vue3/test/)' || true)
    if [ -z "${KARATE_CHANGES}" ]; then
      echo "⚠️ ADVERTENCIA: Se modificó código fuente (src/) pero NO se detectan escenarios BDD Karate Labs (fastapi/test/ o vue3/test/)."
      echo "Recuerda la Invariante Karate Labs: cada cambio de API o UI DEBE incluir sus escenarios BDD correspondientes."
      [ "${STRICT_MODE}" = true ] && exit 1
    else
      echo "✔ Escenarios BDD Karate Labs detectados en paralelo:"
      while IFS= read -r k_line; do
        [ -n "${k_line}" ] && echo "  - ${k_line}"
      done <<< "${KARATE_CHANGES}"
    fi
  fi

  DOC_CHANGES=$(printf '%s\n' "${CHANGED_FILES}" | grep -E '^(docs/|CHANGELOG\.md|ROADMAP\.md|TESTING\.md|README\.md)' || true)
  if [ -z "${DOC_CHANGES}" ]; then
    echo "⚠️ ADVERTENCIA: Se modificó código/infraestructura pero NO se han actualizado docs/, CHANGELOG.md, ROADMAP.md, TESTING.md o README.md."
    echo "Recuerda la Directiva Suprema: la documentación debe sincronizarse con cada cambio."
    [ "${STRICT_MODE}" = true ] && exit 1
  else
    echo "✔ Documentación actualizada en paralelo:"
    while IFS= read -r doc_line; do
      [ -n "${doc_line}" ] && echo "  - ${doc_line}"
    done <<< "${DOC_CHANGES}"
  fi
else
  echo "✔ No hay cambios pendientes o recientes en src/, fastapi/migrations/, docker-compose*.yml o scripts/."
fi

echo -e "\n══════════════════════════════════════════════════════════════════════"
echo "   ✅ CERTIFICACIÓN EXITOSA (10/10): La tarea cumple con el estándar 11X"
echo "══════════════════════════════════════════════════════════════════════"
