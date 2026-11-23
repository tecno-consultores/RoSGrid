# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints de Seguridad de Conmutación Capa 2 & Detección de Rogue DHCP (Hito 20.4 / docs/specs/33 §4)."""

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import build_audit_actor, get_current_user_claims, require_action, require_feature, require_roles
from src.api.v1.webfig_common import execute_safe_mutation, get_router_and_client
from src.core.audit import write_audit_log
from src.core.dispatch_security import validate_ros_item_id
from src.db.session import get_tenant_db_session
from src.mikrotik.client import MikrotikConnectionError, MikrotikTimeoutError
from src.mikrotik.ssl_tofu import MikrotikSSLError
from src.models.core import SystemRoleEnum
from src.models.inventory import Router
from src.schemas.enterprise import (
    DhcpSnoopingEnableRequest,
    DhcpSnoopingState,
    RogueDhcpAlertItem,
    RogueDhcpIsolatePortRequest,
    RogueDhcpIsolatePortResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/switching",
    tags=["Switching Security & Rogue DHCP"],
    dependencies=[Depends(require_feature("rogue_dhcp_enabled"))],
)

_SWITCHING_READ_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L3,
    SystemRoleEnum.SUPPORT_L2,
    SystemRoleEnum.SUPPORT_L1,
    SystemRoleEnum.AUDITOR,
    SystemRoleEnum.NOC_MONITOR,
)

_SWITCHING_WRITE_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L3,
)


@router.get(
    "/dhcp-snooping/{router_id}",
    response_model=list[DhcpSnoopingState],
    summary="Consultar estado de DHCP Snooping en los bridges del switch/router",
    dependencies=[
        Depends(require_roles(*_SWITCHING_READ_ROLES)),
        Depends(require_action("ENTERPRISE_SDWAN_SLA_ROGUEDHCP", allow_read_only=True)),
    ],
)
async def get_dhcp_snooping_state(
    router_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> list[DhcpSnoopingState]:
    tenant_id = uuid.UUID(str(claims["tid"]))

    r_stmt = select(Router).where(Router.id == router_id, Router.tenant_id == tenant_id)
    r_res = await db.execute(r_stmt)
    router_obj = r_res.scalar_one_or_none()
    if not router_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router no encontrado")

    _, client = await get_router_and_client(router_id, claims, db)
    try:
        bridges = await client.get("/interface/bridge")
        ports = await client.get("/interface/bridge/port")

        if isinstance(bridges, list):
            return _parse_bridge_snooping_states(bridges, ports if isinstance(ports, list) else [])
    except HTTPException:
        raise
    except Exception as exc:
        logger.debug("Sondeo REST de DHCP Snooping: %s", exc)
    finally:
        if client is not None and hasattr(client, "close"):
            await client.close()

    return []


def _classify_bridge_ports(b_name: str, ports: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """Separa los puertos de un bridge en listas trusted y untrusted."""
    trusted: list[str] = []
    untrusted: list[str] = []
    for p in ports:
        if str(p.get("bridge")) != b_name:
            continue
        p_name = str(p.get("interface", ""))
        if p.get("trusted") in (True, "true", "yes"):
            trusted.append(p_name)
        else:
            untrusted.append(p_name)
    return trusted, untrusted


def _parse_bridge_snooping_states(
    bridges: list[dict[str, Any]],
    ports: list[dict[str, Any]],
) -> list[DhcpSnoopingState]:
    """Construye la lista de estados de DHCP Snooping por cada bridge del router."""
    states: list[DhcpSnoopingState] = []
    for b in bridges:
        b_name = str(b.get("name", "bridge"))
        snooping = b.get("dhcp-snooping") in (True, "true", "yes")
        opt82 = b.get("add-dhcp-option82") in (True, "true", "yes")
        trusted, untrusted = _classify_bridge_ports(b_name, ports)
        states.append(
            DhcpSnoopingState(
                bridge_name=b_name,
                dhcp_snooping_enabled=snooping,
                add_dhcp_option82=opt82,
                trusted_ports=trusted,
                untrusted_ports=untrusted,
            )
        )
    return states


_TRANSPORT_ERRORS = (
    ConnectionError,
    TimeoutError,
    OSError,
    MikrotikConnectionError,
    MikrotikTimeoutError,
    MikrotikSSLError,
)


async def _post_port_trusted_best_effort(client: Any, port_name: str, trusted: str) -> None:
    try:
        await client.post("/interface/bridge/port/set", json_data={"numbers": port_name, "trusted": trusted})
    except _TRANSPORT_ERRORS:
        raise
    except Exception as exc:
        logger.debug("No se pudo marcar puerto %s como trusted=%s: %s", port_name, trusted, exc)


async def _mutate_bridge_snooping_on_ros(
    client: Any,
    payload: DhcpSnoopingEnableRequest,
    trusted_list: list[str],
) -> None:
    """Aplica dhcp-snooping, add-dhcp-option82 (tolerante a RouterOS 7.25+) y puertos trusted/untrusted."""
    snoop_str = "yes" if payload.enabled else "no"
    opt82_str = "yes" if (payload.enabled and payload.add_dhcp_option82) else "no"

    # 1. Aplicar primero dhcp-snooping de forma aislada para que nunca sea abortado por add-dhcp-option82
    await client.post(
        "/interface/bridge/set",
        json_data={
            "numbers": payload.bridge_name,
            "dhcp-snooping": snoop_str,
        },
    )

    # 2. Aplicar add-dhcp-option82 en un segundo paso tolerante (en RouterOS v7 solo existe si dhcp-snooping=yes)
    if payload.enabled and payload.add_dhcp_option82:
        try:
            await client.post(
                "/interface/bridge/set",
                json_data={
                    "numbers": payload.bridge_name,
                    "add-dhcp-option82": opt82_str,
                },
            )
        except _TRANSPORT_ERRORS:
            raise
        except Exception as exc:
            logger.debug("RouterOS omitió add-dhcp-option82 en bridge %s: %s", payload.bridge_name, exc)

    # 3. Configurar puertos trusted / untrusted
    for p_trusted in trusted_list:
        await _post_port_trusted_best_effort(client, p_trusted, "yes")

    for p_untrusted in payload.untrusted_ports:
        if p_untrusted not in trusted_list:
            await _post_port_trusted_best_effort(client, p_untrusted, "no")


async def _audit_switching_outcome(
    db: AsyncSession,
    claims: dict[str, Any],
    request: Request,
    tenant_id: uuid.UUID,
    router_obj: Router,
    *,
    event_category: str,
    event_action: str,
    before_state: dict[str, Any],
    after_state: dict[str, Any],
    status_code: int,
) -> Any:
    actor = build_audit_actor(claims, request)
    log_entry = await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=actor["actor_user_id"],
        actor_username=actor["actor_username"],
        actor_role=actor["actor_role"],
        actor_ip=actor["actor_ip"],
        actor_user_agent=actor["actor_user_agent"],
        event_category=event_category,
        event_action=event_action,
        router_id=router_obj.id,
        router_display_name=router_obj.display_name,
        before_state=before_state,
        after_state=after_state,
        status_code=status_code,
    )
    await db.commit()
    return log_entry


@router.post(
    "/dhcp-snooping/enable",
    response_model=DhcpSnoopingState,
    summary="Activar/Configurar DHCP Snooping en bridge y marcar puertos troncales como confiables (Trusted)",
    dependencies=[
        Depends(require_roles(*_SWITCHING_WRITE_ROLES)),
        Depends(require_action("ENTERPRISE_SDWAN_SLA_ROGUEDHCP")),
    ],
)
async def enable_dhcp_snooping(
    payload: DhcpSnoopingEnableRequest,
    request: Request,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> DhcpSnoopingState:
    tenant_id = uuid.UUID(str(claims["tid"]))

    r_stmt = select(Router).where(Router.id == payload.router_id, Router.tenant_id == tenant_id)
    r_res = await db.execute(r_stmt)
    router_obj = r_res.scalar_one_or_none()
    if not router_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router no encontrado")

    trusted_list = list(payload.trusted_ports)
    action_name = "ENABLE_DHCP_SNOOPING" if payload.enabled else "DISABLE_DHCP_SNOOPING"
    before_state = {"snooping": not payload.enabled}

    _, client = await get_router_and_client(router_obj.id, claims, db, require_write=True)
    try:

        async def _apply_snooping() -> dict[str, Any]:
            await _mutate_bridge_snooping_on_ros(client, payload, trusted_list)
            return {"status": "ok"}

        await execute_safe_mutation(
            client=client,
            menu="/switching",
            action="enable_snooping",
            coro_fn=_apply_snooping,
        )
    except HTTPException as http_exc:
        await _audit_switching_outcome(
            db,
            claims,
            request,
            tenant_id,
            router_obj,
            event_category="SWITCHING_SECURITY",
            event_action=action_name,
            before_state=before_state,
            after_state={
                "bridge": payload.bridge_name,
                "enabled": payload.enabled,
                "status": "FAILED",
                "error": str(http_exc.detail)[:255],
            },
            status_code=http_exc.status_code,
        )
        raise
    except Exception as exc:
        logger.warning("Fallo al ejecutar Safe Mode en DHCP Snooping: %s", exc)
        await _audit_switching_outcome(
            db,
            claims,
            request,
            tenant_id,
            router_obj,
            event_category="SWITCHING_SECURITY",
            event_action=action_name,
            before_state=before_state,
            after_state={
                "bridge": payload.bridge_name,
                "enabled": payload.enabled,
                "status": "FAILED",
                "error": str(exc)[:255],
            },
            status_code=status.HTTP_502_BAD_GATEWAY,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"No se pudo configurar DHCP Snooping en el router bajo Safe Mode: {exc}",
        ) from exc
    finally:
        if client is not None and hasattr(client, "close"):
            await client.close()

    await _audit_switching_outcome(
        db,
        claims,
        request,
        tenant_id,
        router_obj,
        event_category="SWITCHING_SECURITY",
        event_action=action_name,
        before_state=before_state,
        after_state={
            "bridge": payload.bridge_name,
            "enabled": payload.enabled,
            "add_dhcp_option82": payload.add_dhcp_option82,
            "trusted_ports": trusted_list,
        },
        status_code=200,
    )

    remaining_untrusted = [p for p in payload.untrusted_ports if p not in trusted_list]
    return DhcpSnoopingState(
        bridge_name=payload.bridge_name,
        dhcp_snooping_enabled=payload.enabled,
        add_dhcp_option82=payload.enabled and payload.add_dhcp_option82,
        trusted_ports=trusted_list,
        untrusted_ports=remaining_untrusted,
    )


@router.get(
    "/rogue-dhcp/alerts/{router_id}",
    response_model=list[RogueDhcpAlertItem],
    summary="Listar alertas de Rogue DHCP detectadas por el chip de conmutación",
    dependencies=[
        Depends(require_roles(*_SWITCHING_READ_ROLES)),
        Depends(require_action("ENTERPRISE_SDWAN_SLA_ROGUEDHCP", allow_read_only=True)),
    ],
)
async def list_rogue_dhcp_alerts(
    router_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> list[RogueDhcpAlertItem]:
    tenant_id = uuid.UUID(str(claims["tid"]))

    r_stmt = select(Router).where(Router.id == router_id, Router.tenant_id == tenant_id)
    r_res = await db.execute(r_stmt)
    router_obj = r_res.scalar_one_or_none()
    if not router_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router no encontrado")

    alerts: list[RogueDhcpAlertItem] = []
    _, client = await get_router_and_client(router_id, claims, db)
    try:
        ros_alerts = await client.get("/ip/dhcp-server/alert")
        if isinstance(ros_alerts, list):
            for idx, a in enumerate(ros_alerts):
                unknown_server = str(a.get("unknown-server", "")).strip()
                if unknown_server:
                    alerts.append(
                        RogueDhcpAlertItem(
                            id=f"alert-{router_id}-{a.get('interface', idx)}",
                            router_id=router_obj.id,
                            bridge_name=str(a.get("interface", "")),
                            interface_name=str(a.get("interface", "")),
                            rogue_server_mac=unknown_server,
                            rogue_server_ip=str(a.get("valid-server", "")),
                            detected_at=datetime.now(UTC).isoformat(),
                            status="ALERT_ACTIVE",
                        )
                    )
        return alerts
    except HTTPException:
        raise
    except Exception as exc:
        logger.debug("Sondeo de /ip/dhcp-server/alert en router %s: %s", router_id, exc)
        return []
    finally:
        if client is not None and hasattr(client, "close"):
            await client.close()


@router.post(
    "/rogue-dhcp/isolate-port",
    response_model=RogueDhcpIsolatePortResponse,
    summary="Deshabilitación preventiva de puerto afectado por Rogue DHCP (Mitigación en 1 clic)",
    dependencies=[
        Depends(require_roles(*_SWITCHING_WRITE_ROLES)),
        Depends(require_action("ENTERPRISE_SDWAN_SLA_ROGUEDHCP")),
    ],
)
async def isolate_rogue_port(
    payload: RogueDhcpIsolatePortRequest,
    request: Request,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> RogueDhcpIsolatePortResponse:
    interface_name = validate_ros_item_id(payload.interface_name, field_name="interface_name")
    tenant_id = uuid.UUID(str(claims["tid"]))

    r_stmt = select(Router).where(Router.id == payload.router_id, Router.tenant_id == tenant_id)
    r_res = await db.execute(r_stmt)
    router_obj = r_res.scalar_one_or_none()
    if not router_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router no encontrado")

    before_state = {"interface": interface_name, "state": "UP"}
    _, client = await get_router_and_client(router_obj.id, claims, db, require_write=True)
    try:

        async def _disable_port() -> dict[str, Any]:
            await client.patch(f"/interface/{interface_name}", json_data={"disabled": "true"})
            return {"isolated": True}

        await execute_safe_mutation(
            client=client,
            menu="/switching",
            action="isolate_port",
            coro_fn=_disable_port,
        )
    except HTTPException as http_exc:
        await _audit_switching_outcome(
            db,
            claims,
            request,
            tenant_id,
            router_obj,
            event_category="ROGUE_DHCP_MITIGATION",
            event_action="ISOLATE_SWITCH_PORT",
            before_state=before_state,
            after_state={
                "interface": interface_name,
                "state": "ISOLATION_FAILED",
                "reason": payload.reason,
                "error": str(http_exc.detail)[:255],
            },
            status_code=http_exc.status_code,
        )
        raise
    except Exception as exc:
        logger.warning("Fallo al ejecutar Safe Mode en puerto rogue DHCP en router %s: %s", router_obj.id, exc)
        await _audit_switching_outcome(
            db,
            claims,
            request,
            tenant_id,
            router_obj,
            event_category="ROGUE_DHCP_MITIGATION",
            event_action="ISOLATE_SWITCH_PORT",
            before_state=before_state,
            after_state={
                "interface": interface_name,
                "state": "ISOLATION_FAILED",
                "reason": payload.reason,
                "error": str(exc)[:255],
            },
            status_code=status.HTTP_502_BAD_GATEWAY,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"No se pudo aislar el puerto afectado por Rogue DHCP bajo Safe Mode: {exc}",
        ) from exc
    finally:
        if client is not None and hasattr(client, "close"):
            await client.close()

    log_entry = await _audit_switching_outcome(
        db,
        claims,
        request,
        tenant_id,
        router_obj,
        event_category="ROGUE_DHCP_MITIGATION",
        event_action="ISOLATE_SWITCH_PORT",
        before_state=before_state,
        after_state={"interface": interface_name, "state": "ADMIN_DISABLED", "reason": payload.reason},
        status_code=200,
    )

    return RogueDhcpIsolatePortResponse(
        router_id=router_obj.id,
        interface_name=interface_name,
        isolated=True,
        executed_under_safemode=True,
        audit_log_id=str(log_entry.id),
    )
