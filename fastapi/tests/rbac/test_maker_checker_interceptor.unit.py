# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

from types import SimpleNamespace
from typing import Any, cast

from src.models.core import SystemRoleEnum
from src.models.operations import CriticalActionTypeEnum
from src.rbac.checker import (
    _has_granular_router_permission,
    _normalize_critical_ros_path,
    classify_critical_mikrotik_operation,
    evaluate_role_permission,
    verify_router_access,
)
from src.rbac.policy_matrix import ALLOW, DENY, MAKER_CHECKER


def test_verify_router_access_base_deny_prevails() -> None:
    perm = SimpleNamespace(can_read=True, can_write=True, bypass_maker_checker=True)
    res = verify_router_access(SystemRoleEnum.NOC_MONITOR, False, perm, "CRITICAL_NETWORK_ACTIONS")
    assert res == DENY


def test_verify_router_access_global_roles_bypass_specific_checks() -> None:
    res = verify_router_access(SystemRoleEnum.SUPERADMIN_GLOBAL, False, None, "ROUTER_INVENTORY_CSV")
    assert res == ALLOW


def test_verify_router_access_has_all_routers() -> None:
    res = verify_router_access(SystemRoleEnum.SUPPORT_L1, True, None, "L1_OPERATIONS")
    assert res == ALLOW


def test_verify_router_access_missing_or_no_read_permission() -> None:
    assert verify_router_access(SystemRoleEnum.SUPPORT_L1, False, None, "L1_OPERATIONS") == DENY

    no_read_perm = SimpleNamespace(can_read=False, bypass_maker_checker=False)
    assert verify_router_access(SystemRoleEnum.SUPPORT_L1, False, no_read_perm, "L1_OPERATIONS") == DENY


def test_verify_router_access_maker_checker_bypass() -> None:
    perm_standard = SimpleNamespace(can_read=True, bypass_maker_checker=False)
    res1 = verify_router_access(SystemRoleEnum.SUPPORT_L2, False, perm_standard, "REBOOT_SHUTDOWN")
    assert res1 == MAKER_CHECKER

    perm_bypass = SimpleNamespace(can_read=True, bypass_maker_checker=True)
    res2 = verify_router_access(SystemRoleEnum.SUPPORT_L2, False, perm_bypass, "REBOOT_SHUTDOWN")
    assert res2 == ALLOW


def test_classify_critical_operations_reboot_shutdown() -> None:
    for path in ("/rest/system/reboot", "/rest/system/shutdown", "/rest/system/reset-configuration"):
        res = classify_critical_mikrotik_operation("POST", path)
        assert res == CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN


def test_classify_critical_operations_routing() -> None:
    # BGP path
    assert classify_critical_mikrotik_operation("POST", "/rest/routing/bgp/connection") == (
        CriticalActionTypeEnum.ROUTING_BGP_OSPF_DEFAULT_CHANGE
    )
    # Default route 0.0.0.0/0
    assert (
        classify_critical_mikrotik_operation(
            "POST", "/rest/ip/route", {"dst-address": "0.0.0.0/0", "gateway": "1.1.1.1"}
        )
        == CriticalActionTypeEnum.ROUTING_BGP_OSPF_DEFAULT_CHANGE
    )

    # Non-default route is not critical
    assert (
        classify_critical_mikrotik_operation(
            "POST", "/rest/ip/route", {"dst-address": "10.0.0.0/24", "gateway": "1.1.1.1"}
        )
        is None
    )


def test_classify_critical_operations_firewall_and_service() -> None:
    # Input chain is critical
    assert (
        classify_critical_mikrotik_operation("POST", "/rest/ip/firewall/filter", {"chain": "input", "action": "drop"})
        == CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE
    )

    # Forward chain is not critical under this signature
    assert (
        classify_critical_mikrotik_operation(
            "POST", "/rest/ip/firewall/filter", {"chain": "forward", "action": "accept"}
        )
        is None
    )

    # IP service modification (ssh, www-ssl, api)
    assert (
        classify_critical_mikrotik_operation("PATCH", "/rest/ip/service/www-ssl", {"port": "8443"})
        == CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE
    )


def test_classify_critical_operations_interfaces_and_ips() -> None:
    # Any IP address modification
    assert (
        classify_critical_mikrotik_operation("POST", "/rest/ip/address", {"address": "192.168.10.1/24"})
        == CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE
    )

    # Interface delete
    assert (
        classify_critical_mikrotik_operation("DELETE", "/rest/interface/ether1")
        == CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE
    )

    # Interface disable
    assert (
        classify_critical_mikrotik_operation("PATCH", "/rest/interface/ether1", {"disabled": "true"})
        == CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE
    )

    # Interface normal modification (comment) is not critical
    assert classify_critical_mikrotik_operation("PATCH", "/rest/interface/ether1", {"comment": "WAN link"}) is None


def test_classify_critical_operations_backup_restore_and_users() -> None:
    assert classify_critical_mikrotik_operation("POST", "/rest/system/backup/load") == (
        CriticalActionTypeEnum.BACKUP_RESTORE_OR_CUSTOM_SCRIPT
    )
    assert classify_critical_mikrotik_operation("POST", "/rest/system/script/run") == (
        CriticalActionTypeEnum.BACKUP_RESTORE_OR_CUSTOM_SCRIPT
    )
    assert classify_critical_mikrotik_operation("POST", "/rest/user/add") == (
        CriticalActionTypeEnum.ROUTER_INTERNAL_USER_CHANGE
    )


def test_classify_non_critical_operation() -> None:
    assert classify_critical_mikrotik_operation("GET", "/rest/system/resource") is None
    assert classify_critical_mikrotik_operation("PATCH", "/rest/system/identity", {"name": "Core-R1"}) is None


def test_classify_delete_patch_routes_and_firewall_empty_payload() -> None:
    """DELETE/PATCH sobre rutas y firewall filter sin discriminadores se clasifican como críticos."""
    for ep in (
        "/rest/ip/route/*1",
        "/rest/ipv6/route/*2",
    ):
        assert (
            classify_critical_mikrotik_operation("DELETE", ep) == CriticalActionTypeEnum.ROUTING_BGP_OSPF_DEFAULT_CHANGE
        )
        assert (
            classify_critical_mikrotik_operation("PATCH", ep, {})
            == CriticalActionTypeEnum.ROUTING_BGP_OSPF_DEFAULT_CHANGE
        )
    for fw_ep in (
        "/rest/ip/firewall/filter/*3",
        "/rest/ipv6/firewall/filter/*4",
    ):
        assert (
            classify_critical_mikrotik_operation("DELETE", fw_ep)
            == CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE
        )
        assert (
            classify_critical_mikrotik_operation("PATCH", fw_ep, {})
            == CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE
        )


def test_verify_router_access_enforces_granular_flags() -> None:
    """verify_router_access evalúa los 6 flags granulares de UserRouterPermission."""
    for action, flag in (
        ("REBOOT_SHUTDOWN", "can_reboot"),
        ("MANUAL_BACKUP_DIFF_GIT", "can_trigger_backup"),
        ("LIVE_DIAGNOSTICS", "can_execute_diagnostics"),
        ("WEBFIG_L2_RPC_COMMANDS", "can_execute_l2_rpc"),
        ("WEBFIG_L2_BULK_OPS", "can_bulk_edit_l2"),
        ("WEBFIG_L2_EXPORT_RSC", "can_export_l2_rsc"),
    ):
        perm = SimpleNamespace(
            can_read=True,
            can_write=True,
            can_reboot=True,
            can_trigger_backup=True,
            can_execute_diagnostics=True,
            can_execute_l2_rpc=True,
            can_bulk_edit_l2=True,
            can_export_l2_rsc=True,
            bypass_maker_checker=True,
        )
        setattr(perm, flag, False)
        assert verify_router_access(SystemRoleEnum.SUPPORT_L2, False, perm, action) == DENY

        setattr(perm, flag, True)
        assert verify_router_access(SystemRoleEnum.SUPPORT_L2, False, perm, action) == ALLOW


def test_verify_router_access_fallbacks_and_unknown_role() -> None:
    """Verifica fallbacks seguros en permission (can_read=True, bypass_maker_checker=False) y rol desconocido."""
    # Rol ausente en POLICY_MATRIX debe devolver DENY sin AttributeError sobre None
    assert evaluate_role_permission(cast(Any, "UNKNOWN_ROLE"), "L1_OPERATIONS") == DENY

    # permission sin atributo bypass_maker_checker debe hacer fallback a False (MAKER_CHECKER, nunca ALLOW)
    perm_no_bypass = SimpleNamespace(can_read=True, can_reboot=True)
    assert verify_router_access(SystemRoleEnum.SUPPORT_L2, False, perm_no_bypass, "REBOOT_SHUTDOWN") == MAKER_CHECKER

    # permission sin atributo can_read debe hacer fallback a True (no False/None)
    perm_no_can_read = SimpleNamespace(can_write_layer1=True)
    assert verify_router_access(SystemRoleEnum.SUPPORT_L1, False, perm_no_can_read, "L1_OPERATIONS") == ALLOW

    # Acción sin entrada en _ROUTER_PERMISSION_FLAGS debe permitir paso cuando can_read=True
    assert _has_granular_router_permission(SimpleNamespace(can_read=True), "SCHEDULE_MAINTENANCE") is True
    assert (
        verify_router_access(SystemRoleEnum.SUPPORT_L2, False, SimpleNamespace(can_read=True), "SCHEDULE_MAINTENANCE")
        == MAKER_CHECKER
    )

    # Flag granular con valor None debe aplicar default_val (True para LIVE_DIAGNOSTICS)
    perm_none_diag = SimpleNamespace(can_read=True, can_execute_diagnostics=None)
    assert _has_granular_router_permission(perm_none_diag, "LIVE_DIAGNOSTICS") is True
    assert verify_router_access(SystemRoleEnum.SUPPORT_L2, False, perm_none_diag, "LIVE_DIAGNOSTICS") == ALLOW


def test_classify_critical_routing_ipv6_destructive_and_discriminators() -> None:
    """Cubre POST destructivo en rutas, IPv6 ::/0, discriminadores PATCH/DELETE y /rest/import."""
    # POST destructivo en /rest/ip/route y /rest/ipv6/route
    for suffix in ("remove", "disable", "reset"):
        assert (
            classify_critical_mikrotik_operation("POST", f"/rest/ip/route/{suffix}", {".id": "*1"})
            == CriticalActionTypeEnum.ROUTING_BGP_OSPF_DEFAULT_CHANGE
        )
        assert (
            classify_critical_mikrotik_operation("POST", f"/rest/ipv6/route/{suffix}", {".id": "*2"})
            == CriticalActionTypeEnum.ROUTING_BGP_OSPF_DEFAULT_CHANGE
        )
    assert classify_critical_mikrotik_operation("POST", "/rest/ip/route/add", {"dst-address": "10.1.0.0/24"}) is None

    # Ruta por defecto IPv6 ::/0 es crítica; ruta específica en PATCH/DELETE con dst-address no lo es
    assert (
        classify_critical_mikrotik_operation("POST", "/rest/ipv6/route", {"dst-address": "::/0", "gateway": "fe80::1"})
        == CriticalActionTypeEnum.ROUTING_BGP_OSPF_DEFAULT_CHANGE
    )
    assert classify_critical_mikrotik_operation("PATCH", "/rest/ip/route/*1", {"dst-address": "10.20.0.0/16"}) is None
    assert (
        classify_critical_mikrotik_operation("DELETE", "/rest/ipv6/route/*2", {"dst-address": "2001:db8::/32"}) is None
    )
    assert classify_critical_mikrotik_operation("GET", "/rest/ip/route", {}) is None

    # Firewall filter con chain distinto de input en PATCH/DELETE no es crítico
    assert classify_critical_mikrotik_operation("PATCH", "/rest/ip/firewall/filter/*3", {"chain": "forward"}) is None
    assert classify_critical_mikrotik_operation("DELETE", "/rest/ipv6/firewall/filter/*4", {"chain": "output"}) is None
    assert classify_critical_mikrotik_operation("GET", "/rest/ip/firewall/filter", {}) is None

    # Interfaz disabled booleano True vs False, y "yes"
    assert (
        classify_critical_mikrotik_operation("PATCH", "/rest/interface/ether1", {"disabled": True})
        == CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE
    )
    assert (
        classify_critical_mikrotik_operation("PATCH", "/rest/interface/ether1", {"disabled": "yes"})
        == CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE
    )
    assert classify_critical_mikrotik_operation("PATCH", "/rest/interface/ether1", {"disabled": False}) is None

    # /rest/import exacto
    assert (
        classify_critical_mikrotik_operation("POST", "/rest/import", {"file-name": "backup.rsc"})
        == CriticalActionTypeEnum.BACKUP_RESTORE_OR_CUSTOM_SCRIPT
    )


def test_normalize_critical_ros_path_edge_cases() -> None:
    """Verifica normalización de rutas con query, fragmentos múltiples, backslashes, // y prefijo /rest/."""
    assert _normalize_critical_ros_path("") == ""
    assert _normalize_critical_ros_path("   ") == ""
    assert _normalize_critical_ros_path("/rest/system/reboot/?confirm=1?b=2#sec#sub") == "/rest/system/reboot"
    assert _normalize_critical_ros_path("  \\rest\\\\system\\\\reboot///  ") == "/rest/system/reboot"
    assert _normalize_critical_ros_path("system/reboot") == "/rest/system/reboot"
    assert _normalize_critical_ros_path("/import/?verbose=yes#end") == "/rest/import"
    assert (
        classify_critical_mikrotik_operation("POST", "\\\\system\\\\reboot//?force=1#top")
        == CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN
    )
    assert (
        classify_critical_mikrotik_operation("POST", "/rest/import?a=1#b")
        == CriticalActionTypeEnum.BACKUP_RESTORE_OR_CUSTOM_SCRIPT
    )
