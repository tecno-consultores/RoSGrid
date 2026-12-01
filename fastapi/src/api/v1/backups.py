# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Motor de Respaldos RouterOS v7 (.rsc/.backup), Deduplicación SHA-256 y Comparador Diff estilo Git."""

import difflib
import hashlib
import logging
import os
import tempfile
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import (
    commit_or_handle_integrity,
    flush_or_handle_integrity,
    get_client_ip,
    require_action,
)
from src.api.v1.webfig_common import _check_router_permission, get_router_and_client
from src.core.audit import write_audit_log
from src.core.config import settings
from src.core.crypto import decrypt_aes_gcm, encrypt_aes_gcm
from src.db.session import get_tenant_db_session
from src.mikrotik.client import MikrotikRestClient
from src.mikrotik.rsc_export import (
    _REST_SYNTHESIS_SECTIONS,
    RouterExportError,
    _cleanup_stale_rosgrid_bk_files,
    _export_via_fresh_ephemeral_session,
    _extract_raw_rsc_text,
    _format_rsc_section_rows,
    _list_router_files_metadata_safe,
    _read_and_cleanup_rsc_file,
    _read_large_rsc_file,
    _resolve_user_group_ftp_status,
    _synthesize_rsc_from_rest,
    _try_fallback_rsc_export,
    _try_self_heal_group_ftp_policy,
    clean_rsc_export_comments,
)
from src.mikrotik.rsc_export import (
    export_router_rsc as _rsc_export_router_rsc,
)
from src.models.core import SystemRoleEnum
from src.models.inventory import Router
from src.models.operations import RouterBackup
from src.schemas.backups import (
    BackupDiffHunk,
    BackupGitDiffResponse,
    BackupItemResponse,
    BackupListResponse,
    BackupTriggerResponse,
    BatchBackupRouterResult,
    BatchBackupTriggerRequest,
    BatchBackupTriggerResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/routers/{router_id}/backups", tags=["Backups & Diff"])
batch_backups_router = APIRouter(prefix="/backups", tags=["Backups & Diff"])

_EMPTY_EXPORT_HASHES = frozenset(
    {
        hashlib.sha256(b"[]").hexdigest(),
        hashlib.sha256(b"{}").hexdigest(),
        hashlib.sha256(b"").hexdigest(),
    }
)

__all__ = [
    "RouterExportError",
    "_REST_SYNTHESIS_SECTIONS",
    "_cleanup_stale_rosgrid_bk_files",
    "_export_via_fresh_ephemeral_session",
    "_extract_raw_rsc_text",
    "_format_rsc_section_rows",
    "_list_router_files_metadata_safe",
    "_read_and_cleanup_rsc_file",
    "_read_large_rsc_file",
    "_resolve_user_group_ftp_status",
    "_synthesize_rsc_from_rest",
    "_try_fallback_rsc_export",
    "_try_self_heal_group_ftp_policy",
    "clean_rsc_export_comments",
    "export_router_rsc",
]


async def export_router_rsc(client: MikrotikRestClient) -> str:
    """Exporta configuración completa del router traduciendo RouterExportError a HTTP 502."""
    try:
        return await _rsc_export_router_rsc(
            client,
            cleaner=clean_rsc_export_comments,
            ephemeral_exporter=_export_via_fresh_ephemeral_session,
        )
    except RouterExportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


def _compute_diff_stats(base_lines: list[str], target_lines: list[str]) -> tuple[int, int, list[str]]:
    diff_gen = list(
        difflib.unified_diff(
            base_lines,
            target_lines,
            fromfile="base.rsc",
            tofile="target.rsc",
            lineterm="",
        )
    )
    added = sum(1 for line in diff_gen if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in diff_gen if line.startswith("-") and not line.startswith("---"))
    return added, removed, diff_gen


def _build_side_by_side_hunks(diff_lines: list[str]) -> list[BackupDiffHunk]:
    hunks: list[BackupDiffHunk] = []
    current_sec = ""
    for line in diff_lines:
        if line.startswith("@@") or line.startswith("---") or line.startswith("+++"):
            continue
        if line.startswith("/"):
            current_sec = line.strip()
        elif line.startswith("+"):
            hunks.append(BackupDiffHunk(section_header=current_sec, change_type="ADDED", new_text=line[1:].strip()))
        elif line.startswith("-"):
            hunks.append(BackupDiffHunk(section_header=current_sec, change_type="REMOVED", old_text=line[1:].strip()))
    return hunks


def _decrypt_backup_rsc(backup: RouterBackup, tenant_id: uuid.UUID) -> str:
    aad = f"{tenant_id}:{backup.router_id}".encode()
    decrypted_bytes = decrypt_aes_gcm(backup.rsc_ciphertext, backup.rsc_iv, backup.rsc_tag, aad)
    return decrypted_bytes.decode("utf-8")


async def _ensure_router_exists_in_tenant(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    router_id: uuid.UUID,
) -> None:
    stmt_router = select(Router.id).where(Router.id == router_id, Router.tenant_id == tenant_id)
    if (await db.execute(stmt_router)).scalar_one_or_none() is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router no encontrado")


# ============================================================================
# ENDPOINTS
# ============================================================================


@router.get("", response_model=BackupListResponse)
async def list_backups(
    router_id: uuid.UUID,
    claims: dict[str, Any] = Depends(require_action("MANUAL_BACKUP_DIFF_GIT", allow_read_only=True)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> BackupListResponse:
    """Historial de respaldos del router con ventana de retención de 30 días (solo lectura)."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    await _check_router_permission(db, tenant_id, user_id, router_id, claims, require_write=False)
    await _ensure_router_exists_in_tenant(db, tenant_id, router_id)
    stmt = (
        select(RouterBackup)
        .where(RouterBackup.tenant_id == tenant_id, RouterBackup.router_id == router_id)
        .order_by(desc(RouterBackup.created_at))
    )
    records = (await db.execute(stmt)).scalars().all()

    valid_records = [r for r in records if r.rsc_sha256_hash not in _EMPTY_EXPORT_HASHES and r.rsc_size_bytes > 2]

    items = [
        BackupItemResponse(
            id=r.id,
            backup_type=r.backup_type,
            ros_version_at_backup=r.ros_version_at_backup,
            rsc_sha256_hash=r.rsc_sha256_hash,
            rsc_size_bytes=r.rsc_size_bytes,
            diff_lines_added=r.diff_lines_added,
            diff_lines_removed=r.diff_lines_removed,
            parent_backup_id=r.parent_backup_id,
            has_binary_backup=r.binary_backup_file_path is not None,
            created_at=r.created_at,
            last_verified_identical_at=r.last_verified_identical_at,
            expires_at=r.expires_at,
        )
        for r in valid_records
    ]
    return BackupListResponse(router_id=router_id, retention_days=30, items=items)


@asynccontextmanager
async def _managed_client(client: Any) -> AsyncIterator[Any]:
    if isinstance(client, MikrotikRestClient):
        async with client as active:
            yield active
        return
    try:
        yield client
    finally:
        close_fn = getattr(client, "close", None)
        if callable(close_fn):
            await close_fn()


async def _execute_router_backup_core(
    router_id: uuid.UUID,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    actor_username: str,
    actor_role: str,
    actor_ip: str,
    claims: dict[str, Any],
    db: AsyncSession,
) -> tuple[Any, BackupTriggerResponse]:
    """Ejecuta la exportación .rsc, deduplicación SHA-256, cifrado AES-GCM y registro WORM para un router."""
    router_obj, client = await get_router_and_client(
        router_id, claims, db, require_write=True, required_perm_flag="can_trigger_backup"
    )
    async with _managed_client(client) as active_client:
        cleaned_rsc = await export_router_rsc(active_client)
    rsc_hash = hashlib.sha256(cleaned_rsc.encode("utf-8")).hexdigest()
    now_utc = datetime.now(UTC)

    latest_stmt = (
        select(RouterBackup)
        .where(RouterBackup.tenant_id == tenant_id, RouterBackup.router_id == router_id)
        .order_by(desc(RouterBackup.created_at))
        .limit(1)
    )
    latest_backup = (await db.execute(latest_stmt)).scalar_one_or_none()

    if latest_backup and latest_backup.rsc_sha256_hash == rsc_hash:
        latest_backup.last_verified_identical_at = now_utc
        await db.commit()
        return router_obj, BackupTriggerResponse(
            status="IDENTICAL_SKIPPED_DEDUPLICATED",
            backup_id=latest_backup.id,
            rsc_sha256_hash=rsc_hash,
            message="Configuración idéntica al último respaldo. Se deduplica sin generar almacenamiento redundante.",
        )

    lines_added, lines_removed = 0, 0
    if latest_backup:
        old_text = clean_rsc_export_comments(_decrypt_backup_rsc(latest_backup, tenant_id))
        lines_added, lines_removed, _ = _compute_diff_stats(old_text.splitlines(), cleaned_rsc.splitlines())

    aad = f"{tenant_id}:{router_id}".encode()
    ct, iv, tag = encrypt_aes_gcm(cleaned_rsc.encode("utf-8"), aad)

    new_backup = RouterBackup(
        tenant_id=tenant_id,
        router_id=router_id,
        backup_type="MANUAL_OPERATOR",
        ros_version_at_backup=router_obj.ros_version or "7.16",
        rsc_sha256_hash=rsc_hash,
        rsc_size_bytes=len(cleaned_rsc.encode("utf-8")),
        rsc_ciphertext=ct,
        rsc_iv=iv,
        rsc_tag=tag,
        diff_lines_added=lines_added,
        diff_lines_removed=lines_removed,
        parent_backup_id=latest_backup.id if latest_backup else None,
        triggered_by=user_id,
        created_at=now_utc,
        last_verified_identical_at=now_utc,
        expires_at=now_utc + timedelta(days=30),
    )
    db.add(new_backup)
    await flush_or_handle_integrity(
        db,
        fk_detail="Referencia de router inválida al registrar respaldo",
    )

    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_username=actor_username,
        actor_role=actor_role,
        actor_ip=actor_ip,
        event_category="BACKUPS",
        event_action="ROUTER_BACKUP_CREATED",
        actor_user_id=user_id,
        router_id=router_id,
        router_display_name=router_obj.display_name,
        after_state={"rsc_sha256_hash": rsc_hash, "lines_added": lines_added, "lines_removed": lines_removed},
        status_code=201,
    )
    await commit_or_handle_integrity(
        db,
        fk_detail="Referencia de router inválida al registrar respaldo",
    )
    await db.refresh(new_backup)

    return router_obj, BackupTriggerResponse(
        status="CREATED",
        backup_id=new_backup.id,
        rsc_sha256_hash=rsc_hash,
        message="Respaldo cifrado generado y guardado exitosamente.",
    )


@router.post(
    "/trigger",
    response_model=BackupTriggerResponse,
)
async def trigger_backup(
    router_id: uuid.UUID,
    request: Request,
    claims: dict[str, Any] = Depends(require_action("MANUAL_BACKUP_DIFF_GIT")),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> BackupTriggerResponse:
    """Dispara un respaldo manual inmediato (.rsc) con deduplicación por SHA-256."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    actor_username = str(claims.get("preferred_username") or claims.get("username") or "operator")
    actor_role = str(claims.get("rol", SystemRoleEnum.SUPPORT_L3.value))
    actor_ip = get_client_ip(request)

    _, trigger_resp = await _execute_router_backup_core(
        router_id=router_id,
        tenant_id=tenant_id,
        user_id=user_id,
        actor_username=actor_username,
        actor_role=actor_role,
        actor_ip=actor_ip,
        claims=claims,
        db=db,
    )
    return trigger_resp


@batch_backups_router.post(
    "/batch-trigger",
    response_model=BatchBackupTriggerResponse,
)
async def trigger_batch_backups(
    body: BatchBackupTriggerRequest,
    request: Request,
    claims: dict[str, Any] = Depends(require_action("MANUAL_BACKUP_DIFF_GIT")),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> BatchBackupTriggerResponse:
    """Dispara respaldos .rsc simultáneos sobre una selección de múltiples routers con deduplicación SHA-256."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    actor_username = str(claims.get("preferred_username") or claims.get("username") or "operator")
    actor_role = str(claims.get("rol", SystemRoleEnum.SUPPORT_L3.value))
    actor_ip = get_client_ip(request)

    unique_ids = list(dict.fromkeys(body.router_ids))
    results: list[BatchBackupRouterResult] = []
    created_count = 0
    deduplicated_count = 0
    failed_count = 0

    for r_id in unique_ids:
        try:
            r_obj, trig_res = await _execute_router_backup_core(
                router_id=r_id,
                tenant_id=tenant_id,
                user_id=user_id,
                actor_username=actor_username,
                actor_role=actor_role,
                actor_ip=actor_ip,
                claims=claims,
                db=db,
            )
            if trig_res.status == "CREATED":
                created_count += 1
            else:
                deduplicated_count += 1
            results.append(
                BatchBackupRouterResult(
                    router_id=r_id,
                    display_name=getattr(r_obj, "display_name", str(r_id)),
                    ip_address=getattr(r_obj, "ip_address", None),
                    status=trig_res.status,
                    backup_id=trig_res.backup_id,
                    rsc_sha256_hash=trig_res.rsc_sha256_hash,
                    message=trig_res.message,
                )
            )
        except HTTPException as http_exc:
            failed_count += 1
            results.append(
                BatchBackupRouterResult(
                    router_id=r_id,
                    display_name=str(r_id)[:8],
                    status="FAILED",
                    message=str(http_exc.detail),
                )
            )
        except Exception as exc:
            logger.warning("Fallo exportando respaldo batch para router %s: %s", r_id, exc)
            failed_count += 1
            results.append(
                BatchBackupRouterResult(
                    router_id=r_id,
                    display_name=str(r_id)[:8],
                    status="FAILED",
                    message=str(exc) or "Error de conexión al exportar respaldo.",
                )
            )

    return BatchBackupTriggerResponse(
        total_requested=len(unique_ids),
        created_count=created_count,
        deduplicated_count=deduplicated_count,
        failed_count=failed_count,
        results=results,
    )


def _resolve_confined_backup_path(raw_path: str) -> str:
    """Valida y resuelve la ruta de un archivo binario .backup confinado al directorio autorizado."""
    if not raw_path or "\x00" in raw_path:
        raise HTTPException(
            status_code=403,
            detail="Ruta de respaldo binario inválida o fuera del directorio permitido",
        )
    if os.path.islink(raw_path):
        raise HTTPException(status_code=403, detail="No se permiten enlaces simbólicos para respaldos binarios")

    real_path = os.path.realpath(raw_path)
    allowed_bases = [os.path.realpath(os.environ.get("ROSGRID_BACKUPS_DIR", "/var/lib/rosgrid/backups"))]
    env = settings.ROSGRID_ENV.strip().lower()
    if env in {"test", "qa"} or env.startswith(("test_", "qa_")):
        allowed_bases.append(os.path.realpath(tempfile.gettempdir()))

    in_allowed_dir = False
    for base in allowed_bases:
        try:
            if os.path.commonpath([base, real_path]) == base and real_path != base:
                in_allowed_dir = True
                break
        except ValueError:
            continue

    if not in_allowed_dir or not real_path.endswith(".backup"):
        raise HTTPException(status_code=403, detail="Ruta de respaldo binario fuera del directorio permitido")
    return real_path


@router.get("/diff", response_model=BackupGitDiffResponse)
async def get_backup_diff(
    router_id: uuid.UUID,
    base_backup_id: uuid.UUID = Query(...),
    target_backup_id: str = Query(...),
    claims: dict[str, Any] = Depends(require_action("MANUAL_BACKUP_DIFF_GIT", allow_read_only=True)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> BackupGitDiffResponse:
    """Comparador visual de configuraciones estilo Git (unified_diff) entre dos respaldos o contra LIVE."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    await _check_router_permission(db, tenant_id, user_id, router_id, claims, require_write=False)
    await _ensure_router_exists_in_tenant(db, tenant_id, router_id)
    base_backup = await db.get(RouterBackup, base_backup_id)
    if not base_backup or base_backup.tenant_id != tenant_id or base_backup.router_id != router_id:
        raise HTTPException(status_code=404, detail="Respaldo base no encontrado")

    base_rsc = clean_rsc_export_comments(_decrypt_backup_rsc(base_backup, tenant_id))

    if target_backup_id.upper() == "LIVE":
        _, client = await get_router_and_client(router_id, claims, db)
        try:
            async with _managed_client(client) as active_client:
                target_rsc = await export_router_rsc(active_client)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"No se pudo obtener la configuración LIVE del router para comparar: {exc}",
            ) from exc
        target_created_at = datetime.now(UTC).isoformat()
    else:
        try:
            target_uuid = uuid.UUID(target_backup_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="target_backup_id debe ser un UUID o 'LIVE'") from exc
        target_backup = await db.get(RouterBackup, target_uuid)
        if not target_backup or target_backup.tenant_id != tenant_id or target_backup.router_id != router_id:
            raise HTTPException(status_code=404, detail="Respaldo objetivo no encontrado")
        target_rsc = clean_rsc_export_comments(_decrypt_backup_rsc(target_backup, tenant_id))
        target_created_at = target_backup.created_at.isoformat()

    added, removed, diff_lines = _compute_diff_stats(base_rsc.splitlines(), target_rsc.splitlines())
    hunks = _build_side_by_side_hunks(diff_lines)

    return BackupGitDiffResponse(
        router_id=router_id,
        base_backup_id=str(base_backup.id),
        base_created_at=base_backup.created_at.isoformat(),
        target_backup_id=target_backup_id,
        target_created_at=target_created_at,
        lines_added=added,
        lines_removed=removed,
        unified_diff_text="\n".join(diff_lines),
        side_by_side_hunks=hunks,
        base_content=base_rsc,
        target_content=target_rsc,
    )


@router.get("/{backup_id}/download")
async def download_backup_file(
    router_id: uuid.UUID,
    backup_id: uuid.UUID,
    format: str = Query("rsc", pattern="^(rsc|backup)$"),
    claims: dict[str, Any] = Depends(require_action("MANUAL_BACKUP_DIFF_GIT", allow_read_only=True)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Response:
    """Descarga el respaldo (.rsc descifrado en texto plano o .backup binario)."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    await _check_router_permission(db, tenant_id, user_id, router_id, claims, require_write=False)
    await _ensure_router_exists_in_tenant(db, tenant_id, router_id)
    backup = await db.get(RouterBackup, backup_id)
    if not backup or backup.tenant_id != tenant_id or backup.router_id != router_id:
        raise HTTPException(status_code=404, detail="Respaldo no encontrado")

    if format == "backup":
        if not backup.binary_backup_file_path:
            raise HTTPException(
                status_code=400,
                detail="Este punto de restauración solo contiene el script de configuración .rsc. No existe archivo binario .backup nativo para este punto.",
            )
        safe_bin_path = _resolve_confined_backup_path(backup.binary_backup_file_path)
        if not os.path.isfile(safe_bin_path):
            raise HTTPException(
                status_code=400,
                detail="Este punto de restauración solo contiene el script de configuración .rsc. No existe archivo binario .backup nativo para este punto.",
            )
        with open(safe_bin_path, "rb") as f:
            bin_data = f.read()
        fname = f"rosgrid-backup-{router_id}-{str(backup.id)[:8]}.backup"
        return Response(
            content=bin_data,
            media_type="application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )

    rsc_text = clean_rsc_export_comments(_decrypt_backup_rsc(backup, tenant_id))
    fname = f"rosgrid-backup-{router_id}-{str(backup.id)[:8]}.rsc"
    return Response(
        content=rsc_text,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )
