#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Propósito: Auditoría efímera de Infraestructura como Código (IaC) usando Trivy con versión fijada.

LC_ALL=C
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

echo "🛡️ Iniciando Auditoría de Seguridad de Infraestructura (Trivy IaC)..."

# Validación estática anti-errores comunes en CI/Makefiles (QA-CI-ESCAPE-01 y QA-MAKE-CURDIR-01)
if [ -d "${REPO_ROOT}/.github/workflows" ]; then
  while IFS= read -r -d '' wf_file; do
    if awk '
      /^[[:space:]]*#/ { next }
      /\$\$[({][A-Za-z_]/ {
        printf "❌ [QA-CI-ESCAPE-01] %s:%d: Escape de doble dólar en GitHub Actions.\n", FILENAME, NR > "/dev/stderr"
        bad = 1
      }
      END { exit bad }
    ' "${wf_file}"; then
      :
    else
      exit 1
    fi
  done < <(find "${REPO_ROOT}/.github/workflows" -type f \( -name '*.yml' -o -name '*.yaml' \) -print0)
fi

while IFS= read -r -d '' mk_file; do
  if awk '
    /^[[:space:]]*#/ { next }
    { chk = $0; gsub(/\$\$/, "", chk) }
    chk ~ /\$\(PWD\)/ || chk ~ /\$\{PWD\}/ {
      printf "❌ [QA-MAKE-CURDIR-01] %s:%d: Sub-Makefile usa PWD en lugar de $(CURDIR).\n", FILENAME, NR > "/dev/stderr"
      bad = 1
    }
    END { exit bad }
  ' "${mk_file}"; then
    :
  else
    exit 1
  fi
done < <(find "${REPO_ROOT}" -mindepth 2 -maxdepth 3 \
  \( -name node_modules -o -name .git -o -name dist -o -name .venv -o -name docs \) -prune \
  -o -type f -name 'Makefile' -print0)

# Imagen Trivy estrictamente fijada (sin fallback a :latest)
TRIVY_IMAGE="${TRIVY_IMAGE:-aquasec/trivy:0.58.2}"
if ! docker image inspect "${TRIVY_IMAGE}" >/dev/null 2>&1; then
  docker pull "${TRIVY_IMAGE}"
fi

docker run --rm \
  -v "${REPO_ROOT}:/app:ro" \
  -w /app \
  "${TRIVY_IMAGE}" config . \
  --config /app/.trivy.yaml \
  --severity HIGH,CRITICAL \
  --exit-code 1

echo "✅ IaC validado. Escaneando vulnerabilidades (CVEs) en el File System..."

docker run --rm \
  -v "${REPO_ROOT}:/app:ro" \
  -w /app \
  "${TRIVY_IMAGE}" fs . \
  --config /app/.trivy.yaml \
  --severity HIGH,CRITICAL \
  --exit-code 1

echo "✅ Auditoría de Infraestructura superada. Entorno seguro."
exit 0
