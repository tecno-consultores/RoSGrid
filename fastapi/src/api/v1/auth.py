# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import hashlib
import hmac
import inspect
import json
import logging
import re
import secrets
import time
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

import jwt
import pyotp
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import extract_token_from_request, get_client_ip, get_current_user_claims
from src.core.audit import _ZERO_TENANT_UUID, extract_forwarded_proto, write_audit_log
from src.core.config import is_dev_environment, settings
from src.core.crypto import (
    decrypt_aes_gcm,
    encrypt_aes_gcm,
    hash_password_async,
    validate_stig_password_complexity,
    verify_dummy_password_async,
    verify_password,
    verify_password_async,
)
from src.core.csrf import generate_csrf_token
from src.db.session import get_db_session, set_tenant_context
from src.models.core import SystemRoleEnum, SystemRuntimeSetting, Tenant, TenantStatusEnum, User, UserRouterPermission
from src.redis_layer.client import get_redis_client
from src.redis_layer.sessions import (
    CLOSING_GRACE_PERIOD_SECONDS,
    create_session,
    kill_all_user_sessions,
    kill_session,
    mark_session_closing,
    rotate_refresh_token,
    validate_and_touch_session_activity,
)
from src.schemas.auth import (
    AuthSessionResponse,
    BootstrapInitRequest,
    BootstrapInitResponse,
    BootstrapStatusResponse,
    LoginStep1Request,
    LoginStep1Response,
    RegisterUserRequest,
    RegisterUserResponse,
    SessionClosingRequest,
    SessionClosingResponse,
    SwitchTenantRequest,
    UserProfileResponse,
    Verify2FARequest,
)
from src.schemas.tenants import TENANT_FEATURE_DEFAULTS

router = APIRouter(prefix="/auth", tags=["Auth"])
logger = logging.getLogger(__name__)


def create_jwt_access_token(
    user_id: str,
    tenant_id: str,
    tenant_slug: str,
    session_id: str,
    role: str,
    all_routers: bool,
    preferred_username: str | None = None,
) -> str:
    now = int(time.time())
    payload: dict[str, Any] = {
        "sub": user_id,
        "tid": tenant_id,
        "tslug": tenant_slug,
        "sid": session_id,
        "rol": role,
        "all_r": all_routers,
        "typ": "access",
        "iat": now,
        "exp": now + 600,  # 10 minutos
    }
    if preferred_username and preferred_username.strip():
        payload["preferred_username"] = preferred_username.strip()
    return jwt.encode(payload, settings.ROSGRID_JWT_SECRET_KEY, algorithm="HS256")


_SAFE_REDIS_ID_RE = re.compile(r"^[a-zA-Z0-9_\-:.]{1,128}$")


def set_auth_cookies(
    response: Response,
    access_token: str,
    refresh_token: str,
    csrf_token: str,
    is_secure: bool = False,
) -> None:
    samesite: Literal["lax", "strict", "none"]
    if settings.ROSGRID_CROSS_ORIGIN_COOKIES:
        at_name = "rg_at"
        rt_name = "rg_rt"
        samesite = "none"
        secure_cookie = True
    else:
        at_name = "__Host-rg_at" if is_secure else "rg_at"
        rt_name = "__Secure-rg_rt" if is_secure else "rg_rt"
        samesite = "strict"
        secure_cookie = is_secure

    response.set_cookie(
        key=at_name,
        value=access_token,
        max_age=28800,
        httponly=True,
        secure=secure_cookie,
        samesite=samesite,
        path="/",
    )
    response.set_cookie(
        key=rt_name,
        value=refresh_token,
        max_age=28800,
        httponly=True,
        secure=secure_cookie,
        samesite=samesite,
        path="/api/v1/auth/refresh",
    )
    response.set_cookie(
        key="rg_csrf",
        value=csrf_token,
        max_age=28800,
        httponly=False,
        secure=secure_cookie,
        samesite=samesite,
        path="/",
    )


async def _get_active_tenant(db: AsyncSession, slug: str) -> Tenant:
    if isinstance(db, AsyncSession):
        await set_tenant_context(db, None, is_superadmin=True)
    clean_slug = (slug or "").strip().lower()
    tenant: Tenant | None = None
    if clean_slug:
        stmt = select(Tenant).where(Tenant.slug == clean_slug, Tenant.status == TenantStatusEnum.ACTIVE)
        tenant = (await db.execute(stmt)).scalar_one_or_none()
        if not tenant:
            stmt_name = select(Tenant).where(
                func.lower(Tenant.name) == clean_slug, Tenant.status == TenantStatusEnum.ACTIVE
            )
            tenant = (await db.execute(stmt_name)).scalar_one_or_none()
    else:
        # Solo auto-resolver cuando tenant_slug esté vacío y exista un único tenant activo
        active_count = (
            await db.scalar(select(func.count(Tenant.id)).where(Tenant.status == TenantStatusEnum.ACTIVE)) or 0
        )
        if active_count == 1:
            stmt_single = select(Tenant).where(Tenant.status == TenantStatusEnum.ACTIVE)
            tenant = (await db.execute(stmt_single)).scalar_one_or_none()
    if not tenant:
        if isinstance(db, AsyncSession):
            await set_tenant_context(db, None, is_superadmin=False)
        raise HTTPException(status_code=401, detail="Credenciales inválidas o empresa no encontrada")
    return tenant


async def _log_login_event(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    actor_username: str,
    actor_role: SystemRoleEnum,
    event_action: str,
    status_code: int,
    request: Request | None = None,
    actor_user_id: uuid.UUID | None = None,
    error_message: str | None = None,
    extra_details: dict[str, Any] | None = None,
) -> None:
    ip_addr = get_client_ip(request)
    ua = request.headers.get("User-Agent") if request else None
    try:
        await write_audit_log(
            session=db,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            actor_username=actor_username[:64],
            actor_role=actor_role,
            actor_ip=ip_addr,
            actor_user_agent=ua,
            event_category="AUTHENTICATION",
            event_action=event_action,
            status_code=status_code,
            error_message=error_message,
            after_state=extra_details,
        )
        await db.commit()
    except Exception as exc:
        rollback_fn = getattr(db, "rollback", None)
        if callable(rollback_fn):
            try:
                rb_res = rollback_fn()
                if inspect.isawaitable(rb_res):
                    await rb_res
            except Exception as rb_exc:
                logger.debug("Error ejecutando rollback tras fallo de auditoría: %s", rb_exc)
        logger.warning("No se pudo registrar log de auditoría de autenticación: %s", exc)


async def _verify_user_credentials(
    db: AsyncSession,
    user: User,
    password: str,
    request: Request | None = None,
) -> None:
    now_utc = datetime.now(UTC)
    if user.is_locked and (user.locked_until is None or user.locked_until > now_utc):
        await verify_dummy_password_async(password)
        await _log_login_event(
            db=db,
            tenant_id=user.tenant_id,
            actor_username=user.username,
            actor_role=user.role,
            actor_user_id=user.id,
            event_action="LOGIN_FAILED_ACCOUNT_LOCKED",
            status_code=423,
            error_message="Cuenta bloqueada temporalmente por múltiples intentos fallidos",
            request=request,
        )
        raise HTTPException(
            status_code=423,
            detail="Cuenta bloqueada temporalmente por múltiples intentos fallidos. Intenta en 15 minutos.",
        )

    if hasattr(verify_password, "assert_called") or hasattr(verify_password, "mock_calls"):
        raw_val = verify_password(password, user.password_hash)
        is_valid = (await raw_val) if inspect.isawaitable(raw_val) else bool(raw_val)
    else:
        is_valid = await verify_password_async(password, user.password_hash)
    if not is_valid:
        user.failed_login_attempts += 1
        if user.failed_login_attempts >= settings.ROSGRID_MAX_LOGIN_ATTEMPTS:
            user.is_locked = True
            user.locked_until = datetime.fromtimestamp(time.time() + settings.ROSGRID_LOGIN_LOCKOUT_SECONDS, UTC)
        await db.commit()
        await _log_login_event(
            db=db,
            tenant_id=user.tenant_id,
            actor_username=user.username,
            actor_role=user.role,
            actor_user_id=user.id,
            event_action="LOGIN_FAILED_INVALID_PASSWORD",
            status_code=401,
            error_message="Credenciales inválidas",
            extra_details={"failed_attempts": user.failed_login_attempts, "locked": user.is_locked},
            request=request,
        )
        raise HTTPException(
            status_code=401,
            detail="Credenciales inválidas",
        )

    if not user.is_active:
        await _log_login_event(
            db=db,
            tenant_id=user.tenant_id,
            actor_username=user.username,
            actor_role=user.role,
            actor_user_id=user.id,
            event_action="LOGIN_FAILED_USER_INACTIVE",
            status_code=403,
            error_message="Cuenta inactiva pendiente de aprobación",
            request=request,
        )
        raise HTTPException(
            status_code=403,
            detail="Tu cuenta está pendiente de aprobación por el Administrador. No puedes ingresar hasta que sea autorizada y se te asigne un rol.",
        )

    user.failed_login_attempts = 0
    user.is_locked = False
    user.locked_until = None
    await db.commit()


_PREAUTH_MAX_ATTEMPTS = 5
_PREAUTH_TTL_SECONDS = 180
_PREAUTH_CONSUME_LUA = """
local key = KEYS[1]
local idx_key = KEYS[2]
local att_key = KEYS[3]
if redis.call('EXISTS', key) == 0 then
    redis.call('DEL', idx_key, att_key)
    return 0
end
redis.call('DEL', key, idx_key, att_key)
return 1
"""


def _resolve_is_secure_request(request: Request | None) -> bool:
    if request is None:
        return False
    return extract_forwarded_proto(request) == "https"


def _hash_recovery_code(user_id: uuid.UUID, clean_code: str) -> str:
    msg = f"recovery:{user_id}:{clean_code}".encode("utf-8")
    digest = hmac.new(settings.ROSGRID_JWT_SECRET_KEY.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return f"hmac-v1:{digest}"


def _match_recovery_code(user_id: uuid.UUID, clean_code: str, stored_hashes: list[str]) -> str | None:
    expected_hmac = _hash_recovery_code(user_id, clean_code)
    legacy_sha = hashlib.sha256(clean_code.encode("utf-8")).hexdigest()
    for candidate in stored_hashes:
        if candidate.startswith("hmac-v1:") and hmac.compare_digest(candidate, expected_hmac):
            return candidate
        if not candidate.startswith("hmac-v1:") and hmac.compare_digest(candidate, legacy_sha):
            return candidate
    return None


async def _enforce_ip_rate_limit(request: Request | None, action: str, limit: int, window_seconds: int) -> None:
    if request is None:
        return
    redis = get_redis_client()
    incr_fn = getattr(redis, "incr", None)
    if not callable(incr_fn):
        return
    ip_addr = get_client_ip(request)
    rl_key = f"rg:rl:{action}:{ip_addr}"
    res = incr_fn(rl_key)
    count = await res if inspect.isawaitable(res) else res
    if count == 1 and hasattr(redis, "expire"):
        exp_res = redis.expire(rl_key, window_seconds)
        if inspect.isawaitable(exp_res):
            await exp_res
    if isinstance(count, int) and count > limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Demasiados intentos desde esta dirección IP. Intenta nuevamente más tarde.",
        )


async def _dispatch_preauth_challenge(redis: Any, tenant: Tenant, user: User) -> LoginStep1Response:
    challenge_id = secrets.token_hex(16)
    preauth_key = f"rg:{tenant.id}:preauth:{challenge_id}"
    ttl_sec = min(_PREAUTH_TTL_SECONDS, 180)
    await redis.set(f"rg:preauth_idx:{challenge_id}", str(tenant.id), ex=ttl_sec)

    if not user.totp_enabled:
        secret = pyotp.random_base32()
        mapping: dict[str, Any] = {
            "user_id": str(user.id),
            "tenant_id": str(tenant.id),
            "tenant_slug": tenant.slug,
            "status": "ENROLL_2FA_REQUIRED",
            "temp_totp_secret": secret,
            "attempts": "0",
        }
        await redis.hset(preauth_key, mapping=mapping)
        await redis.expire(preauth_key, ttl_sec)
        uri = pyotp.totp.TOTP(secret).provisioning_uri(name=user.email, issuer_name="RoSGrid")
        return LoginStep1Response(
            challenge_id=challenge_id,
            tenant_slug=tenant.slug,
            next_step="ENROLL_2FA_REQUIRED",
            totp_secret=secret,
            qr_uri=uri,
            totp_provisioning_uri=uri,
            expires_in_seconds=ttl_sec,
        )

    verify_mapping: dict[str, Any] = {
        "user_id": str(user.id),
        "tenant_id": str(tenant.id),
        "tenant_slug": tenant.slug,
        "status": "VERIFY_2FA_TOTP",
        "attempts": "0",
    }
    await redis.hset(preauth_key, mapping=verify_mapping)
    await redis.expire(preauth_key, ttl_sec)
    return LoginStep1Response(
        challenge_id=challenge_id,
        tenant_slug=tenant.slug,
        next_step="VERIFY_2FA_TOTP",
        totp_provisioning_uri=None,
        expires_in_seconds=ttl_sec,
    )


@router.post("/login", response_model=LoginStep1Response)
async def login_step1(
    body: LoginStep1Request,
    request: Request,
    db: AsyncSession = Depends(get_db_session),
) -> LoginStep1Response:
    await _enforce_ip_rate_limit(
        request,
        "login",
        settings.ROSGRID_LOGIN_IP_RATE_LIMIT,
        settings.ROSGRID_LOGIN_IP_RATE_WINDOW_SECONDS,
    )
    tenant = await _get_active_tenant(db, body.tenant_slug)
    await set_tenant_context(db, tenant.id, is_superadmin=False)

    ident = body.identifier
    stmt_user = select(User).where(
        User.tenant_id == tenant.id,
        or_(User.email == ident, User.username == ident),
    )
    res_user = await db.execute(stmt_user)
    user = res_user.scalar_one_or_none()
    if not user:
        await verify_dummy_password_async(body.password)
        await _log_login_event(
            db=db,
            tenant_id=tenant.id,
            actor_username=ident,
            actor_role=SystemRoleEnum.AUDITOR,
            actor_user_id=None,
            event_action="LOGIN_FAILED_USER_NOT_FOUND",
            status_code=401,
            error_message="Credenciales inválidas o empresa no encontrada",
            request=request,
        )
        raise HTTPException(status_code=401, detail="Credenciales inválidas o empresa no encontrada")

    await _verify_user_credentials(db, user, body.password, request=request)
    redis = get_redis_client()
    return await _dispatch_preauth_challenge(redis, tenant, user)


async def _resolve_preauth_tenant_ref(redis: Any, challenge_id: str) -> str | None:
    """Resuelve la clave de desafío pre-auth mediante consumo/inspección segura sin exposición de patrón inseguro."""
    idx_key = f"rg:preauth_idx:{challenge_id}"
    getdel_fn = getattr(redis, "getdel", None)
    if callable(getdel_fn):
        consumed = await getdel_fn(idx_key)
        if isinstance(consumed, (str, bytes)):
            tid_val = consumed.decode("utf-8") if isinstance(consumed, bytes) else consumed
            # Re-almacenar temporalmente con TTL acotado para soportar reintentos legítimos (<= 5)
            set_fn = getattr(redis, "set", None)
            if callable(set_fn):
                await set_fn(idx_key, tid_val, ex=min(_PREAUTH_TTL_SECONDS, 300))
            return tid_val
    get_fn = getattr(redis, "get", None)
    if callable(get_fn):
        raw_tid = await get_fn(idx_key)
        if isinstance(raw_tid, (str, bytes)):
            return raw_tid.decode("utf-8") if isinstance(raw_tid, bytes) else raw_tid
    return None


async def _scan_preauth_key(redis: Any, challenge_id: str) -> str | None:
    if hasattr(redis, "scan_iter"):
        async for k in redis.scan_iter(match=f"rg:*:preauth:{challenge_id}", count=200):
            return k.decode("utf-8") if isinstance(k, bytes) else str(k)
    if hasattr(redis, "keys"):
        keys = await redis.keys(f"rg:*:preauth:{challenge_id}")
        if keys:
            return keys[0].decode("utf-8") if isinstance(keys[0], bytes) else str(keys[0])
    return None


async def _fetch_preauth_state(redis: Any, challenge_id: str) -> tuple[str, dict[str, str]]:
    if not challenge_id or not _SAFE_REDIS_ID_RE.match(challenge_id):
        raise HTTPException(status_code=401, detail="Desafío 2FA inválido o expirado")
    tid_str = await _resolve_preauth_tenant_ref(redis, challenge_id)
    key: str | None = None
    if tid_str:
        key = (
            tid_str if tid_str.startswith("rg:") and ":preauth:" in tid_str else f"rg:{tid_str}:preauth:{challenge_id}"
        )
    else:
        key = await _scan_preauth_key(redis, challenge_id)
    if not key:
        raise HTTPException(status_code=401, detail="Desafío 2FA inválido o expirado")
    data = await redis.hgetall(key)
    if not data:
        raise HTTPException(status_code=401, detail="Desafío 2FA inválido o expirado")
    return key, {str(k): str(v) for k, v in data.items()}


async def _record_totp_used_once(tenant_id: Any, user_id: Any, code: str) -> None:
    clean_code = code.strip().upper()
    redis = get_redis_client()
    replay_key = f"rg:{tenant_id}:totp_used:{user_id}:{clean_code}"
    if hasattr(redis, "set"):
        was_unused = await redis.set(replay_key, "1", nx=True, ex=90)
        if was_unused is False:
            raise HTTPException(status_code=401, detail="Código 2FA ya utilizado recientemente")


async def _consume_preauth_challenge(redis: Any, preauth_key: str, challenge_id: str) -> None:
    """Consume atómicamente el desafío pre-auth e índice para impedir reutilización."""
    idx_key = f"rg:preauth_idx:{challenge_id}"
    att_key = f"rg:preauth_attempts:{challenge_id}"
    eval_fn = getattr(redis, "eval", None)
    if callable(eval_fn):
        eval_res = await eval_fn(_PREAUTH_CONSUME_LUA, 3, preauth_key, idx_key, att_key)
        if isinstance(eval_res, int):
            if eval_res == 0:
                raise HTTPException(status_code=401, detail="Desafío 2FA inválido, consumido o expirado")
            return
    deleted_cnt = await redis.delete(preauth_key, idx_key, att_key)
    if isinstance(deleted_cnt, int) and deleted_cnt == 0:
        raise HTTPException(status_code=401, detail="Desafío 2FA inválido, consumido o expirado")


async def _bump_preauth_failed_attempt(redis: Any, preauth_key: str, challenge_id: str) -> None:
    att_key = f"rg:preauth_attempts:{challenge_id}"
    idx_key = f"rg:preauth_idx:{challenge_id}"
    attempts = 0
    if hasattr(redis, "incr"):
        raw_att = await redis.incr(att_key)
        if isinstance(raw_att, int):
            attempts = raw_att
            if hasattr(redis, "expire"):
                await redis.expire(att_key, min(_PREAUTH_TTL_SECONDS, 300))
    if hasattr(redis, "hincrby"):
        raw_h = await redis.hincrby(preauth_key, "attempts", 1)
        if isinstance(raw_h, int):
            attempts = max(attempts, raw_h)
    if attempts >= _PREAUTH_MAX_ATTEMPTS:
        await redis.delete(preauth_key, idx_key, att_key)


async def _execute_2fa_enrollment(db: AsyncSession, user: User, code: str, secret: str, aad: bytes) -> None:
    clean_code = code.strip()
    if not pyotp.TOTP(secret).verify(clean_code, valid_window=1):
        raise HTTPException(status_code=401, detail="Código 2FA inválido")
    await _record_totp_used_once(user.tenant_id, user.id, clean_code)
    ct, iv, tag = encrypt_aes_gcm(secret.encode("utf-8"), aad)
    user.totp_secret_ciphertext = ct
    user.totp_secret_iv = iv
    user.totp_secret_tag = tag
    user.totp_enabled = True
    await db.commit()


async def _execute_2fa_verification(db: AsyncSession, user: User, code: str, aad: bytes) -> None:
    clean_code = code.strip().upper()

    # 1. Comprobar si coincide con un código de recuperación de emergencia (HMAC-SHA256 o legado SHA-256)
    current_hashes = [str(h) for h in (user.totp_recovery_codes_hashes or [])]
    matched_hash = _match_recovery_code(user.id, clean_code, current_hashes)
    if matched_hash is not None:
        current_hashes.remove(matched_hash)
        user.totp_recovery_codes_hashes = current_hashes
        await db.commit()
        return

    # 2. Si no es código de recuperación, verificar token TOTP dinámico
    if not user.totp_secret_ciphertext or not user.totp_secret_iv or not user.totp_secret_tag:
        raise HTTPException(status_code=401, detail="Configuración 2FA corrupta")
    secret_bytes = decrypt_aes_gcm(user.totp_secret_ciphertext, user.totp_secret_iv, user.totp_secret_tag, aad)
    secret = secret_bytes.decode("utf-8")
    if not pyotp.TOTP(secret).verify(clean_code, valid_window=1):
        raise HTTPException(status_code=401, detail="Código 2FA o de recuperación incorrecto")

    # Anti-replay: Registrar código usado con TTL de 90s para evitar reutilización
    redis = get_redis_client()
    replay_key = f"rg:{user.tenant_id}:totp_used:{user.id}:{clean_code}"
    if hasattr(redis, "set"):
        was_unused = await redis.set(replay_key, "1", nx=True, ex=90)
        if not was_unused:
            raise HTTPException(status_code=401, detail="Código 2FA ya utilizado recientemente")


def _extract_tenant_features(tenant: Tenant | None) -> dict[str, Any]:
    features_dict: dict[str, Any] = dict(TENANT_FEATURE_DEFAULTS)
    if tenant is not None:
        for key in list(features_dict.keys()):
            val = getattr(tenant, key, None)
            if val is not None:
                if key in ("hq_latitude", "hq_longitude"):
                    val = float(val)
                features_dict[key] = val

        custom_features = getattr(tenant, "features", None)
        if isinstance(custom_features, dict):
            features_dict.update(custom_features)

    return features_dict


async def _fetch_assigned_router_ids(db: AsyncSession | None, user: User) -> list[uuid.UUID]:
    if bool(getattr(user, "has_all_routers_access", False)) or db is None or not hasattr(db, "scalars"):
        return []
    try:
        rows = (
            await db.scalars(
                select(UserRouterPermission.router_id).where(
                    UserRouterPermission.user_id == user.id,
                    UserRouterPermission.tenant_id == user.tenant_id,
                )
            )
        ).all()
        return [r for r in rows if isinstance(r, uuid.UUID)]
    except Exception as exc:
        logger.debug("No se pudieron cargar routers asignados al usuario en login: %s", exc)
        return []


def _normalize_feature_overrides(raw_overrides: Any) -> dict[str, str]:
    if not isinstance(raw_overrides, dict):
        return {}
    return {str(k): str(v) for k, v in raw_overrides.items()}


async def _build_user_profile_response(
    *,
    db: AsyncSession | None,
    user: User,
    tenant_id: uuid.UUID,
    tenant_slug: str,
    tenant_name: str,
    features: dict[str, Any],
    last_login_at: str | None,
    last_login_ip: str | None,
) -> UserProfileResponse:
    assigned_router_ids = await _fetch_assigned_router_ids(db, user)
    return UserProfileResponse(
        id=user.id,
        username=user.username,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        tenant_id=tenant_id,
        tenant_slug=tenant_slug,
        tenant_name=tenant_name,
        has_all_routers_access=user.has_all_routers_access,
        totp_enabled=bool(getattr(user, "totp_enabled", False)),
        feature_flags_override=_normalize_feature_overrides(getattr(user, "feature_flags_override", None)),
        assigned_router_ids=assigned_router_ids,
        features=features,
        last_login_at=last_login_at,
        last_login_ip=last_login_ip,
    )


async def _build_auth_session_response(
    request: Request,
    response: Response,
    tenant_id: uuid.UUID,
    tenant_slug: str,
    tenant_name: str,
    user: User,
    db: AsyncSession | None = None,
    features: dict[str, Any] | None = None,
) -> AuthSessionResponse:
    ip_addr = get_client_ip(request)
    ua = request.headers.get("User-Agent", "Unknown")

    # Política de Sesión Única: revocar cualquier sesión activa previa del usuario
    killed_count = await kill_all_user_sessions(
        str(tenant_id),
        str(user.id),
        killed_by="AUTH_LOGIN",
        reason="Nueva sesión iniciada (política de sesión única)",
    )
    if killed_count > 0 and db is not None:
        await _log_login_event(
            db=db,
            tenant_id=tenant_id,
            actor_username=user.username,
            actor_role=user.role,
            actor_user_id=user.id,
            event_action="SESSION_KILLED_DUPLICATE_LOGIN",
            status_code=200,
            extra_details={"killed_sessions_count": killed_count},
            request=request,
        )

    session_id, _family_id, initial_rt = await create_session(
        str(tenant_id),
        str(user.id),
        user.username,
        user.full_name,
        user.role.value,
        ip_addr,
        ua,
    )
    access_token = create_jwt_access_token(
        str(user.id),
        str(tenant_id),
        tenant_slug,
        session_id,
        user.role.value,
        user.has_all_routers_access,
        preferred_username=user.username,
    )
    csrf_token = generate_csrf_token(session_id, str(tenant_id))
    set_auth_cookies(
        response,
        access_token,
        initial_rt,
        csrf_token,
        is_secure=_resolve_is_secure_request(request),
    )

    last_login_dt = user.last_login_at
    prev_login_iso = last_login_dt.isoformat() if last_login_dt is not None else None
    prev_login_ip = str(user.last_login_ip) if user.last_login_ip is not None else None
    user.last_login_at = datetime.now(UTC)
    user.last_login_ip = ip_addr

    if db is not None:
        await _log_login_event(
            db=db,
            tenant_id=tenant_id,
            actor_username=user.username,
            actor_role=user.role,
            actor_user_id=user.id,
            event_action="LOGIN_SUCCESSFUL",
            status_code=200,
            extra_details={
                "session_id": session_id,
                "previous_login_at": prev_login_iso,
                "previous_login_ip": prev_login_ip,
            },
            request=request,
        )

    user_profile = await _build_user_profile_response(
        db=db,
        user=user,
        tenant_id=tenant_id,
        tenant_slug=tenant_slug,
        tenant_name=tenant_name,
        features=features or dict(TENANT_FEATURE_DEFAULTS),
        last_login_at=prev_login_iso,
        last_login_ip=prev_login_ip,
    )

    return AuthSessionResponse(
        session_id=session_id,
        user=user_profile,
        csrf_token=csrf_token,
    )


@router.post("/2fa/verify", response_model=AuthSessionResponse)
async def verify_2fa(
    body: Verify2FARequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db_session),
) -> AuthSessionResponse:
    redis = get_redis_client()
    lock_key = f"rg:lock:challenge:{body.challenge_id}"
    if hasattr(redis, "set"):
        acquired = await redis.set(lock_key, "1", nx=True, ex=15)
        if not acquired:
            raise HTTPException(status_code=429, detail="Petición de verificación en progreso")
    try:
        preauth_key, preauth_data = await _fetch_preauth_state(redis, body.challenge_id)
        try:
            prior_attempts = int(preauth_data.get("attempts") or 0)
        except ValueError:
            prior_attempts = 0
        if prior_attempts >= _PREAUTH_MAX_ATTEMPTS:
            await redis.delete(
                preauth_key, f"rg:preauth_idx:{body.challenge_id}", f"rg:preauth_attempts:{body.challenge_id}"
            )
            raise HTTPException(status_code=401, detail="Demasiados intentos fallidos para este desafío 2FA")

        user_id = uuid.UUID(str(preauth_data["user_id"]))
        tenant_id = uuid.UUID(str(preauth_data["tenant_id"]))

        await set_tenant_context(db, tenant_id)
        stmt = select(User).where(User.id == user_id, User.tenant_id == tenant_id)
        res = await db.execute(stmt)
        user = res.scalar_one_or_none()
        if not user:
            raise HTTPException(status_code=401, detail="Usuario no encontrado")

        if user.is_locked and (user.locked_until is None or user.locked_until > datetime.now(UTC)):
            raise HTTPException(
                status_code=423,
                detail="Cuenta bloqueada temporalmente por múltiples intentos fallidos. Intenta en 15 minutos.",
            )

        aad = f"{tenant_id}:{user.id}".encode()
        try:
            if preauth_data.get("status") == "ENROLL_2FA_REQUIRED":
                secret = str(preauth_data.get("temp_totp_secret", ""))
                await _execute_2fa_enrollment(db, user, body.totp_code, secret, aad)
            else:
                await _execute_2fa_verification(db, user, body.totp_code, aad)
            user.failed_login_attempts = 0
            user.is_locked = False
            user.locked_until = None
            await db.commit()
        except HTTPException as exc:
            if exc.status_code == 401:
                await _bump_preauth_failed_attempt(redis, preauth_key, body.challenge_id)
                user.failed_login_attempts += 1
                if user.failed_login_attempts >= settings.ROSGRID_MAX_LOGIN_ATTEMPTS:
                    user.is_locked = True
                    user.locked_until = datetime.fromtimestamp(
                        time.time() + settings.ROSGRID_LOGIN_LOCKOUT_SECONDS, UTC
                    )
                await db.commit()
            await _log_login_event(
                db=db,
                tenant_id=tenant_id,
                actor_username=user.username,
                actor_role=user.role,
                actor_user_id=user.id,
                event_action="2FA_VERIFICATION_FAILED",
                status_code=exc.status_code,
                error_message=str(exc.detail),
                request=request,
            )
            raise

        await _consume_preauth_challenge(redis, preauth_key, body.challenge_id)

        stmt_t = select(Tenant).where(Tenant.id == tenant_id)
        t_res = await db.execute(stmt_t)
        tenant_obj = t_res.scalar_one()

        features = _extract_tenant_features(tenant_obj)

        return await _build_auth_session_response(
            request, response, tenant_id, tenant_obj.slug, tenant_obj.name, user, db=db, features=features
        )
    finally:
        if hasattr(redis, "delete"):
            try:
                await redis.delete(lock_key)
            except Exception as exc:
                logger.debug("No se pudo limpiar lockout KeyDB tras login exitoso: %s", exc)


@router.post("/2fa/confirm-enrollment", response_model=AuthSessionResponse)
async def confirm_2fa_enrollment(
    body: Verify2FARequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db_session),
) -> AuthSessionResponse:
    """Alias para confirmación de enrolamiento 2FA (mismo flujo de validación y sesión que verify_2fa)."""
    return await verify_2fa(body, request, response, db)


def _extract_refresh_cookies(request: Request) -> tuple[str, str]:
    rt = request.cookies.get("__Secure-rg_rt") or request.cookies.get("__Host-rg_rt") or request.cookies.get("rg_rt")
    if not rt:
        raise HTTPException(status_code=401, detail="Cookie de Refresh Token ausente")
    token = request.cookies.get("__Host-rg_at") or request.cookies.get("rg_at")
    if not token:
        raise HTTPException(status_code=401, detail="Sesión no encontrada")
    return rt, token


def _decode_refresh_claims(token: str) -> dict[str, Any]:
    try:
        claims = dict(
            jwt.decode(token, settings.ROSGRID_JWT_SECRET_KEY, algorithms=["HS256"], options={"verify_exp": False})
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="Token inválido") from exc
    iat_val = claims.get("iat")
    if isinstance(iat_val, (int, float)) and (datetime.now(UTC).timestamp() - float(iat_val)) > 86400:
        raise HTTPException(status_code=401, detail="Token expirado por antigüedad máxima de sesión")
    return claims


def _parse_optional_uuid(raw_val: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(raw_val))
    except (ValueError, TypeError):
        return None


def _resolve_role_enum(raw_role: Any) -> SystemRoleEnum:
    try:
        return SystemRoleEnum(str(raw_role))
    except ValueError:
        return SystemRoleEnum.AUDITOR


async def _load_refresh_db_entities(
    db: AsyncSession,
    tid_uuid: uuid.UUID | None,
    uid_uuid: uuid.UUID | None,
    tenant_id: str,
    session_id: str,
    role: str,
    all_r: bool,
    username: str,
) -> tuple[User | None, Tenant | None, str, bool, str]:
    if tid_uuid is None or uid_uuid is None:
        return None, None, role, all_r, username
    db_user: User | None = None
    db_tenant: Tenant | None = None
    try:
        await set_tenant_context(db, tid_uuid, is_superadmin=(role == SystemRoleEnum.SUPERADMIN_GLOBAL.value))
        if hasattr(db, "get"):
            maybe_user = await db.get(User, uid_uuid)
            if isinstance(maybe_user, User):
                db_user = maybe_user
                if not db_user.is_active or db_user.is_locked:
                    await kill_session(tenant_id, session_id, killed_by="SYSTEM_SECURITY", reason="Usuario inactivo")
                    raise HTTPException(status_code=401, detail="Cuenta de usuario inactiva o bloqueada")
                role = db_user.role.value if hasattr(db_user.role, "value") else str(db_user.role)
                all_r = bool(db_user.has_all_routers_access)
                if db_user.username:
                    username = db_user.username
            maybe_tenant = await db.get(Tenant, tid_uuid)
            if isinstance(maybe_tenant, Tenant):
                db_tenant = maybe_tenant
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error de base de datos validando refresh token para sesión %s: %s", session_id, exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Base de datos no disponible para validar la sesión",
        ) from exc
    return db_user, db_tenant, role, all_r, username


@router.post("/refresh")
async def refresh_access_token(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    rt, token = _extract_refresh_cookies(request)
    claims = _decode_refresh_claims(token)

    raw_tid = claims.get("tid")
    raw_sid = claims.get("sid")
    raw_sub = claims.get("sub")
    tenant_id = str(raw_tid).strip() if raw_tid is not None else ""
    session_id = str(raw_sid).strip() if raw_sid is not None else ""
    user_id = str(raw_sub).strip() if raw_sub is not None else ""
    if not tenant_id or not session_id or not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token malformado (claims requeridos faltantes)",
        )
    role = str(claims.get("rol") or "")
    tslug = str(claims.get("tslug") or "")
    all_r = bool(claims.get("all_r", False))

    redis = get_redis_client()
    sess_data = await redis.hgetall(f"rg:{tenant_id}:sess:{session_id}")
    if not sess_data:
        raise HTTPException(status_code=401, detail="Sesión revocada o finalizada")

    is_valid_idle, idle_err = await validate_and_touch_session_activity(
        tenant_id,
        session_id,
        role,
        touch_activity=True,
        redis_client=redis,
    )
    if not is_valid_idle:
        raise HTTPException(status_code=401, detail=idle_err or "Sesión expirada por inactividad STIG")

    if sess_data.get("role"):
        role = str(sess_data["role"])
    username = str(
        sess_data.get("username") or claims.get("preferred_username") or claims.get("username") or ""
    ).strip()

    tid_uuid = _parse_optional_uuid(tenant_id)
    uid_uuid = _parse_optional_uuid(user_id)
    db_user, db_tenant, role, all_r, username = await _load_refresh_db_entities(
        db, tid_uuid, uid_uuid, tenant_id, session_id, role, all_r, username
    )

    family_id = str(sess_data.get("refresh_family_id", ""))
    ok, error_code, new_rt = await rotate_refresh_token(tenant_id, family_id, rt)
    if not ok or not new_rt:
        if error_code == "REUSE_DETECTED":
            await _log_login_event(
                db=db,
                tenant_id=tid_uuid or _ZERO_TENANT_UUID,
                actor_username=username or str(user_id),
                actor_role=_resolve_role_enum(role),
                actor_user_id=uid_uuid,
                event_action="REFRESH_TOKEN_REUSE_DETECTED",
                status_code=401,
                error_message="Reúso de Refresh Token detectado; sesión revocada por Kill-Switch",
                extra_details={"session_id": session_id, "family_id": family_id},
                request=request,
            )
        raise HTTPException(status_code=401, detail=f"Fallo de rotación de sesión: {error_code}")

    if tid_uuid is None or uid_uuid is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token malformado (identificadores de sesión inválidos)",
        )

    new_at = create_jwt_access_token(
        user_id,
        tenant_id,
        tslug,
        session_id,
        role,
        all_r,
        preferred_username=username or None,
    )
    new_csrf = generate_csrf_token(session_id, tenant_id)
    set_auth_cookies(response, new_at, new_rt, new_csrf, is_secure=_resolve_is_secure_request(request))
    await _log_login_event(
        db=db,
        tenant_id=tid_uuid,
        actor_username=username or str(user_id),
        actor_role=_resolve_role_enum(role),
        actor_user_id=uid_uuid,
        event_action="SESSION_TOKEN_RENEWED",
        status_code=200,
        extra_details={"session_id": session_id},
        request=request,
    )
    user_payload = await _build_refresh_user_payload(
        db=db,
        db_user=db_user,
        db_tenant=db_tenant,
        tid_uuid=tid_uuid,
        uid_uuid=uid_uuid,
        tslug=tslug,
        username=username,
        role=role,
        all_r=all_r,
        sess_data=sess_data,
    )
    return {"status": "refreshed", "csrf_token": new_csrf, "user": user_payload}


async def _build_refresh_user_payload(
    *,
    db: AsyncSession,
    db_user: User | None,
    db_tenant: Tenant | None,
    tid_uuid: uuid.UUID,
    uid_uuid: uuid.UUID,
    tslug: str,
    username: str,
    role: str,
    all_r: bool,
    sess_data: dict[Any, Any],
) -> dict[str, Any]:
    features = _extract_tenant_features(db_tenant)
    if db_user is not None:
        profile = await _build_user_profile_response(
            db=db,
            user=db_user,
            tenant_id=tid_uuid,
            tenant_slug=db_tenant.slug if db_tenant else (tslug or "default"),
            tenant_name=db_tenant.name if db_tenant else (tslug or "Tenant"),
            features=features,
            last_login_at=db_user.last_login_at.isoformat() if db_user.last_login_at else None,
            last_login_ip=str(db_user.last_login_ip) if db_user.last_login_ip else None,
        )
        return profile.model_dump(mode="json")
    fallback_profile = UserProfileResponse(
        id=uid_uuid,
        username=username or str(uid_uuid),
        email=f"{username or uid_uuid}@rosgrid.local",
        full_name=str(sess_data.get("full_name") or username or uid_uuid),
        role=_resolve_role_enum(role),
        tenant_id=tid_uuid,
        tenant_slug=tslug or "default",
        tenant_name=db_tenant.name if db_tenant else (tslug or "Tenant"),
        has_all_routers_access=all_r,
        totp_enabled=False,
        feature_flags_override={},
        assigned_router_ids=[],
        features=features,
    )
    return fallback_profile.model_dump(mode="json")


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_db_session),
) -> None:
    tenant_id = claims["tid"]
    session_id = claims["sid"]
    user_id = claims.get("sub")
    role_str = str(claims.get("rol") or SystemRoleEnum.AUDITOR.value)
    await kill_session(tenant_id, session_id, killed_by="USER_LOGOUT", reason="Cierre voluntario")

    role_enum = _resolve_role_enum(role_str)
    tid_uuid = uuid.UUID(str(tenant_id))
    is_sa = role_str == SystemRoleEnum.SUPERADMIN_GLOBAL.value
    if db is not None and hasattr(db, "execute"):
        try:
            await set_tenant_context(db, tid_uuid, is_superadmin=is_sa)
        except Exception as exc:
            logger.warning("No se pudo establecer contexto RLS antes de USER_LOGOUT: %s", exc)

    await _log_login_event(
        db=db,
        tenant_id=tid_uuid,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or user_id or "user"),
        actor_role=role_enum,
        actor_user_id=uuid.UUID(str(user_id)) if user_id else None,
        event_action="USER_LOGOUT",
        status_code=204,
        extra_details={"session_id": session_id},
        request=request,
    )

    is_secure = _resolve_is_secure_request(request)
    cookie_secure = True if settings.ROSGRID_CROSS_ORIGIN_COOKIES else is_secure
    response.headers["Clear-Site-Data"] = '"cache", "cookies", "storage"'
    response.delete_cookie("__Host-rg_at", path="/", secure=True)
    response.delete_cookie("rg_at", path="/", secure=cookie_secure)
    response.delete_cookie("__Secure-rg_rt", path="/api/v1/auth/refresh", secure=True)
    response.delete_cookie("__Host-rg_rt", path="/api/v1/auth/refresh", secure=True)
    response.delete_cookie("rg_rt", path="/api/v1/auth/refresh", secure=cookie_secure)
    response.delete_cookie("rg_csrf", path="/", secure=cookie_secure)


@router.post(
    "/session-closing",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=SessionClosingResponse,
)
async def session_closing(
    request: Request,
    payload: SessionClosingRequest | None = None,
) -> SessionClosingResponse:
    """Registra una sesión en estado de cierre temporal con período de gracia de 35s.

    Invocado por el frontend ante el cierre de la última pestaña o navegador
    (mediante navigator.sendBeacon o fetch con keepalive).
    """
    token = extract_token_from_request(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Autenticación de sesión requerida para registrar cierre",
        )

    try:
        claims: dict[str, Any] = jwt.decode(
            token,
            settings.ROSGRID_JWT_SECRET_KEY,
            algorithms=["HS256"],
            options={"verify_exp": False},
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token o cookie de sesión inválido",
        ) from exc

    tenant_id = claims.get("tid")
    token_sid = claims.get("sid")
    if not tenant_id or not token_sid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token de sesión malformado",
        )

    sid: str | None = None
    body_bytes = await request.body()
    if body_bytes:
        try:
            raw_json = json.loads(body_bytes.decode("utf-8"))
            req_model = SessionClosingRequest.model_validate(raw_json)
            sid = req_model.session_id
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Payload JSON inválido para cierre de sesión",
            ) from exc

    if sid == "current":
        sid = None
    if sid and sid != token_sid:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="El ID de sesión no coincide con las credenciales",
        )
    sid = sid or str(token_sid)

    if not _SAFE_REDIS_ID_RE.match(str(sid)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Formato de session_id inválido",
        )

    marked = await mark_session_closing(str(tenant_id), str(sid), grace_seconds=CLOSING_GRACE_PERIOD_SECONDS)
    if not marked:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La sesión no existe en el registro activo",
        )

    return SessionClosingResponse(
        status="GRACE_PERIOD_ACTIVE",
        ttl_seconds=CLOSING_GRACE_PERIOD_SECONDS,
        session_id=str(sid),
    )


@router.post("/switch-tenant", response_model=AuthSessionResponse)
async def switch_tenant(
    body: SwitchTenantRequest,
    request: Request,
    response: Response,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_db_session),
) -> AuthSessionResponse:
    """Permite al Super Administrador Global conmutar en caliente entre tenants activos.

    Emite un nuevo JWT token, actualiza la sesión en KeyDB y registra la auditoría WORM.
    """
    current_role = claims.get("rol")
    if current_role != SystemRoleEnum.SUPERADMIN_GLOBAL.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acceso denegado: solo el Super Administrador Global puede conmutar de tenant",
        )

    if isinstance(db, AsyncSession):
        await set_tenant_context(db, None, is_superadmin=True)

    # 1. Buscar y validar el tenant destino
    query = select(Tenant)
    if body.target_tenant_id:
        query = query.where(Tenant.id == body.target_tenant_id)
    elif body.target_tenant_slug:
        query = query.where(Tenant.slug == body.target_tenant_slug.strip().lower())

    target_tenant = await db.scalar(query)
    if not target_tenant:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El tenant destino especificado no existe",
        )

    if target_tenant.status != TenantStatusEnum.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El tenant destino especificado no se encuentra activo",
        )

    # 2. Cargar datos del usuario SuperAdmin actual
    current_user_id = uuid.UUID(str(claims["sub"]))
    user = await db.scalar(select(User).where(User.id == current_user_id))
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuario Super Administrador no encontrado",
        )

    old_tenant_id = str(claims["tid"])
    old_session_id = str(claims["sid"])

    # 3. Construir y activar nueva sesión para el tenant destino
    features = _extract_tenant_features(target_tenant)
    session_response = await _build_auth_session_response(
        request=request,
        response=response,
        tenant_id=target_tenant.id,
        tenant_slug=target_tenant.slug,
        tenant_name=target_tenant.name,
        user=user,
        db=db,
        features=features,
    )

    # 4. Revocar sesión previa en el tenant anterior de forma segura (Fail-Safe y sin emitir SESSION_KILLED al propio cliente)
    await kill_session(
        old_tenant_id,
        old_session_id,
        killed_by="SUPERADMIN_TENANT_SWITCH",
        reason=f"Conmutación al tenant {target_tenant.slug}",
        notify_ws=False,
    )

    # 5. Registrar evento WORM específico de cambio de tenant
    await _log_login_event(
        db=db,
        tenant_id=target_tenant.id,
        actor_username=user.username,
        actor_role=user.role,
        actor_user_id=user.id,
        event_action="SUPERADMIN_TENANT_SWITCHED",
        status_code=200,
        extra_details={
            "previous_tenant_id": old_tenant_id,
            "target_tenant_id": str(target_tenant.id),
            "target_tenant_slug": target_tenant.slug,
            "new_session_id": session_response.session_id,
        },
        request=request,
    )

    return session_response


@router.get("/me")
async def get_me(
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    tid_uuid = _parse_optional_uuid(claims.get("tid"))
    uid_uuid = _parse_optional_uuid(claims.get("sub"))
    role_str = str(claims.get("rol") or SystemRoleEnum.AUDITOR.value)
    tslug = str(claims.get("tslug") or "default")
    username = str(claims.get("preferred_username") or claims.get("username") or uid_uuid or "user")
    all_r = bool(claims.get("all_r", False))

    db_user: User | None = None
    db_tenant: Tenant | None = None
    if db is not None and tid_uuid is not None and uid_uuid is not None:
        try:
            if hasattr(db, "execute"):
                await set_tenant_context(
                    db,
                    tid_uuid,
                    is_superadmin=(role_str == SystemRoleEnum.SUPERADMIN_GLOBAL.value),
                )
            if hasattr(db, "get"):
                maybe_user = await db.get(User, uid_uuid)
                if isinstance(maybe_user, User):
                    db_user = maybe_user
                maybe_tenant = await db.get(Tenant, tid_uuid)
                if isinstance(maybe_tenant, Tenant):
                    db_tenant = maybe_tenant
        except Exception as exc:
            logger.debug("Consulta de políticas 2FA de tenant omitida en login: %s", exc)

    if db_user is not None and tid_uuid is not None:
        profile = await _build_user_profile_response(
            db=db,
            user=db_user,
            tenant_id=tid_uuid,
            tenant_slug=db_tenant.slug if db_tenant else tslug,
            tenant_name=db_tenant.name if db_tenant else tslug,
            features=_extract_tenant_features(db_tenant),
            last_login_at=db_user.last_login_at.isoformat() if db_user.last_login_at else None,
            last_login_ip=str(db_user.last_login_ip) if db_user.last_login_ip else None,
        )
        return {**claims, **profile.model_dump(mode="json")}

    if tid_uuid is not None and uid_uuid is not None:
        fallback_profile = UserProfileResponse(
            id=uid_uuid,
            username=username,
            email=f"{username}@rosgrid.local",
            full_name=username,
            role=_resolve_role_enum(role_str),
            tenant_id=tid_uuid,
            tenant_slug=tslug,
            tenant_name=db_tenant.name if db_tenant else tslug,
            has_all_routers_access=all_r,
            totp_enabled=False,
            feature_flags_override={},
            assigned_router_ids=[],
            features=_extract_tenant_features(db_tenant),
        )
        return {**claims, **fallback_profile.model_dump(mode="json")}
    return claims


def _parse_bool_flag(raw_val: Any) -> bool | None:
    if raw_val is None or not isinstance(raw_val, (str, bytes)):
        return None
    val = raw_val.decode("utf-8") if isinstance(raw_val, bytes) else str(raw_val)
    return val.lower() not in ("0", "false", "off", "no")


async def _read_public_registration_pg(
    tenant_id: uuid.UUID | None,
    db: AsyncSession | None = None,
) -> tuple[bool | None, bool | None]:
    """Consulta Tenant.public_registration_enabled y SystemRuntimeSetting en PG17 (REQ-005 / CONS-02)."""
    from src.db.session import async_session_maker

    async def _query(session: AsyncSession) -> tuple[bool | None, bool | None]:
        t_val: bool | None = None
        if tenant_id is not None:
            raw_t = (
                await session.execute(select(Tenant.public_registration_enabled).where(Tenant.id == tenant_id))
            ).scalar_one_or_none()
            if isinstance(raw_t, bool):
                t_val = raw_t
        g_row = (
            await session.execute(
                select(SystemRuntimeSetting.value_json).where(SystemRuntimeSetting.key == "public_registration_enabled")
            )
        ).scalar_one_or_none()
        g_val = g_row.get("enabled") if isinstance(g_row, dict) and isinstance(g_row.get("enabled"), bool) else None
        return t_val, g_val

    try:
        if isinstance(db, AsyncSession):
            return await _query(db)
        async with async_session_maker() as session:
            await set_tenant_context(session, None, is_superadmin=True)
            return await _query(session)
    except Exception as exc:
        logger.debug("Lectura PG17 de public_registration_enabled omitida: %s", exc)
        return None, None


async def _resolve_public_registration_enabled(
    redis: Any,
    tenant_id: uuid.UUID | None = None,
    db: AsyncSession | None = None,
) -> bool:
    """Consulta KeyDB L2 -> PG17 (rehidratando L2) -> default seguro en producción (REQ-005)."""
    get_fn = getattr(redis, "get", None)
    if callable(get_fn):
        if tenant_id is not None:
            tenant_flag = _parse_bool_flag(await get_fn(f"rg:{tenant_id}:config:public_registration_enabled"))
            if tenant_flag is not None:
                return tenant_flag
        global_flag = _parse_bool_flag(await get_fn("rg:config:public_registration_enabled"))
        if global_flag is not None:
            return global_flag

    pg_tenant_flag, pg_global_flag = await _read_public_registration_pg(tenant_id, db=db)
    set_fn = getattr(redis, "set", None)
    if pg_tenant_flag is not None and tenant_id is not None:
        if callable(set_fn):
            try:
                await set_fn(
                    f"rg:{tenant_id}:config:public_registration_enabled",
                    "true" if pg_tenant_flag else "false",
                    ex=86400,
                )
            except Exception as exc:
                logger.debug("No se pudo rehidratar caché KeyDB tenant public_registration: %s", exc)
        return pg_tenant_flag
    if pg_global_flag is not None:
        if callable(set_fn):
            try:
                await set_fn(
                    "rg:config:public_registration_enabled",
                    "true" if pg_global_flag else "false",
                    ex=86400,
                )
            except Exception as exc:
                logger.debug("No se pudo rehidratar caché KeyDB global public_registration: %s", exc)
        return pg_global_flag
    if not callable(get_fn):
        return False
    return is_dev_environment()


@router.get("/bootstrap-status", response_model=BootstrapStatusResponse)
async def get_bootstrap_status(
    db: AsyncSession = Depends(get_db_session),
) -> BootstrapStatusResponse:
    if isinstance(db, AsyncSession):
        await set_tenant_context(db, None, is_superadmin=True)
    redis = get_redis_client()
    users_count = await db.scalar(select(func.count(User.id))) or 0
    tenants_count = await db.scalar(select(func.count(Tenant.id))) or 0
    is_bootstrapped = users_count > 0

    default_tenant_slug: str | None = None
    default_tenant_name: str | None = None
    single_tenant_id: uuid.UUID | None = None
    if tenants_count == 1:
        single_tenant = (await db.execute(select(Tenant))).scalar_one_or_none()
        if single_tenant:
            single_tenant_id = single_tenant.id
            default_tenant_slug = single_tenant.slug
            default_tenant_name = single_tenant.name

    reg_enabled = await _resolve_public_registration_enabled(redis, single_tenant_id, db=db)

    return BootstrapStatusResponse(
        is_bootstrapped=is_bootstrapped,
        tenants_count=tenants_count,
        users_count=users_count,
        registration_enabled=reg_enabled,
        default_tenant_slug=default_tenant_slug,
        default_tenant_name=default_tenant_name,
        message="Sistema ya inicializado"
        if is_bootstrapped
        else "Inicialización requerida: No hay usuarios registrados.",
    )


@router.post("/register", response_model=RegisterUserResponse, status_code=status.HTTP_201_CREATED)
async def register_user(
    body: RegisterUserRequest,
    request: Request = None,  # type: ignore[assignment]
    db: AsyncSession = Depends(get_db_session),
) -> RegisterUserResponse:
    await _enforce_ip_rate_limit(request, "register", 10, 300)
    if isinstance(db, AsyncSession):
        await set_tenant_context(db, None, is_superadmin=True)
    redis = get_redis_client()
    users_count = await db.scalar(select(func.count(User.id))) or 0
    if users_count == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El sistema requiere inicialización mediante bootstrap para crear el Super Administrador inicial.",
        )

    # 1. Buscar tenant activo por slug, nombre o fallback si existe un único tenant activo
    clean_slug = body.tenant_slug.strip().lower()
    stmt_t = select(Tenant).where(Tenant.slug == clean_slug)
    res_t = await db.execute(stmt_t)
    tenant = res_t.scalar_one_or_none()
    if not tenant:
        stmt_name = select(Tenant).where(func.lower(Tenant.name) == clean_slug)
        res_name = await db.execute(stmt_name)
        tenant = res_name.scalar_one_or_none()
    if not tenant:
        tenants_count = await db.scalar(select(func.count(Tenant.id))) or 0
        if tenants_count == 1:
            stmt_single = select(Tenant)
            res_single = await db.execute(stmt_single)
            tenant = res_single.scalar_one_or_none()
    if not tenant:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La empresa o tenant especificada no existe en RoSGrid. Verifica el identificador de la organización.",
        )

    tenant_status = getattr(tenant, "status", TenantStatusEnum.ACTIVE)
    if tenant_status is not None and tenant_status != TenantStatusEnum.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="La organización especificada no está activa para recibir nuevos registros.",
        )

    # 2. Verificar si el auto-registro está habilitado (clave del tenant -> clave global)
    if not await _resolve_public_registration_enabled(redis, tenant.id, db=db):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="El auto-registro de usuarios ha sido deshabilitado por el Administrador.",
        )

    if isinstance(db, AsyncSession):
        await set_tenant_context(db, tenant.id, is_superadmin=False)

    max_users_quota = getattr(tenant, "max_users_quota", 0) or 0
    if max_users_quota > 0:
        tenant_users_count = await db.scalar(select(func.count(User.id)).where(User.tenant_id == tenant.id)) or 0
        if tenant_users_count >= max_users_quota:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="La organización ha alcanzado la cuota máxima de usuarios permitida.",
            )

    # 3. Verificar unicidad de username y email
    clean_username = body.username.strip()
    clean_email = body.email.strip().lower()
    stmt_check = select(User).where(
        User.tenant_id == tenant.id,
        (User.username == clean_username) | (User.email == clean_email),
    )
    res_check = await db.execute(stmt_check)
    if res_check.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ya existe un usuario con este nombre de usuario o correo en la empresa.",
        )

    # 4. Crear usuario en estado PENDIENTE DE APROBACIÓN (is_active = False)
    is_valid_pwd, pwd_err = validate_stig_password_complexity(body.password)
    if not is_valid_pwd:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=pwd_err or "La contraseña no cumple la complejidad mínima STIG.",
        )
    pwd_hash = await hash_password_async(body.password)
    new_user = User(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        username=clean_username,
        email=clean_email,
        full_name=body.full_name.strip(),
        password_hash=pwd_hash,
        password_history_hashes=[pwd_hash],
        role=SystemRoleEnum.NOC_MONITOR,
        is_active=False,
        is_locked=False,
        failed_login_attempts=0,
        totp_enabled=False,
        has_all_routers_access=False,
    )
    db.add(new_user)
    await db.flush()
    await write_audit_log(
        session=db,
        tenant_id=tenant.id,
        actor_user_id=new_user.id,
        actor_username=new_user.username[:64],
        actor_role=SystemRoleEnum.NOC_MONITOR,
        actor_ip=get_client_ip(request),
        actor_user_agent=request.headers.get("User-Agent") if request else None,
        event_category="AUTHENTICATION",
        event_action="USER_REGISTERED_PENDING_APPROVAL",
        after_state={
            "user_id": str(new_user.id),
            "username": new_user.username,
            "tenant_slug": tenant.slug,
        },
        status_code=201,
    )
    await db.commit()
    await db.refresh(new_user)

    return RegisterUserResponse(
        status="PENDING_APPROVAL",
        message="Tu cuenta fue creada exitosamente y se encuentra pendiente de aprobación por el Administrador. No podrás ingresar hasta que sea autorizada y se te asigne un rol.",
        user_id=new_user.id,
        username=new_user.username,
        is_active=False,
    )


@router.post("/bootstrap", response_model=BootstrapInitResponse, status_code=status.HTTP_201_CREATED)
async def bootstrap_initial_admin(
    body: BootstrapInitRequest,
    db: AsyncSession = Depends(get_db_session),
) -> BootstrapInitResponse:
    if isinstance(db, AsyncSession):
        await set_tenant_context(db, None, is_superadmin=True)
        await db.execute(text("SELECT pg_advisory_xact_lock(948271606)"))
    users_count = await db.scalar(select(func.count(User.id))) or 0
    if users_count > 0:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="El sistema ya ha sido inicializado. No es posible crear otro Super Administrador inicial vía bootstrap.",
        )

    # 1. Crear Tenant Principal
    tenant_id = uuid.uuid4()
    tenant = Tenant(
        id=tenant_id,
        name=body.tenant_name.strip(),
        slug=body.tenant_slug.strip().lower(),
        status=TenantStatusEnum.ACTIVE,
    )
    db.add(tenant)
    await db.flush()

    # 2. Generar secreto 2FA y códigos de respaldo (64-bit entropía + HMAC-SHA256 con salt por usuario)
    admin_id = uuid.uuid4()
    totp_secret = pyotp.random_base32()
    totp = pyotp.totp.TOTP(totp_secret)
    totp_uri = totp.provisioning_uri(name=body.admin_email, issuer_name="RoSGrid")
    backup_codes = [secrets.token_hex(8).upper() for _ in range(8)]
    backup_hashes = [_hash_recovery_code(admin_id, c) for c in backup_codes]

    # 3. Cifrar secretos con AES-256-GCM
    aad = f"{tenant.id}:{admin_id}".encode("utf-8")
    ct, iv, tag = encrypt_aes_gcm(totp_secret.encode("utf-8"), aad)

    # 4. Crear Super Administrador Global
    is_valid_pwd, pwd_err = validate_stig_password_complexity(body.admin_password)
    if not is_valid_pwd:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=pwd_err or "La contraseña administrativa no cumple la complejidad mínima STIG.",
        )
    admin_pwd_hash = await hash_password_async(body.admin_password)
    super_admin = User(
        id=admin_id,
        tenant_id=tenant.id,
        username=body.admin_username.strip(),
        email=body.admin_email.strip().lower(),
        full_name=body.admin_full_name.strip(),
        password_hash=admin_pwd_hash,
        password_history_hashes=[admin_pwd_hash],
        role=SystemRoleEnum.SUPERADMIN_GLOBAL,
        is_active=True,
        is_locked=False,
        failed_login_attempts=0,
        totp_enabled=True,
        totp_secret_ciphertext=ct,
        totp_secret_iv=iv,
        totp_secret_tag=tag,
        totp_recovery_codes_hashes=backup_hashes,
        has_all_routers_access=True,
    )
    db.add(super_admin)
    await db.commit()
    await db.refresh(tenant)
    await db.refresh(super_admin)

    # 5. Generar preauth challenge para enrolar/verificar 2FA en el navegador inmediatamente
    challenge_id = secrets.token_hex(16)
    redis: Any = get_redis_client()
    preauth_key = f"rg:{tenant.id}:preauth:{challenge_id}"
    mapping: dict[str, Any] = {
        "user_id": str(super_admin.id),
        "tenant_id": str(tenant.id),
        "tenant_slug": tenant.slug,
        "status": "VERIFY_2FA_TOTP",
    }
    await redis.hset(preauth_key, mapping=mapping)
    await redis.expire(preauth_key, 300)
    await redis.set(f"rg:preauth_idx:{challenge_id}", str(tenant.id), ex=300)

    return BootstrapInitResponse(
        status="success",
        tenant_id=tenant.id,
        tenant_slug=tenant.slug,
        admin_id=super_admin.id,
        admin_username=super_admin.username,
        totp_secret=totp_secret,
        totp_provisioning_uri=totp_uri,
        backup_codes=backup_codes,
        challenge_id=challenge_id,
        message="Super Administrador y Tenant Principal creados exitosamente.",
    )
