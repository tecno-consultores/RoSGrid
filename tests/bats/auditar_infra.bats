#!/usr/bin/env bats
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

setup() {
  REPO_ROOT="$(cd "${BATS_TEST_DIRNAME}/../.." && pwd -P)"
  FIXTURE_REPO="${BATS_TEST_TMPDIR}/repo"
  mkdir -p "${FIXTURE_REPO}/scripts" "${FIXTURE_REPO}/vue3/nginx"
  cp "${REPO_ROOT}/scripts/auditar-infra.sh" "${FIXTURE_REPO}/scripts/auditar-infra.sh"
  chmod +x "${FIXTURE_REPO}/scripts/auditar-infra.sh"
  printf 'server { listen 8080; }\n' > "${FIXTURE_REPO}/vue3/nginx/default.conf"
  printf '#!/usr/bin/env bash\necho ok\n' > "${FIXTURE_REPO}/scripts/helper.sh"
  cat > "${FIXTURE_REPO}/Makefile" <<'EOF'
up:
	docker compose -f docker-compose.e2e.yml up -d --wait --wait-timeout 60
EOF
  cat > "${FIXTURE_REPO}/docker-compose.e2e.yml" <<'EOF'
services:
  app:
    image: alpine:3.21
    restart: "no"
EOF
  cat > "${FIXTURE_REPO}/docker-compose.prod.local.yml" <<'EOF'
services:
  app:
    image: alpine:3.21
    restart: "${restart:-unless-stopped}"
EOF
}

@test "auditar-infra: --help y opciones inválidas" {
  run "${FIXTURE_REPO}/scripts/auditar-infra.sh" --help
  [ "$status" -eq 0 ]
  [[ "$output" == *"--iac-only"* ]]
  [[ "$output" == *"--print-fingerprint"* ]]

  run "${FIXTURE_REPO}/scripts/auditar-infra.sh" --opcion-desconocida
  [ "$status" -eq 1 ]
}

@test "auditar-infra: invalida huella IAC_FINGERPRINT al modificar vue3/nginx/* y scripts/*.sh" {
  run "${FIXTURE_REPO}/scripts/auditar-infra.sh" --print-fingerprint
  [ "$status" -eq 0 ]
  local fp1="$output"
  [ -n "$fp1" ]

  printf 'server { listen 8080; add_header X-Frame-Options DENY; }\n' > "${FIXTURE_REPO}/vue3/nginx/default.conf"
  run "${FIXTURE_REPO}/scripts/auditar-infra.sh" --print-fingerprint
  [ "$status" -eq 0 ]
  local fp2="$output"
  [ "$fp1" != "$fp2" ]

  printf '#!/usr/bin/env bash\necho changed\n' > "${FIXTURE_REPO}/scripts/helper.sh"
  run "${FIXTURE_REPO}/scripts/auditar-infra.sh" --print-fingerprint
  [ "$status" -eq 0 ]
  local fp3="$output"
  [ "$fp2" != "$fp3" ]
}

@test "auditar-infra: QA-DOCKER-LOOP-01 rechaza restart ilimitado en docker-compose.e2e.yml y docker-compose.prod.local.yml" {
  run "${FIXTURE_REPO}/scripts/auditar-infra.sh" --static-only
  [ "$status" -eq 0 ]

  cat > "${FIXTURE_REPO}/docker-compose.e2e.yml" <<'EOF'
services:
  app:
    image: alpine:3.21
    restart: always
EOF
  run "${FIXTURE_REPO}/scripts/auditar-infra.sh" --static-only
  [ "$status" -eq 1 ]
  [[ "$output" == *"QA-DOCKER-LOOP-01"* ]]

  cat > "${FIXTURE_REPO}/docker-compose.e2e.yml" <<'EOF'
services:
  app:
    image: alpine:3.21
    restart: "no"
EOF
  cat > "${FIXTURE_REPO}/docker-compose.prod.local.yml" <<'EOF'
services:
  app:
    image: alpine:3.21
    restart: unless-stopped
EOF
  run "${FIXTURE_REPO}/scripts/auditar-infra.sh" --static-only
  [ "$status" -eq 1 ]
  [[ "$output" == *"QA-DOCKER-LOOP-01"* ]]
}

@test "auditar-infra: exige --wait-timeout en Makefile y scripts/instalar-rosgrid.sh cuando usan --wait" {
  cat > "${FIXTURE_REPO}/Makefile" <<'EOF'
bad:
	docker compose -f docker-compose.e2e.yml up -d --wait
EOF
  run "${FIXTURE_REPO}/scripts/auditar-infra.sh" --static-only
  [ "$status" -eq 1 ]
  [[ "$output" == *"--wait-timeout"* ]]

  cat > "${FIXTURE_REPO}/Makefile" <<'EOF'
good:
	docker compose -f docker-compose.e2e.yml up -d --wait --wait-timeout 60
EOF
  cat > "${FIXTURE_REPO}/scripts/instalar-rosgrid.sh" <<'EOF'
#!/usr/bin/env bash
docker compose -f docker-compose.prod.yml up -d --wait
EOF
  run "${FIXTURE_REPO}/scripts/auditar-infra.sh" --static-only
  [ "$status" -eq 1 ]
  [[ "$output" == *"instalar-rosgrid.sh"* ]]
}

@test "vue3/Dockerfile: elimina /tmp/nginx.pid tras nginx -t en build para ejecución non-root (UID 101)" {
  grep -qE 'rm -rf .*/tmp/nginx\.pid' "${REPO_ROOT}/vue3/Dockerfile"
}

@test "Makefile qa-e2e-real: instala node_modules con sinfallas/base-node-ionic:26 sin invocar pnpm dentro de Playwright" {
  local target_block
  target_block="$(awk '/^qa-e2e-real:/,/^qa-bats:/' "${REPO_ROOT}/Makefile")"
  [[ "${target_block}" == *"sinfallas/base-node-ionic:26"* ]]
  [[ "${target_block}" == *"pnpm install --frozen-lockfile"* ]]
  [[ "${target_block}" == *"--shm-size=1g"* ]]
  ! grep -qE 'mcr\.microsoft\.com/playwright:[^ ]+ bash -c "[^"]*pnpm ' <<< "${target_block}"
}
