# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""Guardia ASGI puro contra bytes NUL (\\x00) en ruta, query y cuerpo de petición."""

import json
import re
from collections.abc import Sequence
from typing import Any
from urllib.parse import parse_qsl, unquote

from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.core.config import is_dev_environment

_MAX_GUARD_BODY_BYTES = 16 * 1024 * 1024
_NUL_WORD_RE = re.compile(r"\bnul\b")
_PG_NUL_ORIG_TYPES = frozenset({"CharacterNotInRepertoireError", "UntranslatableCharacterError"})
_NUL_SUBSTRINGS = ("0x00", "\\x00", "invalid byte sequence for encoding", "null byte")


def is_pg_nul_byte_error(exc: BaseException) -> bool:
    """Detecta errores de PostgreSQL/asyncpg por bytes NUL (0x00) en codificación UTF-8."""
    orig = getattr(exc, "orig", exc)
    if type(orig).__name__ in _PG_NUL_ORIG_TYPES:
        return True
    msg = str(orig).lower()
    return any(token in msg for token in _NUL_SUBSTRINGS) or bool(_NUL_WORD_RE.search(msg))


def build_nul_validation_response(loc: Sequence[str | int]) -> JSONResponse:
    """Construye respuesta HTTP 422 estándar (anti-enumeración fuera de dev/test)."""
    detail: Any = (
        [
            {
                "type": "value_error",
                "loc": list(loc),
                "msg": "Null bytes (\\x00) are not allowed",
            }
        ]
        if is_dev_environment()
        else "Los datos proporcionados contienen caracteres NUL (\\x00) no permitidos."
    )
    return JSONResponse(status_code=422, content={"detail": detail})


def _get_header_value(scope: Scope, target: bytes) -> str:
    for name, value in scope.get("headers", ()):
        if name.lower() == target:
            return bytes(value).decode("latin-1")
    return ""


def _find_nul_in_path(scope: Scope) -> list[str | int] | None:
    if "\x00" in str(scope.get("path", "")):
        return ["path"]
    raw_path = scope.get("raw_path")
    if not isinstance(raw_path, (bytes, bytearray)):
        return None
    decoded = unquote(bytes(raw_path).decode("utf-8", errors="replace"))
    return ["path"] if "\x00" in decoded else None


def _find_nul_in_urlencoded(raw_bytes: bytes, root: str) -> list[str | int] | None:
    if not raw_bytes:
        return None
    decoded = raw_bytes.decode("utf-8", errors="replace")
    for key, val in parse_qsl(decoded, keep_blank_values=True):
        if "\x00" in f"{key}{val}":
            return [root, key]
    return [root] if "\x00" in unquote(decoded) else None


def _find_nul_in_scope(scope: Scope) -> list[str | int] | None:
    path_loc = _find_nul_in_path(scope)
    if path_loc is not None:
        return path_loc
    query_bytes = bytes(scope.get("query_string", b"") or b"")
    return _find_nul_in_urlencoded(query_bytes, "query")


def _push_dict_children(
    stack: list[tuple[list[str | int], Any]],
    loc: list[str | int],
    mapping: dict[Any, Any],
) -> list[str | int] | None:
    for key, val in mapping.items():
        if isinstance(key, str) and "\x00" in key:
            return [*loc, key]
        stack.append(([*loc, str(key)], val))
    return None


def _push_json_children(
    stack: list[tuple[list[str | int], Any]],
    loc: list[str | int],
    current: Any,
) -> list[str | int] | None:
    if isinstance(current, dict):
        return _push_dict_children(stack, loc, current)
    if isinstance(current, list):
        for idx, item in enumerate(current):
            stack.append(([*loc, idx], item))
    return None


def _find_nul_in_json_value(data: Any) -> list[str | int] | None:
    stack: list[tuple[list[str | int], Any]] = [(["body"], data)]
    while stack:
        loc, current = stack.pop()
        if isinstance(current, str):
            if "\x00" in current:
                return loc
        else:
            bad_key = _push_json_children(stack, loc, current)
            if bad_key is not None:
                return bad_key
    return None


def _inspect_json_bytes(body: bytes) -> list[str | int] | None:
    if not body:
        return None
    if b"\x00" in body:
        return ["body"]
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None
    return _find_nul_in_json_value(parsed)


def _should_inspect_body(media_type: str) -> bool:
    return (
        media_type == "application/json"
        or media_type.endswith("+json")
        or media_type == "application/x-www-form-urlencoded"
    )


def _inspect_body_bytes(media_type: str, body: bytes, has_more: bool) -> list[str | int] | None:
    if has_more:
        return None
    if media_type == "application/x-www-form-urlencoded":
        return _find_nul_in_urlencoded(body, "body")
    return _inspect_json_bytes(body)


async def _read_bounded_body(
    receive: Receive,
    max_bytes: int = _MAX_GUARD_BODY_BYTES,
) -> tuple[bytes, bool, Message | None]:
    chunks: list[bytes] = []
    total = 0
    while True:
        msg = await receive()
        if msg.get("type") == "http.disconnect":
            return b"".join(chunks), False, msg
        chunk = msg.get("body", b"")
        chunks.append(chunk)
        total += len(chunk)
        more_body = bool(msg.get("more_body", False))
        if not more_body or total > max_bytes:
            return b"".join(chunks), more_body, None


def _make_replay_receive(
    body: bytes,
    has_more: bool,
    disconnect_msg: Message | None,
    receive: Receive,
) -> Receive:
    sent_body = False

    async def _replay() -> Message:
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": body, "more_body": has_more}
        if disconnect_msg is not None:
            return disconnect_msg
        return await receive()

    return _replay


class NulByteGuardMiddleware:
    """Middleware ASGI puro que rechaza bytes NUL (\\x00) en ruta, query y payload."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        bad_loc = _find_nul_in_scope(scope)
        if bad_loc is not None:
            await build_nul_validation_response(bad_loc)(scope, receive, send)
            return

        media_type = _get_header_value(scope, b"content-type").split(";", 1)[0].strip().lower()
        if not _should_inspect_body(media_type):
            await self.app(scope, receive, send)
            return

        body, has_more, disconnect_msg = await _read_bounded_body(receive)
        body_loc = _inspect_body_bytes(media_type, body, has_more)
        if body_loc is not None:
            await build_nul_validation_response(body_loc)(scope, receive, send)
            return

        replay = _make_replay_receive(body, has_more, disconnect_msg, receive)
        await self.app(scope, replay, send)
