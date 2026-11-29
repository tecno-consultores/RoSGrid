# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

import src.models  # noqa: F401
from src.models.base import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _normalize_sync_url(raw_url: str) -> str:
    if raw_url.startswith("postgres://"):
        raw_url = "postgresql://" + raw_url[len("postgres://") :]
    try:
        import psycopg  # noqa: F401

        if raw_url.startswith("postgresql+asyncpg://"):
            return "postgresql+psycopg://" + raw_url[len("postgresql+asyncpg://") :]
        if raw_url.startswith("postgresql://"):
            return "postgresql+psycopg://" + raw_url[len("postgresql://") :]
        return raw_url
    except ImportError:
        return raw_url.replace("postgresql+asyncpg://", "postgresql://")


def get_sync_db_url() -> str:
    sync_url = os.environ.get("ROSGRID_SYNC_DATABASE_URL")
    if sync_url:
        return _normalize_sync_url(sync_url)
    db_url = os.environ.get(
        "ROSGRID_DATABASE_URL", "postgresql://rosgrid_user:cambiar_en_entorno_local@rosgrid_db:5432/rosgrid"
    )
    return _normalize_sync_url(db_url)


def run_migrations_offline() -> None:
    url = get_sync_db_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    configuration = config.get_section(config.config_ini_section) or {}
    configuration["sqlalchemy.url"] = get_sync_db_url()
    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
