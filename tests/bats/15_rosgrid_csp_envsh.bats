#!/usr/bin/env bats
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# Pruebas BATS para vue3/nginx/15-rosgrid-csp.envsh (REQ-011 / REQ-013)

setup() {
  REPO_ROOT="$(cd "${BATS_TEST_DIRNAME}/../.." && pwd -P)"
  ENVSH="${REPO_ROOT}/vue3/nginx/15-rosgrid-csp.envsh"
}

@test "15-rosgrid-csp.envsh: sin VITE_API_BASE_URL ni ROSGRID_UPSTREAM_PROXY_CIDRS usa modo borde directo" {
  run sh -c "unset VITE_API_BASE_URL ROSGRID_UPSTREAM_PROXY_CIDRS; . '${ENVSH}'; printf 'CSP=%s\nPROXIES=%s\nFILTER=%s\n' \"\$ROSGRID_CSP_CONNECT_SRC\" \"\$ROSGRID_NGINX_TRUSTED_PROXIES_BLOCK\" \"\$NGINX_ENVSUBST_FILTER\""
  [ "$status" -eq 0 ]
  [[ "$output" == *"CSP='self' ws: wss:"* ]]
  [[ "$output" == *"PROXIES="* ]]
  # Verificar que PROXIES esté vacío en modo borde directo (REQ-011)
  local proxies_val
  proxies_val="$(printf '%s\n' "$output" | sed -n 's/^PROXIES=//p')"
  [ -z "$proxies_val" ]
  [[ "$output" == *"FILTER=^ROSGRID_(CSP_CONNECT_SRC|NGINX_TRUSTED_PROXIES_BLOCK)\$"* ]]
}

@test "15-rosgrid-csp.envsh: VITE_API_BASE_URL https válido agrega origen HTTP y WSS a CSP" {
  run sh -c "VITE_API_BASE_URL='  https://noc.isp-demo.net:8443/api/v1?x=1  ' . '${ENVSH}'; printf '%s' \"\$ROSGRID_CSP_CONNECT_SRC\""
  [ "$status" -eq 0 ]
  [ "$output" = "'self' ws: wss: https://noc.isp-demo.net:8443 wss://noc.isp-demo.net:8443" ]
}

@test "15-rosgrid-csp.envsh: VITE_API_BASE_URL IPv6 válido agrega origen HTTP y WS" {
  run sh -c "VITE_API_BASE_URL='http://[2001:db8::1]:8085/api' . '${ENVSH}'; printf '%s' \"\$ROSGRID_CSP_CONNECT_SRC\""
  [ "$status" -eq 0 ]
  [ "$output" = "'self' ws: wss: http://[2001:db8::1]:8085 ws://[2001:db8::1]:8085" ]
}

@test "15-rosgrid-csp.envsh: rechaza inyección de directivas CSP en VITE_API_BASE_URL" {
  run sh -c "VITE_API_BASE_URL=\"https://evil.test; script-src 'unsafe-inline'\" . '${ENVSH}'; printf '%s' \"\$ROSGRID_CSP_CONNECT_SRC\""
  [ "$status" -eq 0 ]
  [ "$output" = "'self' ws: wss:" ]
}

@test "15-rosgrid-csp.envsh: ROSGRID_UPSTREAM_PROXY_CIDRS válido genera bloque geo IPv4/IPv6 e ignora entradas inyectadas" {
  run sh -c "ROSGRID_UPSTREAM_PROXY_CIDRS='10.20.0.5/32, bad;return 200;, 2001:db8::1/128, invalid' . '${ENVSH}'; printf '%s' \"\$ROSGRID_NGINX_TRUSTED_PROXIES_BLOCK\""
  [ "$status" -eq 0 ]
  [[ "$output" == *"10.20.0.5/32 1;"* ]]
  [[ "$output" == *"2001:db8::1/128 1;"* ]]
  [[ "$output" != *"return 200"* ]]
  [[ "$output" != *"invalid"* ]]
}
