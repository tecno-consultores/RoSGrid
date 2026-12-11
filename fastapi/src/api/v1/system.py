# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints de Diagnóstico del Sistema y Telemetría Anónima de Instancias Activas (Spec 55 / Hito 27.18 y Spec 72 / Hito 29)."""

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import get_client_ip, get_current_user_claims, require_action, require_roles
from src.core.audit import write_audit_log
from src.db.session import get_tenant_db_session
from src.models.core import SystemRoleEnum
from src.schemas.diagnostics_siem import (
    DiagnosticBundleRequest,
    DiagnosticBundleResponse,
    SiemForwarderConfigResponse,
    SiemForwarderConfigUpdateRequest,
    SiemTestDeliveryResponse,
    UiErrorTelemetryItem,
    UiErrorTelemetryRecordResponse,
    VersionCheckStatusResponse,
)
from src.services.diagnostics_and_siem import (
    build_support_bundle_archive,
    get_siem_forwarder_config,
    record_ui_error_telemetry,
    send_siem_test_event,
    update_siem_forwarder_config,
)
from src.workers.telemetry_beacon_worker import (
    get_telemetry_beacon_status,
    send_telemetry_heartbeat_once,
)
from src.workers.version_check_worker import (
    check_github_release_once,
    get_version_check_status,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/system", tags=["System Management & Telemetry"])

_SYSTEM_ADMIN_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
)


def _resolve_tenant_key(claims: dict[str, Any]) -> str:
    """Resuelve el identificador de tenant para aislar buffers de diagnóstico y SIEM en KeyDB (CC = 1)."""
    return str(claims.get("tid") or "global")


@router.get(
    "/telemetry-beacon/status",
    summary="Estado de Telemetría Anónima de Instancias Activas",
    description="Retorna el estado del latido Zero-PII, identificador anónimo irreversible y último envío.",
    dependencies=[
        Depends(require_roles(*_SYSTEM_ADMIN_ROLES)),
        Depends(require_action("AUDIT_LOGS_QUERY", allow_read_only=True)),
    ],
)
async def get_beacon_status() -> dict[str, Any]:
    """Consulta el estado del latido de telemetría anónima de la instalación (CC = 1)."""
    return await get_telemetry_beacon_status()


@router.post(
    "/telemetry-beacon/trigger",
    summary="Disparo Manual de Latido de Telemetría",
    description="Fuerza un envío inmediato fail-silent del latido anónimo hacia rosgrid-web (solo Superadmin Global).",
    dependencies=[
        Depends(require_action("TENANT_MANAGEMENT")),
    ],
)
async def trigger_beacon_now() -> dict[str, Any]:
    """Ejecuta de forma inmediata un latido anónimo de telemetría hacia el portal oficial (CC = 1)."""
    return await send_telemetry_heartbeat_once()


@router.post(
    "/diagnostics/ui-error",
    response_model=UiErrorTelemetryRecordResponse,
    summary="Registrar Evento de Telemetría de Error de UI (Multi-Operador L1/L2/L3/Admin)",
    description="Permite a cualquier operador autenticado del tenant reportar fallas de UI/HTTP al Ring Buffer compartido en KeyDB y al SIEM del ISP.",
    dependencies=[Depends(require_action("VIEW_OSM_MAP_NOC_CHARTS", allow_read_only=True))],
)
async def report_ui_error_telemetry(
    payload: UiErrorTelemetryItem,
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> UiErrorTelemetryRecordResponse:
    """Registra un evento del Ring Buffer del navegador en KeyDB con trazabilidad de usuario y rol (CC = 1)."""
    role_val = str(claims.get("rol") or "UNKNOWN")
    username_val = str(claims.get("preferred_username") or claims.get("usr") or claims.get("username") or "operator")
    return await record_ui_error_telemetry(
        _resolve_tenant_key(claims),
        payload,
        reported_by_username=username_val,
        reported_by_role=role_val,
    )


@router.post(
    "/diagnostics/bundle",
    response_model=DiagnosticBundleResponse,
    summary="Generar Paquete de Diagnóstico 1-Click (.zip / .tar.gz)",
    description="Genera un paquete comprimido sanitizado con logs de frontend, backend y estado del sistema.",
    dependencies=[
        Depends(require_roles(*_SYSTEM_ADMIN_ROLES)),
        Depends(require_action("AUDIT_LOGS_QUERY")),
    ],
)
async def create_diagnostic_support_bundle(
    payload: DiagnosticBundleRequest,
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> DiagnosticBundleResponse:
    """Construye el archivo .zip o .tar.gz de soporte técnico sin secretos (CC = 1)."""
    role_val = str(claims.get("rol") or "UNKNOWN")
    return await build_support_bundle_archive(_resolve_tenant_key(claims), role_val, payload)


@router.get(
    "/siem-config",
    response_model=SiemForwarderConfigResponse,
    summary="Consultar Configuración del Conector SIEM del ISP",
    description="Retorna la configuración de reenvío hacia Graylog, Grafana Loki o Syslog del ISP.",
    dependencies=[
        Depends(require_roles(*_SYSTEM_ADMIN_ROLES)),
        Depends(require_action("AUDIT_LOGS_QUERY", allow_read_only=True)),
    ],
)
async def read_isp_siem_config(
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> SiemForwarderConfigResponse:
    """Consulta la configuración SIEM del tenant actual (CC = 1)."""
    db_session = db if isinstance(db, AsyncSession) else None
    return await get_siem_forwarder_config(_resolve_tenant_key(claims), db=db_session)


@router.put(
    "/siem-config",
    response_model=SiemForwarderConfigResponse,
    summary="Actualizar Configuración del Conector SIEM del ISP",
    description="Actualiza protocolo (GELF/Loki/Syslog), host, puerto y filtros de severidad del SIEM del ISP.",
    dependencies=[
        Depends(require_roles(*_SYSTEM_ADMIN_ROLES)),
        Depends(require_action("AUDIT_LOGS_QUERY")),
    ],
)
async def save_isp_siem_config(
    payload: SiemForwarderConfigUpdateRequest,
    request: Request = None,  # type: ignore[assignment]
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> SiemForwarderConfigResponse:
    """Actualiza la configuración SIEM del tenant actual en PG17/KeyDB y registra auditoría WORM (CC = 3)."""
    db_session = db if isinstance(db, AsyncSession) else None
    res = await update_siem_forwarder_config(_resolve_tenant_key(claims), payload, db=db_session)
    tid_raw = claims.get("tid")
    if tid_raw and db is not None and hasattr(db, "add"):
        actor_username = str(claims.get("preferred_username") or claims.get("username") or "admin")
        sub_val = claims.get("sub")
        await write_audit_log(
            session=db,
            tenant_id=uuid.UUID(str(tid_raw)),
            actor_user_id=uuid.UUID(str(sub_val)) if sub_val else None,
            actor_username=actor_username,
            actor_role=str(claims.get("rol") or ""),
            actor_ip=get_client_ip(request),
            event_category="SYSTEM_SECURITY",
            event_action="SIEM_CONFIG_UPDATED",
            after_state={
                "enabled": res.enabled,
                "protocol": res.protocol,
                "host": res.host,
                "port": res.port,
                "has_auth_token": res.has_auth_token,
            },
            status_code=200,
        )
        await db.commit()
    return res


@router.post(
    "/siem-config/test",
    response_model=SiemTestDeliveryResponse,
    summary="Enviar Log de Prueba al Colector SIEM del ISP",
    description="Envía un mensaje de prueba hacia el servidor Graylog, Loki o Syslog configurado y retorna latencia.",
    dependencies=[
        Depends(require_roles(*_SYSTEM_ADMIN_ROLES)),
        Depends(require_action("AUDIT_LOGS_QUERY")),
    ],
)
async def test_isp_siem_delivery(
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> SiemTestDeliveryResponse:
    """Ejecuta la prueba de entrega hacia el colector SIEM del ISP (CC = 1)."""
    db_session = db if isinstance(db, AsyncSession) else None
    return await send_siem_test_event(_resolve_tenant_key(claims), db=db_session)


@router.get(
    "/version-check",
    response_model=VersionCheckStatusResponse,
    summary="Consultar Estado del Comprobador de Versiones",
    description="Retorna el estado de la versión actual instalada frente a GitHub Releases (notificación pasiva).",
    dependencies=[
        Depends(get_current_user_claims),
        Depends(require_action("VIEW_OSM_MAP_NOC_CHARTS", allow_read_only=True)),
    ],
)
async def read_version_check_status() -> VersionCheckStatusResponse:
    """Retorna el estado en caché del comprobador pasivo de nuevas versiones (CC = 1)."""
    status_data = await get_version_check_status()
    return VersionCheckStatusResponse(**status_data)


@router.post(
    "/version-check/refresh",
    response_model=VersionCheckStatusResponse,
    summary="Forzar Comprobación de Nuevas Versiones en GitHub",
    description="Consulta GitHub Releases bajo rate limit y actualiza el caché en KeyDB (solo Superadmin Global).",
    dependencies=[
        Depends(require_action("TENANT_MANAGEMENT")),
    ],
)
async def trigger_version_check_refresh() -> VersionCheckStatusResponse:
    """Fuerza la comprobación inmediata en GitHub Releases respetando cooldown (CC = 1)."""
    status_data = await check_github_release_once(force=True)
    return VersionCheckStatusResponse(**status_data)
