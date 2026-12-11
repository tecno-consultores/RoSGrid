# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import inspect
import logging
import uuid
from collections.abc import AsyncGenerator, Callable, Coroutine
from typing import Any

from fastapi import Request
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from src.core.config import settings

logger = logging.getLogger(__name__)

engine = create_async_engine(
    settings.ROSGRID_DATABASE_URL,
    echo=False,
    pool_pre_ping=True,
    pool_size=20,
    max_overflow=20,
    pool_recycle=1800,
)

async_session_maker = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


@event.listens_for(AsyncSession.sync_session_class, "after_begin")
def _reapply_rls_context_after_begin(session: Any, _transaction: Any, connection: Any) -> None:
    info = getattr(session, "info", None)
    if not isinstance(info, dict) or not info.get("rls_initialized"):
        return
    tid_str = str(info.get("tenant_id", ""))
    sa_str = str(info.get("is_superadmin", "false"))
    connection.execute(text("SET LOCAL ROLE rosgrid_app"))
    connection.execute(
        text(
            "SELECT set_config('app.current_tenant_id', :tid, true), set_config('app.is_superadmin_global', :sa, true)"
        ),
        {"tid": tid_str, "sa": sa_str},
    )


async def get_db_session() -> AsyncGenerator[AsyncSession]:
    async with async_session_maker() as session:
        yield session


async def set_tenant_context(session: AsyncSession, tenant_id: uuid.UUID | None, is_superadmin: bool = False) -> None:
    tid_str = str(tenant_id) if tenant_id is not None else ""
    sa_str = "true" if is_superadmin else "false"
    await session.execute(text("SET LOCAL ROLE rosgrid_app"))
    stmt = text(
        "SELECT set_config('app.current_tenant_id', :tid, true), set_config('app.is_superadmin_global', :sa, true)"
    )
    await session.execute(stmt, {"tid": tid_str, "sa": sa_str})
    info = getattr(session, "info", None)
    if isinstance(info, dict):
        info["tenant_id"] = tid_str
        info["is_superadmin"] = sa_str
        info["rls_initialized"] = True


_TENANT_AUTH_VALIDATOR: Callable[[Request], Coroutine[Any, Any, dict[str, Any]]] | None = None


def register_tenant_auth_validator(
    validator: Callable[[Request], Coroutine[Any, Any, dict[str, Any]]],
) -> None:
    """Registra el validador de autenticación de sesión para encadenar auth antes de RLS sin import circular (REQ-008)."""
    global _TENANT_AUTH_VALIDATOR
    _TENANT_AUTH_VALIDATOR = validator


def _resolve_request_rls_state(request: Request) -> tuple[uuid.UUID | None, bool]:
    """Resuelve contexto RLS únicamente desde request.state ya autenticado (sin decodificar JWT crudos, REQ-008)."""
    tid = getattr(request.state, "tenant_id", None)
    is_sa = bool(getattr(request.state, "is_superadmin_global", False))
    if tid is not None:
        if isinstance(tid, uuid.UUID):
            return tid, is_sa
        try:
            return uuid.UUID(str(tid)), is_sa
        except (ValueError, TypeError):
            return None, False
    return None, is_sa


async def _ensure_verified_rls_state(request: Request) -> tuple[uuid.UUID | None, bool]:
    """Ejecuta el validador de autenticación registrado antes de abrir sesión DB cuando aún no se verificó (REQ-008)."""
    if getattr(request.state, "rls_auth_verified", False):
        return _resolve_request_rls_state(request)

    app_obj = request.scope.get("app") if isinstance(getattr(request, "scope", None), dict) else None
    if app_obj is None and getattr(request.state, "tenant_id", None) is not None:
        # Llamada directa unitaria con Request sintético sin aplicación ASGI
        return _resolve_request_rls_state(request)

    if _TENANT_AUTH_VALIDATOR is not None:
        overrides = getattr(app_obj, "dependency_overrides", None) if app_obj is not None else None
        override_fn = overrides.get(_TENANT_AUTH_VALIDATOR) if isinstance(overrides, dict) else None
        if callable(override_fn):
            sig = inspect.signature(override_fn)
            raw_claims = override_fn(request) if len(sig.parameters) >= 1 else override_fn()
            claims = await raw_claims if inspect.isawaitable(raw_claims) else raw_claims
            if isinstance(claims, dict):
                raw_tid = claims.get("tid")
                parsed_tid = uuid.UUID(str(raw_tid)) if raw_tid else None
                is_sa = claims.get("rol") == "SUPERADMIN_GLOBAL"
                if parsed_tid is not None:
                    request.state.tenant_id = parsed_tid
                request.state.is_superadmin_global = is_sa
                request.state.rls_auth_verified = True
                return parsed_tid, is_sa
        else:
            await _TENANT_AUTH_VALIDATOR(request)

    return _resolve_request_rls_state(request)


async def get_tenant_db_session(request: Request) -> AsyncGenerator[AsyncSession]:
    tenant_id, is_superadmin = await _ensure_verified_rls_state(request)

    async with async_session_maker() as session:
        await set_tenant_context(session, tenant_id, is_superadmin)
        yield session
