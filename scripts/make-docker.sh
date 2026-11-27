#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Propósito: Ejecutar objetivos del Makefile dentro de un contenedor Docker efímero (Docker-out-of-Docker)
# sin requerir el paquete `make` instalado en el host Ubuntu/macOS ni generar residuos root:root.

LC_ALL=C
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd -P)"
CURRENT_PWD="$(pwd -P)"
MAKE_DOCKER_IMAGE="${MAKE_DOCKER_IMAGE:-alpine:3.21}"

if ! command -v docker >/dev/null 2>&1; then
  echo "❌ Error: Docker no está instalado o no se encuentra en el PATH." >&2
  exit 1
fi

if [ ! -S /var/run/docker.sock ]; then
  echo "❌ Error: No se encontró /var/run/docker.sock. Inicia el demonio de Docker antes de continuar." >&2
  exit 1
fi

TARGET_WORKDIR="${REPO_ROOT}"
if [[ "${CURRENT_PWD}" == "${REPO_ROOT}" || "${CURRENT_PWD}" == "${REPO_ROOT}/"* ]]; then
  TARGET_WORKDIR="${CURRENT_PWD}"
fi

HOST_UID="$(id -u)"
HOST_GID="$(id -g)"
SOCK_GID="$(stat -c '%g' /var/run/docker.sock 2>/dev/null || stat -f '%g' /var/run/docker.sock)"

if [ "$#" -eq 0 ]; then
  set -- help
fi

TTY_FLAGS=()
if [ -t 0 ] && [ -t 1 ]; then
  TTY_FLAGS=(-it)
fi

exec docker run --rm --restart=no --security-opt=no-new-privileges:true "${TTY_FLAGS[@]}" \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v "${REPO_ROOT}:${REPO_ROOT}" \
  -w "${TARGET_WORKDIR}" \
  -e HOST_UID="${HOST_UID}" \
  -e HOST_GID="${HOST_GID}" \
  -e SOCK_GID="${SOCK_GID}" \
  -e REPO_ROOT="${REPO_ROOT}" \
  -e WORKDIR="${TARGET_WORKDIR}" \
  "${MAKE_DOCKER_IMAGE}" sh -c '
    set -eu
    apk add --no-cache -q make bash docker-cli docker-cli-compose docker-cli-buildx git python3 su-exec
    grep -q ":${HOST_GID}:" /etc/group || addgroup -g "${HOST_GID}" hostgrp
    GRP_NAME="$(awk -F: -v g="${HOST_GID}" "\$3==g{print \$1; exit}" /etc/group)"
    grep -q "^[^:]*:[^:]*:${HOST_UID}:" /etc/passwd || adduser -D -u "${HOST_UID}" -G "${GRP_NAME}" hostusr
    USR_NAME="$(awk -F: -v u="${HOST_UID}" "\$3==u{print \$1; exit}" /etc/passwd)"
    grep -q ":${SOCK_GID}:" /etc/group || addgroup -g "${SOCK_GID}" dockersock
    SOCK_GRP="$(awk -F: -v g="${SOCK_GID}" "\$3==g{print \$1; exit}" /etc/group)"
    addgroup "${USR_NAME}" "${SOCK_GRP}" 2>/dev/null || true
    git config --system --add safe.directory "${REPO_ROOT}"
    exec su-exec "${USR_NAME}" make "$@"
  ' -- "$@"
