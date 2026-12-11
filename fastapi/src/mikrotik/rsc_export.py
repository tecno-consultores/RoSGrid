# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Motor de exportación de configuración RouterOS v7 (.rsc) sin dependencias HTTP/FastAPI."""

import asyncio
import ftplib  # nosec B402 - Transferencia FTP/FTPS de respaldos .rsc con cuenta de bóveda MikroTik
import hashlib
import io
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from src.core.audit import write_audit_log
from src.mikrotik.client import MikrotikRestClient
from src.mikrotik.normalizers import clean_rsc_export_comments as _canonical_clean_rsc_export_comments
from src.mikrotik.ssl_tofu import create_tofu_ssl_context

logger = logging.getLogger(__name__)


class RouterExportError(Exception):
    """Error de dominio al exportar configuración .rsc desde un router MikroTik."""

    def __init__(self, detail: str, status_code: int = 502) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def clean_rsc_export_comments(raw_text: str) -> str:
    """Delega al normalizador canónico eliminando comentarios de cabecera y salidas vacías ('[]')."""
    return _canonical_clean_rsc_export_comments(raw_text, strip_all_comments=True, trailing_newline=False)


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


async def _try_file_get_contents(client: MikrotikRestClient, file_name: str, file_id: str) -> str | None:
    if not file_id:
        return None
    try:
        get_res = await client.post("file/get", json_data={".id": file_id, "value-name": "contents"})
        if isinstance(get_res, dict) and get_res.get("ret"):
            return str(get_res["ret"])
    except Exception as get_err:
        logger.debug("file/get no devolvió contents para %s: %s", file_name, get_err)
    return None


async def _read_large_rsc_file(
    client: MikrotikRestClient,
    file_name: str,
    file_id: str,
    file_size: int,
) -> str:
    """Lee archivos .rsc mayores a 4 KB en RouterOS v7 mediante file/get o file/read por bloques."""
    direct = await _try_file_get_contents(client, file_name, file_id)
    if direct is not None:
        return direct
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


async def _query_filtered_files(client: MikrotikRestClient, target_name: str | None) -> list[dict[str, Any]] | None:
    if not target_name:
        return None
    try:
        res = await client.get(f"file?name={target_name}")
        if isinstance(res, list):
            return [f for f in res if isinstance(f, dict)]
    except Exception as err:
        logger.debug("Consulta filtrada file?name=%s falló: %s", target_name, err)
    return None


async def _query_file_print_proplist(
    client: MikrotikRestClient, target_name: str | None
) -> list[dict[str, Any]] | None:
    try:
        payload: dict[str, Any] = {".proplist": ".id,name,size,type,contents"}
        if target_name:
            payload["?name"] = target_name
        res_print = await client.post("file/print", json_data=payload)
        if isinstance(res_print, list):
            return [f for f in res_print if isinstance(f, dict)]
    except Exception as err:
        logger.debug("Consulta file/print con .proplist falló: %s", err)
    return None


async def _list_router_files_metadata_safe(
    client: MikrotikRestClient, target_name: str | None = None
) -> list[dict[str, Any]]:
    """Obtiene metadatos de archivos en RouterOS evitando corromper el JSON con 'contents' binarios (.pcap)."""
    filtered = await _query_filtered_files(client, target_name)
    if filtered is not None:
        return filtered
    proplist_res = await _query_file_print_proplist(client, target_name)
    if proplist_res is not None:
        return proplist_res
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


_POLL_BACKOFF_DELAYS: tuple[float, ...] = (0.05, 0.1, 0.2, 0.4, 0.8, 1.0, 1.5, 2.0)


def _match_expected_file(
    files: list[dict[str, Any]],
    expected_name: str,
    fname: str,
) -> dict[str, Any] | None:
    for item in files:
        if item.get("name") in (expected_name, fname):
            return item
    return files[0] if files else None


async def _fetch_file_candidate(
    client: MikrotikRestClient,
    expected_name: str,
    fname: str,
) -> dict[str, Any] | None:
    files = await _list_router_files_metadata_safe(client, expected_name)
    if not files and expected_name != fname:
        files = await _list_router_files_metadata_safe(client, fname)
    return _match_expected_file(files, expected_name, fname)


async def _wait_for_export_file_ready(
    client: MikrotikRestClient,
    fname: str,
) -> dict[str, Any] | None:
    """Espera mediante polling con backoff hasta que el .rsc generado estabilice su tamaño."""
    expected_name = fname if fname.endswith(".rsc") else f"{fname}.rsc"
    prev_size: int | None = None
    last_seen: dict[str, Any] | None = None

    for delay in _POLL_BACKOFF_DELAYS:
        tf = await _fetch_file_candidate(client, expected_name, fname)
        if tf is not None:
            last_seen = tf
            cur_size = int(tf.get("size", 0) or 0)
            if tf.get("contents") or (cur_size > 0 and prev_size == cur_size):
                return tf
            prev_size = cur_size
        await asyncio.sleep(delay)
    return last_seen


def _verify_ftps_peer_fingerprint(ftp_tls: ftplib.FTP_TLS, expected_fp: str | None) -> None:
    if not expected_fp or ftp_tls.sock is None or not hasattr(ftp_tls.sock, "getpeercert"):
        return
    der_cert = ftp_tls.sock.getpeercert(binary_form=True)
    if not isinstance(der_cert, bytes) or not der_cert:
        raise RouterExportError("El servidor FTPS no expuso certificado verificable.", status_code=502)
    actual_fp = hashlib.sha256(der_cert).hexdigest().lower()
    expected_clean = expected_fp.replace(":", "").strip().lower()
    if actual_fp != expected_clean:
        raise RouterExportError("Huella TLS de FTPS no coincide con el pin registrado (TOFU).", status_code=502)


def _download_rsc_via_ftp_sync(
    host: str,
    port: int,
    username: str,
    password: str,
    remote_name: str,
    use_ssl: bool,
    expected_fp: str | None,
) -> str:
    from src.core.config import settings

    if not use_ssl and str(getattr(settings, "ROSGRID_ENV", "")).strip().lower() == "production":
        raise RouterExportError(
            "FTP en texto claro está prohibido en producción; utilice FTPS con verificación TOFU (REQ-004).",
            status_code=400,
        )
    buf = io.BytesIO()
    ftp_tls: ftplib.FTP_TLS | None = None
    if use_ssl:
        ctx = create_tofu_ssl_context()
        ftp_tls = ftplib.FTP_TLS(context=ctx)  # nosec B321
        ftp: ftplib.FTP = ftp_tls
    else:
        ftp = ftplib.FTP()  # nosec B321
    try:
        ftp.connect(host=host, port=port, timeout=15.0)
        if ftp_tls is not None:
            if hasattr(ftp_tls, "auth"):
                ftp_tls.auth()
            _verify_ftps_peer_fingerprint(ftp_tls, expected_fp)
        ftp.login(user=username, passwd=password)
        if ftp_tls is not None and hasattr(ftp_tls, "prot_p"):
            ftp_tls.prot_p()
        ftp.retrbinary(f"RETR {remote_name}", buf.write)
        return buf.getvalue().decode("utf-8", errors="replace")
    finally:
        try:
            ftp.quit()
        except Exception as quit_exc:
            logger.debug("Fallback ftp.close() tras fallo en ftp.quit() (%s): %s", host, quit_exc)
            ftp.close()


async def _download_rsc_via_ftp(
    client: MikrotikRestClient,
    remote_name: str,
    ftp_port: int = 21,
) -> str | None:
    host = getattr(client, "host", None)
    username = getattr(client, "username", None)
    password = getattr(client, "password", None)
    if not (
        isinstance(host, str)
        and host
        and isinstance(username, str)
        and username
        and isinstance(password, str)
        and password
    ):
        return None
    use_ssl = bool(getattr(client, "use_ssl", True))
    expected_fp = getattr(client, "ssl_pinned_fingerprint", None)
    fp_str = expected_fp if isinstance(expected_fp, str) else None
    try:
        return await asyncio.to_thread(
            _download_rsc_via_ftp_sync,
            host,
            ftp_port,
            username,
            password,
            remote_name,
            use_ssl,
            fp_str,
        )
    except RouterExportError:
        raise
    except Exception as exc:
        logger.debug("Descarga FTP/FTPS de '%s' no completada (%s); evaluando respaldo REST.", remote_name, exc)
        return None


async def _read_and_cleanup_rsc_file(
    client: MikrotikRestClient,
    fname: str,
    *,
    ftp_port: int = 21,
    prefetched_file: dict[str, Any] | None = None,
) -> str:
    """Lee el contenido del archivo temporal .rsc en RouterOS (FTP/FTPS o REST) y lo elimina."""
    expected_name = fname if fname.endswith(".rsc") else f"{fname}.rsc"
    tf = prefetched_file
    if tf is None:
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
        ftp_text = await _download_rsc_via_ftp(client, file_name, ftp_port=ftp_port)
        raw_text = ftp_text if ftp_text else await _read_large_rsc_file(client, file_name, file_id, file_size)
    if file_id:
        try:
            await client.delete(f"file/{file_id}")
        except Exception as del_err:
            logger.debug("Error eliminando archivo temporal en router: %s", del_err)
    await _cleanup_stale_rosgrid_bk_files(client, exclude_name=expected_name)
    return raw_text


async def _try_self_heal_group_ftp_policy(client: MikrotikRestClient, group_obj: dict[str, Any]) -> bool:
    """Deshabilitado por seguridad (D5): prohibido escalar privilegios modificando /user/group."""
    _ = client, group_obj
    return False


async def _resolve_user_group_ftp_status(client: MikrotikRestClient) -> tuple[str, bool]:
    """Determina el grupo del usuario API actual y si ya posee la política 'ftp' sin mutar /user/group."""
    users = await client.get("user")
    groups = await client.get("user/group")
    if not isinstance(users, list) or not isinstance(groups, list):
        return ("rosgrid-api-group", False)

    group_name = next(
        (
            str(u.get("group") or "rosgrid-api-group")
            for u in users
            if isinstance(u, dict) and u.get("name") == client.username
        ),
        "rosgrid-api-group",
    )

    for g in groups:
        if isinstance(g, dict) and g.get("name") == group_name:
            tokens = [t.strip() for t in str(g.get("policy", "")).split(",") if t.strip()]
            has_ftp = "ftp" in tokens and "!ftp" not in tokens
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
        except Exception as synth_exc:
            logger.debug("Sección REST %s omitida en síntesis .rsc: %s", endpoint, synth_exc)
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
    """Prohibido por D5: nunca crear usuarios efímeros (group=full) para exportar .rsc."""
    _ = client, group_name, fname
    raise RouterExportError(
        detail="La creación de usuarios efímeros para respaldo está prohibida por política de seguridad (D5).",
        status_code=502,
    )


async def _check_ftp_service_status(client: MikrotikRestClient) -> tuple[bool, int]:
    """Verifica si /ip/service ftp está habilitado en RouterOS y retorna su puerto."""
    try:
        services = await client.get("ip/service")
    except Exception as exc:
        logger.debug("No se pudo consultar /ip/service en %s; asumiendo FTP puerto 21: %s", client.host, exc)
        return True, 21
    if not isinstance(services, list) or not services:
        return True, 21
    for svc in services:
        if isinstance(svc, dict) and svc.get("name") == "ftp":
            disabled = svc.get("disabled") in (True, "true", "yes")
            port_raw = svc.get("port", 21)
            port = int(port_raw) if str(port_raw).isdigit() else 21
            return (not disabled), port
    return False, 21


async def _write_rsc_audit_on_session(
    session: Any,
    tenant_id: uuid.UUID,
    safe_actor: str,
    event_action: str,
    safe_rid: uuid.UUID | None,
    router_display_name: str | None,
    error_message: str,
) -> None:
    from src.models.core import SystemRoleEnum

    await write_audit_log(
        session=session,
        tenant_id=tenant_id,
        actor_username=safe_actor,
        actor_role=SystemRoleEnum.SERVICE_ACCOUNT.value,
        actor_ip="127.0.0.1",
        event_category="BACKUP_EXPORT",
        event_action=event_action,
        router_id=safe_rid,
        router_display_name=router_display_name,
        status_code=502,
        error_message=error_message,
    )


async def _emit_rsc_worm_event(
    client: MikrotikRestClient,
    *,
    event_action: str,
    error_message: str,
    db: Any = None,
    router_id: uuid.UUID | None = None,
    router_display_name: str | None = None,
    actor_username: str | None = None,
) -> None:
    """Registra evento de auditoría WORM cuando falta policy=ftp o /ip/service ftp está deshabilitado."""
    logger.error("WORM_AUDIT_EVENT [%s]: %s", event_action, error_message)
    eff_tid = getattr(client, "tenant_id", None)
    if not isinstance(eff_tid, uuid.UUID):
        return
    eff_rid = router_id or getattr(client, "router_id", None)
    safe_rid = eff_rid if isinstance(eff_rid, uuid.UUID) else None
    cli_user = getattr(client, "username", None)
    safe_actor = actor_username or (cli_user if isinstance(cli_user, str) and cli_user else "system:backup")
    try:
        if db is not None:
            await _write_rsc_audit_on_session(
                db, eff_tid, safe_actor, event_action, safe_rid, router_display_name, error_message
            )
            return
        from src.db.session import async_session_maker, set_tenant_context

        async with async_session_maker() as session:
            await set_tenant_context(session, eff_tid, is_superadmin=False)
            await _write_rsc_audit_on_session(
                session, eff_tid, safe_actor, event_action, safe_rid, router_display_name, error_message
            )
            await session.commit()
    except Exception as audit_exc:
        logger.warning("No se pudo persistir evento WORM en sesión para %s: %s", event_action, audit_exc)


async def _try_fallback_rsc_export(
    client: MikrotikRestClient,
    fname: str,
    *,
    ephemeral_exporter: Callable[[MikrotikRestClient, str, str], Awaitable[str]] | None = None,
) -> tuple[str, str | None]:
    """Diagnostica ausencia de política 'ftp' sin escalar privilegios ni crear usuarios efímeros."""
    _ = fname, ephemeral_exporter
    try:
        group_name, has_ftp = await _resolve_user_group_ftp_status(client)
    except Exception as exc:
        logger.debug("No se pudo verificar política 'ftp' del grupo en %s: %s", client.host, exc)
        return ("", None)

    if not has_ftp:
        detail_msg = (
            f"El grupo '{group_name}' del usuario '{client.username}' en MikroTik no tiene la política 'ftp'. "
            f"Ejecute en el router: /user group set {group_name} policy=api,rest-api,read,write,ftp,test,reboot,policy,sensitive"
        )
        return ("", detail_msg)
    return ("", None)


async def _try_direct_rsc_export(client: MikrotikRestClient) -> str:
    try:
        raw_res = await client.post("export", json_data={"terse": "false"})
        return _extract_raw_rsc_text(raw_res)
    except Exception as fallback_exc:
        logger.debug("Fallo en fallback directo de export: %s", fallback_exc)
        return ""


async def _export_via_file_and_poll(
    client: MikrotikRestClient,
    fname: str,
    ftp_port: int,
    ephemeral_exporter: Callable[[MikrotikRestClient, str, str], Awaitable[str]] | None,
) -> tuple[str, str | None]:
    try:
        await client.post("export", json_data={"file": fname})
        ready_file = await _wait_for_export_file_ready(client, fname)
        raw_text = await _read_and_cleanup_rsc_file(
            client,
            fname,
            ftp_port=ftp_port,
            prefetched_file=ready_file,
        )
        return raw_text, None
    except RouterExportError:
        raise
    except Exception as exc:
        logger.warning("Fallo al exportar via archivo en router: %s", exc)
        if "not enough permissions" in str(exc).lower():
            return await _try_fallback_rsc_export(client, fname, ephemeral_exporter=ephemeral_exporter)
        return "", None


async def export_router_rsc(
    client: MikrotikRestClient,
    *,
    cleaner: Callable[[str], str] | None = None,
    ephemeral_exporter: Callable[[MikrotikRestClient, str, str], Awaitable[str]] | None = None,
    db: Any = None,
    router_id: uuid.UUID | None = None,
    router_display_name: str | None = None,
    actor_username: str | None = None,
) -> str:
    """Exporta configuración completa usando cuenta de servicio del Vault (policy=ftp) vía FTP/FTPS."""
    ftp_enabled, ftp_port = await _check_ftp_service_status(client)
    if not ftp_enabled:
        msg = (
            "El servicio /ip/service ftp está deshabilitado en el router MikroTik. "
            "Habilítelo (/ip service enable ftp) o verifique acceso FTP/FTPS de la cuenta de bóveda."
        )
        await _emit_rsc_worm_event(
            client,
            event_action="RSC_EXPORT_FTP_SERVICE_DISABLED",
            error_message=msg,
            db=db,
            router_id=router_id,
            router_display_name=router_display_name,
            actor_username=actor_username,
        )
        raise RouterExportError(detail=msg, status_code=502)

    fname = f"rosgrid_bk_{uuid.uuid4().hex[:8]}"
    raw_text, custom_error_detail = await _export_via_file_and_poll(client, fname, ftp_port, ephemeral_exporter)
    if not raw_text and not custom_error_detail:
        raw_text = await _try_direct_rsc_export(client)

    clean_fn = cleaner or clean_rsc_export_comments
    cleaned = clean_fn(raw_text)
    if not cleaned:
        detail = (
            custom_error_detail
            or "El router no devolvió configuración o no tiene permisos de exportación (requiere política 'ftp' en MikroTik)."
        )
        event_act = "RSC_EXPORT_MISSING_FTP_POLICY" if custom_error_detail else "RSC_EXPORT_FAILED"
        await _emit_rsc_worm_event(
            client,
            event_action=event_act,
            error_message=detail,
            db=db,
            router_id=router_id,
            router_display_name=router_display_name,
            actor_username=actor_username,
        )
        raise RouterExportError(detail=detail, status_code=502)
    return cleaned
