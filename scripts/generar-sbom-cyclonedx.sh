#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Generador automatizado de Software Bill of Materials (SBOM) CycloneDX 1.7 con Trivy 0.76.2 (OWASP DevGuide 5.3.4 / DISA STIG V-222658)

LC_ALL=C
set -euo pipefail

for arg in "$@"; do
  case "${arg}" in
    -h | --help)
      echo "Uso: ./scripts/generar-sbom-cyclonedx.sh"
      echo "  Genera y valida docs/sbom/rosgrid-sbom.cdx.json (CycloneDX 1.7 vía Trivy en Docker efímero)."
      exit 0
      ;;
    *)
      echo "❌ ERROR: Opción no reconocida en generar-sbom-cyclonedx.sh: ${arg}" >&2
      exit 1
      ;;
  esac
done

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="${ROOT_DIR}/docs/sbom"
TRIVY_IMAGE="${TRIVY_IMAGE:-aquasec/trivy:0.76.2@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb}"
VERSION="$(awk -F'"' '/^version =/{print $2; exit}' "${ROOT_DIR}/fastapi/pyproject.toml")"
VERSION="${VERSION:-1.3.0}"

mkdir -p "${OUT_DIR}"

if ! docker image inspect "${TRIVY_IMAGE}" >/dev/null 2>&1; then
  docker pull "${TRIVY_IMAGE}"
fi

echo "[SBOM] Generando CycloneDX SBOM v${VERSION} para Backend (fastapi/) y Frontend (vue3/) en contenedor efímero Trivy..."
docker run --rm --restart=no \
  --security-opt=no-new-privileges:true \
  --user "$(id -u):$(id -g)" \
  -e HOME=/tmp \
  -e TRIVY_CACHE_DIR=/tmp/trivy-cache \
  -v "${ROOT_DIR}:/workspace:ro" \
  -v "${OUT_DIR}:/out" \
  "${TRIVY_IMAGE}" fs \
  --config /workspace/.trivy.yaml \
  --skip-dirs docs,scripts,.agents,.github,fastapi/mutants,vue3/node_modules,vue3/dist,fastapi/.venv,.git \
  --format cyclonedx \
  --output /out/rosgrid-sbom.cdx.json \
  /workspace

PYPI_COUNT=$(docker run --rm --restart=no --network none --security-opt=no-new-privileges:true --entrypoint python3 \
  -u "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "${OUT_DIR}:/out:ro" \
  sinfallas/base-python-uv:3.15 -c '
import json, sys
with open("/out/rosgrid-sbom.cdx.json", encoding="utf-8") as fh:
    bom = json.load(fh)
comps = bom.get("components", [])
pypi = sum(1 for c in comps if "pkg:pypi/" in c.get("purl", ""))
npm = sum(1 for c in comps if "pkg:npm/" in c.get("purl", ""))
print(f"{pypi} {npm}")
if pypi == 0 or npm == 0:
    sys.exit(1)
') || {
  echo "[ERROR] SBOM CycloneDX incompleto: se requieren componentes >0 pkg:pypi/ y >0 pkg:npm/." >&2
  exit 1
}

read -r PYPI_TOTAL NPM_TOTAL <<< "${PYPI_COUNT}"
echo "[OK] SBOM CycloneDX 1.7 (Trivy 0.76.2) v${VERSION} verificado (${PYPI_TOTAL} pkg:pypi/, ${NPM_TOTAL} pkg:npm/) en docs/sbom/rosgrid-sbom.cdx.json"
