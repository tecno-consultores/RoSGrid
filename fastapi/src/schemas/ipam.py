# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import ipaddress
import math
import re
import unicodedata
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.core.dispatch_security import validate_ros_item_id_value
from src.models.ipam import (
    AuthBackendEnum,
    CustomerServiceStatusEnum,
    CustomerServiceTypeEnum,
    IPAddressStatusEnum,
    IPFamilyEnum,
    IPPrefixRoleEnum,
    IPPrefixStatusEnum,
    ONUModeEnum,
)


class IPAMVrfCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=1, max_length=64)
    route_distinguisher: Optional[str] = Field(None, max_length=32)
    description: Optional[str] = Field(None, max_length=255)


class IPAMVrfUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Optional[str] = Field(None, min_length=1, max_length=64)
    route_distinguisher: Optional[str] = Field(None, max_length=32)
    description: Optional[str] = Field(None, max_length=255)


class IPAMVrfResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    name: str
    route_distinguisher: Optional[str]
    description: Optional[str]
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class IPAMPrefixCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vrf_id: uuid.UUID
    parent_id: Optional[uuid.UUID] = None
    prefix: str = Field(..., description="Notación CIDR ej: 100.64.0.0/10 o 2803:cafe::/32")
    ip_family: IPFamilyEnum
    role: IPPrefixRoleEnum = IPPrefixRoleEnum.CUSTOMER_RESIDENTIAL
    status: IPPrefixStatusEnum = IPPrefixStatusEnum.ACTIVE
    is_pool: bool = False
    default_child_prefix_len: Optional[int] = Field(None, ge=1, le=128)
    description: Optional[str] = Field(None, max_length=255)


class IPAMPrefixUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Optional[IPPrefixRoleEnum] = None
    status: Optional[IPPrefixStatusEnum] = None
    is_pool: Optional[bool] = None
    default_child_prefix_len: Optional[int] = Field(None, ge=1, le=128)
    description: Optional[str] = Field(None, max_length=255)


class IPAMPrefixResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    vrf_id: uuid.UUID
    parent_id: Optional[uuid.UUID]
    prefix: str
    ip_family: IPFamilyEnum
    role: IPPrefixRoleEnum
    status: IPPrefixStatusEnum
    is_pool: bool
    default_child_prefix_len: Optional[int]
    utilization_pct: Optional[Decimal] = Decimal("0.00")
    description: Optional[str]
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

    @field_validator("prefix", mode="before")
    @classmethod
    def _coerce_prefix_to_str(cls, v: Any) -> str:
        return str(v) if v is not None else ""


class IPAMPrefixNextAvailableResponse(BaseModel):
    prefix_id: uuid.UUID
    next_available: str
    ip_family: IPFamilyEnum
    is_subnet: bool = False
    message: str = "Recurso libre encontrado exitosamente"


class IPAMAddressCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prefix_id: uuid.UUID
    address: str = Field(..., description="Dirección IP ej: 100.64.10.155/32 o 2803:cafe:1::1/64")
    ip_family: IPFamilyEnum
    status: IPAddressStatusEnum = IPAddressStatusEnum.ALLOCATED
    router_id: Optional[uuid.UUID] = None
    interface_name: Optional[str] = Field(None, max_length=64)
    mac_address: Optional[str] = Field(None, max_length=17)
    dns_ptr: Optional[str] = Field(None, max_length=255)
    description: Optional[str] = Field(None, max_length=255)


class IPAMAddressUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Optional[IPAddressStatusEnum] = None
    router_id: Optional[uuid.UUID] = None
    interface_name: Optional[str] = Field(None, max_length=64)
    mac_address: Optional[str] = Field(None, max_length=17)
    dns_ptr: Optional[str] = Field(None, max_length=255)
    description: Optional[str] = Field(None, max_length=255)


class IPAMAddressResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    prefix_id: uuid.UUID
    address: str
    ip_family: IPFamilyEnum
    status: IPAddressStatusEnum
    router_id: Optional[uuid.UUID]
    interface_name: Optional[str]
    mac_address: Optional[str]
    dns_ptr: Optional[str]
    description: Optional[str]
    soft_lock_until: Optional[datetime]
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

    @field_validator("address", mode="before")
    @classmethod
    def _coerce_address_to_str(cls, v: Any) -> str:
        return str(v) if v is not None else ""


_SAFE_BANDWIDTH_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9ÁÉÍÓÚÜÑáéíóúüñ ._:/()+-]+$")


def _validate_bandwidth_profile_identifier(
    val: Optional[str],
    *,
    field_name: str,
    min_len: int,
) -> Optional[str]:
    if val is None:
        return None
    cleaned = unicodedata.normalize("NFKC", val).strip()
    if len(cleaned) < min_len or len(cleaned) > 64:
        raise ValueError(f"El campo '{field_name}' debe tener entre {min_len} y 64 caracteres")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned) or not _SAFE_BANDWIDTH_IDENTIFIER_RE.fullmatch(cleaned):
        raise ValueError(f"El campo '{field_name}' contiene caracteres no permitidos para RouterOS")
    return cleaned


class BandwidthProfileCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=2, max_length=64)
    rate_down_kbps: int = Field(..., gt=0, le=2_147_483_647)
    rate_up_kbps: int = Field(..., gt=0, le=2_147_483_647)
    burst_down_kbps: int = Field(0, ge=0, le=2_147_483_647)
    burst_up_kbps: int = Field(0, ge=0, le=2_147_483_647)
    burst_threshold_down_kbps: int = Field(0, ge=0, le=2_147_483_647)
    burst_threshold_up_kbps: int = Field(0, ge=0, le=2_147_483_647)
    burst_time_seconds: int = Field(8, ge=1, le=60)
    priority: int = Field(8, ge=1, le=8)
    queue_type: str = Field("pcq-download-default", min_length=1, max_length=64)

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        cleaned = _validate_bandwidth_profile_identifier(v, field_name="name", min_len=2)
        assert cleaned is not None
        return cleaned

    @field_validator("queue_type")
    @classmethod
    def validate_queue_type(cls, v: str) -> str:
        cleaned = _validate_bandwidth_profile_identifier(v, field_name="queue_type", min_len=1)
        assert cleaned is not None
        return cleaned


class BandwidthProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Optional[str] = Field(None, min_length=2, max_length=64)
    rate_down_kbps: Optional[int] = Field(None, gt=0, le=2_147_483_647)
    rate_up_kbps: Optional[int] = Field(None, gt=0, le=2_147_483_647)
    burst_down_kbps: Optional[int] = Field(None, ge=0, le=2_147_483_647)
    burst_up_kbps: Optional[int] = Field(None, ge=0, le=2_147_483_647)
    burst_threshold_down_kbps: Optional[int] = Field(None, ge=0, le=2_147_483_647)
    burst_threshold_up_kbps: Optional[int] = Field(None, ge=0, le=2_147_483_647)
    burst_time_seconds: Optional[int] = Field(None, ge=1, le=60)
    priority: Optional[int] = Field(None, ge=1, le=8)
    queue_type: Optional[str] = Field(None, min_length=1, max_length=64)

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: Optional[str]) -> Optional[str]:
        return _validate_bandwidth_profile_identifier(v, field_name="name", min_len=2)

    @field_validator("queue_type")
    @classmethod
    def validate_queue_type(cls, v: Optional[str]) -> Optional[str]:
        return _validate_bandwidth_profile_identifier(v, field_name="queue_type", min_len=1)


class BandwidthProfileResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    name: str
    rate_down_kbps: int
    rate_up_kbps: int
    burst_down_kbps: int
    burst_up_kbps: int
    burst_threshold_down_kbps: int
    burst_threshold_up_kbps: int
    burst_time_seconds: int
    priority: int
    queue_type: str
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


def _normalize_service_type_input(val: Any) -> Any:
    """Normaliza alias operativos FTTH hacia valores canónicos de CustomerServiceTypeEnum."""
    if not isinstance(val, str):
        return val
    upper_val = val.strip().upper()
    alias_map = {
        "FTTH_GPON": CustomerServiceTypeEnum.PPPOE.value,
        "FTTH_PPPOE": CustomerServiceTypeEnum.PPPOE.value,
        "GPON": CustomerServiceTypeEnum.PPPOE.value,
        "FTTH_DHCP": CustomerServiceTypeEnum.DHCP.value,
        "IPOE": CustomerServiceTypeEnum.DHCP.value,
    }
    return alias_map.get(upper_val, upper_val)


def _normalize_onu_mode_input(val: Any) -> Any:
    """Normaliza alias operativos de modo ONU hacia valores canónicos de ONUModeEnum."""
    if not isinstance(val, str):
        return val
    upper_val = val.strip().upper()
    alias_map = {
        "ROUTER_NAT": ONUModeEnum.ROUTER.value,
        "NAT": ONUModeEnum.ROUTER.value,
        "ONT_ROUTER": ONUModeEnum.ROUTER.value,
        "ONU_BRIDGE": ONUModeEnum.BRIDGE.value,
    }
    return alias_map.get(upper_val, upper_val)


_FORBIDDEN_SUBSCRIBER_ID_CHARS: frozenset[str] = frozenset({"&", "=", '"', "$", "'", "`", ";"})
_FORBIDDEN_CUSTOMER_ENDPOINT_CHARS: frozenset[str] = _FORBIDDEN_SUBSCRIBER_ID_CHARS | frozenset(
    {"/", "\\", "?", "#", "%"}
)


def _validate_subscriber_identifier_value(val: Any, *, field_name: str) -> Optional[str]:
    """Valida identificadores de abonado y usuarios PPPoE contra traversal o inyección de query strings/CLI."""
    if val is None:
        return None
    cleaned = validate_ros_item_id_value(val, field_name=field_name)
    if len(cleaned) > 64:
        raise ValueError(f"Identificador {field_name} excede 64 caracteres: '{val}'")
    if cleaned.startswith(".") or any(ch in _FORBIDDEN_SUBSCRIBER_ID_CHARS for ch in cleaned):
        raise ValueError(f"Identificador {field_name} contiene caracteres prohibidos: '{val}'")
    return cleaned


def resolve_customer_endpoint_fallback(customer_name: Any) -> Optional[str]:
    """Normaliza y valida customer_name como respaldo seguro de endpoint_identifier (<= 64 chars)."""
    if not isinstance(customer_name, str):
        return None
    cleaned = unicodedata.normalize("NFKC", customer_name).strip()[:64].strip()
    if not cleaned:
        return None
    if cleaned in {".", ".."} or ".." in cleaned or cleaned.startswith("."):
        raise ValueError(f"Identificador customer_name inválido o sospechoso: '{customer_name}'")
    if any(
        ch in _FORBIDDEN_CUSTOMER_ENDPOINT_CHARS or ord(ch) < 0x20 or ord(ch) == 0x7F or (ch.isspace() and ch != " ")
        for ch in cleaned
    ):
        raise ValueError(f"Identificador customer_name contiene caracteres prohibidos: '{customer_name}'")
    return cleaned


def _validate_optional_ipv4_or_cidr(val: Any) -> Optional[str]:
    """Valida que una IPv4 opcional sea una dirección IPv4 o CIDR válida sin parámetros inyectados."""
    if val is None:
        return None
    if not isinstance(val, str):
        raise ValueError("Dirección IPv4 inválida")
    cleaned = unicodedata.normalize("NFKC", val).strip()
    if not cleaned:
        return None
    if "/" in cleaned:
        ipaddress.IPv4Interface(cleaned)
    else:
        ipaddress.IPv4Address(cleaned)
    return cleaned


_FLEX_MAC_REGEX = re.compile(
    r"^([0-9A-Fa-f]{2}([:\-])){5}[0-9A-Fa-f]{2}$|^([0-9A-Fa-f]{4}\.){2}[0-9A-Fa-f]{4}$|^[0-9A-Fa-f]{12}$"
)


def _validate_optional_mac_address(val: Optional[str], *, field_name: str) -> Optional[str]:
    if val is None:
        return None
    cleaned = unicodedata.normalize("NFKC", val).strip()
    if not cleaned:
        return None
    if len(cleaned) > 17 or not _FLEX_MAC_REGEX.fullmatch(cleaned):
        raise ValueError(f"Dirección MAC inválida en '{field_name}': '{val}'")
    hex_only = "".join(ch for ch in cleaned.upper() if ch in "0123456789ABCDEF")
    return ":".join(hex_only[i : i + 2] for i in range(0, 12, 2))


def _validate_optional_ipv6_prefix(val: Optional[str]) -> Optional[str]:
    if val is None:
        return None
    cleaned = unicodedata.normalize("NFKC", val).strip()
    if not cleaned:
        return None
    return str(ipaddress.IPv6Network(cleaned, strict=False))


def _validate_optional_device_text(val: Optional[str], *, field_name: str, max_len: int) -> Optional[str]:
    if val is None:
        return None
    cleaned = unicodedata.normalize("NFKC", val).strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned):
        raise ValueError(f"El campo '{field_name}' excede {max_len} caracteres o contiene caracteres inválidos")
    return cleaned


def _validate_optional_decimal_bounds(
    val: Optional[Decimal], *, field_name: str, min_val: float, max_val: float
) -> Optional[Decimal]:
    if val is None:
        return None
    if not val.is_finite() or val < Decimal(str(min_val)) or val > Decimal(str(max_val)):
        raise ValueError(f"El campo '{field_name}' debe estar entre {min_val} y {max_val}")
    return val


class SubscriberDeviceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    router_id: uuid.UUID
    endpoint_identifier: Optional[str] = Field(None, max_length=64)
    service_type: CustomerServiceTypeEnum = CustomerServiceTypeEnum.PPPOE
    auth_backend: AuthBackendEnum = AuthBackendEnum.LOCAL_SECRET
    pppoe_password: Optional[str] = Field(None, min_length=4, max_length=64)
    ipv4_address_id: Optional[uuid.UUID] = None
    assigned_ipv4: Optional[str] = Field(None, max_length=45)
    ipv6_delegated_prefix: Optional[str] = Field(None, max_length=64)
    bandwidth_profile_id: Optional[uuid.UUID] = None
    onu_mode: ONUModeEnum = ONUModeEnum.ROUTER
    onu_mac_address: Optional[str] = Field(None, max_length=17)
    device_serial: Optional[str] = Field(None, max_length=64)
    cpe_wifi_mac_address: Optional[str] = Field(None, max_length=17)
    pon_port: Optional[str] = Field(None, max_length=64)
    optical_box: Optional[str] = Field(None, max_length=64)
    latitude: Optional[Decimal] = Field(None, ge=Decimal("-90"), le=Decimal("90"))
    longitude: Optional[Decimal] = Field(None, ge=Decimal("-180"), le=Decimal("180"))
    optical_box_id: Optional[uuid.UUID] = None
    optical_box_port: Optional[int] = Field(None, ge=1, le=64)
    rx_optical_power_dbm: Optional[Decimal] = Field(None, ge=Decimal("-60"), le=Decimal("20"))
    drop_cable_meters: Optional[int] = Field(None, ge=0, le=100000)
    is_custom_coordinates: bool = False
    # Compatibilidad con llamadas heredadas
    customer_name: Optional[str] = Field(None, max_length=255)
    customer_code: Optional[str] = Field(None, max_length=255)
    pppoe_username: Optional[str] = Field(None, max_length=64)
    onu_serial_number: Optional[str] = Field(None, max_length=64)
    physical_address: Optional[str] = Field(None, max_length=255)

    @field_validator("endpoint_identifier")
    @classmethod
    def validate_endpoint_identifier(cls, v: Optional[str]) -> Optional[str]:
        return _validate_subscriber_identifier_value(v, field_name="endpoint_identifier")

    @field_validator("pppoe_username")
    @classmethod
    def validate_pppoe_username(cls, v: Optional[str]) -> Optional[str]:
        return _validate_subscriber_identifier_value(v, field_name="pppoe_username")

    @field_validator("assigned_ipv4")
    @classmethod
    def validate_assigned_ipv4(cls, v: Optional[str]) -> Optional[str]:
        return _validate_optional_ipv4_or_cidr(v)

    @field_validator("ipv6_delegated_prefix")
    @classmethod
    def validate_ipv6_prefix(cls, v: Optional[str]) -> Optional[str]:
        return _validate_optional_ipv6_prefix(v)

    @field_validator("onu_mac_address")
    @classmethod
    def validate_onu_mac(cls, v: Optional[str]) -> Optional[str]:
        return _validate_optional_mac_address(v, field_name="onu_mac_address")

    @field_validator("cpe_wifi_mac_address")
    @classmethod
    def validate_cpe_mac(cls, v: Optional[str]) -> Optional[str]:
        return _validate_optional_mac_address(v, field_name="cpe_wifi_mac_address")

    @field_validator("device_serial", "onu_serial_number", "pon_port", "optical_box")
    @classmethod
    def validate_bounded_device_fields(cls, v: Optional[str]) -> Optional[str]:
        return _validate_optional_device_text(v, field_name="device_field", max_len=64)

    @field_validator("rx_optical_power_dbm")
    @classmethod
    def validate_rx_power(cls, v: Optional[Decimal]) -> Optional[Decimal]:
        return _validate_optional_decimal_bounds(v, field_name="rx_optical_power_dbm", min_val=-60.0, max_val=20.0)

    @field_validator("latitude")
    @classmethod
    def validate_latitude(cls, v: Optional[Decimal]) -> Optional[Decimal]:
        return _validate_optional_decimal_bounds(v, field_name="latitude", min_val=-90.0, max_val=90.0)

    @field_validator("longitude")
    @classmethod
    def validate_longitude(cls, v: Optional[Decimal]) -> Optional[Decimal]:
        return _validate_optional_decimal_bounds(v, field_name="longitude", min_val=-180.0, max_val=180.0)

    @field_validator("service_type", mode="before")
    @classmethod
    def normalize_service_type(cls, v: Any) -> Any:
        return _normalize_service_type_input(v)

    @field_validator("onu_mode", mode="before")
    @classmethod
    def normalize_onu_mode(cls, v: Any) -> Any:
        return _normalize_onu_mode_input(v)


class SubscriberDeviceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    router_id: Optional[uuid.UUID] = None
    bng_router_id: Optional[uuid.UUID] = None
    provision_on_router: bool = True
    endpoint_identifier: Optional[str] = Field(None, max_length=64)
    service_type: Optional[CustomerServiceTypeEnum] = None
    auth_backend: Optional[AuthBackendEnum] = None
    pppoe_password: Optional[str] = Field(None, min_length=4, max_length=64)
    ipv4_address_id: Optional[uuid.UUID] = None
    assigned_ipv4: Optional[str] = Field(None, max_length=45)
    ipv6_delegated_prefix: Optional[str] = Field(None, max_length=64)
    bandwidth_profile_id: Optional[uuid.UUID] = None
    onu_mode: Optional[ONUModeEnum] = None
    onu_mac_address: Optional[str] = Field(None, max_length=17)
    device_serial: Optional[str] = Field(None, max_length=64)
    cpe_wifi_mac_address: Optional[str] = Field(None, max_length=17)
    pon_port: Optional[str] = Field(None, max_length=64)
    optical_box: Optional[str] = Field(None, max_length=64)
    optical_box_id: Optional[uuid.UUID] = None
    optical_box_port: Optional[int] = Field(None, ge=1, le=64)
    rx_optical_power_dbm: Optional[Decimal] = Field(None, ge=Decimal("-60"), le=Decimal("20"))
    drop_cable_meters: Optional[int] = Field(None, ge=0, le=100000)
    is_custom_coordinates: Optional[bool] = None
    reset_to_router_coordinates: Optional[bool] = None
    status: Optional[CustomerServiceStatusEnum] = None
    latitude: Optional[Decimal] = Field(None, ge=Decimal("-90"), le=Decimal("90"))
    longitude: Optional[Decimal] = Field(None, ge=Decimal("-180"), le=Decimal("180"))
    # Compatibilidad con llamadas heredadas
    customer_name: Optional[str] = Field(None, max_length=255)
    customer_code: Optional[str] = Field(None, max_length=255)
    pppoe_username: Optional[str] = Field(None, max_length=64)
    onu_serial_number: Optional[str] = Field(None, max_length=64)
    physical_address: Optional[str] = Field(None, max_length=255)

    @field_validator("endpoint_identifier")
    @classmethod
    def validate_endpoint_identifier(cls, v: Optional[str]) -> Optional[str]:
        return _validate_subscriber_identifier_value(v, field_name="endpoint_identifier")

    @field_validator("pppoe_username")
    @classmethod
    def validate_pppoe_username(cls, v: Optional[str]) -> Optional[str]:
        return _validate_subscriber_identifier_value(v, field_name="pppoe_username")

    @field_validator("assigned_ipv4")
    @classmethod
    def validate_assigned_ipv4(cls, v: Optional[str]) -> Optional[str]:
        return _validate_optional_ipv4_or_cidr(v)

    @field_validator("ipv6_delegated_prefix")
    @classmethod
    def validate_ipv6_prefix(cls, v: Optional[str]) -> Optional[str]:
        return _validate_optional_ipv6_prefix(v)

    @field_validator("onu_mac_address")
    @classmethod
    def validate_onu_mac(cls, v: Optional[str]) -> Optional[str]:
        return _validate_optional_mac_address(v, field_name="onu_mac_address")

    @field_validator("cpe_wifi_mac_address")
    @classmethod
    def validate_cpe_mac(cls, v: Optional[str]) -> Optional[str]:
        return _validate_optional_mac_address(v, field_name="cpe_wifi_mac_address")

    @field_validator("device_serial", "onu_serial_number", "pon_port", "optical_box")
    @classmethod
    def validate_bounded_device_fields(cls, v: Optional[str]) -> Optional[str]:
        return _validate_optional_device_text(v, field_name="device_field", max_len=64)

    @field_validator("rx_optical_power_dbm")
    @classmethod
    def validate_rx_power(cls, v: Optional[Decimal]) -> Optional[Decimal]:
        return _validate_optional_decimal_bounds(v, field_name="rx_optical_power_dbm", min_val=-60.0, max_val=20.0)

    @field_validator("latitude")
    @classmethod
    def validate_latitude(cls, v: Optional[Decimal]) -> Optional[Decimal]:
        return _validate_optional_decimal_bounds(v, field_name="latitude", min_val=-90.0, max_val=90.0)

    @field_validator("longitude")
    @classmethod
    def validate_longitude(cls, v: Optional[Decimal]) -> Optional[Decimal]:
        return _validate_optional_decimal_bounds(v, field_name="longitude", min_val=-180.0, max_val=180.0)

    @field_validator("service_type", mode="before")
    @classmethod
    def normalize_service_type(cls, v: Any) -> Any:
        return _normalize_service_type_input(v)

    @field_validator("onu_mode", mode="before")
    @classmethod
    def normalize_onu_mode(cls, v: Any) -> Any:
        return _normalize_onu_mode_input(v)


class SubscriberLiveCandidateDhcpLease(BaseModel):
    address: str
    mac_address: Optional[str] = None
    host_name: Optional[str] = None
    server: Optional[str] = None
    status: Optional[str] = None
    comment: Optional[str] = None


class SubscriberLiveCandidatePppoe(BaseModel):
    name: str
    address: Optional[str] = None
    caller_id: Optional[str] = None
    service: Optional[str] = None
    uptime: Optional[str] = None
    source: str = "active"


class SubscriberLiveCandidatesResponse(BaseModel):
    device_id: uuid.UUID
    router_id: uuid.UUID
    router_name: str
    access_router_id: Optional[uuid.UUID] = None
    access_router_name: Optional[str] = None
    auto_switched_bng: bool = False
    matched_mac_address: Optional[str] = None
    matched_ipv4: Optional[str] = None
    dhcp_leases: list[SubscriberLiveCandidateDhcpLease] = Field(default_factory=list)
    pppoe_sessions: list[SubscriberLiveCandidatePppoe] = Field(default_factory=list)
    ipam_addresses: list[IPAMAddressResponse] = Field(default_factory=list)


class SubscriberDeviceResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    router_id: uuid.UUID
    service_type: CustomerServiceTypeEnum
    auth_backend: AuthBackendEnum
    endpoint_identifier: Optional[str] = None
    pppoe_username: Optional[str] = None
    ipv4_address_id: Optional[uuid.UUID] = None
    assigned_ipv4: Optional[str] = None
    ipv6_delegated_prefix: Optional[str] = None
    bandwidth_profile_id: Optional[uuid.UUID] = None
    onu_mode: ONUModeEnum
    onu_mac_address: Optional[str] = None
    device_serial: Optional[str] = None
    onu_serial_number: Optional[str] = None
    cpe_wifi_mac_address: Optional[str] = None
    pon_port: Optional[str] = None
    optical_box: Optional[str] = None
    optical_box_id: Optional[uuid.UUID] = None
    optical_box_port: Optional[int] = None
    rx_optical_power_dbm: Optional[Decimal] = None
    drop_cable_meters: Optional[int] = None
    is_custom_coordinates: Optional[bool] = False
    last_reachability_status: str = "ONLINE"
    last_seen_at: Optional[datetime] = None
    status: str
    latitude: Optional[Decimal] = None
    longitude: Optional[Decimal] = None
    customer_name: Optional[str] = None
    customer_code: Optional[str] = None
    physical_address: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


CustomerServiceCreate = SubscriberDeviceCreate
CustomerServiceUpdate = SubscriberDeviceUpdate
CustomerServiceResponse = SubscriberDeviceResponse


VALID_OPTICAL_BOX_SPLITTERS: frozenset[str] = frozenset(
    {"1:2", "1:4", "1:8", "1:16", "1:24", "1:32", "1:64", "1:2 + 1:8"}
)
VALID_OPTICAL_BOX_INSTALLATION_TYPES: frozenset[str] = frozenset(
    {"POLE", "FACADE", "UNDERGROUND", "PEDESTAL", "MANHOLE", "INDOOR", "POSTE", "FACHADA", "CAMARA_SUBTERRANEA"}
)
VALID_OPTICAL_BOX_STATUSES: frozenset[str] = frozenset({"ACTIVE", "INACTIVE", "MAINTENANCE"})


def _validate_optional_optical_text(
    val: Optional[str], *, field_name: str, max_len: int, uppercase: bool = False
) -> Optional[str]:
    if val is None:
        return None
    cleaned = unicodedata.normalize("NFKC", val).strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned):
        raise ValueError(f"El campo '{field_name}' excede {max_len} caracteres o contiene caracteres inválidos")
    return cleaned.upper() if uppercase else cleaned


def _validate_optical_box_decimal(
    val: Optional[Decimal], *, field_name: str, min_val: float, max_val: float
) -> Optional[Decimal]:
    if val is None:
        return None
    if not val.is_finite() or val < Decimal(str(min_val)) or val > Decimal(str(max_val)):
        raise ValueError(f"El campo '{field_name}' debe estar entre {min_val} y {max_val}")
    return val


class OpticalBoxCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    router_id: uuid.UUID
    box_code: str
    brand: Optional[str] = None
    model: Optional[str] = None
    capacity_ports: int = 16
    splitter_ratio: str = "1:16"
    installation_type: str = "POLE"
    physical_location: Optional[str] = None
    input_power_dbm: Optional[Decimal] = None
    latitude: Decimal
    longitude: Decimal
    status: str = "ACTIVE"
    notes: Optional[str] = None

    @field_validator("box_code")
    @classmethod
    def validate_box_code(cls, v: str) -> str:
        cleaned = _validate_optional_optical_text(v, field_name="box_code", max_len=64)
        if not cleaned:
            raise ValueError("El campo 'box_code' es obligatorio")
        return cleaned

    @field_validator("brand", "model")
    @classmethod
    def validate_brand_model(cls, v: Optional[str]) -> Optional[str]:
        return _validate_optional_optical_text(v, field_name="brand/model", max_len=64)

    @field_validator("capacity_ports")
    @classmethod
    def validate_capacity_ports(cls, v: int) -> int:
        if not (1 <= v <= 64):
            raise ValueError("La capacidad de puertos debe estar entre 1 y 64")
        return v

    @field_validator("splitter_ratio")
    @classmethod
    def validate_splitter_ratio(cls, v: str) -> str:
        cleaned = _validate_optional_optical_text(v, field_name="splitter_ratio", max_len=20)
        if not cleaned or cleaned not in VALID_OPTICAL_BOX_SPLITTERS:
            raise ValueError(f"Relación de splitter inválida '{v}'")
        return cleaned

    @field_validator("installation_type")
    @classmethod
    def validate_installation_type(cls, v: str) -> str:
        cleaned = _validate_optional_optical_text(v, field_name="installation_type", max_len=32, uppercase=True)
        if not cleaned or cleaned not in VALID_OPTICAL_BOX_INSTALLATION_TYPES:
            raise ValueError(f"Tipo de instalación inválido '{v}'")
        return cleaned

    @field_validator("physical_location")
    @classmethod
    def validate_physical_location(cls, v: Optional[str]) -> Optional[str]:
        return _validate_optional_optical_text(v, field_name="physical_location", max_len=255)

    @field_validator("input_power_dbm")
    @classmethod
    def validate_input_power_dbm(cls, v: Optional[Decimal]) -> Optional[Decimal]:
        return _validate_optical_box_decimal(v, field_name="input_power_dbm", min_val=-60.0, max_val=20.0)

    @field_validator("latitude")
    @classmethod
    def validate_latitude(cls, v: Decimal) -> Decimal:
        checked = _validate_optical_box_decimal(v, field_name="latitude", min_val=-90.0, max_val=90.0)
        assert checked is not None
        return checked

    @field_validator("longitude")
    @classmethod
    def validate_longitude(cls, v: Decimal) -> Decimal:
        checked = _validate_optical_box_decimal(v, field_name="longitude", min_val=-180.0, max_val=180.0)
        assert checked is not None
        return checked

    @field_validator("status")
    @classmethod
    def validate_status(cls, v: str) -> str:
        cleaned = _validate_optional_optical_text(v, field_name="status", max_len=20, uppercase=True)
        if not cleaned or cleaned not in VALID_OPTICAL_BOX_STATUSES:
            raise ValueError(f"Estado '{v}' inválido")
        return cleaned


class OpticalBoxUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    box_code: Optional[str] = None
    brand: Optional[str] = None
    model: Optional[str] = None
    capacity_ports: Optional[int] = None
    splitter_ratio: Optional[str] = None
    installation_type: Optional[str] = None
    physical_location: Optional[str] = None
    input_power_dbm: Optional[Decimal] = None
    latitude: Optional[Decimal] = None
    longitude: Optional[Decimal] = None
    status: Optional[str] = None
    notes: Optional[str] = None

    @field_validator("box_code")
    @classmethod
    def validate_box_code(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = _validate_optional_optical_text(v, field_name="box_code", max_len=64)
        if not cleaned:
            raise ValueError("El campo 'box_code' no puede estar vacío")
        return cleaned

    @field_validator("brand", "model")
    @classmethod
    def validate_brand_model(cls, v: Optional[str]) -> Optional[str]:
        return _validate_optional_optical_text(v, field_name="brand/model", max_len=64)

    @field_validator("capacity_ports")
    @classmethod
    def validate_capacity_ports(cls, v: Optional[int]) -> Optional[int]:
        if v is not None and not (1 <= v <= 64):
            raise ValueError("La capacidad de puertos debe estar entre 1 y 64")
        return v

    @field_validator("splitter_ratio")
    @classmethod
    def validate_splitter_ratio(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = _validate_optional_optical_text(v, field_name="splitter_ratio", max_len=20)
        if not cleaned or cleaned not in VALID_OPTICAL_BOX_SPLITTERS:
            raise ValueError(f"Relación de splitter inválida '{v}'")
        return cleaned

    @field_validator("installation_type")
    @classmethod
    def validate_installation_type(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = _validate_optional_optical_text(v, field_name="installation_type", max_len=32, uppercase=True)
        if not cleaned or cleaned not in VALID_OPTICAL_BOX_INSTALLATION_TYPES:
            raise ValueError(f"Tipo de instalación inválido '{v}'")
        return cleaned

    @field_validator("physical_location")
    @classmethod
    def validate_physical_location(cls, v: Optional[str]) -> Optional[str]:
        return _validate_optional_optical_text(v, field_name="physical_location", max_len=255)

    @field_validator("input_power_dbm")
    @classmethod
    def validate_input_power_dbm(cls, v: Optional[Decimal]) -> Optional[Decimal]:
        return _validate_optical_box_decimal(v, field_name="input_power_dbm", min_val=-60.0, max_val=20.0)

    @field_validator("latitude")
    @classmethod
    def validate_latitude(cls, v: Optional[Decimal]) -> Optional[Decimal]:
        return _validate_optical_box_decimal(v, field_name="latitude", min_val=-90.0, max_val=90.0)

    @field_validator("longitude")
    @classmethod
    def validate_longitude(cls, v: Optional[Decimal]) -> Optional[Decimal]:
        return _validate_optical_box_decimal(v, field_name="longitude", min_val=-180.0, max_val=180.0)

    @field_validator("status")
    @classmethod
    def validate_status(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = _validate_optional_optical_text(v, field_name="status", max_len=20, uppercase=True)
        if not cleaned or cleaned not in VALID_OPTICAL_BOX_STATUSES:
            raise ValueError(f"Estado '{v}' inválido")
        return cleaned


class OpticalBoxResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    router_id: uuid.UUID
    box_code: str
    brand: Optional[str] = None
    model: Optional[str] = None
    capacity_ports: int
    splitter_ratio: str
    installation_type: str
    physical_location: Optional[str] = None
    input_power_dbm: Optional[Decimal] = None
    latitude: Decimal
    longitude: Decimal
    status: str
    notes: Optional[str] = None
    occupied_ports_count: int = 0
    available_ports_count: int = 16
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class OpticalBoxPortStatus(BaseModel):
    port_number: int
    is_occupied: bool
    subscriber_id: Optional[uuid.UUID] = None
    subscriber_identifier: Optional[str] = None
    assigned_ipv4: Optional[str] = None
    reachability_status: str = "FREE"
    rx_power_dbm: Optional[Decimal] = None


class OpticalBoxDetailResponse(OpticalBoxResponse):
    ports: list[OpticalBoxPortStatus] = []
    subscribers: list[SubscriberDeviceResponse] = []


class SimulateSubscribersResponse(BaseModel):
    created_count: int
    updated_count: int
    total_subscribers: int
    message: str


class SyncDhcpClientsResponse(BaseModel):
    created_count: int
    updated_count: int
    total_subscribers: int
    message: str


class SubscriberDevicePingResponse(BaseModel):
    device_id: uuid.UUID
    assigned_ipv4: Optional[str] = None
    last_reachability_status: str
    ping_latency_ms: Optional[Decimal] = None
    packet_loss_pct: Optional[Decimal] = None
    message: str
    is_cached: bool = False
    cache_ttl_remaining: int = 0
    status: str = "COMPLETED"
    root_cause_device_name: Optional[str] = None
    operational_lock: Optional[dict[str, Any]] = None
    gateway_ping: Optional[dict[str, Any]] = None
    internet_ping: Optional[dict[str, Any]] = None
    dns_check: Optional[dict[str, Any]] = None
    mtu_test: Optional[dict[str, Any]] = None


class OperationalStatusResponse(BaseModel):
    device_id: uuid.UUID
    is_locked: bool = False
    is_locked_by_other: bool = False
    technician_id: Optional[str] = None
    technician_name: Optional[str] = None
    action: Optional[str] = None
    locked_at: Optional[str] = None
    minutes_ago: int = 0
    message: Optional[str] = None
    root_cause: Optional[dict[str, Any]] = None


_CSV_MAC_REGEX = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")
_VALID_SUBSCRIBER_CSV_STATUSES: frozenset[str] = frozenset(e.value for e in CustomerServiceStatusEnum)


def _normalize_csv_bounded_text(
    val: Optional[str], *, field_name: str, max_len: int = 64, uppercase: bool = False
) -> Optional[str]:
    if val is None:
        return None
    cleaned = unicodedata.normalize("NFKC", val).strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned):
        raise ValueError(f"El campo '{field_name}' excede {max_len} caracteres o contiene caracteres inválidos")
    return cleaned.upper() if uppercase else cleaned


def _validate_csv_preview_valid_row(row: "SubscriberCsvRowPreview") -> None:
    clean_ep = _validate_subscriber_identifier_value(row.endpoint_identifier, field_name="endpoint_identifier")
    if not clean_ep:
        raise ValueError("El campo 'endpoint_identifier' es obligatorio")
    row.endpoint_identifier = clean_ep

    clean_router = _normalize_csv_bounded_text(row.router_name, field_name="router_name", max_len=128)
    if not clean_router:
        raise ValueError("El campo 'router_name' es obligatorio")
    row.router_name = clean_router

    row.onu_serial_number = _normalize_csv_bounded_text(
        row.onu_serial_number, field_name="onu_serial_number", max_len=64, uppercase=True
    )
    row.optical_box_name = _normalize_csv_bounded_text(row.optical_box_name, field_name="optical_box_name", max_len=64)
    mac = _normalize_csv_bounded_text(row.onu_mac_address, field_name="onu_mac_address", max_len=17, uppercase=True)
    if mac is not None and not _CSV_MAC_REGEX.match(mac):
        raise ValueError(f"Formato MAC inválido '{mac}'")
    row.onu_mac_address = mac

    ip_val = _validate_optional_ipv4_or_cidr(row.assigned_ipv4)
    if ip_val is not None and "/" in ip_val:
        raise ValueError(f"Dirección IPv4 inválida '{row.assigned_ipv4}'")
    row.assigned_ipv4 = ip_val

    if row.box_port_number is not None and not (1 <= row.box_port_number <= 64):
        raise ValueError("El puerto de caja NAP debe estar entre 1 y 64")
    if row.latitude is not None and (not math.isfinite(row.latitude) or not (-90.0 <= row.latitude <= 90.0)):
        raise ValueError("Latitud fuera de rango (-90..90)")
    if row.longitude is not None and (not math.isfinite(row.longitude) or not (-180.0 <= row.longitude <= 180.0)):
        raise ValueError("Longitud fuera de rango (-180..180)")

    norm_status = unicodedata.normalize("NFKC", row.service_status).strip().upper()
    if norm_status not in _VALID_SUBSCRIBER_CSV_STATUSES:
        raise ValueError(f"Estado '{row.service_status}' inválido")
    row.service_status = norm_status


class SubscriberCsvRowPreview(BaseModel):
    row_number: int
    endpoint_identifier: str
    onu_serial_number: Optional[str] = None
    onu_mac_address: Optional[str] = None
    assigned_ipv4: Optional[str] = None
    router_name: str
    optical_box_name: Optional[str] = None
    box_port_number: Optional[int] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    service_status: str = "ACTIVE"
    will_auto_create_box: bool = False
    is_valid: bool
    errors: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_row_when_marked_valid(self) -> "SubscriberCsvRowPreview":
        if self.is_valid:
            _validate_csv_preview_valid_row(self)
        return self


class SubscriberCsvDryRunResponse(BaseModel):
    total_rows: int
    valid_rows_count: int
    invalid_rows_count: int
    can_proceed: bool
    rows: list[SubscriberCsvRowPreview] = Field(default_factory=list)


class SubscriberCsvCommitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[SubscriberCsvRowPreview]


class SubscriberCsvCommitResponse(BaseModel):
    imported_count: int
    created_ids: list[uuid.UUID] = Field(default_factory=list)
    message: str


def validate_optical_box_csv_preview_row(row: "OpticalBoxCsvRowPreview") -> None:
    clean_code = _normalize_csv_bounded_text(row.box_code, field_name="box_code", max_len=64)
    if not clean_code:
        raise ValueError("El campo 'box_code' es obligatorio")
    row.box_code = clean_code

    clean_router = _normalize_csv_bounded_text(row.router_name, field_name="router_name", max_len=128)
    if not clean_router:
        raise ValueError("El campo 'router_name' es obligatorio")
    row.router_name = clean_router

    if not (1 <= row.capacity_ports <= 64):
        raise ValueError("La capacidad de puertos debe estar entre 1 y 64")

    clean_splitter = _normalize_csv_bounded_text(row.splitter_ratio, field_name="splitter_ratio", max_len=20)
    if not clean_splitter or clean_splitter not in VALID_OPTICAL_BOX_SPLITTERS:
        raise ValueError(f"Relación de splitter inválida '{row.splitter_ratio}'")
    row.splitter_ratio = clean_splitter

    clean_inst = _normalize_csv_bounded_text(
        row.installation_type, field_name="installation_type", max_len=32, uppercase=True
    )
    if not clean_inst or clean_inst not in VALID_OPTICAL_BOX_INSTALLATION_TYPES:
        raise ValueError(f"Tipo de instalación inválido '{row.installation_type}'")
    row.installation_type = clean_inst

    if row.input_power_dbm is not None and (
        not math.isfinite(row.input_power_dbm) or not (-60.0 <= row.input_power_dbm <= 20.0)
    ):
        raise ValueError("Potencia óptica fuera de rango (-60..20 dBm)")

    if not math.isfinite(row.latitude) or not (-90.0 <= row.latitude <= 90.0):
        raise ValueError("Latitud fuera de rango (-90..90)")
    if not math.isfinite(row.longitude) or not (-180.0 <= row.longitude <= 180.0):
        raise ValueError("Longitud fuera de rango (-180..180)")

    row.physical_location = _normalize_csv_bounded_text(
        row.physical_location, field_name="physical_location", max_len=255
    )


class OpticalBoxCsvRowPreview(BaseModel):
    row_number: int
    box_code: str
    router_name: str
    capacity_ports: int = 16
    splitter_ratio: str = "1:16"
    installation_type: str = "POLE"
    input_power_dbm: Optional[float] = None
    latitude: float
    longitude: float
    physical_location: Optional[str] = None
    is_update: bool = False
    is_valid: bool
    errors: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_row_when_marked_valid(self) -> "OpticalBoxCsvRowPreview":
        if self.is_valid:
            validate_optical_box_csv_preview_row(self)
        return self


class OpticalBoxCsvDryRunResponse(BaseModel):
    total_rows: int
    valid_rows_count: int
    invalid_rows_count: int
    can_proceed: bool
    rows: list[OpticalBoxCsvRowPreview] = Field(default_factory=list)


class OpticalBoxCsvCommitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[OpticalBoxCsvRowPreview]


class OpticalBoxCsvCommitResponse(BaseModel):
    imported_count: int
    updated_count: int = 0
    box_ids: list[uuid.UUID] = Field(default_factory=list)
    message: str
