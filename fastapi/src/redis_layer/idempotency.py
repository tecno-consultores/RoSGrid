# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import hashlib
import json
import logging
import re
import uuid
from collections.abc import AsyncIterator
from typing import Any

import jwt
from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from src.core.config import settings
from src.redis_layer.client import get_redis_client

logger = logging.getLogger(__name__)

_MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_NO_BODY_STATUS_CODES = frozenset({204, 205, 304})
_RELEASE_LOCK_LUA = 'if redis.call("get", KEYS[1]) == ARGV[1] then return redis.call("del", KEYS[1]) else return 0 end'
_EXCLUDED_PATHS = {
    "/api/v1/auth/login",
    "/api/v1/auth/logout",
    "/api/v1/auth/register",
    "/api/v1/auth/2fa/verify",
    "/api/v1/auth/2fa/confirm-enrollment",
    "/api/v1/auth/refresh",
    "/api/v1/auth/session-closing",
    "/api/v1/auth/bootstrap",
    "/api/v1/sessions/heartbeat",
    "/api/v1/mcp",
    "/metrics",
    "/health",
    "/docs",
    "/redoc",
    "/openapi.json",
}
_EXCLUDED_PATH_PATTERNS = (
    re.compile(r"^/api/v1/inventory/routers/[^/]+/vault/reveal$"),
    re.compile(r"^/api/v1/users/[^/]+/mcp-token$"),
    re.compile(r"^/api/v1/auth/2fa/.*$"),
    re.compile(r"^/api/v1/users/[^/]+/reset-2fa$"),
)


def is_valid_uuid(val: str) -> bool:
    try:
        uuid.UUID(val)
        return True
    except (ValueError, TypeError):
        return False


_MAX_PREAUTH_CACHE_BYTES = 65536
_MAX_IDEMPOTENCY_RESPONSE_BYTES = 262144
_MAX_IDEMPOTENCY_REQUEST_BYTES = 4 * 1024 * 1024


def compute_request_hash(method: str, path: str, body: bytes, query: str = "") -> str:
    """Calcula el hash SHA-256 directamente sobre bytes para preservar fidelidad binaria."""
    query_part = f"?{query}" if query else ""
    hasher = hashlib.sha256()
    hasher.update(f"{method}:{path}{query_part}:".encode("utf-8"))
    hasher.update(body)
    return hasher.hexdigest()


async def _acquire_atomic_lock(redis_client: Any, key: str, req_hash: str) -> Response | None:
    if not hasattr(redis_client, "set"):
        return None
    try:
        lock_ok = await redis_client.set(f"{key}:lock", req_hash, ex=60, nx=True)
        if not lock_ok:
            return JSONResponse(
                status_code=409,
                content={"detail": "La operación con esta Idempotency-Key ya se encuentra en ejecución en el router"},
            )
    except Exception as exc:
        logger.critical("Fallo crítico al adquirir lock de idempotencia en KeyDB para %s: %s", key, exc)
        return JSONResponse(
            status_code=503,
            content={"detail": "Servicio de idempotencia temporalmente no disponible"},
        )
    return None


async def _release_atomic_lock(redis_client: Any, lock_key: str, req_hash: str) -> None:
    if req_hash and hasattr(redis_client, "eval"):
        try:
            await redis_client.eval(_RELEASE_LOCK_LUA, 1, lock_key, req_hash)
            return
        except Exception as exc:
            logger.warning("Fallo ejecutando Lua release para %s: %s", lock_key, exc)
    if req_hash and hasattr(redis_client, "get") and hasattr(redis_client, "delete"):
        current_owner = await redis_client.get(lock_key)
        if isinstance(current_owner, bytes):
            current_owner = current_owner.decode("utf-8", errors="ignore")
        if current_owner == req_hash:
            await redis_client.delete(lock_key)
        return
    if not req_hash and hasattr(redis_client, "delete"):
        await redis_client.delete(lock_key)


async def check_idempotency_state(redis_client: Any, key: str, req_hash: str) -> tuple[Response | None, bool]:
    data = await redis_client.hgetall(key)
    if not data:
        lock_conflict = await _acquire_atomic_lock(redis_client, key, req_hash)
        if lock_conflict is not None:
            return lock_conflict, False
        # No existe -> Adquirir bloqueo IN_PROGRESS
        await redis_client.hset(key, mapping={"status": "IN_PROGRESS", "request_hash": req_hash})
        await redis_client.expire(key, 60)
        return None, True

    if data.get("request_hash") != req_hash:
        return (
            JSONResponse(
                status_code=422,
                content={"detail": "Conflicto de Idempotency-Key: la llave ya fue utilizada con un payload diferente"},
            ),
            False,
        )

    if data.get("status") == "IN_PROGRESS":
        return (
            JSONResponse(
                status_code=409,
                content={"detail": "La operación con esta Idempotency-Key ya se encuentra en ejecución en el router"},
            ),
            False,
        )

    # Estado COMPLETED -> Replay
    status_code = int(data.get("status_code", 200))
    if status_code in _NO_BODY_STATUS_CODES:
        return Response(status_code=status_code, headers={"X-Idempotent-Replay": "true"}), False

    raw_content = data.get("response_body", "{}")
    try:
        content = json.loads(raw_content)
    except json.JSONDecodeError:
        content = raw_content

    replay_resp = JSONResponse(status_code=status_code, content=content)
    replay_resp.headers["X-Idempotent-Replay"] = "true"
    return replay_resp, False


def _should_bypass_idempotency(method: str, path: str) -> bool:
    if method not in _MUTATING_METHODS or path in _EXCLUDED_PATHS:
        return True
    return any(pattern.match(path) for pattern in _EXCLUDED_PATH_PATTERNS)


def _response_has_no_store(response: Response) -> bool:
    cache_control = str(response.headers.get("Cache-Control", "")).lower()
    return "no-store" in cache_control


async def _capture_response_body(response: Response) -> str:
    if response.status_code in _NO_BODY_STATUS_CODES:
        return ""
    body_iter = getattr(response, "body_iterator", None)
    if body_iter is not None:
        response_body = [section async for section in body_iter]
        response.body_iterator = _iterate_in_memory(response_body)  # type: ignore[attr-defined]
        return b"".join(response_body).decode("utf-8", errors="replace")
    return str(getattr(response, "body", b"").decode("utf-8", errors="replace"))


async def _cache_completed_idempotency(
    redis: Any,
    redis_key: str,
    response: Response,
    max_body_bytes: int = _MAX_IDEMPOTENCY_RESPONSE_BYTES,
    req_hash: str = "",
) -> None:
    lock_key = f"{redis_key}:lock"
    if 200 <= response.status_code < 300:
        if _response_has_no_store(response):
            await redis.delete(redis_key)
            await _release_atomic_lock(redis, lock_key, req_hash)
            return
        body_str = await _capture_response_body(response)
        if len(body_str.encode("utf-8")) > max_body_bytes:
            await redis.delete(redis_key)
            await _release_atomic_lock(redis, lock_key, req_hash)
            return
        await redis.hset(
            redis_key,
            mapping={
                "status": "COMPLETED",
                "status_code": str(response.status_code),
                "response_body": body_str,
            },
        )
        await redis.expire(redis_key, 86400)
        await _release_atomic_lock(redis, lock_key, req_hash)
    elif response.status_code >= 500:
        await redis.delete(redis_key)
        await _release_atomic_lock(redis, lock_key, req_hash)
    else:
        # Liberar lock y registro temporal en respuestas 4xx o 3xx
        await _release_atomic_lock(redis, lock_key, req_hash)
        await redis.delete(redis_key)


def _extract_raw_token_idemp(request: Request) -> str | None:
    token = request.cookies.get("__Host-rg_at") or request.cookies.get("rg_at")
    if token:
        return token
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[7:].strip()
    return None


def _decode_actors_from_token(token: str) -> tuple[str | None, str | None, bool]:
    try:
        payload = jwt.decode(
            token,
            settings.ROSGRID_JWT_SECRET_KEY,
            algorithms=["HS256"],
            options={"verify_signature": True},
        )
        tid = payload.get("tid")
        sub = payload.get("sub")
        is_sa = payload.get("rol") == "SUPERADMIN_GLOBAL"
        return str(tid) if tid else None, str(sub) if sub else None, is_sa
    except (jwt.PyJWTError, TypeError, ValueError) as exc:
        logger.debug("No se pudo decodificar actor JWT en idempotency: %s", type(exc).__name__)
        return None, None, False


def _populate_actors_from_token(request: Request, raw_token: str) -> None:
    tid, sub, is_sa = _decode_actors_from_token(raw_token)
    if tid and not getattr(request.state, "tenant_id", None):
        request.state.tenant_id = tid
    if sub and not getattr(request.state, "user_id", None):
        request.state.user_id = sub
    if not getattr(request.state, "is_superadmin_global", False):
        request.state.is_superadmin_global = is_sa


def _extract_and_populate_token_actors(request: Request) -> None:
    raw_token = _extract_raw_token_idemp(request)
    if raw_token:
        _populate_actors_from_token(request, raw_token)


def _resolve_idempotency_actors(request: Request) -> tuple[str, str]:
    tid = getattr(request.state, "tenant_id", None)
    uid = getattr(request.state, "user_id", None)
    if tid and uid:
        return str(tid), str(uid)
    _extract_and_populate_token_actors(request)
    return str(getattr(request.state, "tenant_id", None) or "global"), str(
        getattr(request.state, "user_id", None) or "anonymous"
    )


async def _read_bounded_request_body(request: Request, max_bytes: int = _MAX_IDEMPOTENCY_REQUEST_BYTES) -> bytes | None:
    content_length = request.headers.get("Content-Length")
    if content_length is not None:
        try:
            if int(content_length) > max_bytes:
                return None
        except ValueError:
            pass
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            return None
        chunks.append(chunk)
    body = b"".join(chunks)
    request._body = body
    return body


class IdempotencyMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if _should_bypass_idempotency(request.method, request.url.path):
            return await call_next(request)

        idemp_key = request.headers.get("Idempotency-Key")
        if not idemp_key or not is_valid_uuid(idemp_key):
            return JSONResponse(
                status_code=400,
                content={"detail": "Cabecera Idempotency-Key (UUID) obligatoria para operaciones mutables"},
            )

        body = await _read_bounded_request_body(request)
        if body is None:
            return JSONResponse(
                status_code=413,
                content={"detail": "El tamaño de la petición supera el límite máximo permitido (4 MiB)"},
            )

        tenant_id_str, user_id_str = _resolve_idempotency_actors(request)
        is_preauth = tenant_id_str == "global" or user_id_str == "anonymous"
        if is_preauth:
            return await call_next(request)

        redis_key = f"rg:{tenant_id_str}:idemp:{user_id_str}:{idemp_key}"
        req_hash = compute_request_hash(request.method, request.url.path, body, str(request.url.query))

        redis = get_redis_client()
        conflict_or_replay, _is_new = await check_idempotency_state(redis, redis_key, req_hash)
        if conflict_or_replay is not None:
            return conflict_or_replay

        try:
            response = await call_next(request)
            await _cache_completed_idempotency(
                redis,
                redis_key,
                response,
                max_body_bytes=_MAX_IDEMPOTENCY_RESPONSE_BYTES,
                req_hash=req_hash,
            )
            return response
        except Exception:
            await redis.delete(redis_key)
            await _release_atomic_lock(redis, f"{redis_key}:lock", req_hash)
            raise


async def _iterate_in_memory(chunks: list[bytes]) -> AsyncIterator[bytes]:
    for chunk in chunks:
        yield chunk
