# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints de gestión de Roles, Perfiles y Matriz de Políticas RBAC."""

import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import get_client_ip, require_action
from src.core.audit import write_audit_log
from src.db.session import get_db_session, set_tenant_context
from src.models.core import SystemRoleEnum, TenantRbacRoleOverride
from src.rbac.policy_matrix import ALLOW, DENY, MAKER_CHECKER, POLICY_MATRIX, READ_ONLY
from src.redis_layer.client import get_redis_client

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/rbac", tags=["RBAC Policies & Roles"])

ROLE_METADATA: dict[SystemRoleEnum, dict[str, Any]] = {
    SystemRoleEnum.SUPERADMIN_GLOBAL: {
        "title": "Superadministrador Global",
        "description": "Control absoluto e irrestricto de la plataforma multitenant, administración de empresas, auditoría WORM forense y configuración de infraestructura central.",
        "level": 0,
        "is_system_reserved": True,
        "badge_color": "purple",
    },
    SystemRoleEnum.TENANT_ADMIN: {
        "title": "Administrador de Organización",
        "description": "Máxima autoridad dentro de la empresa o tenant. Gestiona operadores, asigna routers, aprueba cambios Maker-Checker, descarga respaldos y configura redes.",
        "level": 1,
        "is_system_reserved": False,
        "badge_color": "cyan",
    },
    SystemRoleEnum.SUPERVISOR: {
        "title": "Supervisor de Operaciones NOC",
        "description": "Supervisión técnica de cuadrillas. Aprueba cambios Maker-Checker, visualiza auditorías, programa mantenimientos y aprueba operaciones de Soporte L1/L2.",
        "level": 2,
        "is_system_reserved": False,
        "badge_color": "emerald",
    },
    SystemRoleEnum.SUPPORT_L3: {
        "title": "Soporte Técnico Nivel 3 (Senior)",
        "description": "Ingeniería de red avanzada. Ejecuta diagnósticos profundos, modifica configuraciones L1/L2, despliega túneles VPN, enrutamiento BGP/OSPF y aprueba cambios técnicos.",
        "level": 3,
        "is_system_reserved": False,
        "badge_color": "blue",
    },
    SystemRoleEnum.SUPPORT_L2: {
        "title": "Soporte Técnico Nivel 2",
        "description": "Operador de segundo nivel. Gestiona interfaces, diagnostica enlaces en vivo (Ping/Torch/Logs) y reinicia sesiones PPPoE. Cambios críticos pasan por Maker-Checker.",
        "level": 4,
        "is_system_reserved": False,
        "badge_color": "amber",
    },
    SystemRoleEnum.SUPPORT_L1: {
        "title": "Soporte Técnico Nivel 1 (Helpdesk)",
        "description": "Atención primaria a clientes e incidencias. Monitorea estado de routers, visualiza sesiones activas y ejecuta diagnósticos básicos sin modificar configuración directamente.",
        "level": 5,
        "is_system_reserved": False,
        "badge_color": "slate",
    },
    SystemRoleEnum.FIELD_TECH: {
        "title": "Técnico de Campo (Terreno)",
        "description": "Personal técnico en sitio. Diagnostica puertos físicos, prueba transceptores ópticos SFP DDM y cableado TDR para validar conectividad en torres y racks.",
        "level": 6,
        "is_system_reserved": False,
        "badge_color": "orange",
    },
    SystemRoleEnum.INVENTORY_MANAGER: {
        "title": "Gestor de Inventario y Activos",
        "description": "Responsable de hardware MikroTik. Da de alta routers, realiza importaciones masivas por CSV, programa ventanas de mantenimiento y rota credenciales en bóveda.",
        "level": 7,
        "is_system_reserved": False,
        "badge_color": "teal",
    },
    SystemRoleEnum.AUDITOR: {
        "title": "Auditor de Seguridad y Cumplimiento",
        "description": "Auditoría forense de solo lectura estricta. Inspecciona la cadena inmutable WORM SHA-256, revisa logs de acceso y exporta informes certificados sin alterar nada.",
        "level": 8,
        "is_system_reserved": False,
        "badge_color": "indigo",
    },
    SystemRoleEnum.NOC_MONITOR: {
        "title": "Operador de Monitoreo NOC 24/7",
        "description": "Vigilancia continua del estado de red. Visualiza Wallboard, mapas de topología OSM, métricas de telemetría y alarmas sin permisos de escritura ni cambios.",
        "level": 9,
        "is_system_reserved": False,
        "badge_color": "sky",
    },
    SystemRoleEnum.SERVICE_ACCOUNT: {
        "title": "Cuenta de Servicio / API / Agentes IA",
        "description": "Identidad para integraciones automatizadas, agentes IA MCP, sondas externas y recolección de telemetría con permisos específicos de ejecución.",
        "level": 10,
        "is_system_reserved": False,
        "badge_color": "violet",
    },
}

ACTIONS_METADATA: list[dict[str, Any]] = [
    {
        "key": "TENANT_MANAGEMENT",
        "label": "Administración de Empresas (Multi-Tenant)",
        "category": "Administración y Seguridad",
        "description": "Creación, suspensión y cuotas de organizaciones/tenants en RoSGrid.",
    },
    {
        "key": "USER_MANAGEMENT",
        "label": "Gestión de Operadores y Usuarios",
        "category": "Administración y Seguridad",
        "description": "Creación, edición, reseteo 2FA y asignación de roles a operadores.",
    },
    {
        "key": "VIEW_ACTIVE_SESSIONS_KILLSWITCH",
        "label": "Sesiones Activas y Kill-Switch",
        "category": "Administración y Seguridad",
        "description": "Inspección de sesiones concurrentes y desconexión inmediata de tokens.",
    },
    {
        "key": "ROUTER_INVENTORY_CSV",
        "label": "Inventario de Routers y Carga CSV",
        "category": "Operaciones e Inventario",
        "description": "Alta de equipos MikroTik, geolocalización y procesamiento masivo CSV.",
    },
    {
        "key": "REVEAL_VAULT_KEYS",
        "label": "Revelar Credenciales en Bóveda",
        "category": "Administración y Seguridad",
        "description": "Visualización protegida con Step-Up Auth 2FA y autodestrucción en 30s.",
    },
    {
        "key": "TRIGGER_PASSWORD_ROTATION",
        "label": "Rotación de Contraseñas de Equipos",
        "category": "Administración y Seguridad",
        "description": "Disparo manual o programado de rotación criptográfica en MikroTik.",
    },
    {
        "key": "SCHEDULE_MAINTENANCE",
        "label": "Ventanas de Mantenimiento",
        "category": "Operaciones e Inventario",
        "description": "Silenciamiento temporal de alertas y programación de paradas técnicas.",
    },
    {
        "key": "VIEW_OSM_MAP_NOC_CHARTS",
        "label": "Mapas Topológicos OSM y Gráficas NOC",
        "category": "Telemetría y Diagnóstico",
        "description": "Visualización geográfica y telemetría de tráfico en tiempo real.",
    },
    {
        "key": "LIVE_DIAGNOSTICS",
        "label": "Herramientas en Vivo (Ping, Torch, Traceroute)",
        "category": "Telemetría y Diagnóstico",
        "description": "Pruebas de conectividad y análisis de flujos por socket en vivo.",
    },
    {
        "key": "L1_OPERATIONS",
        "label": "Operación de Interfaces y SFP DDM",
        "category": "Configuración y Control de Red",
        "description": "Habilitación/deshabilitación de puertos y diagnóstico óptico láser.",
    },
    {
        "key": "CONFIG_STANDARD_L1",
        "label": "Configuración Estándar Capa 1",
        "category": "Configuración y Control de Red",
        "description": "Parámetros de MTU, comentarios y asignaciones de red estándar.",
    },
    {
        "key": "CRITICAL_NETWORK_ACTIONS",
        "label": "Acciones Críticas de Red (Rutas / BGP)",
        "category": "Configuración y Control de Red",
        "description": "Modificación de tablas de enrutamiento dinámico, filtros y NAT crítico.",
    },
    {
        "key": "REBOOT_SHUTDOWN",
        "label": "Reinicio y Apagado de Routers",
        "category": "Configuración y Control de Red",
        "description": "Reinicio en caliente de RouterOS bajo Safe Mode o aprobación.",
    },
    {
        "key": "WEBFIG_L2_UNIVERSAL",
        "label": "Motor Universal Capa 2 (Bridges / VLANs / WireGuard)",
        "category": "Configuración y Control de Red",
        "description": "Gestión de switching, túneles WireGuard, MPLS y recursos Capa 2.",
    },
    {
        "key": "MANUAL_BACKUP_DIFF_GIT",
        "label": "Respaldos Manuales y Comparador Git Diff",
        "category": "Operaciones e Inventario",
        "description": "Generación de snapshots RSC, comparador visual y descarga cifrada.",
    },
    {
        "key": "RESTORE_BACKUP_CUSTOM_SCRIPT",
        "label": "Restauración de Scripts RSC y Backups",
        "category": "Configuración y Control de Red",
        "description": "Aplicación de configuraciones históricas o scripts personalizados.",
    },
    {
        "key": "BULK_ACTIONS_UPGRADE_ROS",
        "label": "Acciones Masivas y Actualizaciones RouterOS",
        "category": "Operaciones e Inventario",
        "description": "Ejecución por lote de comandos y upgrade de firmware en flota.",
    },
    {
        "key": "APPROVE_MAKER_CHECKER",
        "label": "Aprobación Maker-Checker (Cuatro Ojos)",
        "category": "Operaciones e Inventario",
        "description": "Autorización formal de solicitudes de cambio interceptadas con HTTP 202.",
    },
    {
        "key": "AUDIT_LOGS_QUERY",
        "label": "Consulta Forense de Auditoría WORM",
        "category": "Administración y Seguridad",
        "description": "Verificación de integridad de cadena SHA-256 y exportación firmada.",
    },
    {
        "key": "WEBFIG_L2_RPC_COMMANDS",
        "label": "Comandos RPC Contextuales Capa 2",
        "category": "Motor Universal Capa 2",
        "description": "Ejecución de verbos POST dinámicos (add-acme, sign, export-certificate, make-static, run).",
    },
    {
        "key": "WEBFIG_L2_BULK_OPS",
        "label": "Operaciones Masivas por Lote en Capa 2",
        "category": "Motor Universal Capa 2",
        "description": "Habilitar, deshabilitar, comentar o eliminar múltiples registros de Capa 2 bajo Safe Mode.",
    },
    {
        "key": "WEBFIG_L2_EXPORT_RSC",
        "label": "Exportación e Importación Contextual .rsc",
        "category": "Motor Universal Capa 2",
        "description": "Exportación CLI (.rsc) por submenú de Capa 2 y comparador Diff contra respaldo Git.",
    },
    {
        "key": "IPAM_VRFS_PREFIXES_MGMT",
        "label": "Gestión de IPAM Dual-Stack, VRFs y Prefijos",
        "category": "Módulos ISP & Telecom",
        "description": "Administración de VRFs, bloques CIDR IPv4/IPv6 y grilla de asignación de direcciones IP.",
    },
    {
        "key": "SUBSCRIBERS_QOS_PROVISIONING",
        "label": "Aprovisionamiento de Suscriptores y Planes QoS",
        "category": "Módulos ISP & Telecom",
        "description": "Alta de abonados PPPoE/DHCP, corte/reconexión (isolate/restore) y perfiles de velocidad.",
    },
    {
        "key": "FIELD_OPS_OPTICAL_NAP_MGMT",
        "label": "Toolkit de Campo y Cajas Ópticas FTTH (NAP/CTO)",
        "category": "Módulos ISP & Telecom",
        "description": "Gestión de cajas de distribución óptica, puertos 1..16, presupuesto láser y cortes de fibra.",
    },
    {
        "key": "BGP_LOOKING_GLASS_IPFIX",
        "label": "BGP Looking Glass y Analítica IPFIX",
        "category": "Telemetría y Diagnóstico",
        "description": "Consultas de tablas BGP v7 en vivo y colector de flujos Traffic-Flow / IPFIX.",
    },
    {
        "key": "ENTERPRISE_CIS_DRIFT_COMPLIANCE",
        "label": "Auditoría CIS Benchmark y Config Drift",
        "category": "Módulos Corporativos & Seguridad",
        "description": "Evaluación de las 36 directivas CIS RouterOS v7, auto-hardening y reversión de desviaciones.",
    },
    {
        "key": "ENTERPRISE_SDWAN_SLA_ROGUEDHCP",
        "label": "Orquestador SD-WAN, Monitor SLA y Rogue DHCP",
        "category": "Módulos Corporativos & Seguridad",
        "description": "Mallas WireGuard Hub & Spoke, sondas de latencia/jitter SLA y alerta de servidores DHCP intrusos.",
    },
    {
        "key": "WIFI_CAPSMAN_PROVISIONING",
        "label": "Consola Interactiva WiFi CAPsMAN v7",
        "category": "Módulos Corporativos & Seguridad",
        "description": "Aprovisionamiento de radios WiFi/Wave2, SSIDs, seguridad WPA2/WPA3, canales y expulsión de clientes.",
    },
    {
        "key": "TOPOLOGY_L2_CVE_SYSLOG_MCP",
        "label": "Topología Física L2, Matriz CVE, Syslog Live y MCP",
        "category": "Telemetría y Diagnóstico",
        "description": "Descubrimiento de vecinos MNDP/LLDP, escáner de CVEs por versión, terminal Syslog y agentes IA MCP.",
    },
]


class UpdateRolePermissionsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    permissions: dict[str, str] = Field(
        ...,
        description="Diccionario de acciones y nivel de permiso (ALLOW, MAKER_CHECKER, READ_ONLY, DENY)",
    )


async def _get_tenant_role_overrides(
    tenant_id: str,
    role_value: str,
    db: AsyncSession | None = None,
) -> dict[str, str] | None:
    try:
        redis = get_redis_client()
        raw = await redis.get(f"rg:{tenant_id}:rbac:{role_value}")
        if not raw:
            raw = await redis.get(f"rosgrid:{tenant_id}:rbac:{role_value}")
        if raw:
            return cast(dict[str, str], json.loads(raw))
    except Exception as exc:
        logger.warning("Fallo al leer overrides de RBAC en KeyDB: %s", exc)

    if db is not None and hasattr(db, "execute"):
        try:
            stmt = select(TenantRbacRoleOverride.permissions_json).where(
                TenantRbacRoleOverride.tenant_id == uuid.UUID(tenant_id),
                TenantRbacRoleOverride.role_name == role_value,
            )
            pg_perms = (await db.execute(stmt)).scalar_one_or_none()
            if isinstance(pg_perms, dict):
                normalized = {str(k): str(v) for k, v in pg_perms.items()}
                try:
                    await get_redis_client().set(f"rg:{tenant_id}:rbac:{role_value}", json.dumps(normalized))
                except Exception as cache_exc:
                    logger.debug("No se pudo calentar caché L2 RBAC en KeyDB: %s", cache_exc)
                return normalized
        except Exception as db_exc:
            logger.warning("Fallo al consultar overrides RBAC en PostgreSQL: %s", db_exc)
    return None


@router.get("/roles")
async def list_roles_and_permissions(
    claims: dict[str, Any] = Depends(require_action("USER_MANAGEMENT", allow_read_only=True)),
    db: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    """Devuelve los 11 roles del sistema con sus metadatos, descripciones y matriz de permisos."""
    tenant_id = str(claims["tid"])
    is_sa = claims["rol"] == SystemRoleEnum.SUPERADMIN_GLOBAL.value
    await set_tenant_context(db, uuid.UUID(tenant_id), is_superadmin=is_sa)

    result = []
    for role_enum in SystemRoleEnum:
        meta = ROLE_METADATA.get(role_enum, {})
        base_perms = dict(POLICY_MATRIX.get(role_enum, {}))

        # PostgreSQL es la fuente de verdad con caché L2 en KeyDB
        overrides = await _get_tenant_role_overrides(tenant_id, role_enum.value, db=db)
        effective_perms = {**base_perms, **(overrides or {})}

        result.append(
            {
                "role": role_enum.value,
                "title": meta.get("title", role_enum.value),
                "description": meta.get("description", "Sin descripción"),
                "level": meta.get("level", 99),
                "badge_color": meta.get("badge_color", "slate"),
                "is_system_reserved": meta.get("is_system_reserved", False),
                "has_custom_overrides": overrides is not None,
                "permissions": effective_perms,
            }
        )

    result.sort(key=lambda x: x["level"])
    return result


@router.get("/actions")
async def list_actions_metadata(
    claims: dict[str, Any] = Depends(require_action("USER_MANAGEMENT", allow_read_only=True)),
) -> list[dict[str, Any]]:
    """Devuelve el catálogo de 30 acciones auditables y configurables."""
    return ACTIONS_METADATA


@router.put("/roles/{role_name}/permissions")
async def update_role_permissions(
    role_name: str,
    payload: UpdateRolePermissionsRequest,
    request: Request = None,  # type: ignore[assignment]
    claims: dict[str, Any] = Depends(require_action("USER_MANAGEMENT")),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Define o modifica la matriz de permisos para un rol específico en el tenant."""
    try:
        target_role = SystemRoleEnum(role_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"Rol '{role_name}' inválido o no reconocido") from e

    if target_role == SystemRoleEnum.SUPERADMIN_GLOBAL:
        raise HTTPException(
            status_code=403,
            detail="El rol SUPERADMIN_GLOBAL es inmutable y está reservado por el núcleo de seguridad",
        )

    valid_levels = {ALLOW, MAKER_CHECKER, READ_ONLY, DENY}
    sanitized_perms: dict[str, str] = {}
    valid_action_keys = {a["key"] for a in ACTIONS_METADATA}

    for action_key, level in payload.permissions.items():
        if action_key in valid_action_keys:
            if level not in valid_levels:
                raise HTTPException(
                    status_code=400,
                    detail=f"Nivel de permiso '{level}' inválido para '{action_key}'. Válidos: {list(valid_levels)}",
                )
            sanitized_perms[action_key] = level

    actor_role = str(claims.get("rol") or "")
    if (
        actor_role != SystemRoleEnum.SUPERADMIN_GLOBAL.value
        and "TENANT_MANAGEMENT" in sanitized_perms
        and sanitized_perms["TENANT_MANAGEMENT"] != DENY
    ):
        raise HTTPException(
            status_code=403,
            detail="Solo SUPERADMIN_GLOBAL puede asignar o habilitar el permiso TENANT_MANAGEMENT",
        )

    tenant_id = str(claims["tid"])
    tenant_uuid = uuid.UUID(tenant_id)
    if db is not None and hasattr(db, "add"):
        is_sa = actor_role == SystemRoleEnum.SUPERADMIN_GLOBAL.value
        if hasattr(db, "execute"):
            await set_tenant_context(db, tenant_uuid, is_superadmin=is_sa)
            existing_override = (
                await db.execute(
                    select(TenantRbacRoleOverride).where(
                        TenantRbacRoleOverride.tenant_id == tenant_uuid,
                        TenantRbacRoleOverride.role_name == target_role.value,
                    )
                )
            ).scalar_one_or_none()
        else:
            existing_override = None

        actor_username = str(claims.get("preferred_username") or claims.get("username") or "admin")
        sub_val = claims.get("sub")
        actor_uid = uuid.UUID(str(sub_val)) if sub_val else None

        if existing_override is not None:
            existing_override.permissions_json = sanitized_perms
            existing_override.updated_by = actor_uid
            existing_override.updated_at = datetime.now(UTC)
        else:
            db.add(
                TenantRbacRoleOverride(
                    tenant_id=tenant_uuid,
                    role_name=target_role.value,
                    permissions_json=sanitized_perms,
                    updated_by=actor_uid,
                    updated_at=datetime.now(UTC),
                )
            )

        await write_audit_log(
            session=db,
            tenant_id=tenant_uuid,
            actor_user_id=actor_uid,
            actor_username=actor_username,
            actor_role=actor_role,
            actor_ip=get_client_ip(request),
            event_category="SECURITY",
            event_action="RBAC_ROLE_PERMISSIONS_UPDATED",
            after_state={"role": target_role.value, "permissions": sanitized_perms},
            status_code=200,
        )
        await db.commit()

    redis = get_redis_client()
    key = f"rg:{tenant_id}:rbac:{target_role.value}"
    await redis.set(key, json.dumps(sanitized_perms))
    if hasattr(redis, "delete"):
        await redis.delete(f"rosgrid:{tenant_id}:rbac:{target_role.value}")

    logger.info(
        "Permisos del rol %s actualizados por operador %s en tenant %s",
        target_role.value,
        claims.get("sub"),
        tenant_id,
    )

    return {
        "status": "success",
        "role": target_role.value,
        "message": f"Permisos del perfil {target_role.value} actualizados exitosamente para la organización.",
        "permissions": sanitized_perms,
    }


@router.post("/roles/{role_name}/reset")
async def reset_role_permissions(
    role_name: str,
    request: Request = None,  # type: ignore[assignment]
    claims: dict[str, Any] = Depends(require_action("USER_MANAGEMENT")),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Restaura los permisos de un rol a la matriz predeterminada de fábrica."""
    try:
        target_role = SystemRoleEnum(role_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"Rol '{role_name}' inválido") from e

    if target_role == SystemRoleEnum.SUPERADMIN_GLOBAL:
        raise HTTPException(
            status_code=403,
            detail="El rol SUPERADMIN_GLOBAL es inmutable y está reservado por el núcleo de seguridad",
        )

    tenant_id = str(claims["tid"])
    tenant_uuid = uuid.UUID(tenant_id)
    if db is not None and hasattr(db, "add"):
        actor_role = str(claims.get("rol") or "")
        is_sa = actor_role == SystemRoleEnum.SUPERADMIN_GLOBAL.value
        if hasattr(db, "execute"):
            await set_tenant_context(db, tenant_uuid, is_superadmin=is_sa)
            await db.execute(
                delete(TenantRbacRoleOverride).where(
                    TenantRbacRoleOverride.tenant_id == tenant_uuid,
                    TenantRbacRoleOverride.role_name == target_role.value,
                )
            )
        actor_username = str(claims.get("preferred_username") or claims.get("username") or "admin")
        sub_val = claims.get("sub")
        actor_uid = uuid.UUID(str(sub_val)) if sub_val else None
        await write_audit_log(
            session=db,
            tenant_id=tenant_uuid,
            actor_user_id=actor_uid,
            actor_username=actor_username,
            actor_role=actor_role,
            actor_ip=get_client_ip(request),
            event_category="SECURITY",
            event_action="RBAC_ROLE_PERMISSIONS_RESET",
            after_state={"role": target_role.value},
            status_code=200,
        )
        await db.commit()

    redis = get_redis_client()
    await redis.delete(f"rg:{tenant_id}:rbac:{target_role.value}")
    await redis.delete(f"rosgrid:{tenant_id}:rbac:{target_role.value}")

    default_perms = POLICY_MATRIX.get(target_role, {})

    return {
        "status": "success",
        "role": target_role.value,
        "message": f"Permisos del rol {target_role.value} restaurados a los valores estándar de fábrica.",
        "permissions": default_perms,
    }
