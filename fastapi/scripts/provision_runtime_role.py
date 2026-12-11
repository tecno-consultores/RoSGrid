#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Aprovisionamiento idempotente del rol de runtime PostgreSQL 17 (`rosgrid_runtime` NOSUPERUSER NOBYPASSRLS).

Ejecutado inmediatamente después de `alembic upgrade head` usando `ROSGRID_SYNC_DATABASE_URL` (`rosgrid_user`),
garantizando que `ROSGRID_DATABASE_URL` opere bajo un rol sin privilegios de superusuario ni `BYPASSRLS`
miembro del rol `rosgrid_app` (REQ-009 / CONS-04).
"""

from __future__ import annotations

import os
import re
import sys
from urllib.parse import unquote, urlparse

import psycopg
from psycopg import sql

_SAFE_ROLE_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,62}$")


def _normalize_sync_dsn(raw_dsn: str) -> str:
    for prefix in ("postgresql+psycopg://", "postgresql+asyncpg://", "postgres+psycopg://"):
        if raw_dsn.startswith(prefix):
            return "postgresql://" + raw_dsn[len(prefix) :]
    return raw_dsn


def _resolve_runtime_credentials() -> tuple[str, str]:
    runtime_url = os.environ.get("ROSGRID_DATABASE_URL", "").strip()
    if runtime_url:
        parsed = urlparse(_normalize_sync_dsn(runtime_url))
        if parsed.username:
            role_name = unquote(parsed.username)
            if not _SAFE_ROLE_RE.match(role_name):
                raise ValueError(f"Nombre de rol PostgreSQL runtime inválido: {role_name!r}")
            return role_name, unquote(parsed.password or "")
    runtime_user = os.environ.get("POSTGRES_APP_USER", "rosgrid_runtime").strip() or "rosgrid_runtime"
    if not _SAFE_ROLE_RE.match(runtime_user):
        raise ValueError(f"Nombre de rol PostgreSQL runtime inválido: {runtime_user!r}")
    runtime_pass = (
        os.environ.get("POSTGRES_APP_PASSWORD")
        or os.environ.get("POSTGRES_PASSWORD")
        or ""
    )
    return runtime_user, runtime_pass


def provision_runtime_role() -> int:
    sync_dsn_raw = os.environ.get("ROSGRID_SYNC_DATABASE_URL", "").strip()
    if not sync_dsn_raw:
        print("[ERROR] ROSGRID_SYNC_DATABASE_URL no definida para aprovisionar rosgrid_runtime.", file=sys.stderr)
        return 1

    sync_dsn = _normalize_sync_dsn(sync_dsn_raw)
    sync_parsed = urlparse(sync_dsn)
    sync_user = unquote(sync_parsed.username or "rosgrid_user")
    db_name = unquote((sync_parsed.path or "/rosgrid").lstrip("/") or "rosgrid")

    runtime_user, runtime_pass = _resolve_runtime_credentials()
    if not runtime_user or runtime_user == sync_user:
        print(f"[RoSGrid] Rol runtime '{runtime_user}' coincide con rol sync; omitiendo creación separada.")
        return 0

    if not runtime_pass:
        runtime_pass = unquote(sync_parsed.password or "")

    with psycopg.connect(sync_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = 'rosgrid_app';")
            if cur.fetchone() is None:
                cur.execute("CREATE ROLE rosgrid_app NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;")

            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s;", (runtime_user,))
            role_exists = cur.fetchone() is not None
            role_ident = sql.Identifier(runtime_user)

            if not role_exists:
                cur.execute(
                    sql.SQL(
                        "CREATE ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT NOBYPASSRLS PASSWORD {pw};"
                    ).format(role=role_ident, pw=sql.Literal(runtime_pass))
                )
            else:
                cur.execute(
                    sql.SQL(
                        "ALTER ROLE {role} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT NOBYPASSRLS PASSWORD {pw};"
                    ).format(role=role_ident, pw=sql.Literal(runtime_pass))
                )

            cur.execute(sql.SQL("GRANT rosgrid_app TO {role};").format(role=role_ident))
            cur.execute(
                sql.SQL("GRANT CONNECT ON DATABASE {db} TO {role};").format(
                    db=sql.Identifier(db_name),
                    role=role_ident,
                )
            )
            cur.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {role};").format(role=role_ident))
            cur.execute("GRANT USAGE ON SCHEMA public TO rosgrid_app;")
            cur.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO rosgrid_app;")
            cur.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO rosgrid_app;")

            # Reafirmar restricciones WORM, anti-DELETE de tenants y bloqueo DDL de alembic_version
            cur.execute(
                """
                DO $$
                BEGIN
                    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'audit_logs') THEN
                        REVOKE UPDATE, DELETE ON TABLE audit_logs FROM rosgrid_app;
                    END IF;
                    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'tenants') THEN
                        REVOKE DELETE ON TABLE tenants FROM rosgrid_app;
                    END IF;
                    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'alembic_version') THEN
                        REVOKE INSERT, UPDATE, DELETE ON TABLE alembic_version FROM rosgrid_app;
                    END IF;
                END
                $$;
                """
            )
            cur.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = %s;", (runtime_user,))
            flags = cur.fetchone()
            if flags is None or flags[0] is True or flags[1] is True:
                print(
                    f"[ERROR] El rol runtime '{runtime_user}' conserva SUPERUSER o BYPASSRLS: {flags}",
                    file=sys.stderr,
                )
                return 1
            print(f"[RoSGrid] Rol runtime '{runtime_user}' aprovisionado (NOSUPERUSER NOBYPASSRLS, miembro de rosgrid_app).")
    return 0


if __name__ == "__main__":
    raise SystemExit(provision_runtime_role())
