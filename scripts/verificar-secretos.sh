#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Propósito: Detección preventiva de credenciales, llaves privadas, JWTs y secretos hardcodeados.

LC_ALL=C
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

RAW_FILES=("$@")

# Bloquear de inmediato archivos .env reales trackeados o pasados como objetivo
if command -v git >/dev/null 2>&1; then
  TRACKED_ENV="$(git -c safe.directory='*' ls-files 2>/dev/null | grep -E '(^|/)\.env(\.[^/]+)?$' | grep -Ev '\.(example|sample|template)$' || true)"
  if [ -n "${TRACKED_ENV}" ]; then
    echo "🚨 ERROR CRÍTICO: Archivo sensible .env trackeado en Git (${TRACKED_ENV}). Ejecute 'git rm --cached'." >&2
    exit 1
  fi
fi

for target in "${RAW_FILES[@]}"; do
  [ -n "${target}" ] || continue
  if [[ "${target}" =~ (^|/)\.env(\.[^/]+)?$ ]] && [[ ! "${target}" =~ \.(example|sample|template)$ ]]; then
    echo "🚨 ERROR CRÍTICO: Archivo sensible .env bloqueado (${target})." >&2
    exit 1
  fi
done

# Integración efímera con zricethezav/gitleaks si la imagen existe localmente
if [ "${#RAW_FILES[@]}" -eq 0 ] && command -v docker >/dev/null 2>&1; then
  GITLEAKS_IMG="$(docker images --format '{{.Repository}}:{{.Tag}}' 2>/dev/null | grep -m1 '^zricethezav/gitleaks:' || true)"
  if [ -n "${GITLEAKS_IMG}" ]; then
    if ! docker run --rm --network none -u "$(id -u):$(id -g)" -v "${REPO_ROOT}:/repo:ro" -w /repo "${GITLEAKS_IMG}" detect --source . --no-git --exit-code 1; then
      echo "🚨 ERROR: Gitleaks detectó un secreto expuesto en el repositorio." >&2
      exit 1
    fi
  fi
fi

if [ "${#RAW_FILES[@]}" -eq 0 ]; then
  mapfile -t RAW_FILES < <(git -c safe.directory='*' ls-files 2>/dev/null || true)
fi

FILES_TO_SCAN=()
for f in "${RAW_FILES[@]}"; do
  [ -f "$f" ] || continue
  case "$f" in
    docs/* | */tests/* | *.unit.py | *.unit.ts | *.feature | *.feature.example | */graphify-out/* | graphify-out/* | scripts/verificar-secretos.sh)
      continue
      ;;
    *.png | *.jpg | *.jpeg | *.gif | *.ico | *.pdf | *.lock | *.svg | *.pyc | *.woff2)
      continue
      ;;
  esac
  FILES_TO_SCAN+=("$f")
done

if [ "${#FILES_TO_SCAN[@]}" -eq 0 ]; then
  echo "✔ [Secretos] 0 archivos sujetos a escaneo."
  exit 0
fi

# Patrones estrictos:
# 1. Llaves privadas PEM/OpenSSH/PGP
# 2. JWT reales (header.payload.signature)
# 3. Tokens de proveedor (ghp_, github_pat_, glpat-, AKIA, sk-proj-, sk-ant-, AIza, xox[baprs]-, npm_)
# 4. Asignaciones con literales entrecomillados o secretos Base64 de >=20 chars en password/secret/api_key/vault_key/token
SECRET_REGEX='-----BEGIN (RSA |EC |OPENSSH |DSA |ENCRYPTED |PGP )?PRIVATE KEY-----|eyJ[A-Za-z0-9_-]{12,}\.eyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}|((npm|ghp|gho|ghu|ghs)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|sk-proj-[A-Za-z0-9_-]{16,}|sk-ant-[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{12,}|xox[baprs]-[0-9A-Za-z-]{10,})|(password|passwd|secret|api_key|apikey|vault_key|token)[[:space:]]*[=:][[:space:]]*(["'\''][A-Za-z0-9+/=_-]{16,}["'\'']|[A-Za-z0-9+/]{20,}={1,2}([[:space:]]|$))'
PLACEHOLDER_REGEX='(TU_TOKEN|tu_clave_aqui|tu_token_aqui|CHANGE[_-]?ME|EXAMPLE_ONLY|example_placeholder|YOUR_TOKEN_EXAMPLE|TU_TOKEN_EXAMPLE|sk-proj-placeholder|placeholder|dummy|00000000|mock|fake|ephemeral|cambiar_en_entorno_local|CambiarPorPassword|ClaveRobustaCifradoRespaldo|reemplazar_con_|MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=|bG9jYWxfcHJvZF92YWxpZGF0aW9uX3ZhdWx0X2tleV8=|local_prod_validation_|qa_jwt_secret_key|qa_csrf_hmac_secret|xxxxxx|<[^>]+>|env\.|process\.env|os\.environ|\$\{)'

FOUND=0
for f in "${FILES_TO_SCAN[@]}"; do
  HITS="$(grep -niEHn -e "${SECRET_REGEX}" -- "$f" 2>/dev/null | grep -viE -e "${PLACEHOLDER_REGEX}" || true)"
  if [ -n "${HITS}" ]; then
    if [ "${FOUND}" -eq 0 ]; then
      echo "🚨 ERROR: Posible secreto, JWT o llave privada hardcodeada detectada:" >&2
    fi
    printf '%s\n' "${HITS}" >&2
    FOUND=1
  fi
done

if [ "${FOUND}" -ne 0 ]; then
  exit 1
fi

echo "✔ [Secretos] 0 secretos expuestos (${#FILES_TO_SCAN[@]} archivos escaneados)."
exit 0
