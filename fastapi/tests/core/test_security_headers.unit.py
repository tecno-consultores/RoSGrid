# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

from unittest.mock import AsyncMock

import pytest
from fastapi import Request, Response

from src.core.security_headers import SecurityHeadersMiddleware


@pytest.mark.asyncio
async def test_security_headers_injected_on_api_path() -> None:
    middleware = SecurityHeadersMiddleware(app=None)  # type: ignore[arg-type]
    call_next = AsyncMock(return_value=Response(content="OK", status_code=200))

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/health",
        "headers": [],
    }
    req = Request(scope)
    res = await middleware.dispatch(req, call_next)

    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert res.headers["X-Frame-Options"] == "DENY"
    assert res.headers["X-Permitted-Cross-Domain-Policies"] == "none"
    assert res.headers["Cross-Origin-Opener-Policy"] == "same-origin"
    assert res.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert res.headers["Permissions-Policy"] == "geolocation=(), camera=(), microphone=()"
    assert "default-src 'none'" in res.headers["Content-Security-Policy"]
    assert res.headers["Server"] == "RoSGrid"
    assert res.headers["Cache-Control"] == "no-store, no-cache, must-revalidate, max-age=0"
    assert res.headers["Pragma"] == "no-cache"


@pytest.mark.asyncio
async def test_security_headers_on_non_api_path() -> None:
    middleware = SecurityHeadersMiddleware(app=None)  # type: ignore[arg-type]
    call_next = AsyncMock(return_value=Response(content="metrics", status_code=200))

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/metrics",
        "headers": [],
    }
    req = Request(scope)
    res = await middleware.dispatch(req, call_next)

    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert res.headers["Server"] == "RoSGrid"
    assert "Cache-Control" not in res.headers
    assert "Strict-Transport-Security" not in res.headers


@pytest.mark.asyncio
async def test_security_headers_hsts_over_https_or_production(monkeypatch: pytest.MonkeyPatch) -> None:
    middleware = SecurityHeadersMiddleware(app=None)  # type: ignore[arg-type]
    call_next = AsyncMock(side_effect=lambda _req: Response(content="OK", status_code=200))

    # 1. X-Forwarded-Proto: https desde proxy confiable -> emite HSTS
    req_proxy = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/health",
            "client": ("127.0.0.1", 12345),
            "headers": [(b"x-forwarded-proto", b"https")],
        }
    )
    res_proxy = await middleware.dispatch(req_proxy, call_next)
    assert res_proxy.headers["Strict-Transport-Security"] == "max-age=31536000; includeSubDomains"

    # 1b. X-Forwarded-Proto: https desde origen NO confiable -> NO emite HSTS
    req_untrusted = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/health",
            "client": ("8.8.8.8", 12345),
            "headers": [(b"x-forwarded-proto", b"https")],
        }
    )
    res_untrusted = await middleware.dispatch(req_untrusted, call_next)
    assert "Strict-Transport-Security" not in res_untrusted.headers

    # 2. Esquema https directo
    req_https = Request(
        {
            "type": "http",
            "scheme": "https",
            "server": ("testserver", 443),
            "method": "GET",
            "path": "/api/v1/health",
            "headers": [(b"host", b"testserver")],
        }
    )
    res_https = await middleware.dispatch(req_https, call_next)
    assert res_https.headers["Strict-Transport-Security"] == "max-age=31536000; includeSubDomains"

    # 3. Entorno production sobre HTTP plano (sin TLS ni proxy HTTPS confiable) -> NO emite HSTS
    from src.core.config import settings

    monkeypatch.setattr(settings, "ROSGRID_ENV", "production")
    req_prod = Request(
        {
            "type": "http",
            "scheme": "http",
            "server": ("testserver", 80),
            "method": "GET",
            "path": "/api/v1/health",
            "headers": [(b"host", b"testserver")],
        }
    )
    res_prod = await middleware.dispatch(req_prod, call_next)
    assert "Strict-Transport-Security" not in res_prod.headers
