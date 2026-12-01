# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Controles Zero-Trust, RBAC, CIDR, Rate Limit y aislamiento multi-tenant para MCP."""

import inspect
import ipaddress
import uuid
from collections.abc import Callable
from typing import Any

from fastapi import HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.audit import _is_trusted_proxy_ip
from src.core.audit import extract_client_ip as _audit_extract_client_ip
from src.core.config import settings
from src.models.core import SystemRoleEnum, Tenant, User, UserRouterPermission
from src.models.inventory import Router
from src.redis_layer.client import get_redis_client
from src.services.mcp_tools.helpers import should_filter_user_routers

ALLOWED_MCP_ROLES: frozenset[str] = frozenset({SystemRoleEnum.SERVICE_ACCOUNT.value})

TOOL_REQUIRED_FEATURE: dict[str, str] = {
    "rosgrid_check_config_drift": "config_drift_monitoring_enabled",
    "rosgrid_run_cis_audit": "cis_audit_enabled",
    "rosgrid_check_sfp_optical_ddm": "sfp_ddm_telemetry_enabled",
    "rosgrid_inspect_routing_bgp_ospf": "bgp_looking_glass_enabled",
    "rosgrid_query_bgp_looking_glass": "bgp_looking_glass_enabled",
    "rosgrid_inspect_routing_deep": "bgp_looking_glass_enabled",
    "rosgrid_get_l2_topology": "l2_topology_enabled",
    "rosgrid_check_fleet_cves": "cve_scanner_enabled",
    "rosgrid_get_recent_syslog": "syslog_collector_enabled",
    "rosgrid_detect_mass_outage": "isp_module_enabled",
    "rosgrid_isolate_subscriber": "isp_module_enabled",
    "rosgrid_restore_subscriber": "isp_module_enabled",
    "rosgrid_change_rate_limit": "isp_module_enabled",
    "rosgrid_change_subscriber_rate_limit": "isp_module_enabled",
    "rosgrid_search_subscribers": "isp_module_enabled",
    "rosgrid_list_bandwidth_profiles": "isp_module_enabled",
    "rosgrid_trace_subscriber_path": "isp_module_enabled",
    "rosgrid_detect_traffic_anomalies": "ipfix_analytics_enabled",
}


def verify_mcp_role(claims: dict[str, Any]) -> None:
    """Exige estrictamente el rol SERVICE_ACCOUNT para invocar /api/v1/mcp."""
    if claims.get("rol") not in ALLOWED_MCP_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes los privilegios requeridos para el endpoint MCP",
        )


def _ip_matches_cidr(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address, raw_cidr: str) -> bool:
    try:
        return ip_obj in ipaddress.ip_network(str(raw_cidr).strip(), strict=False)
    except ValueError:
        return False


def is_trusted_proxy_peer(peer_host: str | None) -> bool:
    """Determina si la conexión entrante proviene de un proxy inverso de confianza."""
    if not peer_host or not isinstance(peer_host, str):
        return False
    return _is_trusted_proxy_ip(peer_host)


def extract_client_ip(request: Request) -> str:
    """Extrae la IP real del cliente delegando al extractor central de auditoría."""
    return _audit_extract_client_ip(request)


def verify_ip_in_cidrs(client_ip: str, cidrs: list[str]) -> None:
    """Valida que la IP de origen pertenezca a la lista blanca CIDR del SERVICE_ACCOUNT."""
    try:
        ip_obj = ipaddress.ip_address(client_ip)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"IP de origen inválida: {client_ip}",
        ) from exc
    if not any(_ip_matches_cidr(ip_obj, raw_cidr) for raw_cidr in cidrs):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Dirección IP de origen no autorizada en la lista blanca CIDR del SERVICE_ACCOUNT",
        )


async def verify_mcp_user_access(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    client_ip: str,
) -> None:
    """Verifica que el SERVICE_ACCOUNT esté activo, desbloqueado y dentro de su CIDR permitido."""
    user = (await db.execute(select(User).where(User.id == user_id, User.tenant_id == tenant_id))).scalar_one_or_none()
    if not user or (getattr(user, "is_active", True) is False) or (getattr(user, "is_locked", False) is True):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Cuenta de servicio inactiva, bloqueada o inexistente",
        )
    allowed_cidrs = getattr(user, "allowed_cidr_list", None)
    if not allowed_cidrs:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="La cuenta SERVICE_ACCOUNT requiere una lista blanca CIDR configurada (allowed_cidr_list no vacía)",
        )
    verify_ip_in_cidrs(client_ip, allowed_cidrs)


def _resolve_mcp_rate_limit(*, is_mutation: bool) -> int:
    """Resuelve el límite por minuto diferenciado preservando retrocompatibilidad con ROSGRID_MCP_RATE_LIMIT_PER_MIN."""
    legacy = int(settings.ROSGRID_MCP_RATE_LIMIT_PER_MIN)
    if is_mutation:
        mut = int(settings.ROSGRID_MCP_MUTATION_RATE_LIMIT_PER_MIN)
        if mut != 15:
            return mut
        return min(mut, legacy) if legacy != 30 else mut
    read = int(settings.ROSGRID_MCP_READ_RATE_LIMIT_PER_MIN)
    if read != 60:
        return read
    return legacy if legacy != 30 else read


async def check_mcp_rate_limit(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    redis_factory: Callable[[], Any] | None = None,
    *,
    is_mutation: bool = False,
) -> None:
    """Aplica rate limiting diferenciado por minuto en KeyDB (lecturas vs mutaciones Maker-Checker)."""
    redis = (redis_factory or get_redis_client)()
    bucket = "mut" if is_mutation else "read"
    key = f"mcp:ratelimit:{bucket}:{tenant_id}:{user_id}"
    req_count = await redis.incr(key)
    if req_count == 1:
        await redis.expire(key, 60)
    elif hasattr(redis, "ttl"):
        ttl_val = await redis.ttl(key)
        if isinstance(ttl_val, int) and ttl_val < 0:
            await redis.expire(key, 60)
    limit = _resolve_mcp_rate_limit(is_mutation=is_mutation)
    if req_count > limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Límite de peticiones MCP ({bucket}: {limit}/min) excedido",
        )


async def _resolve_scalar(db_res: Any) -> Any:
    if inspect.isawaitable(db_res):
        db_res = await db_res
    found = db_res.scalar_one_or_none() if hasattr(db_res, "scalar_one_or_none") else db_res
    if inspect.isawaitable(found):
        found = await found
    return found


async def verify_mcp_router_permission(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    router_id: uuid.UUID,
) -> None:
    """Valida que cuentas sin all_r posean UserRouterPermission(can_read=True) sobre el router."""
    if not should_filter_user_routers(claims):
        return
    stmt = select(UserRouterPermission).where(
        UserRouterPermission.tenant_id == tenant_id,
        UserRouterPermission.user_id == user_id,
        UserRouterPermission.router_id == router_id,
        UserRouterPermission.can_read.is_(True),
    )
    perm = await _resolve_scalar(await db.execute(stmt))
    if not perm:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permiso UserRouterPermission insuficiente para operar este router vía MCP",
        )


async def verify_tenant_resource_ownership(
    db: AsyncSession,
    model: type[Any],
    resource_id: uuid.UUID,
    tenant_id: uuid.UUID,
    resource_label: str,
) -> Any:
    """Valida que el recurso pertenezca al tenant actual antes de operar sobre él."""
    stmt = select(model).where(model.id == resource_id, model.tenant_id == tenant_id)
    found = await _resolve_scalar(await db.execute(stmt))
    if found is None or (isinstance(found, model) and getattr(found, "tenant_id", tenant_id) != tenant_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{resource_label} no encontrado en el tenant actual",
        )
    return found


async def verify_mcp_feature_flag(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    feature_flag: str,
) -> None:
    """Verifica si un feature flag específico del tenant está habilitado."""
    stmt = select(Tenant).where(Tenant.id == tenant_id)
    tenant_obj = await _resolve_scalar(await db.execute(stmt))
    if isinstance(tenant_obj, Tenant) and getattr(tenant_obj, feature_flag, True) is False:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"El módulo '{feature_flag}' no está habilitado para este tenant",
        )


async def verify_mcp_tenant_feature(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    tool_name: str,
) -> None:
    """Verifica si el feature flag requerido por una tool está habilitado para el tenant."""
    feature_flag = TOOL_REQUIRED_FEATURE.get(tool_name)
    if not feature_flag:
        return
    await verify_mcp_feature_flag(db, tenant_id, feature_flag)


async def verify_mcp_tenant_enabled(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Verifica que la integración MCP AI esté habilitada en la organización."""
    tenant_res = await db.execute(select(Tenant).where(Tenant.id == tenant_id))
    tenant_obj = tenant_res.scalar_one_or_none() if hasattr(tenant_res, "scalar_one_or_none") else None
    if isinstance(tenant_obj, Tenant) and getattr(tenant_obj, "ai_mcp_integration_enabled", True) is False:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="La integración MCP AI está deshabilitada para esta organización",
        )


async def verify_mcp_routers_access(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    claims: dict[str, Any],
    rids: list[uuid.UUID],
) -> None:
    """Valida propiedad de tenant y permisos granulares sobre un lote de routers."""
    for rid in rids:
        await verify_tenant_resource_ownership(db, Router, rid, tenant_id, "Router")
    if isinstance(db, AsyncSession) and should_filter_user_routers(claims):
        perm_stmt = select(UserRouterPermission.router_id).where(
            UserRouterPermission.tenant_id == tenant_id,
            UserRouterPermission.user_id == user_id,
            UserRouterPermission.can_read.is_(True),
            UserRouterPermission.router_id.in_(rids),
        )
        allowed_ids = set((await db.execute(perm_stmt)).scalars().all())
        if len(allowed_ids) != len(set(rids)):
            raise HTTPException(
                status_code=403, detail="No tiene permisos asignados sobre todos los routers solicitados"
            )
