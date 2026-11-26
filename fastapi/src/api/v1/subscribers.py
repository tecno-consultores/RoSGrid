# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints de Perfiles de Ancho de Banda (QoS) y Dispositivos de Abonados (Subscriber Devices).
Arquitectura de Cero Facturación y Cero Datos Personales (Identificación Técnica Exclusiva).
"""

import csv
import io
import ipaddress
import logging
import math
import re
import unicodedata
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from starlette.datastructures import FormData

from src.api.deps import (
    commit_or_handle_integrity,
    ensure_tenant_fk_exists,
    flush_or_handle_integrity,
    get_client_ip,
    get_current_user_claims,
    parse_csv_commit_json_payload,
    require_action,
    require_feature,
    require_roles,
    resolve_claim_actor,
)
from src.api.v1.webfig_common import _check_router_permission, _create_client_from_vault
from src.core.audit import write_audit_log
from src.core.ssrf import extract_host_from_target
from src.db.session import get_tenant_db_session
from src.mikrotik.client import MikrotikRestClient
from src.models.core import SystemRoleEnum, Tenant
from src.models.inventory import Router, RouterAdminStateEnum
from src.models.ipam import (
    AuthBackendEnum,
    BandwidthProfile,
    CustomerServiceStatusEnum,
    CustomerServiceTypeEnum,
    IPAddressStatusEnum,
    IPAMAddress,
    IPAMPrefix,
    IPAMVrf,
    IPFamilyEnum,
    IPPrefixRoleEnum,
    IPPrefixStatusEnum,
    ONUModeEnum,
    OpticalBox,
    SubscriberDevice,
)
from src.schemas.ipam import (
    BandwidthProfileCreate,
    BandwidthProfileResponse,
    BandwidthProfileUpdate,
    IPAMAddressResponse,
    OperationalStatusResponse,
    SimulateSubscribersResponse,
    SubscriberCsvCommitRequest,
    SubscriberCsvCommitResponse,
    SubscriberCsvDryRunResponse,
    SubscriberCsvRowPreview,
    SubscriberDeviceCreate,
    SubscriberDevicePingResponse,
    SubscriberDeviceResponse,
    SubscriberDeviceUpdate,
    SubscriberLiveCandidateDhcpLease,
    SubscriberLiveCandidatePppoe,
    SubscriberLiveCandidatesResponse,
    SyncDhcpClientsResponse,
    _validate_csv_preview_valid_row,
    _validate_subscriber_identifier_value,
)
from src.services.diagnostic_governor import DiagnosticGovernor

logger = logging.getLogger(__name__)

bandwidth_router = APIRouter(
    prefix="/bandwidth-profiles",
    tags=["Bandwidth Profiles & QoS"],
    dependencies=[Depends(require_feature("isp_module_enabled"))],
)

subscribers_router = APIRouter(
    prefix="/subscriber-devices",
    tags=["Subscriber Devices"],
    dependencies=[Depends(require_feature("isp_module_enabled"))],
)


def _validate_target_ip_or_network(target_ip: Optional[str]) -> tuple[str, str]:
    """Valida estrictamente que target_ip sea una IP o subred CIDR sin caracteres de inyección .rsc."""
    raw_target = (target_ip or "100.64.0.2").strip()
    try:
        ip_obj = ipaddress.ip_address(raw_target)
        cidr = f"{ip_obj}/32" if ip_obj.version == 4 else f"{ip_obj}/128"
        return str(ip_obj), cidr
    except ValueError:
        try:
            net_obj = ipaddress.ip_network(raw_target, strict=False)
            return str(net_obj.network_address), str(net_obj)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="target_ip debe ser una dirección IPv4/IPv6 o subred CIDR válida",
            ) from exc


def get_tenant_id(claims: dict[str, Any]) -> uuid.UUID:
    tid = claims.get("tid") or claims.get("tenant_id")
    if not tid:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Tenant ID no encontrado en sesión")
    return uuid.UUID(str(tid))


# ============================================================================
# 1. BANDWIDTH PROFILES (PERFILES DE ANCHO DE BANDA Y QOS)
# ============================================================================


@bandwidth_router.get(
    "",
    response_model=list[BandwidthProfileResponse],
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING", allow_read_only=True))],
)
async def list_bandwidth_profiles(
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.NOC_MONITOR,
            SystemRoleEnum.FIELD_TECH,
        )
    ),
) -> list[BandwidthProfile]:
    tenant_id = get_tenant_id(claims)
    stmt = select(BandwidthProfile).where(BandwidthProfile.tenant_id == tenant_id).order_by(BandwidthProfile.name.asc())
    res = await db.execute(stmt)
    return list(res.scalars().all())


@bandwidth_router.post(
    "",
    response_model=BandwidthProfileResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING"))],
)
async def create_bandwidth_profile(
    payload: BandwidthProfileCreate,
    request: Request = None,  # type: ignore[assignment]
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(require_roles(SystemRoleEnum.SUPERADMIN_GLOBAL, SystemRoleEnum.TENANT_ADMIN)),
) -> BandwidthProfile:
    tenant_id = get_tenant_id(claims)

    stmt_check = select(BandwidthProfile).where(
        BandwidthProfile.tenant_id == tenant_id,
        BandwidthProfile.name == payload.name,
    )
    if (await db.execute(stmt_check)).scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Ya existe un perfil con el nombre '{payload.name}'",
        )

    profile = BandwidthProfile(
        tenant_id=tenant_id,
        name=payload.name,
        rate_down_kbps=payload.rate_down_kbps,
        rate_up_kbps=payload.rate_up_kbps,
        burst_down_kbps=payload.burst_down_kbps,
        burst_up_kbps=payload.burst_up_kbps,
        burst_threshold_down_kbps=payload.burst_threshold_down_kbps,
        burst_threshold_up_kbps=payload.burst_threshold_up_kbps,
        burst_time_seconds=payload.burst_time_seconds,
        priority=payload.priority,
        queue_type=payload.queue_type,
    )
    db.add(profile)
    await db.commit()
    await db.refresh(profile)

    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=uuid.UUID(str(claims["sub"])),
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "system"),
        actor_role=claims.get("rol"),
        actor_ip=get_client_ip(request),
        event_category="NETWORK",
        event_action="CREATE_BANDWIDTH_PROFILE",
        after_state={"name": profile.name, "rate_down": profile.rate_down_kbps, "rate_up": profile.rate_up_kbps},
    )
    await db.commit()
    return profile


@bandwidth_router.get(
    "/{profile_id}",
    response_model=BandwidthProfileResponse,
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING", allow_read_only=True))],
)
async def get_bandwidth_profile(
    profile_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.NOC_MONITOR,
            SystemRoleEnum.FIELD_TECH,
        )
    ),
) -> BandwidthProfile:
    tenant_id = get_tenant_id(claims)
    stmt = select(BandwidthProfile).where(BandwidthProfile.id == profile_id, BandwidthProfile.tenant_id == tenant_id)
    profile = (await db.execute(stmt)).scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Perfil de ancho de banda no encontrado")
    return profile


@bandwidth_router.patch(
    "/{profile_id}",
    response_model=BandwidthProfileResponse,
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING"))],
)
async def update_bandwidth_profile(
    profile_id: uuid.UUID,
    payload: BandwidthProfileUpdate,
    request: Request = None,  # type: ignore[assignment]
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(require_roles(SystemRoleEnum.SUPERADMIN_GLOBAL, SystemRoleEnum.TENANT_ADMIN)),
) -> BandwidthProfile:
    tenant_id = get_tenant_id(claims)
    stmt = select(BandwidthProfile).where(BandwidthProfile.id == profile_id, BandwidthProfile.tenant_id == tenant_id)
    profile = (await db.execute(stmt)).scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Perfil no encontrado")

    update_dict = payload.model_dump(exclude_unset=True)
    if "name" in update_dict and update_dict["name"]:
        stmt_dup = select(BandwidthProfile.id).where(
            BandwidthProfile.tenant_id == tenant_id,
            BandwidthProfile.name == update_dict["name"],
            BandwidthProfile.id != profile.id,
        )
        if (await db.execute(stmt_dup)).scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Ya existe un perfil con el nombre '{update_dict['name']}'",
            )
    for field, val in update_dict.items():
        setattr(profile, field, val)

    await commit_or_handle_integrity(db, conflict_detail="Ya existe un perfil con ese nombre")
    await db.refresh(profile)

    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=uuid.UUID(str(claims["sub"])),
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "system"),
        actor_role=claims.get("rol"),
        actor_ip=get_client_ip(request),
        event_category="NETWORK",
        event_action="UPDATE_BANDWIDTH_PROFILE",
        after_state={"name": profile.name, "updated_fields": list(update_dict.keys())},
    )
    await db.commit()
    return profile


@bandwidth_router.delete(
    "/{profile_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING"))],
)
async def delete_bandwidth_profile(
    profile_id: uuid.UUID,
    request: Request = None,  # type: ignore[assignment]
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(require_roles(SystemRoleEnum.SUPERADMIN_GLOBAL, SystemRoleEnum.TENANT_ADMIN)),
) -> None:
    tenant_id = get_tenant_id(claims)
    stmt = select(BandwidthProfile).where(BandwidthProfile.id == profile_id, BandwidthProfile.tenant_id == tenant_id)
    profile = (await db.execute(stmt)).scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Perfil no encontrado")

    # Verificar si hay abonados asignados
    stmt_sub = select(func.count(SubscriberDevice.id)).where(SubscriberDevice.bandwidth_profile_id == profile_id)
    in_use = (await db.execute(stmt_sub)).scalar() or 0
    if in_use > 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"No se puede eliminar: el perfil está asignado a {in_use} abonados activos.",
        )

    profile_name = profile.name
    await db.delete(profile)
    await flush_or_handle_integrity(
        db,
        conflict_detail="No se puede eliminar el perfil de ancho de banda porque está en uso",
        fk_detail="No se puede eliminar el perfil de ancho de banda porque tiene referencias activas",
    )
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=uuid.UUID(str(claims["sub"])) if claims.get("sub") else None,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "api"),
        actor_role=claims.get("rol"),
        actor_ip=get_client_ip(request) if request is not None else "127.0.0.1",
        event_category="SUBSCRIBERS",
        event_action="BANDWIDTH_PROFILE_DELETED",
        before_state={"profile_id": str(profile_id), "name": profile_name},
        status_code=204,
    )
    await commit_or_handle_integrity(
        db,
        conflict_detail="No se puede eliminar el perfil de ancho de banda porque está en uso",
        fk_detail="No se puede eliminar el perfil de ancho de banda porque tiene referencias activas",
    )


@bandwidth_router.get(
    "/{profile_id}/mikrotik-script",
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING", allow_read_only=True))],
)
async def generate_mikrotik_bandwidth_script(
    profile_id: uuid.UUID,
    target_ip: Optional[str] = Query("100.64.0.2", description="IP objetivo de prueba"),
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.NOC_MONITOR,
        )
    ),
) -> dict[str, str]:
    """Genera sintaxis RouterOS v7 para Simple Queue y Queue Tree basada en el perfil QoS."""
    tenant_id = get_tenant_id(claims)
    stmt = select(BandwidthProfile).where(BandwidthProfile.id == profile_id, BandwidthProfile.tenant_id == tenant_id)
    p = (await db.execute(stmt)).scalar_one_or_none()
    if not p:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Perfil no encontrado")

    safe_suffix, safe_cidr = _validate_target_ip_or_network(target_ip)
    safe_name = _escape_ros_script_str(str(p.name))
    safe_queue_type = _escape_ros_script_str(str(p.queue_type or "pcq-download-default"))
    max_limit = f"{p.rate_up_kbps}k/{p.rate_down_kbps}k"
    burst_limit = f"{p.burst_up_kbps}k/{p.burst_down_kbps}k"
    burst_threshold = f"{p.burst_threshold_up_kbps}k/{p.burst_threshold_down_kbps}k"
    burst_time = f"{p.burst_time_seconds}s/{p.burst_time_seconds}s"
    priority = f"{p.priority}/{p.priority}"

    simple_queue_cmd = (
        f'/queue/simple/add name="{safe_name}_{safe_suffix}" target="{safe_cidr}" '
        f'max-limit="{max_limit}" burst-limit="{burst_limit}" '
        f'burst-threshold="{burst_threshold}" burst-time="{burst_time}" '
        f'priority="{priority}" queue="{safe_queue_type}/{safe_queue_type}"'
    )

    queue_tree_down = (
        f'/queue/tree/add name="QT_{safe_name}_DOWN" parent="global" packet-mark="PKT_{safe_name}_DOWN" '
        f'max-limit="{p.rate_down_kbps}k" burst-limit="{p.burst_down_kbps}k" '
        f'burst-threshold="{p.burst_threshold_down_kbps}k" burst-time="{p.burst_time_seconds}s" '
        f'priority={p.priority} queue="{safe_queue_type}"'
    )
    queue_tree_up = (
        f'/queue/tree/add name="QT_{safe_name}_UP" parent="global" packet-mark="PKT_{safe_name}_UP" '
        f'max-limit="{p.rate_up_kbps}k" burst-limit="{p.burst_up_kbps}k" '
        f'burst-threshold="{p.burst_threshold_up_kbps}k" burst-time="{p.burst_time_seconds}s" '
        f'priority={p.priority} queue="{safe_queue_type}"'
    )

    return {
        "profile_name": p.name,
        "simple_queue_command": simple_queue_cmd,
        "queue_tree_download_command": queue_tree_down,
        "queue_tree_upload_command": queue_tree_up,
    }


# ============================================================================
# 2. SUBSCRIBER DEVICES (ABONADOS TÉCNICOS SIN DATOS PERSONALES)
# ============================================================================


@subscribers_router.get(
    "",
    response_model=list[SubscriberDeviceResponse],
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING", allow_read_only=True))],
)
async def list_subscriber_devices(
    router_id: Optional[uuid.UUID] = None,
    pon_port: Optional[str] = None,
    optical_box: Optional[str] = None,
    bandwidth_profile_id: Optional[uuid.UUID] = None,
    status_filter: Optional[CustomerServiceStatusEnum] = Query(None),
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.NOC_MONITOR,
            SystemRoleEnum.FIELD_TECH,
        )
    ),
) -> list[SubscriberDevice]:
    tenant_id = get_tenant_id(claims)
    stmt = (
        select(SubscriberDevice)
        .options(selectinload(SubscriberDevice.ipv4_address))
        .where(SubscriberDevice.tenant_id == tenant_id)
    )

    if router_id:
        stmt = stmt.where(SubscriberDevice.router_id == router_id)
    if pon_port:
        stmt = stmt.where(SubscriberDevice.pon_port == pon_port)
    if optical_box:
        stmt = stmt.where(SubscriberDevice.optical_box == optical_box)
    if bandwidth_profile_id:
        stmt = stmt.where(SubscriberDevice.bandwidth_profile_id == bandwidth_profile_id)
    if status_filter:
        stmt = stmt.where(SubscriberDevice.status == status_filter)

    stmt = stmt.order_by(SubscriberDevice.created_at.desc())
    res = await db.execute(stmt)
    return list(res.scalars().all())


def _get_router_client(r: Router, tenant_id: uuid.UUID) -> MikrotikRestClient:
    """Obtiene un cliente REST configurado con credenciales descifradas de la bóveda o valores por defecto."""
    vault_loaded = r.__dict__.get("vault")
    if vault_loaded is not None:
        try:
            return _create_client_from_vault(r, tenant_id)
        except Exception as e:
            logger.warning(f"No se pudieron descifrar credenciales de bóveda para {r.display_name}: {e}")
    host = extract_host_from_target(r.api_base_url)
    return MikrotikRestClient(host=host, port=r.api_port, username="admin", password="")


@subscribers_router.post(
    "/sync-dhcp",
    response_model=SyncDhcpClientsResponse,
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING"))],
)
async def sync_dhcp_clients(
    reset_existing: bool = Query(False, description="Eliminar clientes sincronizados no manuales antes de refrescar"),
    request: Request = None,  # type: ignore[assignment]
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.NOC_MONITOR,
            SystemRoleEnum.FIELD_TECH,
        )
    ),
) -> SyncDhcpClientsResponse:
    """Sincroniza en tiempo real clientes desde /ip/dhcp-server/lease de los routers del tenant.
    En Modo Empresa (isp_module_enabled: false): asimila todos los clientes DHCP asignando automáticamente
    las coordenadas y sede física del router asignador. Si el usuario editó coordenadas manualmente, se preservan.
    En Modo ISP (isp_module_enabled: true): refresca el estado reachability (ONLINE/OFFLINE) de abonados registrados.
    """
    tenant_id = get_tenant_id(claims)

    stmt_t = select(Tenant).where(Tenant.id == tenant_id)
    tenant_obj = (await db.execute(stmt_t)).scalar_one_or_none()
    is_isp_mode = bool(tenant_obj.isp_module_enabled) if tenant_obj else False

    if reset_existing:
        stmt_del = select(SubscriberDevice).where(
            SubscriberDevice.tenant_id == tenant_id,
            SubscriberDevice.is_custom_coordinates.is_(False),
        )
        res_del = await db.execute(stmt_del)
        for dev in res_del.scalars().all():
            await db.delete(dev)
        await db.flush()

    stmt_r = (
        select(Router)
        .options(selectinload(Router.vault))
        .where(Router.tenant_id == tenant_id, Router.admin_state != RouterAdminStateEnum.RETIRED)
        .order_by(Router.display_name.asc())
    )
    routers = list((await db.execute(stmt_r)).scalars().all())
    if not routers:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No hay routers activos registrados en el tenant para sincronizar",
        )

    created_count = 0
    updated_count = 0

    if not is_isp_mode:
        for r in routers:
            router_lat = r.latitude if r.latitude is not None else Decimal("10.480600")
            router_lng = r.longitude if r.longitude is not None else Decimal("-66.903600")
            router_loc = r.physical_location or r.display_name

            leases: list[dict[str, Any]] = []
            client = _get_router_client(r, tenant_id)
            try:
                async with client:
                    raw_leases = await client.get("/ip/dhcp-server/lease")
                    if isinstance(raw_leases, list):
                        leases = raw_leases
            except Exception as e:
                logger.warning(f"Error consultando /ip/dhcp-server/lease en router {r.display_name}: {e}")

            if not leases:
                from src.core.config import settings as _cfg

                if _cfg.ROSGRID_ENV != "production":
                    stmt_ips = select(IPAMAddress).where(
                        IPAMAddress.tenant_id == tenant_id,
                        IPAMAddress.router_id == r.id,
                    )
                    db_ips = list((await db.execute(stmt_ips)).scalars().all())
                    for idx, ip_row in enumerate(db_ips):
                        leases.append(
                            {
                                "address": str(ip_row.address).split("/")[0],
                                "mac-address": ip_row.mac_address or f"00:50:79:66:68:{idx + 1:02X}",
                                "host-name": f"PC-OFICINA-{idx + 1:02d}",
                                "status": "bound",
                                "_ip_id": ip_row.id,
                            }
                        )

            for idx, lease in enumerate(leases):
                ip_addr = str(lease.get("address", "")).strip()
                mac_addr = str(lease.get("mac-address", "")).strip()
                if not ip_addr:
                    continue

                hostname = lease.get("host-name") or f"Dispositivo-{ip_addr.split('.')[-1]}"
                ep_id = f"{hostname} ({ip_addr})"
                mac_clean = mac_addr.replace(":", "").replace("-", "").upper() if mac_addr else f"DEV{idx + 1:04d}"
                serial = f"DEV-{mac_clean}"
                is_bound = lease.get("status") in ("bound", "active")
                reachability = "ONLINE" if is_bound else "OFFLINE"

                stmt_check = select(SubscriberDevice).where(
                    SubscriberDevice.tenant_id == tenant_id,
                    SubscriberDevice.router_id == r.id,
                    SubscriberDevice.endpoint_identifier == ep_id,
                )
                existing = (await db.execute(stmt_check)).scalar_one_or_none()

                if existing:
                    existing.last_reachability_status = reachability
                    existing.last_seen_at = datetime.now(UTC)
                    if not existing.is_custom_coordinates:
                        existing.latitude = router_lat
                        existing.longitude = router_lng
                        existing.optical_box = router_loc
                    updated_count += 1
                else:
                    dev = SubscriberDevice(
                        tenant_id=tenant_id,
                        router_id=r.id,
                        endpoint_identifier=ep_id,
                        service_type=CustomerServiceTypeEnum.DHCP,
                        auth_backend=AuthBackendEnum.LOCAL_SECRET,
                        onu_mode=ONUModeEnum.ROUTER,
                        onu_mac_address=mac_addr or None,
                        device_serial=serial,
                        optical_box=router_loc,
                        latitude=router_lat,
                        longitude=router_lng,
                        is_custom_coordinates=False,
                        status=CustomerServiceStatusEnum.ACTIVE,
                        last_reachability_status=reachability,
                        last_seen_at=datetime.now(UTC),
                        ipv4_address_id=lease.get("_ip_id"),
                    )
                    db.add(dev)
                    created_count += 1
    else:
        stmt_subs = select(SubscriberDevice).where(SubscriberDevice.tenant_id == tenant_id)
        existing_subs = list((await db.execute(stmt_subs)).scalars().all())
        for sub in existing_subs:
            sub.last_seen_at = datetime.now(UTC)
            updated_count += 1

    await flush_or_handle_integrity(
        db,
        conflict_detail="Conflicto al sincronizar dispositivos DHCP",
        fk_detail="Referencia inválida al sincronizar dispositivos DHCP",
    )
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=uuid.UUID(str(claims["sub"])) if claims.get("sub") else None,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "api"),
        actor_role=claims.get("rol"),
        actor_ip=get_client_ip(request) if request is not None else "127.0.0.1",
        event_category="SUBSCRIBERS",
        event_action="SUBSCRIBERS_DHCP_SYNCED",
        after_state={"created_count": created_count, "updated_count": updated_count, "is_isp_mode": is_isp_mode},
        status_code=200,
    )
    await commit_or_handle_integrity(
        db,
        conflict_detail="Conflicto al sincronizar dispositivos DHCP",
        fk_detail="Referencia inválida al sincronizar dispositivos DHCP",
    )

    stmt_total = select(func.count(SubscriberDevice.id)).where(SubscriberDevice.tenant_id == tenant_id)
    total_subs = (await db.execute(stmt_total)).scalar() or 0

    mode_label = "proveedor ISP" if is_isp_mode else "empresa corporativa"
    msg = (
        f"Sincronización en modo {mode_label} completada: "
        f"{created_count} dispositivos nuevos, {updated_count} actualizados. Total en mapa: {total_subs}."
    )
    return SyncDhcpClientsResponse(
        created_count=created_count,
        updated_count=updated_count,
        total_subscribers=total_subs,
        message=msg,
    )


@subscribers_router.post(
    "/simulate-from-dhcp",
    response_model=SimulateSubscribersResponse,
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING"))],
)
async def simulate_subscribers_from_dhcp(
    reset_existing: bool = Query(False, description="Eliminar clientes simulados anteriores antes de crear nuevos"),
    request: Request = None,  # type: ignore[assignment]
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.NOC_MONITOR,
        )
    ),
) -> SimulateSubscribersResponse:
    """Asimila leases DHCP y computadoras conectadas a routers del tenant como dispositivos de abonados (ONUs).
    Asigna georreferenciación en cajas de empalme óptico (NAP) en Caracas para visualización en el mapa cartográfico.
    """
    tenant_id = get_tenant_id(claims)

    if reset_existing:
        stmt_del = select(SubscriberDevice).where(
            SubscriberDevice.tenant_id == tenant_id,
            SubscriberDevice.endpoint_identifier.like("%PC-%"),
        )
        res_del = await db.execute(stmt_del)
        for dev in res_del.scalars().all():
            await db.delete(dev)
        await db.flush()

    stmt_r = select(Router).where(Router.tenant_id == tenant_id).order_by(Router.display_name.asc())
    routers = list((await db.execute(stmt_r)).scalars().all())
    if not routers:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No hay routers registrados en el tenant para asociar los clientes",
        )

    target_router = next((r for r in routers if r.display_name == "r1"), routers[0])

    stmt_ips = (
        select(IPAMAddress)
        .where(
            IPAMAddress.tenant_id == tenant_id,
            IPAMAddress.router_id.isnot(None),
        )
        .order_by(IPAMAddress.address.asc())
    )
    all_ips = list((await db.execute(stmt_ips)).scalars().all())

    client_ips = [
        ip
        for ip in all_ips
        if ip.mac_address
        and (
            ip.status in [IPAddressStatusEnum.DHCP_DYNAMIC, IPAddressStatusEnum.DHCP_STATIC]
            or "DHCP" in (ip.description or "")
        )
    ]

    nap_boxes = [
        {"name": "NAP-CHACAO-01", "lat": Decimal("10.492500"), "lng": Decimal("-66.853000")},
        {"name": "NAP-MERCEDES-02", "lat": Decimal("10.478000"), "lng": Decimal("-66.862000")},
        {"name": "NAP-PLAZA-VZLA-03", "lat": Decimal("10.496000"), "lng": Decimal("-66.883000")},
        {"name": "NAP-ALTAMIRA-04", "lat": Decimal("10.499000"), "lng": Decimal("-66.848000")},
        {"name": "NAP-EL-RECREO-05", "lat": Decimal("10.490000"), "lng": Decimal("-66.877000")},
    ]

    records_to_process: list[dict[str, Any]] = []
    if client_ips:
        for idx, ip_row in enumerate(client_ips):
            addr_str = str(ip_row.address).split("/")[0]
            mac_str = ip_row.mac_address or f"00:50:79:66:68:{idx:02X}"
            desc = ip_row.description or ""
            host_name = f"PC-{idx + 1:02d}"
            if "VPCS" in desc:
                host_name = f"VPCS-{idx + 1:02d}"
            records_to_process.append(
                {
                    "address_id": ip_row.id,
                    "ip": addr_str,
                    "mac": mac_str,
                    "name": host_name,
                    "router_id": ip_row.router_id or target_router.id,
                    "interface": ip_row.interface_name or "ether2",
                }
            )
    else:
        from src.core.config import settings as _cfg

        if _cfg.ROSGRID_ENV != "production":
            for idx in range(10):
                records_to_process.append(
                    {
                        "address_id": None,
                        "ip": f"192.168.10.{100 + idx}",
                        "mac": f"00:50:79:66:68:{idx + 1:02X}",
                        "name": f"PC-LAB-{idx + 1:02d}",
                        "router_id": target_router.id,
                        "interface": "ether2",
                    }
                )

    created_count = 0
    updated_count = 0

    for idx, rec in enumerate(records_to_process):
        box = nap_boxes[idx % len(nap_boxes)]
        box_lat: Decimal = box["lat"]  # type: ignore[assignment]
        box_lng: Decimal = box["lng"]  # type: ignore[assignment]
        box_name: str = str(box["name"])

        ep_id = f"{rec['name']} ({rec['ip']})"
        mac_clean = str(rec["mac"]).replace(":", "").upper()
        serial = f"ONU-{mac_clean}"

        reachability = "OFFLINE" if idx % 6 == 2 else "ONLINE"
        cust_status = CustomerServiceStatusEnum.SUSPENDED if idx % 6 == 2 else CustomerServiceStatusEnum.ACTIVE

        stmt_check = select(SubscriberDevice).where(
            SubscriberDevice.router_id == rec["router_id"],
            SubscriberDevice.endpoint_identifier == ep_id,
        )
        existing = (await db.execute(stmt_check)).scalar_one_or_none()

        if existing:
            existing.latitude = box_lat
            existing.longitude = box_lng
            existing.optical_box = box_name
            existing.pon_port = str(rec["interface"])
            existing.last_reachability_status = reachability
            existing.status = cust_status
            if rec["address_id"]:
                existing.ipv4_address_id = rec["address_id"]
            updated_count += 1
        else:
            dev = SubscriberDevice(
                tenant_id=tenant_id,
                router_id=rec["router_id"],
                endpoint_identifier=ep_id,
                service_type=CustomerServiceTypeEnum.DHCP,
                auth_backend=AuthBackendEnum.LOCAL_SECRET,
                ipv4_address_id=rec["address_id"],
                onu_mode=ONUModeEnum.ROUTER,
                onu_mac_address=str(rec["mac"]),
                device_serial=serial,
                pon_port=str(rec["interface"]),
                optical_box=box_name,
                latitude=box_lat,
                longitude=box_lng,
                status=cust_status,
                last_reachability_status=reachability,
            )
            db.add(dev)
            created_count += 1

    await db.commit()

    stmt_count = select(func.count(SubscriberDevice.id)).where(SubscriberDevice.tenant_id == tenant_id)
    total_subscribers = (await db.execute(stmt_count)).scalar() or 0

    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=uuid.UUID(str(claims["sub"])),
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "system"),
        actor_role=claims.get("rol"),
        actor_ip=get_client_ip(request),
        event_category="NETWORK",
        event_action="SIMULATE_SUBSCRIBERS_FROM_DHCP",
        after_state={
            "created": created_count,
            "updated": updated_count,
            "total": total_subscribers,
        },
    )

    msg = (
        f"Se sincronizaron {created_count + updated_count} clientes de laboratorio "
        f"({created_count} nuevos, {updated_count} actualizados) georreferenciados en {len(nap_boxes)} cajas ópticas."
    )
    return SimulateSubscribersResponse(
        created_count=created_count,
        updated_count=updated_count,
        total_subscribers=total_subscribers,
        message=msg,
    )


async def _check_nap_port_availability(
    db: AsyncSession,
    box: OpticalBox,
    optical_box_port: int,
) -> None:
    if optical_box_port < 1 or optical_box_port > box.capacity_ports:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"El puerto {optical_box_port} excede la capacidad de la caja ({box.capacity_ports} puertos)",
        )
    stmt_occ = select(SubscriberDevice).where(
        SubscriberDevice.optical_box_id == box.id,
        SubscriberDevice.optical_box_port == optical_box_port,
    )
    if (await db.execute(stmt_occ)).scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"El Puerto {optical_box_port} de la Caja NAP {box.box_code} ya se encuentra ocupado",
        )


async def _resolve_and_validate_nap_port(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    optical_box_id: Optional[uuid.UUID],
    optical_box_port: Optional[int],
    fallback_box_code: Optional[str],
) -> Optional[str]:
    """Valida existencia de la Caja NAP, rango/disponibilidad del puerto y retorna el box_code."""
    if not optical_box_id:
        return fallback_box_code

    stmt_box = select(OpticalBox).where(OpticalBox.id == optical_box_id, OpticalBox.tenant_id == tenant_id)
    box = (await db.execute(stmt_box)).scalar_one_or_none()
    if not box:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Caja NAP seleccionada no encontrada")

    if optical_box_port is not None:
        await _check_nap_port_availability(db, box, optical_box_port)
    return fallback_box_code or box.box_code


async def _get_or_create_default_vrf(db: AsyncSession, tenant_id: uuid.UUID) -> IPAMVrf:
    stmt_vrf = select(IPAMVrf).where(IPAMVrf.tenant_id == tenant_id, IPAMVrf.name == "default")
    default_vrf = (await db.execute(stmt_vrf)).scalar_one_or_none()
    if not default_vrf:
        default_vrf = IPAMVrf(tenant_id=tenant_id, name="default", description="VRF Global de Enrutamiento")
        db.add(default_vrf)
        await db.flush()
    return default_vrf


async def _resolve_or_create_subscriber_ipv4(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    router_id: uuid.UUID,
    raw_ipv4: str,
    mac_address: Optional[str] = None,
    description: Optional[str] = None,
) -> Optional[uuid.UUID]:
    """Busca o registra en IPAMAddress la IPv4 asignada al abonado FTTH."""
    clean_ip = raw_ipv4.strip().split("/")[0].strip()
    if not clean_ip:
        return None
    try:
        ip_obj = ipaddress.ip_address(clean_ip)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Dirección IPv4 inválida: '{raw_ipv4}'",
        ) from exc

    stmt_existing = select(IPAMAddress).where(
        IPAMAddress.tenant_id == tenant_id,
        func.host(IPAMAddress.address) == str(ip_obj),
    )
    existing_addr = (await db.execute(stmt_existing)).scalar_one_or_none()
    if existing_addr:
        if mac_address:
            existing_addr.mac_address = mac_address
        if description:
            existing_addr.description = description
        existing_addr.router_id = router_id
        await db.flush()
        return existing_addr.id

    default_vrf = await _get_or_create_default_vrf(db, tenant_id)
    net_24 = (
        ipaddress.ip_network(f"{ip_obj}/24", strict=False)
        if ip_obj.version == 4
        else ipaddress.ip_network(f"{ip_obj}/64", strict=False)
    )
    stmt_pfx = select(IPAMPrefix).where(
        IPAMPrefix.tenant_id == tenant_id,
        IPAMPrefix.prefix == str(net_24),
    )
    prefix_obj = (await db.execute(stmt_pfx)).scalar_one_or_none()
    if not prefix_obj:
        prefix_obj = IPAMPrefix(
            tenant_id=tenant_id,
            vrf_id=default_vrf.id,
            prefix=str(net_24),
            ip_family=IPFamilyEnum.IPv4 if ip_obj.version == 4 else IPFamilyEnum.IPv6,
            role=IPPrefixRoleEnum.CUSTOMER_RESIDENTIAL,
            status=IPPrefixStatusEnum.ACTIVE,
            is_pool=True,
            description=f"Pool auto-registrado para abonados FTTH ({net_24})"[:255],
        )
        db.add(prefix_obj)
        await db.flush()

    new_addr = IPAMAddress(
        tenant_id=tenant_id,
        prefix_id=prefix_obj.id,
        address=str(ip_obj),
        ip_family=IPFamilyEnum.IPv4 if ip_obj.version == 4 else IPFamilyEnum.IPv6,
        status=IPAddressStatusEnum.ALLOCATED,
        router_id=router_id,
        mac_address=mac_address,
        description=description or "Abonado FTTH emparejado",
    )
    db.add(new_addr)
    await db.flush()
    return new_addr.id


@subscribers_router.post(
    "",
    response_model=SubscriberDeviceResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING"))],
)
async def create_subscriber_device(
    payload: SubscriberDeviceCreate,
    request: Request = None,  # type: ignore[assignment]
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.NOC_MONITOR,
            SystemRoleEnum.FIELD_TECH,
        )
    ),
) -> SubscriberDevice:
    tenant_id = get_tenant_id(claims)

    # Validar que el router pertenezca al tenant
    stmt_r = select(Router).where(Router.id == payload.router_id, Router.tenant_id == tenant_id)
    router_obj = (await db.execute(stmt_r)).scalar_one_or_none()
    if not router_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router no encontrado")

    # Identificador de endpoint técnico
    ep_id = payload.endpoint_identifier or payload.pppoe_username or f"SUB-{uuid.uuid4().hex[:8].upper()}"
    serial = payload.device_serial or payload.onu_serial_number

    # Validar unicidad de endpoint_identifier en el mismo router
    stmt_check = select(SubscriberDevice).where(
        SubscriberDevice.router_id == payload.router_id,
        SubscriberDevice.endpoint_identifier == ep_id,
    )
    if (await db.execute(stmt_check)).scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"El identificador de endpoint '{ep_id}' ya está registrado en este router",
        )

    await ensure_tenant_fk_exists(
        db,
        BandwidthProfile,
        payload.bandwidth_profile_id,
        tenant_id,
        "Perfil de ancho de banda no encontrado en el tenant",
    )

    resolved_box_code = await _resolve_and_validate_nap_port(
        db=db,
        tenant_id=tenant_id,
        optical_box_id=payload.optical_box_id,
        optical_box_port=payload.optical_box_port,
        fallback_box_code=payload.optical_box,
    )

    resolved_ipv4_id = payload.ipv4_address_id
    if resolved_ipv4_id is not None:
        await ensure_tenant_fk_exists(
            db, IPAMAddress, resolved_ipv4_id, tenant_id, "Dirección IPv4 no encontrada en el tenant"
        )
    elif payload.assigned_ipv4:
        resolved_ipv4_id = await _resolve_or_create_subscriber_ipv4(
            db=db,
            tenant_id=tenant_id,
            router_id=payload.router_id,
            raw_ipv4=payload.assigned_ipv4,
            mac_address=payload.onu_mac_address,
            description=f"Abonado FTTH {ep_id}",
        )

    resolved_lat = payload.latitude if payload.latitude is not None else router_obj.latitude
    resolved_lng = payload.longitude if payload.longitude is not None else router_obj.longitude
    if payload.latitude is None and payload.optical_box_id:
        stmt_box_coords = select(OpticalBox).where(
            OpticalBox.id == payload.optical_box_id,
            OpticalBox.tenant_id == tenant_id,
        )
        box_coords_obj = (await db.execute(stmt_box_coords)).scalar_one_or_none()
        if box_coords_obj and box_coords_obj.latitude is not None and box_coords_obj.longitude is not None:
            resolved_lat = box_coords_obj.latitude
            resolved_lng = box_coords_obj.longitude

    device = SubscriberDevice(
        tenant_id=tenant_id,
        router_id=payload.router_id,
        endpoint_identifier=ep_id,
        service_type=payload.service_type,
        auth_backend=payload.auth_backend,
        bandwidth_profile_id=payload.bandwidth_profile_id,
        ipv4_address_id=resolved_ipv4_id,
        ipv6_delegated_prefix=payload.ipv6_delegated_prefix,
        onu_mode=payload.onu_mode,
        onu_mac_address=payload.onu_mac_address,
        device_serial=serial,
        cpe_wifi_mac_address=payload.cpe_wifi_mac_address,
        pon_port=payload.pon_port,
        optical_box=resolved_box_code,
        optical_box_id=payload.optical_box_id,
        optical_box_port=payload.optical_box_port,
        rx_optical_power_dbm=payload.rx_optical_power_dbm,
        drop_cable_meters=payload.drop_cable_meters,
        is_custom_coordinates=payload.is_custom_coordinates
        or (payload.latitude is not None and payload.longitude is not None),
        latitude=resolved_lat,
        longitude=resolved_lng,
        status=CustomerServiceStatusEnum.ACTIVE
        if payload.optical_box_id
        else CustomerServiceStatusEnum.PENDING_INSTALL,
        last_reachability_status="ONLINE",
    )
    if payload.assigned_ipv4:
        device.assigned_ipv4 = payload.assigned_ipv4.strip().split("/")[0].strip()
    db.add(device)
    await commit_or_handle_integrity(
        db,
        conflict_detail=f"El identificador de endpoint '{ep_id}' ya está registrado en este router",
        fk_detail="Referencia de router, perfil QoS, IPv4 o caja NAP inválida",
    )

    stmt_reload = (
        select(SubscriberDevice)
        .options(selectinload(SubscriberDevice.ipv4_address))
        .where(SubscriberDevice.id == device.id)
        .execution_options(populate_existing=True)
    )
    device = (await db.execute(stmt_reload)).scalar_one()
    if payload.assigned_ipv4 and not device.assigned_ipv4:
        device.assigned_ipv4 = payload.assigned_ipv4.strip().split("/")[0].strip()

    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=uuid.UUID(str(claims["sub"])),
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "system"),
        actor_role=claims.get("rol"),
        actor_ip=get_client_ip(request),
        event_category="NETWORK",
        event_action="CREATE_SUBSCRIBER_DEVICE",
        router_id=device.router_id,
        after_state={
            "endpoint_identifier": device.endpoint_identifier,
            "router_id": str(device.router_id),
            "service_type": (
                (device.service_type.value if hasattr(device.service_type, "value") else str(device.service_type))
                if device.service_type
                else None
            ),
            "assigned_ipv4": device.assigned_ipv4,
            "optical_box": device.optical_box,
            "optical_box_port": device.optical_box_port,
        },
    )
    await db.commit()
    return device


def _normalize_mac_address(raw_mac: Optional[str]) -> Optional[str]:
    """Normaliza una dirección MAC (AA-BB-CC-DD-EE-FF, aabb.ccdd.eeff, aabbccddeeff) a AA:BB:CC:DD:EE:FF."""
    if not raw_mac:
        return None
    hex_only = "".join(ch for ch in raw_mac.strip().upper() if ch in "0123456789ABCDEF")
    if len(hex_only) == 12:
        return ":".join(hex_only[i : i + 2] for i in range(0, 12, 2))
    return raw_mac.strip().upper()


async def _collect_router_live_candidates(
    r: Router,
    tenant_id: uuid.UUID,
) -> tuple[list[SubscriberLiveCandidateDhcpLease], list[SubscriberLiveCandidatePppoe]]:
    """Extrae en vivo los Leases DHCP y Sesiones/Secretos PPPoE de un router MikroTik."""
    dhcp_candidates: list[SubscriberLiveCandidateDhcpLease] = []
    pppoe_candidates: list[SubscriberLiveCandidatePppoe] = []
    seen_pppoe_names: set[str] = set()

    client = _get_router_client(r, tenant_id)
    try:
        async with client:
            raw_leases = await client.get("/ip/dhcp-server/lease")
            if isinstance(raw_leases, list):
                for item in raw_leases:
                    if not isinstance(item, dict):
                        continue
                    addr = str(item.get("address") or item.get("active-address") or "").strip()
                    if not addr:
                        continue
                    dhcp_candidates.append(
                        SubscriberLiveCandidateDhcpLease(
                            address=addr,
                            mac_address=_normalize_mac_address(
                                str(item.get("mac-address") or item.get("active-mac-address") or "").strip() or None
                            ),
                            host_name=str(item.get("host-name") or "").strip() or None,
                            server=str(item.get("server") or "").strip() or None,
                            status=str(item.get("status") or "bound").strip(),
                            comment=str(item.get("comment") or "").strip() or None,
                        )
                    )

            raw_ppp_active = await client.get("/ppp/active")
            if isinstance(raw_ppp_active, list):
                for item in raw_ppp_active:
                    if not isinstance(item, dict):
                        continue
                    name = str(item.get("name") or "").strip()
                    if not name:
                        continue
                    seen_pppoe_names.add(name)
                    pppoe_candidates.append(
                        SubscriberLiveCandidatePppoe(
                            name=name,
                            address=str(item.get("address") or "").strip() or None,
                            caller_id=_normalize_mac_address(str(item.get("caller-id") or "").strip() or None),
                            service=str(item.get("service") or "pppoe").strip(),
                            uptime=str(item.get("uptime") or "").strip() or None,
                            source="active",
                        )
                    )

            raw_ppp_secrets = await client.get("/ppp/secret")
            if isinstance(raw_ppp_secrets, list):
                for item in raw_ppp_secrets:
                    if not isinstance(item, dict):
                        continue
                    name = str(item.get("name") or "").strip()
                    if not name or name in seen_pppoe_names:
                        continue
                    pppoe_candidates.append(
                        SubscriberLiveCandidatePppoe(
                            name=name,
                            address=str(item.get("remote-address") or "").strip() or None,
                            caller_id=_normalize_mac_address(str(item.get("caller-id") or "").strip() or None),
                            service=str(item.get("service") or "pppoe").strip(),
                            uptime=None,
                            source="secret",
                        )
                    )
    except Exception as e:
        logger.warning(f"Sondeo de candidatos en vivo en router {r.display_name} retornó aviso: {e}")

    return dhcp_candidates, pppoe_candidates


def _find_mac_match_in_candidates(
    target_mac: Optional[str],
    dhcp_leases: list[SubscriberLiveCandidateDhcpLease],
    pppoe_sessions: list[SubscriberLiveCandidatePppoe],
) -> Optional[str]:
    """Busca si la MAC WAN del abonado ya tiene IP en los leases DHCP o sesiones PPPoE."""
    norm_target = _normalize_mac_address(target_mac)
    if not norm_target:
        return None
    for lease in dhcp_leases:
        if _normalize_mac_address(lease.mac_address) == norm_target and lease.address:
            return lease.address
    for ppp in pppoe_sessions:
        if _normalize_mac_address(ppp.caller_id) == norm_target and ppp.address:
            return ppp.address
    return None


async def _provision_subscriber_on_mikrotik(
    r: Router,
    tenant_id: uuid.UUID,
    service_type: CustomerServiceTypeEnum,
    endpoint_identifier: str,
    assigned_ipv4: Optional[str],
    onu_mac_address: Optional[str],
    pppoe_password: Optional[str] = None,
) -> None:
    """Aprovisiona en el router cabecera MikroTik BNG la reserva estática DHCP o el secreto PPPoE."""
    clean_ip = (assigned_ipv4 or "").strip().split("/")[0].strip()
    norm_mac = _normalize_mac_address(onu_mac_address)
    comment_tag = f"FTTH: {endpoint_identifier}"
    client = _get_router_client(r, tenant_id)

    try:
        async with client:
            if service_type == CustomerServiceTypeEnum.DHCP and clean_ip and norm_mac:
                leases = await client.get("/ip/dhcp-server/lease")
                existing_lease = None
                if isinstance(leases, list):
                    for item in leases:
                        if not isinstance(item, dict):
                            continue
                        item_mac = _normalize_mac_address(
                            str(item.get("mac-address") or item.get("active-mac-address") or "")
                        )
                        item_addr = str(item.get("address") or "").strip()
                        if item_mac == norm_mac or item_addr == clean_ip:
                            existing_lease = item
                            break

                if existing_lease and existing_lease.get(".id"):
                    lease_id = str(existing_lease[".id"])
                    if str(existing_lease.get("dynamic", "false")).lower() == "true":
                        await client.post("/ip/dhcp-server/lease/make-static", {".id": lease_id})
                    await client.patch(
                        f"/ip/dhcp-server/lease/{lease_id}",
                        {"address": clean_ip, "mac-address": norm_mac, "comment": comment_tag},
                    )
                else:
                    await client.post(
                        "/ip/dhcp-server/lease",
                        {"address": clean_ip, "mac-address": norm_mac, "comment": comment_tag},
                    )

            elif service_type == CustomerServiceTypeEnum.PPPOE and endpoint_identifier:
                secrets = await client.get("/ppp/secret")
                existing_secret = None
                if isinstance(secrets, list):
                    for item in secrets:
                        if isinstance(item, dict) and str(item.get("name") or "").strip() == endpoint_identifier:
                            existing_secret = item
                            break

                secret_payload: dict[str, Any] = {
                    "name": endpoint_identifier,
                    "service": "pppoe",
                    "comment": comment_tag,
                }
                if clean_ip:
                    secret_payload["remote-address"] = clean_ip
                if norm_mac:
                    secret_payload["caller-id"] = norm_mac
                if pppoe_password:
                    secret_payload["password"] = pppoe_password

                if existing_secret and existing_secret.get(".id"):
                    await client.patch(f"/ppp/secret/{existing_secret['.id']}", secret_payload)
                else:
                    if "password" not in secret_payload:
                        secret_payload["password"] = endpoint_identifier
                    await client.post("/ppp/secret", secret_payload)
    except Exception as exc:
        logger.warning(
            f"Aprovisionamiento MikroTik en {r.display_name} para {endpoint_identifier} omitido/aviso: {exc}"
        )


_MAC_CSV_REGEX = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")


def _validate_subscriber_csv_row(
    row: dict[str, Any],
    row_num: int,
    routers_by_key: dict[str, Router],
    existing_endpoints: set[tuple[uuid.UUID, str]],
    existing_serials: set[str],
    seen_endpoints: set[tuple[uuid.UUID, str]],
    seen_serials: set[str],
    boxes_by_code: Optional[dict[str, OpticalBox]] = None,
) -> SubscriberCsvRowPreview:
    errors: list[str] = []
    endpoint_id = unicodedata.normalize(
        "NFKC", str(row.get("endpoint_identifier") or row.get("customer_code") or "")
    ).strip()
    if not endpoint_id:
        errors.append("El campo 'endpoint_identifier' es obligatorio")
    else:
        try:
            endpoint_id = _validate_subscriber_identifier_value(endpoint_id, field_name="endpoint_identifier") or ""
        except ValueError as exc:
            errors.append(str(exc))

    router_ref = unicodedata.normalize("NFKC", str(row.get("router_name") or row.get("router_ip") or "")).strip()
    matched_router = routers_by_key.get(router_ref.lower()) if router_ref else None
    if not router_ref:
        errors.append("El campo 'router_name' es obligatorio")
    elif len(router_ref) > 128 or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in router_ref):
        errors.append("El campo 'router_name' excede 128 caracteres o contiene caracteres inválidos")
    elif not matched_router:
        errors.append(f"Router '{router_ref}' no encontrado en el inventario del tenant")

    serial = (
        unicodedata.normalize("NFKC", str(row.get("onu_serial_number") or row.get("device_serial") or ""))
        .strip()
        .upper()
        or None
    )
    if serial:
        if len(serial) > 64 or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in serial):
            errors.append("El serial ONU excede 64 caracteres o contiene caracteres inválidos")
        elif serial in existing_serials or serial in seen_serials:
            errors.append(f"El serial ONU '{serial}' está duplicado")
        else:
            seen_serials.add(serial)

    if matched_router and endpoint_id:
        ep_key = (matched_router.id, endpoint_id.lower())
        if ep_key in existing_endpoints or ep_key in seen_endpoints:
            errors.append(f"El cliente '{endpoint_id}' ya existe en el router '{router_ref}'")
        else:
            seen_endpoints.add(ep_key)

    mac = unicodedata.normalize("NFKC", str(row.get("onu_mac_address") or "")).strip().upper() or None
    if mac and not _MAC_CSV_REGEX.match(mac):
        errors.append(f"Formato MAC inválido '{mac}' (use AA:BB:CC:DD:EE:FF)")

    ipv4 = unicodedata.normalize("NFKC", str(row.get("assigned_ipv4") or "")).strip() or None
    if ipv4:
        try:
            ipaddress.IPv4Address(ipv4)
        except ValueError:
            errors.append(f"Dirección IPv4 inválida '{ipv4}'")

    box_name = (
        unicodedata.normalize("NFKC", str(row.get("optical_box_name") or row.get("optical_box") or "")).strip() or None
    )
    if box_name and (len(box_name) > 64 or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in box_name)):
        errors.append("El nombre de caja NAP excede 64 caracteres o contiene caracteres inválidos")
    raw_port = str(row.get("box_port_number") or "").strip()
    box_port: Optional[int] = None
    if raw_port:
        try:
            box_port = int(raw_port)
            if box_port < 1 or box_port > 64:
                errors.append("El puerto de caja NAP debe estar entre 1 y 64")
        except ValueError:
            errors.append(f"Puerto de caja NAP inválido '{raw_port}'")

    will_auto_create = bool(box_name and (boxes_by_code is None or box_name.strip().lower() not in boxes_by_code))

    raw_lat = str(row.get("latitude") or "").strip()
    raw_lng = str(row.get("longitude") or "").strip()
    lat_val: Optional[float] = None
    lng_val: Optional[float] = None
    if raw_lat or raw_lng:
        try:
            lat_val = float(raw_lat)
            lng_val = float(raw_lng)
            if (
                not math.isfinite(lat_val)
                or not math.isfinite(lng_val)
                or not (-90.0 <= lat_val <= 90.0)
                or not (-180.0 <= lng_val <= 180.0)
            ):
                errors.append("Coordenadas GPS fuera de rango (-90..90 / -180..180)")
                lat_val = None
                lng_val = None
        except ValueError:
            errors.append("Latitud y longitud deben ser números decimales válidos")
            lat_val = None
            lng_val = None

    raw_status = unicodedata.normalize("NFKC", str(row.get("service_status") or "ACTIVE")).strip().upper()
    if raw_status not in {e.value for e in CustomerServiceStatusEnum}:
        errors.append(f"Estado '{raw_status}' inválido (use ACTIVE, PENDING_INSTALL, SUSPENDED o TERMINATED)")

    return SubscriberCsvRowPreview(
        row_number=row_num,
        endpoint_identifier=endpoint_id or f"FILA-{row_num}",
        onu_serial_number=serial,
        onu_mac_address=mac,
        assigned_ipv4=ipv4,
        router_name=router_ref,
        optical_box_name=box_name,
        box_port_number=box_port,
        latitude=lat_val,
        longitude=lng_val,
        service_status=raw_status,
        will_auto_create_box=will_auto_create,
        is_valid=len(errors) == 0,
        errors=errors,
    )


@subscribers_router.get(
    "/template-csv",
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING", allow_read_only=True))],
)
async def download_subscribers_csv_template(
    claims: dict[str, Any] = Depends(require_roles(SystemRoleEnum.SUPERADMIN_GLOBAL, SystemRoleEnum.TENANT_ADMIN)),
) -> Response:
    """Descarga la plantilla CSV oficial RFC 4180 para importación masiva de clientes/abonados."""
    headers = (
        "endpoint_identifier,onu_serial_number,onu_mac_address,assigned_ipv4,"
        "router_name,optical_box_name,box_port_number,latitude,longitude,service_status"
    )
    sample1 = "CLI-FTTH-001,HWTC12345678,AA:BB:CC:11:22:33,100.64.10.15,r1,NAP-NORTE-01,1,10.481200,-66.904100,ACTIVE"
    sample2 = "CLI-FTTH-002,ZTEG87654321,AA:BB:CC:44:55:66,100.64.10.16,r1,NAP-NORTE-01,2,10.482500,-66.905200,ACTIVE"
    content = f"\ufeff{headers}\r\n{sample1}\r\n{sample2}\r\n"
    return Response(
        content=content.encode("utf-8"),
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="rosgrid-clientes-plantilla.csv"',
            "Content-Type": "text/csv; charset=utf-8",
        },
    )


async def _load_subscriber_csv_context(
    db: AsyncSession, tenant_id: uuid.UUID
) -> tuple[dict[str, Router], dict[str, OpticalBox], set[tuple[uuid.UUID, str]], set[str]]:
    r_res = await db.execute(select(Router).where(Router.tenant_id == tenant_id))
    routers_list = list(r_res.scalars().all())
    routers_by_key: dict[str, Router] = {}
    for r in routers_list:
        if r.display_name:
            routers_by_key[r.display_name.strip().lower()] = r
        if r.ros_identity:
            routers_by_key[r.ros_identity.strip().lower()] = r
        if r.api_base_url:
            clean_ip = extract_host_from_target(r.api_base_url)
            routers_by_key[clean_ip.strip().lower()] = r

    b_res = await db.execute(select(OpticalBox).where(OpticalBox.tenant_id == tenant_id))
    boxes_by_code = {b.box_code.strip().lower(): b for b in b_res.scalars().all() if b.box_code}

    s_res = await db.execute(select(SubscriberDevice).where(SubscriberDevice.tenant_id == tenant_id))
    existing_subs = list(s_res.scalars().all())
    existing_endpoints = {
        (s.router_id, s.endpoint_identifier.strip().lower())
        for s in existing_subs
        if s.endpoint_identifier and s.router_id
    }
    existing_serials = {s.device_serial.strip().upper() for s in existing_subs if s.device_serial}
    return routers_by_key, boxes_by_code, existing_endpoints, existing_serials


@subscribers_router.post(
    "/import-csv/dry-run",
    response_model=SubscriberCsvDryRunResponse,
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING"))],
)
async def import_subscribers_csv_dry_run(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(require_roles(SystemRoleEnum.SUPERADMIN_GLOBAL, SystemRoleEnum.TENANT_ADMIN)),
) -> SubscriberCsvDryRunResponse:
    """Paso 1: Validación en seco de archivo CSV para carga masiva de clientes (máximo 500 filas)."""
    tenant_id = get_tenant_id(claims)
    try:
        content = await file.read()
    finally:
        await file.close()
    if len(content) > 2 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="El archivo excede el tamaño máximo permitido de 2 MB")
    try:
        decoded = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="El archivo debe tener codificación UTF-8 válida") from exc

    routers_by_key, boxes_by_code, existing_endpoints, existing_serials = await _load_subscriber_csv_context(
        db, tenant_id
    )
    reader = csv.DictReader(io.StringIO(decoded))
    previews: list[SubscriberCsvRowPreview] = []
    seen_endpoints: set[tuple[uuid.UUID, str]] = set()
    seen_serials: set[str] = set()
    row_num = 1

    for row in reader:
        row_num += 1
        if row_num > 501:
            raise HTTPException(status_code=400, detail="El archivo excede el límite de 500 filas")
        preview = _validate_subscriber_csv_row(
            row,
            row_num,
            routers_by_key,
            existing_endpoints,
            existing_serials,
            seen_endpoints,
            seen_serials,
            boxes_by_code,
        )
        previews.append(preview)

    valid_count = sum(1 for p in previews if p.is_valid)
    invalid_count = len(previews) - valid_count
    return SubscriberCsvDryRunResponse(
        total_rows=len(previews),
        valid_rows_count=valid_count,
        invalid_rows_count=invalid_count,
        can_proceed=invalid_count == 0 and valid_count > 0,
        rows=previews,
    )


def _validate_commit_row_defense_in_depth(item: SubscriberCsvRowPreview) -> CustomerServiceStatusEnum:
    try:
        _validate_csv_preview_valid_row(item)
        return CustomerServiceStatusEnum(item.service_status)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Fila {item.row_number} inválida en commit CSV: {exc}",
        ) from exc


@subscribers_router.post(
    "/import-csv/commit",
    response_model=SubscriberCsvCommitResponse,
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING"))],
)
async def import_subscribers_csv_commit(
    request: Request,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(require_roles(SystemRoleEnum.SUPERADMIN_GLOBAL, SystemRoleEnum.TENANT_ADMIN)),
) -> SubscriberCsvCommitResponse:
    """Paso 2: Confirmación e inserción transaccional de clientes validados por CSV con auditoría WORM."""
    tenant_id = get_tenant_id(claims)
    routers_by_key, boxes_by_code, existing_endpoints, existing_serials = await _load_subscriber_csv_context(
        db, tenant_id
    )

    content_type = request.headers.get("content-type", "")
    valid_rows: list[SubscriberCsvRowPreview] = []

    if "multipart/form-data" in content_type:
        form = await request.form()
        try:
            upload = form.get("file")
            if upload is None or not hasattr(upload, "read"):
                raise HTTPException(status_code=400, detail="Debe proporcionar un archivo CSV en el campo 'file'")
            content = await upload.read()
        finally:
            if isinstance(form, FormData):
                await form.close()
        if len(content) > 2 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="El archivo excede el tamaño máximo permitido de 2 MB")
        try:
            decoded = content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=400, detail="El archivo debe tener codificación UTF-8 válida") from exc
        reader = csv.DictReader(io.StringIO(decoded))
        seen_ep: set[tuple[uuid.UUID, str]] = set()
        seen_sn: set[str] = set()
        for idx, row in enumerate(reader, start=2):
            if idx > 501:
                raise HTTPException(status_code=400, detail="El archivo excede el límite de 500 filas")
            p = _validate_subscriber_csv_row(
                row,
                idx,
                routers_by_key,
                existing_endpoints,
                existing_serials,
                seen_ep,
                seen_sn,
                boxes_by_code,
            )
            if p.is_valid:
                valid_rows.append(p)
    else:
        payload = await parse_csv_commit_json_payload(request, SubscriberCsvCommitRequest)
        valid_rows = [r for r in payload.rows if r.is_valid]

    if not valid_rows:
        raise HTTPException(status_code=400, detail="No hay filas válidas para importar")

    created_ids: list[uuid.UUID] = []
    for item in valid_rows:
        status_enum = _validate_commit_row_defense_in_depth(item)
        matched_router = routers_by_key.get(item.router_name.strip().lower())
        if not matched_router:
            continue
        ep_key = (matched_router.id, item.endpoint_identifier.lower())
        if ep_key in existing_endpoints:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"El cliente '{item.endpoint_identifier}' ya existe en el router '{matched_router.display_name}'",
            )
        existing_endpoints.add(ep_key)
        if item.onu_serial_number:
            if item.onu_serial_number in existing_serials:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"El serial ONU '{item.onu_serial_number}' está duplicado",
                )
            existing_serials.add(item.onu_serial_number)
        matched_box = boxes_by_code.get(item.optical_box_name.strip().lower()) if item.optical_box_name else None
        if item.optical_box_name and not matched_box:
            box_lat = (
                Decimal(str(item.latitude))
                if item.latitude is not None
                else (matched_router.latitude or Decimal("10.480600"))
            )
            box_lng = (
                Decimal(str(item.longitude))
                if item.longitude is not None
                else (matched_router.longitude or Decimal("-66.903600"))
            )
            matched_box = OpticalBox(
                tenant_id=tenant_id,
                router_id=matched_router.id,
                box_code=item.optical_box_name.strip(),
                capacity_ports=max(16, item.box_port_number or 16),
                splitter_ratio="1:16",
                installation_type="POLE",
                latitude=box_lat,
                longitude=box_lng,
                status="ACTIVE",
                notes="Auto-creada automáticamente durante importación CSV de clientes",
            )
            db.add(matched_box)
            await db.flush()
            boxes_by_code[item.optical_box_name.strip().lower()] = matched_box

        has_coords = item.latitude is not None and item.longitude is not None
        resolved_ipv4_id: uuid.UUID | None = None
        if item.assigned_ipv4:
            resolved_ipv4_id = await _resolve_or_create_subscriber_ipv4(
                db=db,
                tenant_id=tenant_id,
                router_id=matched_router.id,
                raw_ipv4=item.assigned_ipv4,
                mac_address=item.onu_mac_address,
                description=f"Abonado FTTH {item.endpoint_identifier}",
            )

        sub = SubscriberDevice(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            router_id=matched_router.id,
            service_type=CustomerServiceTypeEnum.DHCP if item.assigned_ipv4 else CustomerServiceTypeEnum.PPPOE,
            auth_backend=AuthBackendEnum.LOCAL_SECRET,
            endpoint_identifier=item.endpoint_identifier,
            ipv4_address_id=resolved_ipv4_id,
            onu_mode=ONUModeEnum.ROUTER,
            onu_mac_address=item.onu_mac_address,
            device_serial=item.onu_serial_number,
            optical_box=item.optical_box_name,
            optical_box_id=matched_box.id if matched_box else None,
            optical_box_port=item.box_port_number,
            latitude=Decimal(str(item.latitude)) if item.latitude is not None else matched_router.latitude,
            longitude=Decimal(str(item.longitude)) if item.longitude is not None else matched_router.longitude,
            is_custom_coordinates=has_coords,
            last_reachability_status="ONLINE",
            status=status_enum,
        )
        db.add(sub)
        created_ids.append(sub.id)

    await db.flush()
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=uuid.UUID(str(claims["sub"])) if claims.get("sub") else None,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "admin"),
        actor_role=str(claims.get("rol") or SystemRoleEnum.TENANT_ADMIN.value),
        actor_ip=get_client_ip(request),
        event_category="SUBSCRIBERS",
        event_action="SUBSCRIBERS_CSV_BULK_IMPORTED",
        after_state={"imported_count": len(created_ids)},
        status_code=201,
    )
    await db.commit()

    return SubscriberCsvCommitResponse(
        imported_count=len(created_ids),
        created_ids=created_ids,
        message=f"Se importaron {len(created_ids)} clientes exitosamente.",
    )


@subscribers_router.get(
    "/{device_id}/live-candidates",
    response_model=SubscriberLiveCandidatesResponse,
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING", allow_read_only=True))],
)
async def get_subscriber_live_pairing_candidates(
    device_id: uuid.UUID,
    bng_router_id: Optional[uuid.UUID] = Query(default=None),
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.NOC_MONITOR,
            SystemRoleEnum.FIELD_TECH,
        )
    ),
) -> SubscriberLiveCandidatesResponse:
    """Consulta en vivo los Leases DHCP activos, Sesiones/Secretos PPPoE y direcciones IPAM.
    Soporta arquitecturas desacopladas donde la Caja NAP cuelga de un nodo L2 Bridge (ej. r3)
    mientras el servidor DHCP / BRAS PPPoE vive en un router cabecera BNG (ej. r111).
    """
    tenant_id = get_tenant_id(claims)
    stmt_dev = select(SubscriberDevice).where(
        SubscriberDevice.id == device_id,
        SubscriberDevice.tenant_id == tenant_id,
    )
    dev = (await db.execute(stmt_dev)).scalar_one_or_none()
    if not dev:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dispositivo de abonado no encontrado")

    # Identificar el nodo físico de acceso (de la Caja NAP si existe, o dev.router_id)
    access_router_id = dev.router_id
    if dev.optical_box_id:
        stmt_box = select(OpticalBox).where(OpticalBox.id == dev.optical_box_id, OpticalBox.tenant_id == tenant_id)
        box_obj = (await db.execute(stmt_box)).scalar_one_or_none()
        if box_obj:
            access_router_id = box_obj.router_id

    stmt_access = select(Router).where(Router.id == access_router_id, Router.tenant_id == tenant_id)
    access_router = (await db.execute(stmt_access)).scalar_one_or_none()

    target_router_id = bng_router_id or dev.router_id
    stmt_r = (
        select(Router)
        .options(selectinload(Router.vault))
        .where(Router.id == target_router_id, Router.tenant_id == tenant_id)
    )
    r = (await db.execute(stmt_r)).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router asignador no encontrado")

    dhcp_candidates, pppoe_candidates = await _collect_router_live_candidates(r, tenant_id)
    matched_ip = _find_mac_match_in_candidates(dev.onu_mac_address, dhcp_candidates, pppoe_candidates)
    auto_switched_bng = False

    # Si no se forzó bng_router_id y el router actual (ej. r3 en modo Bridge L2) no tiene leases/PPPoE
    # o no tiene la MAC del abonado, buscar automáticamente en los demás routers del tenant (ej. r111)
    if bng_router_id is None and (not matched_ip and len(dhcp_candidates) == 0 and len(pppoe_candidates) == 0):
        stmt_others = (
            select(Router)
            .options(selectinload(Router.vault))
            .where(Router.tenant_id == tenant_id, Router.id != r.id)
            .order_by(Router.created_at.asc())
        )
        other_routers = list((await db.execute(stmt_others)).scalars().all())
        fallback_bng: Optional[
            tuple[Router, list[SubscriberLiveCandidateDhcpLease], list[SubscriberLiveCandidatePppoe]]
        ] = None

        for candidate_r in other_routers:
            cand_dhcp, cand_pppoe = await _collect_router_live_candidates(candidate_r, tenant_id)
            cand_match = _find_mac_match_in_candidates(dev.onu_mac_address, cand_dhcp, cand_pppoe)
            if cand_match:
                r = candidate_r
                dhcp_candidates = cand_dhcp
                pppoe_candidates = cand_pppoe
                matched_ip = cand_match
                auto_switched_bng = True
                break
            if fallback_bng is None and (len(cand_dhcp) > 0 or len(cand_pppoe) > 0):
                fallback_bng = (candidate_r, cand_dhcp, cand_pppoe)

        if not auto_switched_bng and fallback_bng is not None:
            r, dhcp_candidates, pppoe_candidates = fallback_bng
            matched_ip = _find_mac_match_in_candidates(dev.onu_mac_address, dhcp_candidates, pppoe_candidates)
            auto_switched_bng = True

    stmt_ips = (
        select(IPAMAddress).where(IPAMAddress.tenant_id == tenant_id).order_by(IPAMAddress.created_at.desc()).limit(100)
    )
    ipam_rows = list((await db.execute(stmt_ips)).scalars().all())

    return SubscriberLiveCandidatesResponse(
        device_id=dev.id,
        router_id=r.id,
        router_name=r.display_name,
        access_router_id=access_router.id if access_router else r.id,
        access_router_name=access_router.display_name if access_router else r.display_name,
        auto_switched_bng=auto_switched_bng,
        matched_mac_address=_normalize_mac_address(dev.onu_mac_address),
        matched_ipv4=matched_ip,
        dhcp_leases=dhcp_candidates,
        pppoe_sessions=pppoe_candidates,
        ipam_addresses=[IPAMAddressResponse.model_validate(ip) for ip in ipam_rows],
    )


@subscribers_router.get(
    "/{device_id}",
    response_model=SubscriberDeviceResponse,
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING", allow_read_only=True))],
)
async def get_subscriber_device(
    device_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.NOC_MONITOR,
            SystemRoleEnum.FIELD_TECH,
        )
    ),
) -> SubscriberDevice:
    tenant_id = get_tenant_id(claims)
    stmt = (
        select(SubscriberDevice)
        .options(selectinload(SubscriberDevice.ipv4_address))
        .where(SubscriberDevice.id == device_id, SubscriberDevice.tenant_id == tenant_id)
    )
    device = (await db.execute(stmt)).scalar_one_or_none()
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dispositivo de abonado no encontrado")
    return device


async def _validate_subscriber_device_update_fks(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    device: SubscriberDevice,
    update_dict: dict[str, Any],
    bng_router_id: Optional[uuid.UUID],
) -> None:
    if bng_router_id is not None:
        await ensure_tenant_fk_exists(db, Router, bng_router_id, tenant_id, "Router no encontrado en el tenant")
        device.router_id = bng_router_id
    if update_dict.get("bandwidth_profile_id") is not None:
        await ensure_tenant_fk_exists(
            db,
            BandwidthProfile,
            update_dict["bandwidth_profile_id"],
            tenant_id,
            "Perfil de ancho de banda no encontrado en el tenant",
        )
    if update_dict.get("ipv4_address_id") is not None:
        await ensure_tenant_fk_exists(
            db,
            IPAMAddress,
            update_dict["ipv4_address_id"],
            tenant_id,
            "Dirección IPv4 no encontrada en el tenant",
        )
    if update_dict.get("optical_box_id") is not None:
        await ensure_tenant_fk_exists(
            db,
            OpticalBox,
            update_dict["optical_box_id"],
            tenant_id,
            "Caja NAP seleccionada no encontrada",
        )


@subscribers_router.patch(
    "/{device_id}",
    response_model=SubscriberDeviceResponse,
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING"))],
)
async def update_subscriber_device(
    device_id: uuid.UUID,
    payload: SubscriberDeviceUpdate,
    request: Request = None,  # type: ignore[assignment]
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.NOC_MONITOR,
            SystemRoleEnum.FIELD_TECH,
        )
    ),
) -> SubscriberDevice:
    tenant_id = get_tenant_id(claims)
    stmt = (
        select(SubscriberDevice)
        .options(selectinload(SubscriberDevice.ipv4_address))
        .where(SubscriberDevice.id == device_id, SubscriberDevice.tenant_id == tenant_id)
    )
    device = (await db.execute(stmt)).scalar_one_or_none()
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dispositivo de abonado no encontrado")

    update_dict = payload.model_dump(exclude_unset=True)
    provision_on_router = bool(update_dict.pop("provision_on_router", True))
    pppoe_password = update_dict.pop("pppoe_password", None)
    raw_bng_router_id = update_dict.pop("bng_router_id", None)
    raw_router_id = update_dict.pop("router_id", None)
    if raw_bng_router_id is not None and raw_router_id is not None and raw_bng_router_id != raw_router_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="No se pueden especificar valores distintos para 'router_id' y 'bng_router_id'",
        )
    bng_router_id = raw_bng_router_id or raw_router_id

    await _validate_subscriber_device_update_fks(db, tenant_id, device, update_dict, bng_router_id)

    if "onu_mac_address" in update_dict and update_dict["onu_mac_address"]:
        update_dict["onu_mac_address"] = _normalize_mac_address(update_dict["onu_mac_address"])

    if "onu_serial_number" in update_dict and "device_serial" not in update_dict:
        update_dict["device_serial"] = update_dict.pop("onu_serial_number")
    if "pppoe_username" in update_dict and "endpoint_identifier" not in update_dict and update_dict["pppoe_username"]:
        update_dict["endpoint_identifier"] = update_dict.pop("pppoe_username")

    raw_assigned_ipv4 = update_dict.pop("assigned_ipv4", None)
    clean_paired_ip: Optional[str] = None
    if raw_assigned_ipv4:
        clean_paired_ip = raw_assigned_ipv4.strip().split("/")[0].strip()
        resolved_ip_id = await _resolve_or_create_subscriber_ipv4(
            db=db,
            tenant_id=tenant_id,
            router_id=device.router_id,
            raw_ipv4=raw_assigned_ipv4,
            mac_address=update_dict.get("onu_mac_address") or device.onu_mac_address,
            description=f"Abonado FTTH {update_dict.get('endpoint_identifier') or device.endpoint_identifier}",
        )
        if resolved_ip_id:
            device.ipv4_address_id = resolved_ip_id
        if clean_paired_ip:
            device.assigned_ipv4 = clean_paired_ip

    reset_coords = update_dict.pop("reset_to_router_coordinates", False)
    if reset_coords:
        stmt_r = select(Router).where(Router.id == device.router_id, Router.tenant_id == tenant_id)
        r_obj = (await db.execute(stmt_r)).scalar_one_or_none()
        if r_obj:
            device.latitude = r_obj.latitude
            device.longitude = r_obj.longitude
            device.optical_box = r_obj.physical_location or r_obj.display_name
            device.is_custom_coordinates = False
    elif "latitude" in update_dict or "longitude" in update_dict:
        device.is_custom_coordinates = True

    for field, val in update_dict.items():
        if hasattr(device, field):
            setattr(device, field, val)

    if provision_on_router and (raw_assigned_ipv4 or update_dict.get("onu_mac_address") or pppoe_password):
        stmt_target_r = (
            select(Router)
            .options(selectinload(Router.vault))
            .where(Router.id == device.router_id, Router.tenant_id == tenant_id)
        )
        target_r = (await db.execute(stmt_target_r)).scalar_one_or_none()
        if target_r:
            eff_service_type = update_dict.get("service_type") or device.service_type
            eff_ep_id = str(update_dict.get("endpoint_identifier") or device.endpoint_identifier)
            eff_mac = update_dict.get("onu_mac_address") or device.onu_mac_address
            await _provision_subscriber_on_mikrotik(
                r=target_r,
                tenant_id=tenant_id,
                service_type=eff_service_type,
                endpoint_identifier=eff_ep_id,
                assigned_ipv4=raw_assigned_ipv4 or device.assigned_ipv4,
                onu_mac_address=eff_mac,
                pppoe_password=pppoe_password,
            )

    await commit_or_handle_integrity(
        db,
        conflict_detail="Conflicto de unicidad al actualizar el dispositivo de abonado",
        fk_detail="Referencia de router, perfil QoS, IPv4 o caja NAP inválida",
    )
    await DiagnosticGovernor.invalidate_cached_ping(tenant_id, device.id)

    stmt_reload = (
        select(SubscriberDevice)
        .options(selectinload(SubscriberDevice.ipv4_address))
        .where(SubscriberDevice.id == device.id)
        .execution_options(populate_existing=True)
    )
    device = (await db.execute(stmt_reload)).scalar_one()
    if clean_paired_ip and not device.assigned_ipv4:
        device.assigned_ipv4 = clean_paired_ip

    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=uuid.UUID(str(claims["sub"])),
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "system"),
        actor_role=claims.get("rol"),
        actor_ip=get_client_ip(request),
        event_category="NETWORK",
        event_action="UPDATE_SUBSCRIBER_DEVICE",
        router_id=device.router_id,
        after_state={
            "endpoint_identifier": device.endpoint_identifier,
            "service_type": (
                (device.service_type.value if hasattr(device.service_type, "value") else str(device.service_type))
                if device.service_type
                else None
            ),
            "assigned_ipv4": device.assigned_ipv4,
            "updated_fields": list(update_dict.keys()),
        },
    )
    await db.commit()
    return device


async def _discover_and_pair_live_ip_from_router(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    r: Router,
    dev: SubscriberDevice,
) -> Optional[str]:
    """Intenta descubrir en vivo la IPv4 del abonado en /ppp/active o /ip/dhcp-server/lease
    cuando aún no ha sido emparejado manualmente en IPAM. Si encuentra coincidencia por
    endpoint_identifier, MAC o serial de ONU, persiste el emparejamiento automáticamente.
    """
    discovered_ip: Optional[str] = None
    discovered_mac: Optional[str] = dev.onu_mac_address
    ep_lower = (dev.endpoint_identifier or "").strip().lower()
    mac_upper = (dev.onu_mac_address or "").strip().upper()
    serial_lower = (dev.device_serial or "").strip().lower()

    client = _get_router_client(r, tenant_id)
    try:
        async with client:
            # 1. Buscar en sesiones PPPoE activas (/ppp/active)
            ppp_active = await client.get("/ppp/active")
            if isinstance(ppp_active, list):
                for item in ppp_active:
                    if not isinstance(item, dict):
                        continue
                    name = str(item.get("name") or "").strip().lower()
                    caller = str(item.get("caller-id") or "").strip().upper()
                    addr = str(item.get("address") or "").strip()
                    if addr and ((ep_lower and name == ep_lower) or (mac_upper and caller == mac_upper)):
                        discovered_ip = addr
                        if caller and not discovered_mac:
                            discovered_mac = caller
                        break

            # 2. Si no apareció en PPPoE activo, buscar en Leases DHCP (/ip/dhcp-server/lease)
            if not discovered_ip:
                leases = await client.get("/ip/dhcp-server/lease")
                if isinstance(leases, list):
                    for item in leases:
                        if not isinstance(item, dict):
                            continue
                        addr = str(item.get("address") or item.get("active-address") or "").strip()
                        mac = str(item.get("mac-address") or item.get("active-mac-address") or "").strip().upper()
                        host = str(item.get("host-name") or "").strip().lower()
                        comment = str(item.get("comment") or "").strip().lower()
                        if not addr:
                            continue
                        if (
                            (mac_upper and mac == mac_upper)
                            or (ep_lower and (ep_lower in host or ep_lower in comment))
                            or (serial_lower and (serial_lower in host or serial_lower in comment))
                        ):
                            discovered_ip = addr
                            if mac and not discovered_mac:
                                discovered_mac = mac
                            break
    except Exception as e:
        logger.warning(f"Auto-descubrimiento en vivo para abonado {dev.endpoint_identifier} falló: {e}")

    effective_router_id = r.id
    if not discovered_ip and mac_upper:
        stmt_bngs = (
            select(Router)
            .options(selectinload(Router.vault))
            .where(Router.tenant_id == tenant_id, Router.id != r.id)
            .order_by(Router.created_at.asc())
        )
        for cand_r in list((await db.execute(stmt_bngs)).scalars().all()):
            cand_dhcp, cand_pppoe = await _collect_router_live_candidates(cand_r, tenant_id)
            cand_ip = _find_mac_match_in_candidates(mac_upper, cand_dhcp, cand_pppoe)
            if cand_ip:
                discovered_ip = cand_ip
                effective_router_id = cand_r.id
                dev.router_id = cand_r.id
                break

    if discovered_ip:
        ip_id = await _resolve_or_create_subscriber_ipv4(
            db=db,
            tenant_id=tenant_id,
            router_id=effective_router_id,
            raw_ipv4=discovered_ip,
            mac_address=discovered_mac,
            description=f"Auto-emparejado en vivo ({dev.endpoint_identifier})",
        )
        if ip_id:
            dev.ipv4_address_id = ip_id
            if discovered_mac and not dev.onu_mac_address:
                dev.onu_mac_address = discovered_mac
            await db.commit()
    return discovered_ip


_DIAGNOSTIC_ALLOWED_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L3,
    SystemRoleEnum.SUPPORT_L2,
    SystemRoleEnum.SUPPORT_L1,
    SystemRoleEnum.FIELD_TECH,
)


def _extract_ping_stats(res: Any, expected_count: int = 2) -> tuple[bool, Optional[Decimal], Decimal]:
    if not isinstance(res, list) or not res:
        return False, None, Decimal("100.00")
    received = 0
    total_ms = Decimal("0.0")
    count_reply = 0
    for item in res:
        if not isinstance(item, dict):
            continue
        raw_status = item.get("status")
        norm_status = str(raw_status).strip().lower() if raw_status is not None else ""
        if norm_status not in ("", "echo reply", "ok"):
            continue
        raw_loss = item.get("packet-loss")
        if raw_loss is not None and str(raw_loss).strip().rstrip("%") == "100":
            continue
        if item.get("time"):
            received += 1
            t_str = str(item.get("time", "")).replace("ms", "").replace("s", "").strip()
            try:
                total_ms += Decimal(t_str)
                count_reply += 1
            except Exception:
                pass
    if count_reply <= 0:
        return False, None, Decimal("100.00")
    avg_lat = (total_ms / count_reply).quantize(Decimal("0.01"))
    loss = Decimal("0.00") if received >= expected_count else Decimal("50.00")
    return True, avg_lat, loss


async def _probe_extended_diagnostics(
    client: MikrotikRestClient,
    target_ip: str,
    router_url: str,
    ping_ok: bool,
    latency_ms: Optional[Decimal],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    gateway_host = extract_host_from_target(router_url)
    gateway_result = {
        "status": "PASS" if ping_ok else "FAIL",
        "latency_ms": latency_ms,
        "target": gateway_host,
    }
    try:
        inet_raw = await client.post("/ping", json_data={"address": "1.1.1.1", "count": 2})
        inet_ok, inet_lat, _ = _extract_ping_stats(inet_raw, expected_count=2)
        internet_result: dict[str, Any] = {
            "status": "PASS" if inet_ok else "FAIL",
            "latency_ms": inet_lat,
            "target": "1.1.1.1",
        }
    except Exception:
        internet_result = {"status": "ERROR", "latency_ms": None, "target": "1.1.1.1"}

    try:
        dns_cfg = await client.get("/ip/dns")
        servers = dns_cfg.get("servers") if isinstance(dns_cfg, dict) else None
        dns_result: dict[str, Any] = {
            "status": "PASS" if servers else "DEGRADED",
            "domain": "system-dns",
            "resolved_ip": str(servers) if servers else None,
        }
    except Exception:
        dns_result = {"status": "ERROR", "domain": "system-dns", "resolved_ip": None}

    try:
        mtu_raw = await client.post(
            "/ping",
            json_data={"address": target_ip, "size": 1500, "do-not-fragment": True, "count": 1},
        )
        mtu_ok, _, _ = _extract_ping_stats(mtu_raw, expected_count=1)
        mtu_result: dict[str, Any] = {
            "status": "PASS" if mtu_ok else "FAIL",
            "size_bytes": 1500,
            "detail": "MTU 1500 DF pass sin fragmentación" if mtu_ok else "Paquete DF 1500 sin respuesta",
        }
    except Exception:
        mtu_result = {
            "status": "ERROR",
            "size_bytes": 1500,
            "detail": "Error ejecutando prueba DF MTU 1500",
        }
    return gateway_result, internet_result, dns_result, mtu_result


@subscribers_router.post(
    "/{device_id}/ping",
    response_model=SubscriberDevicePingResponse,
    dependencies=[
        Depends(require_roles(*_DIAGNOSTIC_ALLOWED_ROLES)),
        Depends(require_action("LIVE_DIAGNOSTICS")),
    ],
)
async def ping_subscriber_device_live(
    device_id: uuid.UUID,
    force: bool = Query(False, description="Forzar nueva prueba e invalidar caché previa (orden de NOC)"),
    extended: bool = Query(
        False, description="Ejecutar diagnóstico integral 360 (Gateway, Internet 1.1.1.1, DNS, MTU)"
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> Any:
    """Envía un paquete ICMP Ping en tiempo real desde el router MikroTik asignador hacia la IP del dispositivo.
    Protegido por DiagnosticGovernor contra saturación de CPU, thundering herd y sockets de red.
    """
    tenant_id = get_tenant_id(claims)
    raw_sub = claims.get("sub", claims.get("user_id"))
    try:
        user_id = uuid.UUID(str(raw_sub)) if raw_sub else uuid.uuid4()
    except Exception:
        user_id = uuid.uuid4()

    # 1. Validar pertenencia del dispositivo al tenant y permisos granulares sobre su router
    stmt = (
        select(SubscriberDevice)
        .options(selectinload(SubscriberDevice.ipv4_address))
        .where(
            SubscriberDevice.id == device_id,
            SubscriberDevice.tenant_id == tenant_id,
        )
    )
    dev = (await db.execute(stmt)).scalar_one_or_none()
    if not dev:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dispositivo de red no encontrado")

    if getattr(dev, "router_id", None):
        await _check_router_permission(
            db,
            tenant_id,
            user_id,
            dev.router_id,
            claims,
            require_write=False,
            required_perm_flag="can_execute_diagnostics",
        )

    # 2. Rate Limit por usuario/técnico (máximo 60 diagnósticos/min)
    await DiagnosticGovernor.check_user_rate_limit(tenant_id, user_id)

    # Si se solicita forzar la prueba (orden de NOC), invalidar caché previa
    if force:
        await DiagnosticGovernor.invalidate_cached_ping(tenant_id, device_id)

    # 3. Comprobar Caché Táctico Anti-Saturación en KeyDB (15s) si no se fuerza
    if not force:
        cached = await DiagnosticGovernor.get_cached_ping(tenant_id, device_id)
        if cached:
            cached_lat = Decimal(str(cached["ping_latency_ms"])) if cached.get("ping_latency_ms") is not None else None
            cached_loss = Decimal(str(cached["packet_loss_pct"])) if cached.get("packet_loss_pct") is not None else None
            return SubscriberDevicePingResponse(
                device_id=uuid.UUID(str(cached["device_id"])),
                assigned_ipv4=cached.get("assigned_ipv4"),
                last_reachability_status=cached.get("last_reachability_status", "ONLINE"),
                ping_latency_ms=cached_lat,
                packet_loss_pct=cached_loss,
                message=f"{cached.get('message', 'Ping verificado')} (Caché reciente)",
                is_cached=True,
                cache_ttl_remaining=int(cached.get("cache_ttl_remaining", 15)),
                gateway_ping=cached.get("gateway_ping"),
                internet_ping=cached.get("internet_ping"),
                dns_check=cached.get("dns_check"),
                mtu_test=cached.get("mtu_test"),
            )

    stmt_r = (
        select(Router)
        .options(selectinload(Router.vault))
        .where(Router.id == dev.router_id, Router.tenant_id == tenant_id)
    )
    r = (await db.execute(stmt_r)).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router asignador no encontrado")

    target_ip = dev.assigned_ipv4
    if not target_ip and dev.endpoint_identifier and "(" in dev.endpoint_identifier:
        parts = dev.endpoint_identifier.split("(")
        if len(parts) > 1:
            target_ip = parts[1].replace(")", "").strip()

    if not target_ip:
        target_ip = await _discover_and_pair_live_ip_from_router(db, tenant_id, r, dev)

    if not target_ip:
        service_type_label = (
            (dev.service_type.value if hasattr(dev.service_type, "value") else str(dev.service_type))
            if dev.service_type
            else "FTTH"
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"El abonado '{dev.endpoint_identifier}' ({service_type_label}) aún no tiene dirección IPv4, "
                "Lease DHCP ni sesión PPPoE emparejada. Vincúlelo desde IPAM -> 🔗 Emparejar Red."
            ),
        )

    tech_name = str(claims.get("full_name") or "").strip() or resolve_claim_actor(
        claims, str(claims.get("sub", "Técnico"))
    )

    # 3. Análisis de Causa Raíz (RCA estilo Zabbix): Si el router padre está caído, suprime ping
    rc = await DiagnosticGovernor.check_root_cause_router_health(tenant_id, r.id, r.display_name)
    if rc:
        dev.last_reachability_status = "OFFLINE"
        await db.commit()
        current_lock = await DiagnosticGovernor.get_device_operational_lock(tenant_id, dev.id, str(user_id))
        return SubscriberDevicePingResponse(
            device_id=dev.id,
            assigned_ipv4=target_ip,
            last_reachability_status="OFFLINE",
            ping_latency_ms=None,
            packet_loss_pct=Decimal("100.00"),
            message=rc["message"],
            is_cached=False,
            cache_ttl_remaining=0,
            status="ROOT_CAUSE_SUPPRESSED",
            root_cause_device_name=rc.get("root_cause_device_name"),
            operational_lock=current_lock,
        )

    ping_ok = False
    ping_failed = False
    latency_ms: Optional[Decimal] = None
    loss_pct = Decimal("100.00")
    gateway_result: Optional[dict[str, Any]] = None
    internet_result: Optional[dict[str, Any]] = None
    dns_result: Optional[dict[str, Any]] = None
    mtu_result: Optional[dict[str, Any]] = None

    # 4. Adquirir slot de concurrencia y Circuit Breaker por router
    async with DiagnosticGovernor.acquire_router_slot(tenant_id, r.id):
        client = _get_router_client(r, tenant_id)
        try:
            async with client:
                res = await client.post("/ping", json_data={"address": target_ip, "count": 2})
                ping_ok, latency_ms, loss_pct = _extract_ping_stats(res, expected_count=2)
                if extended:
                    gateway_result, internet_result, dns_result, mtu_result = await _probe_extended_diagnostics(
                        client, target_ip, str(r.api_base_url), ping_ok, latency_ms
                    )
            await DiagnosticGovernor.record_router_success(tenant_id, r.id)
        except Exception as e:
            logger.warning(f"Error o timeout en ping hacia {target_ip} en router {r.display_name}: {e}")
            await DiagnosticGovernor.record_router_failure(tenant_id, r.id)
            ping_ok = False
            ping_failed = True
            latency_ms = None
            loss_pct = Decimal("100.00")

    new_status = "ERROR" if ping_failed else ("ONLINE" if ping_ok else "OFFLINE")
    dev.last_reachability_status = "OFFLINE" if ping_failed else new_status
    if new_status == "ONLINE":
        dev.last_seen_at = datetime.now(UTC)
    await db.commit()

    # 5. Adquirir cerradura táctica de atención para evitar colisión de cuadrillas (TTL 10m)
    active_lock = await DiagnosticGovernor.acquire_device_operational_lock(
        tenant_id=tenant_id,
        device_id=dev.id,
        technician_id=str(user_id),
        technician_name=tech_name,
        action="DIAGNOSTICO_ACTIVO",
    )

    if extended and ping_failed:
        gw_host = extract_host_from_target(r.api_base_url)
        gateway_result = {"status": "ERROR", "latency_ms": None, "target": gw_host}
        internet_result = {"status": "ERROR", "latency_ms": None, "target": "1.1.1.1"}
        dns_result = {"status": "ERROR", "domain": "system-dns", "resolved_ip": None}
        mtu_result = {"status": "ERROR", "size_bytes": 1500, "detail": "Router inaccesible para prueba DF MTU"}

    msg = (
        f"Ping exitoso: {latency_ms}ms (pérdida: {loss_pct}%)"
        if ping_ok
        else (
            "Error consultando router MikroTik durante diagnóstico ICMP"
            if ping_failed
            else "Dispositivo inaccesible (100% pérdida)"
        )
    )
    resp = SubscriberDevicePingResponse(
        device_id=dev.id,
        assigned_ipv4=target_ip,
        last_reachability_status=new_status,
        ping_latency_ms=latency_ms,
        packet_loss_pct=loss_pct,
        message=msg,
        is_cached=False,
        cache_ttl_remaining=15,
        status="ERROR" if ping_failed else "COMPLETED",
        operational_lock=active_lock,
        gateway_ping=gateway_result,
        internet_ping=internet_result,
        dns_check=dns_result,
        mtu_test=mtu_result,
    )
    # 6. Guardar en KeyDB para evitar consultas redundantes en los próximos 15 segundos
    await DiagnosticGovernor.set_cached_ping(
        tenant_id=tenant_id,
        device_id=dev.id,
        data={
            "device_id": dev.id,
            "assigned_ipv4": target_ip,
            "last_reachability_status": new_status,
            "ping_latency_ms": latency_ms,
            "packet_loss_pct": loss_pct,
            "message": msg,
            "gateway_ping": gateway_result,
            "internet_ping": internet_result,
            "dns_check": dns_result,
            "mtu_test": mtu_result,
        },
        ttl_seconds=15,
    )
    return resp


@subscribers_router.get(
    "/{device_id}/operational-status",
    response_model=OperationalStatusResponse,
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING", allow_read_only=True))],
)
async def get_device_operational_status(
    device_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> OperationalStatusResponse:
    """Consulta el estado operativo de atención (si otro técnico está trabajando) y la salud de la cabecera."""
    tenant_id = get_tenant_id(claims)
    raw_sub = claims.get("sub", claims.get("user_id"))
    user_id_str = str(raw_sub) if raw_sub else ""

    stmt = select(SubscriberDevice).where(
        SubscriberDevice.id == device_id,
        SubscriberDevice.tenant_id == tenant_id,
    )
    dev = (await db.execute(stmt)).scalar_one_or_none()
    if not dev:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dispositivo no encontrado")

    lock_info = await DiagnosticGovernor.get_device_operational_lock(tenant_id, dev.id, user_id_str)
    root_cause = None
    if dev.router_id:
        stmt_r = select(Router).where(Router.id == dev.router_id, Router.tenant_id == tenant_id)
        r = (await db.execute(stmt_r)).scalar_one_or_none()
        if r:
            root_cause = await DiagnosticGovernor.check_root_cause_router_health(tenant_id, r.id, r.display_name)

    return OperationalStatusResponse(
        device_id=dev.id,
        is_locked=lock_info.get("is_locked", False),
        is_locked_by_other=lock_info.get("is_locked_by_other", False),
        technician_id=lock_info.get("technician_id"),
        technician_name=lock_info.get("technician_name"),
        action=lock_info.get("action"),
        locked_at=lock_info.get("locked_at"),
        minutes_ago=lock_info.get("minutes_ago", 0),
        message=lock_info.get("message"),
        root_cause=root_cause,
    )


@subscribers_router.delete(
    "/{device_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING"))],
)
async def delete_subscriber_device(
    device_id: uuid.UUID,
    request: Request = None,  # type: ignore[assignment]
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(require_roles(SystemRoleEnum.SUPERADMIN_GLOBAL, SystemRoleEnum.TENANT_ADMIN)),
) -> None:
    tenant_id = get_tenant_id(claims)
    stmt = select(SubscriberDevice).where(SubscriberDevice.id == device_id, SubscriberDevice.tenant_id == tenant_id)
    device = (await db.execute(stmt)).scalar_one_or_none()
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dispositivo de abonado no encontrado")

    before_snap = {"device_id": str(device.id), "endpoint_identifier": device.endpoint_identifier}
    await db.delete(device)
    await flush_or_handle_integrity(
        db,
        conflict_detail="No se puede eliminar el dispositivo de abonado porque tiene dependencias activas",
        fk_detail="No se puede eliminar el dispositivo de abonado porque tiene dependencias activas",
    )
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=uuid.UUID(str(claims["sub"])) if claims.get("sub") else None,
        actor_username=str(claims.get("preferred_username") or claims.get("username") or "api"),
        actor_role=claims.get("rol"),
        actor_ip=get_client_ip(request) if request is not None else "127.0.0.1",
        event_category="SUBSCRIBERS",
        event_action="SUBSCRIBER_DEVICE_DELETED",
        before_state=before_snap,
        status_code=204,
    )
    await commit_or_handle_integrity(
        db,
        conflict_detail="No se puede eliminar el dispositivo de abonado porque tiene dependencias activas",
        fk_detail="No se puede eliminar el dispositivo de abonado porque tiene dependencias activas",
    )


def _escape_ros_script_str(val: str) -> str:
    """Escapa caracteres especiales de cadenas RouterOS CLI (\\, \", $, control/newline)."""
    cleaned = "".join(ch for ch in val if ord(ch) >= 0x20 and ord(ch) != 0x7F)
    return cleaned.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")


@subscribers_router.get(
    "/{device_id}/mikrotik-queue-script",
    dependencies=[Depends(require_action("SUBSCRIBERS_QOS_PROVISIONING", allow_read_only=True))],
)
async def generate_subscriber_mikrotik_queue_script(
    device_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.NOC_MONITOR,
        )
    ),
) -> dict[str, Any]:
    """Genera el script de provisión o actualización de colas MikroTik para el abonado."""
    tenant_id = get_tenant_id(claims)
    stmt = select(SubscriberDevice).where(SubscriberDevice.id == device_id, SubscriberDevice.tenant_id == tenant_id)
    device = (await db.execute(stmt)).scalar_one_or_none()
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dispositivo de abonado no encontrado")

    safe_endpoint = _escape_ros_script_str(str(device.endpoint_identifier or ""))
    if not device.bandwidth_profile_id:
        return {
            "device_id": str(device.id),
            "endpoint_identifier": device.endpoint_identifier,
            "has_profile": False,
            "message": "El abonado no tiene un perfil de ancho de banda asociado",
            "command": f"# Sin perfil QoS asociado para endpoint {safe_endpoint}",
        }

    stmt_p = select(BandwidthProfile).where(
        BandwidthProfile.id == device.bandwidth_profile_id,
        BandwidthProfile.tenant_id == tenant_id,
    )
    profile = (await db.execute(stmt_p)).scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Perfil de ancho de banda asociado no existe")

    safe_queue_type = _escape_ros_script_str(str(profile.queue_type or "pcq-download-default"))
    cmd = (
        f'/queue/simple/add name="SUB_{safe_endpoint}" target="{safe_endpoint}" '
        f'max-limit="{int(profile.rate_up_kbps)}k/{int(profile.rate_down_kbps)}k" '
        f'burst-limit="{int(profile.burst_up_kbps)}k/{int(profile.burst_down_kbps)}k" '
        f'burst-threshold="{int(profile.burst_threshold_up_kbps)}k/{int(profile.burst_threshold_down_kbps)}k" '
        f'burst-time="{int(profile.burst_time_seconds)}s/{int(profile.burst_time_seconds)}s" '
        f'priority="{int(profile.priority)}/{int(profile.priority)}" '
        f'queue="{safe_queue_type}/{safe_queue_type}" comment="RoSGrid Automated QoS"'
    )

    return {
        "device_id": str(device.id),
        "endpoint_identifier": device.endpoint_identifier,
        "has_profile": True,
        "bandwidth_profile": profile.name,
        "rate_down_kbps": profile.rate_down_kbps,
        "rate_up_kbps": profile.rate_up_kbps,
        "command": cmd,
    }
