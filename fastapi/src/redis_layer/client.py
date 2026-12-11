# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)


from collections.abc import Callable

import redis.asyncio as aioredis

from src.core.config import settings

_redis_client: aioredis.Redis | None = None
_redis_client_factory: Callable[[], aioredis.Redis] | None = None


def get_redis_client() -> aioredis.Redis:
    if _redis_client_factory is not None:
        return _redis_client_factory()
    global _redis_client
    if _redis_client is None:
        _redis_client = aioredis.from_url(
            settings.ROSGRID_REDIS_URL,
            decode_responses=True,
            socket_timeout=5.0,
            max_connections=256,
            health_check_interval=30,
        )
    return _redis_client


async def close_redis_client() -> None:
    global _redis_client
    if _redis_client is not None:
        try:
            await _redis_client.aclose()
        except RuntimeError:
            pass
        _redis_client = None
