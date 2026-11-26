# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Validación de claves internas reservadas y firma HMAC para despachos diferidos Maker-Checker."""

import hashlib
import hmac
import json
import unicodedata
from typing import Any

from fastapi import HTTPException, status

from src.core.config import settings

_FORBIDDEN_ROS_ID_CHARS: frozenset[str] = frozenset({"/", "\\", "?", "#", "%"})

DISPATCH_SIG_KEY = "__rosgrid_dispatch_sig__"
DEFERRED_OP_KEY = "rosgrid_deferred_op"
MCP_TOOL_KEY = "mcp_tool"
ENCRYPTED_META_KEY = "__encrypted_fields__"

RESERVED_INTERNAL_EXACT_KEYS: frozenset[str] = frozenset(
    {
        DEFERRED_OP_KEY,
        MCP_TOOL_KEY,
        ENCRYPTED_META_KEY,
        DISPATCH_SIG_KEY,
    }
)

TRUSTED_DEFERRED_OPS: frozenset[str] = frozenset(
    {
        "webfig_l2_bulk",
        "wifi_toggle",
        "wifi_create_cfg",
        "wifi_patch_cfg",
        "wifi_del_cfg",
        "wifi_create_sec",
        "wifi_del_sec",
        "wifi_create_prov",
        "wifi_del_prov",
        "wifi_reprovision_fleet",
        "wifi_del_client",
        "wifi_quick_setup",
    }
)


def is_reserved_internal_key(key: Any) -> bool:
    """Retorna True si la clave pertenece al plano interno reservado de RoSGrid."""
    k = str(key).strip().lower()
    if k in RESERVED_INTERNAL_EXACT_KEYS:
        return True
    if k.startswith("rosgrid_"):
        return True
    return len(k) >= 4 and k.startswith("__") and k.endswith("__")


def find_reserved_internal_key(value: Any, *, _depth: int = 0) -> str | None:
    """Busca recursivamente claves internas reservadas en dicts o listas."""
    if _depth > 32:
        return None
    if isinstance(value, dict):
        for k, v in value.items():
            if is_reserved_internal_key(k):
                return str(k)
            nested = find_reserved_internal_key(v, _depth=_depth + 1)
            if nested is not None:
                return nested
    elif isinstance(value, (list, tuple)):
        for item in value:
            nested = find_reserved_internal_key(item, _depth=_depth + 1)
            if nested is not None:
                return nested
    return None


def validate_no_reserved_internal_keys(value: Any, *, field_name: str = "payload") -> Any:
    """Validador Pydantic/dominio que rechaza claves internas reservadas con ValueError."""
    bad_key = find_reserved_internal_key(value)
    if bad_key is not None:
        raise ValueError(f"Clave interna reservada no permitida en {field_name}: '{bad_key}'")
    return value


def assert_no_reserved_internal_keys(value: Any, *, field_name: str = "payload") -> None:
    """Validador HTTP que rechaza claves internas reservadas con HTTP 422."""
    bad_key = find_reserved_internal_key(value)
    if bad_key is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Clave interna reservada no permitida en {field_name}: '{bad_key}'",
        )


def strip_reserved_internal_keys(payload: dict[str, Any]) -> dict[str, Any]:
    """Elimina claves internas reservadas de un diccionario plano antes de reenviar a RouterOS."""
    return {k: v for k, v in payload.items() if not is_reserved_internal_key(k)}


def _has_forbidden_ros_id_char(cleaned: str) -> bool:
    return any(ch in _FORBIDDEN_ROS_ID_CHARS or ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned)


def validate_ros_item_id_value(item_id: Any, *, field_name: str = "item_id") -> str:
    """Valida estrictamente un identificador RouterOS (.id o nombre) contra traversal o inyección."""
    if not isinstance(item_id, str):
        raise ValueError(f"Identificador {field_name} inválido o vacío")
    cleaned = unicodedata.normalize("NFKC", item_id)
    if not cleaned or cleaned in {".", ".."} or ".." in cleaned or len(cleaned) > 128:
        raise ValueError(f"Identificador {field_name} inválido o sospechoso: '{item_id}'")
    if _has_forbidden_ros_id_char(cleaned):
        raise ValueError(f"Identificador {field_name} contiene caracteres prohibidos: '{item_id}'")
    return cleaned


def validate_ros_item_id(item_id: str, field_name: str = "item_id") -> str:
    """Validador HTTP que rechaza identificadores RouterOS inválidos con HTTP 400."""
    try:
        return validate_ros_item_id_value(item_id, field_name=field_name)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


def strip_leading_rest_prefixes(raw_path: str) -> str:
    """Normaliza NFKC, recorta '/', y elimina recursivamente prefijos iniciales 'rest/' (case-insensitive)."""
    clean = unicodedata.normalize("NFKC", raw_path).strip().strip("/")
    while clean.lower().startswith("rest/"):
        clean = clean[5:].strip().strip("/")
    return clean


def _normalize_dispatch_path(raw_path: str) -> str:
    path = strip_leading_rest_prefixes(raw_path)
    if not path or path.lower() == "rest":
        raise ValueError(f"Ruta REST inválida (segmento 'rest' vacío): '{raw_path}'")
    return path


def _canonical_payload_digest(payload: dict[str, Any]) -> str:
    body = {k: v for k, v in payload.items() if k != DISPATCH_SIG_KEY}
    normalized = json.loads(json.dumps(body, default=str))
    encoded = json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _get_dispatch_hmac_key() -> bytes:
    secret = str(settings.ROSGRID_JWT_SECRET_KEY or "")
    return hashlib.sha256(f"rosgrid:internal-dispatch:v1:{secret}".encode("utf-8")).digest()


def sign_internal_dispatch(
    *,
    tenant_id: Any,
    router_id: Any,
    ros_rest_method: str,
    ros_rest_path: str,
    action_type: Any,
    dispatch_kind: str,
    dispatch_op: str,
    payload: dict[str, Any],
) -> str:
    """Genera firma HMAC-SHA256 ligando origen, tipo de despacho y payload canónico."""
    action_val = action_type.value if hasattr(action_type, "value") else str(action_type)
    router_val = str(router_id) if router_id is not None else ""
    norm_path = _normalize_dispatch_path(str(ros_rest_path or ""))
    digest = _canonical_payload_digest(payload)
    msg = (
        f"{tenant_id}|{router_val}|{ros_rest_method.upper()}|{norm_path}|"
        f"{action_val}|{dispatch_kind}|{dispatch_op}|{digest}"
    ).encode("utf-8")
    return hmac.new(_get_dispatch_hmac_key(), msg, hashlib.sha256).hexdigest()


def verify_internal_dispatch_signature(
    approval: Any,
    *,
    dispatch_kind: str,
    dispatch_op: str,
) -> bool:
    """Verifica criptográficamente la firma HMAC de un ApprovalRequest diferido."""
    payload = getattr(approval, "request_payload", None)
    if not isinstance(payload, dict):
        return False
    sig = payload.get(DISPATCH_SIG_KEY)
    if not isinstance(sig, str) or not sig:
        return False
    try:
        expected = sign_internal_dispatch(
            tenant_id=getattr(approval, "tenant_id", ""),
            router_id=getattr(approval, "router_id", None),
            ros_rest_method=str(getattr(approval, "ros_rest_method", "")),
            ros_rest_path=str(getattr(approval, "ros_rest_path", "")),
            action_type=getattr(approval, "action_type", ""),
            dispatch_kind=dispatch_kind,
            dispatch_op=dispatch_op,
            payload=payload,
        )
    except ValueError:
        return False
    return hmac.compare_digest(sig, expected)


def sign_approval_dispatch(approval: Any, *, dispatch_kind: str, dispatch_op: str) -> None:
    """Firma en sitio el request_payload de una instancia ApprovalRequest."""
    payload = dict(approval.request_payload or {})
    payload[DISPATCH_SIG_KEY] = sign_internal_dispatch(
        tenant_id=approval.tenant_id,
        router_id=approval.router_id,
        ros_rest_method=approval.ros_rest_method,
        ros_rest_path=approval.ros_rest_path,
        action_type=approval.action_type,
        dispatch_kind=dispatch_kind,
        dispatch_op=dispatch_op,
        payload=payload,
    )
    approval.request_payload = payload
