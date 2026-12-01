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

    targets = (
        "src.main.get_redis_client",
        "src.redis_layer.client.get_redis_client",
        "src.redis_layer.sessions.get_redis_client",
        "src.redis_layer.idempotency.get_redis_client",
        "src.api.deps.get_redis_client",
        "src.api.v1.auth.get_redis_client",
        "src.api.v1.sessions.get_redis_client",
        "src.api.v1.inventory.get_redis_client",
        "src.api.v1.vault.get_redis_client",
        "src.api.v1.users.get_redis_client",
        "src.api.v1.tenants.get_redis_client",
        "src.api.v1.websockets.get_redis_client",
        "src.api.v1.ipam.get_redis_client",
        "src.api.v1.approvals.get_redis_client",
        "src.services.telemetry_multiplexer.get_redis_client",
        "src.workers.syslog_collector.get_redis_client",
        "src.services.topology_l2.get_redis_client",
        "src.api.v1.fleet_metrics.get_redis_client",
        "src.api.v1.webfig_queues.get_redis_client",
        "src.services.diagnostic_governor.get_redis_client",
        "src.workers.session_lifecycle_worker.get_redis_client",
        "src.workers.runner.get_redis_client",
        "src.workers.telemetry_beacon_worker.get_redis_client",
        "src.services.diagnostics_and_siem.get_redis_client",
        "src.services.cve_matcher.get_redis_client",
        "src.api.v1.mcp.get_redis_client",
        "src.services.mcp_tools.security.get_redis_client",
        "src.services.mcp_tools.tier3_diagnostics.get_redis_client",
    )
    for target in targets:
        monkeypatch.setattr(target, _get_real_client, raising=False)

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
        from src.db.session import engine

        await engine.dispose()
