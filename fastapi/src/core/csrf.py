# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import hashlib
import hmac
import logging
import os
import time
import uuid
from urllib.parse import urlparse

import jwt
from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from src.core.config import settings

logger = logging.getLogger(__name__)

_EXCLUDED_PATHS = {
    "/api/v1/auth/login",
    "/api/v1/auth/register",
    "/api/v1/auth/2fa/verify",
    "/api/v1/auth/2fa/confirm-enrollment",
    "/api/v1/auth/session-closing",
    "/api/v1/auth/bootstrap",
    "/api/v1/mcp",
    "/metrics",
    "/health",
    "/docs",
    "/redoc",
    "/openapi.json",
}

_ORIGIN_GUARDED_AUTH_PATHS = {
    "/api/v1/auth/logout",
    "/api/v1/auth/refresh",
    "/api/v1/auth/session-closing",
}

_MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def generate_csrf_token(session_id: str, tenant_id: str, secret: str | None = None) -> str:
    key = (secret or settings.ROSGRID_CSRF_HMAC_SECRET).encode("utf-8")
    nonce = os.urandom(16).hex()
    issued_epoch = int(time.time())
    payload = f"{session_id}:{tenant_id}:{nonce}:{issued_epoch}".encode()
    sig = hmac.new(key, payload, hashlib.sha256).hexdigest()
    return f"{nonce}.{issued_epoch}.{sig}"


def validate_csrf_token(
    token: str, session_id: str, tenant_id: str, secret: str | None = None, max_age_seconds: int = 28800
) -> bool:
    if not token or "." not in token:
        return False
    parts = token.split(".")
    if len(parts) != 3:
        return False
    nonce, issued_epoch_str, signature = parts
    try:
        issued_epoch = int(issued_epoch_str)
    except ValueError:
        return False

    now = int(time.time())
    if now - issued_epoch > max_age_seconds or issued_epoch > now + 60:
        return False

    key = (secret or settings.ROSGRID_CSRF_HMAC_SECRET).encode("utf-8")
    payload = f"{session_id}:{tenant_id}:{nonce}:{issued_epoch}".encode()
    expected_sig = hmac.new(key, payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected_sig)


def _parse_origin_base(origin: str) -> tuple[str, str]:
    parsed = urlparse(origin)
    netloc = parsed.netloc.lower()
    scheme = parsed.scheme.lower()
    base = f"{scheme}://{netloc}" if scheme and netloc else ""
    return netloc, base


def _is_same_origin_request(request: Request) -> bool:
    sec_fetch_site = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()
    origin = (request.headers.get("Origin") or "").strip()
    allowed_origins = [o.rstrip("/").lower() for o in settings.cors_origins_list if o != "*"]
    origin_netloc, origin_base = _parse_origin_base(origin) if origin else ("", "")

    if sec_fetch_site in ("same-site", "cross-site"):
        return bool(origin_base and origin_base in allowed_origins)
    if sec_fetch_site and sec_fetch_site != "same-origin":
        return False

    if origin:
        req_host = (request.headers.get("Host") or request.url.netloc or "").strip().lower()
        if not origin_base:
            return False
        if req_host and origin_netloc != req_host and origin_base not in allowed_origins:
            return False
    return True


def _extract_cookie_session(request: Request, *, verify_exp: bool = True) -> tuple[str | None, str | None]:
    raw_cookie = request.cookies.get("__Host-rg_at") or request.cookies.get("rg_at")
    session_id = getattr(request.state, "session_id", None)
    tenant_id = getattr(request.state, "tenant_id", None)

    if not raw_cookie and not (session_id and tenant_id and not request.headers.get("Authorization")):
        return None, None

    if session_id and tenant_id:
        return str(session_id), str(tenant_id)

    if raw_cookie:
        try:
            payload = jwt.decode(
                raw_cookie,
                settings.ROSGRID_JWT_SECRET_KEY,
                algorithms=["HS256"],
                options={"verify_signature": True, "verify_exp": verify_exp},
            )
            if payload.get("typ") != "access":
                return None, None
            sid = payload.get("sid")
            tid = payload.get("tid")
            sub = payload.get("sub")
            if sid and tid:
                try:
                    request.state.tenant_id = uuid.UUID(str(tid))
                except (ValueError, TypeError):
                    request.state.tenant_id = str(tid)
                request.state.session_id = str(sid)
                if sub:
                    try:
                        request.state.user_id = uuid.UUID(str(sub))
                    except (ValueError, TypeError):
                        request.state.user_id = str(sub)
                request.state.is_superadmin_global = payload.get("rol") == "SUPERADMIN_GLOBAL"
                return str(sid), str(tid)
        except Exception as exc:
            logger.debug("Error extrayendo cookie session: %s", exc)

    return None, None


class CSRFProtectionMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.method not in _MUTATING_METHODS:
            return await call_next(request)

        if request.url.path in _ORIGIN_GUARDED_AUTH_PATHS and not _is_same_origin_request(request):
            return JSONResponse(
                status_code=403, content={"detail": "Origen o Sec-Fetch-Site inválido para petición de sesión"}
            )

        if request.url.path in _EXCLUDED_PATHS:
            return await call_next(request)

        verify_exp = request.url.path != "/api/v1/auth/refresh"
        session_id, tenant_id = _extract_cookie_session(request, verify_exp=verify_exp)
        csrf_header = request.headers.get("X-CSRF-Token")
        if (
            session_id
            and tenant_id
            and (not csrf_header or not validate_csrf_token(csrf_header, session_id, tenant_id))
        ):
            return JSONResponse(status_code=403, content={"detail": "Fallo de validación criptográfica CSRF"})

        return await call_next(request)
