#!/usr/bin/env bats
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

setup() {
  REPO_ROOT="$(cd "${BATS_TEST_DIRNAME}/../.." && pwd -P)"
}

@test "instalar-rosgrid: read_env_var preserva JSON complejo de ROSGRID_TRUSTED_PROXIES sin corromperlo" {
  run bash -c '
    set -euo pipefail
    ROSGRID_INSTALLER_LIB_ONLY=1 source "$1/scripts/instalar-rosgrid.sh"
    read_env_var "ROSGRID_TRUSTED_PROXIES" "" "$1/.env.example"
  ' _ "${REPO_ROOT}"

  [ "$status" -eq 0 ]
  [ "$output" = '["127.0.0.1/32","::1/128","10.0.0.0/8","172.16.0.0/12","192.168.0.0/16","fc00::/7"]' ]
}

@test "instalar-rosgrid: read_env_var preserva URLs con ampersand (&) sin bifurcación de subshell" {
  run bash -c '
    set -euo pipefail
    ROSGRID_INSTALLER_LIB_ONLY=1 source "$1/scripts/instalar-rosgrid.sh"
    read_env_var "ROSGRID_CVE_NVD_SEARCH_SOURCE" "" "$1/.env.example"
  ' _ "${REPO_ROOT}"

  [ "$status" -eq 0 ]
  [ "$output" = 'https://nvd.nist.gov/vuln/search?keyword=mikrotik&resultType=records' ]
}

@test "instalar-rosgrid: read_env_var no ejecuta inyección de comandos ni evalúa CRLF/comentarios" {
  local env_fixture="${BATS_TEST_TMPDIR}/test.env"
  local marker="${BATS_TEST_TMPDIR}/pwned"
  printf '# Comentario inicial\r\nexport ROSGRID_WEB_PORT="9090"\r\nPAYLOAD=$(touch %s)\r\nJSON_CFG='\''{"a":1,"b":"x&y"}'\''\r\n' "${marker}" > "${env_fixture}"

  run bash -c '
    set -euo pipefail
    ROSGRID_INSTALLER_LIB_ONLY=1 source "$1/scripts/instalar-rosgrid.sh"
    p="$(read_env_var "ROSGRID_WEB_PORT" "8085" "$2")"
    j="$(read_env_var "JSON_CFG" "" "$2")"
    m="$(read_env_var "MISSING_KEY" "fallback" "$2")"
    v="$(read_env_var "PAYLOAD" "" "$2")"
    printf "%s|%s|%s|%s" "$p" "$j" "$m" "$v"
  ' _ "${REPO_ROOT}" "${env_fixture}"

  [ "$status" -eq 0 ]
  [ ! -e "${marker}" ]
  [ "$output" = "9090|{\"a\":1,\"b\":\"x&y\"}|fallback|\$(touch ${marker})" ]
}

@test "instalar-rosgrid: falla con código 1 cuando falta docker en PATH" {
  local fake_bin="${BATS_TEST_TMPDIR}/bin"
  mkdir -p "${fake_bin}"
  cat > "${fake_bin}/groups" <<'EOF'
#!/usr/bin/env bash
echo "users docker"
EOF
  chmod +x "${fake_bin}/groups"
  ln -s "$(command -v grep)" "${fake_bin}/grep"
  ln -s "$(command -v dirname)" "${fake_bin}/dirname"
  ln -s "$(command -v basename)" "${fake_bin}/basename"
  ln -s "$(command -v bash)" "${fake_bin}/bash"

  run env PATH="${fake_bin}" bash "${REPO_ROOT}/scripts/instalar-rosgrid.sh"
  [ "$status" -eq 1 ]
  [[ "$output" == *"docker"* ]]
}
