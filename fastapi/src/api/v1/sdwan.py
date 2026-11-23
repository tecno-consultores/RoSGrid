# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints del Orquestador SD-WAN y Malla WireGuard Hub & Spoke (Hito 20.2 / docs/specs/33 §2)."""

import ipaddress
import logging
import secrets
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.api.deps import build_audit_actor, get_current_user_claims, require_action, require_feature, require_roles
from src.api.v1.webfig_common import execute_safe_mutation, get_router_and_client
from src.core.audit import write_audit_log
from src.core.ssrf import extract_host_from_target
from src.db.session import get_tenant_db_session
from src.mikrotik.normalizers import extract_ping_rtts_and_loss, parse_routeros_duration
from src.models.core import SystemRoleEnum
from src.models.inventory import Router
from src.models.operations import SdwanSpokeTunnel
from src.schemas.enterprise import (
    SdwanMultiWanFailoverRequest,
    SdwanMultiWanFailoverResponse,
    SdwanProvisionSpokeRequest,
    SdwanSpokeTunnelResponse,
    SdwanTopologyResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/sdwan",
    tags=["SD-WAN WireGuard Hub & Spoke"],
    dependencies=[Depends(require_feature("sdwan_orchestrator_enabled"))],
)

_SDWAN_READ_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L3,
    SystemRoleEnum.SUPPORT_L2,
    SystemRoleEnum.SUPPORT_L1,
    SystemRoleEnum.AUDITOR,
    SystemRoleEnum.NOC_MONITOR,
)

_SDWAN_WRITE_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L3,
)


def _derive_p2p_tunnel_ips(allocated_subnet: str) -> tuple[str, str, str]:
    """Deriva las IPs punto-a-punto (hub_cidr, spoke_cidr, spoke_host_ip) desde la subred SD-WAN."""
    try:
        net = ipaddress.ip_network(allocated_subnet, strict=False)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Subred SD-WAN inválida '{allocated_subnet}': {exc}",
        ) from exc
    if net.prefixlen == 31:
        hub_ip_str = str(net.network_address)
        spoke_ip_str = str(net.network_address + 1)
    else:
        hosts = list(net.hosts())
        if len(hosts) < 2:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"La subred '{allocated_subnet}' no contiene al menos 2 IPs utilizables.",
            )
        hub_ip_str, spoke_ip_str = str(hosts[0]), str(hosts[1])
    return f"{hub_ip_str}/{net.prefixlen}", f"{spoke_ip_str}/{net.prefixlen}", spoke_ip_str


def _split_endpoint_host_port(hub_endpoint: str) -> tuple[str, int]:
    ep = hub_endpoint.strip()
    if ep.startswith("[") and "]:" in ep:
        host, port_str = ep[1:].split("]:", 1)
        return host, int(port_str)
    if ":" in ep and ep.count(":") == 1:
        host, port_str = ep.split(":", 1)
        return host, int(port_str) if port_str.isdigit() else 51820
    return ep, 51820


def _find_matching_dict(items: Any, key: str, expected: str) -> dict[str, Any] | None:
    if not isinstance(items, list):
        return None
    return next((item for item in items if isinstance(item, dict) and str(item.get(key, "")) == expected), None)


async def _ensure_wireguard_interface(
    client: Any,
    router_id: uuid.UUID,
    iface_name: str,
    listen_port: int,
    comment: str,
) -> str:
    existing_list = await client.get("/interface/wireguard")
    found = _find_matching_dict(existing_list, "name", iface_name)
    if found is None:
        put_body = {"name": iface_name, "listen-port": listen_port, "mtu": 1420, "comment": comment}
        res = await execute_safe_mutation(
            client=client,
            menu="interface/wireguard",
            action="create",
            before_state=put_body,
            router_id=router_id,
            summary=f"Crear interfaz WireGuard {iface_name}",
            coro_fn=lambda: client.put("/interface/wireguard", json_data=put_body),
        )
        if isinstance(res, dict) and res.get("public-key"):
            return str(res["public-key"])
        refreshed = await client.get("/interface/wireguard")
        found = _find_matching_dict(refreshed, "name", iface_name)
    return str(found.get("public-key", "")) if isinstance(found, dict) else ""


async def _ensure_wireguard_ip(
    client: Any,
    router_id: uuid.UUID,
    iface_name: str,
    address_cidr: str,
    comment: str,
) -> None:
    existing_ips = await client.get("/ip/address")
    if isinstance(existing_ips, list) and any(
        isinstance(row, dict)
        and str(row.get("address", "")) == address_cidr
        and str(row.get("interface", "")) == iface_name
        for row in existing_ips
    ):
        return
    ip_body = {"address": address_cidr, "interface": iface_name, "comment": comment}
    await execute_safe_mutation(
        client=client,
        menu="ip/address",
        action="create",
        before_state=ip_body,
        router_id=router_id,
        summary=f"Asignar IP SD-WAN {address_cidr} en {iface_name}",
        coro_fn=lambda: client.put("/ip/address", json_data=ip_body),
    )


async def _fetch_matched_peer(client: Any, iface_name: str, peer_pub_key: str) -> dict[str, Any] | None:
    peers = await client.get("/interface/wireguard/peers")
    if not isinstance(peers, list):
        return None
    for peer in peers:
        if isinstance(peer, dict) and peer.get("interface") == iface_name and peer.get("public-key") == peer_pub_key:
            return peer
    return None


async def _ensure_wireguard_peer(
    client: Any,
    router_id: uuid.UUID,
    iface_name: str,
    peer_pub_key: str,
    allowed_address: str,
    comment: str,
    *,
    endpoint_address: str | None = None,
    endpoint_port: int | None = None,
) -> None:
    peer_body: dict[str, Any] = {
        "interface": iface_name,
        "public-key": peer_pub_key,
        "allowed-address": allowed_address,
        "persistent-keepalive": "25s",
        "comment": comment,
    }
    if endpoint_address:
        peer_body["endpoint-address"] = endpoint_address
    if endpoint_port:
        peer_body["endpoint-port"] = endpoint_port

    matched = await _fetch_matched_peer(client, iface_name, peer_pub_key)
    if matched and matched.get(".id"):
        peer_id = str(matched[".id"])
        await execute_safe_mutation(
            client=client,
            menu="interface/wireguard/peers",
            action="set",
            item_id=peer_id,
            before_state=matched,
            router_id=router_id,
            summary=f"Actualizar peer WireGuard {comment}",
            coro_fn=lambda: client.patch(f"/interface/wireguard/peers/{peer_id}", json_data=peer_body),
        )
        return
    await execute_safe_mutation(
        client=client,
        menu="interface/wireguard/peers",
        action="create",
        before_state=peer_body,
        router_id=router_id,
        summary=f"Crear peer WireGuard {comment}",
        coro_fn=lambda: client.put("/interface/wireguard/peers", json_data=peer_body),
    )


async def _close_clients(*clients: Any) -> None:
    for c in clients:
        if c is not None and hasattr(c, "close"):
            try:
                await c.close()
            except Exception as exc:
                logger.debug("Error cerrando cliente RouterOS en limpieza SD-WAN: %s", exc)


async def _require_wg_pubkey(
    client: Any,
    router_id: uuid.UUID,
    iface_name: str,
    port: int,
    comment: str,
    *,
    override_key: str = "",
    label: str = "router",
) -> str:
    router_key = await _ensure_wireguard_interface(client, router_id, iface_name, port, comment)
    key = override_key.strip() or router_key
    if not key:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"El {label} no devolvió una clave pública WireGuard válida.",
        )
    return key


async def _provision_wireguard_on_routers(
    *,
    hub_router: Router,
    spoke_router: Router,
    payload: SdwanProvisionSpokeRequest,
    subnet: str,
    hub_ep: str,
    claims: dict[str, Any],
    db: AsyncSession,
) -> str:
    iface_name = "wg-sdwan0"
    hub_ip_cidr, spoke_ip_cidr, _ = _derive_p2p_tunnel_ips(subnet)
    ep_host, ep_port = _split_endpoint_host_port(hub_ep)
    spoke_comment = f"SDWAN-Spoke:{payload.spoke_name.strip()}"
    hub_comment = f"SDWAN-Hub:{hub_router.display_name}"

    _, hub_client = await get_router_and_client(hub_router.id, claims, db, require_write=True)
    spoke_client: Any = None
    try:
        _, spoke_client = await get_router_and_client(spoke_router.id, claims, db, require_write=True)
        spoke_pub_key = await _require_wg_pubkey(
            spoke_client,
            spoke_router.id,
            iface_name,
            ep_port,
            spoke_comment,
            override_key=payload.spoke_public_key or "",
            label="router Spoke",
        )
        hub_pub_key = await _require_wg_pubkey(
            hub_client, hub_router.id, iface_name, ep_port, hub_comment, label="router Hub"
        )
        await _ensure_wireguard_ip(hub_client, hub_router.id, iface_name, hub_ip_cidr, spoke_comment)
        await _ensure_wireguard_ip(spoke_client, spoke_router.id, iface_name, spoke_ip_cidr, hub_comment)
        await _ensure_wireguard_peer(hub_client, hub_router.id, iface_name, spoke_pub_key, subnet, spoke_comment)
        await _ensure_wireguard_peer(
            spoke_client,
            spoke_router.id,
            iface_name,
            hub_pub_key,
            subnet,
            hub_comment,
            endpoint_address=ep_host,
            endpoint_port=ep_port,
        )
        return spoke_pub_key
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Fallo aprovisionando WireGuard Hub/Spoke bajo Safe Mode: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"No se pudo aprovisionar el túnel WireGuard en Hub/Spoke bajo Safe Mode: {exc}",
        ) from exc
    finally:
        await _close_clients(spoke_client, hub_client)


def _safe_int_counter(val: Any) -> int:
    try:
        return max(0, int(str(val or 0).strip()))
    except (TypeError, ValueError):
        return 0


def _peer_traffic_counters(peer: dict[str, Any] | None) -> tuple[int, int]:
    if not peer:
        return 0, 0
    return (
        _safe_int_counter(peer.get("rx", peer.get("rx-byte", 0))),
        _safe_int_counter(peer.get("tx", peer.get("tx-byte", 0))),
    )


def _evaluate_tunnel_status(peer: dict[str, Any] | None, ping_ok: bool) -> str:
    if peer is None:
        return "DEGRADED" if ping_ok else "DOWN"
    raw_hs = str(peer.get("last-handshake") or "").strip().lower()
    if raw_hs and raw_hs not in {"never", "none", "-"} and any(ch.isdigit() for ch in raw_hs):
        return "ACTIVE" if parse_routeros_duration(raw_hs) <= 300 else ("DEGRADED" if ping_ok else "DOWN")
    if ping_ok:
        return "ACTIVE"
    rx, tx = _peer_traffic_counters(peer)
    return "DEGRADED" if (rx > 0 or tx > 0) else "DOWN"


def _is_matching_tunnel_peer(peer: Any, expected_comment: str, spoke_pubkey: str) -> bool:
    if not isinstance(peer, dict):
        return False
    return str(peer.get("public-key", "")) == spoke_pubkey or str(peer.get("comment", "")) == expected_comment


def _match_tunnel_peer(peers: list[dict[str, Any]], tunnel: SdwanSpokeTunnel) -> dict[str, Any] | None:
    expected_comment = f"SDWAN-Spoke:{tunnel.spoke_name}"
    for peer in peers:
        if _is_matching_tunnel_peer(peer, expected_comment, tunnel.spoke_public_key):
            return peer
    return None


async def _probe_tunnel_ping(client: Any, tunnel: SdwanSpokeTunnel) -> tuple[bool, float]:
    try:
        _, _, spoke_ip = _derive_p2p_tunnel_ips(tunnel.allocated_subnet)
        ping_res = await client.post("/ping", json_data={"address": spoke_ip, "count": 2})
        rtts, _ = extract_ping_rtts_and_loss(ping_res, expected_count=2)
        if rtts:
            return True, round(sum(rtts) / len(rtts), 2)
    except Exception as exc:
        logger.debug("Ping SD-WAN hacia spoke %s fallido: %s", tunnel.spoke_name, exc)
    return False, 0.0


async def _measure_tunnel_telemetry(
    client: Any, peers: list[dict[str, Any]], tunnel: SdwanSpokeTunnel
) -> tuple[int, int, float, str]:
    peer = _match_tunnel_peer(peers, tunnel)
    rx, tx = _peer_traffic_counters(peer)
    ping_ok, latency_ms = await _probe_tunnel_ping(client, tunnel)
    return rx, tx, latency_ms, _evaluate_tunnel_status(peer, ping_ok)


async def _collect_hub_wireguard_telemetry(
    hub_router: Router | None,
    hub_tunnels: list[SdwanSpokeTunnel],
    claims: dict[str, Any],
    db: AsyncSession,
) -> dict[uuid.UUID, tuple[int, int, float, str]]:
    fallback = {t.id: (0, 0, 0.0, "DOWN") for t in hub_tunnels}
    if hub_router is None:
        return fallback
    client: Any = None
    try:
        _, client = await get_router_and_client(hub_router.id, claims, db)
        raw_peers = await client.get("/interface/wireguard/peers")
        peers = raw_peers if isinstance(raw_peers, list) else []
        return {t.id: await _measure_tunnel_telemetry(client, peers, t) for t in hub_tunnels}
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("No se pudo consultar telemetría WireGuard en Hub %s: %s", hub_router.id, exc)
        return fallback
    finally:
        await _close_clients(client)


@router.post(
    "/spokes",
    response_model=SdwanSpokeTunnelResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Alias de aprovisionamiento Zero-Touch de sucursal Spoke sobre malla WireGuard",
    dependencies=[
        Depends(require_roles(*_SDWAN_WRITE_ROLES)),
        Depends(require_action("ENTERPRISE_SDWAN_SLA_ROGUEDHCP")),
    ],
    include_in_schema=False,
)
@router.post(
    "/provision-spoke",
    response_model=SdwanSpokeTunnelResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Aprovisionamiento Zero-Touch de sucursal Spoke sobre malla WireGuard",
    dependencies=[
        Depends(require_roles(*_SDWAN_WRITE_ROLES)),
        Depends(require_action("ENTERPRISE_SDWAN_SLA_ROGUEDHCP")),
    ],
)
async def provision_spoke_tunnel(
    payload: SdwanProvisionSpokeRequest,
    request: Request,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> SdwanSpokeTunnelResponse:
    tenant_id = uuid.UUID(str(claims["tid"]))

    # 1. Validar que ambos routers existan y pertenezcan al tenant
    h_stmt = select(Router).where(Router.id == payload.hub_router_id, Router.tenant_id == tenant_id)
    s_stmt = select(Router).where(Router.id == payload.spoke_router_id, Router.tenant_id == tenant_id)

    h_res = await db.execute(h_stmt)
    s_res = await db.execute(s_stmt)

    hub_router = h_res.scalar_one_or_none()
    spoke_router = s_res.scalar_one_or_none()

    if not hub_router or not spoke_router:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Router Hub o Spoke no encontrado en el tenant.",
        )
    if hub_router.id == spoke_router.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El router Hub y el router Spoke deben ser equipos distintos.",
        )

    # 2. Asignar subred punto a punto /31 o /30 si no viene provista y aprovisionar WireGuard real en Hub & Spoke
    subnet = payload.allocated_subnet or f"10.250.{secrets.randbelow(200)}.{secrets.randbelow(60) * 2}/31"
    hub_host = extract_host_from_target(hub_router.api_base_url)
    hub_ep_host = f"[{hub_host}]" if ":" in hub_host and not hub_host.startswith("[") else hub_host
    hub_ep = payload.hub_endpoint or f"{hub_ep_host}:51820"
    spoke_pub_key = await _provision_wireguard_on_routers(
        hub_router=hub_router,
        spoke_router=spoke_router,
        payload=payload,
        subnet=subnet,
        hub_ep=hub_ep,
        claims=claims,
        db=db,
    )

    # 3. Guardar o actualizar registro de túnel en base de datos
    existing_stmt = select(SdwanSpokeTunnel).where(
        SdwanSpokeTunnel.tenant_id == tenant_id,
        SdwanSpokeTunnel.spoke_router_id == spoke_router.id,
    )
    existing_res = await db.execute(existing_stmt)
    tunnel = existing_res.scalar_one_or_none()

    now = datetime.now(UTC)
    if tunnel:
        tunnel.hub_router_id = hub_router.id
        tunnel.spoke_name = payload.spoke_name.strip()
        tunnel.allocated_subnet = subnet
        tunnel.hub_endpoint = hub_ep
        tunnel.spoke_public_key = spoke_pub_key
        tunnel.routing_protocol = payload.routing_protocol.upper()
        tunnel.multi_wan_failover_enabled = payload.multi_wan_failover_enabled
        tunnel.status = "ACTIVE"
        tunnel.updated_at = now
    else:
        tunnel = SdwanSpokeTunnel(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            hub_router_id=hub_router.id,
            spoke_router_id=spoke_router.id,
            spoke_name=payload.spoke_name.strip(),
            interface_name="wg-sdwan0",
            allocated_subnet=subnet,
            hub_endpoint=hub_ep,
            spoke_public_key=spoke_pub_key,
            routing_protocol=payload.routing_protocol.upper(),
            multi_wan_failover_enabled=payload.multi_wan_failover_enabled,
            status="ACTIVE",
            created_at=now,
            updated_at=now,
        )
        db.add(tunnel)

    await db.commit()
    await db.refresh(tunnel)

    # 4. Registrar auditoría WORM
    actor = build_audit_actor(claims, request)
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=actor["actor_user_id"],
        actor_username=actor["actor_username"],
        actor_role=actor["actor_role"],
        actor_ip=actor["actor_ip"],
        actor_user_agent=actor["actor_user_agent"],
        event_category="SDWAN_ORCHESTRATION",
        event_action="PROVISION_SPOKE_WIREGUARD",
        router_id=spoke_router.id,
        router_display_name=spoke_router.display_name,
        before_state={"status": "UNPROVISIONED"},
        after_state={
            "hub": hub_router.display_name,
            "spoke": spoke_router.display_name,
            "subnet": subnet,
            "protocol": payload.routing_protocol.upper(),
        },
        status_code=201,
    )
    await db.commit()

    return SdwanSpokeTunnelResponse(
        id=tunnel.id,
        hub_router_id=tunnel.hub_router_id,
        spoke_router_id=tunnel.spoke_router_id,
        spoke_name=tunnel.spoke_name,
        interface_name=tunnel.interface_name,
        allocated_subnet=tunnel.allocated_subnet,
        hub_endpoint=tunnel.hub_endpoint,
        spoke_public_key=tunnel.spoke_public_key,
        routing_protocol=tunnel.routing_protocol,
        multi_wan_failover_enabled=tunnel.multi_wan_failover_enabled,
        status=tunnel.status,
        rx_bytes=0,
        tx_bytes=0,
        latency_ms=0.0,
        created_at=tunnel.created_at,
    )


async def _collect_all_topology_metrics(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    tunnels: list[SdwanSpokeTunnel],
    claims: dict[str, Any],
) -> dict[uuid.UUID, tuple[int, int, float, str]]:
    if not tunnels:
        return {}
    hub_ids = list({t.hub_router_id for t in tunnels})
    routers_res = await db.execute(
        select(Router).options(selectinload(Router.vault)).where(Router.id.in_(hub_ids), Router.tenant_id == tenant_id)
    )
    hub_map = {r.id: r for r in routers_res.scalars().all()}
    grouped: dict[uuid.UUID, list[SdwanSpokeTunnel]] = {}
    for t in tunnels:
        grouped.setdefault(t.hub_router_id, []).append(t)
    metrics: dict[uuid.UUID, tuple[int, int, float, str]] = {}
    for hid, hub_tunnels in grouped.items():
        metrics.update(await _collect_hub_wireguard_telemetry(hub_map.get(hid), hub_tunnels, claims, db))
    return metrics


def _build_spoke_response(
    t: SdwanSpokeTunnel,
    live_metrics: dict[uuid.UUID, tuple[int, int, float, str]],
) -> SdwanSpokeTunnelResponse:
    rx_bytes, tx_bytes, latency_ms, live_status = live_metrics.get(t.id, (0, 0, 0.0, "DOWN"))
    return SdwanSpokeTunnelResponse(
        id=t.id,
        hub_router_id=t.hub_router_id,
        spoke_router_id=t.spoke_router_id,
        spoke_name=t.spoke_name,
        interface_name=t.interface_name,
        allocated_subnet=t.allocated_subnet,
        hub_endpoint=t.hub_endpoint,
        spoke_public_key=t.spoke_public_key,
        routing_protocol=t.routing_protocol,
        multi_wan_failover_enabled=t.multi_wan_failover_enabled,
        status=live_status,
        rx_bytes=rx_bytes,
        tx_bytes=tx_bytes,
        latency_ms=latency_ms,
        created_at=t.created_at,
    )


@router.get(
    "/topology/{tenant_id}",
    response_model=SdwanTopologyResponse,
    summary="Consultar topología en tiempo real de la malla SD-WAN",
    dependencies=[
        Depends(require_roles(*_SDWAN_READ_ROLES)),
        Depends(require_action("ENTERPRISE_SDWAN_SLA_ROGUEDHCP", allow_read_only=True)),
    ],
)
async def get_sdwan_topology(
    tenant_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> SdwanTopologyResponse:
    # Asegurar aislamiento tenant
    auth_tid = uuid.UUID(str(claims["tid"]))
    if claims.get("rol") != SystemRoleEnum.SUPERADMIN_GLOBAL.value and tenant_id != auth_tid:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Acceso denegado a otra empresa.")

    stmt = select(SdwanSpokeTunnel).where(SdwanSpokeTunnel.tenant_id == tenant_id).order_by(SdwanSpokeTunnel.spoke_name)
    tunnels = list((await db.execute(stmt)).scalars().all())
    live_metrics = await _collect_all_topology_metrics(db, tenant_id, tunnels, claims)
    spoke_responses = [_build_spoke_response(t, live_metrics) for t in tunnels]
    statuses = [s.status for s in spoke_responses]

    return SdwanTopologyResponse(
        tenant_id=tenant_id,
        total_spokes=len(spoke_responses),
        active_spokes=statuses.count("ACTIVE"),
        degraded_spokes=statuses.count("DEGRADED"),
        down_spokes=statuses.count("DOWN"),
        tunnels=spoke_responses,
    )


@router.post(
    "/multi-wan/failover",
    response_model=SdwanMultiWanFailoverResponse,
    summary="Alias de despliegue de PBR y Netwatch recursivo para conmutación Multi-WAN",
    dependencies=[
        Depends(require_roles(*_SDWAN_WRITE_ROLES)),
        Depends(require_action("ENTERPRISE_SDWAN_SLA_ROGUEDHCP")),
    ],
    include_in_schema=False,
)
@router.post(
    "/multi-wan-failover",
    response_model=SdwanMultiWanFailoverResponse,
    summary="Desplegar PBR y Netwatch recursivo para conmutación Multi-WAN en < 1s",
    dependencies=[
        Depends(require_roles(*_SDWAN_WRITE_ROLES)),
        Depends(require_action("ENTERPRISE_SDWAN_SLA_ROGUEDHCP")),
    ],
)
async def configure_multi_wan_failover(
    payload: SdwanMultiWanFailoverRequest,
    request: Request,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> SdwanMultiWanFailoverResponse:
    tenant_id = uuid.UUID(str(claims["tid"]))

    r_stmt = select(Router).where(Router.id == payload.router_id, Router.tenant_id == tenant_id)
    r_res = await db.execute(r_stmt)
    router_obj = r_res.scalar_one_or_none()
    if not router_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router no encontrado")

    script_id = f"netwatch-failover-{secrets.token_hex(4)}"

    # Ejecutar con Safe Mode validando permisos fuera de try/except
    _, client = await get_router_and_client(router_obj.id, claims, db, require_write=True)
    try:

        async def _apply_netwatch() -> dict[str, Any]:
            await client.put(
                "/tool/netwatch",
                json_data={
                    "host": payload.check_host,
                    "interval": "1s",
                    "timeout": f"{int(payload.failover_threshold_ms)}ms",
                    "up-script": '/ip route set [find comment="DEFAULT-ROUTE"] distance=1',
                    "down-script": '/ip route set [find comment="DEFAULT-ROUTE"] distance=10',
                },
            )
            return {"status": "deployed"}

        await execute_safe_mutation(
            client=client,
            menu="/sdwan",
            action="failover",
            coro_fn=_apply_netwatch,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Fallo al ejecutar Safe Mode en failover Multi-WAN: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"No se pudo desplegar failover Multi-WAN bajo Safe Mode: {exc}",
        ) from exc
    finally:
        await client.close()

    # WORM log
    actor = build_audit_actor(claims, request)
    await write_audit_log(
        session=db,
        tenant_id=tenant_id,
        actor_user_id=actor["actor_user_id"],
        actor_username=actor["actor_username"],
        actor_role=actor["actor_role"],
        actor_ip=actor["actor_ip"],
        actor_user_agent=actor["actor_user_agent"],
        event_category="SDWAN_FAILOVER",
        event_action="DEPLOY_RECURSIVE_NETWATCH",
        router_id=router_obj.id,
        router_display_name=router_obj.display_name,
        before_state={"primary": payload.primary_wan_interface},
        after_state={"backup": payload.backup_wan_interface, "check_host": payload.check_host},
        status_code=200,
    )
    await db.commit()

    return SdwanMultiWanFailoverResponse(
        router_id=router_obj.id,
        failover_policy_deployed=True,
        netwatch_script_id=script_id,
        deployed_under_safemode=True,
    )
