# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Despacho JSON-RPC 2.0, verificación Maker-Checker y auditoría WORM para MCP."""

import json
import uuid
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.audit import write_audit_log
from src.core.config import settings
from src.models.core import SystemRoleEnum
from src.schemas.mcp import (
    McpJsonRpcError,
    McpJsonRpcRequest,
    McpJsonRpcResponse,
)
from src.services.mcp_tools.catalog import MCP_MUTATION_TOOLS, MCP_TOOLS_CATALOG
from src.services.mcp_tools.security import verify_mcp_tenant_feature

McpToolHandler = Callable[
    [AsyncSession, uuid.UUID, uuid.UUID, dict[str, Any], dict[str, Any]],
    Coroutine[Any, Any, dict[str, Any]],
]


def make_initialize_response(req_id: str | int | None) -> McpJsonRpcResponse:
    """Construye la respuesta JSON-RPC 2.0 del handshake initialize."""
    return McpJsonRpcResponse(
        jsonrpc="2.0",
        id=req_id,
        result={
            "protocolVersion": "2025-03-26",
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "rosgrid-mcp-server", "version": settings.VERSION},
        },
    )


def _parse_optional_uuid(raw_val: Any) -> uuid.UUID | None:
    if not raw_val:
        return None
    try:
        return uuid.UUID(str(raw_val))
    except (ValueError, TypeError):
        return None


async def record_mcp_audit(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    client_ip: str,
    tool_name: str,
    args: dict[str, Any],
    *,
    audit_writer: Callable[..., Awaitable[Any]] | None = None,
) -> None:
    """Registra en el AuditLog WORM cada invocación exitosa de herramienta MCP."""
    target_rid = _parse_optional_uuid(args.get("router_id"))
    writer = audit_writer or write_audit_log
    await writer(
        session=db,
        tenant_id=tenant_id,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "service_account"),
        actor_role=claims.get("rol", SystemRoleEnum.SERVICE_ACCOUNT.value),
        actor_ip=client_ip,
        event_category="MCP_AI_TOOL_CALL",
        event_action=tool_name,
        actor_user_id=user_id,
        router_id=target_rid,
        after_state={"arguments": args},
        status_code=200,
    )
    await db.commit()


async def execute_tool_call(
    body: McpJsonRpcRequest,
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    client_ip: str,
    *,
    handlers_map: dict[str, McpToolHandler],
    feature_verifier: Callable[[AsyncSession, uuid.UUID, str], Awaitable[None]] = verify_mcp_tenant_feature,
    audit_recorder: Callable[..., Awaitable[None]] | None = None,
) -> McpJsonRpcResponse:
    """Ejecuta una tool MCP validando feature flags, Maker-Checker y auditoría WORM."""
    name = body.params.get("name", "")
    args = body.params.get("arguments", {})
    handler = handlers_map.get(name)
    if not handler:
        return McpJsonRpcResponse(
            jsonrpc="2.0",
            id=body.id,
            error=McpJsonRpcError(code=-32601, message=f"Herramienta MCP no encontrada: {name}"),
        )
    await feature_verifier(db, tenant_id, name)
    try:
        data = await handler(db, tenant_id, user_id, claims, args)
    except (KeyError, ValueError, TypeError) as exc:
        return McpJsonRpcResponse(
            jsonrpc="2.0",
            id=body.id,
            error=McpJsonRpcError(code=-32602, message=f"Parámetros inválidos en herramienta '{name}': {exc}"),
        )
    if name in MCP_MUTATION_TOOLS and (not isinstance(data, dict) or data.get("status") != "AWAITING_APPROVAL"):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Invariante Maker-Checker violado en herramienta de mutación MCP",
        )
    if audit_recorder is not None:
        await audit_recorder(db, tenant_id, user_id, claims, client_ip, name, args)
    else:
        await record_mcp_audit(db, tenant_id, user_id, claims, client_ip, name, args)
    return McpJsonRpcResponse(
        jsonrpc="2.0",
        id=body.id,
        result={
            "content": [{"type": "text", "text": json.dumps({"status": "OK", "data": data}, default=str)}],
            "isError": False,
        },
    )


async def dispatch_mcp_method(
    body: McpJsonRpcRequest,
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    client_ip: str,
    *,
    handlers_map: dict[str, McpToolHandler],
    feature_verifier: Callable[[AsyncSession, uuid.UUID, str], Awaitable[None]] = verify_mcp_tenant_feature,
    audit_recorder: Callable[..., Awaitable[None]] | None = None,
) -> McpJsonRpcResponse:
    """Despacha métodos estándar MCP (initialize, ping, tools/list, tools/call)."""
    if body.method == "initialize":
        return make_initialize_response(body.id)
    if body.method in ("ping", "notifications/initialized"):
        return McpJsonRpcResponse(jsonrpc="2.0", id=body.id, result={})
    if body.method == "tools/list":
        return McpJsonRpcResponse(jsonrpc="2.0", id=body.id, result={"tools": MCP_TOOLS_CATALOG})
    return await execute_tool_call(
        body,
        db,
        tenant_id,
        user_id,
        claims,
        client_ip,
        handlers_map=handlers_map,
        feature_verifier=feature_verifier,
        audit_recorder=audit_recorder,
    )
