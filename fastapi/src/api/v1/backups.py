# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Motor de Respaldos RouterOS v7 (.rsc/.backup), Deduplicación SHA-256 y Comparador Diff estilo Git."""

import asyncio
import difflib
import hashlib
import logging
import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import require_action, require_roles
from src.api.v1.webfig_common import _check_router_permission, get_router_and_client
from src.core.audit import write_audit_log
from src.core.crypto import decrypt_aes_gcm, encrypt_aes_gcm
from src.db.session import get_tenant_db_session
from src.mikrotik.client import MikrotikRestClient
from src.models.core import SystemRoleEnum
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

_ALLOWED_BACKUP_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L3,
    SystemRoleEnum.SUPPORT_L2,
    SystemRoleEnum.INVENTORY_MANAGER,
    SystemRoleEnum.AUDITOR,
)

_TRIGGER_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L3,
    SystemRoleEnum.SUPPORT_L2,
    SystemRoleEnum.INVENTORY_MANAGER,
)


_EMPTY_EXPORT_HASHES = frozenset(
    {
        hashlib.sha256(b"[]").hexdigest(),
        hashlib.sha256(b"{}").hexdigest(),
        hashlib.sha256(b"").hexdigest(),
    }
)


def clean_rsc_export_comments(raw_text: str) -> str:
    """Elimina comentarios de cabecera con timestamps volátiles de RouterOS y descarta salidas vacías ('[]')."""
    lines = [line for line in raw_text.splitlines() if not line.strip().startswith("#")]
    cleaned = "\n".join(lines).strip()
    return "" if cleaned in ("[]", "{}") else cleaned


def _extract_raw_rsc_text(export_res: Any) -> str:
    if isinstance(export_res, str):
        return "" if export_res.strip() in ("[]", "{}") else export_res
    if isinstance(export_res, list):
        parts = [str(item.get("data", item)) if isinstance(item, dict) else str(item) for item in export_res if item]
        return "\n".join(p for p in parts if p.strip() not in ("[]", "{}"))
    if isinstance(export_res, dict):
        val = str(export_res.get("ret", export_res.get("detail", "")))
        return "" if val.strip() in ("[]", "{}") else val
    return ""


async def _read_large_rsc_file(
    client: MikrotikRestClient,
    file_name: str,
    file_id: str,
    file_size: int,
) -> str:
    """Lee archivos .rsc mayores a 4 KB en RouterOS v7 mediante file/get o file/read por bloques."""
    if file_id:
        try:
            get_res = await client.post("file/get", json_data={".id": file_id, "value-name": "contents"})
            if isinstance(get_res, dict) and get_res.get("ret"):
                return str(get_res["ret"])
        except Exception as get_err:
            logger.debug("file/get no devolvió contents para %s: %s", file_name, get_err)
    chunks: list[str] = []
    offset = 0
    chunk_size = 32768
    target_size = max(file_size, 1)
    while offset < target_size:
        try:
            read_res = await client.post(
                "file/read",
                json_data={"file": file_name, "offset": offset, "chunk-size": chunk_size},
            )
        except Exception as read_err:
            logger.debug("Fallo en file/read (%s offset=%d): %s", file_name, offset, read_err)
            break
        part = _extract_raw_rsc_text(read_res)
        if not part:
            break
        chunks.append(part)
        offset += chunk_size
        if len(part.encode("utf-8")) < chunk_size:
            break
    return "".join(chunks)


async def _list_router_files_metadata_safe(
    client: MikrotikRestClient, target_name: str | None = None
) -> list[dict[str, Any]]:
    """Obtiene metadatos de archivos en RouterOS evitando corromper el JSON con 'contents' binarios (.pcap)."""
    if target_name:
        try:
            res = await client.get(f"file?name={target_name}")
            if isinstance(res, list):
                return [f for f in res if isinstance(f, dict)]
        except Exception as err:
            logger.debug("Consulta filtrada file?name=%s falló: %s", target_name, err)

    try:
        payload: dict[str, Any] = {".proplist": ".id,name,size,type,contents"}
        if target_name:
            payload["?name"] = target_name
        res_print = await client.post("file/print", json_data=payload)
        if isinstance(res_print, list):
            return [f for f in res_print if isinstance(f, dict)]
    except Exception as err:
        logger.debug("Consulta file/print con .proplist falló: %s", err)

    try:
        raw_files = await client.get("file")
        if isinstance(raw_files, list):
            files_list = [f for f in raw_files if isinstance(f, dict)]
            if target_name:
                return [f for f in files_list if f.get("name") in (target_name, f"{target_name}.rsc")]
            return files_list
    except Exception as err:
        logger.debug("Consulta general file falló: %s", err)
    return []


async def _cleanup_stale_rosgrid_bk_files(client: MikrotikRestClient, exclude_name: str | None = None) -> None:
    """Elimina archivos temporales rosgrid_bk_*.rsc huérfanos en flash usando solo metadatos sin 'contents'."""
    try:
        res = await client.post("file/print", json_data={".proplist": ".id,name"})
        if not isinstance(res, list):
            return
        for item in res:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "")
            fid = str(item.get(".id") or "")
            if fid and name.startswith("rosgrid_bk_") and name.endswith(".rsc") and name != exclude_name:
                await client.delete(f"file/{fid}")
    except Exception as err:
        logger.debug("Omitida limpieza de rosgrid_bk_*.rsc residuales: %s", err)


async def _read_and_cleanup_rsc_file(client: MikrotikRestClient, fname: str) -> str:
    """Lee el contenido del archivo temporal .rsc en RouterOS (filtrando por nombre para evitar binarios .pcap) y lo elimina."""
    expected_name = fname if fname.endswith(".rsc") else f"{fname}.rsc"
    target_files = await _list_router_files_metadata_safe(client, expected_name)
    if not target_files and expected_name != fname:
        target_files = await _list_router_files_metadata_safe(client, fname)
    if not target_files:
        return ""

    tf = target_files[0]
    raw_text = str(tf.get("contents", "") or "")
    file_id = str(tf.get(".id", "") or "")
    if not raw_text:
        file_name = str(tf.get("name") or expected_name)
        file_size = int(tf.get("size", 0) or 0)
        raw_text = await _read_large_rsc_file(client, file_name, file_id, file_size)
    if file_id:
        try:
            await client.delete(f"file/{file_id}")
        except Exception as del_err:
            logger.debug("Error eliminando archivo temporal en router: %s", del_err)
    await _cleanup_stale_rosgrid_bk_files(client, exclude_name=expected_name)
    return raw_text


async def _try_self_heal_group_ftp_policy(client: MikrotikRestClient, group_obj: dict[str, Any]) -> bool:
    """Auto-habilita la política 'ftp' en el grupo API cuando el usuario posee permiso 'policy' e ID de grupo."""
    gid = group_obj.get(".id")
    tokens = [t.strip() for t in str(group_obj.get("policy", "")).split(",") if t.strip()]
    if not gid or "policy" not in tokens or "!policy" in tokens:
        return False
    new_tokens = [t for t in tokens if t not in ("!ftp", "ftp")] + ["ftp"]
    try:
        await client.patch(f"user/group/{gid}", json_data={"policy": ",".join(new_tokens)})
        return True
    except Exception as heal_err:
        logger.debug("No se pudo auto-habilitar política ftp en grupo %s: %s", group_obj.get("name"), heal_err)
        return False


async def _resolve_user_group_ftp_status(client: MikrotikRestClient) -> tuple[str, bool]:
    """Determina el grupo del usuario API actual y si el grupo ya posee (o puede auto-reparar) la política 'ftp'."""
    users = await client.get("user")
    groups = await client.get("user/group")
    if not isinstance(users, list) or not isinstance(groups, list):
        return ("rosgrid-api-group", False)

    group_name = "rosgrid-api-group"
    for u in users:
        if isinstance(u, dict) and u.get("name") == client.username:
            group_name = str(u.get("group") or group_name)
            break

    for g in groups:
        if isinstance(g, dict) and g.get("name") == group_name:
            tokens = [t.strip() for t in str(g.get("policy", "")).split(",") if t.strip()]
            has_ftp = "ftp" in tokens and "!ftp" not in tokens
            if not has_ftp:
                has_ftp = await _try_self_heal_group_ftp_policy(client, g)
            return (group_name, has_ftp)
    return (group_name, False)


_REST_SYNTHESIS_SECTIONS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("interface/bridge", "/interface bridge", ("name", "vlan-filtering", "protocol-mode", "comment")),
    ("interface/vlan", "/interface vlan", ("name", "vlan-id", "interface", "comment")),
    ("ip/pool", "/ip pool", ("name", "ranges", "comment")),
    ("ip/address", "/ip address", ("address", "interface", "network", "disabled", "comment")),
    ("ip/dhcp-server", "/ip dhcp-server", ("name", "interface", "address-pool", "disabled")),
    ("ip/dhcp-server/network", "/ip dhcp-server network", ("address", "gateway", "dns-server", "comment")),
    ("ip/route", "/ip route", ("dst-address", "gateway", "distance", "comment")),
    (
        "ip/firewall/filter",
        "/ip firewall filter",
        (
            "chain",
            "action",
            "protocol",
            "src-address",
            "dst-address",
            "dst-port",
            "in-interface",
            "out-interface",
            "comment",
            "disabled",
        ),
    ),
    (
        "ip/firewall/nat",
        "/ip firewall nat",
        ("chain", "action", "src-address", "dst-address", "out-interface", "to-addresses", "comment", "disabled"),
    ),
    ("system/logging", "/system logging", ("topics", "action", "prefix", "disabled")),
)


def _format_rsc_section_rows(header: str, rows: list[Any], keys: tuple[str, ...]) -> list[str]:
    valid_rows = [r for r in rows if isinstance(r, dict) and r.get("dynamic") != "true"]
    if not valid_rows:
        return []
    out = [header]
    for row in valid_rows:
        pairs = [
            f'{k}="{row[k]}"' if " " in str(row[k]) else f"{k}={row[k]}" for k in keys if row.get(k) not in (None, "")
        ]
        if pairs:
            out.append("add " + " ".join(pairs))
    return out if len(out) > 1 else []


async def _synthesize_rsc_from_rest(client: MikrotikRestClient) -> str:
    """Reconstruye un respaldo .rsc determinista vía REST cuando el usuario carece de permisos 'ftp' y 'policy'."""
    sections: list[str] = []
    for endpoint, header, keys in _REST_SYNTHESIS_SECTIONS:
        try:
            rows = await client.get(endpoint)
        except Exception:
            continue
        if isinstance(rows, list):
            sec_lines = _format_rsc_section_rows(header, rows, keys)
            if sec_lines:
                sections.extend(sec_lines)
    return "\n".join(sections)


async def _export_via_fresh_ephemeral_session(
    client: MikrotikRestClient,
    group_name: str,
    fname: str,
) -> str:
    """Ejecuta export abriendo una sesión efímera limpia cuando RouterOS retiene permisos viejos en caché (10m)."""
    tmp_user = f"_rg_bk_{uuid.uuid4().hex[:6]}"
    tmp_pass = f"RgBk!{uuid.uuid4().hex[:12]}9a"
    uid: str | None = None
    try:
        created = await client.post(
            "user/add",
            json_data={
                "name": tmp_user,
                "password": tmp_pass,
                "group": group_name,
                "comment": "RoSGrid Ephemeral Backup",
            },
        )
        uid = created.get("ret") if isinstance(created, dict) else None
        tmp_client = MikrotikRestClient(
            host=client.host,
            port=client.port,
            username=tmp_user,
            password=tmp_pass,
            ssl_pinned_fingerprint=client.ssl_pinned_fingerprint,
            timeout=client.timeout,
        )
        try:
            await tmp_client.post("export", json_data={"file": fname, "show-sensitive": "false"})
            await asyncio.sleep(1.0)
            return await _read_and_cleanup_rsc_file(tmp_client, fname)
        finally:
            await tmp_client.close()
    except Exception as eph_err:
        logger.warning("No se pudo ejecutar bypass de sesión efímera para backup: %s", eph_err)
        return ""
    finally:
        if uid:
            try:
                await client.delete(f"user/{uid}")
            except Exception as cleanup_err:
                logger.debug("Error limpiando usuario efímero de backup: %s", cleanup_err)


async def _try_fallback_rsc_export(client: MikrotikRestClient, fname: str) -> tuple[str, str | None]:
    """Intenta recuperar el export vía sesión fresca o síntesis REST si el grupo carece de 'ftp'."""
    try:
        group_name, has_ftp = await _resolve_user_group_ftp_status(client)
    except Exception:
        return ("", None)

    if has_ftp:
        raw_text = await _export_via_fresh_ephemeral_session(client, group_name, fname)
        if raw_text:
            return (raw_text, None)

    synth_text = await _synthesize_rsc_from_rest(client)
    if synth_text:
        return (synth_text, None)

    detail_msg = (
        f"El grupo '{group_name}' del usuario '{client.username}' en MikroTik no tiene la política 'ftp'. "
        f"Ejecute en el router: /user group set {group_name} policy=api,rest-api,read,write,ftp,test,reboot,policy,sensitive"
    )
    return ("", detail_msg)


async def export_router_rsc(client: MikrotikRestClient) -> str:
    """Exporta configuración completa del router leyendo el archivo temporal .rsc y limpiándolo."""
    fname = f"rosgrid_bk_{uuid.uuid4().hex[:8]}"
    raw_text = ""
    custom_error_detail: str | None = None
    try:
        await client.post("export", json_data={"file": fname, "show-sensitive": "false"})
        await asyncio.sleep(1.0)
        raw_text = await _read_and_cleanup_rsc_file(client, fname)
    except Exception as exc:
        logger.warning("Fallo al exportar via archivo en router: %s", exc)
        if "not enough permissions" in str(exc).lower():
            raw_text, custom_error_detail = await _try_fallback_rsc_export(client, fname)

    if not raw_text and not custom_error_detail:
        try:
            raw_res = await client.post("export", json_data={"terse": "false", "show-sensitive": "false"})
            raw_text = _extract_raw_rsc_text(raw_res)
        except Exception as fallback_exc:
            logger.debug("Fallo en fallback directo de export: %s", fallback_exc)

    cleaned = clean_rsc_export_comments(raw_text)
    if not cleaned:
        raise HTTPException(
            status_code=502,
            detail=custom_error_detail
            or "El router no devolvió configuración o no tiene permisos de exportación (requiere política 'ftp' en MikroTik).",
        )
    return cleaned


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


# ============================================================================
# ENDPOINTS
# ============================================================================


@router.get(
    "",
    response_model=BackupListResponse,
    dependencies=[Depends(require_action("MANUAL_BACKUP_DIFF_GIT", allow_read_only=True))],
)
async def list_backups(
    router_id: uuid.UUID,
    claims: dict[str, Any] = Depends(require_roles(*_ALLOWED_BACKUP_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> BackupListResponse:
    """Historial de respaldos del router con ventana de retención de 30 días."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    await _check_router_permission(db, tenant_id, user_id, router_id, claims, require_write=False)
    stmt = (
        select(RouterBackup)
        .where(RouterBackup.tenant_id == tenant_id, RouterBackup.router_id == router_id)
        .order_by(desc(RouterBackup.created_at))
    )
    records = (await db.execute(stmt)).scalars().all()

    valid_records: list[RouterBackup] = []
    purged_corrupt = False
    for r in records:
        if r.rsc_sha256_hash in _EMPTY_EXPORT_HASHES or r.rsc_size_bytes <= 2:
            await db.delete(r)
            purged_corrupt = True
        else:
            valid_records.append(r)
    if purged_corrupt:
        await db.commit()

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
    cleaned_rsc = await export_router_rsc(client)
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
    await db.commit()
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
    dependencies=[Depends(require_action("MANUAL_BACKUP_DIFF_GIT"))],
)
async def trigger_backup(
    router_id: uuid.UUID,
    request: Request,
    claims: dict[str, Any] = Depends(require_roles(*_TRIGGER_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> BackupTriggerResponse:
    """Dispara un respaldo manual inmediato (.rsc) con deduplicación por SHA-256."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    actor_username = str(claims.get("preferred_username", "operator"))
    actor_role = str(claims.get("rol", SystemRoleEnum.SUPPORT_L3.value))
    actor_ip = request.client.host if request.client else "127.0.0.1"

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
    dependencies=[Depends(require_action("MANUAL_BACKUP_DIFF_GIT"))],
)
async def trigger_batch_backups(
    body: BatchBackupTriggerRequest,
    request: Request,
    claims: dict[str, Any] = Depends(require_roles(*_TRIGGER_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> BatchBackupTriggerResponse:
    """Dispara respaldos .rsc simultáneos sobre una selección de múltiples routers con deduplicación SHA-256."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    actor_username = str(claims.get("preferred_username", "operator"))
    actor_role = str(claims.get("rol", SystemRoleEnum.SUPPORT_L3.value))
    actor_ip = request.client.host if request.client else "127.0.0.1"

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


@router.get(
    "/diff",
    response_model=BackupGitDiffResponse,
    dependencies=[Depends(require_action("MANUAL_BACKUP_DIFF_GIT", allow_read_only=True))],
)
async def get_backup_diff(
    router_id: uuid.UUID,
    base_backup_id: uuid.UUID = Query(...),
    target_backup_id: str = Query(...),
    claims: dict[str, Any] = Depends(require_roles(*_ALLOWED_BACKUP_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> BackupGitDiffResponse:
    """Comparador visual de configuraciones estilo Git (unified_diff) entre dos respaldos o contra LIVE."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    await _check_router_permission(db, tenant_id, user_id, router_id, claims, require_write=False)
    base_backup = await db.get(RouterBackup, base_backup_id)
    if not base_backup or base_backup.tenant_id != tenant_id or base_backup.router_id != router_id:
        raise HTTPException(status_code=404, detail="Respaldo base no encontrado")

    base_rsc = clean_rsc_export_comments(_decrypt_backup_rsc(base_backup, tenant_id))

    if target_backup_id.upper() == "LIVE":
        _, client = await get_router_and_client(router_id, claims, db)
        try:
            target_rsc = await export_router_rsc(client)
        except Exception:
            target_rsc = ""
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


@router.get(
    "/{backup_id}/download",
    dependencies=[Depends(require_action("MANUAL_BACKUP_DIFF_GIT", allow_read_only=True))],
)
async def download_backup_file(
    router_id: uuid.UUID,
    backup_id: uuid.UUID,
    format: str = Query("rsc", pattern="^(rsc|backup)$"),
    claims: dict[str, Any] = Depends(require_roles(*_ALLOWED_BACKUP_ROLES)),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Response:
    """Descarga el respaldo (.rsc descifrado en texto plano o .backup binario)."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])
    await _check_router_permission(db, tenant_id, user_id, router_id, claims, require_write=False)
    backup = await db.get(RouterBackup, backup_id)
    if not backup or backup.tenant_id != tenant_id or backup.router_id != router_id:
        raise HTTPException(status_code=404, detail="Respaldo no encontrado")

    if format == "backup":
        if not backup.binary_backup_file_path or not os.path.exists(backup.binary_backup_file_path):
            raise HTTPException(
                status_code=400,
                detail="Este punto de restauración solo contiene el script de configuración .rsc. No existe archivo binario .backup nativo para este punto.",
            )
        with open(backup.binary_backup_file_path, "rb") as f:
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
