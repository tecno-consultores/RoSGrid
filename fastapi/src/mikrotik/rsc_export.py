# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Motor de exportación de configuración RouterOS v7 (.rsc) sin dependencias HTTP/FastAPI."""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from src.mikrotik.client import MikrotikRestClient

logger = logging.getLogger(__name__)


class RouterExportError(Exception):
    """Error de dominio al exportar configuración .rsc desde un router MikroTik."""

    def __init__(self, detail: str, status_code: int = 502) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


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


async def _try_fallback_rsc_export(
    client: MikrotikRestClient,
    fname: str,
    *,
    ephemeral_exporter: Callable[[MikrotikRestClient, str, str], Awaitable[str]] | None = None,
) -> tuple[str, str | None]:
    """Intenta recuperar el export vía sesión fresca o síntesis REST si el grupo carece de 'ftp'."""
    try:
        group_name, has_ftp = await _resolve_user_group_ftp_status(client)
    except Exception:
        return ("", None)

    exporter = ephemeral_exporter or _export_via_fresh_ephemeral_session
    if has_ftp:
        raw_text = await exporter(client, group_name, fname)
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


async def _try_direct_rsc_export(client: MikrotikRestClient) -> str:
    try:
        raw_res = await client.post("export", json_data={"terse": "false", "show-sensitive": "false"})
        return _extract_raw_rsc_text(raw_res)
    except Exception as fallback_exc:
        logger.debug("Fallo en fallback directo de export: %s", fallback_exc)
        return ""


async def export_router_rsc(
    client: MikrotikRestClient,
    *,
    cleaner: Callable[[str], str] | None = None,
    ephemeral_exporter: Callable[[MikrotikRestClient, str, str], Awaitable[str]] | None = None,
) -> str:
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
            raw_text, custom_error_detail = await _try_fallback_rsc_export(
                client,
                fname,
                ephemeral_exporter=ephemeral_exporter,
            )

    if not raw_text and not custom_error_detail:
        raw_text = await _try_direct_rsc_export(client)

    clean_fn = cleaner or clean_rsc_export_comments
    cleaned = clean_fn(raw_text)
    if not cleaned:
        raise RouterExportError(
            detail=custom_error_detail
            or "El router no devolvió configuración o no tiene permisos de exportación (requiere política 'ftp' en MikroTik).",
            status_code=502,
        )
    return cleaned
