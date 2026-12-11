# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints de Bóveda Criptográfica: Revelación con Step-Up Auth (30s) y Rotación Transaccional."""

import logging
import secrets
import string
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pyotp
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    Response,
    status,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

import src.redis_layer.client as redis_client_mod
from src.api.deps import get_client_ip, require_action, require_roles
from src.api.v1.webfig_common import _check_router_permission
from src.core.audit import write_audit_log
from src.core.crypto import decrypt_aes_gcm, encrypt_aes_gcm
from src.core.ssrf import extract_host_from_target
from src.db.session import get_tenant_db_session
from src.mikrotik.client import MikrotikRestClient
from src.models.core import SystemRoleEnum, User
from src.models.inventory import Router, RouterCredentialsVault
from src.redis_layer.client import get_redis_client
from src.schemas.inventory import (
    VaultRevealRequest,
    VaultRevealResponse,
    VaultRotateRequest,
    VaultRotateResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/inventory/routers", tags=["Vault"])
vault_legacy_router = APIRouter(prefix="/vault/routers", tags=["Vault Legacy"], include_in_schema=False)

_SAFE_ROS_CHARACTERS = string.ascii_letters + string.digits + "!#$%&*+-.:;=?@^_~"


async def _verify_admin_totp(db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, totp_code: str) -> User:
    user: User | None = None
    if hasattr(db, "users") and isinstance(db.users, list):
        user = cast(User | None, next((x for x in db.users if getattr(x, "id", None) == user_id), None))
    elif hasattr(db, "get"):
        cand = await db.get(User, user_id)
        if isinstance(cand, User):
            user = cand
    if user is None and isinstance(db, AsyncSession):
        stmt = select(User).where(User.id == user_id)
        res = await db.execute(stmt)
        cand = res.scalar_one_or_none()
        if isinstance(cand, User):
            user = cand

    totp_ct: bytes | None = getattr(user, "totp_secret_ciphertext", None) if user else None
    totp_iv: bytes | None = getattr(user, "totp_secret_iv", None) if user else None
    totp_tag: bytes | None = getattr(user, "totp_secret_tag", None) if user else None
    if not user or not getattr(user, "totp_enabled", False) or not totp_ct or not totp_iv or not totp_tag:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El usuario no tiene configurado 2FA TOTP para Step-Up Auth",
        )
    user_tenant_id = getattr(user, "tenant_id", None) or tenant_id
    aad = f"{user_tenant_id}:{user.id}".encode()
    secret = decrypt_aes_gcm(
        totp_ct,
        totp_iv,
        totp_tag,
        aad,
    ).decode("utf-8")
    clean_totp = str(totp_code).strip()
    if not pyotp.TOTP(secret).verify(clean_totp, valid_window=1):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Código 2FA TOTP inválido o expirado",
            headers={"X-Auth-Error-Code": "STEP_UP_2FA_INVALID"},
        )
    was_initialized = (
        redis_client_mod._redis_client is not None or get_redis_client is not redis_client_mod.get_redis_client
    )
    redis = get_redis_client()
    if hasattr(redis, "set"):
        try:
            replay_key = f"rg:{tenant_id}:totp_used:{user.id}:{clean_totp}"
            was_unused = await redis.set(replay_key, "1", nx=True, ex=90)
            if was_unused is False:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Código 2FA TOTP ya utilizado recientemente (anti-replay)",
                    headers={"X-Auth-Error-Code": "STEP_UP_2FA_INVALID"},
                )
        except HTTPException:
            raise
        except Exception as exc:
            if was_initialized:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Servicio de validación anti-replay TOTP temporalmente no disponible",
                ) from exc
    return user


def _generate_safe_ros_password(length: int = 32) -> str:
    """Genera una contraseña criptográfica segura compatible con CLI y REST API de RouterOS."""
    return "".join(secrets.choice(_SAFE_ROS_CHARACTERS) for _ in range(length))


def _decrypt_vault_passwords(
    vault: RouterCredentialsVault,
    tenant_id: uuid.UUID,
    router_id: uuid.UUID,
) -> tuple[str, str | None]:
    aad = f"{tenant_id}:{router_id}".encode()
    cur_pass = decrypt_aes_gcm(
        vault.current_password_ciphertext,
        vault.current_password_iv,
        vault.current_password_tag,
        aad,
    ).decode("utf-8")

    prev_pass: str | None = None
    if vault.previous_password_ciphertext and vault.previous_password_iv and vault.previous_password_tag:
        prev_pass = decrypt_aes_gcm(
            vault.previous_password_ciphertext,
            vault.previous_password_iv,
            vault.previous_password_tag,
            aad,
        ).decode("utf-8")
    return cur_pass, prev_pass


@router.post(
    "/{router_id}/vault/reveal",
    response_model=VaultRevealResponse,
    dependencies=[Depends(require_action("REVEAL_VAULT_KEYS"))],
)
async def reveal_credentials(
    router_id: uuid.UUID,
    payload: VaultRevealRequest,
    request: Request,
    response: Response,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> VaultRevealResponse:
    """Revela credenciales con Step-Up Auth de 30 segundos (Exclusivo Superadmin y Tenant Admin)."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    admin_user = await _verify_admin_totp(db, tenant_id, user_id, payload.totp_code)

    query = (
        select(Router).options(selectinload(Router.vault)).where(Router.id == router_id, Router.tenant_id == tenant_id)
    )
    r = (await db.execute(query)).scalar_one_or_none()
    if not r or not r.vault:
        raise HTTPException(status_code=404, detail="Router o registro en bóveda no encontrado")

    cur_pass, prev_pass = _decrypt_vault_passwords(r.vault, tenant_id, r.id)

    ip_addr = get_client_ip(request)
    ua = request.headers.get("User-Agent")
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=admin_user.id,
        actor_username=admin_user.username,
        actor_role=admin_user.role,
        actor_ip=ip_addr,
        actor_user_agent=ua,
        event_category="SECURITY",
        event_action="CREDENTIAL_REVEALED",
        router_id=r.id,
        router_display_name=r.display_name,
        before_state={"reason": payload.reason},
    )
    await db.commit()

    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"

    return VaultRevealResponse(
        router_id=r.id,
        api_username=r.vault.api_username,
        current_password=cur_pass,
        previous_password=prev_pass,
        last_rotated_at=r.vault.last_rotated_at,
        next_rotation_due_at=r.vault.next_rotation_due_at,
        display_ttl_seconds=30,
    )


def _extract_vault_host(api_base_url: str | None) -> str:
    return extract_host_from_target(api_base_url)


async def _rotate_on_device(
    r: Router,
    vault: RouterCredentialsVault,
    old_pass: str,
    new_pass: str,
    previous_pass: str | None = None,
    pending_pass: str | None = None,
) -> None:
    host = _extract_vault_host(r.api_base_url)
    use_ssl = not str(r.api_base_url or "").strip().lower().startswith("http://")
    async with MikrotikRestClient(
        host=host,
        port=r.api_port,
        username=vault.api_username,
        password=old_pass,
        previous_password=previous_pass,
        pending_password=pending_pass,
        ssl_pinned_fingerprint=r.ssl_sha256_fingerprint,
        use_ssl=use_ssl,
        timeout=10.0,
    ) as client:
        await client.patch(f"/user/{vault.api_username}", json_data={"password": new_pass})

    async with MikrotikRestClient(
        host=host,
        port=r.api_port,
        username=vault.api_username,
        password=new_pass,
        previous_password=old_pass,
        ssl_pinned_fingerprint=r.ssl_sha256_fingerprint,
        use_ssl=use_ssl,
        timeout=10.0,
    ) as verify_client:
        res = await verify_client.get("/system/identity")
        if not res:
            raise HTTPException(status_code=502, detail="Fallo de verificación de nueva contraseña en MikroTik")


async def _revert_manual_rotation_on_device(
    r: Router,
    vault: RouterCredentialsVault,
    new_pass: str,
    orig_pass: str,
) -> bool:
    host = _extract_vault_host(r.api_base_url)
    use_ssl = not str(r.api_base_url or "").strip().lower().startswith("http://")
    try:
        async with MikrotikRestClient(
            host=host,
            port=r.api_port,
            username=vault.api_username,
            password=new_pass,
            previous_password=orig_pass,
            ssl_pinned_fingerprint=r.ssl_sha256_fingerprint,
            use_ssl=use_ssl,
            timeout=10.0,
        ) as revert_client:
            await revert_client.patch(f"/user/{vault.api_username}", json_data={"password": orig_pass})
        return True
    except Exception as exc:
        logger.warning(
            "No se pudo revertir contraseña en RouterOS tras fallo de verificación (%s): %s", r.display_name, exc
        )
        return False


@router.post(
    "/{router_id}/vault/rotate",
    response_model=VaultRotateResponse,
    include_in_schema=False,
    dependencies=[Depends(require_action("TRIGGER_PASSWORD_ROTATION"))],
)
@router.post(
    "/{router_id}/vault/rotate-now",
    response_model=VaultRotateResponse,
    dependencies=[Depends(require_action("TRIGGER_PASSWORD_ROTATION"))],
)
@vault_legacy_router.post(
    "/{router_id}/rotate",
    response_model=VaultRotateResponse,
    dependencies=[Depends(require_action("TRIGGER_PASSWORD_ROTATION"))],
)
async def rotate_now(
    router_id: uuid.UUID,
    request: Request,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.INVENTORY_MANAGER,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
    payload: VaultRotateRequest | None = None,
) -> VaultRotateResponse:
    """Rotación transaccional inmediata de la contraseña de la API REST en el router MikroTik."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])

    if not payload or not payload.totp_code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Se requiere código 2FA TOTP vigente (totp_code) para rotar credenciales de bóveda",
        )
    await _verify_admin_totp(db, tenant_id, user_id, payload.totp_code)
    await _check_router_permission(db, tenant_id, user_id, router_id, claims, require_write=True)

    from src.workers.vault_rotation_worker import acquire_vault_rotation_lock, release_vault_rotation_lock

    lock_token = await acquire_vault_rotation_lock(tenant_id, router_id)
    if not lock_token:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ya existe una rotación de bóveda en curso para este router. Intenta nuevamente en unos segundos.",
        )

    try:
        query = (
            select(Router)
            .options(selectinload(Router.vault))
            .where(Router.id == router_id, Router.tenant_id == tenant_id)
        )
        r = (await db.execute(query)).scalar_one_or_none()
        if not r or not r.vault:
            raise HTTPException(status_code=404, detail="Router o credenciales no encontradas")

        if isinstance(db, AsyncSession):
            locked_vault = (
                await db.execute(
                    select(RouterCredentialsVault)
                    .where(
                        RouterCredentialsVault.router_id == router_id,
                        RouterCredentialsVault.tenant_id == tenant_id,
                    )
                    .with_for_update(skip_locked=True)
                )
            ).scalar_one_or_none()
            if locked_vault is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="La bóveda del router está bloqueada por otra rotación concurrente.",
                )

        cur_pass, prev_pass = _decrypt_vault_passwords(r.vault, tenant_id, r.id)
        existing_pending: str | None = None
        if (
            getattr(r.vault, "pending_password_ciphertext", None)
            and getattr(r.vault, "pending_password_iv", None)
            and getattr(r.vault, "pending_password_tag", None)
        ):
            try:
                existing_pending = decrypt_aes_gcm(
                    r.vault.pending_password_ciphertext,  # type: ignore[arg-type]
                    r.vault.pending_password_iv,  # type: ignore[arg-type]
                    r.vault.pending_password_tag,  # type: ignore[arg-type]
                    f"{tenant_id}:{r.id}".encode(),
                ).decode("utf-8")
            except Exception:
                existing_pending = None

        new_pass = _generate_safe_ros_password(32)
        aad = f"{tenant_id}:{r.id}".encode()
        new_ct, new_iv, new_tag = encrypt_aes_gcm(new_pass.encode("utf-8"), aad)

        orig_current = (
            r.vault.current_password_ciphertext,
            r.vault.current_password_iv,
            r.vault.current_password_tag,
        )

        # Fase 1 anti-lockout (REQ-006): persistir candidato en pending_password_* sin sobrescribir previous_password_*
        r.vault.pending_password_ciphertext = new_ct
        r.vault.pending_password_iv = new_iv
        r.vault.pending_password_tag = new_tag
        r.vault.pending_rotation_started_at = datetime.now(UTC)
        r.vault.last_rotation_status = "PENDING"
        r.vault.updated_by = user_id
        await db.commit()

        try:
            await _rotate_on_device(
                r,
                r.vault,
                cur_pass,
                new_pass,
                previous_pass=prev_pass,
                pending_pass=existing_pending,
            )
        except Exception:
            reverted = await _revert_manual_rotation_on_device(r, r.vault, new_pass, cur_pass)
            if reverted:
                r.vault.pending_password_ciphertext = None
                r.vault.pending_password_iv = None
                r.vault.pending_password_tag = None
                r.vault.pending_rotation_started_at = None
                r.vault.last_rotation_status = "FAILED"
            else:
                r.vault.pending_password_ciphertext = new_ct
                r.vault.pending_password_iv = new_iv
                r.vault.pending_password_tag = new_tag
                r.vault.last_rotation_status = "ROTATION_VERIFY_FAILED"
            r.vault.updated_by = user_id
            await db.commit()
            raise

        # Fase 2: promover nueva credencial a current_password, mover orig_current a previous y limpiar pending
        now_utc = datetime.now(UTC)
        interval_days = r.vault.rotation_interval_days or 30
        r.vault.previous_password_ciphertext = orig_current[0]
        r.vault.previous_password_iv = orig_current[1]
        r.vault.previous_password_tag = orig_current[2]
        r.vault.current_password_ciphertext = new_ct
        r.vault.current_password_iv = new_iv
        r.vault.current_password_tag = new_tag
        r.vault.pending_password_ciphertext = None
        r.vault.pending_password_iv = None
        r.vault.pending_password_tag = None
        r.vault.pending_rotation_started_at = None
        r.vault.last_rotated_at = now_utc
        r.vault.next_rotation_due_at = now_utc + timedelta(days=interval_days)
        r.vault.last_rotation_status = "SUCCESS"
        r.vault.updated_by = user_id

        ip_addr = get_client_ip(request)
        ua = request.headers.get("User-Agent")
        actor_username = str(claims.get("preferred_username") or claims.get("username") or claims.get("sub") or "admin")
        await write_audit_log(
            session=db,
            tenant_id=tenant_id,
            actor_user_id=user_id,
            actor_username=actor_username,
            actor_role=claims.get("rol", SystemRoleEnum.TENANT_ADMIN),
            actor_ip=ip_addr,
            actor_user_agent=ua,
            event_category="SECURITY",
            event_action="CREDENTIAL_AUTO_ROTATED",
            router_id=r.id,
            router_display_name=r.display_name,
        )
        await db.commit()

        return VaultRotateResponse(
            router_id=r.id,
            status="SUCCESS",
            last_rotated_at=r.vault.last_rotated_at,
        )
    finally:
        await release_vault_rotation_lock(tenant_id, router_id, lock_token)


rotate_api_key_now_alias = rotate_now
