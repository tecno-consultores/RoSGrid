#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Propósito: Instalar hooks Git nativos que ejecutan todas las validaciones dentro de Docker (Regla Cero).

LC_ALL=C
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}" || exit 1

echo "🛡️ Configurando Barrera de Entrada Corporativa (Regla Cero — 100% Docker)..."

if ! command -v docker >/dev/null 2>&1; then
  echo "❌ Error: Docker no está instalado o no está en el PATH." >&2
  exit 1
fi

if ! git rev-parse --git-dir >/dev/null 2>&1; then
  echo "❌ Error: Este directorio no es un repositorio Git válido." >&2
  exit 1
fi

HOOKS_DIR="$(git rev-parse --git-path hooks)"
mkdir -p "${HOOKS_DIR}"

cat >"${HOOKS_DIR}/pre-commit" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(git rev-parse --show-toplevel)"
cd "${REPO_ROOT}"

mapfile -t STAGED_FILES < <(git diff --cached --name-only --diff-filter=ACMR)
if [ "${#STAGED_FILES[@]}" -eq 0 ]; then
  exit 0
fi

./scripts/verificar-secretos.sh -- "${STAGED_FILES[@]}"

PY_FILES=()
VUE_FILES=()
SH_FILES=()
for f in "${STAGED_FILES[@]}"; do
  case "$f" in
    fastapi/*.py | fastapi/**/*.py) PY_FILES+=("${f#fastapi/}") ;;
    vue3/*.ts | vue3/**/*.ts | vue3/*.vue | vue3/**/*.vue | vue3/*.js | vue3/**/*.js) VUE_FILES+=("$f") ;;
    scripts/*.sh | scripts/**/*.sh | .agents/scripts/*.sh | fastapi/scripts/*.sh | vue3/scripts/*.sh) SH_FILES+=("$f") ;;
  esac
done

if [ "${#PY_FILES[@]}" -gt 0 ]; then
  PY_IMG="sinfallas/base-python-uv:3.15"
  if docker image inspect sinfallas/rosgrid-backend:local-test >/dev/null 2>&1; then
    PY_IMG="sinfallas/rosgrid-backend:local-test"
  fi
  docker run --rm --restart=no --network none --security-opt=no-new-privileges:true --entrypoint ruff -u "$(id -u):$(id -g)" -e HOME=/tmp \
    -v "${REPO_ROOT}/fastapi:/app:ro" -w /app "${PY_IMG}" check --no-cache "${PY_FILES[@]}"
fi

if [ "${#VUE_FILES[@]}" -gt 0 ] && [ -d "${REPO_ROOT}/vue3/node_modules" ]; then
  docker run --rm --restart=no --network none --security-opt=no-new-privileges:true -u "$(id -u):$(id -g)" -e HOME=/tmp \
    -v "${REPO_ROOT}/vue3:/app:ro" -w /app sinfallas/base-node-ionic:26 \
    npx eslint --max-warnings=0 src --ext .ts,.vue
fi

if [ "${#SH_FILES[@]}" -gt 0 ]; then
  if docker image inspect sinfallas/base-bash-qa:latest >/dev/null 2>&1; then
    docker run --rm --restart=no --network none --security-opt=no-new-privileges:true -u "$(id -u):$(id -g)" -e HOME=/tmp \
      -v "${REPO_ROOT}:/workspace:ro" -w /workspace sinfallas/base-bash-qa:latest \
      shellcheck -x "${SH_FILES[@]}"
  elif docker image inspect sinfallas/base-python-uv:3.15 >/dev/null 2>&1; then
    docker run --rm --restart=no --network none --security-opt=no-new-privileges:true --entrypoint bash -u "$(id -u):$(id -g)" -e HOME=/tmp \
      -v "${REPO_ROOT}:/workspace:ro" -w /workspace sinfallas/base-python-uv:3.15 \
      -c 'for shf in "$@"; do bash -n "$shf"; done' -- "${SH_FILES[@]}"
  elif docker image inspect sinfallas/base-node-ionic:26 >/dev/null 2>&1; then
    docker run --rm --restart=no --network none --security-opt=no-new-privileges:true --entrypoint bash -u "$(id -u):$(id -g)" -e HOME=/tmp \
      -v "${REPO_ROOT}:/workspace:ro" -w /workspace sinfallas/base-node-ionic:26 \
      -c 'for shf in "$@"; do bash -n "$shf"; done' -- "${SH_FILES[@]}"
  else
    echo "❌ Error (Regla Cero): se requiere imagen Docker (sinfallas/base-bash-qa:latest o base-*) para validar shell scripts." >&2
    exit 1
  fi
fi
EOF

cat >"${HOOKS_DIR}/commit-msg" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(git rev-parse --show-toplevel)"
MSG_FILE="${1:?Ruta del archivo de mensaje de commit requerida}"
MSG_ABS="$(cd "$(dirname "${MSG_FILE}")" && pwd)/$(basename "${MSG_FILE}")"

docker run --rm --restart=no --network none --security-opt=no-new-privileges:true -u "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "${REPO_ROOT}:/workspace:ro" \
  -v "${MSG_ABS}:/tmp/COMMIT_EDITMSG:ro" \
  -w /workspace \
  sinfallas/base-node-ionic:26 \
  node -e '
const fs = require("fs");
const cfg = require("./commitlint.config.js");
const raw = fs.readFileSync("/tmp/COMMIT_EDITMSG", "utf8");
const header = (raw.split(/\r?\n/)[0] || "").trim();
if (/^(Merge |Revert "|fixup! |squash! )/.test(header)) process.exit(0);
const types = cfg.rules["type-enum"][2];
const scopes = cfg.rules["scope-enum"][2];
const maxLen = cfg.rules["header-max-length"][2] || 72;
if (header.length > maxLen) {
  console.error(`❌ Commit header excede ${maxLen} chars (${header.length}).`);
  process.exit(1);
}
const re = new RegExp(`^(${types.join("|")})(?:\\((${scopes.join("|")})\\))?!?: (.+)$`);
const m = header.match(re);
if (!m) {
  console.error(`❌ Formato Conventional Commits inválido: "${header}"`);
  console.error(`   Tipos: ${types.join(", ")} | Scopes: ${scopes.join(", ")}`);
  process.exit(1);
}
const subject = m[3];
if (!subject || subject.endsWith(".") || /^[A-Z]/.test(subject)) {
  console.error("❌ El asunto debe iniciar en minúscula y no terminar en punto.");
  process.exit(1);
}
'
EOF

cat >"${HOOKS_DIR}/pre-push" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(git rev-parse --show-toplevel)"
cd "${REPO_ROOT}"

./scripts/auditar-infra.sh
./.agents/scripts/certify_task_completion.sh
EOF

chmod +x "${HOOKS_DIR}/pre-commit" "${HOOKS_DIR}/commit-msg" "${HOOKS_DIR}/pre-push"

echo "✅ ¡Hooks Git instalados en ${HOOKS_DIR} (100% Docker efímero, cero instalaciones en host)!"
exit 0
