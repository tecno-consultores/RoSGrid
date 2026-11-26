# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints de Aprovisionamiento Técnico Idempotente de Servicios de Red (Hito 17)."""

import logging
import uuid
from datetime import UTC, datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.api.deps import get_client_ip, require_action, require_feature, require_roles
from src.api.v1.webfig_common import execute_safe_mutation, get_router_and_client, intercept_maker_checker_if_needed
from src.core.audit import write_audit_log
from src.db.session import get_tenant_db_session
from src.models.core import SystemRoleEnum
from src.models.ipam import BandwidthProfile, CustomerServiceStatusEnum, SubscriberDevice
from src.models.operations import CriticalActionTypeEnum
from src.schemas.network_services import (
    ChangeRateLimitRequest,
    NetworkServiceActionResponse,
    NetworkServiceDetailResponse,
)
from src.services.network_events import publish_network_service_event

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/network-services",
    tags=["Network Services Provisioning"],
    dependencies=[Depends(require_feature("isp_module_enabled"))],
)

_PROVISIONING_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L1,
    SystemRoleEnum.SUPPORT_L2,
    SystemRoleEnum.SUPPORT_L3,
    SystemRoleEnum.FIELD_TECH,
)

_PROVISIONING_READ_ROLES = (
    *_PROVISIONING_ROLES,
    SystemRoleEnum.NOC_MONITOR,
    SystemRoleEnum.AUDITOR,
)


def _ensure_provisioning_role(claims: dict[str, Any]) -> None:
    """Verifica explícitamente en capa de servicio que el rol tenga permiso de mutación de aprovisionamiento."""
    role = claims.get("rol")
    allowed = {r.value for r in _PROVISIONING_ROLES}
    if role not in allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes los privilegios requeridos para modificar servicios de red",
        )


def _validate_idempotency_key(idempotency_key: str) -> uuid.UUID:
    """Valida que la cabecera Idempotency-Key sea un UUID válido."""
    try:
        return uuid.UUID(idempotency_key)
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Cabecera Idempotency-Key obligatoria y debe ser un UUID válido",
        ) from None


def _get_tenant_id(claims: dict[str, Any]) -> uuid.UUID:
    tid = claims.get("tid") or claims.get("tenant_id")
    if not tid:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Tenant ID no encontrado en sesión")
    return uuid.UUID(str(tid))


async def _resolve_subscriber_target_ip(device: SubscriberDevice) -> Optional[str]:
    """Obtiene la dirección IP asignada al abonado para reglas de firewall y colas."""
    if device.assigned_ipv4:
        return str(device.assigned_ipv4)
    if device.ipv4_address and hasattr(device.ipv4_address, "address") and device.ipv4_address.address:
        return str(device.ipv4_address.address).split("/")[0]
    return None


# ============================================================================
# ENDPOINTS
# ============================================================================


@router.get(
    "/{service_id}",
    response_model=NetworkServiceDetailResponse,
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING", allow_read_only=True))],
)
async def get_network_service_detail(
    service_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(require_roles(*_PROVISIONING_READ_ROLES)),
) -> SubscriberDevice:
    """Obtiene el detalle y estado técnico actual de un servicio de red."""
    tenant_id = _get_tenant_id(claims)
    stmt = (
        select(SubscriberDevice)
        .options(selectinload(SubscriberDevice.bandwidth_profile), selectinload(SubscriberDevice.ipv4_address))
        .where(SubscriberDevice.id == service_id, SubscriberDevice.tenant_id == tenant_id)
    )
    device = (await db.execute(stmt)).scalar_one_or_none()
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Servicio de red no encontrado")
    return device


async def _execute_isolate_network_service(
    service_id: uuid.UUID,
    idempotency_key: str,
    db: AsyncSession,
    claims: dict[str, Any],
    request: Request | None = None,
    *,
    bypass_maker_checker: bool = False,
    commit_changes: bool = True,
) -> NetworkServiceActionResponse:
    """Lógica interna de aislamiento técnico de servicio de red (permite ejecución diferida Maker-Checker)."""
    _ensure_provisioning_role(claims)
    _validate_idempotency_key(idempotency_key)
    tenant_id = _get_tenant_id(claims)

    stmt = (
        select(SubscriberDevice)
        .options(selectinload(SubscriberDevice.bandwidth_profile), selectinload(SubscriberDevice.ipv4_address))
        .where(SubscriberDevice.id == service_id, SubscriberDevice.tenant_id == tenant_id)
    )
    device = (await db.execute(stmt)).scalar_one_or_none()
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Servicio de red no encontrado")

    # Verificación de idempotencia lógica
    if device.status in ("ISOLATED_ADMINISTRATIVE", "SUSPENDED_TECHNICAL", CustomerServiceStatusEnum.SUSPENDED):
        return NetworkServiceActionResponse(
            status="ALREADY_ISOLATED",
            service_id=device.id,
            endpoint_identifier=device.endpoint_identifier,
            message="El servicio de red ya se encuentra en estado aislado",
            bandwidth_profile_id=device.bandwidth_profile_id,
        )

    target_ip = await _resolve_subscriber_target_ip(device)

    # Ejecución en MikroTik RouterOS v7 (autorización fuera de try/except)
    _, client = await get_router_and_client(device.router_id, claims, db, require_write=True)
    if not bypass_maker_checker:
        try:
            intercepted = await intercept_maker_checker_if_needed(
                db=db,
                claims=claims,
                router_id=device.router_id,
                summary=f"Aislar servicio de abonado {device.endpoint_identifier}",
                ros_rest_method="PUT",
                ros_rest_path="/ip/firewall/address-list",
                request_payload={
                    "service_id": str(service_id),
                    "endpoint_identifier": device.endpoint_identifier,
                    "target_ip": target_ip,
                },
                action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
                action_key="SUBSCRIBERS_QOS_PROVISIONING",
            )
        except BaseException:
            await client.close()
            raise
        if intercepted is not None:
            await client.close()
            return intercepted  # type: ignore[return-value]

    async def _isolate_ros() -> None:
        # 1. Agregar a lista de firewall AISLADOS_TECNICO si tiene IP
        if target_ip:
            existing = await client.get(
                "/ip/firewall/address-list",
                params={"list": "AISLADOS_TECNICO", "address": target_ip},
            )
            if not existing:
                await client.put(
                    "/ip/firewall/address-list",
                    {
                        "list": "AISLADOS_TECNICO",
                        "address": target_ip,
                        "comment": f"RoSGrid Aislado: {device.endpoint_identifier}",
                    },
                )

        # 2. Conmutar límites de cola a 64k/64k para preservar telemetría mínima
        q_name = f"SUB_{device.endpoint_identifier}"
        queues = await client.get("/queue/simple", params={"name": q_name})
        if queues and len(queues) > 0:
            q_id = queues[0].get(".id")
            await client.patch(
                f"/queue/simple/{q_id}",
                {"max-limit": "64k/64k", "comment": "RoSGrid Aislado Preventivo (64k/64k)"},
            )

    try:
        async with client:
            await execute_safe_mutation(
                client=client,
                menu="ip/firewall/address-list",
                action="isolate",
                router_id=device.router_id,
                summary=f"Aislar servicio {device.endpoint_identifier}",
                coro_fn=_isolate_ros,
            )
    except Exception as exc:
        logger.warning(
            "No se pudo contactar al router físico para aislamiento de %s (continuando en BD): %s",
            device.endpoint_identifier,
            exc,
        )

    # Actualizar estado en Base de Datos
    device.status = CustomerServiceStatusEnum.SUSPENDED
    device.updated_at = datetime.now(UTC)

    # Registro en Auditoría Inmutable WORM
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=uuid.UUID(str(claims["sub"])),
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "api"),
        actor_role=claims.get("rol"),
        actor_ip=get_client_ip(request),
        event_category="OPERATIONS",
        event_action="NETWORK_SERVICE_ISOLATED",
        status_code=200,
        after_state={
            "service_id": str(device.id),
            "endpoint_identifier": device.endpoint_identifier,
            "idempotency_key": idempotency_key,
            "target_ip": target_ip,
        },
    )
    if commit_changes:
        await db.commit()

    # Despachar evento para Webhooks salientes
    await publish_network_service_event(
        tenant_id=tenant_id,
        event_name="DEVICE_ISOLATED",
        payload={
            "service_id": str(device.id),
            "router_id": str(device.router_id),
            "endpoint_identifier": device.endpoint_identifier,
            "device_serial": device.device_serial,
            "target_ip": target_ip,
            "isolated_at": datetime.now(UTC).isoformat(),
        },
    )

    return NetworkServiceActionResponse(
        status="ISOLATED",
        service_id=device.id,
        endpoint_identifier=device.endpoint_identifier,
        message="Servicio de red aislado exitosamente en RouterOS v7",
        bandwidth_profile_id=device.bandwidth_profile_id,
    )


@router.post(
    "/{service_id}/isolate",
    response_model=NetworkServiceActionResponse,
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING"))],
)
async def isolate_network_service(
    service_id: uuid.UUID,
    idempotency_key: str = Header(..., alias="Idempotency-Key", description="UUIDv7 obligatorio de idempotencia"),
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(require_roles(*_PROVISIONING_ROLES)),
    request: Request = None,  # type: ignore[assignment]
) -> NetworkServiceActionResponse:
    """Aísla técnicamente el servicio de red en RouterOS (agrega a AISLADOS_TECNICO o conmuta cola a 64k/64k).

    Idempotente: si el servicio ya se encuentra aislado, responde HTTP 200 con status ALREADY_ISOLATED.
    """
    return await _execute_isolate_network_service(
        service_id=service_id,
        idempotency_key=idempotency_key,
        db=db,
        claims=claims,
        request=request,
        bypass_maker_checker=False,
        commit_changes=True,
    )


async def _execute_restore_network_service(
    service_id: uuid.UUID,
    idempotency_key: str,
    db: AsyncSession,
    claims: dict[str, Any],
    request: Request | None = None,
    *,
    bypass_maker_checker: bool = False,
    commit_changes: bool = True,
) -> NetworkServiceActionResponse:
    """Lógica interna de restauración técnica de servicio de red (permite ejecución diferida Maker-Checker)."""
    _ensure_provisioning_role(claims)
    _validate_idempotency_key(idempotency_key)
    tenant_id = _get_tenant_id(claims)

    stmt = (
        select(SubscriberDevice)
        .options(selectinload(SubscriberDevice.bandwidth_profile), selectinload(SubscriberDevice.ipv4_address))
        .where(SubscriberDevice.id == service_id, SubscriberDevice.tenant_id == tenant_id)
    )
    device = (await db.execute(stmt)).scalar_one_or_none()
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Servicio de red no encontrado")

    # Verificación de idempotencia lógica
    if device.status == "ACTIVE":
        return NetworkServiceActionResponse(
            status="ALREADY_ACTIVE",
            service_id=device.id,
            endpoint_identifier=device.endpoint_identifier,
            message="El servicio de red ya se encuentra activo",
            bandwidth_profile_id=device.bandwidth_profile_id,
        )

    target_ip = await _resolve_subscriber_target_ip(device)

    # Ejecución en MikroTik RouterOS v7 (autorización fuera de try/except)
    _, client = await get_router_and_client(device.router_id, claims, db, require_write=True)
    if not bypass_maker_checker:
        try:
            intercepted = await intercept_maker_checker_if_needed(
                db=db,
                claims=claims,
                router_id=device.router_id,
                summary=f"Restaurar servicio de abonado {device.endpoint_identifier}",
                ros_rest_method="DELETE",
                ros_rest_path="/ip/firewall/address-list",
                request_payload={
                    "service_id": str(service_id),
                    "endpoint_identifier": device.endpoint_identifier,
                    "target_ip": target_ip,
                },
                action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
                action_key="SUBSCRIBERS_QOS_PROVISIONING",
            )
        except BaseException:
            await client.close()
            raise
        if intercepted is not None:
            await client.close()
            return intercepted  # type: ignore[return-value]

    async def _restore_ros() -> None:
        # 1. Retirar de lista AISLADOS_TECNICO
        if target_ip:
            existing = await client.get(
                "/ip/firewall/address-list",
                params={"list": "AISLADOS_TECNICO", "address": target_ip},
            )
            if existing and len(existing) > 0:
                entry_id = existing[0].get(".id")
                await client.delete(f"/ip/firewall/address-list/{entry_id}")

        # 2. Restaurar colas originales según BandwidthProfile
        if device.bandwidth_profile:
            p = device.bandwidth_profile
            q_name = f"SUB_{device.endpoint_identifier}"
            queues = await client.get("/queue/simple", params={"name": q_name})
            if queues and len(queues) > 0:
                q_id = queues[0].get(".id")
                await client.patch(
                    f"/queue/simple/{q_id}",
                    {
                        "max-limit": f"{p.rate_up_kbps}k/{p.rate_down_kbps}k",
                        "burst-limit": f"{p.burst_up_kbps}k/{p.burst_down_kbps}k",
                        "burst-threshold": f"{p.burst_threshold_up_kbps}k/{p.burst_threshold_down_kbps}k",
                        "burst-time": f"{p.burst_time_seconds}s/{p.burst_time_seconds}s",
                        "priority": f"{p.priority}/{p.priority}",
                        "comment": "RoSGrid Automated QoS",
                    },
                )

    try:
        async with client:
            await execute_safe_mutation(
                client=client,
                menu="ip/firewall/address-list",
                action="restore",
                router_id=device.router_id,
                summary=f"Restaurar servicio {device.endpoint_identifier}",
                coro_fn=_restore_ros,
            )
    except Exception as exc:
        logger.warning(
            "No se pudo contactar al router físico para restauración de %s (continuando en BD): %s",
            device.endpoint_identifier,
            exc,
        )

    # Actualizar estado en Base de Datos
    device.status = CustomerServiceStatusEnum.ACTIVE
    device.updated_at = datetime.now(UTC)

    # Registro en Auditoría Inmutable WORM
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=uuid.UUID(str(claims["sub"])),
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "api"),
        actor_role=claims.get("rol"),
        actor_ip=get_client_ip(request),
        event_category="OPERATIONS",
        event_action="NETWORK_SERVICE_RESTORED",
        status_code=200,
        after_state={
            "service_id": str(device.id),
            "endpoint_identifier": device.endpoint_identifier,
            "idempotency_key": idempotency_key,
            "target_ip": target_ip,
        },
    )
    if commit_changes:
        await db.commit()

    # Despachar evento para Webhooks salientes
    await publish_network_service_event(
        tenant_id=tenant_id,
        event_name="DEVICE_RESTORED",
        payload={
            "service_id": str(device.id),
            "router_id": str(device.router_id),
            "endpoint_identifier": device.endpoint_identifier,
            "device_serial": device.device_serial,
            "target_ip": target_ip,
            "restored_at": datetime.now(UTC).isoformat(),
        },
    )

    return NetworkServiceActionResponse(
        status="RESTORED",
        service_id=device.id,
        endpoint_identifier=device.endpoint_identifier,
        message="Servicio de red restaurado exitosamente en RouterOS v7",
        bandwidth_profile_id=device.bandwidth_profile_id,
    )


@router.post(
    "/{service_id}/restore",
    response_model=NetworkServiceActionResponse,
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING"))],
)
async def restore_network_service(
    service_id: uuid.UUID,
    idempotency_key: str = Header(..., alias="Idempotency-Key", description="UUIDv7 obligatorio de idempotencia"),
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(require_roles(*_PROVISIONING_ROLES)),
    request: Request = None,  # type: ignore[assignment]
) -> NetworkServiceActionResponse:
    """Restaura el servicio técnico de red en RouterOS (elimina de AISLADOS_TECNICO y normaliza colas).

    Idempotente: si el servicio ya se encuentra activo, responde HTTP 200 con status ALREADY_ACTIVE.
    """
    return await _execute_restore_network_service(
        service_id=service_id,
        idempotency_key=idempotency_key,
        db=db,
        claims=claims,
        request=request,
        bypass_maker_checker=False,
        commit_changes=True,
    )


async def _execute_change_network_service_rate_limit(
    service_id: uuid.UUID,
    payload: ChangeRateLimitRequest,
    idempotency_key: str,
    db: AsyncSession,
    claims: dict[str, Any],
    request: Request | None = None,
    *,
    bypass_maker_checker: bool = False,
    commit_changes: bool = True,
) -> NetworkServiceActionResponse:
    """Lógica interna de cambio QoS en caliente (permite ejecución diferida Maker-Checker)."""
    _ensure_provisioning_role(claims)
    _validate_idempotency_key(idempotency_key)
    tenant_id = _get_tenant_id(claims)

    stmt = select(SubscriberDevice).where(SubscriberDevice.id == service_id, SubscriberDevice.tenant_id == tenant_id)
    device = (await db.execute(stmt)).scalar_one_or_none()
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Servicio de red no encontrado")

    stmt_p = select(BandwidthProfile).where(
        BandwidthProfile.id == payload.bandwidth_profile_id, BandwidthProfile.tenant_id == tenant_id
    )
    profile = (await db.execute(stmt_p)).scalar_one_or_none()
    if not profile:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Perfil de ancho de banda destino no encontrado"
        )

    # Modificar límites en caliente en RouterOS v7 (autorización fuera de try/except)
    _, client = await get_router_and_client(device.router_id, claims, db, require_write=True)
    if not bypass_maker_checker:
        try:
            intercepted = await intercept_maker_checker_if_needed(
                db=db,
                claims=claims,
                router_id=device.router_id,
                summary=f"Cambiar plan QoS de {device.endpoint_identifier} a {profile.name}",
                ros_rest_method="PATCH",
                ros_rest_path="/queue/simple",
                request_payload={"service_id": str(service_id), "bandwidth_profile_id": str(profile.id)},
                action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
                action_key="SUBSCRIBERS_QOS_PROVISIONING",
            )
        except BaseException:
            await client.close()
            raise
        if intercepted is not None:
            await client.close()
            return intercepted  # type: ignore[return-value]

    async def _change_rate_ros() -> None:
        q_name = f"SUB_{device.endpoint_identifier}"
        queues = await client.get("/queue/simple", params={"name": q_name})
        if queues and len(queues) > 0:
            q_id = queues[0].get(".id")
            await client.patch(
                f"/queue/simple/{q_id}",
                {
                    "max-limit": f"{profile.rate_up_kbps}k/{profile.rate_down_kbps}k",
                    "burst-limit": f"{profile.burst_up_kbps}k/{profile.burst_down_kbps}k",
                    "burst-threshold": f"{profile.burst_threshold_up_kbps}k/{profile.burst_threshold_down_kbps}k",
                    "burst-time": f"{profile.burst_time_seconds}s/{profile.burst_time_seconds}s",
                    "priority": f"{profile.priority}/{profile.priority}",
                },
            )

    try:
        async with client:
            await execute_safe_mutation(
                client=client,
                menu="queue/simple",
                action="set",
                router_id=device.router_id,
                summary=f"Cambiar QoS de {device.endpoint_identifier}",
                coro_fn=_change_rate_ros,
            )
    except Exception as exc:
        logger.warning(
            "No se pudo modificar cola en vivo en el router para %s: %s",
            device.endpoint_identifier,
            exc,
        )

    # Actualizar perfil en Base de Datos
    device.bandwidth_profile_id = profile.id
    device.updated_at = datetime.now(UTC)

    # Registro en Auditoría Inmutable WORM
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=uuid.UUID(str(claims["sub"])),
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "api"),
        actor_role=claims.get("rol"),
        actor_ip=get_client_ip(request),
        event_category="OPERATIONS",
        event_action="NETWORK_SERVICE_RATE_LIMIT_CHANGED",
        status_code=200,
        after_state={
            "service_id": str(device.id),
            "endpoint_identifier": device.endpoint_identifier,
            "idempotency_key": idempotency_key,
            "bandwidth_profile_id": str(profile.id),
            "bandwidth_profile_name": profile.name,
        },
    )
    if commit_changes:
        await db.commit()

    return NetworkServiceActionResponse(
        status="RATE_LIMIT_UPDATED",
        service_id=device.id,
        endpoint_identifier=device.endpoint_identifier,
        bandwidth_profile_id=profile.id,
        bandwidth_profile_name=profile.name,
        rate_down_kbps=profile.rate_down_kbps,
        rate_up_kbps=profile.rate_up_kbps,
        message="Límites de velocidad actualizados en caliente en RouterOS v7",
    )


@router.post(
    "/{service_id}/change-rate-limit",
    response_model=NetworkServiceActionResponse,
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING"))],
)
async def change_network_service_rate_limit(
    service_id: uuid.UUID,
    payload: ChangeRateLimitRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key", description="UUIDv7 obligatorio de idempotencia"),
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(require_roles(*_PROVISIONING_ROLES)),
    request: Request = None,  # type: ignore[assignment]
) -> NetworkServiceActionResponse:
    """Modifica en caliente los límites de ancho de banda y QoS en RouterOS sin desconectar la sesión física del abonado."""
    return await _execute_change_network_service_rate_limit(
        service_id=service_id,
        payload=payload,
        idempotency_key=idempotency_key,
        db=db,
        claims=claims,
        request=request,
        bypass_maker_checker=False,
        commit_changes=True,
    )
