# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints WebFig Capa 1: Interfaces, Óptica SFP DDM, Cable TDR, VLAN, Bridge, WireGuard y WiFi."""

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import get_current_user_claims, require_action, require_feature, require_roles
from src.api.v1.webfig_common import (
    _audit_webfig_mutation,
    cached_mikrotik_get,
    execute_safe_mutation,
    get_router_and_client,
    intercept_maker_checker_if_needed,
    invalidate_webfig_cache,
)
from src.core.dispatch_security import validate_ros_item_id
from src.db.session import get_tenant_db_session
from src.models.core import SystemRoleEnum
from src.models.operations import CriticalActionTypeEnum
from src.redis_layer.client import get_redis_client
from src.schemas.webfig_l1_net import (
    BridgeCreateRequest,
    BridgePortCreateRequest,
    BridgePortUpdateRequest,
    BridgeUpdateRequest,
    BridgeVlanCreateRequest,
    BridgeVlanUpdateRequest,
    CablePairStatus,
    CableTestResponse,
    SfpDiagnosticsResponse,
    UpdateInterfaceRequest,
    VlanCreateRequest,
    VlanUpdateRequest,
    WireGuardCreateRequest,
    WireGuardPeerCreateRequest,
    WireGuardPeerUpdateRequest,
    WireGuardUpdateRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/routers/{router_id}/webfig/interfaces", tags=["WebFig Interfaces"])


def _calculate_optical_health(rx_dbm: float | None) -> str:
    if rx_dbm is None:
        return "OPTIMAL"
    if rx_dbm >= -20.0:
        return "OPTIMAL"
    if rx_dbm >= -25.0:
        return "WARNING"
    return "CRITICAL_LOW_LIGHT"


def _parse_sfp_diagnostics(item_id: str, raw: dict[str, Any]) -> SfpDiagnosticsResponse:
    rx_val = raw.get("sfp-rx-power")
    rx_dbm = float(rx_val) if rx_val is not None else None
    tx_val = raw.get("sfp-tx-power")
    tx_dbm = float(tx_val) if tx_val is not None else None
    temp_val = raw.get("sfp-temperature")
    temp_c = float(temp_val) if temp_val is not None else None
    volt_val = raw.get("sfp-supply-voltage")
    volt_v = float(volt_val) if volt_val is not None else None
    bias_val = raw.get("sfp-tx-bias-current")
    bias_ma = float(bias_val) if bias_val is not None else None
    wave_val = raw.get("sfp-wavelength")
    wave_nm = int(wave_val) if wave_val is not None else None

    health = _calculate_optical_health(rx_dbm)
    return SfpDiagnosticsResponse(
        interface_id=item_id,
        interface_name=str(raw.get("name", item_id)),
        status=str(raw.get("status", "link-ok")),
        rate=str(raw.get("rate", "10Gbps")),
        full_duplex=raw.get("full-duplex", True) in (True, "true"),
        sfp_module_present=raw.get("sfp-module-present", True) in (True, "true"),
        sfp_vendor_name=raw.get("sfp-vendor-name"),
        sfp_part_number=raw.get("sfp-vendor-part-number"),
        sfp_wavelength_nm=wave_nm,
        sfp_temperature_c=temp_c,
        sfp_supply_voltage_v=volt_v,
        sfp_tx_bias_ma=bias_ma,
        sfp_tx_power_dbm=tx_dbm,
        sfp_rx_power_dbm=rx_dbm,
        optical_health=health,
    )


def _parse_cable_test(item_id: str, raw: dict[str, Any]) -> CableTestResponse:
    pairs = []
    for i in range(1, 5):
        st = raw.get(f"pair-{i}-status", "ok")
        len_val = raw.get(f"pair-{i}-cable-distance")
        dist = float(len_val) if len_val is not None else None
        pairs.append(CablePairStatus(pair=f"Pair {i}", status=str(st), length_meters=dist))
    return CableTestResponse(
        interface_id=item_id,
        interface_name=str(raw.get("name", item_id)),
        status=str(raw.get("status", "complete")),
        pairs=pairs,
    )


# ============================================================================
# ENDPOINTS
# ============================================================================


@router.get("", dependencies=[Depends(require_action("L1_OPERATIONS", allow_read_only=True))])
async def list_interfaces(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista todas las interfaces del router con estado de enlace y contadores."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/interface", client, refresh)


@router.patch("/{item_id}", dependencies=[Depends(require_action("L1_OPERATIONS"))])
async def update_interface(
    router_id: uuid.UUID,
    item_id: str,
    payload: UpdateInterfaceRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica MTU, comentario o estado disabled de una interfaz bajo Safe Mode o Maker-Checker."""
    item_id = validate_ros_item_id(item_id)
    patch_data = payload.model_dump(exclude_unset=True)
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Modificar interfaz ({item_id})",
        ros_rest_method="PATCH",
        ros_rest_path=f"/interface/{item_id}",
        request_payload=patch_data,
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        requester_justification=payload.comment,
        action_key="L1_OPERATIONS",
    )
    if intercepted is not None:
        return intercepted
    async with client:
        before = await client.get(f"/interface/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="interface",
            action="set",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            mutated_keys=list(patch_data.keys()),
            router_id=router_id,
            summary=f"Modificar interfaz {item_id} ({', '.join(patch_data.keys())})",
            coro_fn=lambda: client.patch(f"/interface/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/ethernet")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/vlan")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/bridge")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/wireguard")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_INTERFACE_UPDATE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/interface/{item_id}",
        before_state=before if isinstance(before, dict) else {},
        after_state=patch_data,
    )
    return res


@router.get("/ethernet", dependencies=[Depends(require_action("L1_OPERATIONS", allow_read_only=True))])
async def list_ethernet(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista interfaces físicas Ethernet, velocidades y puertos SFP."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/interface/ethernet", client, refresh)


@router.post(
    "/ethernet/{item_id}/sfp-monitor",
    response_model=SfpDiagnosticsResponse,
    dependencies=[
        Depends(require_action("LIVE_DIAGNOSTICS")),
        Depends(require_feature("sfp_ddm_telemetry_enabled")),
    ],
)
async def sfp_monitor(
    router_id: uuid.UUID,
    item_id: str,
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> SfpDiagnosticsResponse:
    """Diagnóstico óptico DDM para puertos SFP/SFP+ (potencias TX/RX en dBm y salud óptica)."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, required_perm_flag="can_execute_diagnostics")
    async with client:
        res = await client.post("/interface/ethernet/monitor", json_data={"numbers": item_id, "once": True})
        raw = res[0] if isinstance(res, list) and res else (res if isinstance(res, dict) else {})
        return _parse_sfp_diagnostics(item_id, raw)


@router.post(
    "/ethernet/{item_id}/cable-test",
    response_model=CableTestResponse,
    dependencies=[Depends(require_action("LIVE_DIAGNOSTICS"))],
)
async def cable_test(
    router_id: uuid.UUID,
    item_id: str,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.INVENTORY_MANAGER,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
            SystemRoleEnum.FIELD_TECH,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> CableTestResponse:
    """Ejecuta prueba TDR de integridad de pares de cable de cobre."""
    item_id = validate_ros_item_id(item_id)
    _, client = await get_router_and_client(router_id, claims, db, required_perm_flag="can_execute_diagnostics")
    async with client:
        res = await client.post("/interface/ethernet/cable-test", json_data={"numbers": item_id, "once": True})
        raw = res[0] if isinstance(res, list) and res else (res if isinstance(res, dict) else {})
        return _parse_cable_test(item_id, raw)


@router.get("/vlan", dependencies=[Depends(require_action("L1_OPERATIONS", allow_read_only=True))])
async def list_vlans(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista interfaces VLAN 802.1Q."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/interface/vlan", client, refresh)


@router.post("/vlan", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_action("L1_OPERATIONS"))])
async def create_vlan(
    router_id: uuid.UUID,
    payload: VlanCreateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Crea una nueva VLAN 802.1Q con protección Safe Mode o interceptación Maker-Checker."""
    body: dict[str, Any] = {"name": payload.name, "vlan-id": payload.vlan_id, "interface": payload.interface}
    if payload.mtu:
        body["mtu"] = payload.mtu
    if payload.comment:
        body["comment"] = payload.comment

    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Crear VLAN {payload.name} (ID {payload.vlan_id}) en {payload.interface}",
        ros_rest_method="PUT",
        ros_rest_path="/interface/vlan",
        request_payload=body,
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        requester_justification=payload.comment,
        action_key="CONFIG_STANDARD_L1",
    )
    if intercepted is not None:
        return intercepted

    async with client:
        res = await execute_safe_mutation(
            client=client,
            menu="interface/vlan",
            action="create",
            before_state=body,
            router_id=router_id,
            summary=f"Crear VLAN {payload.name} (ID {payload.vlan_id})",
            coro_fn=lambda: client.put("/interface/vlan", json_data=body),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/vlan")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_VLAN_CREATE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="PUT",
        ros_rest_endpoint="/interface/vlan",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/vlan/{item_id}", dependencies=[Depends(require_action("L1_OPERATIONS"))])
async def update_vlan(
    router_id: uuid.UUID,
    item_id: str,
    payload: VlanUpdateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica parámetros de una VLAN existente protegida por Safe Mode o Maker-Checker."""
    item_id = validate_ros_item_id(item_id)
    patch_data: dict[str, Any] = {}
    if payload.name:
        patch_data["name"] = payload.name
    if payload.vlan_id:
        patch_data["vlan-id"] = payload.vlan_id
    if payload.interface:
        patch_data["interface"] = payload.interface
    if payload.mtu:
        patch_data["mtu"] = payload.mtu
    if payload.disabled is not None:
        patch_data["disabled"] = payload.disabled
    if payload.comment is not None:
        patch_data["comment"] = payload.comment

    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Modificar VLAN ({item_id})",
        ros_rest_method="PATCH",
        ros_rest_path=f"/interface/vlan/{item_id}",
        request_payload=patch_data,
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        requester_justification=payload.comment,
        action_key="CONFIG_STANDARD_L1",
    )
    if intercepted is not None:
        return intercepted

    async with client:
        before = await client.get(f"/interface/vlan/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="interface/vlan",
            action="set",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            mutated_keys=list(patch_data.keys()),
            router_id=router_id,
            summary=f"Modificar VLAN ({item_id})",
            coro_fn=lambda: client.patch(f"/interface/vlan/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/vlan")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_VLAN_UPDATE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/interface/vlan/{item_id}",
        before_state=before if isinstance(before, dict) else {},
        after_state=patch_data,
    )
    return res


@router.delete("/vlan/{item_id}", dependencies=[Depends(require_action("L1_OPERATIONS"))])
async def delete_vlan(
    router_id: uuid.UUID,
    item_id: str,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Elimina una VLAN bajo Safe Mode con deshabilitación preventiva o Maker-Checker."""
    item_id = validate_ros_item_id(item_id)
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Eliminar VLAN ({item_id})",
        ros_rest_method="DELETE",
        ros_rest_path=f"/interface/vlan/{item_id}",
        request_payload={".id": item_id},
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
    )
    if intercepted is not None:
        return intercepted

    async with client:
        before = await client.get(f"/interface/vlan/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="interface/vlan",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            router_id=router_id,
            summary=f"Eliminar VLAN ({item_id})",
            coro_fn=lambda: client.delete(f"/interface/vlan/{item_id}"),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/vlan")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_VLAN_DELETE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/interface/vlan/{item_id}",
        before_state=before if isinstance(before, dict) else {},
    )
    return res


@router.get("/bridge", dependencies=[Depends(require_action("L1_OPERATIONS", allow_read_only=True))])
async def list_bridges(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista Bridges configurados."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/interface/bridge", client, refresh)


@router.post("/bridge", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_action("L1_OPERATIONS"))])
async def create_bridge(
    router_id: uuid.UUID,
    payload: BridgeCreateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Crea un nuevo Bridge bajo Safe Mode o Maker-Checker."""
    body: dict[str, Any] = {
        "name": payload.name,
        "vlan-filtering": "yes" if payload.vlan_filtering else "no",
    }
    if payload.protocol_mode:
        body["protocol-mode"] = payload.protocol_mode
    if payload.mtu:
        body["mtu"] = payload.mtu
    if payload.comment:
        body["comment"] = payload.comment

    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Crear Bridge {payload.name}",
        ros_rest_method="PUT",
        ros_rest_path="/interface/bridge",
        request_payload=body,
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        requester_justification=payload.comment,
        action_key="CONFIG_STANDARD_L1",
    )
    if intercepted is not None:
        return intercepted

    async with client:
        res = await execute_safe_mutation(
            client=client,
            menu="interface/bridge",
            action="create",
            before_state=body,
            router_id=router_id,
            summary=f"Crear Bridge {payload.name}",
            coro_fn=lambda: client.put("/interface/bridge", json_data=body),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/bridge")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_BRIDGE_CREATE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="PUT",
        ros_rest_endpoint="/interface/bridge",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/bridge/{item_id}", dependencies=[Depends(require_action("L1_OPERATIONS"))])
async def update_bridge(
    router_id: uuid.UUID,
    item_id: str,
    payload: BridgeUpdateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica parámetros de un Bridge bajo Safe Mode o Maker-Checker (ej. activar vlan-filtering)."""
    item_id = validate_ros_item_id(item_id)
    patch_data: dict[str, Any] = {}
    if payload.name:
        patch_data["name"] = payload.name
    if payload.mtu:
        patch_data["mtu"] = payload.mtu
    if payload.vlan_filtering is not None:
        patch_data["vlan-filtering"] = "yes" if payload.vlan_filtering else "no"
    if payload.protocol_mode is not None:
        patch_data["protocol-mode"] = payload.protocol_mode
    if payload.disabled is not None:
        patch_data["disabled"] = "yes" if payload.disabled else "no"
    if payload.comment is not None:
        patch_data["comment"] = payload.comment

    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Modificar Bridge ({item_id})",
        ros_rest_method="PATCH",
        ros_rest_path=f"/interface/bridge/{item_id}",
        request_payload=patch_data,
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        requester_justification=payload.comment,
        action_key="CONFIG_STANDARD_L1",
    )
    if intercepted is not None:
        return intercepted

    async with client:
        before = await client.get(f"/interface/bridge/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="interface/bridge",
            action="set",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            mutated_keys=list(patch_data.keys()),
            router_id=router_id,
            summary=f"Modificar Bridge ({item_id})",
            coro_fn=lambda: client.patch(f"/interface/bridge/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/bridge")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_BRIDGE_UPDATE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/interface/bridge/{item_id}",
        before_state=before if isinstance(before, dict) else {},
        after_state=patch_data,
    )
    return res


@router.delete("/bridge/{item_id}", dependencies=[Depends(require_action("L1_OPERATIONS"))])
async def delete_bridge(
    router_id: uuid.UUID,
    item_id: str,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Elimina una interfaz Bridge bajo Safe Mode o Maker-Checker."""
    item_id = validate_ros_item_id(item_id)
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Eliminar Bridge ({item_id})",
        ros_rest_method="DELETE",
        ros_rest_path=f"/interface/bridge/{item_id}",
        request_payload={".id": item_id},
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
    )
    if intercepted is not None:
        return intercepted

    async with client:
        before = await client.get(f"/interface/bridge/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="interface/bridge",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            router_id=router_id,
            summary=f"Eliminar Bridge ({item_id})",
            coro_fn=lambda: client.delete(f"/interface/bridge/{item_id}"),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/bridge")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_BRIDGE_DELETE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/interface/bridge/{item_id}",
        before_state=before if isinstance(before, dict) else {},
    )
    return res


@router.get("/bridge/ports", dependencies=[Depends(require_action("L1_OPERATIONS", allow_read_only=True))])
async def list_bridge_ports(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista puertos miembros de Bridges."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/interface/bridge/port", client, refresh)


@router.post(
    "/bridge/ports",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("L1_OPERATIONS"))],
)
async def create_bridge_port(
    router_id: uuid.UUID,
    payload: BridgePortCreateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Agrega un puerto a un Bridge bajo Safe Mode o Maker-Checker."""
    body: dict[str, Any] = {
        "bridge": payload.bridge,
        "interface": payload.interface,
        "pvid": payload.pvid,
        "hw": payload.hw,
    }
    if payload.frame_types:
        body["frame-types"] = payload.frame_types
    if payload.ingress_filtering is not None:
        body["ingress-filtering"] = "yes" if payload.ingress_filtering else "no"

    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Agregar puerto {payload.interface} al Bridge {payload.bridge}",
        ros_rest_method="PUT",
        ros_rest_path="/interface/bridge/port",
        request_payload=body,
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
    )
    if intercepted is not None:
        return intercepted

    async with client:
        res = await execute_safe_mutation(
            client=client,
            menu="interface/bridge/port",
            action="create",
            before_state=body,
            router_id=router_id,
            summary=f"Agregar puerto {payload.interface} al bridge {payload.bridge}",
            coro_fn=lambda: client.put("/interface/bridge/port", json_data=body),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/bridge/port")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/bridge")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_BRIDGE_PORT_CREATE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="PUT",
        ros_rest_endpoint="/interface/bridge/port",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/bridge/ports/{item_id}", dependencies=[Depends(require_action("L1_OPERATIONS"))])
async def update_bridge_port(
    router_id: uuid.UUID,
    item_id: str,
    payload: BridgePortUpdateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica opciones de un puerto miembro del Bridge (PVID, frame-types, ingress-filtering, bridge)."""
    item_id = validate_ros_item_id(item_id)
    patch_data: dict[str, Any] = {}
    if payload.bridge:
        patch_data["bridge"] = payload.bridge
    if payload.interface:
        patch_data["interface"] = payload.interface
    if payload.pvid is not None:
        patch_data["pvid"] = payload.pvid
    if payload.hw is not None:
        patch_data["hw"] = "yes" if payload.hw else "no"
    if payload.frame_types:
        patch_data["frame-types"] = payload.frame_types
    if payload.ingress_filtering is not None:
        patch_data["ingress-filtering"] = "yes" if payload.ingress_filtering else "no"
    if payload.horizon is not None:
        patch_data["horizon"] = payload.horizon
    if payload.disabled is not None:
        patch_data["disabled"] = "yes" if payload.disabled else "no"
    if payload.comment is not None:
        patch_data["comment"] = payload.comment

    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Modificar puerto de Bridge ({item_id})",
        ros_rest_method="PATCH",
        ros_rest_path=f"/interface/bridge/port/{item_id}",
        request_payload=patch_data,
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        requester_justification=payload.comment,
        action_key="CONFIG_STANDARD_L1",
    )
    if intercepted is not None:
        return intercepted

    async with client:
        before = await client.get(f"/interface/bridge/port/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="interface/bridge/port",
            action="set",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            mutated_keys=list(patch_data.keys()),
            router_id=router_id,
            summary=f"Modificar puerto de Bridge ({item_id})",
            coro_fn=lambda: client.patch(f"/interface/bridge/port/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/bridge/port")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/bridge")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_BRIDGE_PORT_UPDATE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/interface/bridge/port/{item_id}",
        before_state=before if isinstance(before, dict) else {},
        after_state=patch_data,
    )
    return res


@router.delete("/bridge/ports/{item_id}", dependencies=[Depends(require_action("L1_OPERATIONS"))])
async def delete_bridge_port(
    router_id: uuid.UUID,
    item_id: str,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Saca/desvincula un puerto miembro de un Bridge bajo Safe Mode o Maker-Checker."""
    item_id = validate_ros_item_id(item_id)
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Sacar puerto del Bridge ({item_id})",
        ros_rest_method="DELETE",
        ros_rest_path=f"/interface/bridge/port/{item_id}",
        request_payload={".id": item_id},
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
    )
    if intercepted is not None:
        return intercepted

    async with client:
        before = await client.get(f"/interface/bridge/port/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="interface/bridge/port",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            router_id=router_id,
            summary=f"Sacar puerto del Bridge ({item_id})",
            coro_fn=lambda: client.delete(f"/interface/bridge/port/{item_id}"),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/bridge/port")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/bridge")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_BRIDGE_PORT_DELETE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/interface/bridge/port/{item_id}",
        before_state=before if isinstance(before, dict) else {},
    )
    return res


@router.get("/bridge/vlans", dependencies=[Depends(require_action("L1_OPERATIONS", allow_read_only=True))])
async def list_bridge_vlans(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista tabla de VLANs del Bridge."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/interface/bridge/vlan", client, refresh)


@router.post(
    "/bridge/vlans",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("L1_OPERATIONS"))],
)
async def create_bridge_vlan(
    router_id: uuid.UUID,
    payload: BridgeVlanCreateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Crea una entrada en la tabla de VLANs del Bridge bajo Safe Mode o Maker-Checker."""
    body: dict[str, Any] = {
        "bridge": payload.bridge,
        "vlan-ids": payload.vlan_ids,
        "disabled": payload.disabled,
    }
    if payload.tagged:
        body["tagged"] = payload.tagged
    if payload.untagged:
        body["untagged"] = payload.untagged
    if payload.comment:
        body["comment"] = payload.comment

    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Crear Bridge VLAN {payload.vlan_ids} en {payload.bridge}",
        ros_rest_method="PUT",
        ros_rest_path="/interface/bridge/vlan",
        request_payload=body,
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        requester_justification=payload.comment,
        action_key="CONFIG_STANDARD_L1",
    )
    if intercepted is not None:
        return intercepted

    async with client:
        res = await execute_safe_mutation(
            client=client,
            menu="interface/bridge/vlan",
            action="create",
            before_state=body,
            router_id=router_id,
            summary=f"Crear Bridge VLAN {payload.vlan_ids} en {payload.bridge}",
            coro_fn=lambda: client.put("/interface/bridge/vlan", json_data=body),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/bridge/vlan")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/bridge")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_BRIDGE_VLAN_CREATE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="PUT",
        ros_rest_endpoint="/interface/bridge/vlan",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/bridge/vlans/{item_id}", dependencies=[Depends(require_action("L1_OPERATIONS"))])
async def update_bridge_vlan(
    router_id: uuid.UUID,
    item_id: str,
    payload: BridgeVlanUpdateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica una entrada en la tabla de VLANs del Bridge bajo Safe Mode o Maker-Checker."""
    item_id = validate_ros_item_id(item_id)
    patch_data: dict[str, Any] = {}
    if payload.bridge:
        patch_data["bridge"] = payload.bridge
    if payload.vlan_ids:
        patch_data["vlan-ids"] = payload.vlan_ids
    if payload.tagged is not None:
        patch_data["tagged"] = payload.tagged
    if payload.untagged is not None:
        patch_data["untagged"] = payload.untagged
    if payload.comment is not None:
        patch_data["comment"] = payload.comment
    if payload.disabled is not None:
        patch_data["disabled"] = payload.disabled

    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Modificar Bridge VLAN ({item_id})",
        ros_rest_method="PATCH",
        ros_rest_path=f"/interface/bridge/vlan/{item_id}",
        request_payload=patch_data,
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        requester_justification=payload.comment,
        action_key="CONFIG_STANDARD_L1",
    )
    if intercepted is not None:
        return intercepted

    async with client:
        before = await client.get(f"/interface/bridge/vlan/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="interface/bridge/vlan",
            action="set",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            mutated_keys=list(patch_data.keys()),
            router_id=router_id,
            summary=f"Modificar Bridge VLAN ({item_id})",
            coro_fn=lambda: client.patch(f"/interface/bridge/vlan/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/bridge/vlan")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/bridge")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_BRIDGE_VLAN_UPDATE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/interface/bridge/vlan/{item_id}",
        before_state=before if isinstance(before, dict) else {},
        after_state=patch_data,
    )
    return res


@router.delete("/bridge/vlans/{item_id}", dependencies=[Depends(require_action("L1_OPERATIONS"))])
async def delete_bridge_vlan(
    router_id: uuid.UUID,
    item_id: str,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Elimina una entrada de la tabla de VLANs del Bridge bajo Safe Mode o Maker-Checker."""
    item_id = validate_ros_item_id(item_id)
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Eliminar Bridge VLAN ({item_id})",
        ros_rest_method="DELETE",
        ros_rest_path=f"/interface/bridge/vlan/{item_id}",
        request_payload={".id": item_id},
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
    )
    if intercepted is not None:
        return intercepted

    async with client:
        before = await client.get(f"/interface/bridge/vlan/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="interface/bridge/vlan",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            router_id=router_id,
            summary=f"Eliminar Bridge VLAN ({item_id})",
            coro_fn=lambda: client.delete(f"/interface/bridge/vlan/{item_id}"),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/bridge/vlan")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/bridge")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_BRIDGE_VLAN_DELETE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/interface/bridge/vlan/{item_id}",
        before_state=before if isinstance(before, dict) else {},
    )
    return res


@router.get("/bridge/hosts", dependencies=[Depends(require_action("L1_OPERATIONS", allow_read_only=True))])
async def list_bridge_hosts(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista tabla FDB de direcciones MAC aprendidas en los Bridges."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/interface/bridge/host", client, refresh)


@router.get("/wireguard", dependencies=[Depends(require_action("L1_OPERATIONS", allow_read_only=True))])
async def list_wireguard(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista interfaces túnel WireGuard."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/interface/wireguard", client, refresh)


@router.post(
    "/wireguard",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("L1_OPERATIONS"))],
)
async def create_wireguard(
    router_id: uuid.UUID,
    payload: WireGuardCreateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Crea una interfaz túnel WireGuard bajo Safe Mode o Maker-Checker."""
    body: dict[str, Any] = {"name": payload.name, "listen-port": payload.listen_port}
    if payload.mtu:
        body["mtu"] = payload.mtu
    if payload.comment:
        body["comment"] = payload.comment

    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Crear interfaz WireGuard {payload.name} (puerto {payload.listen_port})",
        ros_rest_method="PUT",
        ros_rest_path="/interface/wireguard",
        request_payload=body,
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        requester_justification=payload.comment,
        action_key="CONFIG_STANDARD_L1",
    )
    if intercepted is not None:
        return intercepted

    async with client:
        res = await execute_safe_mutation(
            client=client,
            menu="interface/wireguard",
            action="create",
            before_state=body,
            router_id=router_id,
            summary=f"Crear interfaz WireGuard {payload.name} (puerto {payload.listen_port})",
            coro_fn=lambda: client.put("/interface/wireguard", json_data=body),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/wireguard")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_WIREGUARD_CREATE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="PUT",
        ros_rest_endpoint="/interface/wireguard",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/wireguard/{item_id}", dependencies=[Depends(require_action("L1_OPERATIONS"))])
async def update_wireguard(
    router_id: uuid.UUID,
    item_id: str,
    payload: WireGuardUpdateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica una interfaz túnel WireGuard bajo Safe Mode o Maker-Checker."""
    item_id = validate_ros_item_id(item_id)
    patch_data: dict[str, Any] = {}
    if payload.name:
        patch_data["name"] = payload.name
    if payload.listen_port is not None:
        patch_data["listen-port"] = payload.listen_port
    if payload.mtu is not None:
        patch_data["mtu"] = payload.mtu
    if payload.disabled is not None:
        patch_data["disabled"] = "yes" if payload.disabled else "no"
    if payload.comment is not None:
        patch_data["comment"] = payload.comment

    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Modificar interfaz WireGuard ({item_id})",
        ros_rest_method="PATCH",
        ros_rest_path=f"/interface/wireguard/{item_id}",
        request_payload=patch_data,
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        requester_justification=payload.comment,
        action_key="CONFIG_STANDARD_L1",
    )
    if intercepted is not None:
        return intercepted

    async with client:
        before = await client.get(f"/interface/wireguard/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="interface/wireguard",
            action="set",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            mutated_keys=list(patch_data.keys()),
            router_id=router_id,
            summary=f"Modificar interfaz WireGuard ({item_id})",
            coro_fn=lambda: client.patch(f"/interface/wireguard/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/wireguard")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_WIREGUARD_UPDATE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/interface/wireguard/{item_id}",
        before_state=before if isinstance(before, dict) else {},
        after_state=patch_data,
    )
    return res


@router.delete("/wireguard/{item_id}", dependencies=[Depends(require_action("L1_OPERATIONS"))])
async def delete_wireguard(
    router_id: uuid.UUID,
    item_id: str,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Elimina una interfaz túnel WireGuard bajo Safe Mode o Maker-Checker."""
    item_id = validate_ros_item_id(item_id)
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Eliminar interfaz túnel WireGuard ({item_id})",
        ros_rest_method="DELETE",
        ros_rest_path=f"/interface/wireguard/{item_id}",
        request_payload={".id": item_id},
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
    )
    if intercepted is not None:
        return intercepted

    async with client:
        before = await client.get(f"/interface/wireguard/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="interface/wireguard",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            router_id=router_id,
            summary=f"Eliminar interfaz túnel WireGuard ({item_id})",
            coro_fn=lambda: client.delete(f"/interface/wireguard/{item_id}"),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/wireguard")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_WIREGUARD_DELETE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/interface/wireguard/{item_id}",
        before_state=before if isinstance(before, dict) else {},
    )
    return res


@router.get("/wireguard/peers", dependencies=[Depends(require_action("L1_OPERATIONS", allow_read_only=True))])
async def list_wireguard_peers(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista Peers de WireGuard."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        return await cached_mikrotik_get(redis, tenant_id, router_id, "/interface/wireguard/peers", client, refresh)


@router.post(
    "/wireguard/peers",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_action("L1_OPERATIONS"))],
)
async def create_wireguard_peer(
    router_id: uuid.UUID,
    payload: WireGuardPeerCreateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Registra un nuevo Peer WireGuard bajo Safe Mode o Maker-Checker."""
    body: dict[str, Any] = {
        "interface": payload.interface,
        "public-key": payload.public_key,
        "allowed-address": payload.allowed_address,
    }
    if payload.endpoint_address:
        body["endpoint-address"] = payload.endpoint_address
    if payload.endpoint_port:
        body["endpoint-port"] = payload.endpoint_port
    if payload.persistent_keepalive is not None and str(payload.persistent_keepalive).strip():
        ka = str(payload.persistent_keepalive).strip()
        body["persistent-keepalive"] = f"{ka}s" if ka.isdigit() else ka
    if payload.comment:
        body["comment"] = payload.comment

    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Crear Peer WireGuard en {payload.interface} ({payload.allowed_address})",
        ros_rest_method="PUT",
        ros_rest_path="/interface/wireguard/peers",
        request_payload=body,
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        requester_justification=payload.comment,
        action_key="CONFIG_STANDARD_L1",
    )
    if intercepted is not None:
        return intercepted

    async with client:
        res = await execute_safe_mutation(
            client=client,
            menu="interface/wireguard/peers",
            action="create",
            before_state=body,
            router_id=router_id,
            summary=f"Crear Peer WireGuard en {payload.interface} ({payload.allowed_address})",
            coro_fn=lambda: client.put("/interface/wireguard/peers", json_data=body),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/wireguard/peers")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/wireguard")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_WIREGUARD_PEER_CREATE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="PUT",
        ros_rest_endpoint="/interface/wireguard/peers",
        after_state=body,
        status_code=201,
    )
    return res


@router.patch("/wireguard/peers/{item_id}", dependencies=[Depends(require_action("L1_OPERATIONS"))])
async def update_wireguard_peer(
    router_id: uuid.UUID,
    item_id: str,
    payload: WireGuardPeerUpdateRequest,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Modifica un Peer WireGuard existente bajo Safe Mode o Maker-Checker."""
    item_id = validate_ros_item_id(item_id)
    patch_data: dict[str, Any] = {}
    if payload.interface:
        patch_data["interface"] = payload.interface
    if payload.public_key:
        patch_data["public-key"] = payload.public_key
    if payload.allowed_address:
        patch_data["allowed-address"] = payload.allowed_address
    if payload.endpoint_address is not None:
        patch_data["endpoint-address"] = payload.endpoint_address
    if payload.endpoint_port is not None:
        patch_data["endpoint-port"] = payload.endpoint_port
    if payload.persistent_keepalive is not None and str(payload.persistent_keepalive).strip():
        ka = str(payload.persistent_keepalive).strip()
        patch_data["persistent-keepalive"] = f"{ka}s" if ka.isdigit() else ka
    if payload.disabled is not None:
        patch_data["disabled"] = "yes" if payload.disabled else "no"
    if payload.comment is not None:
        patch_data["comment"] = payload.comment

    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Modificar Peer WireGuard ({item_id})",
        ros_rest_method="PATCH",
        ros_rest_path=f"/interface/wireguard/peers/{item_id}",
        request_payload=patch_data,
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
        requester_justification=payload.comment,
        action_key="CONFIG_STANDARD_L1",
    )
    if intercepted is not None:
        return intercepted

    async with client:
        before = await client.get(f"/interface/wireguard/peers/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="interface/wireguard/peers",
            action="set",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            mutated_keys=list(patch_data.keys()),
            router_id=router_id,
            summary=f"Modificar Peer WireGuard ({item_id})",
            coro_fn=lambda: client.patch(f"/interface/wireguard/peers/{item_id}", json_data=patch_data),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/wireguard/peers")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/wireguard")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_WIREGUARD_PEER_UPDATE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/interface/wireguard/peers/{item_id}",
        before_state=before if isinstance(before, dict) else {},
        after_state=patch_data,
    )
    return res


@router.delete("/wireguard/peers/{item_id}", dependencies=[Depends(require_action("L1_OPERATIONS"))])
async def delete_wireguard_peer(
    router_id: uuid.UUID,
    item_id: str,
    claims: dict[str, Any] = Depends(
        require_roles(
            SystemRoleEnum.SUPERADMIN_GLOBAL,
            SystemRoleEnum.TENANT_ADMIN,
            SystemRoleEnum.SUPERVISOR,
            SystemRoleEnum.SUPPORT_L3,
            SystemRoleEnum.SUPPORT_L2,
            SystemRoleEnum.SUPPORT_L1,
        )
    ),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Elimina un Peer WireGuard bajo Safe Mode o Maker-Checker."""
    item_id = validate_ros_item_id(item_id)
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    router_obj, client = await get_router_and_client(router_id, claims, db, require_write=True)
    intercepted = await intercept_maker_checker_if_needed(
        db=db,
        claims=claims,
        router_id=router_id,
        summary=f"Eliminar Peer WireGuard ({item_id})",
        ros_rest_method="DELETE",
        ros_rest_path=f"/interface/wireguard/peers/{item_id}",
        request_payload={".id": item_id},
        action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
    )
    if intercepted is not None:
        return intercepted

    async with client:
        before = await client.get(f"/interface/wireguard/peers/{item_id}")
        res = await execute_safe_mutation(
            client=client,
            menu="interface/wireguard/peers",
            action="delete",
            item_id=item_id,
            before_state=before if isinstance(before, dict) else {},
            router_id=router_id,
            summary=f"Eliminar Peer WireGuard ({item_id})",
            coro_fn=lambda: client.delete(f"/interface/wireguard/peers/{item_id}"),
        )
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/wireguard/peers")
    await invalidate_webfig_cache(redis, tenant_id, router_id, "/interface/wireguard")
    await _audit_webfig_mutation(
        db,
        claims,
        event_action="WEBFIG_WIREGUARD_PEER_DELETE",
        router_id=router_id,
        router_display_name=getattr(router_obj, "display_name", None),
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/interface/wireguard/peers/{item_id}",
        before_state=before if isinstance(before, dict) else {},
    )
    return res


@router.get("/wifi/registration-table", dependencies=[Depends(require_action("L1_OPERATIONS", allow_read_only=True))])
async def list_wifi_registrations(
    router_id: uuid.UUID,
    refresh: bool = Query(default=False),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_tenant_db_session),
) -> Any:
    """Lista clientes/estaciones inalámbricas asociadas (soporta drivers wifiwave2 y wireless legacy)."""
    tenant_id = uuid.UUID(claims["tid"])
    redis = get_redis_client()
    _, client = await get_router_and_client(router_id, claims, db)
    async with client:
        try:
            return await cached_mikrotik_get(
                redis, tenant_id, router_id, "/interface/wifi/registration-table", client, refresh
            )
        except Exception:
            return await cached_mikrotik_get(
                redis, tenant_id, router_id, "/interface/wireless/registration-table", client, refresh
            )
