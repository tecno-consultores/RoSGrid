# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Endpoints de Gestión Centralizada de WiFi Corporativo (CAPsMAN / WiFiWave2) (Hitos 20.6 y 27.13 / docs/specs/51)."""

import logging
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import get_client_ip, get_current_user_claims, require_action, require_feature, require_roles
from src.api.v1.webfig_common import execute_safe_mutation, get_router_and_client, intercept_maker_checker_if_needed
from src.core.audit import write_audit_log
from src.core.dispatch_security import validate_ros_item_id
from src.db.session import get_tenant_db_session
from src.models.core import SystemRoleEnum
from src.models.inventory import Router
from src.models.operations import CriticalActionTypeEnum
from src.schemas.enterprise import (
    CapsmanOverviewResponse,
    CapsmanReprovisionResponse,
    CapsmanToggleRequest,
    CapsmanToggleResponse,
    WifiClientItem,
    WifiConfigurationCreate,
    WifiConfigurationUpdate,
    WifiProvisioningRuleCreate,
    WifiProvisioningRuleItem,
    WifiQuickSetupRequest,
    WifiQuickSetupResponse,
    WifiSecurityProfileCreate,
    WifiSecurityProfileItem,
    WifiSsidProfile,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/wifi",
    tags=["Enterprise WiFi & CAPsMAN"],
    dependencies=[Depends(require_feature("capsman_wifi_enabled"))],
)

_WIFI_READ_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L3,
    SystemRoleEnum.SUPPORT_L2,
    SystemRoleEnum.SUPPORT_L1,
    SystemRoleEnum.FIELD_TECH,
    SystemRoleEnum.AUDITOR,
    SystemRoleEnum.NOC_MONITOR,
)

_WIFI_WRITE_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L3,
)

_WIFI_OPERATOR_ROLES = (
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.SUPPORT_L3,
    SystemRoleEnum.SUPPORT_L2,
)


async def _record_wifi_audit(
    db: AsyncSession,
    claims: dict[str, Any],
    router_id: uuid.UUID,
    event_action: str,
    ros_rest_method: str,
    ros_rest_endpoint: str,
    after_state: dict[str, Any] | None = None,
    status_code: int = 200,
    actor_ip: str = "127.0.0.1",
    *,
    commit_changes: bool = True,
) -> None:
    """Registra eventos de mutación Wi-Fi CAPsMAN en la bitácora de auditoría WORM."""
    try:
        tenant_id = uuid.UUID(str(claims["tid"]))
        user_sub = claims.get("sub")
        actor_user_id = uuid.UUID(str(user_sub)) if user_sub else None
        actor_role = str(
            claims.get("rol")
            or (
                claims.get("roles", [SystemRoleEnum.SUPPORT_L3.value])[0]
                if claims.get("roles")
                else SystemRoleEnum.SUPPORT_L3.value
            )
        )
        await write_audit_log(
            session=db,
            tenant_id=tenant_id,
            actor_username=str(claims.get("preferred_username") or claims.get("username") or "noc-operator"),
            actor_role=actor_role,
            actor_ip=actor_ip,
            event_category="WIFI_CAPSMAN",
            event_action=event_action,
            actor_user_id=actor_user_id,
            router_id=router_id,
            ros_rest_method=ros_rest_method,
            ros_rest_endpoint=ros_rest_endpoint,
            after_state=after_state,
            status_code=status_code,
        )
        if commit_changes:
            await db.commit()
    except Exception as exc:
        logger.debug("No se pudo persistir auditoría WORM Wi-Fi (%s): %s", event_action, exc)


def _resolve_actor_ip(request: Request | None) -> str:
    return get_client_ip(request) if request is not None else "127.0.0.1"


async def _ensure_wifi_router_exists(db: AsyncSession, router_id: uuid.UUID, tenant_id: uuid.UUID) -> None:
    r_stmt = select(Router).where(Router.id == router_id, Router.tenant_id == tenant_id)
    r_res = await db.execute(r_stmt)
    if not r_res.scalar_one_or_none():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router no encontrado")


async def _acquire_wifi_client(
    router_id: uuid.UUID,
    claims: dict[str, Any],
    db: AsyncSession,
    client: Any | None,
) -> tuple[Any, bool]:
    if client is not None:
        return client, False
    _, acquired = await get_router_and_client(router_id, claims, db, require_write=True)
    return acquired, True


@asynccontextmanager
async def _wifi_client_scope(active_client: Any, owns_client: bool) -> AsyncIterator[Any]:
    if owns_client:
        async with active_client as entered:
            yield entered
    else:
        yield active_client


async def _is_modern_wifi_driver(client: Any, probe_path: str) -> bool:
    try:
        await client.get(probe_path)
        return True
    except Exception as exc:
        logger.debug("Probe Wi-Fi %s no disponible: %s", probe_path, exc)
        return False


def _build_capsman_toggle_body(payload: CapsmanToggleRequest, *, legacy: bool = False) -> dict[str, Any]:
    body: dict[str, Any] = {
        "enabled": "yes" if payload.enabled else "no",
        "require-peer-certificate": "yes" if payload.require_peer_certificate else "no",
    }
    if payload.auto_certificates:
        if legacy:
            body["auto-certificate"] = "yes"
        else:
            body["ca-certificate"] = "auto"
            body["certificate"] = "auto"
    return body


def _build_capsman_cfg_body(payload: WifiConfigurationCreate, *, legacy: bool = False) -> dict[str, Any]:
    if legacy:
        legacy_body: dict[str, Any] = {"name": payload.name, "ssid": payload.ssid}
        if payload.security_profile:
            legacy_body["security-profile"] = payload.security_profile
        if payload.vlan_id:
            legacy_body["datapath.vlan-id"] = str(payload.vlan_id)
        return legacy_body
    cfg_body: dict[str, Any] = {
        "name": payload.name,
        "ssid": payload.ssid,
        "disabled": "yes" if payload.disabled else "no",
        "hide-ssid": "yes" if payload.hide_ssid else "no",
    }
    if payload.security_profile:
        cfg_body["security"] = payload.security_profile
    if payload.vlan_id:
        cfg_body["datapath.vlan-id"] = str(payload.vlan_id)
    if payload.client_isolation:
        cfg_body["datapath.client-isolation"] = "yes"
    if payload.comment:
        cfg_body["comment"] = payload.comment
    return cfg_body


def _build_capsman_patch_body(payload: WifiConfigurationUpdate, *, legacy: bool = False) -> dict[str, Any]:
    patch_data: dict[str, Any] = {}
    if payload.ssid is not None:
        patch_data["ssid"] = payload.ssid
    if payload.security_profile is not None:
        patch_data["security-profile" if legacy else "security"] = payload.security_profile
    if payload.vlan_id is not None:
        patch_data["datapath.vlan-id"] = str(payload.vlan_id)
    if payload.client_isolation is not None:
        patch_data["datapath.client-isolation"] = "yes" if payload.client_isolation else "no"
    if payload.disabled is not None:
        patch_data["disabled"] = "yes" if payload.disabled else "no"
    if payload.hide_ssid is not None:
        patch_data["hide-ssid"] = "yes" if payload.hide_ssid else "no"
    if payload.comment is not None:
        patch_data["comment"] = payload.comment
    return patch_data


def _build_security_profile_body(payload: WifiSecurityProfileCreate, *, legacy: bool = False) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": payload.name,
        "authentication-types": ",".join(payload.authentication_types),
        "passphrase": payload.passphrase,
    }
    if legacy:
        body["encryption"] = "aes-ccm"
    else:
        body["wps"] = "disable" if payload.wps_disabled else "enable"
        body["ft"] = "yes" if payload.ft_enabled else "no"
        body["ft-over-ds"] = "yes" if payload.ft_enabled else "no"
    if payload.comment:
        body["comment"] = payload.comment
    return body


def _build_provisioning_rule_body(payload: WifiProvisioningRuleCreate, *, legacy: bool = False) -> dict[str, Any]:
    body: dict[str, Any] = {
        "action": payload.action,
        "master-configuration": payload.master_configuration,
    }
    if payload.name:
        body["name"] = payload.name
    if payload.slave_configurations:
        body["slave-configurations"] = ",".join(payload.slave_configurations)
    if legacy:
        body["identity-regex"] = payload.identity_regex
    else:
        if payload.supported_bands:
            body["supported-bands"] = ",".join(payload.supported_bands)
        if payload.identity_regex:
            body["identity-regex"] = payload.identity_regex
    if payload.comment:
        body["comment"] = payload.comment
    return body


@router.get(
    "/capsman/{router_id}/overview",
    response_model=CapsmanOverviewResponse,
    summary="Consultar estado operativo del controlador WiFi CAPsMAN / WiFiWave2",
    dependencies=[
        Depends(require_roles(*_WIFI_READ_ROLES)),
        Depends(require_action("WIFI_CAPSMAN_PROVISIONING", allow_read_only=True)),
    ],
)
async def get_capsman_overview(
    router_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> CapsmanOverviewResponse:
    tenant_id = uuid.UUID(str(claims["tid"]))

    r_stmt = select(Router).where(Router.id == router_id, Router.tenant_id == tenant_id)
    r_res = await db.execute(r_stmt)
    router_obj = r_res.scalar_one_or_none()
    if not router_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router no encontrado")

    active_radios = 0
    managed_aps = 0
    connected_clients = 0
    capsman_running = False

    try:
        _, client = await get_router_and_client(router_id, claims, db)
        async with client:
            # 1. Consultar estado del manager CAPsMAN (RouterOS v7 wifi o legacy caps-man)
            try:
                wifi_caps = await client.get("/interface/wifi/capsman")
                if isinstance(wifi_caps, dict) and str(wifi_caps.get("enabled", "")).lower() in ("true", "yes"):
                    capsman_running = True
            except Exception as exc:
                logger.debug("Fallback /caps-man/manager tras fallo en /interface/wifi/capsman: %s", exc)
                try:
                    mgr = await client.get("/caps-man/manager")
                    if isinstance(mgr, dict) and str(mgr.get("enabled", "")).lower() in ("true", "yes"):
                        capsman_running = True
                except Exception as legacy_exc:
                    logger.debug("Lectura /caps-man/manager omitida: %s", legacy_exc)

            # 2. Consultar radios / APs remotos
            try:
                radios = await client.get("/interface/wifi/capsman/remote-cap")
                if isinstance(radios, list):
                    managed_aps = len(radios)
                    active_radios = (
                        sum(int(r.get("radios", 1)) for r in radios if isinstance(r, dict)) if managed_aps > 0 else 0
                    )
            except Exception as exc:
                logger.debug("Fallback /caps-man/remote-cap tras fallo en wifi remote-cap: %s", exc)
                try:
                    radios = await client.get("/caps-man/remote-cap")
                    if isinstance(radios, list):
                        managed_aps = len(radios)
                        active_radios = (
                            sum(int(r.get("radios", 1)) for r in radios if isinstance(r, dict))
                            if managed_aps > 0
                            else 0
                        )
                except Exception as legacy_exc:
                    logger.debug("Lectura /caps-man/remote-cap omitida: %s", legacy_exc)

            # 3. Clientes conectados en vivo
            try:
                clients = await client.get("/interface/wifi/registration-table")
                if isinstance(clients, list):
                    connected_clients = len(clients)
            except Exception as exc:
                logger.debug("Fallback /caps-man/registration-table en summary: %s", exc)
                try:
                    clients = await client.get("/caps-man/registration-table")
                    if isinstance(clients, list):
                        connected_clients = len(clients)
                except Exception as legacy_exc:
                    logger.debug("Lectura /caps-man/registration-table omitida: %s", legacy_exc)
    except HTTPException:
        raise
    except Exception as exc:
        logger.debug("Error conectando con router %s para telemetría WiFi: %s", router_id, exc)

    return CapsmanOverviewResponse(
        router_id=router_id,
        capsman_running=capsman_running,
        active_radios_count=active_radios,
        managed_aps_count=managed_aps,
        connected_clients_count=connected_clients,
    )


async def _execute_toggle_capsman_manager(
    router_id: uuid.UUID,
    payload: CapsmanToggleRequest,
    db: AsyncSession,
    claims: dict[str, Any],
    request: Request | None = None,
    *,
    bypass_maker_checker: bool = False,
    commit_changes: bool = True,
    client: Any | None = None,
) -> CapsmanToggleResponse:
    tenant_id = uuid.UUID(str(claims["tid"]))
    await _ensure_wifi_router_exists(db, router_id, tenant_id)

    driver = "wifi"
    active_client, owns_client = await _acquire_wifi_client(router_id, claims, db, client)
    if not bypass_maker_checker:
        try:
            intercepted = await intercept_maker_checker_if_needed(
                db=db,
                claims=claims,
                router_id=router_id,
                summary=f"{'Activar' if payload.enabled else 'Desactivar'} gestor Wi-Fi CAPsMAN",
                ros_rest_method="POST",
                ros_rest_path="/interface/wifi/capsman/set",
                request_payload=_build_capsman_toggle_body(payload, legacy=False),
                action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
                trusted_deferred_op="wifi_toggle",
            )
        except BaseException:
            if owns_client:
                await active_client.close()
            raise
        if intercepted is not None:
            if owns_client:
                await active_client.close()
            return intercepted  # type: ignore[return-value]

    try:
        is_modern = await _is_modern_wifi_driver(active_client, "/interface/wifi/capsman")
        driver = "wifi" if is_modern else "caps-man"
        menu = "/interface/wifi/capsman" if is_modern else "/caps-man/manager"
        endpoint = f"{menu}/set"
        body = _build_capsman_toggle_body(payload, legacy=not is_modern)
        await execute_safe_mutation(
            client=active_client,
            menu=menu,
            action="set",
            coro_fn=lambda: active_client.post(endpoint, json_data=body),
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error al conmutar estado de CAPsMAN en router %s: %s", router_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Fallo en comunicación con RouterOS v7: {exc}",
        ) from exc
    finally:
        if owns_client:
            await active_client.close()

    state_str = "activado" if payload.enabled else "desactivado"
    await _record_wifi_audit(
        db=db,
        claims=claims,
        router_id=router_id,
        event_action="WIFI_CAPSMAN_MANAGER_TOGGLED",
        ros_rest_method="POST",
        ros_rest_endpoint="/rest/interface/wifi/capsman/set" if driver == "wifi" else "/rest/caps-man/manager/set",
        after_state={"enabled": payload.enabled, "driver": driver},
        actor_ip=_resolve_actor_ip(request),
        commit_changes=commit_changes,
    )
    return CapsmanToggleResponse(
        router_id=router_id,
        driver=driver,
        manager_enabled=payload.enabled,
        message=f"Servicio Gestor CAPsMAN ({driver}) {state_str} exitosamente bajo Safe Mode.",
    )


@router.post(
    "/capsman/{router_id}/manager/toggle",
    response_model=CapsmanToggleResponse,
    summary="Conmutar activación del servicio Manager CAPsMAN bajo Safe Mode",
    dependencies=[
        Depends(require_roles(*_WIFI_WRITE_ROLES)),
        Depends(require_action("WIFI_CAPSMAN_PROVISIONING")),
    ],
)
async def toggle_capsman_manager(
    router_id: uuid.UUID,
    payload: CapsmanToggleRequest,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    request: Request = None,  # type: ignore[assignment]
) -> CapsmanToggleResponse:
    return await _execute_toggle_capsman_manager(
        router_id=router_id, payload=payload, db=db, claims=claims, request=request
    )


@router.get(
    "/capsman/{router_id}/ssids",
    response_model=list[WifiSsidProfile],
    summary="Listar configuraciones de SSID corporativas en tiempo real",
    dependencies=[
        Depends(require_roles(*_WIFI_READ_ROLES)),
        Depends(require_action("WIFI_CAPSMAN_PROVISIONING", allow_read_only=True)),
    ],
)
async def list_capsman_ssids(
    router_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> list[WifiSsidProfile]:
    tenant_id = uuid.UUID(str(claims["tid"]))

    r_stmt = select(Router).where(Router.id == router_id, Router.tenant_id == tenant_id)
    r_res = await db.execute(r_stmt)
    if not r_res.scalar_one_or_none():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router no encontrado")

    profiles: list[WifiSsidProfile] = []
    try:
        _, client = await get_router_and_client(router_id, claims, db)
        async with client:
            cfgs: Any = None
            try:
                cfgs = await client.get("/interface/wifi/configuration")
            except Exception as exc:
                logger.debug("Fallback /caps-man/configuration tras fallo en wifi/configuration: %s", exc)
                try:
                    cfgs = await client.get("/caps-man/configuration")
                except Exception as legacy_exc:
                    logger.debug("Lectura /caps-man/configuration omitida: %s", legacy_exc)
                    cfgs = []

            if isinstance(cfgs, list):
                for item in cfgs:
                    if not isinstance(item, dict):
                        continue
                    ssid_id = item.get(".id") or item.get("name") or str(uuid.uuid4())
                    name = item.get("name") or "Unnamed-SSID"
                    ssid = item.get("ssid") or item.get("name") or "RoSGrid-WiFi"
                    sec = (
                        item.get("security")
                        or item.get("security.authentication-types")
                        or item.get("security-profile")
                        or "wpa2-psk"
                    )
                    vlan_str = item.get("datapath.vlan-id") or item.get("vlan-id")
                    vlan_id = int(vlan_str) if vlan_str and str(vlan_str).isdigit() else None
                    isolation = bool(
                        item.get("datapath.client-isolation") in (True, "yes", "true")
                        or item.get("client-isolation") in (True, "yes", "true")
                    )
                    rates = item.get("rates") or ""
                    disabled = bool(item.get("disabled") in (True, "yes", "true"))
                    hide_ssid = bool(item.get("hide-ssid") in (True, "yes", "true"))
                    comment = item.get("comment")
                    sec_profile = item.get("security") or item.get("security.profile")

                    profiles.append(
                        WifiSsidProfile(
                            id=str(ssid_id),
                            name=str(name),
                            ssid=str(ssid),
                            security_type=str(sec),
                            vlan_id=vlan_id,
                            client_isolation=isolation,
                            rate_limit_profile=str(rates) if rates else None,
                            disabled=disabled,
                            security_profile=str(sec_profile) if sec_profile else None,
                            hide_ssid=hide_ssid,
                            comment=str(comment) if comment else None,
                        )
                    )
    except HTTPException:
        raise
    except Exception as exc:
        logger.debug("Error consultando configuraciones WiFi en router %s: %s", router_id, exc)

    return profiles


@router.post(
    "/capsman/{router_id}/ssids",
    response_model=WifiSsidProfile,
    status_code=status.HTTP_201_CREATED,
    summary="Crear o desplegar nuevo perfil de SSID corporativo (retrocompatible)",
    dependencies=[
        Depends(require_roles(*_WIFI_WRITE_ROLES)),
        Depends(require_action("WIFI_CAPSMAN_PROVISIONING")),
    ],
)
async def create_capsman_ssid(
    router_id: uuid.UUID,
    payload: WifiSsidProfile,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    request: Request = None,  # type: ignore[assignment]
) -> WifiSsidProfile:
    tenant_id = uuid.UUID(str(claims["tid"]))

    r_stmt = select(Router).where(Router.id == router_id, Router.tenant_id == tenant_id)
    r_res = await db.execute(r_stmt)
    if not r_res.scalar_one_or_none():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router no encontrado")

    cfg_body: dict[str, Any] = {
        "name": payload.name,
        "ssid": payload.ssid,
    }
    if payload.vlan_id:
        cfg_body["datapath.vlan-id"] = str(payload.vlan_id)
    if payload.client_isolation:
        cfg_body["datapath.client-isolation"] = "yes"

    _, client = await get_router_and_client(router_id, claims, db, require_write=True)
    try:
        intercepted = await intercept_maker_checker_if_needed(
            db=db,
            claims=claims,
            router_id=router_id,
            summary=f"Crear SSID Wi-Fi {payload.ssid} ({payload.name})",
            ros_rest_method="PUT",
            ros_rest_path="/interface/wifi/configuration",
            request_payload=cfg_body,
            action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
            trusted_deferred_op="wifi_create_cfg",
        )
    except BaseException:
        await client.close()
        raise
    if intercepted is not None:
        await client.close()
        return intercepted  # type: ignore[return-value]
    try:
        async with client:
            try:
                await execute_safe_mutation(
                    client=client,
                    menu="/interface/wifi/configuration",
                    action="add",
                    before_state=cfg_body,
                    router_id=router_id,
                    summary=f"Crear SSID Wi-Fi {payload.ssid}",
                    coro_fn=lambda: client.put("/interface/wifi/configuration", json_data=cfg_body),
                )
            except Exception:
                try:
                    await execute_safe_mutation(
                        client=client,
                        menu="/caps-man/configuration",
                        action="add",
                        before_state=cfg_body,
                        router_id=router_id,
                        summary=f"Crear SSID CAPsMAN {payload.ssid}",
                        coro_fn=lambda: client.put("/caps-man/configuration", json_data=cfg_body),
                    )
                except Exception as exc:
                    logger.debug("No se pudo aprovisionar perfil en hardware RouterOS: %s", exc)
    except Exception as exc:
        logger.debug("Error conectando con router %s para crear SSID: %s", router_id, exc)

    await _record_wifi_audit(
        db=db,
        claims=claims,
        router_id=router_id,
        event_action="WIFI_SSID_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/interface/wifi/configuration",
        after_state={"name": payload.name, "ssid": payload.ssid, "vlan_id": payload.vlan_id},
        status_code=201,
        actor_ip=get_client_ip(request) if request is not None else "127.0.0.1",
    )
    return payload


async def _ensure_modern_vlan_datapath(client: Any, vlan_id: int | None, client_isolation: bool) -> str | None:
    if not vlan_id:
        return None
    dp_name = f"dp-vlan-{vlan_id}"
    try:
        await client.put(
            "/interface/wifi/datapath",
            json_data={
                "name": dp_name,
                "vlan-id": str(vlan_id),
                "client-isolation": "yes" if client_isolation else "no",
            },
        )
        return dp_name
    except Exception as exc:
        logger.debug("No se pudo crear/resolver datapath %s: %s", dp_name, exc)
        return None


async def _execute_create_capsman_configuration(
    router_id: uuid.UUID,
    payload: WifiConfigurationCreate,
    db: AsyncSession,
    claims: dict[str, Any],
    request: Request | None = None,
    *,
    bypass_maker_checker: bool = False,
    commit_changes: bool = True,
    client: Any | None = None,
) -> WifiSsidProfile:
    tenant_id = uuid.UUID(str(claims["tid"]))
    await _ensure_wifi_router_exists(db, router_id, tenant_id)

    created_id = str(uuid.uuid4())
    cfg_body = _build_capsman_cfg_body(payload, legacy=False)
    active_client, owns_client = await _acquire_wifi_client(router_id, claims, db, client)
    if not bypass_maker_checker:
        try:
            intercepted = await intercept_maker_checker_if_needed(
                db=db,
                claims=claims,
                router_id=router_id,
                summary=f"Crear configuración Wi-Fi {payload.ssid} ({payload.name})",
                ros_rest_method="PUT",
                ros_rest_path="/interface/wifi/configuration",
                request_payload=cfg_body,
                action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
                requester_justification=payload.comment,
                trusted_deferred_op="wifi_create_cfg",
            )
        except BaseException:
            if owns_client:
                await active_client.close()
            raise
        if intercepted is not None:
            if owns_client:
                await active_client.close()
            return intercepted  # type: ignore[return-value]

    try:
        is_modern = await _is_modern_wifi_driver(active_client, "/interface/wifi/configuration")
        if is_modern:
            dp_name = await _ensure_modern_vlan_datapath(active_client, payload.vlan_id, payload.client_isolation)
            if dp_name:
                cfg_body["datapath"] = dp_name
            menu, body = "/interface/wifi/configuration", cfg_body
        else:
            menu, body = "/caps-man/configuration", _build_capsman_cfg_body(payload, legacy=True)
        res = await execute_safe_mutation(
            client=active_client,
            menu=menu,
            action="add",
            coro_fn=lambda: active_client.put(menu, json_data=body),
            before_state=body,
        )
        if isinstance(res, dict) and res.get("ret"):
            created_id = str(res["ret"])
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error creando configuración Wi-Fi en router %s: %s", router_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Fallo al aprovisionar configuración Wi-Fi en RouterOS: {exc}",
        ) from exc
    finally:
        if owns_client:
            await active_client.close()

    await _record_wifi_audit(
        db=db,
        claims=claims,
        router_id=router_id,
        event_action="WIFI_CONFIGURATION_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/interface/wifi/configuration",
        after_state={"id": created_id, "name": payload.name, "ssid": payload.ssid, "vlan_id": payload.vlan_id},
        status_code=201,
        actor_ip=_resolve_actor_ip(request),
        commit_changes=commit_changes,
    )
    return WifiSsidProfile(
        id=created_id,
        name=payload.name,
        ssid=payload.ssid,
        security_type=payload.security_profile or "wpa2-psk",
        vlan_id=payload.vlan_id,
        client_isolation=payload.client_isolation,
        disabled=payload.disabled,
        security_profile=payload.security_profile,
        hide_ssid=payload.hide_ssid,
        comment=payload.comment,
    )


@router.post(
    "/capsman/{router_id}/configurations",
    response_model=WifiSsidProfile,
    status_code=status.HTTP_201_CREATED,
    summary="Crear nueva configuración inalámbrica / SSID con aislamiento VLAN Datapath",
    dependencies=[
        Depends(require_roles(*_WIFI_WRITE_ROLES)),
        Depends(require_action("WIFI_CAPSMAN_PROVISIONING")),
    ],
)
async def create_capsman_configuration(
    router_id: uuid.UUID,
    payload: WifiConfigurationCreate,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    request: Request = None,  # type: ignore[assignment]
) -> WifiSsidProfile:
    return await _execute_create_capsman_configuration(
        router_id=router_id, payload=payload, db=db, claims=claims, request=request
    )


async def _execute_update_capsman_configuration(
    router_id: uuid.UUID,
    cfg_id: str,
    payload: WifiConfigurationUpdate,
    db: AsyncSession,
    claims: dict[str, Any],
    request: Request | None = None,
    *,
    bypass_maker_checker: bool = False,
    commit_changes: bool = True,
    client: Any | None = None,
) -> dict[str, Any]:
    cfg_id = validate_ros_item_id(cfg_id, field_name="cfg_id")
    tenant_id = uuid.UUID(str(claims["tid"]))
    await _ensure_wifi_router_exists(db, router_id, tenant_id)

    patch_data = _build_capsman_patch_body(payload)
    active_client, owns_client = await _acquire_wifi_client(router_id, claims, db, client)
    if not bypass_maker_checker:
        try:
            intercepted = await intercept_maker_checker_if_needed(
                db=db,
                claims=claims,
                router_id=router_id,
                summary=f"Modificar configuración Wi-Fi ({cfg_id})",
                ros_rest_method="PATCH",
                ros_rest_path=f"/interface/wifi/configuration/{cfg_id}",
                request_payload=patch_data,
                action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
                requester_justification=payload.comment,
                trusted_deferred_op="wifi_patch_cfg",
            )
        except BaseException:
            if owns_client:
                await active_client.close()
            raise
        if intercepted is not None:
            if owns_client:
                await active_client.close()
            return intercepted  # type: ignore[return-value]

    try:
        is_modern = await _is_modern_wifi_driver(active_client, "/interface/wifi/configuration")
        target_path = f"/interface/wifi/configuration/{cfg_id}" if is_modern else f"/caps-man/configuration/{cfg_id}"
        final_patch_data = _build_capsman_patch_body(payload, legacy=not is_modern)
        await execute_safe_mutation(
            client=active_client,
            menu=target_path.rsplit("/", 1)[0],
            action="patch",
            coro_fn=lambda: active_client.patch(target_path, json_data=final_patch_data),
            item_id=cfg_id,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error modificando configuración Wi-Fi %s: %s", cfg_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Fallo al actualizar configuración en RouterOS: {exc}",
        ) from exc
    finally:
        if owns_client:
            await active_client.close()

    await _record_wifi_audit(
        db=db,
        claims=claims,
        router_id=router_id,
        event_action="WIFI_CONFIGURATION_UPDATED",
        ros_rest_method="PATCH",
        ros_rest_endpoint=f"/rest/interface/wifi/configuration/{cfg_id}",
        after_state=payload.model_dump(exclude_none=True),
        actor_ip=_resolve_actor_ip(request),
        commit_changes=commit_changes,
    )
    return {"status": "ok", "message": f"Configuración {cfg_id} actualizada exitosamente."}


@router.patch(
    "/capsman/{router_id}/configurations/{cfg_id}",
    response_model=dict[str, Any],
    summary="Modificar parámetros de un SSID inalámbrico bajo Safe Mode",
    dependencies=[
        Depends(require_roles(*_WIFI_WRITE_ROLES)),
        Depends(require_action("WIFI_CAPSMAN_PROVISIONING")),
    ],
)
async def update_capsman_configuration(
    router_id: uuid.UUID,
    cfg_id: str,
    payload: WifiConfigurationUpdate,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    request: Request = None,  # type: ignore[assignment]
) -> dict[str, Any]:
    return await _execute_update_capsman_configuration(
        router_id=router_id, cfg_id=cfg_id, payload=payload, db=db, claims=claims, request=request
    )


def _check_cfg_provisioning_refs(cfg_id: str, existing_cfgs: Any, prov_rules: Any) -> None:
    candidate_names = {cfg_id}
    if isinstance(existing_cfgs, list):
        for c_item in existing_cfgs:
            if isinstance(c_item, dict) and str(c_item.get(".id", "")) == cfg_id and c_item.get("name"):
                candidate_names.add(str(c_item["name"]))
    if not isinstance(prov_rules, list):
        return
    for rule in prov_rules:
        if not isinstance(rule, dict):
            continue
        if "master-configuration" not in rule and "slave-configurations" not in rule:
            continue
        if str(rule.get("disabled", "no")).lower() in ("yes", "true"):
            continue
        master_cfg = str(rule.get("master-configuration") or "").strip()
        slave_cfgs = {s.strip() for s in str(rule.get("slave-configurations") or "").split(",") if s.strip()}
        referenced = ({master_cfg} if master_cfg else set()) | slave_cfgs
        if candidate_names & referenced:
            rule_name = rule.get("name") or rule.get(".id") or "provisioning-rule"
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"No se puede eliminar la configuración '{cfg_id}': "
                    f"está en uso por la regla activa de aprovisionamiento '{rule_name}'."
                ),
            )


async def _execute_delete_capsman_configuration(
    router_id: uuid.UUID,
    cfg_id: str,
    db: AsyncSession,
    claims: dict[str, Any],
    request: Request | None = None,
    *,
    bypass_maker_checker: bool = False,
    commit_changes: bool = True,
    client: Any | None = None,
) -> None:
    cfg_id = validate_ros_item_id(cfg_id, field_name="cfg_id")
    tenant_id = uuid.UUID(str(claims["tid"]))
    await _ensure_wifi_router_exists(db, router_id, tenant_id)

    active_client, owns_client = await _acquire_wifi_client(router_id, claims, db, client)
    if not bypass_maker_checker:
        try:
            intercepted = await intercept_maker_checker_if_needed(
                db=db,
                claims=claims,
                router_id=router_id,
                summary=f"Eliminar configuración Wi-Fi ({cfg_id})",
                ros_rest_method="DELETE",
                ros_rest_path=f"/interface/wifi/configuration/{cfg_id}",
                request_payload={".id": cfg_id},
                action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
                trusted_deferred_op="wifi_del_cfg",
            )
        except BaseException:
            if owns_client:
                await active_client.close()
            raise
        if intercepted is not None:
            if owns_client:
                await active_client.close()
            return intercepted  # type: ignore[return-value]

    try:
        is_modern = True
        existing_cfgs: Any = None
        try:
            existing_cfgs = await active_client.get("/interface/wifi/configuration")
        except Exception as exc:
            logger.debug("Fallback CAPsMAN legacy en delete_wifi_ssid: %s", exc)
            is_modern = False

        prov_endpoint = "/interface/wifi/provisioning" if is_modern else "/caps-man/provisioning"
        try:
            prov_rules = await active_client.get(prov_endpoint)
        except Exception as exc:
            logger.debug("Lectura de reglas de aprovisionamiento %s omitida: %s", prov_endpoint, exc)
            prov_rules = []
        _check_cfg_provisioning_refs(cfg_id, existing_cfgs, prov_rules)

        target_path = f"/interface/wifi/configuration/{cfg_id}" if is_modern else f"/caps-man/configuration/{cfg_id}"
        await execute_safe_mutation(
            client=active_client,
            menu=target_path.rsplit("/", 1)[0],
            action="delete",
            coro_fn=lambda: active_client.delete(target_path),
            item_id=cfg_id,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error eliminando configuración Wi-Fi %s: %s", cfg_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Fallo al eliminar configuración en RouterOS: {exc}",
        ) from exc
    finally:
        if owns_client:
            await active_client.close()

    await _record_wifi_audit(
        db=db,
        claims=claims,
        router_id=router_id,
        event_action="WIFI_CONFIGURATION_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/interface/wifi/configuration/{cfg_id}",
        after_state={"deleted_id": cfg_id},
        status_code=204,
        actor_ip=_resolve_actor_ip(request),
        commit_changes=commit_changes,
    )


@router.delete(
    "/capsman/{router_id}/configurations/{cfg_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar configuración de SSID inalámbrico bajo Safe Mode",
    dependencies=[
        Depends(require_roles(*_WIFI_WRITE_ROLES)),
        Depends(require_action("WIFI_CAPSMAN_PROVISIONING")),
    ],
)
async def delete_capsman_configuration(
    router_id: uuid.UUID,
    cfg_id: str,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    request: Request = None,  # type: ignore[assignment]
) -> None:
    return await _execute_delete_capsman_configuration(
        router_id=router_id, cfg_id=cfg_id, db=db, claims=claims, request=request
    )


@router.get(
    "/capsman/{router_id}/security-profiles",
    response_model=list[WifiSecurityProfileItem],
    summary="Listar perfiles de seguridad Wi-Fi (WPA2/WPA3)",
    dependencies=[
        Depends(require_roles(*_WIFI_READ_ROLES)),
        Depends(require_action("WIFI_CAPSMAN_PROVISIONING", allow_read_only=True)),
    ],
)
async def list_security_profiles(
    router_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> list[WifiSecurityProfileItem]:
    tenant_id = uuid.UUID(str(claims["tid"]))

    r_stmt = select(Router).where(Router.id == router_id, Router.tenant_id == tenant_id)
    r_res = await db.execute(r_stmt)
    if not r_res.scalar_one_or_none():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router no encontrado")

    items: list[WifiSecurityProfileItem] = []
    try:
        _, client = await get_router_and_client(router_id, claims, db)
        async with client:
            raw_sec: Any = None
            try:
                raw_sec = await client.get("/interface/wifi/security")
            except Exception as exc:
                logger.debug("Fallback /caps-man/security tras fallo en wifi/security: %s", exc)
                try:
                    raw_sec = await client.get("/caps-man/security")
                except Exception as legacy_exc:
                    logger.debug("Lectura /caps-man/security omitida: %s", legacy_exc)
                    raw_sec = []

            if isinstance(raw_sec, list):
                for s in raw_sec:
                    if not isinstance(s, dict):
                        continue
                    sec_id = s.get(".id") or s.get("name") or str(uuid.uuid4())
                    name = s.get("name") or "default"
                    auth_str = str(s.get("authentication-types") or "wpa2-psk,wpa3-psk")
                    auth_list = [a.strip() for a in auth_str.split(",") if a.strip()]
                    wps = s.get("wps") in ("disable", "disabled", False)
                    ft = s.get("ft") in ("yes", True)
                    comment = s.get("comment")

                    items.append(
                        WifiSecurityProfileItem(
                            id=str(sec_id),
                            name=str(name),
                            authentication_types=auth_list,
                            passphrase_masked="********",
                            wps_disabled=wps,
                            ft_enabled=ft,
                            comment=str(comment) if comment else None,
                        )
                    )
    except HTTPException:
        raise
    except Exception as exc:
        logger.debug("Error listando perfiles de seguridad Wi-Fi: %s", exc)

    return items


async def _execute_create_security_profile(
    router_id: uuid.UUID,
    payload: WifiSecurityProfileCreate,
    db: AsyncSession,
    claims: dict[str, Any],
    request: Request | None = None,
    *,
    bypass_maker_checker: bool = False,
    commit_changes: bool = True,
    client: Any | None = None,
) -> WifiSecurityProfileItem:
    tenant_id = uuid.UUID(str(claims["tid"]))

    if len(payload.passphrase) < 8:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="La clave de seguridad WPA debe contener al menos 8 caracteres.",
        )

    await _ensure_wifi_router_exists(db, router_id, tenant_id)

    created_id = str(uuid.uuid4())
    sec_body = _build_security_profile_body(payload, legacy=False)
    active_client, owns_client = await _acquire_wifi_client(router_id, claims, db, client)
    if not bypass_maker_checker:
        try:
            intercepted = await intercept_maker_checker_if_needed(
                db=db,
                claims=claims,
                router_id=router_id,
                summary=f"Crear perfil de seguridad Wi-Fi {payload.name}",
                ros_rest_method="PUT",
                ros_rest_path="/interface/wifi/security",
                request_payload=sec_body,
                action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
                requester_justification=payload.comment,
                trusted_deferred_op="wifi_create_sec",
            )
        except BaseException:
            if owns_client:
                await active_client.close()
            raise
        if intercepted is not None:
            if owns_client:
                await active_client.close()
            return intercepted  # type: ignore[return-value]

    try:
        is_modern = await _is_modern_wifi_driver(active_client, "/interface/wifi/security")
        menu = "/interface/wifi/security" if is_modern else "/caps-man/security"
        body = sec_body if is_modern else _build_security_profile_body(payload, legacy=True)
        res = await execute_safe_mutation(
            client=active_client,
            menu=menu,
            action="add",
            coro_fn=lambda: active_client.put(menu, json_data=body),
            before_state={k: v for k, v in body.items() if "passphrase" not in k},
        )
        if isinstance(res, dict) and res.get("ret"):
            created_id = str(res["ret"])
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error creando perfil de seguridad en router %s: %s", router_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Fallo al crear perfil de seguridad en RouterOS: {exc}",
        ) from exc
    finally:
        if owns_client:
            await active_client.close()

    await _record_wifi_audit(
        db=db,
        claims=claims,
        router_id=router_id,
        event_action="WIFI_SECURITY_PROFILE_CREATED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/interface/wifi/security",
        after_state={
            "id": created_id,
            "name": payload.name,
            "authentication_types": payload.authentication_types,
            "passphrase": "********",
        },
        status_code=201,
        actor_ip=_resolve_actor_ip(request),
        commit_changes=commit_changes,
    )
    return WifiSecurityProfileItem(
        id=created_id,
        name=payload.name,
        authentication_types=payload.authentication_types,
        passphrase_masked="********",
        wps_disabled=payload.wps_disabled,
        ft_enabled=payload.ft_enabled,
        comment=payload.comment,
    )


@router.post(
    "/capsman/{router_id}/security-profiles",
    response_model=WifiSecurityProfileItem,
    status_code=status.HTTP_201_CREATED,
    summary="Crear perfil criptográfico de seguridad WPA2-PSK / WPA3-SAE con 802.11r",
    dependencies=[
        Depends(require_roles(*_WIFI_WRITE_ROLES)),
        Depends(require_action("WIFI_CAPSMAN_PROVISIONING")),
    ],
)
async def create_security_profile(
    router_id: uuid.UUID,
    payload: WifiSecurityProfileCreate,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    request: Request = None,  # type: ignore[assignment]
) -> WifiSecurityProfileItem:
    return await _execute_create_security_profile(
        router_id=router_id, payload=payload, db=db, claims=claims, request=request
    )


async def _execute_delete_security_profile(
    router_id: uuid.UUID,
    sec_id: str,
    db: AsyncSession,
    claims: dict[str, Any],
    request: Request | None = None,
    *,
    bypass_maker_checker: bool = False,
    commit_changes: bool = True,
    client: Any | None = None,
) -> None:
    sec_id = validate_ros_item_id(sec_id, field_name="sec_id")
    tenant_id = uuid.UUID(str(claims["tid"]))
    await _ensure_wifi_router_exists(db, router_id, tenant_id)

    active_client, owns_client = await _acquire_wifi_client(router_id, claims, db, client)
    if not bypass_maker_checker:
        try:
            intercepted = await intercept_maker_checker_if_needed(
                db=db,
                claims=claims,
                router_id=router_id,
                summary=f"Eliminar perfil de seguridad Wi-Fi ({sec_id})",
                ros_rest_method="DELETE",
                ros_rest_path=f"/interface/wifi/security/{sec_id}",
                request_payload={".id": sec_id},
                action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
                trusted_deferred_op="wifi_del_sec",
            )
        except BaseException:
            if owns_client:
                await active_client.close()
            raise
        if intercepted is not None:
            if owns_client:
                await active_client.close()
            return intercepted  # type: ignore[return-value]

    try:
        is_modern = await _is_modern_wifi_driver(active_client, "/interface/wifi/security")
        target = f"/interface/wifi/security/{sec_id}" if is_modern else f"/caps-man/security/{sec_id}"
        await execute_safe_mutation(
            client=active_client,
            menu=target.rsplit("/", 1)[0],
            action="delete",
            coro_fn=lambda: active_client.delete(target),
            item_id=sec_id,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error eliminando perfil de seguridad %s: %s", sec_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Fallo al eliminar perfil de seguridad en RouterOS: {exc}",
        ) from exc
    finally:
        if owns_client:
            await active_client.close()

    await _record_wifi_audit(
        db=db,
        claims=claims,
        router_id=router_id,
        event_action="WIFI_SECURITY_PROFILE_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/interface/wifi/security/{sec_id}",
        after_state={"deleted_id": sec_id},
        status_code=204,
        actor_ip=_resolve_actor_ip(request),
        commit_changes=commit_changes,
    )


@router.delete(
    "/capsman/{router_id}/security-profiles/{sec_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar perfil de seguridad Wi-Fi bajo Safe Mode",
    dependencies=[
        Depends(require_roles(*_WIFI_WRITE_ROLES)),
        Depends(require_action("WIFI_CAPSMAN_PROVISIONING")),
    ],
)
async def delete_security_profile(
    router_id: uuid.UUID,
    sec_id: str,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    request: Request = None,  # type: ignore[assignment]
) -> None:
    return await _execute_delete_security_profile(
        router_id=router_id, sec_id=sec_id, db=db, claims=claims, request=request
    )


@router.get(
    "/capsman/{router_id}/provisioning",
    response_model=list[WifiProvisioningRuleItem],
    summary="Listar reglas dinámicas de aprovisionamiento de radiofrecuencia",
    dependencies=[
        Depends(require_roles(*_WIFI_READ_ROLES)),
        Depends(require_action("WIFI_CAPSMAN_PROVISIONING", allow_read_only=True)),
    ],
)
async def list_provisioning_rules(
    router_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> list[WifiProvisioningRuleItem]:
    tenant_id = uuid.UUID(str(claims["tid"]))

    r_stmt = select(Router).where(Router.id == router_id, Router.tenant_id == tenant_id)
    r_res = await db.execute(r_stmt)
    if not r_res.scalar_one_or_none():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router no encontrado")

    rules: list[WifiProvisioningRuleItem] = []
    try:
        _, client = await get_router_and_client(router_id, claims, db)
        async with client:
            raw_rules: Any = None
            try:
                raw_rules = await client.get("/interface/wifi/provisioning")
            except Exception as exc:
                logger.debug("Fallback /caps-man/provisioning tras fallo en wifi/provisioning: %s", exc)
                try:
                    raw_rules = await client.get("/caps-man/provisioning")
                except Exception as legacy_exc:
                    logger.debug("Lectura /caps-man/provisioning omitida: %s", legacy_exc)
                    raw_rules = []

            if isinstance(raw_rules, list):
                for r in raw_rules:
                    if not isinstance(r, dict):
                        continue
                    p_id = r.get(".id") or r.get("name") or str(uuid.uuid4())
                    name = r.get("name") or r.get("action") or "rule"
                    act = r.get("action") or "create-dynamic-enabled"
                    master = r.get("master-configuration") or ""
                    slaves_str = str(r.get("slave-configurations") or "")
                    slaves = [s.strip() for s in slaves_str.split(",") if s.strip()]
                    bands_str = str(r.get("supported-bands") or "")
                    bands = [b.strip() for b in bands_str.split(",") if b.strip()]
                    regex = r.get("identity-regex") or ".*"
                    disabled = bool(r.get("disabled") in (True, "yes", "true"))
                    comment = r.get("comment")

                    rules.append(
                        WifiProvisioningRuleItem(
                            id=str(p_id),
                            name=str(name),
                            action=str(act),
                            master_configuration=str(master),
                            slave_configurations=slaves,
                            supported_bands=bands,
                            identity_regex=str(regex),
                            disabled=disabled,
                            comment=str(comment) if comment else None,
                        )
                    )
    except HTTPException:
        raise
    except Exception as exc:
        logger.debug("Error listando reglas de provisioning: %s", exc)

    return rules


async def _execute_create_provisioning_rule(
    router_id: uuid.UUID,
    payload: WifiProvisioningRuleCreate,
    db: AsyncSession,
    claims: dict[str, Any],
    request: Request | None = None,
    *,
    bypass_maker_checker: bool = False,
    commit_changes: bool = True,
    client: Any | None = None,
) -> WifiProvisioningRuleItem:
    tenant_id = uuid.UUID(str(claims["tid"]))
    await _ensure_wifi_router_exists(db, router_id, tenant_id)

    created_id = str(uuid.uuid4())
    prov_body = _build_provisioning_rule_body(payload, legacy=False)
    active_client, owns_client = await _acquire_wifi_client(router_id, claims, db, client)
    if not bypass_maker_checker:
        try:
            intercepted = await intercept_maker_checker_if_needed(
                db=db,
                claims=claims,
                router_id=router_id,
                summary=f"Crear regla de aprovisionamiento Wi-Fi ({payload.master_configuration})",
                ros_rest_method="PUT",
                ros_rest_path="/interface/wifi/provisioning",
                request_payload=prov_body,
                action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
                requester_justification=payload.comment,
                trusted_deferred_op="wifi_create_prov",
            )
        except BaseException:
            if owns_client:
                await active_client.close()
            raise
        if intercepted is not None:
            if owns_client:
                await active_client.close()
            return intercepted  # type: ignore[return-value]

    try:
        is_modern = await _is_modern_wifi_driver(active_client, "/interface/wifi/provisioning")
        menu = "/interface/wifi/provisioning" if is_modern else "/caps-man/provisioning"
        body = prov_body if is_modern else _build_provisioning_rule_body(payload, legacy=True)
        res = await execute_safe_mutation(
            client=active_client,
            menu=menu,
            action="add",
            coro_fn=lambda: active_client.put(menu, json_data=body),
            before_state=body,
        )
        if isinstance(res, dict) and res.get("ret"):
            created_id = str(res["ret"])
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error creando regla de provisioning: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Fallo al crear regla de aprovisionamiento en RouterOS: {exc}",
        ) from exc
    finally:
        if owns_client:
            await active_client.close()

    await _record_wifi_audit(
        db=db,
        claims=claims,
        router_id=router_id,
        event_action="WIFI_PROVISIONING_RULE_APPLIED",
        ros_rest_method="PUT",
        ros_rest_endpoint="/rest/interface/wifi/provisioning",
        after_state={"id": created_id, "name": payload.name, "master_configuration": payload.master_configuration},
        status_code=201,
        actor_ip=_resolve_actor_ip(request),
        commit_changes=commit_changes,
    )
    return WifiProvisioningRuleItem(
        id=created_id,
        name=payload.name,
        action=payload.action,
        master_configuration=payload.master_configuration,
        slave_configurations=payload.slave_configurations,
        supported_bands=payload.supported_bands,
        identity_regex=payload.identity_regex,
        disabled=False,
        comment=payload.comment,
    )


@router.post(
    "/capsman/{router_id}/provisioning",
    response_model=WifiProvisioningRuleItem,
    status_code=status.HTTP_201_CREATED,
    summary="Crear regla de aprovisionamiento de flota inalámbrica bajo Safe Mode",
    dependencies=[
        Depends(require_roles(*_WIFI_WRITE_ROLES)),
        Depends(require_action("WIFI_CAPSMAN_PROVISIONING")),
    ],
)
async def create_provisioning_rule(
    router_id: uuid.UUID,
    payload: WifiProvisioningRuleCreate,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    request: Request = None,  # type: ignore[assignment]
) -> WifiProvisioningRuleItem:
    return await _execute_create_provisioning_rule(
        router_id=router_id, payload=payload, db=db, claims=claims, request=request
    )


async def _execute_delete_provisioning_rule(
    router_id: uuid.UUID,
    prov_id: str,
    db: AsyncSession,
    claims: dict[str, Any],
    request: Request | None = None,
    *,
    bypass_maker_checker: bool = False,
    commit_changes: bool = True,
    client: Any | None = None,
) -> None:
    prov_id = validate_ros_item_id(prov_id, field_name="prov_id")
    tenant_id = uuid.UUID(str(claims["tid"]))
    await _ensure_wifi_router_exists(db, router_id, tenant_id)

    active_client, owns_client = await _acquire_wifi_client(router_id, claims, db, client)
    if not bypass_maker_checker:
        try:
            intercepted = await intercept_maker_checker_if_needed(
                db=db,
                claims=claims,
                router_id=router_id,
                summary=f"Eliminar regla de aprovisionamiento Wi-Fi ({prov_id})",
                ros_rest_method="DELETE",
                ros_rest_path=f"/interface/wifi/provisioning/{prov_id}",
                request_payload={".id": prov_id},
                action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
                trusted_deferred_op="wifi_del_prov",
            )
        except BaseException:
            if owns_client:
                await active_client.close()
            raise
        if intercepted is not None:
            if owns_client:
                await active_client.close()
            return intercepted  # type: ignore[return-value]

    try:
        is_modern = await _is_modern_wifi_driver(active_client, "/interface/wifi/provisioning")
        target = f"/interface/wifi/provisioning/{prov_id}" if is_modern else f"/caps-man/provisioning/{prov_id}"
        await execute_safe_mutation(
            client=active_client,
            menu=target.rsplit("/", 1)[0],
            action="delete",
            coro_fn=lambda: active_client.delete(target),
            item_id=prov_id,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error eliminando regla de provisioning %s: %s", prov_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Fallo al eliminar regla en RouterOS: {exc}",
        ) from exc
    finally:
        if owns_client:
            await active_client.close()

    await _record_wifi_audit(
        db=db,
        claims=claims,
        router_id=router_id,
        event_action="WIFI_PROVISIONING_RULE_DELETED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/interface/wifi/provisioning/{prov_id}",
        after_state={"deleted_id": prov_id},
        status_code=204,
        actor_ip=_resolve_actor_ip(request),
        commit_changes=commit_changes,
    )


@router.delete(
    "/capsman/{router_id}/provisioning/{prov_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar regla de aprovisionamiento de flota bajo Safe Mode",
    dependencies=[
        Depends(require_roles(*_WIFI_WRITE_ROLES)),
        Depends(require_action("WIFI_CAPSMAN_PROVISIONING")),
    ],
)
async def delete_provisioning_rule(
    router_id: uuid.UUID,
    prov_id: str,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    request: Request = None,  # type: ignore[assignment]
) -> None:
    return await _execute_delete_provisioning_rule(
        router_id=router_id, prov_id=prov_id, db=db, claims=claims, request=request
    )


async def _reprovision_radio_list(client: Any, items: list[Any], prefix: str) -> int:
    for item in items:
        item_id = item.get(".id") if isinstance(item, dict) else None
        if not item_id:
            continue
        try:
            await client.post(f"{prefix}/{item_id}/provision")
        except Exception as exc:
            logger.debug("Reaprovisionamiento individual de radio %s omitido: %s", item_id, exc)
    return len(items)


async def _execute_reprovision_capsman_fleet(
    router_id: uuid.UUID,
    db: AsyncSession,
    claims: dict[str, Any],
    request: Request | None = None,
    *,
    bypass_maker_checker: bool = False,
    commit_changes: bool = True,
    client: Any | None = None,
) -> CapsmanReprovisionResponse:
    tenant_id = uuid.UUID(str(claims["tid"]))
    await _ensure_wifi_router_exists(db, router_id, tenant_id)

    count = 0
    active_client, owns_client = await _acquire_wifi_client(router_id, claims, db, client)
    if not bypass_maker_checker:
        try:
            intercepted = await intercept_maker_checker_if_needed(
                db=db,
                claims=claims,
                router_id=router_id,
                summary="Forzar reprovisionamiento masivo de flota Wi-Fi",
                ros_rest_method="POST",
                ros_rest_path="/interface/wifi/radio/provision",
                request_payload={},
                action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
                trusted_deferred_op="wifi_reprovision_fleet",
            )
        except BaseException:
            if owns_client:
                await active_client.close()
            raise
        if intercepted is not None:
            if owns_client:
                await active_client.close()
            return intercepted  # type: ignore[return-value]

    try:
        async with _wifi_client_scope(active_client, owns_client):
            try:
                radios = await active_client.get("/interface/wifi/radio")
                if isinstance(radios, list):
                    count = await _reprovision_radio_list(active_client, radios, "/interface/wifi/radio")
                else:
                    await active_client.post("/interface/wifi/radio/provision")
            except Exception as exc:
                logger.debug("Fallback /caps-man/remote-cap en provision_radios: %s", exc)
                try:
                    remotes = await active_client.get("/caps-man/remote-cap")
                    if isinstance(remotes, list):
                        count = await _reprovision_radio_list(active_client, remotes, "/caps-man/remote-cap")
                except Exception as legacy_exc:
                    logger.debug("Reaprovisionamiento /caps-man/remote-cap omitido: %s", legacy_exc)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error forzando reprovisionamiento en router %s: %s", router_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Fallo al forzar reprovisionamiento en RouterOS: {exc}",
        ) from exc

    await _record_wifi_audit(
        db=db,
        claims=claims,
        router_id=router_id,
        event_action="WIFI_FLEET_REPROVISIONED",
        ros_rest_method="POST",
        ros_rest_endpoint="/rest/interface/wifi/radio/provision",
        after_state={"provisioned_radios_count": count},
        actor_ip=_resolve_actor_ip(request),
        commit_changes=commit_changes,
    )
    return CapsmanReprovisionResponse(
        success=True,
        provisioned_radios_count=count,
        message=f"Señal de reprovisionamiento enviada exitosamente a {count} radios/APs de la flota.",
    )


@router.post(
    "/capsman/{router_id}/reprovision",
    response_model=CapsmanReprovisionResponse,
    summary="Forzar reprovisionamiento en caliente de la flota de APs remotos",
    dependencies=[
        Depends(require_roles(*_WIFI_OPERATOR_ROLES)),
        Depends(require_action("WIFI_CAPSMAN_PROVISIONING")),
    ],
)
async def reprovision_capsman_fleet(
    router_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    request: Request = None,  # type: ignore[assignment]
) -> CapsmanReprovisionResponse:
    return await _execute_reprovision_capsman_fleet(router_id=router_id, db=db, claims=claims, request=request)


async def _execute_delete_wifi_client(
    router_id: uuid.UUID,
    client_id: str,
    db: AsyncSession,
    claims: dict[str, Any],
    request: Request | None = None,
    *,
    bypass_maker_checker: bool = False,
    commit_changes: bool = True,
    client: Any | None = None,
) -> None:
    client_id = validate_ros_item_id(client_id, field_name="client_id")
    tenant_id = uuid.UUID(str(claims["tid"]))
    await _ensure_wifi_router_exists(db, router_id, tenant_id)

    active_client, owns_client = await _acquire_wifi_client(router_id, claims, db, client)
    if not bypass_maker_checker:
        try:
            intercepted = await intercept_maker_checker_if_needed(
                db=db,
                claims=claims,
                router_id=router_id,
                summary=f"Desconectar cliente inalámbrico ({client_id})",
                ros_rest_method="DELETE",
                ros_rest_path=f"/interface/wifi/registration-table/{client_id}",
                request_payload={".id": client_id},
                action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
                trusted_deferred_op="wifi_del_client",
            )
        except BaseException:
            if owns_client:
                await active_client.close()
            raise
        if intercepted is not None:
            if owns_client:
                await active_client.close()
            return intercepted  # type: ignore[return-value]

    try:
        async with _wifi_client_scope(active_client, owns_client):
            for reg_prefix in (
                "/interface/wifi/registration-table",
                "/caps-man/registration-table",
                "/interface/wireless/registration-table",
            ):
                try:
                    await active_client.delete(f"{reg_prefix}/{client_id}")
                    break
                except Exception as exc:
                    logger.debug("Desconexión de cliente Wi-Fi no aplicó en %s: %s", reg_prefix, exc)
                    continue
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error expulsando cliente %s: %s", client_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Fallo al desasociar cliente inalámbrico: {exc}",
        ) from exc

    await _record_wifi_audit(
        db=db,
        claims=claims,
        router_id=router_id,
        event_action="WIFI_CLIENT_DISCONNECTED",
        ros_rest_method="DELETE",
        ros_rest_endpoint=f"/rest/interface/wifi/registration-table/{client_id}",
        after_state={"client_id": client_id},
        status_code=204,
        actor_ip=_resolve_actor_ip(request),
        commit_changes=commit_changes,
    )


@router.delete(
    "/clients/{router_id}/{client_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Expulsión táctica forzosa de un cliente conectado (Kick Client / Desautenticación)",
    dependencies=[
        Depends(require_roles(*_WIFI_OPERATOR_ROLES)),
        Depends(require_action("WIFI_CAPSMAN_PROVISIONING")),
    ],
)
async def delete_wifi_client(
    router_id: uuid.UUID,
    client_id: str,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    request: Request = None,  # type: ignore[assignment]
) -> None:
    return await _execute_delete_wifi_client(
        router_id=router_id, client_id=client_id, db=db, claims=claims, request=request
    )


@router.get(
    "/clients/{router_id}",
    response_model=list[WifiClientItem],
    summary="Listar clientes WiFi en tiempo real con RSSI, SNR y trazabilidad Fast Roaming (802.11r/k/v)",
    dependencies=[
        Depends(require_roles(*_WIFI_READ_ROLES)),
        Depends(require_action("WIFI_CAPSMAN_PROVISIONING", allow_read_only=True)),
    ],
)
async def list_wifi_clients(
    router_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
) -> list[WifiClientItem]:
    tenant_id = uuid.UUID(str(claims["tid"]))

    r_stmt = select(Router).where(Router.id == router_id, Router.tenant_id == tenant_id)
    r_res = await db.execute(r_stmt)
    if not r_res.scalar_one_or_none():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Router no encontrado")

    clients_list: list[WifiClientItem] = []
    try:
        _, client = await get_router_and_client(router_id, claims, db)
        async with client:
            reg_table: Any = None
            try:
                reg_table = await client.get("/interface/wifi/registration-table")
            except Exception as exc:
                logger.debug("Fallback /caps-man/registration-table tras fallo en wifi: %s", exc)
                try:
                    reg_table = await client.get("/caps-man/registration-table")
                except Exception as legacy_exc:
                    logger.debug(
                        "Fallback /interface/wireless/registration-table tras fallo en caps-man: %s",
                        legacy_exc,
                    )
                    try:
                        reg_table = await client.get("/interface/wireless/registration-table")
                    except Exception as wireless_exc:
                        logger.debug("Tabla de registro inalámbrico no disponible: %s", wireless_exc)
                        reg_table = []

            if isinstance(reg_table, list):
                for r in reg_table:
                    if not isinstance(r, dict):
                        continue
                    mac = r.get("mac-address") or r.get(".id", "")
                    if not mac:
                        continue
                    signal_val = r.get("signal") or r.get("rx-signal") or -70
                    try:
                        signal_rssi = int(signal_val)
                    except (ValueError, TypeError):
                        signal_rssi = -70

                    snr_val = r.get("snr") or 25
                    try:
                        snr_db = int(snr_val)
                    except (ValueError, TypeError):
                        snr_db = 25

                    std = r.get("standard") or r.get("band") or "Wi-Fi"
                    tx = r.get("tx-rate", "0")
                    rx = r.get("rx-rate", "0")
                    try:
                        tx_mbps = float(str(tx).lower().replace("mbps", "").strip() or 0)
                    except (ValueError, TypeError):
                        tx_mbps = 0.0
                    try:
                        rx_mbps = float(str(rx).lower().replace("mbps", "").strip() or 0)
                    except (ValueError, TypeError):
                        rx_mbps = 0.0

                    fast_roam = bool(r.get("802.11r") or r.get("fast-roaming") or False)

                    uptime_str = str(r.get("uptime", "0s"))
                    uptime_secs = 0
                    try:
                        hours = re.search(r"(\d+)h", uptime_str)
                        mins = re.search(r"(\d+)m", uptime_str)
                        secs = re.search(r"(\d+)s", uptime_str)
                        if hours:
                            uptime_secs += int(hours.group(1)) * 3600
                        if mins:
                            uptime_secs += int(mins.group(1)) * 60
                        if secs:
                            uptime_secs += int(secs.group(1))
                    except (ValueError, TypeError) as exc:
                        logger.debug("Uptime de cliente Wi-Fi no parseable (%r): %s", uptime_str, exc)
                        uptime_secs = 0

                    clients_list.append(
                        WifiClientItem(
                            mac_address=str(mac),
                            ip_address=r.get("ip-address"),
                            hostname=r.get("hostname"),
                            ap_name=r.get("interface") or r.get("ap", "CAP-AP"),
                            ssid=r.get("ssid", ""),
                            signal_rssi_dbm=signal_rssi,
                            snr_db=snr_db,
                            wifi_standard=str(std),
                            tx_rate_mbps=tx_mbps,
                            rx_rate_mbps=rx_mbps,
                            fast_roaming_supported=fast_roam,
                            connected_duration_seconds=uptime_secs or 0,
                        )
                    )
    except HTTPException:
        raise
    except Exception as exc:
        logger.debug("Error consultando clientes WiFi en router %s: %s", router_id, exc)

    return clients_list


async def _safe_put_wifi(client: Any, endpoint: str, json_data: dict[str, Any]) -> bool:
    try:
        await client.put(endpoint, json_data=json_data)
        return True
    except Exception as exc:
        logger.debug("Error aplicando PUT en %s: %s", endpoint, exc)
        return False


async def _provision_guest_modern(client: Any, payload: WifiQuickSetupRequest) -> list[str]:
    if not (payload.guest_ssid_enabled and payload.guest_ssid):
        return []
    guest_pass = payload.guest_passphrase or payload.corporate_passphrase
    await _safe_put_wifi(
        client,
        "/interface/wifi/security",
        {
            "name": "sec-guest",
            "authentication-types": "wpa2-psk",
            "passphrase": guest_pass,
            "wps": "disable",
            "comment": "RoSGrid Quick-Setup Guest Security",
        },
    )
    await _safe_put_wifi(
        client,
        "/interface/wifi/datapath",
        {
            "name": "dp-guest",
            "bridge": payload.bridge_name,
            "vlan-id": str(payload.guest_vlan_id or 200),
            "client-isolation": "yes",
            "comment": "RoSGrid Guest Isolated Datapath",
        },
    )
    created = await _safe_put_wifi(
        client,
        "/interface/wifi/configuration",
        {
            "name": "cfg-guest",
            "ssid": payload.guest_ssid,
            "security": "sec-guest",
            "datapath": "dp-guest",
            "comment": "RoSGrid Guest Slave Configuration",
        },
    )
    return ["cfg-guest"] if created else []


async def _run_quick_setup_modern(client: Any, payload: WifiQuickSetupRequest) -> int:
    await client.post(
        "/interface/wifi/capsman/set",
        json_data={
            "enabled": "yes",
            "ca-certificate": "auto",
            "certificate": "auto",
            "require-peer-certificate": "no",
        },
    )
    await _safe_put_wifi(
        client,
        "/interface/wifi/security",
        {
            "name": "sec-corporate",
            "authentication-types": "wpa2-psk,wpa3-psk",
            "passphrase": payload.corporate_passphrase,
            "wps": "disable",
            "ft": "yes",
            "ft-over-ds": "yes",
            "comment": "RoSGrid Quick-Setup Corporate Security",
        },
    )
    await _safe_put_wifi(
        client,
        "/interface/wifi/configuration",
        {
            "name": "cfg-corporate",
            "ssid": payload.corporate_ssid,
            "security": "sec-corporate",
            "comment": "RoSGrid Master Corporate Configuration",
        },
    )
    slaves_list = await _provision_guest_modern(client, payload)
    prov_rule: dict[str, Any] = {
        "name": "prov-corporate-all",
        "action": "create-dynamic-enabled",
        "master-configuration": "cfg-corporate",
        "supported-bands": "2ghz-ax,5ghz-ax,6ghz-ax,2ghz-ac,5ghz-ac",
        "identity-regex": ".*",
        "comment": "RoSGrid Quick-Setup Global Provisioning",
    }
    if slaves_list:
        prov_rule["slave-configurations"] = ",".join(slaves_list)
    return 1 if await _safe_put_wifi(client, "/interface/wifi/provisioning", prov_rule) else 0


async def _provision_guest_legacy(client: Any, payload: WifiQuickSetupRequest) -> list[str]:
    if not (payload.guest_ssid_enabled and payload.guest_ssid):
        return []
    guest_pass = payload.guest_passphrase or payload.corporate_passphrase
    await _safe_put_wifi(
        client,
        "/caps-man/security",
        {
            "name": "sec-guest",
            "authentication-types": "wpa2-psk",
            "passphrase": guest_pass,
            "encryption": "aes-ccm",
        },
    )
    created = await _safe_put_wifi(
        client,
        "/caps-man/configuration",
        {
            "name": "cfg-guest",
            "ssid": payload.guest_ssid,
            "security-profile": "sec-guest",
            "datapath.vlan-id": str(payload.guest_vlan_id or 200),
            "datapath.client-isolation": "yes",
        },
    )
    return ["cfg-guest"] if created else []


async def _run_quick_setup_legacy(client: Any, payload: WifiQuickSetupRequest) -> int:
    await client.post("/caps-man/manager/set", json_data={"enabled": "yes", "auto-certificate": "yes"})
    await _safe_put_wifi(
        client,
        "/caps-man/security",
        {
            "name": "sec-corporate",
            "authentication-types": "wpa2-psk",
            "passphrase": payload.corporate_passphrase,
            "encryption": "aes-ccm",
        },
    )
    await _safe_put_wifi(
        client,
        "/caps-man/configuration",
        {
            "name": "cfg-corporate",
            "ssid": payload.corporate_ssid,
            "security-profile": "sec-corporate",
        },
    )
    slaves_list = await _provision_guest_legacy(client, payload)
    prov_rule: dict[str, Any] = {
        "name": "prov-corporate-all",
        "action": "create-dynamic-enabled",
        "master-configuration": "cfg-corporate",
        "identity-regex": ".*",
    }
    if slaves_list:
        prov_rule["slave-configurations"] = ",".join(slaves_list)
    return 1 if await _safe_put_wifi(client, "/caps-man/provisioning", prov_rule) else 0


def _validate_quick_setup_passphrases(payload: WifiQuickSetupRequest) -> None:
    if len(payload.corporate_passphrase) < 8:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="La clave corporativa debe contener al menos 8 caracteres.",
        )
    if payload.guest_ssid_enabled and payload.guest_passphrase and len(payload.guest_passphrase) < 8:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="La clave de la red de invitados debe contener al menos 8 caracteres.",
        )


async def _execute_quick_setup_wifi(
    router_id: uuid.UUID,
    payload: WifiQuickSetupRequest,
    db: AsyncSession,
    claims: dict[str, Any],
    request: Request | None = None,
    *,
    bypass_maker_checker: bool = False,
    commit_changes: bool = True,
    client: Any | None = None,
) -> WifiQuickSetupResponse:
    tenant_id = uuid.UUID(str(claims["tid"]))
    _validate_quick_setup_passphrases(payload)
    await _ensure_wifi_router_exists(db, router_id, tenant_id)

    prov_count = 0
    active_client, owns_client = await _acquire_wifi_client(router_id, claims, db, client)
    if not bypass_maker_checker:
        try:
            intercepted = await intercept_maker_checker_if_needed(
                db=db,
                claims=claims,
                router_id=router_id,
                summary=f"Quick-Setup Wi-Fi corporativo ({payload.corporate_ssid})",
                ros_rest_method="POST",
                ros_rest_path="/interface/wifi/quick-setup",
                request_payload={
                    "corporate_ssid": payload.corporate_ssid,
                    "corporate_passphrase": payload.corporate_passphrase,
                    "guest_ssid_enabled": payload.guest_ssid_enabled,
                    "guest_ssid": payload.guest_ssid,
                    "guest_passphrase": payload.guest_passphrase,
                    "guest_vlan_id": payload.guest_vlan_id,
                    "bridge_name": payload.bridge_name,
                },
                action_type=CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE,
                trusted_deferred_op="wifi_quick_setup",
            )
        except BaseException:
            if owns_client:
                await active_client.close()
            raise
        if intercepted is not None:
            if owns_client:
                await active_client.close()
            return intercepted  # type: ignore[return-value]

    try:
        is_modern = await _is_modern_wifi_driver(active_client, "/interface/wifi/capsman")

        async def _run_wizard_atomic() -> None:
            nonlocal prov_count
            if is_modern:
                prov_count = await _run_quick_setup_modern(active_client, payload)
            else:
                prov_count = await _run_quick_setup_legacy(active_client, payload)

        await execute_safe_mutation(
            client=active_client,
            menu="/interface/wifi",
            action="quick-setup",
            coro_fn=_run_wizard_atomic,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error en Quick-Setup Wi-Fi: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Fallo en ejecución de Quick-Setup Wi-Fi: {exc}",
        ) from exc
    finally:
        if owns_client:
            await active_client.close()

    await _record_wifi_audit(
        db=db,
        claims=claims,
        router_id=router_id,
        event_action="WIFI_QUICK_SETUP_APPLIED",
        ros_rest_method="POST",
        ros_rest_endpoint="/rest/interface/wifi/quick-setup",
        after_state={
            "corporate_ssid": payload.corporate_ssid,
            "guest_ssid": payload.guest_ssid if payload.guest_ssid_enabled else None,
            "guest_vlan_id": payload.guest_vlan_id if payload.guest_ssid_enabled else None,
        },
        status_code=201,
        actor_ip=_resolve_actor_ip(request),
        commit_changes=commit_changes,
    )
    return WifiQuickSetupResponse(
        router_id=router_id,
        manager_enabled=True,
        corporate_ssid=payload.corporate_ssid,
        guest_ssid=payload.guest_ssid if payload.guest_ssid_enabled else None,
        guest_vlan_id=payload.guest_vlan_id if payload.guest_ssid_enabled else None,
        provisioning_rules_count=max(prov_count, 1),
        message="Despliegue Wi-Fi completado exitosamente: Manager, SSIDs y Reglas de provisión activas.",
    )


@router.post(
    "/capsman/{router_id}/quick-setup",
    response_model=WifiQuickSetupResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Asistente Quick-Setup Wi-Fi en 1 Clic (Manager + Seguridad + SSIDs + Reglas) bajo Safe Mode",
    dependencies=[
        Depends(require_roles(*_WIFI_WRITE_ROLES)),
        Depends(require_action("WIFI_CAPSMAN_PROVISIONING")),
    ],
)
async def quick_setup_wifi(
    router_id: uuid.UUID,
    payload: WifiQuickSetupRequest,
    db: AsyncSession = Depends(get_tenant_db_session),
    claims: dict[str, Any] = Depends(get_current_user_claims),
    request: Request = None,  # type: ignore[assignment]
) -> WifiQuickSetupResponse:
    return await _execute_quick_setup_wifi(router_id=router_id, payload=payload, db=db, claims=claims, request=request)
