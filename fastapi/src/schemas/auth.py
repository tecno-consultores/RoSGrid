# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import unicodedata
import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from src.models.core import SystemRoleEnum


class LoginStep1Request(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_slug: str = Field(..., min_length=2, max_length=64)
    email: str | None = None
    username_or_email: str | None = None
    password: str = Field(..., min_length=1, max_length=256)

    @field_validator("tenant_slug", "username_or_email", "email", mode="before")
    @classmethod
    def _normalize_nfkc(cls, v: Any) -> Any:
        return unicodedata.normalize("NFKC", v) if isinstance(v, str) else v

    @model_validator(mode="after")
    def check_identifier(self) -> "LoginStep1Request":
        if not self.email and not self.username_or_email:
            raise ValueError("Debe proporcionar 'email' o 'username_or_email'")
        return self

    @property
    def identifier(self) -> str:
        return (self.username_or_email or self.email or "").strip()


class LoginStep1Response(BaseModel):
    challenge_id: str
    tenant_slug: str
    next_step: str  # "VERIFY_2FA_TOTP" | "ENROLL_2FA_REQUIRED"
    totp_secret: str | None = None
    qr_uri: str | None = None
    totp_provisioning_uri: str | None = None
    expires_in_seconds: int = 180


class Verify2FARequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge_id: str
    totp_code: str = Field(..., min_length=6, max_length=32)


class UserProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    username: str
    email: str
    full_name: str
    role: SystemRoleEnum
    tenant_id: uuid.UUID
    tenant_slug: str
    tenant_name: str
    has_all_routers_access: bool
    totp_enabled: bool = False
    feature_flags_override: dict[str, str] = Field(default_factory=dict)
    assigned_router_ids: list[uuid.UUID] = Field(default_factory=list)
    features: dict[str, Any] = Field(default_factory=dict)
    last_login_at: str | None = None
    last_login_ip: str | None = None


class AuthSessionResponse(BaseModel):
    session_id: str
    user: UserProfileResponse
    csrf_token: str


class BootstrapStatusResponse(BaseModel):
    is_bootstrapped: bool
    tenants_count: int
    users_count: int
    registration_enabled: bool = True
    default_tenant_slug: str | None = None
    default_tenant_name: str | None = None
    message: str


class BootstrapInitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_name: str = Field(..., min_length=2, max_length=128)
    tenant_slug: str = Field(..., min_length=2, max_length=64, pattern=r"^[a-z0-9-]+$")
    admin_username: str = Field(..., min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    admin_email: EmailStr
    admin_password: str = Field(..., min_length=15, max_length=256)
    admin_full_name: str = Field(..., min_length=3, max_length=128)

    @field_validator("tenant_name", "tenant_slug", "admin_username", "admin_full_name", mode="before")
    @classmethod
    def _normalize_nfkc(cls, v: Any) -> Any:
        return unicodedata.normalize("NFKC", v) if isinstance(v, str) else v


class BootstrapInitResponse(BaseModel):
    status: str
    tenant_id: uuid.UUID
    tenant_slug: str
    admin_id: uuid.UUID
    admin_username: str
    totp_secret: str
    totp_provisioning_uri: str
    backup_codes: list[str]
    challenge_id: str | None = None
    message: str


class RegisterUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_slug: str = Field(..., min_length=2, max_length=64, pattern=r"^[a-z0-9-]+$")
    username: str = Field(..., min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    email: EmailStr
    full_name: str = Field(..., min_length=3, max_length=128)
    password: str = Field(..., min_length=15, max_length=256)

    @field_validator("tenant_slug", "username", "full_name", mode="before")
    @classmethod
    def _normalize_nfkc(cls, v: Any) -> Any:
        return unicodedata.normalize("NFKC", v) if isinstance(v, str) else v


class RegisterUserResponse(BaseModel):
    status: str
    message: str
    user_id: uuid.UUID
    username: str
    is_active: bool


class SessionClosingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(..., description="ID de sesión que entra en cierre de ventana/pestaña")
    client_timestamp: int | None = Field(None, description="Timestamp local en milisegundos")


class SessionClosingResponse(BaseModel):
    status: str = Field("GRACE_PERIOD_ACTIVE", description="Estado del ciclo de cierre")
    ttl_seconds: int = Field(35, description="Período de gracia otorgado en segundos")
    session_id: str


class SwitchTenantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_tenant_id: uuid.UUID | None = None
    target_tenant_slug: str | None = None

    @field_validator("target_tenant_slug", mode="before")
    @classmethod
    def _normalize_nfkc(cls, v: Any) -> Any:
        return unicodedata.normalize("NFKC", v) if isinstance(v, str) else v

    @model_validator(mode="after")
    def check_target(self) -> "SwitchTenantRequest":
        if not self.target_tenant_id and not self.target_tenant_slug:
            raise ValueError("Debe proporcionar 'target_tenant_id' o 'target_tenant_slug'")
        return self
