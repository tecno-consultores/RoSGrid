# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import json
import uuid
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import Request, Response
from starlette.datastructures import Headers

from src.redis_layer.idempotency import (
    IdempotencyMiddleware,
    compute_request_hash,
    is_valid_uuid,
)
from tests.conftest import FakeAsyncRedis


def test_is_valid_uuid() -> None:
    valid_uuid_str = str(uuid.uuid4())
    assert is_valid_uuid(valid_uuid_str) is True
    assert is_valid_uuid("not-a-uuid") is False
    assert is_valid_uuid("") is False
    assert is_valid_uuid("12345678-1234-5678-1234-56781234567g") is False


def test_compute_request_hash() -> None:
    h1 = compute_request_hash("POST", "/api/v1/routers", b'{"name": "router1"}')
    h2 = compute_request_hash("POST", "/api/v1/routers", b'{"name": "router1"}')
    h3 = compute_request_hash("POST", "/api/v1/routers", b'{"name": "router2"}')
    h4 = compute_request_hash("PUT", "/api/v1/routers", b'{"name": "router1"}')

    assert h1 == h2
    assert h1 != h3
    assert h1 != h4
    assert len(h1) == 64


@pytest.mark.asyncio
async def test_idempotency_middleware_allows_safe_methods() -> None:
    middleware = IdempotencyMiddleware(app=None)  # type: ignore[arg-type]
    call_next = AsyncMock(return_value=Response(content="OK", status_code=200))

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/routers",
        "headers": [],
    }
    req = Request(scope)
    res = await middleware.dispatch(req, call_next)
    assert res.status_code == 200
    call_next.assert_awaited_once_with(req)


@pytest.mark.asyncio
async def test_idempotency_middleware_allows_excluded_paths() -> None:
    middleware = IdempotencyMiddleware(app=None)  # type: ignore[arg-type]
    call_next = AsyncMock(return_value=Response(content="OK", status_code=200))

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/auth/login",
        "headers": [],
    }
    req = Request(scope)
    res = await middleware.dispatch(req, call_next)
    assert res.status_code == 200
    call_next.assert_awaited_once_with(req)


@pytest.mark.asyncio
async def test_idempotency_middleware_missing_or_invalid_key() -> None:
    middleware = IdempotencyMiddleware(app=None)  # type: ignore[arg-type]
    call_next = AsyncMock()

    # Missing header
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/routers",
        "headers": [],
    }
    req = Request(scope)
    res = await middleware.dispatch(req, call_next)
    assert res.status_code == 400
    assert call_next.await_count == 0

    # Invalid UUID format
    headers = Headers({"idempotency-key": "not-a-valid-uuid"})
    scope_invalid = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/routers",
        "headers": headers.raw,
    }
    req_inv = Request(scope_invalid)
    res_inv = await middleware.dispatch(req_inv, call_next)
    assert res_inv.status_code == 400
    assert call_next.await_count == 0


@pytest.mark.asyncio
async def test_idempotency_middleware_flow_new_and_replay(fake_redis: FakeAsyncRedis) -> None:
    middleware = IdempotencyMiddleware(app=None)  # type: ignore[arg-type]
    key_val = str(uuid.uuid4())
    headers = Headers({"idempotency-key": key_val})
    body_content = b'{"name": "router1"}'

    async def receive():
        return {"type": "http.request", "body": body_content, "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/routers",
        "headers": headers.raw,
        "_body": body_content,
    }
    req = Request(scope, receive=receive)
    req.state.tenant_id = "tenant-1"
    req.state.user_id = "user-1"

    mock_resp = Response(
        content=json.dumps({"id": 101, "status": "created"}).encode("utf-8"),
        status_code=201,
        media_type="application/json",
    )
    call_next = AsyncMock(return_value=mock_resp)

    with patch("src.redis_layer.idempotency.get_redis_client", return_value=fake_redis):
        # 1. Petición inicial exitosa
        res1 = await middleware.dispatch(req, call_next)
        assert res1.status_code == 201
        assert call_next.await_count == 1

        # 2. Petición idéntica posterior (Replay) -> 201 con cabecera X-Idempotent-Replay
        req2 = Request(scope, receive=receive)
        req2.state.tenant_id = "tenant-1"
        req2.state.user_id = "user-1"
        res2 = await middleware.dispatch(req2, call_next)

        assert res2.status_code == 201
        assert res2.headers.get("X-Idempotent-Replay") == "true"
        assert call_next.await_count == 1  # No se volvió a llamar


@pytest.mark.asyncio
async def test_idempotency_middleware_conflict_in_progress(fake_redis: FakeAsyncRedis) -> None:
    middleware = IdempotencyMiddleware(app=None)  # type: ignore[arg-type]
    key_val = str(uuid.uuid4())
    headers = Headers({"idempotency-key": key_val})
    body_content = b'{"name": "router1"}'

    async def receive():
        return {"type": "http.request", "body": body_content, "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/routers",
        "headers": headers.raw,
        "_body": body_content,
    }
    req = Request(scope, receive=receive)
    req.state.tenant_id = "tenant-1"
    req.state.user_id = "user-1"

    req_hash = compute_request_hash("POST", "/api/v1/routers", body_content)
    redis_key = f"rg:tenant-1:idemp:user-1:{key_val}"
    # Pre-crear estado IN_PROGRESS en Redis
    await fake_redis.hset(redis_key, mapping={"status": "IN_PROGRESS", "request_hash": req_hash})

    call_next = AsyncMock()
    with patch("src.redis_layer.idempotency.get_redis_client", return_value=fake_redis):
        res = await middleware.dispatch(req, call_next)
        assert res.status_code == 409
        assert call_next.await_count == 0


@pytest.mark.asyncio
async def test_idempotency_middleware_payload_mismatch_422(fake_redis: FakeAsyncRedis) -> None:
    middleware = IdempotencyMiddleware(app=None)  # type: ignore[arg-type]
    key_val = str(uuid.uuid4())
    headers = Headers({"idempotency-key": key_val})
    body_content = b'{"name": "original"}'

    async def receive():
        return {"type": "http.request", "body": b'{"name": "altered"}', "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/routers",
        "headers": headers.raw,
        "_body": b'{"name": "altered"}',
    }
    req = Request(scope, receive=receive)
    req.state.tenant_id = "tenant-1"
    req.state.user_id = "user-1"

    # En Redis está guardado con el hash de "original"
    original_hash = compute_request_hash("POST", "/api/v1/routers", body_content)
    redis_key = f"rg:tenant-1:idemp:user-1:{key_val}"
    await fake_redis.hset(redis_key, mapping={"status": "COMPLETED", "request_hash": original_hash})

    call_next = AsyncMock()
    with patch("src.redis_layer.idempotency.get_redis_client", return_value=fake_redis):
        res = await middleware.dispatch(req, call_next)
        assert res.status_code == 422
        assert call_next.await_count == 0


@pytest.mark.asyncio
async def test_idempotency_middleware_deletes_key_on_server_error(fake_redis: FakeAsyncRedis) -> None:
    middleware = IdempotencyMiddleware(app=None)  # type: ignore[arg-type]
    key_val = str(uuid.uuid4())
    headers = Headers({"idempotency-key": key_val})
    body_content = b'{"name": "router1"}'

    async def receive():
        return {"type": "http.request", "body": body_content, "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/routers",
        "headers": headers.raw,
        "_body": body_content,
    }
    req = Request(scope, receive=receive)
    req.state.tenant_id = "tenant-1"
    req.state.user_id = "user-1"

    call_next = AsyncMock(return_value=Response(content="Error interno", status_code=500))

    with patch("src.redis_layer.idempotency.get_redis_client", return_value=fake_redis):
        res = await middleware.dispatch(req, call_next)
        assert res.status_code == 500

        # Debe haberse eliminado la llave para permitir reintento
        redis_key = f"rg:tenant-1:idemp:user-1:{key_val}"
        data = await fake_redis.hgetall(redis_key)
        assert data == {}


@pytest.mark.asyncio
async def test_idempotency_binary_body_atomic_lock_and_preauth_cap(fake_redis: FakeAsyncRedis) -> None:
    """Valida hash SHA-256 binario directo, bloqueo atómico SET NX EX y tope pre-auth."""
    import hashlib

    from src.redis_layer.idempotency import _MAX_PREAUTH_CACHE_BYTES, check_idempotency_state

    raw_bytes = b"\xff\xfe\x00\x01binary-payload"
    expected_hash = hashlib.sha256(b"POST:/api/v1/upload:" + raw_bytes).hexdigest()
    assert compute_request_hash("POST", "/api/v1/upload", raw_bytes) == expected_hash

    lock_key = "rg:tenant-1:idemp:user-1:atomic-1"
    resp1, proceed1 = await check_idempotency_state(fake_redis, lock_key, expected_hash)
    assert proceed1 is True and resp1 is None

    # Segunda petición concurrente encuentra lock activo -> 409 Conflict
    resp2, proceed2 = await check_idempotency_state(fake_redis, lock_key, expected_hash)
    assert proceed2 is False and resp2 is not None and resp2.status_code == 409

    # Lock atómico SET NX EX sin hash HSET todavía -> 409 Conflict inmediato
    race_key = "rg:tenant-1:idemp:user-1:race-1"
    await fake_redis.set(f"{race_key}:lock", expected_hash, ex=60, nx=True)
    resp_race, proceed_race = await check_idempotency_state(fake_redis, race_key, expected_hash)
    assert proceed_race is False and resp_race is not None and resp_race.status_code == 409

    # Cuerpo mayor al tope pre-auth no guarda _cached_body completo
    oversized = b"A" * (_MAX_PREAUTH_CACHE_BYTES + 64)

    async def recv_big() -> dict[str, Any]:
        return {"type": "http.request", "body": oversized, "more_body": False}

    req_big = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/routers",
            "headers": Headers({"idempotency-key": str(uuid.uuid4())}).raw,
        },
        receive=recv_big,
    )
    middleware = IdempotencyMiddleware(app=None)  # type: ignore[arg-type]
    with patch("src.redis_layer.idempotency.get_redis_client", return_value=fake_redis):
        res_big = await middleware.dispatch(req_big, AsyncMock(return_value=Response(content="OK", status_code=200)))
    assert res_big.status_code == 200
    assert "_body" not in req_big.scope
