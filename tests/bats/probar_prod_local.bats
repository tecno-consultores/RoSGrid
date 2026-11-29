#!/usr/bin/env bats
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

setup() {
  REPO_ROOT="$(cd "${BATS_TEST_DIRNAME}/../.." && pwd -P)"
  FIXTURE_REPO="${BATS_TEST_TMPDIR}/repo"
  MOCK_BIN="${BATS_TEST_TMPDIR}/bin"
  DOCKER_LOG="${BATS_TEST_TMPDIR}/docker.log"
  mkdir -p "${FIXTURE_REPO}/scripts" "${MOCK_BIN}"
  cp "${REPO_ROOT}/scripts/probar-prod-local.sh" "${FIXTURE_REPO}/scripts/probar-prod-local.sh"
  chmod +x "${FIXTURE_REPO}/scripts/probar-prod-local.sh"
  touch "${FIXTURE_REPO}/docker-compose.prod.local.yml"
}

create_mock_docker_and_curl() {
  local db_port_output="${1:-}"
  local syslog_port_output="${2:-0.0.0.0:5515->5515/udp}"
  cat > "${MOCK_BIN}/docker" <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$*" >> "${DOCKER_LOG}"
printf 'PG=%s REDIS=%s\n' "\${POSTGRES_PASSWORD:-}" "\${REDIS_PASSWORD:-}" >> "${BATS_TEST_TMPDIR}/env.log"
case "\$1" in
  inspect)
    echo '"healthy"'
    ;;
  port)
    if [ "\$2" = "rosgrid_worker_local" ]; then
      printf '%s\n' "${syslog_port_output}"
    elif [ "\$2" = "rosgrid_db_local" ]; then
      printf '%s\n' "${db_port_output}"
    fi
    ;;
  exec)
    echo "PASS"
    ;;
esac
exit 0
EOF
  cat > "${MOCK_BIN}/curl" <<'EOF'
#!/usr/bin/env bash
args="$*"
if [[ "$args" == *"/metrics"* ]] && [[ "$args" != *"Authorization:"* ]]; then
  printf '401'
  exit 0
fi
if [[ "$args" == *"/metrics"* ]]; then
  echo "http_request_total 1"
  exit 0
fi
if [[ "$args" == *"/docs"* ]] || [[ "$args" == *"/openapi.json"* ]]; then
  printf '404'
  exit 0
fi
if [[ "$args" == *"/api/v1/auth/me"* ]]; then
  printf '401'
  exit 0
fi
if [[ "$args" == *"/api/v1/auth/bootstrap-status"* ]]; then
  echo '{"is_bootstrapped":false}'
  exit 0
fi
if [[ "$args" == *"-sI"* ]]; then
  printf 'HTTP/1.1 200 OK\r\nX-Frame-Options: DENY\r\nX-Content-Type-Options: nosniff\r\n'
  exit 0
fi
echo "RoSGrid ok"
EOF
  chmod +x "${MOCK_BIN}/docker" "${MOCK_BIN}/curl"
}

@test "probar-prod-local: --help y validación de argumentos" {
  run "${FIXTURE_REPO}/scripts/probar-prod-local.sh" --help
  [ "$status" -eq 0 ]
  [[ "$output" == *"--syslog-port"* ]]
  [[ "$output" == *"--skip-build"* ]]

  run "${FIXTURE_REPO}/scripts/probar-prod-local.sh" --invalida
  [ "$status" -eq 1 ]

  run "${FIXTURE_REPO}/scripts/probar-prod-local.sh" --port
  [ "$status" -eq 1 ]

  run "${FIXTURE_REPO}/scripts/probar-prod-local.sh" --syslog-port
  [ "$status" -eq 1 ]
}

@test "probar-prod-local: --down ejecuta docker compose down -v" {
  create_mock_docker_and_curl
  run env PATH="${MOCK_BIN}:${PATH}" "${FIXTURE_REPO}/scripts/probar-prod-local.sh" --down
  [ "$status" -eq 0 ]
  grep -qF "compose -f docker-compose.prod.local.yml down -v" "${DOCKER_LOG}"
}

@test "probar-prod-local: parametriza ROSGRID_SYSLOG_PORT=5515, aleatoriza claves y verifica aislamiento con docker port" {
  create_mock_docker_and_curl "" "0.0.0.0:5515->5515/udp"
  run env -u POSTGRES_PASSWORD -u REDIS_PASSWORD PATH="${MOCK_BIN}:${PATH}" ROSGRID_SYSLOG_PORT=5515 \
    "${FIXTURE_REPO}/scripts/probar-prod-local.sh" --skip-build --wizard --port 8099

  [ "$status" -eq 0 ]
  [[ "$output" == *"5515/udp"* ]]
  [[ "$output" == *"http://localhost:8099"* ]]
  grep -qF "port rosgrid_worker_local 5515/udp" "${DOCKER_LOG}"
  grep -qF "port rosgrid_db_local" "${DOCKER_LOG}"
  grep -qF "port rosgrid_redis_local" "${DOCKER_LOG}"
  grep -qE "^PG=[0-9a-f]{48} REDIS=[0-9a-f]{48}$" "${BATS_TEST_TMPDIR}/env.log"
  ! grep -qF "cambiar_en_entorno_local" "${BATS_TEST_TMPDIR}/env.log"
}

@test "probar-prod-local: falla si docker port detecta puerto de PostgreSQL expuesto al host" {
  create_mock_docker_and_curl "127.0.0.1:5432->5432/tcp" "0.0.0.0:5514->5514/udp"
  run env PATH="${MOCK_BIN}:${PATH}" "${FIXTURE_REPO}/scripts/probar-prod-local.sh" --skip-build --wizard

  [ "$status" -eq 1 ]
  [[ "$output" == *"Brecha de seguridad"* ]]
}
