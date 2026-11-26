# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints de Operaciones de Campo (Field Tech Toolkit) y Detección de Cortes de Fibra."""

import json
import logging
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.api.deps import (
    commit_or_handle_integrity,
    ensure_tenant_fk_exists,
    flush_or_handle_integrity,
    get_client_ip,
    get_current_user_claims,
    require_action,
    require_feature,
    require_roles,
    resolve_claim_actor,
)
from src.api.v1.webfig_common import _check_router_permission, _create_client_from_vault
from src.core.audit import write_audit_log
from src.db.session import get_tenant_db_session
from src.mikrotik.normalizers import extract_ping_rtts_and_loss, parse_routeros_duration
from src.models.core import SystemRoleEnum, Tenant, User
from src.models.inventory import Router
from src.models.ipam import (
    CustomerService,
    CustomerServiceStatusEnum,
    FiberCutIncident,
    FiberCutStatusEnum,
    FieldInstallationOrder,
    FieldOrderStatusEnum,
)
from src.redis_layer.client import get_redis_client
from src.schemas.field_ops import (
    FiberCutIncidentResponse,
    FieldCertifyOrderRequest,
    FieldOrderCreate,
    FieldOrderResponse,
    FieldVerifySubscriberRequest,
    FieldVerifySubscriberResponse,
)
from src.services.network_events import publish_network_service_event

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/field-ops",
    tags=["Field Operations & Fiber Cut Detection"],
    dependencies=[Depends(require_feature("isp_module_enabled"))],
)

_FIELD_OPS_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L3,
    SystemRoleEnum.SUPPORT_L2,
    SystemRoleEnum.FIELD_TECH,
)


def get_tenant_id(claims: dict[str, Any]) -> uuid.UUID:
    tid = claims.get("tid") or claims.get("tenant_id")
    if not tid:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Tenant ID no encontrado en sesión")
    return uuid.UUID(str(tid))


# ============================================================================
# 1. ÓRDENES DE INSTALACIÓN DE CAMPO
# ============================================================================
@router.get(
    "/orders",
    response_model=list[FieldOrderResponse],
    dependencies=[Depends(require_action("FIELD_OPS_OPTICAL_NAP_MGMT", allow_read_only=True))],
)
async def list_field_orders(
    status_filter: Optional[FieldOrderStatusEnum] = Query(None),
    my_orders_only: bool = Query(False),
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> Any:
    """Lista las órdenes de instalación de campo (con filtro opcional para el técnico autenticado)."""
    tenant_id = get_tenant_id(claims)
    stmt = select(FieldInstallationOrder).where(FieldInstallationOrder.tenant_id == tenant_id)

    user_role = claims.get("rol") or claims.get("role")
    if my_orders_only or user_role == SystemRoleEnum.FIELD_TECH.value:
        user_id = uuid.UUID(claims["sub"])
        stmt = stmt.where(FieldInstallationOrder.assigned_tech_id == user_id)

    if status_filter:
        stmt = stmt.where(FieldInstallationOrder.status == status_filter)

    stmt = stmt.order_by(FieldInstallationOrder.created_at.desc())
    res = await db.execute(stmt)
    return res.scalars().all()


@router.post(
    "/orders",
    response_model=FieldOrderResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("FIELD_OPS_OPTICAL_NAP_MGMT"))],
)
async def create_field_order(
    payload: FieldOrderCreate,
    request: Request = None,  # type: ignore[assignment]
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L2,
        )
    ),
) -> Any:
    """Crea y asigna una nueva orden de instalación para un técnico de campo."""
    tenant_id = get_tenant_id(claims)

    # Validar existencia del servicio
    stmt_svc = select(CustomerService).where(
        CustomerService.id == payload.customer_service_id,
        CustomerService.tenant_id == tenant_id,
    )
    svc = (await db.execute(stmt_svc)).scalar_one_or_none()
    if not svc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Servicio de cliente no encontrado")

    await ensure_tenant_fk_exists(
        db, User, payload.assigned_tech_id, tenant_id, "Técnico asignado no encontrado en el tenant"
    )

    order = FieldInstallationOrder(
        tenant_id=tenant_id,
        customer_service_id=payload.customer_service_id,
        assigned_tech_id=payload.assigned_tech_id,
        status=FieldOrderStatusEnum.ASSIGNED,
        notes=payload.notes,
    )
    db.add(order)
    await flush_or_handle_integrity(db, fk_detail="Referencia de servicio o técnico inválida")

    actor_name = str(claims.get("preferred_username") or claims.get("username") or "system")
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=uuid.UUID(str(claims["sub"])),
        actor_username=actor_name,
        actor_role=claims.get("rol"),
        actor_ip=get_client_ip(request),
        event_category="OPERATIONS",
        event_action="FIELD_ORDER_CREATED",
        router_id=svc.router_id,
        status_code=201,
        after_state={"order_id": str(order.id), "customer_service_id": str(svc.id)},
    )
    await commit_or_handle_integrity(db, fk_detail="Referencia de servicio o técnico inválida")
    await db.refresh(order)
    return order


def _detect_onu_mode(svc: CustomerService, detected_mac: str | None) -> str:
    if svc.onu_mac_address and detected_mac:
        norm_onu = svc.onu_mac_address.replace(":", "").replace("-", "").upper()
        norm_caller = detected_mac.replace(":", "").replace("-", "").upper()
        return "ROUTER" if norm_onu == norm_caller else "BRIDGE"
    return svc.onu_mode.value


def _match_dhcp_lease(leases: Any, svc: CustomerService) -> dict[str, Any] | None:
    if not isinstance(leases, list):
        return None
    target_macs = {
        m.replace(":", "").replace("-", "").upper()
        for m in (svc.onu_mac_address, svc.cpe_wifi_mac_address)
        if isinstance(m, str) and m.strip()
    }
    if not target_macs:
        return None
    for lease in leases:
        if not isinstance(lease, dict):
            continue
        lease_mac = str(lease.get("mac-address", "")).replace(":", "").replace("-", "").upper()
        if lease_mac in target_macs:
            return lease
    return None


async def _probe_subscriber_ping(client: Any, target_ip: str | None) -> tuple[bool, Optional[Decimal], Decimal]:
    if not target_ip:
        return False, None, Decimal("100.00")
    try:
        ping_res = await client.post("/ping", json_data={"address": target_ip, "count": 3})
        rtts, loss_pct = extract_ping_rtts_and_loss(ping_res, expected_count=3)
        if rtts:
            avg_ms = Decimal(str(round(sum(rtts) / len(rtts), 2))).quantize(Decimal("0.01"))
            return True, avg_ms, Decimal(str(round(loss_pct, 2))).quantize(Decimal("0.01"))
    except Exception as exc:
        logger.debug("Ping en vivo fallido para IP %s: %s", target_ip, exc)
    return False, None, Decimal("100.00")


def _bps_to_kbps(raw_bps: Any) -> Decimal:
    try:
        return (Decimal(str(raw_bps or 0).strip()) / Decimal("1000")).quantize(Decimal("0.01"))
    except Exception:
        return Decimal("0.00")


def _parse_queue_rate_kbps(rate_str: str) -> tuple[Decimal, Decimal]:
    if "/" not in rate_str:
        return Decimal("0.00"), Decimal("0.00")
    tx_raw, rx_raw = rate_str.split("/", 1)
    return _bps_to_kbps(rx_raw), _bps_to_kbps(tx_raw)


async def _probe_monitor_traffic_kbps(client: Any, iface_name: str | None) -> tuple[Decimal, Decimal] | None:
    if not iface_name:
        return None
    try:
        mon = await client.post("/interface/monitor-traffic", json_data={"interface": iface_name, "once": True})
        if isinstance(mon, list) and mon and isinstance(mon[0], dict):
            rx_kbps = _bps_to_kbps(mon[0].get("rx-bits-per-second"))
            tx_kbps = _bps_to_kbps(mon[0].get("tx-bits-per-second"))
            if rx_kbps > 0 or tx_kbps > 0:
                return rx_kbps, tx_kbps
    except Exception as exc:
        logger.debug("monitor-traffic no disponible para %s: %s", iface_name, exc)
    return None


def _queue_matches_target_ip(raw_target: Any, target_ip: str | None) -> bool:
    if not target_ip:
        return False
    wanted = target_ip.split("/", 1)[0].strip()
    if not wanted:
        return False
    for entry in str(raw_target or "").split(","):
        if entry.split("/", 1)[0].strip() == wanted:
            return True
    return False


async def _probe_simple_queue_kbps(client: Any, target_ip: str | None, endpoint_id: str) -> tuple[Decimal, Decimal]:
    try:
        queues = await client.get("/queue/simple")
        if not isinstance(queues, list):
            return Decimal("0.00"), Decimal("0.00")
        expected_name = f"SUB_{endpoint_id}"
        for q in queues:
            if not isinstance(q, dict):
                continue
            if q.get("name") == expected_name or _queue_matches_target_ip(q.get("target"), target_ip):
                return _parse_queue_rate_kbps(str(q.get("rate", "")))
    except Exception as exc:
        logger.debug("Consulta de /queue/simple fallida para %s: %s", endpoint_id, exc)
    return Decimal("0.00"), Decimal("0.00")


async def _probe_subscriber_traffic_kbps(
    client: Any,
    iface_name: str | None,
    target_ip: str | None,
    endpoint_id: str,
) -> tuple[Decimal, Decimal]:
    live_rate = await _probe_monitor_traffic_kbps(client, iface_name)
    if live_rate is not None:
        return live_rate
    return await _probe_simple_queue_kbps(client, target_ip, endpoint_id)


async def _probe_session_details(
    client: Any, svc: CustomerService
) -> tuple[bool, int, Optional[str], Optional[str], str, Optional[str]]:
    if svc.service_type == "PPPOE" and svc.pppoe_username:
        active_sessions = await client.get("/ppp/active", params={"name": svc.pppoe_username})
        if isinstance(active_sessions, list) and active_sessions:
            sess = active_sessions[0]
            mac = sess.get("caller-id")
            return (
                True,
                parse_routeros_duration(sess.get("uptime")),
                sess.get("address"),
                mac,
                _detect_onu_mode(svc, mac),
                str(sess.get("interface") or f"<pppoe-{svc.pppoe_username}>"),
            )
    elif svc.service_type == "DHCP":
        lease = _match_dhcp_lease(await client.get("/ip/dhcp-server/lease"), svc)
        if lease:
            return (
                lease.get("status") in ("bound", "active"),
                0,
                lease.get("address"),
                lease.get("mac-address"),
                svc.onu_mode.value,
                lease.get("server") or lease.get("interface"),
            )
    return False, 0, None, None, svc.onu_mode.value, None


def _build_verify_summary(session_active: bool, ping_success: bool) -> str:
    if session_active and ping_success:
        return "Sesión activa y conectividad ICMP verificada en tiempo real"
    if session_active:
        return "Sesión activa en el router, pero el equipo del abonado no responde al ICMP ping"
    if ping_success:
        return "Conectividad ICMP verificada sin sesión dinámica PPPoE/DHCP activa"
    return "No se detecta sesión activa ni respuesta ICMP en el router"


# ============================================================================
# 2. VERIFICACIÓN DE ABONADO EN VIVO (1-CLICK FIELD TEST)
# ============================================================================
@router.post(
    "/verify/{customer_service_id}",
    response_model=FieldVerifySubscriberResponse,
    dependencies=[Depends(require_action("FIELD_OPS_OPTICAL_NAP_MGMT"))],
)
async def verify_subscriber_live(
    customer_service_id: uuid.UUID,
    payload: Optional[FieldVerifySubscriberRequest] = None,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(require_roles(*_FIELD_OPS_ROLES)),
) -> Any:
    """Comprueba en tiempo real la activación de la ONU o equipo del cliente en el router MikroTik."""
    tenant_id = get_tenant_id(claims)
    stmt_svc = (
        select(CustomerService)
        .options(selectinload(CustomerService.ipv4_address))
        .where(
            CustomerService.id == customer_service_id,
            CustomerService.tenant_id == tenant_id,
        )
    )
    svc = (await db.execute(stmt_svc)).scalar_one_or_none()
    if not svc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Abonado no encontrado")

    stmt_router = (
        select(Router)
        .options(selectinload(Router.vault))
        .where(Router.id == svc.router_id, Router.tenant_id == tenant_id)
    )
    r = (await db.execute(stmt_router)).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router de acceso no encontrado")

    session_active = False
    uptime_seconds = 0
    assigned_ipv4: Optional[str] = None
    detected_mac: Optional[str] = None
    detected_mode = svc.onu_mode.value
    iface_name: Optional[str] = None
    ping_success = False
    ping_avg_ms: Optional[Decimal] = None
    ping_loss_pct = Decimal("100.00")
    traffic_rx = Decimal("0.00")
    traffic_tx = Decimal("0.00")

    if claims.get("sub"):
        await _check_router_permission(db, tenant_id, uuid.UUID(str(claims["sub"])), r.id, claims)

    try:
        async with _create_client_from_vault(r, tenant_id) as client:
            (
                session_active,
                uptime_seconds,
                assigned_ipv4,
                detected_mac,
                detected_mode,
                iface_name,
            ) = await _probe_session_details(client, svc)
            assigned_ipv4 = assigned_ipv4 or svc.assigned_ipv4
            ping_success, ping_avg_ms, ping_loss_pct = await _probe_subscriber_ping(client, assigned_ipv4)
            if session_active or ping_success:
                traffic_rx, traffic_tx = await _probe_subscriber_traffic_kbps(
                    client, iface_name, assigned_ipv4, svc.endpoint_identifier or ""
                )
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Verificación en vivo fallida contra router %s: %s", r.id, exc)
        session_active = False
        uptime_seconds = 0
        assigned_ipv4 = None
        detected_mac = None
        ping_success = False
        ping_avg_ms = None
        ping_loss_pct = Decimal("100.00")
        traffic_rx = Decimal("0.00")
        traffic_tx = Decimal("0.00")

    if session_active:
        svc.last_reachability_status = "ONLINE"
        svc.last_seen_at = datetime.now(UTC)
        await db.commit()

    return FieldVerifySubscriberResponse(
        customer_service_id=svc.id,
        session_active=session_active,
        connection_type=svc.service_type.value if hasattr(svc.service_type, "value") else str(svc.service_type),
        uptime_seconds=uptime_seconds,
        assigned_ipv4=assigned_ipv4,
        assigned_ipv6_prefix=svc.ipv6_delegated_prefix,
        detected_mac=detected_mac,
        detected_mode=detected_mode,
        ping_success=ping_success,
        ping_avg_ms=ping_avg_ms,
        ping_loss_pct=ping_loss_pct,
        traffic_rx_kbps=traffic_rx,
        traffic_tx_kbps=traffic_tx,
        status_summary=_build_verify_summary(session_active, ping_success),
    )


async def _find_certify_order_by_id(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    order_id: uuid.UUID | None,
) -> Optional[FieldInstallationOrder]:
    if not order_id:
        return None
    stmt_ord = select(FieldInstallationOrder).where(
        FieldInstallationOrder.id == order_id,
        FieldInstallationOrder.tenant_id == tenant_id,
    )
    return (await db.execute(stmt_ord)).scalar_one_or_none()


async def _find_latest_order_by_service(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    customer_service_id: uuid.UUID,
) -> Optional[FieldInstallationOrder]:
    stmt_ord_by_svc = (
        select(FieldInstallationOrder)
        .where(
            FieldInstallationOrder.customer_service_id == customer_service_id,
            FieldInstallationOrder.tenant_id == tenant_id,
        )
        .order_by(FieldInstallationOrder.created_at.desc())
    )
    ord_scalars = (await db.execute(stmt_ord_by_svc)).scalars()
    orders_matched = ord_scalars.all() if hasattr(ord_scalars, "all") else list(ord_scalars)
    return orders_matched[0] if orders_matched else None


async def _resolve_or_create_certify_order(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    claims: dict[str, Any],
    payload: FieldCertifyOrderRequest,
    clean_serial: str,
    clean_mac: Optional[str],
) -> tuple[FieldInstallationOrder, bool]:
    order = await _find_certify_order_by_id(db, tenant_id, payload.order_id)
    if not order and payload.customer_service_id:
        order = await _find_latest_order_by_service(db, tenant_id, payload.customer_service_id)
    if order is not None:
        already_signed = bool((order.customer_signature_svg or "").strip())
        if order.status == FieldOrderStatusEnum.CERTIFIED or already_signed:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="La orden de instalación ya fue certificada; la firma WORM es inmutable.",
            )
        return order, False
    if payload.customer_service_id:
        await ensure_tenant_fk_exists(
            db, CustomerService, payload.customer_service_id, tenant_id, "Servicio de cliente no encontrado"
        )
        order = FieldInstallationOrder(
            tenant_id=tenant_id,
            customer_service_id=payload.customer_service_id,
            assigned_tech_id=uuid.UUID(str(claims["sub"])),
            status=FieldOrderStatusEnum.CERTIFIED,
            onu_scanned_serial=clean_serial,
            onu_scanned_mac=clean_mac,
            tech_latitude=payload.tech_latitude,
            tech_longitude=payload.tech_longitude,
            customer_signature_svg=payload.customer_signature_svg,
            notes=payload.notes,
            certified_at=datetime.now(UTC),
        )
        db.add(order)
        return order, True
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Orden o abonado de campo no encontrado")


def _apply_certify_order_fields(
    order: FieldInstallationOrder,
    payload: FieldCertifyOrderRequest,
    clean_serial: str,
    clean_mac: Optional[str],
    is_new_order: bool = False,
) -> None:
    if is_new_order:
        return
    if order.status == FieldOrderStatusEnum.CERTIFIED or bool((order.customer_signature_svg or "").strip()):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La orden de instalación ya fue certificada; la firma WORM es inmutable.",
        )
    order.status = FieldOrderStatusEnum.CERTIFIED
    order.onu_scanned_serial = clean_serial
    order.onu_scanned_mac = clean_mac
    order.tech_latitude = payload.tech_latitude
    order.tech_longitude = payload.tech_longitude
    if payload.customer_signature_svg:
        order.customer_signature_svg = payload.customer_signature_svg
    order.notes = payload.notes
    order.certified_at = datetime.now(UTC)


async def _sync_certified_customer_service(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    order: FieldInstallationOrder,
    payload: FieldCertifyOrderRequest,
    clean_serial: str,
    clean_mac: Optional[str],
) -> Optional[CustomerService]:
    stmt_svc = select(CustomerService).where(
        CustomerService.id == order.customer_service_id,
        CustomerService.tenant_id == tenant_id,
    )
    svc = (await db.execute(stmt_svc)).scalar_one_or_none()
    if svc:
        svc.status = CustomerServiceStatusEnum.ACTIVE
        svc.onu_serial_number = clean_serial
        if clean_mac:
            svc.onu_mac_address = clean_mac
        if payload.tech_latitude is not None and payload.tech_longitude is not None:
            svc.latitude = payload.tech_latitude
            svc.longitude = payload.tech_longitude
    return svc


async def _publish_device_activated_gps_event(
    tenant_id: uuid.UUID,
    order: FieldInstallationOrder,
    clean_serial: str,
    payload: FieldCertifyOrderRequest,
) -> None:
    if payload.tech_latitude is None or payload.tech_longitude is None:
        return
    await publish_network_service_event(
        tenant_id=tenant_id,
        event_name="DEVICE_ACTIVATED_GPS",
        payload={
            "order_id": str(order.id),
            "customer_service_id": str(order.customer_service_id),
            "device_serial": clean_serial,
            "latitude": float(payload.tech_latitude),
            "longitude": float(payload.tech_longitude),
            "activated_at": datetime.now(UTC).isoformat(),
        },
    )


# ============================================================================
# 3. CERTIFICACIÓN DE ENTREGA
# ============================================================================
@router.post(
    "/certify",
    response_model=FieldOrderResponse,
    dependencies=[Depends(require_action("FIELD_OPS_OPTICAL_NAP_MGMT"))],
)
async def certify_installation(
    payload: FieldCertifyOrderRequest,
    request: Request = None,  # type: ignore[assignment]
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(require_roles(*_FIELD_OPS_ROLES)),
) -> Any:
    """Cierra y certifica digitalmente la orden o alta de instalación con GPS, firma del cliente y registro WORM."""
    tenant_id = get_tenant_id(claims)
    clean_serial = (payload.onu_scanned_serial or "ONU-CERTIFIED").strip()[:64]
    clean_mac = payload.onu_scanned_mac.strip()[:17] if payload.onu_scanned_mac else None

    order, is_new_order = await _resolve_or_create_certify_order(
        db, tenant_id, claims, payload, clean_serial, clean_mac
    )
    _apply_certify_order_fields(order, payload, clean_serial, clean_mac, is_new_order=is_new_order)
    svc = await _sync_certified_customer_service(db, tenant_id, order, payload, clean_serial, clean_mac)

    await flush_or_handle_integrity(db, fk_detail="Referencia de orden o servicio inválida")

    actor_name = str(claims.get("preferred_username") or claims.get("username") or "system")
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=uuid.UUID(str(claims["sub"])),
        actor_username=actor_name,
        actor_role=claims.get("rol"),
        actor_ip=get_client_ip(request),
        event_category="OPERATIONS",
        event_action="FIELD_INSTALLATION_CERTIFIED",
        router_id=svc.router_id if svc else None,
        status_code=200,
        after_state={
            "order_id": str(order.id),
            "customer_service_id": str(order.customer_service_id),
            "endpoint_identifier": svc.endpoint_identifier if svc else None,
            "serial": clean_serial,
            "signature_captured": bool(payload.customer_signature_svg),
        },
    )
    await commit_or_handle_integrity(db, fk_detail="Referencia de orden o servicio inválida")
    await db.refresh(order)
    await _publish_device_activated_gps_event(tenant_id, order, clean_serial, payload)
    return order


# ============================================================================
# 4. MOTOR DE DETECCIÓN DE CORTES DE FIBRA Y CAÍDAS MASIVAS
# ============================================================================
@router.post(
    "/detect-fiber-cuts",
    response_model=list[FiberCutIncidentResponse],
    dependencies=[Depends(require_action("FIELD_OPS_OPTICAL_NAP_MGMT"))],
)
async def detect_fiber_cuts_engine(
    threshold_onus: int = Query(
        3, ge=1, le=10000, description="Mínimo de ONUs caídas en el mismo puerto PON o caja para considerar corte"
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.NOC_MONITOR,
        )
    ),
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    """Motor de correlación: agrupa ONUs caídas por puerto PON o caja óptica y genera alertas de corte de fibra."""
    tenant_id = get_tenant_id(claims)

    # Buscar puertos PON o Cajas donde hay múltiples ONUs en estado OFFLINE
    stmt = (
        select(
            CustomerService.router_id,
            CustomerService.pon_port,
            CustomerService.optical_box,
            func.count(CustomerService.id).label("dropped_count"),
        )
        .where(
            CustomerService.tenant_id == tenant_id,
            CustomerService.status == CustomerServiceStatusEnum.ACTIVE.value,
            CustomerService.last_reachability_status == "OFFLINE",
            CustomerService.pon_port.isnot(None),
        )
        .group_by(CustomerService.router_id, CustomerService.pon_port, CustomerService.optical_box)
        .having(func.count(CustomerService.id) >= threshold_onus)
    )

    results = (await db.execute(stmt)).all()
    created_incidents = []

    # Obtener umbral de caída masiva configurado en el tenant
    stmt_t = select(Tenant).where(Tenant.id == tenant_id)
    tenant_obj = (await db.execute(stmt_t)).scalar_one_or_none()
    mass_threshold = getattr(tenant_obj, "mass_outage_threshold", 10) if tenant_obj else 10

    for r_id, p_port, o_box, count in results:
        # Verificar si ya existe incidente activo para este puerto
        stmt_check = select(FiberCutIncident).where(
            FiberCutIncident.tenant_id == tenant_id,
            FiberCutIncident.router_id == r_id,
            FiberCutIncident.pon_port == p_port,
            FiberCutIncident.status == FiberCutStatusEnum.DETECTED,
        )
        existing = (await db.execute(stmt_check)).scalar_one_or_none()
        if existing:
            existing.affected_onus_count = count
            created_incidents.append(existing)
        else:
            box_info = f" / Caja {o_box}" if o_box else ""
            summary = f"POSIBLE CORTE DE FIBRA ÓPTICA: {count} ONUs caídas en Puerto {p_port}{box_info}"[:255]
            incident = FiberCutIncident(
                tenant_id=tenant_id,
                router_id=r_id,
                pon_port=p_port,
                optical_box=o_box,
                affected_onus_count=count,
                status=FiberCutStatusEnum.DETECTED,
                incident_summary=summary,
            )
            db.add(incident)
            created_incidents.append(incident)

        if count >= mass_threshold:
            payload_data = {
                "router_id": str(r_id),
                "pon_port": p_port,
                "optical_box": o_box,
                "affected_onus_count": count,
                "mass_outage_threshold": mass_threshold,
                "detected_at": datetime.now(UTC).isoformat(),
            }
            await publish_network_service_event(
                tenant_id=tenant_id,
                event_name="MASS_OUTAGE_TRIGGERED",
                payload=payload_data,
            )
            # Notificación WebSocket prioritaria al Wallboard NOC
            try:
                redis = get_redis_client()
                await redis.publish(
                    f"rg:pubsub:events:{tenant_id}",
                    json.dumps(
                        {
                            "type": "MASS_OUTAGE_DETECTED",
                            "tenant_id": str(tenant_id),
                            "event_name": "MASS_OUTAGE_DETECTED",
                            "timestamp_iso": datetime.now(UTC).isoformat(),
                            "payload": payload_data,
                        }
                    ),
                )
            except Exception as redis_exc:
                logger.warning("Fallo al publicar MASS_OUTAGE_DETECTED a WebSocket: %s", redis_exc)

            # Registro forense inmutable WORM con hash HMAC-SHA256 encadenado
            await write_audit_log(
                session=db,
                tenant_id=tenant_id,
                actor_user_id=uuid.UUID(str(claims["sub"])) if claims.get("sub") else None,
                actor_username=resolve_claim_actor(claims, "system_worker"),
                actor_role=claims.get("rol", "SYSTEM"),
                actor_ip=get_client_ip(request),
                event_category="SECURITY_ALERT",
                event_action="MASS_OUTAGE_TRIGGERED",
                router_id=r_id,
                status_code=200,
                before_state=None,
                after_state=payload_data,
            )

    await db.commit()
    for inc in created_incidents:
        await db.refresh(inc)

    return created_incidents
