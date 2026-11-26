# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import html
import re
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.models.ipam import FiberCutStatusEnum, FieldOrderStatusEnum

_MAX_SIGNATURE_SVG_BYTES = 65536
_MAX_SVG_ELEMENTS = 2000
_MAX_SVG_DEPTH = 32
_SVG_NS = "http://www.w3.org/2000/svg"
_ALLOWED_SVG_NAMESPACES = frozenset(
    {"", _SVG_NS, "http://www.w3.org/XML/1998/namespace", "http://www.w3.org/1999/xlink"}
)
_ALLOWED_SVG_TAGS = frozenset(
    {"svg", "g", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "tspan"}
)
_ALLOWED_SVG_ATTRS = frozenset(
    {
        "id",
        "class",
        "xmlns",
        "version",
        "baseprofile",
        "viewbox",
        "preserveaspectratio",
        "width",
        "height",
        "x",
        "y",
        "dx",
        "dy",
        "x1",
        "y1",
        "x2",
        "y2",
        "cx",
        "cy",
        "r",
        "rx",
        "ry",
        "d",
        "points",
        "fill",
        "fill-opacity",
        "fill-rule",
        "stroke",
        "stroke-width",
        "stroke-linecap",
        "stroke-linejoin",
        "stroke-dasharray",
        "stroke-dashoffset",
        "stroke-opacity",
        "stroke-miterlimit",
        "opacity",
        "transform",
        "clip-rule",
        "font-family",
        "font-size",
        "font-weight",
        "font-style",
        "text-anchor",
        "dominant-baseline",
        "letter-spacing",
        "vector-effect",
        "role",
        "aria-label",
        "aria-hidden",
        "focusable",
    }
)
_DANGEROUS_SVG_CONTENT_RE = re.compile(
    r"(javascript:|vbscript:|data:text/html|data:image/svg\+xml|expression\(|@import|url\()",
    re.IGNORECASE,
)
_PNG_DATA_URI_RE = re.compile(r"^data:image/png;base64,[A-Za-z0-9+/]+=*$")


def _split_xml_qname(qname: str) -> tuple[str, str]:
    if qname.startswith("{") and "}" in qname:
        ns, local = qname[1:].split("}", 1)
        return ns, local.lower()
    return "", qname.lower()


def _has_dangerous_decoded_value(value: str) -> bool:
    decoded = html.unescape(value)
    normalized = re.sub(r"[\x00-\x20\x7f]+", "", decoded)
    return bool(_DANGEROUS_SVG_CONTENT_RE.search(normalized))


def _validate_svg_element(elem: ET.Element, depth: int, counter: list[int]) -> None:
    if depth > _MAX_SVG_DEPTH:
        raise ValueError("La firma SVG excede la profundidad XML máxima permitida")
    counter[0] += 1
    if counter[0] > _MAX_SVG_ELEMENTS:
        raise ValueError("La firma SVG excede el número máximo de elementos permitidos")
    ns, tag = _split_xml_qname(elem.tag)
    if ns not in ("", _SVG_NS) or tag not in _ALLOWED_SVG_TAGS:
        raise ValueError(f"La firma SVG contiene elemento o espacio de nombres no permitido: '{tag}'")
    if elem.text and _has_dangerous_decoded_value(elem.text):
        raise ValueError("La firma SVG contiene directivas o scripts potencialmente peligrosos")
    if elem.tail and _has_dangerous_decoded_value(elem.tail):
        raise ValueError("La firma SVG contiene directivas o scripts potencialmente peligrosos")
    for attr_key, attr_val in elem.attrib.items():
        attr_ns, attr_local = _split_xml_qname(attr_key)
        if (
            attr_ns not in _ALLOWED_SVG_NAMESPACES
            or attr_local.startswith("on")
            or attr_local not in _ALLOWED_SVG_ATTRS
        ):
            raise ValueError(f"La firma SVG contiene atributo no permitido: '{attr_local}'")
        if _has_dangerous_decoded_value(attr_val):
            raise ValueError("La firma SVG contiene directivas o scripts potencialmente peligrosos")
    for child in elem:
        _validate_svg_element(child, depth + 1, counter)


def _validate_sanitized_svg_xml(cleaned: str) -> None:
    if re.search(r"<!|<\?", cleaned):
        raise ValueError("La firma SVG contiene declaraciones XML/DTD no permitidas")
    try:
        root = ET.fromstring(cleaned)
    except ET.ParseError as exc:
        raise ValueError("La firma SVG no es un documento XML/SVG válido") from exc
    root_ns, root_tag = _split_xml_qname(root.tag)
    if root_ns not in ("", _SVG_NS) or root_tag != "svg":
        raise ValueError("La firma SVG debe tener un elemento raíz <svg> válido")
    _validate_svg_element(root, 1, [0])


class FieldOrderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_service_id: uuid.UUID
    assigned_tech_id: Optional[uuid.UUID] = None
    notes: Optional[str] = None


class FieldOrderUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assigned_tech_id: Optional[uuid.UUID] = None
    status: Optional[FieldOrderStatusEnum] = None
    onu_scanned_serial: Optional[str] = Field(None, max_length=64)
    onu_scanned_mac: Optional[str] = Field(None, max_length=17)
    detected_mode: Optional[str] = Field(None, max_length=20)
    notes: Optional[str] = None


class FieldOrderResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    customer_service_id: uuid.UUID
    assigned_tech_id: Optional[uuid.UUID]
    status: FieldOrderStatusEnum
    onu_scanned_serial: Optional[str]
    onu_scanned_mac: Optional[str]
    detected_mode: Optional[str]
    ping_avg_ms: Optional[Decimal]
    ping_loss_pct: Optional[Decimal]
    traffic_rx_kbps: Optional[Decimal]
    traffic_tx_kbps: Optional[Decimal]
    tech_latitude: Optional[Decimal]
    tech_longitude: Optional[Decimal]
    customer_signature_svg: Optional[str] = None
    notes: Optional[str]
    certified_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class FieldVerifySubscriberRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_service_id: uuid.UUID
    onu_scanned_serial: Optional[str] = Field(default=None, max_length=64)
    onu_scanned_mac: Optional[str] = Field(default=None, max_length=17)


class FieldVerifySubscriberResponse(BaseModel):
    customer_service_id: uuid.UUID
    session_active: bool
    connection_type: str = "PPPOE"
    uptime_seconds: int = 0
    assigned_ipv4: Optional[str] = None
    assigned_ipv6_prefix: Optional[str] = None
    detected_mac: Optional[str] = None
    detected_mode: str = "UNKNOWN"
    ping_success: bool = False
    ping_avg_ms: Optional[Decimal] = None
    ping_loss_pct: Decimal = Decimal("0.00")
    traffic_rx_kbps: Decimal = Decimal("0.00")
    traffic_tx_kbps: Decimal = Decimal("0.00")
    status_summary: str = "Verificación completada"


class FieldCertifyOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: Optional[uuid.UUID] = None
    customer_service_id: Optional[uuid.UUID] = None
    onu_scanned_serial: str = Field(default="ONU-CERTIFIED", min_length=2)
    onu_scanned_mac: Optional[str] = None
    tech_latitude: Optional[Decimal] = Field(default=None, ge=Decimal("-90"), le=Decimal("90"))
    tech_longitude: Optional[Decimal] = Field(default=None, ge=Decimal("-180"), le=Decimal("180"))
    customer_signature_svg: Optional[str] = Field(default=None, max_length=_MAX_SIGNATURE_SVG_BYTES)
    notes: Optional[str] = None

    @field_validator("customer_signature_svg", mode="before")
    @classmethod
    def _validate_signature_svg(cls, v: object) -> Optional[str]:
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("La firma SVG debe ser una cadena de texto válida")
        cleaned = v.strip()
        if not cleaned:
            return None
        if len(cleaned.encode("utf-8")) > _MAX_SIGNATURE_SVG_BYTES:
            raise ValueError("La firma SVG excede el límite máximo permitido (64 KB)")
        if _PNG_DATA_URI_RE.fullmatch(cleaned):
            return cleaned
        _validate_sanitized_svg_xml(cleaned)
        return cleaned


class FiberCutIncidentResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    router_id: uuid.UUID
    pon_port: str
    optical_box: Optional[str]
    affected_onus_count: int
    status: FiberCutStatusEnum
    incident_summary: str
    detected_at: datetime
    resolved_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
