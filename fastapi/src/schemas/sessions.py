# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)


from pydantic import BaseModel, ConfigDict, Field


class ActiveSessionItem(BaseModel):
    session_id: str
    user_id: str
    username: str
    full_name: str
    role: str
    ip_address: str
    user_agent: str
    current_router_id: str | None = None
    current_router_name: str | None = None
    current_view_path: str | None = None
    created_at: str
    last_activity_at: str
    is_service_account: bool = False
    issued_by_username: str | None = None
    allowed_cidr_list: list[str] = Field(default_factory=list)


class ActiveSessionsListResponse(BaseModel):
    total_active_sessions: int
    items: list[ActiveSessionItem]


class TerminateSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field("Revocación manual por el Administrador", max_length=255)


class WallboardHeartbeatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_view_path: str = Field(default="", max_length=128)
