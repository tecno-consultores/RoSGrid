#!/usr/bin/env bats
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

setup() {
  REPO_ROOT="$(cd "${BATS_TEST_DIRNAME}/../.." && pwd -P)"
  FIXTURE_REPO="${BATS_TEST_TMPDIR}/repo"
  MOCK_BIN="${BATS_TEST_TMPDIR}/bin"
  DOCKER_LOG="${BATS_TEST_TMPDIR}/docker.log"
  mkdir -p "${FIXTURE_REPO}/scripts/e2e" "${FIXTURE_REPO}/.agents/scripts" \
    "${FIXTURE_REPO}/fastapi/.pytest_cache" "${FIXTURE_REPO}/fastapi/src/__pycache__" \
    "${FIXTURE_REPO}/vue3/.vite" "${FIXTURE_REPO}/vue3/dist" \
    "${FIXTURE_REPO}/.ruff_cache" "${MOCK_BIN}"
  cp "${REPO_ROOT}/scripts/limpieza.sh" "${FIXTURE_REPO}/scripts/limpieza.sh"
  chmod +x "${FIXTURE_REPO}/scripts/limpieza.sh"
  touch "${FIXTURE_REPO}/karate.jar" \
    "${FIXTURE_REPO}/fastapi/.pytest_cache/data" \
    "${FIXTURE_REPO}/fastapi/src/__pycache__/mod.pyc" \
    "${FIXTURE_REPO}/vue3/.vite/deps" \
    "${FIXTURE_REPO}/vue3/dist/bundle.js" \
    "${FIXTURE_REPO}/.ruff_cache/cache"

  cat > "${MOCK_BIN}/docker" <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$*" >> "${DOCKER_LOG}"
exit 0
EOF
  chmod +x "${MOCK_BIN}/docker"
}

@test "limpieza: --help y opción desconocida" {
  run "${FIXTURE_REPO}/scripts/limpieza.sh" --help
  [ "$status" -eq 0 ]
  [[ "$output" == *"--deep"* ]]

  run "${FIXTURE_REPO}/scripts/limpieza.sh" --bad-flag
  [ "$status" -eq 1 ]
}

@test "limpieza: modo normal limpia residuos sin invocar alpine ni builder prune y cubre --profile api-e2e y proyectos fastapi/vue3" {
  run env PATH="${MOCK_BIN}:${PATH}" "${FIXTURE_REPO}/scripts/limpieza.sh" --quiet
  [ "$status" -eq 0 ]

  [ ! -e "${FIXTURE_REPO}/.ruff_cache" ]
  [ ! -e "${FIXTURE_REPO}/karate.jar" ]
  [ ! -e "${FIXTURE_REPO}/fastapi/.pytest_cache" ]
  [ ! -e "${FIXTURE_REPO}/fastapi/src/__pycache__" ]
  [ ! -e "${FIXTURE_REPO}/vue3/.vite" ]
  # vue3/dist solo se elimina en --deep/--all
  [ -e "${FIXTURE_REPO}/vue3/dist" ]

  grep -qF "compose -f docker-compose.e2e.yml --profile api-e2e down --remove-orphans" "${DOCKER_LOG}"
  grep -qF "project=rosgrid" "${DOCKER_LOG}"
  grep -qF "project=fastapi" "${DOCKER_LOG}"
  grep -qF "project=vue3" "${DOCKER_LOG}"
  ! grep -qF "alpine:3.21" "${DOCKER_LOG}"
  ! grep -qF "builder prune" "${DOCKER_LOG}"
}

@test "limpieza: modo --all elimina vue3/dist, añade -v y ejecuta builder prune" {
  run env PATH="${MOCK_BIN}:${PATH}" "${FIXTURE_REPO}/scripts/limpieza.sh" --quiet --all
  [ "$status" -eq 0 ]
  [ ! -e "${FIXTURE_REPO}/vue3/dist" ]

  grep -qF "compose -f docker-compose.e2e.yml --profile api-e2e down --remove-orphans -v" "${DOCKER_LOG}"
  grep -qF "builder prune" "${DOCKER_LOG}"
}
