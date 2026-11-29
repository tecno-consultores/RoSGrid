#!/usr/bin/env bats
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

setup() {
  REPO_ROOT="$(cd "${BATS_TEST_DIRNAME}/../.." && pwd -P)"
  FIXTURE_DIR="${BATS_TEST_TMPDIR}/repo"
  mkdir -p "${FIXTURE_DIR}"
}

@test "verificar-secretos: detecta DSN postgresql:// con credenciales reales" {
  printf 'DATABASE_URL = "%s://%s:%s@10.20.30.40:5432/rosgrid"\n' \
    'postgresql+asyncpg' 'rosgrid_prod' 'SuperSecretDbPass99' > "${FIXTURE_DIR}/config.py"

  run bash -c 'cd "$1" && QA11X_INSIDE_DOCKER=1 "$2/scripts/verificar-secretos.sh" --all' _ "${FIXTURE_DIR}" "${REPO_ROOT}"
  [ "$status" -eq 1 ]
  [[ "$output" == *"config.py"* ]]
}

@test "verificar-secretos: detecta DSN redis:// con contraseña real" {
  printf 'REDIS_URL = "%s://:%s@10.20.30.41:6379/0"\n' \
    'redis' 'MySecretRedisPass99' > "${FIXTURE_DIR}/cache.py"

  run bash -c 'cd "$1" && QA11X_INSIDE_DOCKER=1 "$2/scripts/verificar-secretos.sh" --all' _ "${FIXTURE_DIR}" "${REPO_ROOT}"
  [ "$status" -eq 1 ]
  [[ "$output" == *"cache.py"* ]]
}

@test "verificar-secretos: detecta token de Telegram aunque contenga la palabra Fake" {
  printf 'TELEGRAM_TOKEN = "%s:%s%s"\n' \
    '123456789' 'AAHFakeTelegram' 'Token123456789012345' > "${FIXTURE_DIR}/notifier.py"

  run bash -c 'cd "$1" && QA11X_INSIDE_DOCKER=1 "$2/scripts/verificar-secretos.sh" --all' _ "${FIXTURE_DIR}" "${REPO_ROOT}"
  [ "$status" -eq 1 ]
  [[ "$output" == *"notifier.py"* ]]
}

@test "verificar-secretos: detecta claves AWS y Stripe en código" {
  printf 'AWS_ACCESS_KEY_ID = "%s%s"\nSTRIPE_KEY = "%s%s"\n' \
    'AKIA' 'IOSFODNN7REALKEY1' \
    'sk_live_' '51RealStripeSecretKey12345678' > "${FIXTURE_DIR}/billing.py"

  run bash -c 'cd "$1" && QA11X_INSIDE_DOCKER=1 "$2/scripts/verificar-secretos.sh" --all' _ "${FIXTURE_DIR}" "${REPO_ROOT}"
  [ "$status" -eq 1 ]
  [[ "$output" == *"billing.py"* ]]
}

@test "verificar-secretos: no ignora secretos reales que contienen fake o mock" {
  printf 'API_SECRET = "%s%s"\nDB_DSN = "%s://%s:%s@10.0.0.5:5432/rosgrid"\n' \
    'fake-secret-' 'value-123456' \
    'postgresql' 'admin' 'mock_prod_pw_99' > "${FIXTURE_DIR}/app.py"

  run bash -c 'cd "$1" && QA11X_INSIDE_DOCKER=1 "$2/scripts/verificar-secretos.sh" --all' _ "${FIXTURE_DIR}" "${REPO_ROOT}"
  [ "$status" -eq 1 ]
  [[ "$output" == *"app.py"* ]]
}

@test "verificar-secretos: permite placeholders oficiales y marca secret-scan-ignore" {
  cat > "${FIXTURE_DIR}/.env.example" <<'EOF'
POSTGRES_PASSWORD=cambiar_en_entorno_local
ROSGRID_DATABASE_URL=postgresql+asyncpg://rosgrid_user:${POSTGRES_PASSWORD}@rosgrid_db:5432/rosgrid
EOF
  cat > "${FIXTURE_DIR}/docs.md" <<'EOF'
API_KEY="example_key_for_documentation_only" # secret-scan-ignore
EOF

  run bash -c 'cd "$1" && QA11X_INSIDE_DOCKER=1 "$2/scripts/verificar-secretos.sh" --all' _ "${FIXTURE_DIR}" "${REPO_ROOT}"
  [ "$status" -eq 0 ]
}

@test "verificar-secretos: --all y modo sin args en git analizan todo el árbol y no solo 1 archivo dirty" {
  git -C "${FIXTURE_DIR}" init -q
  git -C "${FIXTURE_DIR}" config user.email "qa@example.com"
  git -C "${FIXTURE_DIR}" config user.name "QA Bot"

  mkdir -p "${FIXTURE_DIR}/sub/nested"
  printf 'STRIPE_KEY = "%s%s"\n' 'sk_live_' '51RealCommittedSecret99999999' > "${FIXTURE_DIR}/leaked.py"
  printf 'CLEAN = "ok"\n' > "${FIXTURE_DIR}/sub/nested/clean.py"
  git -C "${FIXTURE_DIR}" add leaked.py sub/nested/clean.py
  git -C "${FIXTURE_DIR}" commit -q -m "init"

  # Dejar un único archivo limpio en estado dirty
  printf 'CLEAN = "dirty_clean"\n' > "${FIXTURE_DIR}/sub/nested/clean.py"

  # Invocado desde subdirectorio anidado: resuelve raíz Git y detecta leaked.py
  run bash -c 'cd "$1/sub/nested" && QA11X_INSIDE_DOCKER=1 "$2/scripts/verificar-secretos.sh" --all' _ "${FIXTURE_DIR}" "${REPO_ROOT}"
  [ "$status" -eq 1 ]
  [[ "$output" == *"leaked.py"* ]]

  run bash -c 'cd "$1/sub/nested" && QA11X_INSIDE_DOCKER=1 "$2/scripts/verificar-secretos.sh"' _ "${FIXTURE_DIR}" "${REPO_ROOT}"
  [ "$status" -eq 1 ]
  [[ "$output" == *"leaked.py"* ]]
}
