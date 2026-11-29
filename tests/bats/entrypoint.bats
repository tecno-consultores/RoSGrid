#!/usr/bin/env bats
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

setup() {
  REPO_ROOT="$(cd "${BATS_TEST_DIRNAME}/../.." && pwd -P)"
  WORK_DIR="${BATS_TEST_TMPDIR}/work"
  MOCK_BIN="${BATS_TEST_TMPDIR}/bin"
  MOCK_PY="${BATS_TEST_TMPDIR}/py"
  mkdir -p "${WORK_DIR}" "${MOCK_BIN}" "${MOCK_PY}"

  cat > "${MOCK_PY}/psycopg.py" <<EOF
import os
class OperationalError(Exception):
    pass
class _Cursor:
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def execute(self, *args, **kwargs):
        pass
class _Conn:
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def cursor(self):
        return _Cursor()
def connect(dsn, autocommit=False):
    out = os.environ.get("TEST_DSN_OUT")
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(dsn)
    return _Conn()
EOF

  cat > "${MOCK_BIN}/alembic" <<EOF
#!/usr/bin/env bash
printf 'alembic %s\n' "\$*" >> "${BATS_TEST_TMPDIR}/calls.log"
exit 0
EOF
  cat > "${MOCK_BIN}/uvicorn" <<EOF
#!/usr/bin/env bash
printf 'uvicorn %s\n' "\$*" >> "${BATS_TEST_TMPDIR}/calls.log"
exit 0
EOF
  cat > "${MOCK_BIN}/uv" <<EOF
#!/usr/bin/env bash
printf 'uv %s\n' "\$*" >> "${BATS_TEST_TMPDIR}/calls.log"
exit 0
EOF
  chmod +x "${MOCK_BIN}/alembic" "${MOCK_BIN}/uvicorn" "${MOCK_BIN}/uv"
}

@test "entrypoint: falla si ROSGRID_SYNC_DATABASE_URL no está definida" {
  if ! command -v python3 >/dev/null 2>&1; then
    skip "python3 no disponible en el contenedor"
  fi
  run env -u ROSGRID_SYNC_DATABASE_URL PATH="${MOCK_BIN}:${PATH}" PYTHONPATH="${MOCK_PY}" \
    ROSGRID_IMAGE_PREBUILT=1 bash "${REPO_ROOT}/fastapi/scripts/entrypoint.sh"
  [ "$status" -eq 1 ]
  [[ "$output" == *"ROSGRID_SYNC_DATABASE_URL"* ]]
}

@test "entrypoint: normaliza postgresql+asyncpg://, postgresql+psycopg:// y postgres+psycopg:// a postgresql://" {
  if ! command -v python3 >/dev/null 2>&1; then
    skip "python3 no disponible en el contenedor"
  fi
  local dsn_out="${BATS_TEST_TMPDIR}/dsn.out"

  for scheme in "postgresql+asyncpg://" "postgresql+psycopg://" "postgres+psycopg://"; do
    rm -f "${dsn_out}"
    run env PATH="${MOCK_BIN}:${PATH}" PYTHONPATH="${MOCK_PY}" TEST_DSN_OUT="${dsn_out}" \
      ROSGRID_IMAGE_PREBUILT=1 \
      ROSGRID_SYNC_DATABASE_URL="${scheme}rosgrid_user:secret@rosgrid_db:5432/rosgrid" \
      bash "${REPO_ROOT}/fastapi/scripts/entrypoint.sh"
    [ "$status" -eq 0 ]
    [ "$(cat "${dsn_out}")" = "postgresql://rosgrid_user:secret@rosgrid_db:5432/rosgrid" ]  # qa-secret-fixture-ok
  done

  grep -qF "alembic upgrade head" "${BATS_TEST_TMPDIR}/calls.log"
  grep -qF "uvicorn src.main:app" "${BATS_TEST_TMPDIR}/calls.log"
}

@test "entrypoint: ejecuta uv sync --frozen --no-dev cuando ROSGRID_IMAGE_PREBUILT=0 y ROSGRID_ENV=production" {
  if ! command -v python3 >/dev/null 2>&1; then
    skip "python3 no disponible en el contenedor"
  fi
  local dsn="postgresql://rosgrid_user:secret@rosgrid_db:5432/rosgrid"  # qa-secret-fixture-ok
  run env PATH="${MOCK_BIN}:${PATH}" PYTHONPATH="${MOCK_PY}" \
    ROSGRID_IMAGE_PREBUILT=0 ROSGRID_ENV=production \
    ROSGRID_SYNC_DATABASE_URL="${dsn}" \
    bash "${REPO_ROOT}/fastapi/scripts/entrypoint.sh"
  [ "$status" -eq 0 ]
  grep -qF "uv sync --frozen --no-dev" "${BATS_TEST_TMPDIR}/calls.log"
}
