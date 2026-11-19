# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Worker 4: Rotación Automática Transaccional de Credenciales API de la Bóveda Criptográfica."""

import asyncio
import logging
import secrets
import string
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.core.audit import write_audit_log
from src.core.crypto import decrypt_aes_gcm, encrypt_aes_gcm
from src.db.session import async_session_maker
from src.mikrotik.vault_client import create_client_from_vault as _create_client_from_vault
from src.models.inventory import Router, RouterCredentialsVault

logger = logging.getLogger(__name__)

_SAFE_ROS_CHARACTERS = string.ascii_letters + string.digits + "!#$%&*+-.:;=?@^_~"


def _generate_safe_password() -> str:
    return "".join(secrets.choice(_SAFE_ROS_CHARACTERS) for _ in range(32))


def _resolve_old_password(client: Any, vault: RouterCredentialsVault, router_obj: Router) -> str:
    raw = getattr(client, "password", None)
    if isinstance(raw, str) and raw:
        return raw
    ct = getattr(vault, "current_password_ciphertext", None)
    iv = getattr(vault, "current_password_iv", None)
    tag = getattr(vault, "current_password_tag", None)
    if isinstance(ct, bytes) and isinstance(iv, bytes) and isinstance(tag, bytes):
        try:
            aad = f"{router_obj.tenant_id}:{router_obj.id}".encode()
            return decrypt_aes_gcm(ct, iv, tag, aad).decode("utf-8")
        except Exception:
            return ""
    return ""


async def _revert_router_password(
    client: Any,
    api_username: str,
    new_password: str,
    old_password: str,
    display_name: str,
) -> None:
    """Intenta restaurar la contraseña anterior en RouterOS si falló el commit en PostgreSQL."""
    if not old_password:
        return
    try:
        client.password = new_password
        client.previous_password = old_password
        await client.patch(f"user/{api_username}", {"password": old_password})
        logger.warning("Contraseña revertida exitosamente en RouterOS %s tras fallo de commit", display_name)
    except Exception as rev_exc:
        logger.error("No se pudo revertir contraseña en RouterOS %s tras fallo de commit: %s", display_name, rev_exc)


async def _rotate_single_vault(
    session: Any,
    vault: RouterCredentialsVault,
    router_obj: Router,
) -> None:
    now_utc = datetime.now(UTC)
    new_password = _generate_safe_password()
    client = _create_client_from_vault(router_obj, router_obj.tenant_id)
    old_password = _resolve_old_password(client, vault, router_obj)
    ros_password_updated = False

    try:
        # 1. Modificar contraseña en el usuario de RouterOS
        await client.patch(f"user/{vault.api_username}", {"password": new_password})
        ros_password_updated = True

        # 2. Respaldar actual como previa y cifrar nueva contraseña
        aad = f"{router_obj.tenant_id}:{router_obj.id}".encode()
        ct, iv, tag = encrypt_aes_gcm(new_password.encode("utf-8"), aad)

        vault.previous_password_ciphertext = vault.current_password_ciphertext
        vault.previous_password_iv = vault.current_password_iv
        vault.previous_password_tag = vault.current_password_tag

        vault.current_password_ciphertext = ct
        vault.current_password_iv = iv
        vault.current_password_tag = tag

        vault.last_rotated_at = now_utc
        interval = vault.rotation_interval_days or 30
        vault.next_rotation_due_at = now_utc + timedelta(days=interval)
        vault.last_rotation_status = "SUCCESS"

        await write_audit_log(
            session=session,
            tenant_id=router_obj.tenant_id,
            actor_username="system:vault_worker",
            actor_role="SUPERADMIN_GLOBAL",
            actor_ip="127.0.0.1",
            event_category="VAULT",
            event_action="VAULT_ROTATION_AUTOMATED",
            router_id=router_obj.id,
            router_display_name=router_obj.display_name,
            status_code=200,
        )
        await session.commit()
    except Exception as exc:
        logger.error("Fallo al rotar contraseña en MikroTik %s: %s", router_obj.display_name, exc)
        if ros_password_updated:
            await _revert_router_password(
                client, vault.api_username, new_password, old_password, router_obj.display_name
            )
        try:
            await session.rollback()
        except Exception:
            pass
        vault.last_rotation_status = "FAILED"
        try:
            await session.commit()
        except Exception:
            pass
    finally:
        await client.close()


async def run_vault_rotation_cycle() -> None:
    """Busca credenciales vencidas y ejecuta cada rotación en una AsyncSession independiente."""
    from src.db.session import set_tenant_context

    now_utc = datetime.now(UTC)
    async with async_session_maker() as session:
        if type(session) is AsyncSession:
            await set_tenant_context(session, None, is_superadmin=True)
        stmt = (
            select(RouterCredentialsVault)
            .options(selectinload(RouterCredentialsVault.router))
            .where(
                RouterCredentialsVault.auto_rotate_enabled.is_(True),
                RouterCredentialsVault.next_rotation_due_at <= now_utc,
            )
        )
        vaults = (await session.execute(stmt)).scalars().all()
        targets = [(v.router_id, v.router.tenant_id, v) for v in vaults if v.router]

    for router_id, tenant_id, fallback_vault in targets:
        async with async_session_maker() as v_session:
            if type(v_session) is AsyncSession:
                await set_tenant_context(v_session, tenant_id, is_superadmin=False)
            reload_stmt = (
                select(RouterCredentialsVault)
                .options(selectinload(RouterCredentialsVault.router))
                .where(RouterCredentialsVault.router_id == router_id)
            )
            reloaded = (await v_session.execute(reload_stmt)).scalar_one_or_none()
            target_vault = reloaded if reloaded is not None else fallback_vault
            target_router = getattr(target_vault, "router", None)
            if target_router is not None:
                await _rotate_single_vault(v_session, target_vault, target_router)


async def vault_rotation_worker_loop() -> None:
    """Bucle del worker de rotación periódica de bóveda (cada 10 minutos)."""
    logger.info("Iniciando Worker 4: Rotación Automática Transaccional de Bóveda...")
    while True:
        try:
            await run_vault_rotation_cycle()
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.error("Error en loop de rotación de bóveda: %s", exc)
        await asyncio.sleep(600.0)
