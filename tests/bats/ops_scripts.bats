#!/usr/bin/env bats
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

setup() {
  REPO_ROOT="$(cd "${BATS_TEST_DIRNAME}/../.." && pwd -P)"
}

@test "build.sh: --check-version-only valida coherencia en repo actual y detecta desfase en fixture" {
  run "${REPO_ROOT}/scripts/build.sh" --check-version-only
  [ "$status" -eq 0 ]

  local fx="${BATS_TEST_TMPDIR}/repo"
  mkdir -p "${fx}/scripts" "${fx}/fastapi" "${fx}/vue3"
  cp "${REPO_ROOT}/scripts/build.sh" "${fx}/scripts/build.sh"
  chmod +x "${fx}/scripts/build.sh"
  cp "${REPO_ROOT}/fastapi/pyproject.toml" "${fx}/fastapi/pyproject.toml"
  cp "${REPO_ROOT}/.env.example" "${fx}/.env.example"
  cp "${REPO_ROOT}/docker-compose.prod.yml" "${fx}/docker-compose.prod.yml"
  sed 's/"version": "1.5.0"/"version": "1.4.1"/' "${REPO_ROOT}/vue3/package.json" > "${fx}/vue3/package.json"

  run "${fx}/scripts/build.sh" --check-version-only
  [ "$status" -eq 1 ]
  [[ "$output" == *"Incoherencia"* ]]
}

@test "audit-edge.sh: rechaza token en argv y max-age positivo en HTML; aprueba headers válidos" {
  run env QA11X_INSIDE_DOCKER=1 "${REPO_ROOT}/scripts/audit-edge.sh" --api-token=secret https://app.example.com
  [ "$status" -eq 1 ]

  local fake_curl="${BATS_TEST_TMPDIR}/fake-curl"
  cat > "${fake_curl}" <<'EOF'
#!/usr/bin/env bash
hdr_file=""
out_file=""
url=""
while [ $# -gt 0 ]; do
  case "$1" in
    -D) hdr_file="$2"; shift 2 ;;
    -o) out_file="$2"; shift 2 ;;
    http://*|https://*) url="$1"; shift ;;
    *) shift ;;
  esac
done
if [[ "$url" == *"/assets/__audit_missing_probe__.js" ]]; then
  printf 'HTTP/1.1 404 Not Found\r\n' > "$hdr_file"
elif [[ "$url" == *"/assets/app.js" ]]; then
  printf 'HTTP/1.1 200 OK\r\nContent-Type: application/javascript\r\n' > "$hdr_file"
else
  printf 'HTTP/1.1 200 OK\r\nCache-Control: %s\r\nX-Content-Type-Options: nosniff\r\nX-Frame-Options: DENY\r\n' "${MOCK_CC:-no-cache}" > "$hdr_file"
  [ -n "$out_file" ] && [ "$out_file" != "/dev/null" ] && printf '<script type="module" src="/assets/app.js"></script>\n' > "$out_file"
fi
EOF
  chmod +x "${fake_curl}"

  run env QA11X_INSIDE_DOCKER=1 CURL_BIN="${fake_curl}" MOCK_CC="max-age=3600" \
    "${REPO_ROOT}/scripts/audit-edge.sh" http://app.example.com
  [ "$status" -eq 1 ]

  run env QA11X_INSIDE_DOCKER=1 CURL_BIN="${fake_curl}" MOCK_CC="no-cache, no-store" \
    "${REPO_ROOT}/scripts/audit-edge.sh" http://app.example.com
  [ "$status" -eq 0 ]
}

@test "generar-sbom-cyclonedx.sh: respeta .trivy.yaml sin sobreescribir --skip-dirs" {
  local fx="${BATS_TEST_TMPDIR}/repo"
  local mock_bin="${BATS_TEST_TMPDIR}/bin"
  local dlog="${BATS_TEST_TMPDIR}/docker.log"
  mkdir -p "${fx}/scripts" "${fx}/fastapi" "${mock_bin}"
  cp "${REPO_ROOT}/scripts/generar-sbom-cyclonedx.sh" "${fx}/scripts/generar-sbom-cyclonedx.sh"
  chmod +x "${fx}/scripts/generar-sbom-cyclonedx.sh"
  cp "${REPO_ROOT}/fastapi/pyproject.toml" "${fx}/fastapi/pyproject.toml"

  cat > "${mock_bin}/docker" <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$*" >> "${dlog}"
if [[ "\$*" == *"python3"* ]]; then
  echo "10 5"
fi
exit 0
EOF
  chmod +x "${mock_bin}/docker"

  run env PATH="${mock_bin}:${PATH}" "${fx}/scripts/generar-sbom-cyclonedx.sh"
  [ "$status" -eq 0 ]
  grep -qF -- "--config /workspace/.trivy.yaml" "${dlog}"
  ! grep -qF -- "--skip-dirs" "${dlog}"
}

@test "make-docker.sh: propaga env vars ROSGRID_*/QA_* sin apk add online y con SOCK_GID numérico" {
  if ! command -v python3 >/dev/null 2>&1; then
    skip "python3 no disponible para crear socket unix de prueba"
  fi
  local sock_path="${BATS_TEST_TMPDIR}/docker.sock"
  python3 -c "import socket; s=socket.socket(socket.AF_UNIX); s.bind('${sock_path}')"
  local mock_bin="${BATS_TEST_TMPDIR}/bin"
  local dlog="${BATS_TEST_TMPDIR}/docker.log"
  mkdir -p "${mock_bin}"
  cat > "${mock_bin}/docker" <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$*" >> "${dlog}"
exit 0
EOF
  chmod +x "${mock_bin}/docker"

  run env PATH="${mock_bin}:${PATH}" DOCKER_HOST="unix://${sock_path}" \
    ROSGRID_TEST_PROP="val1" QA_TEST_PROP="val2" \
    "${REPO_ROOT}/scripts/make-docker.sh" help
  [ "$status" -eq 0 ]
  grep -qE -- "--group-add [0-9]+" "${dlog}"
  grep -qF -- "-e ROSGRID_TEST_PROP" "${dlog}"
  grep -qF -- "-e QA_TEST_PROP" "${dlog}"
  ! grep -qF "apk add" "${dlog}"
}

@test "scripts operativos y CALM: usan etiquetas sinfallas/*:latest sin digests sha256 caducables" {
  grep -qF 'sinfallas/base-node-ionic:latest' "${REPO_ROOT}/.agents/scripts/validate_calm_architecture.sh"
  grep -qF 'sinfallas/remote-graphify:latest' "${REPO_ROOT}/scripts/actualizar-grafos-graphify.sh"
  grep -qF 'sinfallas/base-python-uv:latest' "${REPO_ROOT}/scripts/auditar-pagespeed.sh"
  grep -qF 'sinfallas/base-bash-qa:latest' "${REPO_ROOT}/scripts/verificar-secretos.sh"
  grep -qF 'sinfallas/base-bash-qa:latest' "${REPO_ROOT}/scripts/audit-edge.sh"
  grep -qF 'sinfallas/base-bash-qa:latest' "${REPO_ROOT}/scripts/make-docker.sh"

  ! grep -qE 'sinfallas/[^"[:space:]]+@sha256:' \
    "${REPO_ROOT}/.agents/scripts/validate_calm_architecture.sh" \
    "${REPO_ROOT}/scripts/actualizar-grafos-graphify.sh" \
    "${REPO_ROOT}/scripts/auditar-pagespeed.sh" \
    "${REPO_ROOT}/scripts/verificar-secretos.sh" \
    "${REPO_ROOT}/scripts/audit-edge.sh" \
    "${REPO_ROOT}/scripts/make-docker.sh"
}
