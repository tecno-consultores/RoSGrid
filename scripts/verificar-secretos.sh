#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Propósito: Detección preventiva de credenciales y secretos hardcodeados en archivos staged o en el repositorio.

LC_ALL=C
set -euo pipefail

BASH_QA_IMAGE="${QA_BASH_IMAGE:-sinfallas/base-bash-qa@sha256:2d1f579e20ef384e85da839304dbae2d28231fcdc893c21cbe79861b44d675a7}"
QA_DOCKERENV_FILE="${QA11X_DOCKERENV_PATH:-/.dockerenv}"
CALLER_PWD="$(pwd -P)"
if command -v git >/dev/null 2>&1 && git -c safe.directory='*' rev-parse --show-toplevel >/dev/null 2>&1; then
  WORK_ROOT="$(git -c safe.directory='*' rev-parse --show-toplevel)"
  WORK_ROOT="$(cd "${WORK_ROOT}" 2>/dev/null && pwd -P)"
else
  WORK_ROOT="${CALLER_PWD}"
fi

EXPLICIT_TARGETS=0
SCAN_ALL=0
STOP_OPTS=0
CLI_TARGETS=()
for arg in "$@"; do
  if [ "${STOP_OPTS}" -eq 1 ]; then
    EXPLICIT_TARGETS=1
    CLI_TARGETS+=("${arg}")
    continue
  fi
  case "${arg}" in
    -h | --help)
      echo "Uso: ./scripts/verificar-secretos.sh [--all] [archivo_o_ruta ...]"
      echo "  Escanea archivos del repositorio (o rutas indicadas) contra credenciales expuestas (Regla Cero)."
      echo "  --all  Escanea todo el árbol de archivos trackeados y no ignorados del repositorio."
      exit 0
      ;;
    -a | --all)
      SCAN_ALL=1
      ;;
    --)
      STOP_OPTS=1
      ;;
    -*)
      echo "❌ ERROR: Opción no reconocida en verificar-secretos.sh: ${arg}" >&2
      exit 1
      ;;
    *)
      EXPLICIT_TARGETS=1
      CLI_TARGETS+=("${arg}")
      ;;
  esac
done

relativize_repo_targets() {
  local arg="" dir_part="" base_part="" abs_dir="" abs_arg="" rel_arg="" candidate=""
  REL_TARGETS=()
  for arg in "$@"; do
    if [ -z "${arg}" ]; then
      echo "❌ ERROR: Ruta objetivo vacía no permitida." >&2
      exit 1
    fi
    if [[ "${arg}" == /* ]]; then
      candidate="${arg}"
    elif [ "${CALLER_PWD}" != "${WORK_ROOT}" ]; then
      candidate="${CALLER_PWD}/${arg#./}"
    else
      candidate=""
    fi

    if [ -n "${candidate}" ]; then
      if [ -d "${candidate}" ]; then
        abs_arg="$(cd "${candidate}" 2>/dev/null && pwd -P)" || {
          echo "🚨 ERROR CRÍTICO: No se pudo resolver la ruta (${arg})." >&2
          exit 1
        }
      else
        dir_part="$(dirname "${candidate}")"
        base_part="$(basename "${candidate}")"
        if [ "${base_part}" = ".." ] || [ "${base_part}" = "." ]; then
          echo "🚨 ERROR CRÍTICO: Path traversal bloqueado (${arg})." >&2
          exit 1
        fi
        if [ -d "${dir_part}" ]; then
          abs_dir="$(cd "${dir_part}" 2>/dev/null && pwd -P)" || {
            echo "🚨 ERROR CRÍTICO: No se pudo resolver la ruta (${arg})." >&2
            exit 1
          }
          abs_arg="${abs_dir%/}/${base_part}"
        else
          abs_arg="${candidate}"
        fi
      fi
      if [ "${abs_arg}" = "${WORK_ROOT}" ]; then
        rel_arg="."
      elif [[ "${abs_arg}" == "${WORK_ROOT}/"* ]]; then
        rel_arg="${abs_arg#"${WORK_ROOT}/"}"
      else
        echo "🚨 ERROR CRÍTICO: Ruta fuera del repositorio (${arg})." >&2
        exit 1
      fi
    else
      rel_arg="${arg#./}"
    fi
    case "${rel_arg}" in
      .. | ../* | */../* | */..)
        echo "🚨 ERROR CRÍTICO: Path traversal bloqueado (${arg})." >&2
        exit 1
        ;;
    esac
    REL_TARGETS+=("${rel_arg}")
  done
}

REL_TARGETS=()
if [ "${#CLI_TARGETS[@]}" -gt 0 ]; then
  relativize_repo_targets "${CLI_TARGETS[@]}"
fi

if [ ! -f "${QA_DOCKERENV_FILE}" ] && [ "${QA11X_INSIDE_DOCKER:-0}" != "1" ]; then
  if ! command -v docker >/dev/null 2>&1; then
    echo "❌ [Secretos] Se requiere Docker para ejecutar verificar-secretos.sh bajo Regla Cero." >&2
    exit 1
  fi
  SCRIPT_ABS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")"
  exec docker run --rm --network none --restart=no --security-opt=no-new-privileges:true -u "$(id -u):$(id -g)" -e HOME=/tmp -e QA11X_INSIDE_DOCKER=1 -e QA11X_EXPLICIT_TARGETS="${EXPLICIT_TARGETS}" -e QA11X_SCAN_ALL="${SCAN_ALL}" -v "${WORK_ROOT}:/repo:ro" -v "${SCRIPT_ABS}:/qa-bin/verificar-secretos.sh:ro" -w /repo "${BASH_QA_IMAGE}" bash /qa-bin/verificar-secretos.sh -- "${REL_TARGETS[@]+"${REL_TARGETS[@]}"}"
fi

cd "${WORK_ROOT}" || exit 1

if [ "${QA11X_EXPLICIT_TARGETS:-0}" -eq 1 ]; then
  EXPLICIT_TARGETS=1
fi
if [ "${QA11X_SCAN_ALL:-0}" -eq 1 ]; then
  SCAN_ALL=1
fi

TARGET_FILES=("${REL_TARGETS[@]+"${REL_TARGETS[@]}"}")

# Bloquear de inmediato si .env o variantes sensibles (.env.*) fueron añadidos al índice de Git o pasados como objetivo
if command -v git >/dev/null 2>&1; then
  TRACKED_ENV="$(git -c safe.directory='*' -c core.quotePath=false ls-files 2>/dev/null | grep -E '(^|/)\.env(\..+)?$' | grep -Ev '\.(example|sample|template)$' || true)"
  if [ -n "${TRACKED_ENV}" ]; then
    echo "🚨 ERROR CRÍTICO: Archivo sensible trackeado en Git (${TRACKED_ENV}). Ejecute 'git rm --cached'." >&2
    exit 1
  fi
fi

if [ "${EXPLICIT_TARGETS}" -eq 0 ] && { [ "${#TARGET_FILES[@]}" -eq 0 ] || [ "${SCAN_ALL}" -eq 1 ]; }; then
  TARGET_FILES=()
  if command -v git >/dev/null 2>&1 && git -c safe.directory='*' rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    git_all="$({
      git -c safe.directory='*' -c core.quotePath=false ls-files 2>/dev/null || true
      git -c safe.directory='*' -c core.quotePath=false diff --name-only --diff-filter=d HEAD 2>/dev/null || true
      git -c safe.directory='*' -c core.quotePath=false diff --cached --name-only --diff-filter=d 2>/dev/null || true
      git -c safe.directory='*' -c core.quotePath=false ls-files --others --exclude-standard 2>/dev/null || true
    } | sort -u)"
    while IFS= read -r line; do
      [ -n "${line}" ] && TARGET_FILES+=("${line}")
    done <<<"${git_all}"
  else
    non_git_files="$(find . \( -name .git -o -name node_modules -o -name dist -o -name .venv -o -name vendor -o -name target -o -name graphify-out -o -name .pytest_cache -o -name __pycache__ -o -name coverage -o -name .mypy_cache -o -name .ruff_cache -o -name .stryker-tmp \) -prune -o -type f -print 2>/dev/null | sort || true)"
    while IFS= read -r line; do
      line="${line#./}"
      [ -n "${line}" ] && TARGET_FILES+=("${line}")
    done <<<"${non_git_files}"
  fi
fi

if [ "${#TARGET_FILES[@]}" -eq 0 ]; then
  echo "✔ [Secretos] 0 archivos para escanear."
  exit 0
fi

for target in "${TARGET_FILES[@]}"; do
  [ -n "${target}" ] || continue
  if [[ "${target}" =~ (^|/)\.env(\.[^/]+)?$ ]] && [[ ! "${target}" =~ \.(example|sample|template)$ ]]; then
    echo "🚨 ERROR CRÍTICO: Archivo sensible .env bloqueado (${target})." >&2
    exit 1
  fi
done

FILTERED_FILES=()
for file in "${TARGET_FILES[@]}"; do
  [ -n "$file" ] || continue
  if [ -d "$file" ]; then
    expanded_dir_files="$(find "$file" \( -name .git -o -name node_modules -o -name dist -o -name .venv -o -name vendor -o -name target -o -name graphify-out -o -name .pytest_cache -o -name __pycache__ -o -name coverage -o -name .mypy_cache -o -name .ruff_cache -o -name .stryker-tmp \) -prune -o -type f -print 2>/dev/null | sort || true)"
    while IFS= read -r expanded; do
      expanded="${expanded#./}"
      [ -n "$expanded" ] || continue
      if [[ "$expanded" =~ (^|/)\.env(\.[^/]+)?$ ]] && [[ ! "$expanded" =~ \.(example|sample|template)$ ]]; then
        echo "🚨 ERROR CRÍTICO: Archivo sensible .env bloqueado (${expanded})." >&2
        exit 1
      fi
      if [[ ! "$expanded" =~ \.(png|jpg|jpeg|gif|ico|pdf|lock|svg|pyc)$ ]]; then
        FILTERED_FILES+=("$expanded")
      fi
    done <<<"${expanded_dir_files}"
  elif [ -f "$file" ]; then
    if [[ ! "$file" =~ \.(png|jpg|jpeg|gif|ico|pdf|lock|svg|pyc)$ ]]; then
      FILTERED_FILES+=("$file")
    fi
  elif [ "${EXPLICIT_TARGETS}" -eq 1 ]; then
    echo "❌ ERROR: Ruta o archivo objetivo inexistente: $file" >&2
    exit 1
  fi
done

if [ "${#TARGET_FILES[@]}" -gt 0 ] && [ "${#FILTERED_FILES[@]}" -eq 0 ]; then
  echo "✔ [Secretos] 0 archivos sujetos a escaneo de secretos."
  exit 0
fi

is_test_file() {
  local path="$1"
  [[ "$path" =~ (^|/)(tests?|__tests__)/ ]] ||
    [[ "$path" =~ (^|/)test_[^/]+\.py$ ]] ||
    [[ "$path" =~ \.(unit|spec|test)\.(py|ts|tsx|js|jsx)$ ]] ||
    [[ "$path" =~ \.bats$ ]] ||
    [[ "$path" =~ \.feature$ ]]
}

is_quoted_key_exempt_file() {
  local path="$1"
  is_test_file "$path" ||
    [[ "$path" =~ (^|/)docs/ ]] ||
    [[ "$path" =~ (^|/)e2e/ ]] ||
    [[ "$path" =~ (^|/)locustfile ]] ||
    [[ "$path" =~ (^|/)(locales|i18n)/.*\.json$ ]]
}

HIGH_CONFIDENCE_REGEX='-----BEGIN (RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----|((npm|ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|glpat-[A-Za-z0-9_-]{20,}|(AKIA|ASIA)[0-9A-Z]{16}|(aws_secret_access_key|AWS_SECRET_ACCESS_KEY)[[:space:]]*[=:][[:space:]]*["'\'']?[A-Za-z0-9/+=]{30,}["'\'']?|(sk|rk|pk)_live_[A-Za-z0-9]{16,}|whsec_[A-Za-z0-9]{20,}|[0-9]{8,10}:[A-Za-z0-9_-]{35}|sk-proj-[A-Za-z0-9_-]{16,}|sk-ant-[A-Za-z0-9_-]{16,}|AIza[A-Za-z0-9_-]{12,}|xox[baprs]-[0-9A-Za-z-]{10,})|(postgresql(\+[a-z0-9_]+)?|postgres|rediss?|mysql(\+[a-z0-9_]+)?|mongodb(\+srv)?|amqp)://[^[:space:]"'\'':/@]*:[^[:space:]"'\''/@]{4,}@[^[:space:]"'\'']+'
GENERIC_SECRET_REGEX='(password|passwd|secret|api[_-]key|token)[[:space:]]*[=:][[:space:]]*["'\''][A-Za-z0-9_+/=!@#%^&*?$~.-]{16,}["'\'']|^[[:space:]]*(-[[:space:]]+|export[[:space:]]+)?[A-Za-z0-9_-]*(password|passwd|secret|api[_-]key|token)(=[A-Za-z0-9_+/=!@#%^&*?$~.-]{16,}|:[[:space:]]+[A-Za-z0-9_+/=!@#%^&*?$~-]{16,})([[:space:]]+(#.*)?)?[[:space:]]*$'
QUOTED_KEY_SECRET_REGEX='(password|passwd|secret|api[_-]key|token)["'\''][[:space:]]*[=:][[:space:]]*["'\''][A-Za-z0-9_+/=!@#%^&*?$~.-]{16,}["'\'']'
SAFE_URL_REGEX='https?://(127\.0\.0\.1|0\.0\.0\.0|\[::1\]|([A-Za-z0-9-]+\.)?example\.(com|org|net))[^[:space:]"'\'']*'
PLACEHOLDER_REGEX='(TU_TOKEN|tu_clave_aqui|tu_token_aqui|cambiar_en_entorno_local|reemplazar_con_|tu_api_key_|CambiarPor|CAMBIAR_POR_|ClaveRobusta|new_password_123|CHANGE[_-]?ME|EXAMPLE_ONLY|example_placeholder|YOUR_TOKEN_EXAMPLE|TU_TOKEN_EXAMPLE|sk-proj-placeholder|placeholder|dummy|00000000|test-load-token|ephemeral|xxxxxx|__[A-Z0-9_]{3,}__|<[^>]+>|https?://(127\.0\.0\.1|0\.0\.0\.0|\[::1\]|([a-z0-9-]+\.)?example\.(com|org|net))|env\.|process\.env|os\.environ|\$\{)'
TEST_FIXTURE_ALLOW_REGEX='(e2e-mock-csrf-token|Mock(RouterApiPass|CanonUser|WrongPassword|IdorAttempt|LegacyReject|FixturePassword|E2eAdminPass))'
IGNORE_COMMENT_REGEX='(^|[[:space:]"'\'';,})]|])(#|//|/\*|<!--)[[:space:]]*secret-scan-ignore([[:space:]]*[:(][^"'\'']*)?([[:space:]]*(\*/|-->))?[[:space:]]*$'

MATCHED_FILES=()
for f in "${FILTERED_FILES[@]}"; do
  [ -f "$f" ] || continue
  NORMALIZED_LINES=$(sed -E -e "s#${SAFE_URL_REGEX}#__QA_SAFE_URL__#g" -e 's#([=:][[:space:]]*)[A-Za-z_][A-Za-z0-9_.]*\(#\1__QA_CALL__(#g' -- "$f" 2>/dev/null | grep -vE -e "${IGNORE_COMMENT_REGEX}" || true)
  if [ -n "${NORMALIZED_LINES}" ] && is_test_file "$f"; then
    NORMALIZED_LINES=$(printf '%s\n' "${NORMALIZED_LINES}" | grep -vF 'qa-secret-fixture-ok' || true)
  fi
  [ -n "${NORMALIZED_LINES}" ] || continue

  HIGH_HITS=$(printf '%s\n' "${NORMALIZED_LINES}" | grep -oE -e "${HIGH_CONFIDENCE_REGEX}" | sed -E 's/[[:space:]]+#.*$//' | grep -viE -e "${PLACEHOLDER_REGEX}" || true)

  GENERIC_REGEX="${GENERIC_SECRET_REGEX}"
  if ! is_quoted_key_exempt_file "$f"; then
    GENERIC_REGEX="${GENERIC_SECRET_REGEX}|${QUOTED_KEY_SECRET_REGEX}"
  fi
  GENERIC_HITS=$(printf '%s\n' "${NORMALIZED_LINES}" | grep -oiE -e "${GENERIC_REGEX}" | sed -E 's/[[:space:]]+#.*$//' | grep -viE -e "${PLACEHOLDER_REGEX}" || true)
  if [ -n "${GENERIC_HITS}" ] && is_quoted_key_exempt_file "$f"; then
    GENERIC_HITS=$(printf '%s\n' "${GENERIC_HITS}" | grep -vE -e "${TEST_FIXTURE_ALLOW_REGEX}" || true)
  fi

  if [ -n "${HIGH_HITS}" ] || [ -n "${GENERIC_HITS}" ]; then
    MATCHED_FILES+=("$f")
  fi
done

if [ "${#MATCHED_FILES[@]}" -gt 0 ]; then
  echo "🚨 ERROR: Posible secreto o clave privada hardcodeada detectada en:" >&2
  for mfile in "${MATCHED_FILES[@]}"; do
    echo "  - ${mfile}" >&2
  done
  exit 1
fi

echo "✔ [Secretos] 0 secretos expuestos (${#FILTERED_FILES[@]} archivos escaneados)."
exit 0
