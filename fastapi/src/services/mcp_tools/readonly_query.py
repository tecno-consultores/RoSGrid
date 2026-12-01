# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Motor universal de consulta solo-lectura RouterOS v7 para MCP con Zero-Trust y anti-OOM."""

import re
import unicodedata
import urllib.parse
from typing import Any

from fastapi import HTTPException, status

from src.core.audit import sanitize_log_string

MCP_FORBIDDEN_ROS_PATHS: tuple[str, ...] = (
    "user",
    "certificate",
    "file",
    "snmp/community",
    "container/envs",
    "ip/ipsec/key",
    "system/script",
    "system/scheduler",
    "system/license",
    "system/reset-configuration",
    "system/reboot",
    "system/shutdown",
    "system/backup",
    "system/package",
    "system/routerboard/settings",
    "disk/format-drive",
    "ip/ssh",
    "ip/cloud",
    "ip/service",
    "tool/fetch",
    "tool/sniffer",
    "tool/e-mail",
    "tool/user-manager",
    "tool/sms",
    "tool/bandwidth-test",
    "tool/flood-ping",
    "tool/traffic-generator",
    "tool/mac-scan",
    "tool/ping-speed",
    "import",
    "export",
    "console",
)

HIGH_CARDINALITY_ROS_PATHS: frozenset[str] = frozenset(
    {
        "ip/route",
        "ipv6/route",
        "ip/firewall/connection",
        "ppp/active",
        "ip/arp",
        "ipv6/neighbor",
        "ip/dhcp-server/lease",
        "interface/bridge/host",
        "ip/firewall/address-list",
    }
)

_FORBIDDEN_ACTION_SEGMENTS: frozenset[str] = frozenset(
    {
        "add",
        "set",
        "remove",
        "enable",
        "disable",
        "reset",
        "run",
        "install",
        "load",
        "save",
        "export",
        "import",
        "upgrade",
        "downgrade",
        "reboot",
        "shutdown",
        "flush",
        "clear",
        "start",
        "stop",
        "kill",
        "disconnect",
        "reconnect",
        "send",
        "sign",
        "release",
        "renew",
        "cancel",
        "make-static",
        "reset-counters",
        "force-update",
        "check-for-updates",
        "format-drive",
    }
)

_FORBIDDEN_ACTION_PREFIXES: tuple[str, ...] = (
    "add-",
    "set-",
    "remove-",
    "delete-",
    "reset-",
    "clear-",
    "flush-",
    "enable-",
    "disable-",
    "format-",
    "import-",
    "export-",
)

_ROS_PATH_REGEX = re.compile(r"^[a-z0-9-]+(?:/[a-z0-9-]+)*$")
_PROPLIST_TOKEN_REGEX = re.compile(r"^[a-zA-Z0-9_.-]{1,64}$")
_FILTER_KEY_REGEX = re.compile(r"^[a-zA-Z0-9_.-]{1,64}$")

_ROS_SENSITIVE_SUBSTRINGS: tuple[str, ...] = (
    "password",
    "passphrase",
    "secret",
    "private_key",
    "preshared_key",
    "pre_shared_key",
    "tcp_md5_key",
    "auth_key",
    "encryption_key",
    "wpa_pre_shared_key",
    "wpa2_pre_shared_key",
    "wpa_key",
    "api_key",
    "master_key",
    "shared_key",
    "signing_key",
    "md5_key",
    "hmac_key",
    "tls_key",
    "ssh_key",
    "psk",
    "token",
    "community",
    "authorization",
    "jwt",
)


def is_ros_sensitive_key(key: str) -> bool:
    """Detecta claves RouterOS v7 (con guion o guion bajo) que contienen credenciales o secretos."""
    norm = unicodedata.normalize("NFKC", str(key)).strip().lower().replace("-", "_")
    return any(sub in norm for sub in _ROS_SENSITIVE_SUBSTRINGS)


def sanitize_ros_readonly_payload(data: Any) -> Any:
    """Redacta recursivamente secretos RouterOS v7 como '[REDACTED]' y elimina caracteres de control."""
    if isinstance(data, dict):
        return {
            str(k): "[REDACTED]" if is_ros_sensitive_key(str(k)) else sanitize_ros_readonly_payload(v)
            for k, v in data.items()
        }
    if isinstance(data, (list, tuple)):
        return [sanitize_ros_readonly_payload(item) for item in data]
    if isinstance(data, str):
        return sanitize_log_string(data, max_len=2048)
    return data


def _decode_and_normalize_path(raw_path: str) -> str:
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="ros_path es obligatorio")
    decoded = raw_path
    for _ in range(3):
        next_decoded = urllib.parse.unquote(decoded)
        if next_decoded == decoded:
            break
        decoded = next_decoded
    if any(ch in decoded for ch in ("\x00", "\r", "\n", "\\", "?", "#")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ros_path contiene caracteres prohibidos o traversal",
        )
    return unicodedata.normalize("NFKC", decoded).strip().strip("/")


def _is_forbidden_ros_path(clean_path: str) -> bool:
    for prefix in MCP_FORBIDDEN_ROS_PATHS:
        if clean_path == prefix or clean_path.startswith(f"{prefix}/"):
            return True
    return False


def _has_forbidden_action_segment(segments: list[str]) -> bool:
    return any(seg in _FORBIDDEN_ACTION_SEGMENTS or seg.startswith(_FORBIDDEN_ACTION_PREFIXES) for seg in segments)


def validate_mcp_readonly_ros_path(raw_path: str) -> str:
    """Valida y normaliza una ruta RouterOS v7 de solo lectura bloqueando traversal y rutas prohibidas."""
    clean = _decode_and_normalize_path(raw_path)
    segments = [seg for seg in clean.split("/") if seg]
    if not segments or any(seg in (".", "..") for seg in segments):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="ros_path inválido o con traversal")
    if segments[0] == "rest":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ros_path no debe incluir prefijo 'rest/'",
        )
    while len(segments) > 1 and segments[-1] == "print":
        segments = segments[:-1]
    normalized = "/".join(segments)
    if not _ROS_PATH_REGEX.fullmatch(normalized):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ros_path solo admite segmentos ASCII alfanuméricos minúsculos y guiones",
        )
    if _has_forbidden_action_segment(segments) or _is_forbidden_ros_path(normalized):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Ruta RouterOS prohibida por política Zero-Trust MCP: /{normalized}",
        )
    return normalized


def validate_proplist(raw_proplist: Any) -> list[str] | None:
    """Valida la lista de proyección .proplist para consultas RouterOS v7."""
    if raw_proplist is None:
        return None
    if not isinstance(raw_proplist, list):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="proplist debe ser una lista de nombres de atributos",
        )
    if len(raw_proplist) > 30:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="proplist admite como máximo 30 columnas",
        )
    cleaned: list[str] = []
    for raw_token in raw_proplist:
        if not isinstance(raw_token, str):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Cada atributo .proplist debe ser una cadena de texto",
            )
        token = unicodedata.normalize("NFKC", raw_token).strip()
        if not _PROPLIST_TOKEN_REGEX.fullmatch(token):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Atributo .proplist inválido: {token}",
            )
        cleaned.append(token)
    return cleaned or None


def _validate_filter_pair(raw_key: Any, raw_val: Any) -> str:
    key = unicodedata.normalize("NFKC", str(raw_key)).strip()
    if not _FILTER_KEY_REGEX.fullmatch(key):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Clave de filtro inválida: {key}",
        )
    if isinstance(raw_val, bool):
        val_str = "true" if raw_val else "false"
    else:
        val_str = unicodedata.normalize("NFKC", str(raw_val)).strip()
    if any(ch in val_str for ch in ("\x00", "\r", "\n")) or len(val_str) > 256:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Valor de filtro inválido para '{key}'",
        )
    return f"{key}={val_str}"


def build_ros_print_query(filters: Any) -> list[str]:
    """Construye la pila RPN .query compatible con POST /rest/<path>/print de RouterOS v7."""
    if filters is None:
        return []
    if not isinstance(filters, dict):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="filters debe ser un objeto JSON {campo: valor}",
        )
    if len(filters) > 12:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="filters admite como máximo 12 condiciones",
        )
    terms = [_validate_filter_pair(k, v) for k, v in filters.items()]
    if len(terms) > 1:
        for _ in range(len(terms) - 1):
            terms.append("#&")
    return terms


def clamp_readonly_limit(
    raw_limit: Any,
    *,
    default: int = 50,
    maximum: int = 100,
    field_name: str = "limit",
) -> int:
    """Valida y acota el parámetro limit (u otro entero acotado) rechazando bool, float y NaN/Inf."""
    if raw_limit is None:
        return default
    if isinstance(raw_limit, (bool, float)):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{field_name} debe ser un número entero",
        )
    try:
        parsed = int(raw_limit)
    except (ValueError, TypeError, OverflowError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{field_name} debe ser un número entero",
        ) from exc
    if parsed < 1 or parsed > maximum:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{field_name} debe estar entre 1 y {maximum}",
        )
    return parsed


async def execute_readonly_ros_query(
    client: Any,
    raw_path: str,
    *,
    filters: Any = None,
    proplist: Any = None,
    limit: Any = 50,
) -> dict[str, Any]:
    """Ejecuta una lectura segura sobre RouterOS v7 aplicando guardias anti-OOM y sanitización."""
    clean_path = validate_mcp_readonly_ros_path(raw_path)
    valid_proplist = validate_proplist(proplist)
    query_terms = build_ros_print_query(filters)
    safe_limit = clamp_readonly_limit(limit, default=50, maximum=100)
    is_high_card = clean_path in HIGH_CARDINALITY_ROS_PATHS

    print_body: dict[str, Any] = {}
    if query_terms:
        print_body[".query"] = query_terms
    if valid_proplist:
        print_body[".proplist"] = valid_proplist

    if is_high_card or print_body:
        raw_res = await client.post(f"{clean_path}/print", print_body)
    else:
        raw_res = await client.get(clean_path)

    sanitized = sanitize_ros_readonly_payload(raw_res)
    if isinstance(sanitized, list):
        total_fetched = len(sanitized)
        truncated = total_fetched > safe_limit
        items = sanitized[:safe_limit]
    elif isinstance(sanitized, dict):
        total_fetched = 1
        truncated = False
        items = [sanitized]
    else:
        total_fetched = 0
        truncated = False
        items = []

    result: dict[str, Any] = {
        "ros_path": f"/{clean_path}",
        "total_returned": len(items),
        "total_fetched": total_fetched,
        "truncated": truncated,
        "cardinal_guard_applied": is_high_card,
        "items": items,
    }
    if is_high_card and not query_terms and not valid_proplist:
        result["warning"] = (
            "Tabla de alta cardinalidad sin .query ni .proplist; "
            f"resultados limitados a {safe_limit} filas para proteger CPU/RAM."
        )
    return result
