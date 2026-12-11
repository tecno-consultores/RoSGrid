# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Fixtures de integración real contra PostgreSQL 17 y KeyDB (sobreescribe fake_redis unitario)."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncGenerator

import pytest
import redis.asyncio as aioredis

import src.redis_layer.client as redis_client_mod


@pytest.fixture(autouse=True)
async def fake_redis(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[aioredis.Redis]:
    """Reemplaza el mock unitario FakeAsyncRedis por clientes KeyDB reales aislados por event loop."""
    redis_url = os.environ.get("ROSGRID_REDIS_URL", "redis://:cambiar_en_entorno_local@rosgrid-redis:6379/0")
    loop_clients: dict[int, tuple[asyncio.AbstractEventLoop, aioredis.Redis]] = {}

    def _get_real_client() -> aioredis.Redis:
        try:
            loop = asyncio.get_running_loop()
            loop_id = id(loop)
        except RuntimeError:
            loop = None  # type: ignore[assignment]
            loop_id = 0
        entry = loop_clients.get(loop_id)
        if entry is not None:
            return entry[1]
        client = aioredis.from_url(
            redis_url,
            decode_responses=True,
            socket_timeout=5.0,
            max_connections=64,
        )
        if loop is not None:
            loop_clients[loop_id] = (loop, client)
        return client

    primary_client = _get_real_client()
    await primary_client.ping()
    monkeypatch.setattr(redis_client_mod, "_redis_client", primary_client)
    monkeypatch.setattr(redis_client_mod, "_redis_client_factory", _get_real_client)

    try:
        yield primary_client
    finally:
        for _loop, client in list(loop_clients.values()):
            try:
                await client.aclose()
            except RuntimeError:
                pass
        loop_clients.clear()
        monkeypatch.setattr(redis_client_mod, "_redis_client", None)
        monkeypatch.setattr(redis_client_mod, "_redis_client_factory", None)
        from src.db.session import engine

        await engine.dispose()
