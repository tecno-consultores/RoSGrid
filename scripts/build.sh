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
cd "${REPO_ROOT}"

VERSION="$(awk -F'"' '/^version =/{print $2; exit}' "${REPO_ROOT}/fastapi/pyproject.toml")"
VERSION="${VERSION:-1.3.0}"
BINFMT_IMAGE="${BINFMT_IMAGE:-tonistiigi/binfmt:qemu-v9.2.2}"
SKIP_VALIDATION=false

# Procesar argumentos
for arg in "$@"; do
	case "$arg" in
		--skip-validation)
			SKIP_VALIDATION=true
			;;
		-h|--help)
			echo "Uso: ./scripts/build.sh [VERSION] [--skip-validation]"
			echo "Ejemplo: ./scripts/build.sh ${VERSION}"
			exit 0
			;;
		*)
			if [[ ! "$arg" =~ ^-- ]]; then
				VERSION="$arg"
			fi
			;;
	esac
done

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

echo -e "\n[Paso 2] Construyendo y publicando sinfallas/rosgrid-backend para amd64 y arm64 (${VERSION} y latest)..."
docker buildx build \
	--platform linux/amd64,linux/arm64 \
	--build-arg BUILD_DATE="$CURRENT_DATE" \
	--push \
	-t "sinfallas/rosgrid-backend:${VERSION}" \
	-t sinfallas/rosgrid-backend:latest \
	--builder=container-builder \
	-f fastapi/Dockerfile fastapi

echo -e "\n[Paso 3] Construyendo y publicando sinfallas/rosgrid-frontend para amd64 y arm64 (${VERSION} y latest)..."
docker buildx build \
	--platform linux/amd64,linux/arm64 \
	--build-arg BUILD_DATE="$CURRENT_DATE" \
	--push \
	-t "sinfallas/rosgrid-frontend:${VERSION}" \
	-t sinfallas/rosgrid-frontend:latest \
	--builder=container-builder \
	-f vue3/Dockerfile vue3

echo -e "\n[Paso 4] Limpieza de constructores y caché temporal..."
docker buildx prune -af --builder=container-builder 2>/dev/null || true
docker buildx rm container-builder 2>/dev/null || true
docker builder prune -f --filter "until=24h" 2>/dev/null || true

echo "=============================================================================="
echo -e "\e[32m  🎉 Publicación exitosa de RoSGrid ${VERSION} en Docker Hub (amd64, arm64) \e[0m"
echo "=============================================================================="
exit 0
