# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import ipaddress
import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from src.models.core import SystemRoleEnum


def _parse_and_validate_cidr_list(v: Any) -> list[str]:
    """Normaliza y valida sintácticamente cada entrada CIDR IPv4/IPv6."""
    raw_items: list[str]
    if v is None:
        return []
    if isinstance(v, str):
        raw_items = [s.strip() for s in v.split(",") if s.strip()]
    elif isinstance(v, list):
        raw_items = [str(s).strip() for s in v if str(s).strip()]
    else:
        raise ValueError("allowed_cidr_list debe ser una lista o cadena separada por comas")

    validated: list[str] = []
    for item in raw_items:
        try:
            ipaddress.ip_network(item, strict=False)
        except ValueError as exc:
            raise ValueError(f"CIDR inválido en allowed_cidr_list: '{item}'") from exc
        validated.append(item)
    return validated


class CreateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(..., min_length=3, max_length=64)
    email: EmailStr
    full_name: str = Field(default="", max_length=150)
    temporary_password: str | None = Field(None, min_length=15, max_length=256)
    password: str | None = Field(None, min_length=15, max_length=256)
    role: SystemRoleEnum
    tenant_id: uuid.UUID | None = Field(
        default=None,
        description="ID de la empresa destino (opcional, exclusivo para SUPERADMIN_GLOBAL)",
    )
    has_all_routers_access: bool = False
    allowed_cidr_list: list[str] = Field(default_factory=list)

    @field_validator("allowed_cidr_list", mode="before")
    @classmethod
    def normalize_cidr_list(cls, v: Any) -> list[str]:
        return _parse_and_validate_cidr_list(v)

    @model_validator(mode="after")
    def validate_password_and_fullname(self) -> "CreateUserRequest":
        if not self.temporary_password and not self.password:
            raise ValueError(
                "Se requiere una contraseña temporal ('temporary_password' o 'password') de al menos 15 caracteres."
            )
        if not self.temporary_password:
            self.temporary_password = self.password
        if not self.full_name or not self.full_name.strip():
            self.full_name = self.username
        return self


class UpdateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(None, min_length=3, max_length=150)
    role: SystemRoleEnum | None = None
    is_active: bool | None = None
    is_locked: bool | None = None
    has_all_routers_access: bool | None = None
    allowed_cidr_list: list[str] | None = None

    @field_validator("allowed_cidr_list", mode="before")
    @classmethod
    def validate_update_cidr_list(cls, v: Any) -> list[str] | None:
        if v is None:
            return None
        return _parse_and_validate_cidr_list(v)


class AssignUserTenantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: uuid.UUID = Field(..., description="ID de la empresa a la que se asignará el usuario")
    role: SystemRoleEnum | None = Field(default=None, description="Rol opcional en la empresa destino")


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID | None = Field(default=None, description="ID del usuario objetivo (opcional si es auto-cambio)")
    current_password: str | None = Field(
        default=None, max_length=256, description="Contraseña actual (obligatoria para auto-cambio)"
    )
    new_password: str = Field(..., min_length=15, max_length=256, description="Nueva contraseña")


class RouterAssignmentItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    router_id: uuid.UUID
    can_read: bool = True
    can_write_layer1: bool = False
    can_write_layer2: bool = False
    can_execute_l2_rpc: bool = False
    can_bulk_edit_l2: bool = False
    can_export_l2_rsc: bool = True
    can_execute_diagnostics: bool = True
    can_trigger_backup: bool = False
    can_reboot: bool = False
    bypass_maker_checker: bool = False


class AssignUserRoutersRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    has_all_routers_access: bool = False
    router_assignments: list[RouterAssignmentItem] = Field(default_factory=list)
    permissions: list[RouterAssignmentItem] | None = None

    @model_validator(mode="after")
    def unify_assignments(self) -> "AssignUserRoutersRequest":
        if not self.router_assignments and self.permissions:
            self.router_assignments = self.permissions
        return self


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    tenant_slug: str | None = None
    tenant_name: str | None = None
    username: str
    email: str
    full_name: str
    role: SystemRoleEnum
    is_active: bool
    is_locked: bool
    failed_login_attempts: int
    totp_enabled: bool
    has_all_routers_access: bool
    feature_flags_override: dict[str, str] = Field(default_factory=dict)
    allowed_cidr_list: list[str]

    @field_validator("feature_flags_override", mode="before")
    @classmethod
    def _default_feature_flags_override(cls, val: Any) -> dict[str, str]:
        if val is None or not isinstance(val, dict):
            return {}
        return val

    last_login_at: datetime | None
    created_at: datetime
    updated_at: datetime


class GenerateMcpTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expiry_days: int = Field(default=90, ge=1, le=365, description="Días de validez del token MCP")
    totp_code: str | None = Field(default=None, min_length=6, max_length=10, description="Código 2FA Step-Up del admin")


class McpTokenResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str
    token_type: str = "Bearer"
    session_id: str
    expires_at: str
    expiry_days: int
    user_id: uuid.UUID
    username: str
    tenant_slug: str
    role: str
    allowed_cidr_list: list[str]
    issued_by: str


class UpdateUserFeatureFlagsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feature_flags_override: dict[str, str | bool | None] = Field(
        default_factory=dict,
        description="Mapa de action_key -> ALLOW | MAKER_CHECKER | READ_ONLY | DENY | true | false | null (hereda del rol)",
    )
