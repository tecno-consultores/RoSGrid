# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Esquemas Pydantic v2 para Inventario MikroTik, CSV, Bóveda Step-Up y Mantenimiento."""

import unicodedata
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.core.dispatch_security import validate_ros_item_id_value
from src.core.ssrf import verify_router_host_ssrf as _verify_host_ssrf
from src.models.inventory import (
    RouterAdminStateEnum,
    SSLTrustStatusEnum,
)


class StrictBaseModel(BaseModel):
    """Modelo base con restricción estricta de atributos adicionales (extra='forbid')."""

    model_config = ConfigDict(extra="forbid")


# ============================================================================
# INVENTARIO DE ROUTERS MIKROTIK
# ============================================================================


class CustomNetworkRoleCreate(StrictBaseModel):
    model_config = ConfigDict(extra="forbid")
    role_name: str = Field(..., min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    description: str | None = Field(default=None, max_length=255)

    @field_validator("role_name", "description", mode="before")
    @classmethod
    def _normalize_text_fields(cls, v: Any) -> Any:
        return unicodedata.normalize("NFKC", v) if isinstance(v, str) else v


class CustomNetworkRoleItem(StrictBaseModel):
    id: uuid.UUID
    role_name: str
    description: str | None = None
    created_at: datetime


class NetworkRolesListResponse(StrictBaseModel):
    roles: list[str]
    custom_roles: list[CustomNetworkRoleItem]


def validate_router_target_url(v: str | None) -> str | None:
    """Valida la URL/IP destino del router bloqueando SSRF y http:// en producción (REQ-004)."""
    if not v or not v.strip():
        return v
    v = unicodedata.normalize("NFKC", v)
    v_str = v.strip()
    if "://" in v_str:
        scheme = urlparse(v_str).scheme.lower()
        if scheme not in {"https", "http"}:
            raise ValueError(f"Esquema de URL RouterOS no permitido: '{scheme}'. Use https://.")
        from src.core.config import settings

        if scheme == "http" and str(getattr(settings, "ROSGRID_ENV", "")).strip().lower() == "production":
            raise ValueError(
                "No se permite registrar routers con http:// en producción; utilice https:// con pinning TOFU."
            )
    parsed = urlparse(v_str if "://" in v_str else f"https://{v_str}")
    host = (parsed.hostname or v_str).strip()
    if host:
        _verify_host_ssrf(host)
    return v


class CreateRouterRequest(StrictBaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str = Field(..., min_length=2, max_length=120)
    api_base_url: str = Field(..., min_length=5, max_length=255)
    api_port: int = Field(default=443, ge=1, le=65535)
    api_username: str = Field(default="rosgrid_api_admin", min_length=1, max_length=64)
    api_password: str = Field(..., min_length=1, max_length=256)
    network_role: str = Field(..., min_length=2, max_length=64)
    admin_state: RouterAdminStateEnum = RouterAdminStateEnum.PRODUCTION
    physical_location: str = Field(..., min_length=2, max_length=255)
    latitude: Decimal | None = Field(default=None, ge=-90, le=90)
    longitude: Decimal | None = Field(default=None, ge=-180, le=180)
    online_since_date: date
    serial_number: str = Field(..., min_length=1, max_length=64)
    tags: list[str] = Field(default_factory=list)
    operational_notes: str | None = None
    site_contact_info: str | None = Field(default=None, max_length=255)
    auto_rotate_credentials: bool = True
    rotation_interval_days: int = Field(default=30, ge=1, le=365)
    connect_and_discover_now: bool = True
    cpu_warning_threshold_pct: int | None = Field(default=None, ge=30, le=98)
    cpu_critical_threshold_pct: int | None = Field(default=None, ge=31, le=99)

    @model_validator(mode="after")
    def _validate_cpu_thresholds_order(self) -> "CreateRouterRequest":
        if (
            self.cpu_warning_threshold_pct is not None
            and self.cpu_critical_threshold_pct is not None
            and self.cpu_warning_threshold_pct >= self.cpu_critical_threshold_pct
        ):
            raise ValueError("El umbral warning de CPU debe ser estrictamente menor que el umbral crítico.")
        return self

    @field_validator("display_name", "network_role", "physical_location", "serial_number", mode="before")
    @classmethod
    def _normalize_text_fields(cls, v: Any) -> Any:
        return unicodedata.normalize("NFKC", v) if isinstance(v, str) else v

    @field_validator("api_base_url")
    @classmethod
    def check_api_base_url(cls, v: str) -> str:
        return validate_router_target_url(v) or v

    @field_validator("api_username")
    @classmethod
    def check_api_username(cls, v: str) -> str:
        return validate_ros_item_id_value(v, field_name="api_username")

    @field_validator("tags")
    @classmethod
    def check_tags(cls, v: list[str]) -> list[str]:
        return _validate_inventory_tags(v)


class UpdateRouterRequest(StrictBaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str | None = Field(default=None, min_length=2, max_length=120)
    api_base_url: str | None = Field(default=None, min_length=5, max_length=255)
    api_port: int | None = Field(default=None, ge=1, le=65535)
    network_role: str | None = Field(default=None, min_length=2, max_length=64)
    admin_state: RouterAdminStateEnum | None = None
    physical_location: str | None = Field(default=None, min_length=2, max_length=255)
    latitude: Decimal | None = Field(default=None, ge=-90, le=90)
    longitude: Decimal | None = Field(default=None, ge=-180, le=180)
    online_since_date: date | None = None
    serial_number: str | None = Field(default=None, min_length=1, max_length=64)
    tags: list[str] | None = None
    operational_notes: str | None = None

    @field_validator("display_name", "network_role", "physical_location", "serial_number", mode="before")
    @classmethod
    def _normalize_text_fields(cls, v: Any) -> Any:
        return unicodedata.normalize("NFKC", v) if isinstance(v, str) else v

    site_contact_info: str | None = Field(default=None, max_length=255)
    auto_rotate_credentials: bool | None = None
    rotation_interval_days: int | None = Field(default=None, ge=1, le=365)
    cpu_warning_threshold_pct: int | None = Field(default=None, ge=30, le=98)
    cpu_critical_threshold_pct: int | None = Field(default=None, ge=31, le=99)

    @model_validator(mode="after")
    def _validate_cpu_thresholds_order(self) -> "UpdateRouterRequest":
        if (
            self.cpu_warning_threshold_pct is not None
            and self.cpu_critical_threshold_pct is not None
            and self.cpu_warning_threshold_pct >= self.cpu_critical_threshold_pct
        ):
            raise ValueError("El umbral warning de CPU debe ser estrictamente menor que el umbral crítico.")
        return self

    @field_validator("api_base_url")
    @classmethod
    def check_api_base_url(cls, v: str | None) -> str | None:
        return validate_router_target_url(v)

    @field_validator("tags")
    @classmethod
    def check_tags(cls, v: list[str] | None) -> list[str] | None:
        return _validate_inventory_tags(v) if v is not None else None


class RouterResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    display_name: str
    api_base_url: str
    api_port: int
    network_role: str
    admin_state: RouterAdminStateEnum
    physical_location: str
    latitude: Decimal | None = None
    longitude: Decimal | None = None
    online_since_date: date
    serial_number: str
    tags: list[str] = Field(default_factory=list)
    operational_notes: str | None = None
    site_contact_info: str | None = None

    ros_identity: str | None = None
    board_name: str | None = None
    model_name: str | None = None
    architecture_name: str | None = None
    ros_version: str | None = None
    firmware_version: str | None = None

    ssl_trust_status: SSLTrustStatusEnum
    ssl_sha256_fingerprint: str | None = None
    is_reachable: bool = False
    last_seen_at: datetime | None = None
    last_discovery_sync_at: datetime | None = None

    # Métricas y estado efímero enriquecidos desde Redis (Zero-Metrics)
    operational_status: str = "OFFLINE"
    cpu_load_percent: int | None = None
    memory_used_percent: int | None = None
    syslog_active: bool = False
    syslog_event_count: int = 0
    cpu_warning_threshold_pct: int | None = None
    cpu_critical_threshold_pct: int | None = None
    effective_cpu_warning_pct: int = 75
    effective_cpu_critical_pct: int = 90
    cpu_severity: str = "NORMAL"

    created_at: datetime
    updated_at: datetime


class RePinSSLRequest(StrictBaseModel):
    model_config = ConfigDict(extra="forbid")
    totp_code: str = Field(..., min_length=6, max_length=10)
    expected_new_sha256_fingerprint: str = Field(..., min_length=64, max_length=64)


# ============================================================================
# IMPORTACIÓN MASIVA CSV
# ============================================================================


class CsvDryRunRowPreview(BaseModel):
    line: int = 1
    row_number: int = 1
    display_name: str
    ip_address: str = ""
    serial_number: str = ""
    is_valid: bool
    error: str | None = None
    errors: list[str] = Field(default_factory=list)


class CsvDryRunResponse(BaseModel):
    total_rows: int
    valid_rows_count: int
    invalid_rows_count: int
    can_proceed: bool
    rows: list[CsvDryRunRowPreview] = Field(default_factory=list)
    rows_preview: list[CsvDryRunRowPreview] = Field(default_factory=list)


def _validate_inventory_bounded_text(val: str, *, field_name: str, min_len: int, max_len: int) -> str:
    cleaned = unicodedata.normalize("NFKC", val).strip()
    if len(cleaned) < min_len or len(cleaned) > max_len or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned):
        raise ValueError(f"El campo '{field_name}' debe tener entre {min_len} y {max_len} caracteres válidos")
    return cleaned


def _validate_inventory_tags(tags: list[str]) -> list[str]:
    cleaned_tags: list[str] = []
    for raw in tags:
        normalized = unicodedata.normalize("NFKC", raw)
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in normalized):
            raise ValueError("Cada etiqueta debe tener como máximo 48 caracteres válidos")
        cleaned = normalized.strip()
        if not cleaned:
            continue
        if len(cleaned) > 48 or len(cleaned.lower()) > 48:
            raise ValueError("Cada etiqueta debe tener como máximo 48 caracteres válidos")
        cleaned_tags.append(cleaned)
    return cleaned_tags


class CsvCommitRowItem(StrictBaseModel):
    display_name: str = Field(..., min_length=2, max_length=120)
    api_base_url: str = Field(..., min_length=5, max_length=255)
    api_port: int = Field(default=443, ge=1, le=65535)
    api_username: str = Field(default="rosgrid_api_admin", min_length=1, max_length=64)
    api_password: str = Field(..., min_length=1, max_length=256)
    network_role: str = Field(default="EDGE_BGP", min_length=2, max_length=64)
    admin_state: RouterAdminStateEnum = RouterAdminStateEnum.PRODUCTION
    physical_location: str = Field(..., min_length=2, max_length=255)
    latitude: Decimal | None = Field(default=None, ge=-90, le=90)
    longitude: Decimal | None = Field(default=None, ge=-180, le=180)
    online_since_date: date
    serial_number: str = Field(..., min_length=1, max_length=64)
    tags: list[str] = Field(default_factory=list)
    auto_rotate_credentials: bool = True
    rotation_interval_days: int = Field(default=30, ge=1, le=365)

    @field_validator("display_name")
    @classmethod
    def check_display_name(cls, v: str) -> str:
        return _validate_inventory_bounded_text(v, field_name="display_name", min_len=2, max_len=120)

    @field_validator("network_role")
    @classmethod
    def check_network_role(cls, v: str) -> str:
        return _validate_inventory_bounded_text(v, field_name="network_role", min_len=2, max_len=64)

    @field_validator("physical_location")
    @classmethod
    def check_physical_location(cls, v: str) -> str:
        return _validate_inventory_bounded_text(v, field_name="physical_location", min_len=2, max_len=255)

    @field_validator("serial_number")
    @classmethod
    def check_serial_number(cls, v: str) -> str:
        return _validate_inventory_bounded_text(v, field_name="serial_number", min_len=1, max_len=64)

    @field_validator("tags")
    @classmethod
    def check_tags(cls, v: list[str]) -> list[str]:
        return _validate_inventory_tags(v)

    @field_validator("api_base_url")
    @classmethod
    def check_api_base_url(cls, v: str) -> str:
        return validate_router_target_url(v) or v

    @field_validator("api_username")
    @classmethod
    def check_api_username(cls, v: str) -> str:
        return validate_ros_item_id_value(v, field_name="api_username")


class CsvCommitRequest(StrictBaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[CsvCommitRowItem] = Field(..., min_length=1, max_length=500)


class CsvCommitResponse(BaseModel):
    imported_count: int
    created_router_ids: list[uuid.UUID]


# ============================================================================
# BÓVEDA CRIPTOGRÁFICA Y ROTACIÓN (STEP-UP AUTH)
# ============================================================================


class VaultRevealRequest(StrictBaseModel):
    model_config = ConfigDict(extra="forbid")
    totp_code: str = Field(..., min_length=6, max_length=10)
    reason: str = Field(..., min_length=5, max_length=255)


class VaultRevealResponse(BaseModel):
    router_id: uuid.UUID
    api_username: str
    current_password: str
    previous_password: str | None = None
    last_rotated_at: datetime
    next_rotation_due_at: datetime | None = None
    display_ttl_seconds: int = 30


class VaultRotateRequest(StrictBaseModel):
    model_config = ConfigDict(extra="forbid")
    totp_code: str | None = Field(default=None, min_length=6, max_length=10)


class VaultRotateResponse(BaseModel):
    router_id: uuid.UUID
    status: str
    last_rotated_at: datetime


# ============================================================================
# VENTANAS DE MANTENIMIENTO PROGRAMADAS
# ============================================================================


class CreateMaintenanceWindowRequest(StrictBaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(..., min_length=3, max_length=150)
    reason: str = Field(..., min_length=5)
    router_id: uuid.UUID | None = None
    router_ids: list[uuid.UUID] | None = None
    target_tag: str | None = Field(default=None, max_length=48)
    starts_at: datetime
    ends_at: datetime
    suppress_alerts: bool = True


class MaintenanceWindowResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    title: str
    reason: str
    router_id: uuid.UUID | None = None
    target_tag: str | None = None
    starts_at: datetime
    ends_at: datetime
    suppress_alerts: bool
    is_cancelled: bool
    created_by: uuid.UUID
    created_at: datetime
