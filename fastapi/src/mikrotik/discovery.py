# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Autodescubrimiento de hardware MikroTik RouterOS v7 e inspección de configuración Syslog."""

import logging
from typing import Any

from src.mikrotik.client import MikrotikRestClient
from src.models.inventory import Router

logger = logging.getLogger(__name__)


async def _discover_identity(client: MikrotikRestClient, r: Router) -> None:
    try:
        ident_res = await client.get("/system/identity")
        if isinstance(ident_res, dict) and "name" in ident_res:
            new_ident = str(ident_res["name"]).strip()
            if new_ident:
                old_ident = r.ros_identity
                r.ros_identity = new_ident
                if old_ident and old_ident != new_ident:
                    r.display_name = new_ident
    except Exception as exc:
        logger.debug("Discovery identity error: %s", exc)


async def _discover_resource(client: MikrotikRestClient, r: Router) -> None:
    try:
        res_data = await client.get("/system/resource")
        if isinstance(res_data, dict):
            r.ros_version = res_data.get("version", r.ros_version)
            r.board_name = res_data.get("board-name", r.board_name)
            r.architecture_name = res_data.get("architecture-name", r.architecture_name)
            if not r.model_name and r.board_name:
                r.model_name = r.board_name
    except Exception as exc:
        logger.debug("Discovery resource error: %s", exc)


async def _discover_routerboard(client: MikrotikRestClient, r: Router) -> None:
    try:
        rb_data = await client.get("/system/routerboard")
        if isinstance(rb_data, dict):
            r.model_name = rb_data.get("model", r.model_name or r.board_name)
            r.firmware_version = rb_data.get("current-firmware", r.firmware_version)
            r.upgrade_firmware_version = rb_data.get("upgrade-firmware", r.upgrade_firmware_version)
            sn = rb_data.get("serial-number")
            if sn and (not r.serial_number or r.serial_number == "UNKNOWN"):
                r.serial_number = str(sn)
    except Exception as exc:
        logger.debug("Discovery routerboard error: %s", exc)


async def discover_hardware(client: MikrotikRestClient, r: Router) -> None:
    """Descubre identidad, recursos y routerboard mediante RouterOS REST API."""
    await _discover_identity(client, r)
    await _discover_resource(client, r)
    await _discover_routerboard(client, r)


def _is_valid_rosgrid_action(act: Any) -> bool:
    if not isinstance(act, dict):
        return False
    name = str(act.get("name", "")).strip().lower()
    target = str(act.get("target", "")).strip().lower()
    remote_dest = str(act.get("remote", "")).strip()
    return name == "rosgridsyslog" and target == "remote" and bool(remote_dest) and remote_dest != "0.0.0.0"


def _is_active_rosgrid_rule(rule: Any) -> bool:
    if not isinstance(rule, dict):
        return False
    act_name = str(rule.get("action", "")).strip().lower()
    disabled_val = str(rule.get("disabled", "false")).strip().lower()
    return act_name == "rosgridsyslog" and disabled_val not in ("true", "yes", "1")


def inspect_router_syslog_config(actions: Any, rules: Any = None) -> bool:
    """Evalúa determinísticamente si RouterOS v7 tiene Syslog remoto activo hacia RoSGrid.

    Criterio Canónico (Doble Candado - Espec 43):
    1. Debe existir en /system/logging/action una acción con name == 'rosgridsyslog' y target == 'remote',
       con destino 'remote' válido (distinto de '0.0.0.0' y no vacío).
    2. Debe existir en /system/logging al menos una regla activa (disabled == false) que utilice
       la acción 'rosgridsyslog'.
    3. Las configuraciones de fábrica estándar de MikroTik (acciones 'memory', 'disk', 'echo', 'remote'
       con 0.0.0.0 y sin reglas activas de RoSGrid) retornan estrictamente False.
    """
    if not isinstance(actions, list) or not isinstance(rules, list):
        return False
    return any(_is_valid_rosgrid_action(act) for act in actions) and any(
        _is_active_rosgrid_rule(rule) for rule in rules
    )
