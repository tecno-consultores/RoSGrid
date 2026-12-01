# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import hashlib
import ipaddress
import json
import logging
import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from pydantic import AnyUrl
from sqlalchemy import event
from sqlalchemy.orm import Session as _SyncSession

from src.core.config import settings

logger = logging.getLogger(__name__)

GENESIS_AUDIT_HASH = "0" * 64

_SENSITIVE_FIELD_SUBSTRINGS = (
    "password",
    "passphrase",
    "secret",
    "token",
    "jwt",
    "authorization",
    "api_key",
    "api-key",
    "private_key",
    "private-key",
    "secret_key",
    "secret-key",
    "encryption_key",
    "encryption-key",
    "master_key",
    "master-key",
    "preshared_key",
    "preshared-key",
    "pre-shared-key",
    "tcp-md5-key",
    "wpa_key",
    "wpa-key",
    "wpa-pre-shared-key",
    "wpa2-pre-shared-key",
    "auth_key",
    "auth-key",
    "private",
)


def _is_sensitive_key(key: str) -> bool:
    lower_k = key.lower()
    return any(sub in lower_k for sub in _SENSITIVE_FIELD_SUBSTRINGS)


def sanitize_log_string(value: str | None, max_len: int = 512) -> str | None:
    """Elimina secuencias CRLF y caracteres de control para prevenir Log Injection (DISA STIG V-222444 / OWASP 4.3.10)."""
    if value is None:
        return None
    cleaned = value.replace("\r", " ").replace("\n", " ").replace("\x00", "").replace("\x1b", "")
    return cleaned[:max_len]


def sanitize_sensitive_data(data: Any) -> Any:
    if isinstance(data, dict):
        cleaned: dict[str, Any] = {}
        for k, v in data.items():
            if _is_sensitive_key(str(k)):
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = sanitize_sensitive_data(v)
        return cleaned
    if isinstance(data, (list, tuple, set)):
        return [sanitize_sensitive_data(item) for item in data]
    if isinstance(data, str):
        return sanitize_log_string(data)
    if isinstance(data, Decimal):
        return float(data)
    if isinstance(data, Enum):
        return data.value
    if isinstance(
        data,
        (
            uuid.UUID,
            datetime,
            date,
            ipaddress.IPv4Address,
            ipaddress.IPv6Address,
            ipaddress.IPv4Network,
            ipaddress.IPv6Network,
            AnyUrl,
        ),
    ):
        return str(data)
    return data


_LOOPBACK_ACTOR_IP = "127.0.0.1"
_ZERO_TENANT_UUID = uuid.UUID(int=0)


def _normalize_actor_ip(actor_ip: str | None) -> str:
    """Normaliza y valida sintácticamente una dirección IP para la columna INET de PostgreSQL."""
    if not actor_ip or not isinstance(actor_ip, str):
        return _LOOPBACK_ACTOR_IP
    candidate = actor_ip.strip()
    if not candidate:
        return _LOOPBACK_ACTOR_IP
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return _LOOPBACK_ACTOR_IP


@event.listens_for(_SyncSession, "after_soft_rollback")
def _clear_in_tx_audit_hash_on_rollback(session: Any, _previous_transaction: Any) -> None:
    """Limpia el estado en-transacción de la cadena hash WORM tras un rollback de sesión."""
    info = getattr(session, "info", None)
    if isinstance(info, dict):
        info.pop("_rg_in_tx_audit_hash", None)
    session.__dict__.pop("_rg_in_tx_audit_hash", None)


def _is_trusted_proxy_ip(peer_host: str | None) -> bool:
    if not peer_host or not isinstance(peer_host, str):
        return False
    try:
        ip_obj = ipaddress.ip_address(peer_host)
    except ValueError:
        return False
    for cidr in getattr(settings, "ROSGRID_TRUSTED_PROXIES", []):
        try:
            if ip_obj in ipaddress.ip_network(str(cidr).strip(), strict=False):
                return True
        except (ValueError, TypeError):
            continue
    return False


def _parse_valid_ip_header(raw_header: str | None) -> str | None:
    if not raw_header or not isinstance(raw_header, str):
        return None
    candidate = raw_header.split(",")[0].strip()
    try:
        ipaddress.ip_address(candidate)
        return candidate
    except ValueError:
        return None


def _parse_forwarded_for(raw_header: str | None) -> str | None:
    """Extrae la IP de cliente más a la derecha en X-Forwarded-For descartando proxies de confianza."""
    if not raw_header or not isinstance(raw_header, str):
        return None
    fallback_ip: str | None = None
    for raw_hop in reversed(raw_header.split(",")):
        hop = raw_hop.strip()
        if not hop:
            continue
        try:
            ipaddress.ip_address(hop)
        except ValueError:
            continue
        if fallback_ip is None:
            fallback_ip = hop
        if not _is_trusted_proxy_ip(hop):
            return hop
    return fallback_ip


def extract_client_ip(request: Any) -> str:
    """Extrae la IP real del cliente respetando ROSGRID_TRUSTED_PROXIES (X-Forwarded-For / X-Real-IP)."""
    if request is None:
        return _LOOPBACK_ACTOR_IP
    client = getattr(request, "client", None)
    peer_host = getattr(client, "host", None) if client else None
    if not isinstance(peer_host, str) or not peer_host:
        return _LOOPBACK_ACTOR_IP
    if not _is_trusted_proxy_ip(peer_host):
        return peer_host
    headers = getattr(request, "headers", {})
    forwarded = _parse_forwarded_for(headers.get("X-Forwarded-For")) or _parse_valid_ip_header(headers.get("X-Real-IP"))
    return forwarded or peer_host


def extract_forwarded_proto(request: Any) -> str:
    """Resuelve el protocolo real (http/https) respetando X-Forwarded-Proto solo desde proxies de confianza."""
    if request is None:
        return "http"
    client = getattr(request, "client", None)
    peer_host = getattr(client, "host", None) if client else None
    if isinstance(peer_host, str) and _is_trusted_proxy_ip(peer_host):
        headers = getattr(request, "headers", {})
        raw_proto = headers.get("X-Forwarded-Proto") or headers.get("x-forwarded-proto") or ""
        proto = str(raw_proto).split(",")[0].strip().lower()
        if proto in ("http", "https"):
            return proto
    scheme = str(getattr(getattr(request, "url", None), "scheme", "") or "").strip().lower()
    return scheme if scheme in ("http", "https") else "http"


def _safe_parse_uuid(raw_val: Any, default: uuid.UUID | None = None) -> uuid.UUID | None:
    if not raw_val:
        return default
    try:
        return uuid.UUID(str(raw_val))
    except (ValueError, TypeError):
        return default


def audit_actor_from_claims(claims: dict[str, Any], request: Any = None) -> dict[str, Any]:
    """Deriva los campos de actor WORM (tenant, usuario, rol, IP y User-Agent) desde los claims JWT."""
    headers = getattr(request, "headers", {}) if request is not None else {}
    sub = claims.get("sub")
    pref = str(claims.get("preferred_username") or "").strip()
    uname = str(claims.get("username") or "").strip()
    sub_str = str(sub or "").strip()
    return {
        "tenant_id": _safe_parse_uuid(claims.get("tid"), default=_ZERO_TENANT_UUID),
        "actor_user_id": _safe_parse_uuid(sub, default=None),
        "actor_username": pref or uname or sub_str or "system",
        "actor_role": claims.get("rol"),
        "actor_ip": extract_client_ip(request),
        "actor_user_agent": headers.get("user-agent"),
    }


def compute_audit_record_hash(prev_hash: str, record_data: dict[str, Any]) -> str:
    serialized = json.dumps(record_data, sort_keys=True, default=str)
    raw = f"{prev_hash}:{serialized}".encode()
    return hashlib.sha256(raw).hexdigest()


def _get_tx_audit_store(session: Any) -> dict[str, Any] | None:
    info = getattr(session, "info", None)
    if isinstance(info, dict):
        return info
    return getattr(session, "__dict__", None)


def _get_in_tx_hashes(session: Any) -> dict[str, tuple[str | None, str]]:
    store = _get_tx_audit_store(session)
    raw = store.get("_rg_in_tx_audit_hash") if isinstance(store, dict) else None
    return raw if isinstance(raw, dict) else {}


def _save_in_tx_hash(session: Any, tid_key: str, db_prev_hash: str | None, rec_hash: str) -> None:
    store = _get_tx_audit_store(session)
    if not isinstance(store, dict):
        return
    hashes = _get_in_tx_hashes(session)
    hashes[tid_key] = (db_prev_hash, rec_hash)
    store["_rg_in_tx_audit_hash"] = hashes


async def _allocate_audit_seq_num(session: Any, is_async_session: bool) -> int | None:
    if not is_async_session:
        return 0
    from sqlalchemy import text

    seq_res = await session.execute(text("SELECT nextval('audit_logs_seq_num_seq')"))
    return int(seq_res.scalar_one())


async def _resolve_actor_username(session: Any, actor_username: str, actor_user_id: Any) -> str:
    if not actor_user_id or (actor_username and str(actor_username).strip() != str(actor_user_id).strip()):
        return actor_username
    try:
        from src.models.core import User

        user_obj = await session.get(User, actor_user_id)
        uname = getattr(user_obj, "username", None)
        if isinstance(uname, str) and uname.strip():
            return uname.strip()
    except Exception as exc:
        logger.debug("No se pudo resolver username de actor %s en sesión: %s", actor_user_id, exc)
    return actor_username


async def _resolve_router_display_name(session: Any, router_id: Any, router_display_name: str | None) -> str | None:
    if not router_id or router_display_name:
        return router_display_name
    try:
        from src.models.inventory import Router

        router_obj = await session.get(Router, router_id)
        rname = getattr(router_obj, "display_name", None)
        if isinstance(rname, str) and rname.strip():
            return rname.strip()
    except Exception as exc:
        logger.debug("No se pudo resolver display_name de router %s en sesión: %s", router_id, exc)
    return router_display_name


async def write_audit_log(
    session: Any,
    tenant_id: Any,
    actor_username: str,
    actor_role: Any,
    actor_ip: str,
    event_category: str,
    event_action: str,
    actor_user_id: Any = None,
    actor_user_agent: str | None = None,
    router_id: Any = None,
    router_display_name: str | None = None,
    ros_rest_method: str | None = None,
    ros_rest_endpoint: str | None = None,
    idempotency_key: str | None = None,
    before_state: dict[str, Any] | None = None,
    after_state: dict[str, Any] | None = None,
    status_code: int = 200,
    error_message: str | None = None,
) -> Any:
    """Registra de forma inmutable un evento de auditoría en PostgreSQL calculando el hash WORM encadenado."""
    from sqlalchemy import select, text
    from sqlalchemy.ext.asyncio import AsyncSession

    from src.models.operations import AuditLog

    is_async_session = isinstance(session, AsyncSession)
    if is_async_session:
        await session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:tid))"), {"tid": str(tenant_id)})

    stmt = (
        select(AuditLog.record_sha256_hash)
        .where(AuditLog.tenant_id == tenant_id)
        .order_by(AuditLog.seq_num.desc(), AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(1)
    )
    res = await session.execute(stmt)
    raw_prev_hash = res.scalar_one_or_none()
    db_prev_hash = raw_prev_hash if isinstance(raw_prev_hash, str) else None
    tid_key = str(tenant_id)
    prev_tuple = _get_in_tx_hashes(session).get(tid_key)
    prev_hash = (
        prev_tuple[1]
        if isinstance(prev_tuple, tuple) and len(prev_tuple) == 2 and prev_tuple[0] == db_prev_hash
        else (db_prev_hash or GENESIS_AUDIT_HASH)
    )

    resolved_username = await _resolve_actor_username(session, actor_username, actor_user_id)
    resolved_router_name = await _resolve_router_display_name(session, router_id, router_display_name)
    seq_num = await _allocate_audit_seq_num(session, is_async_session)

    safe_username = sanitize_log_string(resolved_username, max_len=64) or "system"
    safe_actor_ip = _normalize_actor_ip(actor_ip)
    safe_ua = sanitize_log_string(actor_user_agent, max_len=256)
    safe_err = sanitize_log_string(error_message, max_len=512)
    safe_router_name = sanitize_log_string(resolved_router_name, max_len=120)
    clean_before = sanitize_sensitive_data(before_state) if before_state else None
    clean_after = sanitize_sensitive_data(after_state) if after_state else None
    role_str = actor_role.value if hasattr(actor_role, "value") else (str(actor_role) if actor_role else None)

    record_payload = {
        "tenant_id": str(tenant_id),
        "actor_user_id": str(actor_user_id) if actor_user_id else None,
        "actor_username": safe_username,
        "actor_role": role_str,
        "actor_ip": safe_actor_ip,
        "event_category": event_category,
        "event_action": event_action,
        "router_id": str(router_id) if router_id else None,
        "ros_rest_method": ros_rest_method,
        "ros_rest_endpoint": ros_rest_endpoint,
        "idempotency_key": idempotency_key,
        "status_code": status_code,
        "error_message": safe_err,
        "before_state": clean_before,
        "after_state": clean_after,
        "seq_num": seq_num,
    }
    rec_hash = compute_audit_record_hash(prev_hash, record_payload)

    entry_kwargs: dict[str, Any] = {
        "tenant_id": tenant_id,
        "actor_user_id": actor_user_id,
        "actor_username": safe_username,
        "actor_role": actor_role,
        "actor_ip": safe_actor_ip,
        "actor_user_agent": safe_ua,
        "event_category": event_category,
        "event_action": event_action,
        "router_id": router_id,
        "router_display_name": safe_router_name,
        "ros_rest_method": ros_rest_method,
        "ros_rest_endpoint": ros_rest_endpoint,
        "idempotency_key": idempotency_key,
        "before_state": clean_before,
        "after_state": clean_after,
        "status_code": status_code,
        "error_message": safe_err,
        "prev_record_hash": prev_hash,
        "record_sha256_hash": rec_hash,
    }
    if seq_num is not None and seq_num > 0:
        entry_kwargs["seq_num"] = seq_num
    log_entry = AuditLog(**entry_kwargs)
    session.add(log_entry)
    _save_in_tx_hash(session, tid_key, db_prev_hash, rec_hash)
    if is_async_session:
        await session.flush()
    return log_entry
