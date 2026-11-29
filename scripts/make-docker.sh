#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Propósito: Ejecutar objetivos del Makefile dentro de un contenedor Docker efímero (Docker-out-of-Docker)
# sin requerir `make` instalado en el host Ubuntu/macOS, sin `apk add` online y sin residuos root:root.

LC_ALL=C
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd -P)"
CURRENT_PWD="$(pwd -P)"
MAKE_DOCKER_IMAGE="${MAKE_DOCKER_IMAGE:-sinfallas/base-bash-qa@sha256:2d1f579e20ef384e85da839304dbae2d28231fcdc893c21cbe79861b44d675a7}"

if ! command -v docker >/dev/null 2>&1; then
  echo "❌ Error: Docker no está instalado o no se encuentra en el PATH." >&2
  exit 1
fi

DOCKER_HOST_VAL="${DOCKER_HOST:-}"
if [[ "${DOCKER_HOST_VAL}" == unix://* ]]; then
  DOCKER_SOCK="${DOCKER_HOST_VAL#unix://}"
else
  DOCKER_SOCK="/var/run/docker.sock"
fi

if [ ! -S "${DOCKER_SOCK}" ]; then
  echo "❌ Error: No se encontró socket Docker (${DOCKER_SOCK}). Inicia el demonio de Docker antes de continuar." >&2
  exit 1
fi

TARGET_WORKDIR="${REPO_ROOT}"
if [[ "${CURRENT_PWD}" == "${REPO_ROOT}" || "${CURRENT_PWD}" == "${REPO_ROOT}/"* ]]; then
  TARGET_WORKDIR="${CURRENT_PWD}"
fi

HOST_UID="$(id -u)"
HOST_GID="$(id -g)"
if ! SOCK_GID="$(stat -L -c '%g' "${DOCKER_SOCK}" 2>/dev/null)"; then
  if ! SOCK_GID="$(stat -L -f '%g' "${DOCKER_SOCK}" 2>/dev/null)"; then
    SOCK_GID="0"
  fi
fi
if ! [[ "${SOCK_GID}" =~ ^[0-9]+$ ]]; then
  SOCK_GID="0"
fi

if [ "$#" -eq 0 ]; then
  set -- help
fi

TTY_FLAGS=()
if [ -t 0 ] && [ -t 1 ]; then
  TTY_FLAGS=(-it)
fi

PROPAGATED_ENV_ARGS=()
while IFS= read -r env_name; do
  case "${env_name}" in
    ROSGRID_* | QA_* | STRYKER_ARGS | KARATE_TAGS | E2E_* | CI)
      PROPAGATED_ENV_ARGS+=(-e "${env_name}")
      ;;
  esac
done < <(compgen -e)

exec docker run --rm --restart=no --security-opt=no-new-privileges:true "${TTY_FLAGS[@]+"${TTY_FLAGS[@]}"}" \
  -u "${HOST_UID}:${HOST_GID}" \
  --group-add "${SOCK_GID}" \
  -v "${DOCKER_SOCK}:/var/run/docker.sock" \
  -v "${REPO_ROOT}:${REPO_ROOT}" \
  -w "${TARGET_WORKDIR}" \
  -e HOME=/tmp \
  -e HOST_UID="${HOST_UID}" \
  -e HOST_GID="${HOST_GID}" \
  -e SOCK_GID="${SOCK_GID}" \
  -e REPO_ROOT="${REPO_ROOT}" \
  -e WORKDIR="${TARGET_WORKDIR}" \
  -e GIT_CONFIG_COUNT=1 \
  -e GIT_CONFIG_KEY_0=safe.directory \
  -e GIT_CONFIG_VALUE_0="${REPO_ROOT}" \
  "${PROPAGATED_ENV_ARGS[@]+"${PROPAGATED_ENV_ARGS[@]}"}" \
  "${MAKE_DOCKER_IMAGE}" make "$@"
