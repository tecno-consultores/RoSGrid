#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Propósito: Compilación Multi-Arquitectura (amd64, arm64) y Publicación a Docker Hub tras Validación Local

LC_ALL=C
set -euo pipefail

if [[ "${EUID}" -eq 0 ]]; then
	echo -e "\e[00;31mERROR: NO debe ser root.\e[00m" >&2
	exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}" || exit 1

VERSION="$(awk -F'"' '/^version =/{print $2; exit}' "${REPO_ROOT}/fastapi/pyproject.toml")"
VERSION="${VERSION:-1.4.1}"
BINFMT_IMAGE="${BINFMT_IMAGE:-tonistiigi/binfmt:qemu-v9.2.2}"
TRIVY_IMAGE="${TRIVY_IMAGE:-aquasec/trivy:0.76.2@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb}"
SKIP_VALIDATION=false
CHECK_VERSION_ONLY=false
TMP_SCAN_DIR=""

# Procesar argumentos
for arg in "$@"; do
	case "$arg" in
		--skip-validation)
			SKIP_VALIDATION=true
			;;
		--check-version-only)
			CHECK_VERSION_ONLY=true
			;;
		-h|--help)
			echo "Uso: ./scripts/build.sh [VERSION] [--skip-validation] [--check-version-only]"
			echo "Ejemplo: ./scripts/build.sh ${VERSION}"
			exit 0
			;;
		-*)
			echo "❌ ERROR: Opción no reconocida en build.sh: ${arg}" >&2
			exit 1
			;;
		*)
			VERSION="$arg"
			;;
	esac
done

validate_version_coherence() {
	local expected="$1"
	local py_ver vue_ver env_ver compose_be_ver compose_fe_ver
	py_ver="$(awk -F'"' '/^version =/{print $2; exit}' "${REPO_ROOT}/fastapi/pyproject.toml")"
	vue_ver="$(awk -F'"' '/"version"[[:space:]]*:/{print $4; exit}' "${REPO_ROOT}/vue3/package.json")"
	env_ver="$(awk -F'=' '/^[[:space:]]*ROSGRID_IMAGE_TAG=/{print $2; exit}' "${REPO_ROOT}/.env.example" | tr -d "\"'[:space:]")"
	compose_be_ver="$(sed -nE 's|.*sinfallas/rosgrid-backend:\$\{ROSGRID_IMAGE_TAG:-([^}]+)\}.*|\1|p' "${REPO_ROOT}/docker-compose.prod.yml" | head -n 1)"
	compose_fe_ver="$(sed -nE 's|.*sinfallas/rosgrid-frontend:\$\{ROSGRID_IMAGE_TAG:-([^}]+)\}.*|\1|p' "${REPO_ROOT}/docker-compose.prod.yml" | head -n 1)"

	local mismatch=0
	for pair in \
		"fastapi/pyproject.toml:${py_ver}" \
		"vue3/package.json:${vue_ver}" \
		".env.example:${env_ver}" \
		"docker-compose.prod.yml(backend):${compose_be_ver}" \
		"docker-compose.prod.yml(frontend):${compose_fe_ver}"; do
		local label="${pair%%:*}"
		local val="${pair#*:}"
		if [ "${val}" != "${expected}" ]; then
			echo "❌ [Versión] Incoherencia en ${label}: encontrado '${val}', esperado '${expected}'." >&2
			mismatch=1
		fi
	done
	if [ "${mismatch}" -ne 0 ]; then
		exit 1
	fi
	echo "✔ Coherencia de versión ${expected} verificada en pyproject.toml, package.json, .env.example y docker-compose.prod.yml."
}

validate_version_coherence "${VERSION}"
if [ "${CHECK_VERSION_ONLY}" = true ]; then
	exit 0
fi

# shellcheck disable=SC2329
cleanup() {
	docker buildx prune -af --builder=container-builder >/dev/null 2>&1 || true
	docker buildx rm container-builder >/dev/null 2>&1 || true
	docker image rm "sinfallas/rosgrid-backend:${VERSION}-scan" "sinfallas/rosgrid-frontend:${VERSION}-scan" >/dev/null 2>&1 || true
	if [ -n "${TMP_SCAN_DIR}" ] && [ -d "${TMP_SCAN_DIR}" ]; then
		rm -rf "${TMP_SCAN_DIR}" 2>/dev/null || true
	fi
}
trap cleanup EXIT

CURRENT_DATE=$(date -u +'%Y-%m-%dT%H:%M:%SZ')

echo "=============================================================================="
echo "    📦 Publicación Multi-Arquitectura RoSGrid ${VERSION} (amd64, arm64)     "
echo "=============================================================================="

# Validación previa obligatoria antes de publicar en Docker Hub
if [ "$SKIP_VALIDATION" = false ]; then
	echo -e "\n[Paso 0] Ejecutando Pipeline de Validación Local Previo a la Publicación..."
	if ! "${SCRIPT_DIR}/probar-prod-local.sh"; then
		echo -e "\n\e[31m[ERROR CRÍTICO] La validación local de imágenes falló.\e[0m" >&2
		echo -e "\e[31mSe cancela la publicación a Docker Hub para proteger el entorno de producción.\e[0m" >&2
		exit 1
	fi
	echo "✔ Validación local superada al 100%. Procediendo con compilación multi-arquitectura..."
else
	echo -e "\n[AVISO] Se ha omitido la validación local (--skip-validation)."
fi

echo -e "\n[Paso 1] Preparando emuladores multi-arquitectura con binfmt y buildx..."
docker run --privileged --rm "${BINFMT_IMAGE}" --install all
docker buildx rm container-builder 2>/dev/null || true
docker buildx create --name container-builder --driver docker-container --bootstrap --use

# Construir ambas imágenes (BE + FE) antes de hacer push para evitar publicaciones split-brain
echo -e "\n[Paso 2/5] Construyendo Backend y Frontend multi-arquitectura (sin push aún)..."
docker buildx build \
	--platform linux/amd64,linux/arm64 \
	--build-arg BUILD_DATE="$CURRENT_DATE" \
	--builder=container-builder \
	-f fastapi/Dockerfile fastapi

docker buildx build \
	--platform linux/amd64,linux/arm64 \
	--build-arg BUILD_DATE="$CURRENT_DATE" \
	--builder=container-builder \
	-f vue3/Dockerfile vue3

# Cargar artefactos de arquitectura nativa para escaneo obligatorio Trivy image
HOST_ARCH="$(uname -m)"
case "${HOST_ARCH}" in
	x86_64|amd64) DOCKER_HOST_PLATFORM="linux/amd64" ;;
	aarch64|arm64) DOCKER_HOST_PLATFORM="linux/arm64" ;;
	*) DOCKER_HOST_PLATFORM="linux/amd64" ;;
esac

echo -e "\n[Paso 3/5] Escaneando imágenes construidas con Trivy image (HIGH/CRITICAL = 0)..."
docker buildx build \
	--platform "${DOCKER_HOST_PLATFORM}" \
	--build-arg BUILD_DATE="$CURRENT_DATE" \
	--load \
	-t "sinfallas/rosgrid-backend:${VERSION}-scan" \
	--builder=container-builder \
	-f fastapi/Dockerfile fastapi

docker buildx build \
	--platform "${DOCKER_HOST_PLATFORM}" \
	--build-arg BUILD_DATE="$CURRENT_DATE" \
	--load \
	-t "sinfallas/rosgrid-frontend:${VERSION}-scan" \
	--builder=container-builder \
	-f vue3/Dockerfile vue3

TMP_SCAN_DIR="$(mktemp -d "${TMPDIR:-/tmp}/rosgrid_build_trivy.XXXXXX")"
TRIVY_CACHE_HOST_DIR="${QA11X_TRIVY_CACHE_DIR:-${XDG_CACHE_HOME:-${HOME:-/tmp}/.cache}/qa-11x-trivy}"
mkdir -p "${TRIVY_CACHE_HOST_DIR}"
TRIVY_DB_REPOS="public.ecr.aws/aquasecurity/trivy-db:2,ghcr.io/aquasecurity/trivy-db:2,mirror.gcr.io/aquasec/trivy-db:2"

for scan_img in "sinfallas/rosgrid-backend:${VERSION}-scan" "sinfallas/rosgrid-frontend:${VERSION}-scan"; do
	docker save "${scan_img}" -o "${TMP_SCAN_DIR}/image.tar"
	# --ignore-unfixed filtra únicamente CVEs upstream (p. ej. Debian Trixie) sin parche disponible,
	# manteniendo bloqueo estricto (--severity HIGH,CRITICAL --exit-code 1) ante cualquier CVE con parche en OS o dependencias Python/Node.
	docker run --rm --restart=no --security-opt=no-new-privileges:true \
		-u "$(id -u):$(id -g)" -e HOME=/tmp -e TRIVY_CACHE_DIR=/tmp/trivy-cache \
		-v "${REPO_ROOT}:/app:ro" \
		-v "${TMP_SCAN_DIR}:/img-scan:ro" \
		-v "${TRIVY_CACHE_HOST_DIR}:/tmp/trivy-cache" \
		-w /app \
		"${TRIVY_IMAGE}" image --input /img-scan/image.tar --config .trivy.yaml --quiet --scanners vuln --ignore-unfixed --db-repository "${TRIVY_DB_REPOS}" --timeout 10m --severity HIGH,CRITICAL --exit-code 1
	rm -f "${TMP_SCAN_DIR}/image.tar"
done
echo "✔ Trivy image superado con 0 vulnerabilidades HIGH/CRITICAL en Backend y Frontend."

echo -e "\n[Paso 4/5] Publicando sinfallas/rosgrid-backend:${VERSION} y latest..."
docker buildx build \
	--platform linux/amd64,linux/arm64 \
	--build-arg BUILD_DATE="$CURRENT_DATE" \
	--push \
	-t "sinfallas/rosgrid-backend:${VERSION}" \
	-t sinfallas/rosgrid-backend:latest \
	--builder=container-builder \
	-f fastapi/Dockerfile fastapi

echo -e "\n[Paso 5/5] Publicando sinfallas/rosgrid-frontend:${VERSION} y latest..."
docker buildx build \
	--platform linux/amd64,linux/arm64 \
	--build-arg BUILD_DATE="$CURRENT_DATE" \
	--push \
	-t "sinfallas/rosgrid-frontend:${VERSION}" \
	-t sinfallas/rosgrid-frontend:latest \
	--builder=container-builder \
	-f vue3/Dockerfile vue3

docker builder prune -f --filter "until=24h" 2>/dev/null || true

echo "=============================================================================="
echo -e "\e[32m  🎉 Publicación exitosa de RoSGrid ${VERSION} en Docker Hub (amd64, arm64) \e[0m"
echo "=============================================================================="
exit 0
