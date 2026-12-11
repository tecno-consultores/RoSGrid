# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Motor Dinámico Universal WebFig Capa 2: Catálogo, RPC, /console/inspect, .query/.proplist, Bulk y Export .rsc."""

import difflib
import json
import logging
import re
import unicodedata
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import (
    commit_or_handle_integrity,
    flush_or_handle_integrity,
    get_current_user_claims,
    require_action,
)
from src.api.v1.webfig_common import (
    cached_mikrotik_get,
    execute_safe_mutation,
    get_router_and_client,
    intercept_maker_checker_if_needed,
    invalidate_webfig_cache,
    is_auto_safemode_enforced,
)
from src.core.audit import extract_client_ip, write_audit_log
from src.core.crypto import decrypt_aes_gcm
from src.core.dispatch_security import assert_no_reserved_internal_keys, validate_ros_item_id
from src.db.session import get_tenant_db_session
from src.mikrotik.safemode import validate_ros_attribute_key
from src.models.core import SystemRoleEnum, UserRouterPermission
from src.models.operations import CriticalActionTypeEnum, RouterBackup
from src.schemas.webfig_layer2 import (
    CatalogMenuGroup,
    CatalogMenuItem,
    ColumnSchemaItem,
    DynamicLayer2BulkRequest,
    DynamicLayer2BulkResponse,
    DynamicLayer2CollectionResponse,
    DynamicLayer2CommandRequest,
    DynamicLayer2ExportRequest,
    DynamicLayer2ExportResponse,
    DynamicLayer2QueryRequest,
    DynamicLayer2WriteRequest,
    Layer2InspectResponse,
    Layer2QueryFilterItem,
    Layer2RpcActionDescriptor,
    Layer2RpcParamItem,
    WebfigLayer2CatalogResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/routers/{router_id}/webfig/layer2", tags=["WebFig Layer 2"])

_PATH_REGEX = re.compile(r"^[a-z0-9-]+(?:/[a-z0-9\-*._]+)*$")
_ITEM_ID_REGEX = re.compile(r"^[A-Za-z0-9*._:-]{1,128}$")
_RPC_ACTION_REGEX = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_PROPLIST_TOKEN_REGEX = re.compile(r"^[a-zA-Z0-9_.-]+$")

_FORBIDDEN_L2_PREFIXES = (
    "user",
    "system/scheduler",
    "ip/service",
    "system/reset-configuration",
    "system/license",
    "system/reboot",
    "system/shutdown",
    "system/backup/load",
    "system/script",
    "import",
    "certificate",
    "file",
    "tool/fetch",
    "ip/ssh",
    "ip/cloud",
    "system/package",
    "system/routerboard/settings",
)

_GLOBAL_L2_WRITE_ROLES = {
    SystemRoleEnum.SUPERADMIN_GLOBAL.value,
    SystemRoleEnum.TENANT_ADMIN.value,
}

_KNOWN_SINGLETON_PATHS = {
    "system/identity",
    "system/clock",
    "system/ntp/client",
    "system/ntp/server",
    "ip/dns",
    "ip/settings",
    "ipv6/settings",
    "interface/bridge/settings",
}


def _strip_identity_keys(attrs: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for k, v in attrs.items():
        if str(k).strip().lower() in {".id", "id"}:
            continue
        if k == "enable_safemode":
            cleaned[k] = v
            continue
        try:
            validate_ros_attribute_key(str(k), field_name="attributes")
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        cleaned[k] = v
    return cleaned


def _extract_attributes_and_safemode(payload: Any) -> tuple[dict[str, Any], bool]:
    if isinstance(payload, DynamicLayer2WriteRequest):
        assert_no_reserved_internal_keys(payload.attributes, field_name="attributes")
        return _strip_identity_keys(payload.attributes), payload.enable_safemode
    if isinstance(payload, dict):
        assert_no_reserved_internal_keys(payload, field_name="payload")
        if "attributes" in payload and isinstance(payload["attributes"], dict):
            assert_no_reserved_internal_keys(payload["attributes"], field_name="attributes")
            return _strip_identity_keys(payload["attributes"]), bool(payload.get("enable_safemode", True))
        stripped = _strip_identity_keys(payload)
        return {k: v for k, v in stripped.items() if k != "enable_safemode"}, bool(payload.get("enable_safemode", True))
    return {}, True


# ============================================================================
# CATÁLOGO CANÓNICO DE VERBOS RPC Y ESQUEMAS FALLBACK (/console/inspect)
# ============================================================================

_L2_RPC_ACTIONS_CATALOG: dict[str, list[Layer2RpcActionDescriptor]] = {
    "certificate": [
        Layer2RpcActionDescriptor(
            action="add-acme",
            label="🔐 Emitir Let's Encrypt (ACME)",
            description="Solicita y renueva automáticamente un certificado TLS gratuito vía ACME / Let's Encrypt.",
            ros_endpoint="certificate/enable-ssl-certificate",
            scope="menu",
            requires_safemode=False,
            requires_maker_checker=False,
            parameters_schema=[
                Layer2RpcParamItem(
                    name="dns-name",
                    label="Dominio FQDN (dns-name)",
                    type="string",
                    required=True,
                    default_value="router.isp.local",
                ),
            ],
        ),
        Layer2RpcActionDescriptor(
            action="sign",
            label="✍️ Firmar Certificado",
            description="Firma la plantilla de certificado seleccionada con una Autoridad Certificadora (CA) local.",
            ros_endpoint="certificate/sign",
            scope="row",
            requires_safemode=False,
            requires_maker_checker=True,
            id_param_key="numbers",
            parameters_schema=[
                Layer2RpcParamItem(name="ca", label="CA Firmante (opcional)", type="string", required=False),
                Layer2RpcParamItem(name="name", label="Nombre Final", type="string", required=False),
            ],
        ),
        Layer2RpcActionDescriptor(
            action="export-certificate",
            label="📤 Exportar (.pem / .p12)",
            description="Exporta el certificado y su clave privada en formato PEM o PKCS#12 dentro de /file.",
            ros_endpoint="certificate/export-certificate",
            scope="row",
            requires_safemode=False,
            requires_maker_checker=False,
            id_param_key="numbers",
            parameters_schema=[
                Layer2RpcParamItem(
                    name="type",
                    label="Formato de Exportación",
                    type="enum",
                    required=True,
                    default_value="pem",
                    enum_options=["pem", "pkcs12"],
                ),
                Layer2RpcParamItem(
                    name="export-passphrase",
                    label="Frase de Contraseña (requerida para clave privada)",
                    type="password",
                    required=False,
                ),
                Layer2RpcParamItem(
                    name="file-name",
                    label="Nombre de Archivo Destino",
                    type="string",
                    required=False,
                    default_value="rosgrid-cert-export",
                ),
            ],
        ),
    ],
    "container": [
        Layer2RpcActionDescriptor(
            action="start",
            label="▶️ Iniciar Contenedor",
            description="Inicia la ejecución del contenedor OCI seleccionado.",
            ros_endpoint="container/start",
            scope="row",
            id_param_key="number",
        ),
        Layer2RpcActionDescriptor(
            action="stop",
            label="⏹️ Detener Contenedor",
            description="Detiene de forma ordenada el contenedor OCI seleccionado.",
            ros_endpoint="container/stop",
            scope="row",
            id_param_key="number",
        ),
    ],
    "ip/dhcp-server/lease": [
        Layer2RpcActionDescriptor(
            action="make-static",
            label="📌 Fijar Concesión Estática",
            description="Convierte una concesión DHCP dinámica en reserva estática permanente.",
            ros_endpoint="ip/dhcp-server/lease/make-static",
            scope="row",
            requires_safemode=True,
            id_param_key="numbers",
        ),
    ],
    "ip/arp": [
        Layer2RpcActionDescriptor(
            action="make-static",
            label="📌 Fijar ARP Estático",
            description="Convierte una entrada ARP aprendida dinámicamente en estática.",
            ros_endpoint="ip/arp/make-static",
            scope="row",
            requires_safemode=True,
            id_param_key="numbers",
        ),
    ],
    "system/script": [
        Layer2RpcActionDescriptor(
            action="run",
            label="⚡ Ejecutar Script",
            description="Ejecuta el script almacenado en RouterOS v7 con trazabilidad WORM.",
            ros_endpoint="system/script/run",
            scope="row",
            requires_safemode=True,
            requires_maker_checker=True,
            id_param_key="number",
        ),
    ],
}

_FALLBACK_INSPECT_SCHEMAS: dict[str, list[ColumnSchemaItem]] = {
    "certificate": [
        ColumnSchemaItem(key=".id", label="ID", type="readonly_id", sortable=True, editable=False),
        ColumnSchemaItem(
            key="name",
            label="Name",
            type="string",
            sortable=True,
            required=True,
            description="Nombre identificador único del certificado en RouterOS.",
        ),
        ColumnSchemaItem(
            key="common-name",
            label="Common Name",
            type="string",
            sortable=True,
            required=True,
            description="CN (FQDN o identidad) del sujeto X.509.",
        ),
        ColumnSchemaItem(
            key="key-type",
            label="Key Type",
            type="enum",
            default_value="rsa",
            enum_options=["rsa", "ec"],
            description="Algoritmo criptográfico de llave pública.",
        ),
        ColumnSchemaItem(
            key="key-size",
            label="Key Size",
            type="enum",
            default_value="2048",
            enum_options=["2048", "4096", "prime256v1", "secp384r1"],
            description="Longitud de bits RSA o curva elíptica.",
        ),
        ColumnSchemaItem(
            key="days-valid",
            label="Days Valid",
            type="integer",
            default_value="825",
            description="Período de validez del certificado en días.",
        ),
        ColumnSchemaItem(
            key="trusted",
            label="Trusted",
            type="boolean_ros",
            default_value="true",
            description="Confiar en este certificado dentro de la cadena TLS del router.",
        ),
        ColumnSchemaItem(key="comment", label="Comment", type="string", sortable=True),
    ],
    "mpls/interface": [
        ColumnSchemaItem(key=".id", label="ID", type="readonly_id", sortable=True, editable=False),
        ColumnSchemaItem(
            key="interface",
            label="Interface",
            type="string",
            sortable=True,
            required=True,
            default_value="all",
            description="Interfaz física o 'all' para etiquetado MPLS.",
        ),
        ColumnSchemaItem(
            key="mpls-mtu",
            label="Mpls Mtu",
            type="integer",
            default_value="1508",
            description="MTU máximo de tramas MPLS (1508 o 1526 para VPLS).",
        ),
        ColumnSchemaItem(key="disabled", label="Disabled", type="boolean_ros", default_value="false"),
        ColumnSchemaItem(key="comment", label="Comment", type="string", sortable=True),
    ],
    "snmp/community": [
        ColumnSchemaItem(key=".id", label="ID", type="readonly_id", sortable=True, editable=False),
        ColumnSchemaItem(key="name", label="Name", type="string", sortable=True, required=True),
        ColumnSchemaItem(key="addresses", label="Addresses", type="string", default_value="0.0.0.0/0"),
        ColumnSchemaItem(
            key="security",
            label="Security",
            type="enum",
            default_value="private",
            enum_options=["none", "authorized", "private"],
        ),
        ColumnSchemaItem(
            key="authentication-protocol",
            label="Auth Protocol",
            type="enum",
            default_value="SHA256",
            enum_options=["MD5", "SHA1", "SHA256", "SHA512"],
        ),
        ColumnSchemaItem(
            key="encryption-protocol",
            label="Encryption Protocol",
            type="enum",
            default_value="AES",
            enum_options=["DES", "AES"],
        ),
        ColumnSchemaItem(key="read-access", label="Read Access", type="boolean_ros", default_value="true"),
        ColumnSchemaItem(key="write-access", label="Write Access", type="boolean_ros", default_value="false"),
    ],
}

_DEFAULT_EMPTY_SCHEMA: list[ColumnSchemaItem] = [
    ColumnSchemaItem(key=".id", label="ID", type="readonly_id", sortable=True, editable=False),
    ColumnSchemaItem(key="name", label="Name", type="string", sortable=True, required=True),
    ColumnSchemaItem(key="disabled", label="Disabled", type="boolean_ros", default_value="false"),
    ColumnSchemaItem(key="comment", label="Comment", type="string", sortable=True),
]


# ============================================================================
# VALIDADORES Y UTILIDADES PURAS (CC <= 5)
# ============================================================================


def _matches_forbidden_l2_prefix(candidate: str) -> bool:
    return any(
        candidate == forbidden or candidate.startswith(f"{forbidden}/") or candidate.startswith(f"{forbidden}.")
        for forbidden in _FORBIDDEN_L2_PREFIXES
    )


def _strip_l2_rest_prefix(lowered: str) -> str:
    stripped = lowered
    while stripped.startswith("rest/"):
        stripped = stripped[5:].strip("/")
    return stripped


def _validate_l2_path(ros_path: str) -> str:
    normalized = unicodedata.normalize("NFKC", ros_path)
    cleaned = normalized.strip().strip("/")
    if not _PATH_REGEX.match(cleaned) or ".." in cleaned or "//" in cleaned:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Ruta REST inválida o sospechosa de Path Traversal: '{ros_path}'",
        )
    for seg in cleaned.split("/"):
        validate_ros_item_id(seg, field_name="ros_path")
    lowered = cleaned.lower()
    stripped_rest = _strip_l2_rest_prefix(lowered)
    if (
        lowered == "rest"
        or stripped_rest == "rest"
        or _matches_forbidden_l2_prefix(lowered)
        or _matches_forbidden_l2_prefix(stripped_rest)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Acceso prohibido: La ruta '{cleaned}' está reservada para módulos especializados del sistema.",
        )
    return cleaned


def _validate_l2_item_id(item_id: str) -> str:
    cleaned = validate_ros_item_id(item_id)
    if not _ITEM_ID_REGEX.match(cleaned):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Identificador de registro inválido o sospechoso: '{item_id}'",
        )
    return cleaned


def _compose_l2_item_path(clean_path: str, item_id: str) -> tuple[str, str]:
    clean_item_id = _validate_l2_item_id(item_id)
    full_path = f"{clean_path}/{clean_item_id}"
    lowered = full_path.lower()
    stripped_rest = _strip_l2_rest_prefix(lowered)
    if stripped_rest == "rest" or _matches_forbidden_l2_prefix(lowered) or _matches_forbidden_l2_prefix(stripped_rest):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Acceso prohibido: La ruta '{full_path}' está reservada para módulos especializados del sistema.",
        )
    return clean_item_id, full_path


def _check_l2_write_permission(
    claims: dict[str, Any],
    perm: UserRouterPermission | None,
    required_flag: str = "can_write_layer2",
) -> None:
    role = claims.get("rol")
    if role in _GLOBAL_L2_WRITE_ROLES:
        return
    if role == SystemRoleEnum.SUPPORT_L3.value and (
        claims.get("all_r", False) or (perm is not None and bool(getattr(perm, required_flag, False)))
    ):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=f"Privilegios insuficientes para mutaciones en WebFig Capa 2 (se requiere {required_flag})",
    )


def _infer_type_from_val(val: Any) -> str:
    if isinstance(val, bool) or val in ("true", "false", "yes", "no"):
        return "boolean_ros"
    if isinstance(val, int) or (isinstance(val, str) and val.isdigit()):
        return "integer"
    return "string"


def _build_column_schema_item(key: str, sample_val: Any) -> ColumnSchemaItem:
    col_type = "readonly_id" if key == ".id" else _infer_type_from_val(sample_val)
    return ColumnSchemaItem(
        key=key,
        label=key.replace("-", " ").title(),
        type=col_type,
        sortable=key in (".id", "name", "comment", "interface", "common-name"),
        editable=key not in (".id", "dynamic", "expired", "revoked", "invalid"),
    )


def _infer_columns(items: list[dict[str, Any]]) -> list[ColumnSchemaItem]:
    if not items:
        return []
    columns: list[ColumnSchemaItem] = []
    seen: set[str] = set()
    for item in items[:10]:
        for k, v in item.items():
            if k not in seen:
                seen.add(k)
                columns.append(_build_column_schema_item(k, v))
    return columns


def get_rpc_actions_for_path(clean_path: str) -> list[Layer2RpcActionDescriptor]:
    """Devuelve la lista de acciones RPC permitidas para un submenú de Capa 2."""
    return list(_L2_RPC_ACTIONS_CATALOG.get(clean_path, []))


def _parse_inspect_entry(entry: dict[str, Any]) -> ColumnSchemaItem | None:
    symbol = str(entry.get("symbol") or entry.get("name") or "").strip()
    if not symbol or symbol.startswith("<") or symbol in ("from", "copy-from", "place-before", "numbers"):
        return None
    desc_text = str(entry.get("text") or "").strip() or None
    col_type = "boolean_ros" if symbol in ("disabled", "trusted", "enabled") else "string"
    return ColumnSchemaItem(
        key=symbol,
        label=symbol.replace("-", " ").title(),
        type=col_type,
        sortable=symbol in ("name", "comment", "interface", "common-name"),
        editable=True,
        description=desc_text[:400] if desc_text else None,
    )


def _parse_console_inspect_syntax(clean_path: str, raw_inspect: Any) -> list[ColumnSchemaItem]:
    """Transforma la salida de /rest/console/inspect en ColumnSchemaItem[] o aplica fallback tipado."""
    if not isinstance(raw_inspect, list) or not raw_inspect:
        return list(_FALLBACK_INSPECT_SCHEMAS.get(clean_path, _DEFAULT_EMPTY_SCHEMA))
    cols: list[ColumnSchemaItem] = [
        ColumnSchemaItem(key=".id", label="ID", type="readonly_id", sortable=True, editable=False)
    ]
    seen = {".id"}
    for item in raw_inspect:
        if isinstance(item, dict):
            parsed = _parse_inspect_entry(item)
            if parsed and parsed.key not in seen:
                seen.add(parsed.key)
                cols.append(parsed)
    if len(cols) <= 1:
        return list(_FALLBACK_INSPECT_SCHEMAS.get(clean_path, _DEFAULT_EMPTY_SCHEMA))
    return cols


async def _get_cached_l2_schema(redis: Any, cache_key: str) -> list[ColumnSchemaItem] | None:
    if not redis:
        return None
    try:
        cached = await redis.get(cache_key)
        if cached:
            raw_list = json.loads(cached)
            return [ColumnSchemaItem(**c) for c in raw_list]
    except Exception as exc:
        logger.debug("Error leyendo caché l2_schema: %s", exc)
    return None


async def _set_cached_l2_schema(redis: Any, cache_key: str, cols: list[ColumnSchemaItem]) -> None:
    if not redis or not cols:
        return
    try:
        await redis.set(cache_key, json.dumps([c.model_dump(mode="json") for c in cols]), ex=86400)
    except Exception as exc:
        logger.debug("Error guardando caché l2_schema: %s", exc)


async def _resolve_schema_via_inspect(
    redis: Any,
    tenant_id: uuid.UUID,
    ros_version: str,
    clean_path: str,
    client: Any,
) -> tuple[list[ColumnSchemaItem], str]:
    """Consulta KeyDB o /rest/console/inspect para obtener el esquema de un submenú vacío."""
    cache_key = f"rg:{tenant_id}:l2_schema:{ros_version}:{clean_path}"
    cached_cols = await _get_cached_l2_schema(redis, cache_key)
    if cached_cols is not None:
        return cached_cols, "console_inspect"

    inspect_path = f"{clean_path.replace('/', ',')},add"
    raw_inspect: Any = None
    try:
        raw_inspect = await client.post("console/inspect", {"request": "syntax", "path": inspect_path})
    except Exception as exc:
        logger.debug("Fallback de /console/inspect para %s: %s", clean_path, exc)

    cols = _parse_console_inspect_syntax(clean_path, raw_inspect)
    source = "console_inspect" if isinstance(raw_inspect, list) and len(raw_inspect) > 0 else "fallback"
    await _set_cached_l2_schema(redis, cache_key, cols)
    return cols, source


def _normalize_proplist(proplist_raw: str | list[str] | None) -> list[str]:
    """Valida y normaliza una lista de propiedades .proplist asegurando siempre '.id'."""
    if not proplist_raw or not isinstance(proplist_raw, (str, list)):
        return []
    tokens = proplist_raw.split(",") if isinstance(proplist_raw, str) else list(proplist_raw)
    cleaned: list[str] = [".id"]
    for tok in tokens:
        t = tok.strip()
        if not t or t == ".id":
            continue
        if not _PROPLIST_TOKEN_REGEX.match(t):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Atributo inválido en .proplist: '{t}'",
            )
        if t not in cleaned:
            cleaned.append(t)
    return cleaned


def _build_ros_query_stack(filters: list[Layer2QueryFilterItem]) -> list[str]:
    """Construye la pila RPN .query compatible con POST /rest/<menu>/print de RouterOS v7."""
    if not filters:
        return []
    query_tokens: list[str] = []
    for f in filters:
        if f.operator == "!=":
            query_tokens.append(f"{f.field}={f.value}")
            query_tokens.append("#!")
        else:
            query_tokens.append(f"{f.field}{f.operator}{f.value}")
    if len(filters) > 1:
        for _ in range(len(filters) - 1):
            query_tokens.append("#&")
    return query_tokens


def _filter_items_locally(
    items: list[dict[str, Any]],
    filters: list[Layer2QueryFilterItem],
    proplist: list[str],
) -> list[dict[str, Any]]:
    """Aplica filtrado y proyección determinista sobre los registros devueltos."""
    result: list[dict[str, Any]] = []
    for row in items:
        if not _row_matches_all_filters(row, filters):
            continue
        if proplist:
            result.append({k: row[k] for k in proplist if k in row})
        else:
            result.append(row)
    return result


def _row_matches_all_filters(row: dict[str, Any], filters: list[Layer2QueryFilterItem]) -> bool:
    for f in filters:
        actual = str(row.get(f.field, ""))
        if f.operator == "=" and actual != f.value:
            return False
        if f.operator == "!=" and actual == f.value:
            return False
    return True


def _extract_rsc_section_for_path(full_rsc: str, clean_path: str) -> str:
    """Extrae únicamente el bloque CLI correspondiente a /<submenu> de un archivo .rsc completo."""
    if not full_rsc.strip():
        return ""
    cli_header = f"/{clean_path.replace('/', ' ')}"
    extracted: list[str] = []
    in_section = False
    for line in full_rsc.splitlines():
        stripped = line.strip()
        if stripped.startswith("/"):
            in_section = stripped == cli_header or stripped.startswith(f"{cli_header} ")
        if in_section:
            extracted.append(line)
    return "\n".join(extracted).strip()


def _synthesize_rsc_from_items(clean_path: str, items: list[dict[str, Any]]) -> str:
    """Genera representación CLI .rsc determinista cuando el router devuelve lista de objetos."""
    cli_header = f"/{clean_path.replace('/', ' ')}"
    lines = [cli_header]
    for item in items:
        if not isinstance(item, dict):
            continue
        pairs = [
            f"{k}={v}" for k, v in sorted(item.items()) if k not in (".id", "id", "dynamic") and v not in (None, "")
        ]
        if pairs:
            lines.append("add " + " ".join(pairs))
    return "\n".join(lines) + "\n"


def _is_ros_package_active(pkg: dict[str, Any]) -> bool:
    """Verifica que un paquete devuelto por /rest/system/package esté realmente instalado y habilitado en RouterOS v7."""
    name = str(pkg.get("name", "")).strip()
    if not name:
        return False
    if str(pkg.get("disabled", "false")).lower() in ("true", "yes", "1"):
        return False
    if str(pkg.get("available", "false")).lower() in ("true", "yes", "1"):
        return False
    if "version" in pkg and not str(pkg.get("version", "")).strip():
        return False
    return True


def _build_catalog_groups(packages: list[str]) -> list[CatalogMenuGroup]:
    groups = [
        CatalogMenuGroup(
            group="MPLS & VPLS",
            items=[
                CatalogMenuItem(label="MPLS Interfaces", ros_path="mpls/interface", supports_safe_mode=True),
                CatalogMenuItem(label="LDP Instance", ros_path="mpls/ldp", supports_safe_mode=True),
                CatalogMenuItem(label="VPLS Tunnels", ros_path="interface/vpls", supports_safe_mode=True),
            ],
        ),
        CatalogMenuGroup(
            group="Certificates & Security",
            items=[
                CatalogMenuItem(label="Certificates", ros_path="certificate", supports_safe_mode=False),
                CatalogMenuItem(label="IPsec Profiles", ros_path="ip/ipsec/profile", supports_safe_mode=True),
                CatalogMenuItem(label="IPsec Peers", ros_path="ip/ipsec/peer", supports_safe_mode=True),
            ],
        ),
        CatalogMenuGroup(
            group="SNMP & Management",
            items=[
                CatalogMenuItem(label="SNMP Settings", ros_path="snmp", supports_safe_mode=False),
                CatalogMenuItem(label="SNMP Communities", ros_path="snmp/community", supports_safe_mode=False),
                CatalogMenuItem(label="NTP Client", ros_path="system/ntp/client", supports_safe_mode=False),
            ],
        ),
    ]
    pkg_set = set(packages)
    if "container" in pkg_set:
        groups.append(
            CatalogMenuGroup(
                group="Containers",
                items=[
                    CatalogMenuItem(label="OCI Containers", ros_path="container", supports_safe_mode=False),
                    CatalogMenuItem(label="Container Mounts", ros_path="container/mounts", supports_safe_mode=False),
                ],
            )
        )
    if "zerotier" in pkg_set:
        groups.append(
            CatalogMenuGroup(
                group="ZeroTier",
                items=[
                    CatalogMenuItem(label="ZeroTier Instances", ros_path="zerotier", supports_safe_mode=True),
                    CatalogMenuItem(
                        label="ZeroTier Interfaces", ros_path="zerotier/interface", supports_safe_mode=True
                    ),
                ],
            )
        )
    return groups


# ============================================================================
# ENDPOINTS
# ============================================================================


@router.get(
    "/catalog",
    response_model=WebfigLayer2CatalogResponse,
    dependencies=[Depends(require_action("WEBFIG_L2_UNIVERSAL", allow_read_only=True))],
)
async def get_catalog(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> WebfigLayer2CatalogResponse:
    """Devuelve el árbol jerárquico de menús de Capa 2 adaptado a los paquetes instalados."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = from_deps_redis()
    router_obj, client = await get_router_and_client(router_id, claims, db)
    try:
        raw_pkgs = await cached_mikrotik_get(
            redis=redis,
            tenant_id=tenant_id,
            router_id=router_id,
            endpoint="system/package",
            client=client,
            refresh=refresh,
            ttl_seconds=300,
        )
    finally:
        await client.close()
    installed_pkgs = (
        [str(p.get("name", "")).strip() for p in raw_pkgs if isinstance(p, dict) and _is_ros_package_active(p)]
        if isinstance(raw_pkgs, list)
        else []
    )
    ros_ver = router_obj.ros_version or "7.16"
    tree = _build_catalog_groups(installed_pkgs)

    return WebfigLayer2CatalogResponse(
        router_id=router_id,
        ros_version=ros_ver,
        installed_packages=installed_pkgs,
        menu_tree=tree,
    )


@router.get(
    "/rpc-catalog/{ros_path:path}",
    response_model=list[Layer2RpcActionDescriptor],
    dependencies=[Depends(require_action("WEBFIG_L2_UNIVERSAL", allow_read_only=True))],
)
async def get_rpc_catalog(
    router_id: uuid.UUID,
    ros_path: str,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> list[Layer2RpcActionDescriptor]:
    """Devuelve el catálogo de verbos RPC contextuales soportados por un submenú de Capa 2."""
    clean_path = _validate_l2_path(ros_path)
    _, client = await get_router_and_client(router_id, claims, db)
    await client.close()
    return get_rpc_actions_for_path(clean_path)


@router.get(
    "/inspect/{ros_path:path}",
    response_model=Layer2InspectResponse,
    dependencies=[Depends(require_action("WEBFIG_L2_UNIVERSAL", allow_read_only=True))],
)
async def inspect_layer2_schema(
    router_id: uuid.UUID,
    ros_path: str,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Layer2InspectResponse:
    """Introspección automática de esquema y autocompletado mediante /rest/console/inspect."""
    clean_path = _validate_l2_path(ros_path)
    tenant_id = uuid.UUID(claims["tid"])
    redis = from_deps_redis()
    router_obj, client = await get_router_and_client(router_id, claims, db)
    ros_ver = router_obj.ros_version or "7.16"
    try:
        cols, source = await _resolve_schema_via_inspect(redis, tenant_id, ros_ver, clean_path, client)
    finally:
        await client.close()
    rpc_actions = get_rpc_actions_for_path(clean_path)
    return Layer2InspectResponse(
        ros_path=clean_path,
        ros_version=ros_ver,
        schema_source=source,
        columns_schema=cols,
        available_rpc_actions=rpc_actions,
        completions=[c.key for c in cols if c.editable],
    )


@router.get(
    "/resource/{ros_path:path}",
    response_model=DynamicLayer2CollectionResponse,
    dependencies=[Depends(require_action("WEBFIG_L2_UNIVERSAL", allow_read_only=True))],
)
async def get_resource(
    router_id: uuid.UUID,
    ros_path: str,
    refresh: bool = Query(default=False),
    proplist: str | None = Query(default=None, max_length=600),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> DynamicLayer2CollectionResponse:
    """Lectura universal de colecciones o recursos singleton de Capa 2 con fallback /console/inspect."""
    clean_path = _validate_l2_path(ros_path)
    normalized_props = _normalize_proplist(proplist)
    tenant_id = uuid.UUID(claims["tid"])
    redis = from_deps_redis()
    router_obj, client = await get_router_and_client(router_id, claims, db)

    endpoint_query = f"{clean_path}?.proplist={','.join(normalized_props)}" if normalized_props else clean_path
    try:
        try:
            raw_data = await cached_mikrotik_get(
                redis=redis,
                tenant_id=tenant_id,
                router_id=router_id,
                endpoint=endpoint_query,
                client=client,
                refresh=refresh,
                ttl_seconds=5,
            )
        except HTTPException as exc:
            detail_lower = str(exc.detail).lower()
            if "no such command or directory" in detail_lower or "bad command name" in detail_lower:
                fallback_cols = _parse_console_inspect_syntax(clean_path, [])
                return DynamicLayer2CollectionResponse(
                    ros_path=clean_path,
                    is_singleton=False,
                    supports_safe_mode=False,
                    columns_schema=fallback_cols,
                    items=[],
                    form_data=None,
                    available_rpc_actions=[],
                    schema_source="package_not_installed",
                    is_server_filtered=False,
                )
            raise
        is_singleton = isinstance(raw_data, dict)
        items = [raw_data] if is_singleton else (raw_data if isinstance(raw_data, list) else [])
        columns = _infer_columns(items)
        schema_source = "inferred"

        if not columns:
            ros_ver = router_obj.ros_version or "7.16"
            columns, schema_source = await _resolve_schema_via_inspect(redis, tenant_id, ros_ver, clean_path, client)
    finally:
        await client.close()

    return DynamicLayer2CollectionResponse(
        ros_path=clean_path,
        is_singleton=is_singleton,
        supports_safe_mode=True,
        columns_schema=columns,
        items=items,
        form_data=items[0] if is_singleton and items else None,
        available_rpc_actions=get_rpc_actions_for_path(clean_path),
        schema_source=schema_source,
        is_server_filtered=bool(normalized_props),
    )


@router.post(
    "/query/{ros_path:path}",
    response_model=DynamicLayer2CollectionResponse,
    dependencies=[Depends(require_action("WEBFIG_L2_UNIVERSAL", allow_read_only=True))],
)
async def query_resource_server_side(
    router_id: uuid.UUID,
    ros_path: str,
    payload: DynamicLayer2QueryRequest,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> DynamicLayer2CollectionResponse:
    """Filtrado Server-Side (.query) y proyección de columnas (.proplist) en el motor C++ de RouterOS v7."""
    clean_path = _validate_l2_path(ros_path)
    normalized_props = _normalize_proplist(payload.proplist)
    query_stack = _build_ros_query_stack(payload.filters)
    tenant_id = uuid.UUID(claims["tid"])
    redis = from_deps_redis()
    router_obj, client = await get_router_and_client(router_id, claims, db)

    print_body: dict[str, Any] = {}
    if normalized_props:
        print_body[".proplist"] = normalized_props
    if query_stack:
        print_body[".query"] = query_stack

    try:
        try:
            raw_res = await client.post(f"{clean_path}/print", print_body)
            items = raw_res if isinstance(raw_res, list) else []
        except Exception as exc:
            logger.debug("Fallback cached_mikrotik_get tras fallo en %s/print: %s", clean_path, exc)
            fallback_data = await cached_mikrotik_get(
                redis=redis,
                tenant_id=tenant_id,
                router_id=router_id,
                endpoint=clean_path,
                client=client,
                refresh=False,
                ttl_seconds=5,
            )
            raw_items = fallback_data if isinstance(fallback_data, list) else []
            items = _filter_items_locally(raw_items, payload.filters, normalized_props)

        columns = _infer_columns(items)
        schema_source = "inferred"
        if not columns:
            ros_ver = router_obj.ros_version or "7.16"
            columns, schema_source = await _resolve_schema_via_inspect(redis, tenant_id, ros_ver, clean_path, client)
    finally:
        await client.close()

    reduction_pct = round(max(0.0, (1.0 - (len(normalized_props) / 35.0)) * 100.0), 1) if normalized_props else 0.0
    return DynamicLayer2CollectionResponse(
        ros_path=clean_path,
        is_singleton=False,
        supports_safe_mode=True,
        columns_schema=columns,
        items=items,
        available_rpc_actions=get_rpc_actions_for_path(clean_path),
        schema_source=schema_source,
        is_server_filtered=True,
        payload_reduction_pct=reduction_pct,
    )


@router.post(
    "/resource/{ros_path:path}",
    dependencies=[Depends(require_action("WEBFIG_L2_UNIVERSAL"))],
)
async def create_resource(
    router_id: uuid.UUID,
    ros_path: str,
    payload: DynamicLayer2WriteRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Creación universal de registros en Capa 2 protegida por Safe Mode."""
    assert_no_reserved_internal_keys(payload.attributes, field_name="attributes")
    clean_attrs = _strip_identity_keys(payload.attributes)
    clean_path = _validate_l2_path(ros_path)
    perm = await _get_user_perm(db, uuid.UUID(claims["tid"]), uuid.UUID(claims["sub"]), router_id)
    _check_l2_write_permission(claims, perm)

    tenant_id = uuid.UUID(claims["tid"])
    router_obj, client = await get_router_and_client(
        router_id, claims, db, require_write=True, required_perm_flag="can_write_layer2"
    )

    async def _action() -> Any:
        return await client.put(clean_path, clean_attrs)

    try:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear recurso Capa 2: /{clean_path}",
            ros_rest_method="PUT",
            ros_rest_path=clean_path,
            request_payload=clean_attrs,
            action_key="WEBFIG_L2_UNIVERSAL",
        )
        if intercepted is not None:
            return intercepted

        effective_safemode = payload.enable_safemode or await is_auto_safemode_enforced(tenant_id)
        res = (
            await execute_safe_mutation(client, clean_path, "create", _action, before_state=clean_attrs)
            if effective_safemode
            else await _action()
        )
    finally:
        await client.close()
    await invalidate_webfig_cache(from_deps_redis(), uuid.UUID(claims["tid"]), router_id, clean_path)

    await write_audit_log(
        session=db,
        tenant_id=uuid.UUID(claims["tid"]),
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "unknown"),
        actor_role=claims.get("rol", SystemRoleEnum.SUPPORT_L3.value),
        actor_ip=extract_client_ip(request),
        event_category="WEBFIG_L2",
        event_action="L2_RESOURCE_CREATED",
        actor_user_id=uuid.UUID(claims["sub"]),
        router_id=router_id,
        router_display_name=router_obj.display_name,
        ros_rest_method="PUT",
        ros_rest_endpoint=f"/rest/{clean_path}",
        idempotency_key=idempotency_key,
        after_state=clean_attrs,
        status_code=201,
    )
    await db.commit()
    return res


@router.patch(
    "/resource/{ros_path:path}/{item_id}",
    dependencies=[Depends(require_action("WEBFIG_L2_UNIVERSAL"))],
)
async def update_resource(
    router_id: uuid.UUID,
    ros_path: str,
    item_id: str,
    payload: DynamicLayer2WriteRequest | dict[str, Any],
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Edición universal de registro en Capa 2 con antes/después y Safe Mode."""
    attributes, enable_safemode = _extract_attributes_and_safemode(payload)
    clean_path = _validate_l2_path(ros_path)
    clean_item_id, full_path = _compose_l2_item_path(clean_path, item_id)
    perm = await _get_user_perm(db, uuid.UUID(claims["tid"]), uuid.UUID(claims["sub"]), router_id)
    _check_l2_write_permission(claims, perm)

    tenant_id = uuid.UUID(claims["tid"])
    router_obj, client = await get_router_and_client(
        router_id, claims, db, require_write=True, required_perm_flag="can_write_layer2"
    )

    if full_path in _KNOWN_SINGLETON_PATHS:
        try:
            before_state = await client.get(full_path)
            intercepted = await intercept_maker_checker_if_needed(
                db=db,
                claims=claims,
                router_id=router_id,
                summary=f"Actualizar singleton Capa 2: /{full_path}",
                ros_rest_method="POST",
                ros_rest_path=f"{full_path}/set",
                request_payload=attributes,
                previous_state_snapshot=before_state if isinstance(before_state, dict) else None,
                action_key="WEBFIG_L2_UNIVERSAL",
            )
            if intercepted is not None:
                return intercepted

            effective_safemode = enable_safemode or await is_auto_safemode_enforced(tenant_id)

            async def _action_singleton() -> Any:
                try:
                    return await client.post(f"{full_path}/set", attributes)
                except Exception as exc:
                    logger.debug("Fallback PATCH en %s tras fallo en /set: %s", full_path, exc)
                    return await client.patch(full_path, attributes)

            if effective_safemode:
                res = await execute_safe_mutation(
                    client,
                    full_path,
                    "update_singleton",
                    _action_singleton,
                    item_id=None,
                    before_state=before_state if isinstance(before_state, dict) else None,
                )
            else:
                res = await _action_singleton()
        finally:
            await client.close()

        if full_path == "system/identity" and isinstance(attributes, dict) and attributes.get("name"):
            new_ident = str(attributes["name"]).strip()
            if new_ident:
                router_obj.ros_identity = new_ident[:128]
                router_obj.display_name = new_ident[:120]
                await flush_or_handle_integrity(
                    db,
                    conflict_detail="Ya existe otro router con ese nombre visible en la empresa",
                )

        await invalidate_webfig_cache(from_deps_redis(), uuid.UUID(claims["tid"]), router_id, full_path)
        await write_audit_log(
            session=db,
            tenant_id=uuid.UUID(claims["tid"]),
            actor_username=str(claims.get("preferred_username") or claims.get("username") or "unknown"),
            actor_role=claims.get("rol", SystemRoleEnum.SUPPORT_L3.value),
            actor_ip=extract_client_ip(request),
            event_category="WEBFIG_L2",
            event_action="L2_SINGLETON_UPDATED",
            actor_user_id=uuid.UUID(claims["sub"]),
            router_id=router_id,
            router_display_name=router_obj.display_name,
            ros_rest_method="PATCH",
            ros_rest_endpoint=f"/rest/{full_path}",
            idempotency_key=idempotency_key,
            before_state=before_state if isinstance(before_state, dict) else None,
            after_state=attributes,
            status_code=200,
        )
        await commit_or_handle_integrity(
            db,
            conflict_detail="Ya existe otro router con ese nombre visible en la empresa",
        )
        return res

    try:
        before_state = await client.get(full_path)
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Actualizar recurso Capa 2: /{full_path}",
            ros_rest_method="PATCH",
            ros_rest_path=full_path,
            request_payload=attributes,
            previous_state_snapshot=before_state if isinstance(before_state, dict) else None,
            action_key="WEBFIG_L2_UNIVERSAL",
        )
        if intercepted is not None:
            return intercepted

        effective_safemode = enable_safemode or await is_auto_safemode_enforced(tenant_id)

        async def _action() -> Any:
            return await client.patch(full_path, attributes)

        if effective_safemode:
            res = await execute_safe_mutation(
                client,
                clean_path,
                "update",
                _action,
                item_id=clean_item_id,
                before_state=before_state if isinstance(before_state, dict) else None,
            )
        else:
            res = await _action()
    finally:
        await client.close()
    await invalidate_webfig_cache(from_deps_redis(), uuid.UUID(claims["tid"]), router_id, clean_path)

    await write_audit_log(
        session=db,
        tenant_id=uuid.UUID(claims["tid"]),
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "unknown"),
        actor_role=claims.get("rol", SystemRoleEnum.SUPPORT_L3.value),
        actor_ip=extract_client_ip(request),
        event_category="WEBFIG_L2",
        event_action="L2_RESOURCE_UPDATED",
        actor_user_id=uuid.UUID(claims["sub"]),
        router_id=router_id,
        router_display_name=router_obj.display_name,
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/{full_path}",
        idempotency_key=idempotency_key,
        before_state=before_state if isinstance(before_state, dict) else None,
        after_state=attributes,
        status_code=200,
    )
    await db.commit()
    return res


@router.patch(
    "/resource/{ros_path:path}",
    dependencies=[Depends(require_action("WEBFIG_L2_UNIVERSAL"))],
)
@router.patch(
    "/singleton/{ros_path:path}",
    dependencies=[Depends(require_action("WEBFIG_L2_UNIVERSAL"))],
)
async def update_singleton_resource(
    router_id: uuid.UUID,
    ros_path: str,
    payload: DynamicLayer2WriteRequest | dict[str, Any],
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Edición universal de recurso singleton en Capa 2 / Sistema / IP con antes/después y Safe Mode."""
    attributes, enable_safemode = _extract_attributes_and_safemode(payload)
    clean_path = _validate_l2_path(ros_path)
    perm = await _get_user_perm(db, uuid.UUID(claims["tid"]), uuid.UUID(claims["sub"]), router_id)
    _check_l2_write_permission(claims, perm)

    tenant_id = uuid.UUID(claims["tid"])
    router_obj, client = await get_router_and_client(
        router_id, claims, db, require_write=True, required_perm_flag="can_write_layer2"
    )
    try:
        before_state = await client.get(clean_path)
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Actualizar singleton Capa 2: /{clean_path}",
            ros_rest_method="POST",
            ros_rest_path=f"{clean_path}/set",
            request_payload=attributes,
            previous_state_snapshot=before_state if isinstance(before_state, dict) else None,
            action_key="WEBFIG_L2_UNIVERSAL",
        )
        if intercepted is not None:
            return intercepted

        effective_safemode = enable_safemode or await is_auto_safemode_enforced(tenant_id)

        async def _action_singleton() -> Any:
            try:
                return await client.post(f"{clean_path}/set", attributes)
            except Exception as exc:
                logger.debug("Fallback PATCH singleton en %s tras fallo en /set: %s", clean_path, exc)
                return await client.patch(clean_path, attributes)

        if effective_safemode:
            res = await execute_safe_mutation(
                client,
                clean_path,
                "update_singleton",
                _action_singleton,
                item_id=None,
                before_state=before_state if isinstance(before_state, dict) else None,
            )
        else:
            res = await _action_singleton()
    finally:
        await client.close()

    if clean_path == "system/identity" and isinstance(attributes, dict) and attributes.get("name"):
        new_ident = str(attributes["name"]).strip()
        if new_ident:
            router_obj.ros_identity = new_ident[:128]
            router_obj.display_name = new_ident[:120]
            await flush_or_handle_integrity(
                db,
                conflict_detail="Ya existe otro router con ese nombre visible en la empresa",
            )

    await invalidate_webfig_cache(from_deps_redis(), uuid.UUID(claims["tid"]), router_id, clean_path)

    await write_audit_log(
        session=db,
        tenant_id=uuid.UUID(claims["tid"]),
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "unknown"),
        actor_role=claims.get("rol", SystemRoleEnum.SUPPORT_L3.value),
        actor_ip=extract_client_ip(request),
        event_category="WEBFIG_L2",
        event_action="L2_SINGLETON_UPDATED",
        actor_user_id=uuid.UUID(claims["sub"]),
        router_id=router_id,
        router_display_name=router_obj.display_name,
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/{clean_path}",
        idempotency_key=idempotency_key,
        before_state=before_state if isinstance(before_state, dict) else None,
        after_state=attributes,
        status_code=200,
    )
    await commit_or_handle_integrity(
        db,
        conflict_detail="Ya existe otro router con ese nombre visible en la empresa",
    )
    return res


update_resource_singleton = update_singleton_resource


@router.delete(
    "/resource/{ros_path:path}/{item_id}",
    dependencies=[Depends(require_action("WEBFIG_L2_UNIVERSAL"))],
)
async def delete_resource(
    router_id: uuid.UUID,
    ros_path: str,
    item_id: str,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Eliminación universal protegida de registros en Capa 2."""
    clean_path = _validate_l2_path(ros_path)
    clean_item_id, full_path = _compose_l2_item_path(clean_path, item_id)
    perm = await _get_user_perm(db, uuid.UUID(claims["tid"]), uuid.UUID(claims["sub"]), router_id)
    _check_l2_write_permission(claims, perm)

    router_obj, client = await get_router_and_client(
        router_id, claims, db, require_write=True, required_perm_flag="can_write_layer2"
    )
    try:
        before_state = await client.get(full_path)
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Eliminar recurso Capa 2: /{full_path}",
            ros_rest_method="DELETE",
            ros_rest_path=full_path,
            request_payload=_strip_identity_keys(before_state) if isinstance(before_state, dict) else {},
            previous_state_snapshot=before_state if isinstance(before_state, dict) else None,
            action_key="WEBFIG_L2_UNIVERSAL",
        )
        if intercepted is not None:
            return intercepted

        async def _action() -> Any:
            return await client.delete(full_path)

        res = await execute_safe_mutation(
            client,
            clean_path,
            "delete",
            _action,
            item_id=clean_item_id,
            before_state=before_state if isinstance(before_state, dict) else None,
        )
    finally:
        await client.close()
    await invalidate_webfig_cache(from_deps_redis(), uuid.UUID(claims["tid"]), router_id, clean_path)

    await write_audit_log(
        session=db,
        tenant_id=uuid.UUID(claims["tid"]),
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "unknown"),
        actor_role=claims.get("rol", SystemRoleEnum.SUPPORT_L3.value),
        actor_ip=extract_client_ip(request),
        event_category="WEBFIG_L2",
        event_action="L2_RESOURCE_DELETED",
        actor_user_id=uuid.UUID(claims["sub"]),
        router_id=router_id,
        router_display_name=router_obj.display_name,
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/{full_path}",
        idempotency_key=idempotency_key,
        before_state=before_state if isinstance(before_state, dict) else None,
        status_code=200,
    )
    await db.commit()
    return res


async def _apply_single_bulk_op(
    client: Any,
    clean_path: str,
    action: str,
    item_id: str,
    comment: str | None,
) -> dict[str, Any]:
    """Ejecuta una operación individual dentro de un lote de Capa 2."""
    clean_item_id, full_path = _compose_l2_item_path(clean_path, item_id)
    if action == "remove":
        await client.delete(full_path)
        return {"item_id": clean_item_id, "status": "DELETED"}
    patch_body: dict[str, Any] = {}
    if action == "enable":
        patch_body["disabled"] = "false"
    elif action == "disable":
        patch_body["disabled"] = "true"
    elif action == "comment":
        patch_body["comment"] = comment or ""
    await client.patch(full_path, patch_body)
    return {"item_id": clean_item_id, "status": "UPDATED", "applied": patch_body}


async def _execute_bulk_on_client(
    client: Any,
    tenant_id: uuid.UUID,
    clean_path: str,
    action: str,
    item_ids: list[str],
    comment: str | None,
    enable_safemode: bool = True,
) -> dict[str, Any]:
    """Aplica un lote de Capa 2 por cada item_id usando _apply_single_bulk_op bajo Safe Mode opcional."""
    validated_path = _validate_l2_path(clean_path)
    if action not in ("enable", "disable", "comment", "remove"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Acción masiva de Capa 2 no soportada: '{action}'",
        )
    for item_id in item_ids:
        _compose_l2_item_path(validated_path, item_id)

    results: list[dict[str, Any]] = []

    async def _batch_action() -> list[dict[str, Any]]:
        for item_id in item_ids:
            res_item = await _apply_single_bulk_op(client, validated_path, action, item_id, comment)
            results.append(res_item)
        return results

    effective_safemode = enable_safemode or await is_auto_safemode_enforced(tenant_id)
    if effective_safemode:
        await execute_safe_mutation(client, validated_path, f"bulk_{action}", _batch_action, allow_noop=True)
    else:
        await _batch_action()

    return {
        "ros_path": validated_path,
        "action": action,
        "total_requested": len(item_ids),
        "succeeded_count": len(results),
        "failed_count": 0,
        "safemode_applied": effective_safemode,
        "results": results,
    }


@router.post(
    "/bulk/{ros_path:path}",
    response_model=DynamicLayer2BulkResponse,
    dependencies=[Depends(require_action("WEBFIG_L2_BULK_OPS"))],
)
async def execute_bulk_operation(
    router_id: uuid.UUID,
    ros_path: str,
    payload: DynamicLayer2BulkRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> DynamicLayer2BulkResponse:
    """Operaciones por lote (enable, disable, comment, remove) bajo ventana única de Safe Mode (60s)."""
    clean_path = _validate_l2_path(ros_path)
    for item_id in payload.item_ids:
        _compose_l2_item_path(clean_path, item_id)
    perm = await _get_user_perm(db, uuid.UUID(claims["tid"]), uuid.UUID(claims["sub"]), router_id)
    _check_l2_write_permission(claims, perm, required_flag="can_bulk_edit_l2")
    tenant_id = uuid.UUID(claims["tid"])
    router_obj, client = await get_router_and_client(
        router_id, claims, db, require_write=True, required_perm_flag="can_bulk_edit_l2"
    )

    try:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Bulk L2 ({payload.action}) en /{clean_path} ({len(payload.item_ids)} ítems)",
            ros_rest_method="DELETE" if payload.action == "remove" else "PATCH",
            ros_rest_path=clean_path,
            request_payload={
                "action": payload.action,
                "item_ids": list(payload.item_ids),
                "comment": payload.comment,
                "enable_safemode": payload.enable_safemode,
            },
            action_key="WEBFIG_L2_BULK_OPS",
            trusted_deferred_op="webfig_l2_bulk",
        )
        if intercepted is not None:
            return intercepted  # type: ignore[return-value]

        bulk_res = await _execute_bulk_on_client(
            client=client,
            tenant_id=tenant_id,
            clean_path=clean_path,
            action=payload.action,
            item_ids=list(payload.item_ids),
            comment=payload.comment,
            enable_safemode=payload.enable_safemode,
        )
    finally:
        await client.close()

    await invalidate_webfig_cache(from_deps_redis(), tenant_id, router_id, clean_path)
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "unknown"),
        actor_role=claims.get("rol", SystemRoleEnum.SUPPORT_L3.value),
        actor_ip=extract_client_ip(request),
        event_category="WEBFIG_L2",
        event_action="L2_BULK_MUTATION_EXECUTED",
        actor_user_id=uuid.UUID(claims["sub"]),
        router_id=router_id,
        router_display_name=router_obj.display_name,
        ros_rest_method="PATCH" if payload.action != "remove" else "DELETE",
        ros_rest_endpoint=f"/rest/{clean_path}",
        idempotency_key=idempotency_key,
        after_state={"action": payload.action, "item_ids": payload.item_ids, "comment": payload.comment},
        status_code=200,
    )
    await db.commit()
    return DynamicLayer2BulkResponse(
        ros_path=clean_path,
        action=payload.action,
        total_requested=len(payload.item_ids),
        succeeded_count=int(bulk_res["succeeded_count"]),
        failed_count=0,
        safemode_applied=bool(bulk_res["safemode_applied"]),
        results=list(bulk_res["results"]),
    )


async def _fetch_live_submenu_rsc(client: Any, clean_path: str, mode: str) -> str:
    """Obtiene el bloque .rsc en vivo del submenú mediante /export o síntesis determinista."""
    try:
        export_args = {"terse": "true"} if mode == "terse" else {"compact": "true"}
        raw_export = await client.post(f"{clean_path}/export", export_args)
        if isinstance(raw_export, str) and raw_export.strip():
            return raw_export.strip() + "\n"
        if isinstance(raw_export, dict) and str(raw_export.get("ret", "")).strip():
            return str(raw_export["ret"]).strip() + "\n"
    except Exception as exc:
        logger.debug("Fallback a síntesis .rsc desde GET /rest/%s: %s", clean_path, exc)

    raw_items = await client.get(clean_path)
    items = [raw_items] if isinstance(raw_items, dict) else (raw_items if isinstance(raw_items, list) else [])
    return _synthesize_rsc_from_items(clean_path, items)


async def _fetch_latest_backup_section(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    router_id: uuid.UUID,
    clean_path: str,
) -> tuple[str, str | None]:
    """Busca el último respaldo en router_backups y extrae la sección CLI correspondiente."""
    stmt = (
        select(RouterBackup)
        .where(RouterBackup.tenant_id == tenant_id, RouterBackup.router_id == router_id)
        .order_by(desc(RouterBackup.created_at))
        .limit(1)
    )
    res = await db.execute(stmt)
    latest_bk = res.scalar_one_or_none() if res is not None and hasattr(res, "scalar_one_or_none") else None
    if not isinstance(latest_bk, RouterBackup):
        return f"/{clean_path.replace('/', ' ')}\n", None

    try:
        aad = f"{tenant_id}:{router_id}".encode()
        full_rsc = decrypt_aes_gcm(latest_bk.rsc_ciphertext, latest_bk.rsc_iv, latest_bk.rsc_tag, aad).decode("utf-8")
        section = _extract_rsc_section_for_path(full_rsc, clean_path)
        ts_str = latest_bk.created_at.isoformat() if latest_bk.created_at else None
        return (section + "\n" if section else f"/{clean_path.replace('/', ' ')}\n"), ts_str
    except Exception as exc:
        logger.debug("No se pudo desencriptar último backup para diff L2: %s", exc)
        return f"/{clean_path.replace('/', ' ')}\n", None


@router.post(
    "/export/{ros_path:path}",
    response_model=DynamicLayer2ExportResponse,
    dependencies=[Depends(require_action("WEBFIG_L2_EXPORT_RSC", allow_read_only=True))],
)
async def export_layer2_submenu(
    router_id: uuid.UUID,
    ros_path: str,
    payload: DynamicLayer2ExportRequest,
    request: Request,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> DynamicLayer2ExportResponse:
    """Exportación contextual .rsc de un submenú de Capa 2 y comparación Diff contra el último respaldo Git."""
    clean_path = _validate_l2_path(ros_path)
    tenant_id = uuid.UUID(claims["tid"])
    router_obj, client = await get_router_and_client(
        router_id, claims, db, require_write=False, required_perm_flag="can_export_l2_rsc"
    )
    try:
        live_rsc = await _fetch_live_submenu_rsc(client, clean_path, payload.mode)
    finally:
        await client.close()
    backup_rsc, latest_ts = (
        await _fetch_latest_backup_section(db, tenant_id, router_id, clean_path)
        if payload.compare_with_latest_backup
        else ("", None)
    )

    cli_header = f"/{clean_path.replace('/', ' ')}"
    diff_lines = list(
        difflib.unified_diff(
            backup_rsc.splitlines(),
            live_rsc.splitlines(),
            fromfile=f"backup:{cli_header}",
            tofile=f"live:{cli_header}",
            lineterm="",
        )
    )
    unified_diff = "\n".join(diff_lines)
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "unknown"),
        actor_role=claims.get("rol", SystemRoleEnum.SUPPORT_L3.value),
        actor_ip=extract_client_ip(request),
        event_category="WEBFIG_L2",
        event_action="L2_SUBMENU_EXPORTED",
        actor_user_id=uuid.UUID(claims["sub"]),
        router_id=router_id,
        router_display_name=router_obj.display_name,
        ros_rest_method="POST",
        ros_rest_endpoint=f"/rest/{clean_path}/export",
        after_state={"mode": payload.mode, "has_drift": bool(unified_diff)},
        status_code=200,
    )
    await db.commit()
    return DynamicLayer2ExportResponse(
        ros_path=clean_path,
        cli_header=cli_header,
        live_rsc_text=live_rsc,
        backup_rsc_text=backup_rsc,
        unified_diff=unified_diff,
        has_drift=bool(unified_diff),
        latest_backup_timestamp=latest_ts,
    )


def _resolve_rpc_target_and_args(
    clean_path: str,
    payload: DynamicLayer2CommandRequest,
) -> tuple[str, dict[str, Any], Layer2RpcActionDescriptor | None]:
    """Resuelve el endpoint REST final, inyecta el ID de fila si aplica y retorna el descriptor RPC."""
    args = dict(payload.arguments)
    raw_action = (payload.action or "").strip().strip("/")
    if not raw_action:
        descriptor: Layer2RpcActionDescriptor | None = None
        if "/" in clean_path:
            parent_path, last_seg = clean_path.rsplit("/", 1)
            parent_catalog = get_rpc_actions_for_path(parent_path)
            descriptor = next(
                (d for d in parent_catalog if d.action == last_seg or d.ros_endpoint == clean_path),
                None,
            )
        if payload.item_id:
            clean_item_id = _validate_l2_item_id(payload.item_id)
            id_key = descriptor.id_param_key if descriptor else "numbers"
            args.setdefault(id_key, clean_item_id)
        return clean_path, args, descriptor

    if not _RPC_ACTION_REGEX.match(raw_action) or ".." in raw_action:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Acción RPC inválida o sospechosa: '{payload.action}'",
        )
    target_ep = _validate_l2_path(f"{clean_path}/{raw_action}")
    catalog = get_rpc_actions_for_path(clean_path)
    descriptor = next((d for d in catalog if d.action == raw_action or d.ros_endpoint == target_ep), None)
    if payload.item_id:
        clean_item_id = _validate_l2_item_id(payload.item_id)
        id_key = descriptor.id_param_key if descriptor else "numbers"
        args.setdefault(id_key, clean_item_id)
    return target_ep, args, descriptor


@router.post(
    "/command/{ros_path:path}",
    dependencies=[Depends(require_action("WEBFIG_L2_RPC_COMMANDS"))],
)
async def execute_command(
    router_id: uuid.UUID,
    ros_path: str,
    payload: DynamicLayer2CommandRequest,
    request: Request,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Ejecución controlada de acciones RPC vía REST (ej. certificate/sign, certificate/add-acme, container/start)."""
    assert_no_reserved_internal_keys(payload.arguments, field_name="arguments")
    clean_path = _validate_l2_path(ros_path)
    target_ep, rpc_args, descriptor = _resolve_rpc_target_and_args(clean_path, payload)
    assert_no_reserved_internal_keys(rpc_args, field_name="arguments")

    perm = await _get_user_perm(db, uuid.UUID(claims["tid"]), uuid.UUID(claims["sub"]), router_id)
    _check_l2_write_permission(claims, perm, required_flag="can_execute_l2_rpc")
    tenant_id = uuid.UUID(claims["tid"])
    router_obj, client = await get_router_and_client(
        router_id, claims, db, require_write=True, required_perm_flag="can_execute_l2_rpc"
    )

    async def _rpc_call() -> Any:
        return await client.post(target_ep, rpc_args)

    try:
        rpc_action_type = (
            CriticalActionTypeEnum.BACKUP_RESTORE_OR_CUSTOM_SCRIPT
            if descriptor and descriptor.requires_maker_checker
            else CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE
        )
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Acción RPC Capa 2: /{target_ep}",
            ros_rest_method="POST",
            ros_rest_path=target_ep,
            request_payload=rpc_args,
            action_type=rpc_action_type,
            action_key="WEBFIG_L2_RPC_COMMANDS",
        )
        if intercepted is not None:
            return intercepted

        use_sm = (
            payload.enable_safemode
            or (descriptor.requires_safemode if descriptor else False)
            or await is_auto_safemode_enforced(tenant_id)
        )
        res = (
            await execute_safe_mutation(client, target_ep, "rpc", _rpc_call, allow_noop=True)
            if use_sm
            else await _rpc_call()
        )
    finally:
        await client.close()
    await invalidate_webfig_cache(from_deps_redis(), uuid.UUID(claims["tid"]), router_id, clean_path)

    await write_audit_log(
        session=db,
        tenant_id=uuid.UUID(claims["tid"]),
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "unknown"),
        actor_role=claims.get("rol", SystemRoleEnum.SUPPORT_L3.value),
        actor_ip=extract_client_ip(request),
        event_category="WEBFIG_L2",
        event_action="L2_COMMAND_EXECUTED",
        actor_user_id=uuid.UUID(claims["sub"]),
        router_id=router_id,
        router_display_name=router_obj.display_name,
        ros_rest_method="POST",
        ros_rest_endpoint=f"/rest/{target_ep}",
        after_state={"input": rpc_args, "output": res},
        status_code=200,
    )
    await db.commit()
    return res


def from_deps_redis() -> Any:
    from src.redis_layer.client import get_redis_client

    return get_redis_client()


async def _get_user_perm(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    router_id: uuid.UUID,
) -> UserRouterPermission | None:
    stmt = select(UserRouterPermission).where(
        UserRouterPermission.tenant_id == tenant_id,
        UserRouterPermission.user_id == user_id,
        UserRouterPermission.router_id == router_id,
    )
    return (await db.execute(stmt)).scalar_one_or_none()
