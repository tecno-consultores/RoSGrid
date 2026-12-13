# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import json
import logging
import uuid
from collections.abc import Callable, Coroutine
from typing import Any, TypeVar

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import settings
from src.core.nul_guard import is_pg_nul_byte_error
from src.db.session import register_tenant_auth_validator
from src.models.core import SystemRoleEnum
from src.redis_layer.client import get_redis_client
from src.redis_layer.sessions import cancel_session_closing, validate_and_touch_session_activity

logger = logging.getLogger(__name__)


def extract_token_from_request(request: Request) -> str | None:
    # 1. Cookie __Host-rg_at o rg_at
    cookie_token = request.cookies.get("__Host-rg_at") or request.cookies.get("rg_at")
    if cookie_token:
        return cookie_token

    # 2. Authorization Bearer
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        return auth_header[7:].strip()

    return None


async def get_current_user_claims(request: Request) -> dict[str, Any]:
    cached_claims = getattr(request.state, "_verified_claims", None)
    if getattr(request.state, "rls_auth_verified", False) and isinstance(cached_claims, dict):
        return cached_claims

    token = extract_token_from_request(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No autenticado (falta token o cookie de sesión)",
        )

    try:
        payload: dict[str, Any] = jwt.decode(
            token,
            settings.ROSGRID_JWT_SECRET_KEY,
            algorithms=["HS256"],
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token de acceso inválido o expirado",
        ) from exc

    token_typ = payload.get("typ")
    scope = payload.get("scope")
    is_legacy_mcp_token = token_typ is None and scope == "mcp_only"
    if token_typ not in {"access", "mcp"} and not is_legacy_mcp_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Tipo de token inválido para autenticación de sesión",
        )

    session_id = payload.get("sid")
    tenant_id = payload.get("tid")
    user_id = payload.get("sub")
    role = payload.get("rol")

    if not session_id or not tenant_id or not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token malformado (claims requeridos faltantes)",
        )

    if (
        role == SystemRoleEnum.SERVICE_ACCOUNT.value or scope == "mcp_only" or token_typ == "mcp"
    ) and not request.url.path.startswith("/api/v1/mcp"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="El rol SERVICE_ACCOUNT y los tokens MCP están restringidos exclusivamente al endpoint /api/v1/mcp",
        )

    is_passive_poll = (request.headers.get("X-RoSGrid-Passive-Poll") or "").strip() == "1"
    is_noc_heartbeat = (
        getattr(request, "method", "").upper() == "POST"
        and request.url.path == "/api/v1/sessions/heartbeat"
        and role == SystemRoleEnum.NOC_MONITOR.value
    )
    touch_activity = True if is_noc_heartbeat else not is_passive_poll

    # Verificación en tiempo real contra Redis (Kill-Switch e inactividad STIG)
    redis = get_redis_client()
    is_valid, err_detail = await validate_and_touch_session_activity(
        str(tenant_id),
        str(session_id),
        str(role or ""),
        touch_activity=touch_activity,
        redis_client=redis,
    )
    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=err_detail or "Sesión expirada o revocada por Kill-Switch",
        )

    # Cancelación reactiva de período de gracia solo ante actividad real (no passive poll)
    if touch_activity:
        await cancel_session_closing(str(tenant_id), str(session_id))

    request.state.tenant_id = uuid.UUID(str(tenant_id))
    request.state.session_id = str(session_id)
    request.state.user_id = uuid.UUID(str(user_id))
    request.state.is_superadmin_global = role == SystemRoleEnum.SUPERADMIN_GLOBAL.value
    request.state.rls_auth_verified = True
    request.state._verified_claims = payload

    return payload


register_tenant_auth_validator(get_current_user_claims)


def require_roles(
    *allowed_roles: SystemRoleEnum,
) -> Callable[[dict[str, Any]], Coroutine[Any, Any, dict[str, Any]]]:
    role_values = {r.value for r in allowed_roles}

    async def _role_checker(claims: dict[str, Any] = Depends(get_current_user_claims)) -> dict[str, Any]:
        user_role = claims.get("rol")
        if user_role not in role_values and user_role != SystemRoleEnum.SUPERADMIN_GLOBAL.value:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No tienes los privilegios requeridos para ejecutar esta acción",
            )
        return claims

    return _role_checker


FEATURE_MODULE_DISABLED_CODE = "FEATURE_MODULE_DISABLED"
FEATURE_CACHE_TTL_SECONDS = 300


def feature_disabled_exception(flag_name: str) -> HTTPException:
    """Construye la respuesta HTTP 403 estándar para módulos deshabilitados por tenant."""
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "code": FEATURE_MODULE_DISABLED_CODE,
            "message": f"El módulo '{flag_name}' no está habilitado para esta empresa.",
        },
    )


async def _read_cached_feature(cache_key: str, flag_name: str) -> bool | None:
    """Lee el flag desde la caché L2 de KeyDB. Retorna None si no existe o KeyDB no responde."""
    try:
        raw = await get_redis_client().hget(cache_key, flag_name)
    except Exception as exc:
        logger.debug("Fallo leyendo cache de feature flag '%s' en KeyDB: %s", flag_name, exc)
        return None
    if raw is None:
        return None
    val_str = raw.decode() if isinstance(raw, bytes) else str(raw)
    return val_str.lower() in ("1", "true")


async def _store_cached_feature(cache_key: str, flag_name: str, enabled: bool) -> None:
    """Persiste el flag en KeyDB con TTL corto; los fallos de caché nunca bloquean la petición."""
    try:
        redis = get_redis_client()
        await redis.hset(cache_key, flag_name, "1" if enabled else "0")
        await redis.expire(cache_key, FEATURE_CACHE_TTL_SECONDS)
    except Exception as exc:
        logger.debug("Fallo persistiendo cache de feature flag '%s' en KeyDB: %s", flag_name, exc)
        return


async def _read_db_feature(tenant_id: uuid.UUID, flag_name: str) -> bool:
    """Consulta el flag en PostgreSQL bajo contexto RLS de tenant (REQ-009 / CONS-04)."""
    from sqlalchemy import select

    from src.db.session import async_session_maker, set_tenant_context
    from src.models.core import Tenant

    column = getattr(Tenant, flag_name)
    async with async_session_maker() as session:
        await set_tenant_context(session, tenant_id, is_superadmin=False)
        result = await session.execute(select(column).where(Tenant.id == tenant_id))
        row = result.fetchone()
    return bool(row and row[0])


_CRITICAL_FAIL_CLOSED_FLAGS: frozenset[str] = frozenset(
    {
        "ai_mcp_integration_enabled",
        "outbound_webhooks_enabled",
        "sdwan_orchestrator_enabled",
        "bgp_looking_glass_enabled",
        "ipfix_analytics_enabled",
        "config_drift_monitoring_enabled",
    }
)
_SECURITY_ENFORCEMENT_FLAGS: frozenset[str] = frozenset(
    {
        "enforce_maker_checker",
        "auto_safemode_enforced",
    }
)


async def resolve_tenant_feature(tenant_id: uuid.UUID, flag_name: str) -> bool:
    """Resuelve un flag por tenant: KeyDB (L2) -> PostgreSQL -> política fail-closed/default."""
    from src.schemas.tenants import TENANT_FEATURE_DEFAULTS

    cache_key = f"rg:{tenant_id}:features"
    cached = await _read_cached_feature(cache_key, flag_name)
    if cached is not None:
        return cached
    try:
        enabled = await _read_db_feature(tenant_id, flag_name)
    except Exception as exc:
        logger.error("Error consultando feature flag '%s' en BD para tenant %s: %s", flag_name, tenant_id, exc)
        if flag_name in _CRITICAL_FAIL_CLOSED_FLAGS:
            return False
        if flag_name in _SECURITY_ENFORCEMENT_FLAGS:
            return True
        return bool(TENANT_FEATURE_DEFAULTS.get(flag_name, False))
    await _store_cached_feature(cache_key, flag_name, enabled)
    return enabled


def get_client_ip(request: Request | None = None) -> str:
    """Extrae la IP real del cliente delegando al extractor central de auditoría o client.host."""
    if request is None:
        return "127.0.0.1"
    from src.core import audit as audit_mod

    extractor = getattr(audit_mod, "extract_client_ip", None)
    if callable(extractor):
        extracted = extractor(request)
        if extracted:
            return str(extracted)
    client = getattr(request, "client", None)
    return str(getattr(client, "host", None) or "127.0.0.1")


def require_feature(flag_name: str) -> Callable[..., Coroutine[Any, Any, bool]]:
    """Validador de Feature Flags por Tenant (HTTP 403 FEATURE_MODULE_DISABLED) con caché L2 en KeyDB."""
    from src.schemas.tenants import TENANT_FEATURE_DEFAULTS

    if flag_name not in TENANT_FEATURE_DEFAULTS:
        raise ValueError(f"Feature flag desconocido: {flag_name}")

    async def _feature_checker(claims: dict[str, Any] = Depends(get_current_user_claims)) -> bool:
        tid = claims.get("tid")
        if not tid:
            raise feature_disabled_exception(flag_name)
        if not await resolve_tenant_feature(uuid.UUID(str(tid)), flag_name):
            raise feature_disabled_exception(flag_name)
        return True

    return _feature_checker


def _parse_json_str_map(raw: Any) -> dict[str, str]:
    if not isinstance(raw, (str, bytes)):
        return {}
    loaded = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
    return {str(k): str(v) for k, v in loaded.items()} if isinstance(loaded, dict) else {}


async def _load_role_overrides_from_db(
    tenant_id: str,
    role_value: str,
    *,
    fail_closed: bool = False,
) -> dict[str, str]:
    if not tenant_id:
        return {}
    try:
        parsed_tid = uuid.UUID(tenant_id)
    except ValueError:
        return {}
    try:
        from src.db.session import async_session_maker, set_tenant_context
        from src.models.core import TenantRbacRoleOverride

        async with async_session_maker() as session:
            await set_tenant_context(session, parsed_tid, is_superadmin=False)
            stmt = select(TenantRbacRoleOverride.permissions_json).where(
                TenantRbacRoleOverride.tenant_id == parsed_tid,
                TenantRbacRoleOverride.role_name == role_value,
            )
            pg_perms = (await session.execute(stmt)).scalar_one_or_none()
        if not isinstance(pg_perms, dict):
            return {}
        normalized = {str(k): str(v) for k, v in pg_perms.items() if v is not None}
        try:
            await get_redis_client().set(f"rg:{tenant_id}:rbac:{role_value}", json.dumps(normalized))
        except Exception as cache_exc:
            logger.debug(
                "No se pudo rehidratar caché L2 RBAC en KeyDB para %s/%s: %s",
                tenant_id,
                role_value,
                cache_exc,
            )
        return normalized
    except HTTPException:
        raise
    except Exception as exc:
        if fail_closed:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="No se pudieron cargar las políticas RBAC del tenant (fail-closed).",
            ) from exc
        logger.warning(
            "Fallo al cargar overrides RBAC en PostgreSQL para %s/%s (fallback GET): %s", tenant_id, role_value, exc
        )
        return {}


async def _load_role_overrides_from_redis(
    tenant_id: str,
    role_value: str,
    *,
    fail_closed: bool = False,
) -> dict[str, str]:
    try:
        redis = get_redis_client()
        raw = await redis.get(f"rg:{tenant_id}:rbac:{role_value}") or await redis.get(
            f"rosgrid:{tenant_id}:rbac:{role_value}"
        )
    except Exception as exc:
        if fail_closed:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="No se pudieron cargar las políticas RBAC del tenant (fail-closed).",
            ) from exc
        logger.warning(
            "Fallo al cargar overrides RBAC en Redis para %s/%s (fallback GET): %s", tenant_id, role_value, exc
        )
        return {}
    if raw is not None:
        return _parse_json_str_map(raw)
    return await _load_role_overrides_from_db(tenant_id, role_value, fail_closed=fail_closed)


async def _load_user_overrides_from_db(
    user_id: str,
    tenant_id: str | None = None,
    *,
    is_superadmin: bool = False,
    fail_closed: bool = False,
) -> dict[str, str]:
    try:
        from sqlalchemy import select

        from src.db.session import async_session_maker, set_tenant_context
        from src.models.core import User

        parsed_tid = uuid.UUID(tenant_id) if tenant_id else None
        async with async_session_maker() as session:
            if parsed_tid is not None or is_superadmin:
                await set_tenant_context(session, parsed_tid, is_superadmin=is_superadmin)
            row = (
                await session.execute(select(User.feature_flags_override).where(User.id == uuid.UUID(user_id)))
            ).fetchone()
        val = row[0] if row else None
        return {str(k): str(v) for k, v in val.items() if v is not None} if isinstance(val, dict) else {}
    except HTTPException:
        raise
    except Exception as exc:
        if fail_closed:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="No se pudieron cargar los overrides RBAC de usuario (fail-closed).",
            ) from exc
        logger.warning("Fallo al cargar feature_flags_override en DB para %s (fallback GET): %s", user_id, exc)
        return {}


async def _load_role_and_user_overrides(
    tenant_id: str,
    user_id: str,
    role_value: str,
    *,
    is_superadmin: bool = False,
    fail_closed: bool = False,
) -> dict[str, str]:
    """Combina overrides de rol en KeyDB y feature_flags_override de usuario bajo RLS."""
    overrides = await _load_role_overrides_from_redis(tenant_id, role_value, fail_closed=fail_closed)
    overrides.update(
        await _load_user_overrides_from_db(
            user_id,
            tenant_id=tenant_id,
            is_superadmin=is_superadmin,
            fail_closed=fail_closed,
        )
    )
    return overrides


def require_action(
    action_key: str,
    *,
    allow_read_only: bool = False,
) -> Callable[..., Coroutine[Any, Any, dict[str, Any]]]:
    """Evalúa matriz RBAC + overrides de tenant/usuario vía checker central (fail-closed en mutaciones)."""

    async def _action_checker(
        request: Request = None,  # type: ignore[assignment]
        claims: dict[str, Any] = Depends(get_current_user_claims),
    ) -> dict[str, Any]:
        from src.rbac.checker import evaluate_role_permission
        from src.rbac.policy_matrix import ALLOW, DENY, MAKER_CHECKER, READ_ONLY

        role_str = str(claims.get("rol") or "")
        try:
            role_enum = SystemRoleEnum(role_str)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Rol inválido para evaluar acción"
            ) from exc
        if role_enum == SystemRoleEnum.SUPERADMIN_GLOBAL:
            return claims

        req_method = str(getattr(request, "method", "POST")).upper() if request is not None else "POST"
        is_mutating = req_method not in {"GET", "HEAD", "OPTIONS"}

        overrides = await _load_role_and_user_overrides(
            str(claims.get("tid", "")),
            str(claims.get("sub", "")),
            role_enum.value,
            is_superadmin=False,
            fail_closed=is_mutating,
        )
        decision = evaluate_role_permission(role_enum, action_key, overrides=overrides or None)
        allowed = {ALLOW, MAKER_CHECKER} | ({READ_ONLY} if allow_read_only else set())
        if decision == DENY or decision not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Acción '{action_key}' denegada por política RBAC ({decision}).",
            )
        return claims

    return _action_checker


def resolve_claim_actor(claims: dict[str, Any], fallback: str = "operator") -> str:
    """Extrae el username legible del actor desde claims JWT ignorando valores en blanco."""
    pref = str(claims.get("preferred_username") or "").strip()
    uname = str(claims.get("username") or "").strip()
    return pref or uname or fallback


def build_audit_actor(claims: dict[str, Any], request: Any = None) -> dict[str, Any]:
    """Construye el diccionario de actor WORM evitando UUID crudo en actor_username."""
    from src.core.audit import audit_actor_from_claims

    actor = audit_actor_from_claims(claims, request)
    preferred = resolve_claim_actor(claims, "")
    if preferred:
        actor["actor_username"] = preferred
    elif str(actor.get("actor_username") or "").strip() == str(claims.get("sub") or "").strip():
        actor["actor_username"] = "operator"
    return actor


_ModelT = TypeVar("_ModelT", bound=BaseModel)


def _reject_non_rfc8259_constant(token: str) -> Any:
    """Rechaza constantes JSON fuera de RFC 8259 (NaN, Infinity, -Infinity)."""
    raise ValueError(f"Constante JSON no permitida por RFC 8259: {token}")


async def parse_strict_json_object(request: Request) -> dict[str, Any]:
    """Parsea el cuerpo JSON siguiendo estrictamente RFC 8259 (rechaza NaN/Infinity y cuerpos no-objeto)."""
    try:
        raw_body = (await request.body()).decode("utf-8")
        body = json.loads(raw_body, parse_constant=_reject_non_rfc8259_constant)
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise HTTPException(
            status_code=422,
            detail="JSON inválido o malformado.",
        ) from exc
    if not isinstance(body, dict):
        raise HTTPException(
            status_code=422,
            detail="El cuerpo JSON debe ser un objeto válido.",
        )
    return body


async def parse_csv_commit_json_payload(
    request: Request,
    model_cls: type[_ModelT],
    *,
    max_rows: int = 500,
) -> _ModelT:
    """Parsea y valida payloads JSON de commit CSV bajo RFC 8259 y límite de lote."""
    body = await parse_strict_json_object(request)
    raw_rows = body.get("rows")
    if isinstance(raw_rows, list) and len(raw_rows) > max_rows:
        raise HTTPException(status_code=400, detail=f"El lote excede el límite de {max_rows} filas")
    try:
        return model_cls.model_validate(body)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc


async def ensure_tenant_fk_exists(
    db: AsyncSession,
    model: Any,
    record_id: uuid.UUID | None,
    tenant_id: uuid.UUID,
    detail: str,
) -> Any:
    """Verifica explícitamente que una clave foránea exista dentro del tenant_id del solicitante."""
    if record_id is None:
        return None
    stmt = select(model).where(model.id == record_id, model.tenant_id == tenant_id)
    obj = (await db.execute(stmt)).scalar_one_or_none()
    if obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)
    return obj


def _raise_http_for_integrity_error(
    exc: IntegrityError,
    *,
    conflict_detail: str,
    fk_detail: str,
) -> None:
    msg = str(getattr(exc, "orig", exc)).lower()
    if "still referenced" in msg:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=conflict_detail) from exc
    if "foreign key" in msg or "foreignkeyviolation" in msg or "is not present in table" in msg:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=fk_detail) from exc
    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=conflict_detail) from exc


async def flush_or_handle_integrity(
    db: AsyncSession,
    *,
    conflict_detail: str = "Conflicto de unicidad en base de datos",
    fk_detail: str = "Referencia de entidad relacionada inválida o inexistente",
) -> None:
    """Ejecuta flush() traduciendo IntegrityError a HTTP 409/422 y DBAPIError NUL a HTTP 422 tras rollback()."""
    if not hasattr(db, "flush"):
        return
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        _raise_http_for_integrity_error(exc, conflict_detail=conflict_detail, fk_detail=fk_detail)
    except DBAPIError as exc:
        await db.rollback()
        if is_pg_nul_byte_error(exc):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Los datos proporcionados contienen caracteres NUL (\\x00) no permitidos.",
            ) from exc
        raise


async def commit_or_handle_integrity(
    db: AsyncSession,
    *,
    conflict_detail: str = "Conflicto de unicidad en base de datos",
    fk_detail: str = "Referencia de entidad relacionada inválida o inexistente",
) -> None:
    """Ejecuta commit() traduciendo IntegrityError a HTTP 409/422 y DBAPIError NUL a HTTP 422 tras rollback()."""
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        _raise_http_for_integrity_error(exc, conflict_detail=conflict_detail, fk_detail=fk_detail)
    except DBAPIError as exc:
        await db.rollback()
        if is_pg_nul_byte_error(exc):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Los datos proporcionados contienen caracteres NUL (\\x00) no permitidos.",
            ) from exc
        raise
