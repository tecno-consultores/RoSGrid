# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from src.core.audit import _is_trusted_proxy_ip


def _is_https_request(request: Request) -> bool:
    url = getattr(request, "url", None)
    if getattr(url, "scheme", None) == "https":
        return True
    client = getattr(request, "client", None)
    peer_host = getattr(client, "host", None) if client else None
    if isinstance(peer_host, str) and _is_trusted_proxy_ip(peer_host):
        headers = getattr(request, "headers", None)
        raw_xfp = headers.get("x-forwarded-proto", "") if headers is not None else ""
        if isinstance(raw_xfp, str) and raw_xfp.split(",")[0].strip().lower() == "https":
            return True
    return False


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)

        # Inyección de cabeceras de seguridad estrictas (Certificación OWASP OSHP & DISA STIG V6R5)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Permitted-Cross-Domain-Policies"] = "none"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), camera=(), microphone=()"
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'; sandbox"

        if _is_https_request(request):
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"

        # Ocultación de cabecera Server uvicorn
        response.headers["Server"] = "RoSGrid"

        return response
