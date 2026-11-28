# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Esquemas Pydantic v2 para Canales de Notificación y Despacho de Alertas."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.core.dispatch_security import validate_no_reserved_internal_keys


class StrictBaseModel(BaseModel):
    """Modelo base con restricción estricta de atributos adicionales (extra='forbid')."""

    model_config = ConfigDict(extra="forbid")


class NotificationChannelCreateRequest(StrictBaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=1, max_length=100)
    channel_type: str = Field(..., pattern="^(TELEGRAM_BOT|SMTP_EMAIL|GENERIC_WEBHOOK)$")
    is_enabled: bool = True
    config: dict[str, Any] = Field(..., min_length=1)
    subscribed_events: list[str] = Field(
        default_factory=lambda: [
            "ROUTER_OFFLINE",
            "ROUTER_ONLINE",
            "DEGRADED_HIGH_LOAD",
            "CPU_RECOVERED",
            "SSL_MISMATCH",
        ]
    )

    @field_validator("config", mode="after")
    @classmethod
    def _reject_reserved_config(cls, v: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = validate_no_reserved_internal_keys(v, field_name="config")
        return result


class NotificationChannelUpdateRequest(StrictBaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=100)
    is_enabled: bool | None = None
    config: dict[str, Any] | None = None
    subscribed_events: list[str] | None = None

    @field_validator("config", mode="after")
    @classmethod
    def _reject_reserved_config(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        if v is not None:
            validate_no_reserved_internal_keys(v, field_name="config")
        return v


class NotificationChannelResponse(StrictBaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    name: str
    channel_type: str
    is_enabled: bool
    subscribed_events: list[str]
    config_summary: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class NotificationTestRequest(StrictBaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str | None = Field(default="Mensaje de prueba de notificación RoSGrid")


class NotificationTestResponse(StrictBaseModel):
    status: str
    detail: str
