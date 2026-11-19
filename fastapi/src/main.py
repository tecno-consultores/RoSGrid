# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
# API Principal FastAPI con middleware de seguridad y validación de esquemas NFKC.

import asyncio
import hmac
import logging
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, ORJSONResponse
from prometheus_fastapi_instrumentator import Instrumentator
from sqlalchemy import text

from src.api.deps import get_current_user_claims
from src.api.router import api_v1_router
from src.api.v1.websockets import router as websockets_router
from src.core.config import settings
from src.core.csrf import CSRFProtectionMiddleware
from src.core.security_headers import SecurityHeadersMiddleware
from src.db.session import engine
from src.mikrotik.client import (
    MikrotikApiError,
    MikrotikAuthFailedError,
    MikrotikClientError,
    MikrotikConnectionError,
    MikrotikTimeoutError,
)
from src.mikrotik.ssl_tofu import MikrotikSSLFingerprintMismatchError
from src.redis_layer.client import close_redis_client, get_redis_client
from src.redis_layer.idempotency import IdempotencyMiddleware

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    try:
        yield
    finally:
        await close_redis_client()
        try:
            await engine.dispose()
        except Exception:
            pass


async def _check_database_health() -> str:
    """Verifica la conectividad activa con PostgreSQL 17."""
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return "connected"
    except Exception:
        is_test_env = settings.ROSGRID_ENV.startswith("qa") or settings.ROSGRID_ENV == "test"
        return "mocked" if is_test_env else "disconnected"


async def _check_redis_health() -> str:
    """Verifica la conectividad activa con KeyDB."""
    try:
        redis = get_redis_client()
        await redis.ping()
        return "connected"
    except Exception:
        is_test_env = settings.ROSGRID_ENV.startswith("qa") or settings.ROSGRID_ENV == "test"
        return "mocked" if is_test_env else "disconnected"


# Caché en memoria para evitar Thundering Herd ante sondeos masivos de estado
_health_cache_lock = asyncio.Lock()
_last_health_check_time: float = 0.0
_cached_health_payload: dict[str, str] = {}
_cached_status_code: int = status.HTTP_200_OK


async def health_check(response: Response, force: bool = False) -> dict[str, str]:
    """Endpoint de salud con verificación activa de PostgreSQL y KeyDB, optimizado con caché en memoria."""
    global _last_health_check_time, _cached_health_payload, _cached_status_code

    is_test_env = settings.ROSGRID_ENV.startswith("qa") or settings.ROSGRID_ENV == "test"
    cache_ttl = 0.0 if is_test_env else 5.0

    now = time.monotonic()
    if not force and cache_ttl > 0.0 and (now - _last_health_check_time) < cache_ttl and _cached_health_payload:
        if _cached_status_code != status.HTTP_200_OK:
            response.status_code = _cached_status_code
        return _cached_health_payload

    async with _health_cache_lock:
        now = time.monotonic()
        if not force and cache_ttl > 0.0 and (now - _last_health_check_time) < cache_ttl and _cached_health_payload:
            if _cached_status_code != status.HTTP_200_OK:
                response.status_code = _cached_status_code
            return _cached_health_payload

        db_status = await _check_database_health()
        redis_status = await _check_redis_health()
        is_healthy = db_status != "disconnected" and redis_status != "disconnected"

        status_code = status.HTTP_200_OK if is_healthy else status.HTTP_503_SERVICE_UNAVAILABLE
        if not is_healthy:
            response.status_code = status_code

        payload = {
            "status": "healthy" if is_healthy else "unhealthy",
            "service": "rosgrid-api",
            "version": settings.VERSION,
            "database": db_status,
            "redis": redis_status,
        }

        if cache_ttl > 0.0:
            _cached_health_payload = payload
            _cached_status_code = status_code
            _last_health_check_time = now

        return payload


def users_me_alias(
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> dict[str, Any]:
    """Alias /users/me para compatibilidad con suite BDD Karate Labs."""
    return claims


def _setup_cors(app: FastAPI) -> None:
    """Configura CORS para despliegue distribuido o monolítico."""
    cors_origins = settings.cors_origins_list
    is_prod = settings.ROSGRID_ENV == "production"

    if cors_origins == ["*"]:
        if is_prod:
            # En producción, si no se especifican orígenes explícitos en lista blanca,
            # no se permiten credenciales abiertas para cualquier origen arbitrario.
            app.add_middleware(
                CORSMiddleware,
                allow_origins=[],
                allow_credentials=False,
                allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                allow_headers=["*"],
            )
        else:
            app.add_middleware(
                CORSMiddleware,
                allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
                allow_credentials=True,
                allow_methods=["*"],
                allow_headers=["*"],
            )
    else:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-CSRF-Token", "Idempotency-Key", "Accept"],
        )


def _is_dev_environment(env_name: str | None = None) -> bool:
    """Determina si el entorno corresponde a desarrollo, local, test o QA."""
    clean = (env_name if env_name is not None else settings.ROSGRID_ENV).strip().lower()
    return clean in {"development", "local", "test", "qa"} or clean.startswith(("qa", "test"))


def _verify_metrics_scrape_token(authorization: str | None = Header(default=None)) -> None:
    """Protege /metrics con ROSGRID_PROMETHEUS_SCRAPE_TOKEN cuando esté definido o fuera de dev/test."""
    expected_token = settings.ROSGRID_PROMETHEUS_SCRAPE_TOKEN
    is_dev = _is_dev_environment()
    if not expected_token:
        if is_dev:
            return
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="ROSGRID_PROMETHEUS_SCRAPE_TOKEN es obligatorio para /metrics fuera de desarrollo.",
        )
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer token requerido para consultar /metrics.",
        )
    provided = authorization.split("Bearer ", 1)[1].strip()
    if not hmac.compare_digest(provided.encode("utf-8"), expected_token.encode("utf-8")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token de scraping inválido.",
        )


def create_app() -> FastAPI:
    is_dev = _is_dev_environment()

    app = FastAPI(
        title="RoSGrid API",
        version=settings.VERSION,
        description="Plataforma Centralizada Multi-Tenant para Flotas MikroTik RouterOS v7+ (GPL-3.0-only)",
        default_response_class=ORJSONResponse,
        docs_url="/docs" if is_dev else None,
        redoc_url="/redoc" if is_dev else None,
        openapi_url="/openapi.json" if is_dev else None,
        lifespan=lifespan,
    )

    # 1. Observabilidad obligatoria (Nivel 11X)
    Instrumentator().instrument(app).expose(
        app,
        include_in_schema=is_dev,
        dependencies=[Depends(_verify_metrics_scrape_token)],
    )

    # 2. Middlewares de seguridad e infraestructura (orden inverso de ejecución en Starlette)
    app.add_middleware(IdempotencyMiddleware)
    app.add_middleware(CSRFProtectionMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    _setup_cors(app)

    # 3. Router de API y WebSockets
    app.include_router(api_v1_router)
    app.include_router(websockets_router)

    # 4. Endpoints auxiliares
    app.add_api_route("/health", health_check, methods=["GET"], tags=["Health"])
    app.add_api_route("/api/v1/health", health_check, methods=["GET"], tags=["Health"])
    app.add_api_route("/users/me", users_me_alias, methods=["GET"], tags=["Compatibility"])

    # 5. Sanitización de Errores de Validación (Anti-Enumeración de Modelos Pydantic en Producción)
    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        if settings.ROSGRID_ENV == "production":
            logger.warning(
                "Error de validación Pydantic en %s %s: %s",
                request.method,
                request.url.path,
                exc.errors(),
            )
            return JSONResponse(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                content={"detail": "Los datos proporcionados no cumplen con los requisitos de validación."},
            )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={"detail": exc.errors()},
        )

    @app.exception_handler(MikrotikClientError)
    async def mikrotik_exception_handler(request: Request, exc: MikrotikClientError) -> JSONResponse:
        logger.warning(
            "Error de cliente MikroTik en %s %s: %s",
            request.method,
            request.url.path,
            exc,
        )
        is_prod = settings.ROSGRID_ENV == "production"
        if isinstance(exc, MikrotikApiError):
            http_status = exc.status_code if exc.status_code in (400, 404, 409, 422) else status.HTTP_400_BAD_REQUEST
            error_detail = (
                "Operación rechazada por RouterOS REST API." if is_prod else (exc.message or exc.detail or str(exc))
            )
            return JSONResponse(
                status_code=http_status,
                content={"detail": f"Error en RouterOS REST API: {error_detail}"},
            )
        if isinstance(exc, MikrotikAuthFailedError):
            msg = (
                "Fallo de autenticación con el router MikroTik."
                if is_prod
                else f"Fallo de autenticación con el router: {exc}"
            )
            return JSONResponse(
                status_code=status.HTTP_502_BAD_GATEWAY,
                content={"detail": msg},
            )
        if isinstance(exc, MikrotikSSLFingerprintMismatchError):
            msg = (
                "La huella del certificado TLS del router no coincide con la anclada (SSL TOFU)."
                if is_prod
                else str(exc)
            )
            return JSONResponse(
                status_code=status.HTTP_502_BAD_GATEWAY,
                content={"detail": msg},
            )
        if isinstance(exc, (MikrotikTimeoutError, MikrotikConnectionError)):
            msg = (
                "El router MikroTik no responde o rechazó la conexión."
                if is_prod
                else f"El router MikroTik no responde o rechazó la conexión: {exc}"
            )
            return JSONResponse(
                status_code=status.HTTP_502_BAD_GATEWAY,
                content={"detail": msg},
            )
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"detail": "Error de comunicación con el router MikroTik." if is_prod else str(exc)},
        )

    return app


app = create_app()
