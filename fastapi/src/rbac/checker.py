# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import posixpath
import unicodedata
from typing import Any
from urllib.parse import unquote

from src.models.core import SystemRoleEnum
from src.models.operations import CriticalActionTypeEnum
from src.rbac.policy_matrix import ALLOW, DENY, MAKER_CHECKER, POLICY_MATRIX

_GLOBAL_ACCESS_ROLES = {
    SystemRoleEnum.SUPERADMIN_GLOBAL,
    SystemRoleEnum.TENANT_ADMIN,
    SystemRoleEnum.SUPERVISOR,
    SystemRoleEnum.INVENTORY_MANAGER,
    SystemRoleEnum.AUDITOR,
    SystemRoleEnum.NOC_MONITOR,
}


_ROUTER_PERMISSION_FLAGS: dict[str, tuple[str, bool]] = {
    "L1_OPERATIONS": ("can_write_layer1", False),
    "CONFIG_STANDARD_L1": ("can_write_layer1", False),
    "WEBFIG_L2_UNIVERSAL": ("can_write_layer2", False),
    "REBOOT_SHUTDOWN": ("can_reboot", False),
    "MANUAL_BACKUP_DIFF_GIT": ("can_trigger_backup", False),
    "RESTORE_BACKUP_CUSTOM_SCRIPT": ("can_trigger_backup", False),
    "LIVE_DIAGNOSTICS": ("can_execute_diagnostics", True),
    "WEBFIG_L2_RPC_COMMANDS": ("can_execute_l2_rpc", False),
    "WEBFIG_L2_BULK_OPS": ("can_bulk_edit_l2", False),
    "WEBFIG_L2_EXPORT_RSC": ("can_export_l2_rsc", True),
}


def _has_granular_router_permission(permission: Any, action: str) -> bool:
    """Evalúa el flag granular correspondiente en UserRouterPermission cuando está definido."""
    flag_spec = _ROUTER_PERMISSION_FLAGS.get(action)
    if not flag_spec:
        return True
    flag_attr, default_val = flag_spec
    if not hasattr(permission, flag_attr):
        return True
    raw_val = getattr(permission, flag_attr)
    return default_val if raw_val is None else bool(raw_val)


def evaluate_role_permission(role: SystemRoleEnum, action: str, overrides: dict[str, str] | None = None) -> str:
    if overrides and action in overrides:
        return overrides[action]
    return POLICY_MATRIX.get(role, {}).get(action, DENY)


def verify_router_access(
    user_role: SystemRoleEnum,
    has_all_routers: bool,
    permission: Any | None,
    action: str,
    overrides: dict[str, str] | None = None,
) -> str:
    base_policy = evaluate_role_permission(user_role, action, overrides=overrides)
    if base_policy == DENY:
        return DENY

    if user_role in _GLOBAL_ACCESS_ROLES or has_all_routers:
        return base_policy

    if permission is None or not getattr(permission, "can_read", True):
        return DENY

    if not _has_granular_router_permission(permission, action):
        return DENY

    if base_policy == MAKER_CHECKER and getattr(permission, "bypass_maker_checker", False):
        return ALLOW

    return base_policy


_DESTRUCTIVE_RPC_SUFFIXES: tuple[str, ...] = ("/remove", "/disable", "/reset")
_SYSTEM_CRITICAL_RPCS: frozenset[str] = frozenset(
    {
        "/rest/system/reboot",
        "/rest/system/shutdown",
        "/rest/system/reset-configuration",
        "/rest/system/package/update/install",
        "/rest/system/package/downgrade",
    }
)


def _is_destructive_post(method: str, path: str) -> bool:
    return method.upper() == "POST" and path.endswith(_DESTRUCTIVE_RPC_SUFFIXES)


def _check_routing_critical(method: str, path: str, payload: dict[str, Any]) -> bool:
    if path.startswith("/rest/routing/"):
        return True
    if path.startswith(("/rest/ip/route", "/rest/ipv6/route")):
        if _is_destructive_post(method, path):
            return True
        dst = str(payload.get("dst-address", ""))
        if dst in ("0.0.0.0/0", "::/0"):
            return True
        if method.upper() in ("DELETE", "PATCH") and "dst-address" not in payload:
            return True
    return False


def _check_firewall_or_service(method: str, path: str, payload: dict[str, Any]) -> bool:
    if path.startswith(("/rest/ip/firewall/filter", "/rest/ipv6/firewall/filter")):
        if _is_destructive_post(method, path):
            return True
        if payload.get("chain") == "input":
            return True
        if method.upper() in ("DELETE", "PATCH") and "chain" not in payload:
            return True
        return False
    return path.startswith("/rest/ip/service")


def _check_interface_or_ip(method: str, path: str, payload: dict[str, Any]) -> bool:
    if path.startswith(("/rest/ip/address", "/rest/ipv6/address")):
        return True
    if path.startswith("/rest/interface"):
        return (
            method.upper() == "DELETE"
            or _is_destructive_post(method, path)
            or payload.get("disabled") in ("true", "yes", True)
        )
    return False


def _normalize_critical_ros_path(ros_path: str) -> str:
    raw = unicodedata.normalize("NFKC", unquote(ros_path))
    base = raw.split("?", 1)[0].split("#", 1)[0].strip().lower().replace("\\", "/")
    while "//" in base:
        base = base.replace("//", "/")
    if not base:
        return ""
    norm = posixpath.normpath(base).rstrip("/")
    if not norm.startswith("/"):
        norm = f"/{norm}"
    if not norm.startswith("/rest/"):
        norm = f"/rest{norm}"
    return norm


def _classify_generic_destructive_post(method: str, clean_path: str) -> CriticalActionTypeEnum | None:
    if not _is_destructive_post(method, clean_path):
        return None
    if clean_path.startswith("/rest/system/"):
        if clean_path.endswith("/reset"):
            return CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN
        return CriticalActionTypeEnum.BACKUP_RESTORE_OR_CUSTOM_SCRIPT
    return CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE


def classify_critical_mikrotik_operation(
    method: str, ros_path: str, payload: dict[str, Any] | None = None
) -> CriticalActionTypeEnum | None:
    data = payload or {}
    clean_path = _normalize_critical_ros_path(ros_path)

    if clean_path in _SYSTEM_CRITICAL_RPCS:
        return CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN

    if _check_routing_critical(method, clean_path, data):
        return CriticalActionTypeEnum.ROUTING_BGP_OSPF_DEFAULT_CHANGE

    if _check_firewall_or_service(method, clean_path, data):
        return CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE

    if _check_interface_or_ip(method, clean_path, data):
        return CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE

    if clean_path in ("/rest/system/backup/load", "/rest/import") or clean_path.startswith(
        ("/rest/system/script", "/rest/system/scheduler")
    ):
        return CriticalActionTypeEnum.BACKUP_RESTORE_OR_CUSTOM_SCRIPT

    if clean_path.startswith("/rest/user"):
        return CriticalActionTypeEnum.ROUTER_INTERNAL_USER_CHANGE

    return _classify_generic_destructive_post(method, clean_path)
