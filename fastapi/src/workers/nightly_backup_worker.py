# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Worker 3: Respaldos Nocturnos Automatizados con Deduplicación SHA-256 y Purga de Retención (30 Días)."""

import asyncio
import difflib
import hashlib
import logging
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.orm import selectinload

from src.core.config import settings
from src.core.crypto import decrypt_aes_gcm, encrypt_aes_gcm
from src.db.session import async_session_maker
from src.mikrotik.normalizers import clean_rsc_export_comments
from src.mikrotik.rsc_export import export_router_rsc
from src.mikrotik.vault_client import create_client_from_vault as _create_client_from_vault
from src.models.core import Tenant, TenantStatusEnum
from src.models.inventory import Router, RouterAdminStateEnum
from src.models.operations import RouterBackup

logger = logging.getLogger(__name__)


async def _fetch_latest_backup_ids_by_router(
    session: Any,
    router_ids: set[uuid.UUID],
) -> dict[uuid.UUID, uuid.UUID]:
    ranked_subq = (
        select(
            RouterBackup.id.label("id"),
            RouterBackup.router_id.label("router_id"),
            func.row_number()
            .over(partition_by=RouterBackup.router_id, order_by=desc(RouterBackup.created_at))
            .label("rn"),
        )
        .where(RouterBackup.router_id.in_(router_ids))
        .subquery()
    )
    latest_stmt = select(ranked_subq.c.router_id, ranked_subq.c.id).where(ranked_subq.c.rn == 1)
    res = await session.execute(latest_stmt)
    rows = res.all() if hasattr(res, "all") else []
    latest_by_router: dict[uuid.UUID, uuid.UUID] = {}
    for row in rows:
        if isinstance(row, RouterBackup):
            latest_by_router[row.router_id] = row.id
        elif isinstance(row, tuple) or (hasattr(row, "__len__") and len(row) >= 2):
            latest_by_router[row[0]] = row[1]
    if not latest_by_router and hasattr(res, "scalars"):
        for item in res.scalars().all():
            if isinstance(item, RouterBackup):
                latest_by_router[item.router_id] = item.id
            elif isinstance(item, uuid.UUID) and len(router_ids) == 1:
                latest_by_router[next(iter(router_ids))] = item
    return latest_by_router


async def _purge_expired_backups(session: Any) -> int:
    now_utc = datetime.now(UTC)
    stmt = (
        select(RouterBackup)
        .where(RouterBackup.expires_at < now_utc)
        .order_by(RouterBackup.router_id, desc(RouterBackup.created_at))
    )
    expired = (await session.execute(stmt)).scalars().all()
    if not expired:
        return 0

    router_ids = {b.router_id for b in expired}
    latest_by_router = await _fetch_latest_backup_ids_by_router(session, router_ids)

    purged = 0
    preserved_routers: set[uuid.UUID] = set()
    for b in expired:
        # Garantía inquebrantable: Conservar siempre al menos el último respaldo de cada equipo
        if b.router_id not in preserved_routers and latest_by_router.get(b.router_id) == b.id:
            preserved_routers.add(b.router_id)
            continue
        await session.delete(b)
        purged += 1

    return purged


def _compute_backup_diff_lines(latest: RouterBackup | None, cleaned_rsc: str, aad: bytes) -> tuple[int, int]:
    if latest is None:
        return 0, 0
    ct = getattr(latest, "rsc_ciphertext", None)
    iv = getattr(latest, "rsc_iv", None)
    tag = getattr(latest, "rsc_tag", None)
    if not (isinstance(ct, bytes) and isinstance(iv, bytes) and isinstance(tag, bytes)):
        return 0, 0
    try:
        old_rsc = decrypt_aes_gcm(ct, iv, tag, aad).decode("utf-8")
        old_clean = clean_rsc_export_comments(old_rsc)
        diff_lines = list(
            difflib.unified_diff(
                old_clean.splitlines(),
                cleaned_rsc.splitlines(),
                fromfile="base.rsc",
                tofile="target.rsc",
                lineterm="",
            )
        )
        added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
        return added, removed
    except Exception as exc:
        logger.debug("No se pudo calcular diff de respaldo previo: %s", exc)
        return 0, 0


async def _backup_single_router(session: Any, r: Router) -> None:
    if not r.vault:
        return
    client = _create_client_from_vault(r, r.tenant_id)
    try:
        cleaned_rsc = await export_router_rsc(client)
        rsc_hash = hashlib.sha256(cleaned_rsc.encode("utf-8")).hexdigest()
        now_utc = datetime.now(UTC)

        latest_stmt = (
            select(RouterBackup)
            .where(RouterBackup.tenant_id == r.tenant_id, RouterBackup.router_id == r.id)
            .order_by(desc(RouterBackup.created_at))
            .limit(1)
        )
        latest = (await session.execute(latest_stmt)).scalar_one_or_none()

        if latest and latest.rsc_sha256_hash == rsc_hash:
            latest.last_verified_identical_at = now_utc
            latest.expires_at = now_utc + timedelta(days=settings.ROSGRID_BACKUP_RETENTION_DAYS)
            return

        aad = f"{r.tenant_id}:{r.id}".encode()
        lines_added, lines_removed = _compute_backup_diff_lines(latest, cleaned_rsc, aad)
        ct, iv, tag = encrypt_aes_gcm(cleaned_rsc.encode("utf-8"), aad)
        ros_ver = str(r.ros_version).strip() if r.ros_version else "unknown"

        backup = RouterBackup(
            tenant_id=r.tenant_id,
            router_id=r.id,
            backup_type="AUTOMATIC_NIGHTLY",
            ros_version_at_backup=ros_ver,
            rsc_sha256_hash=rsc_hash,
            rsc_size_bytes=len(cleaned_rsc.encode("utf-8")),
            rsc_ciphertext=ct,
            rsc_iv=iv,
            rsc_tag=tag,
            diff_lines_added=lines_added,
            diff_lines_removed=lines_removed,
            parent_backup_id=latest.id if latest else None,
            created_at=now_utc,
            last_verified_identical_at=now_utc,
            expires_at=now_utc + timedelta(days=settings.ROSGRID_BACKUP_RETENTION_DAYS),
        )
        session.add(backup)
    finally:
        await client.close()


async def _backup_single_router_isolated(
    router_id: uuid.UUID,
    tenant_id: uuid.UUID,
    fallback_router: Router,
) -> None:
    from sqlalchemy.ext.asyncio import AsyncSession

    from src.db.session import set_tenant_context

    async with async_session_maker() as r_session:
        is_real = isinstance(r_session, AsyncSession)
        if is_real:
            await set_tenant_context(r_session, tenant_id, is_superadmin=False)
        reload_stmt = select(Router).options(selectinload(Router.vault)).where(Router.id == router_id)
        reloaded = (await r_session.execute(reload_stmt)).scalar_one_or_none()
        if reloaded is None and is_real:
            return
        target_router = reloaded if isinstance(reloaded, Router) else fallback_router
        try:
            await _backup_single_router(r_session, target_router)
            await r_session.commit()
        except Exception as exc:
            try:
                await r_session.rollback()
            except Exception as rb_exc:
                logger.debug("Error ejecutando rollback en nightly_backup_worker: %s", rb_exc)
            logger.error("Error en respaldo nocturno de %s: %s", target_router.display_name, exc)


async def run_nightly_backup_cycle() -> None:
    """Ejecuta el ciclo de respaldo nocturno con sesión y transacción independiente por router."""
    from sqlalchemy.ext.asyncio import AsyncSession

    from src.db.session import set_tenant_context

    logger.info("Iniciando ronda de respaldos nocturnos deduplicados...")
    async with async_session_maker() as session:
        if isinstance(session, AsyncSession):
            await set_tenant_context(session, None, is_superadmin=True)
        stmt = (
            select(Router)
            .options(selectinload(Router.vault))
            .join(Tenant, Router.tenant_id == Tenant.id)
            .where(
                Tenant.nightly_backups_enabled.is_(True),
                Tenant.status == TenantStatusEnum.ACTIVE,
                Router.admin_state == RouterAdminStateEnum.PRODUCTION,
            )
        )
        routers = (await session.execute(stmt)).scalars().all()
        targets = [(r.id, r.tenant_id, r) for r in routers]

    for r_id, t_id, fallback_r in targets:
        await _backup_single_router_isolated(r_id, t_id, fallback_r)

    async with async_session_maker() as purge_session:
        if isinstance(purge_session, AsyncSession):
            await set_tenant_context(purge_session, None, is_superadmin=True)
        purged_count = await _purge_expired_backups(purge_session)
        await purge_session.commit()
        logger.info("Ronda de respaldos completada. Respaldos purgados (> 30 días): %d", purged_count)


_NIGHTLY_BACKUP_WINDOW_HOUR_UTC = 2


def _compute_initial_backup_delay_seconds(now_utc: datetime | None = None) -> float:
    """Calcula espera inicial hasta la ventana nocturna (02:00 UTC) + jitter evitando descarga masiva al arranque."""
    now = now_utc or datetime.now(UTC)
    target = now.replace(hour=_NIGHTLY_BACKUP_WINDOW_HOUR_UTC, minute=0, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    base_delay = max(30.0, (target - now).total_seconds())
    jitter = random.uniform(30.0, 300.0)  # noqa: S311  # nosec B311
    return base_delay + jitter


async def nightly_backup_worker_loop() -> None:
    """Bucle del worker nocturno (espera ventana nocturna + jitter antes del primer ciclo y repite cada 24h)."""
    logger.info("Iniciando Worker 3: Respaldos Nocturnos y Retención...")
    initial_delay = _compute_initial_backup_delay_seconds()
    try:
        await asyncio.sleep(initial_delay)
    except asyncio.CancelledError:
        return
    while True:
        try:
            await run_nightly_backup_cycle()
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.error("Error en loop de respaldos nocturnos: %s", exc)
        await asyncio.sleep(86400.0)
