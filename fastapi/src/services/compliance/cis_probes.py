# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Sondas REST modulares (CC <= 5) para recopilar el estado de seguridad CIS de RouterOS v7."""

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class CisRouterTelemetryState:
    """Estado de telemetría de seguridad recopilado en vivo para evaluar las 28 directivas CIS."""

    services_state: dict[str, bool] = field(
        default_factory=lambda: {"telnet": True, "ftp": True, "www": True, "api": True}
    )
    winbox_restricted: bool = False
    admin_user_disabled: bool = False
    dns_allow_remote_no: bool = False
    neighbor_discovery_restricted: bool = False
    bogon_rules_present: bool = False
    bruteforce_defense_present: bool = False
    ipsec_crypto_secure: bool = False
    ros_routerboot_updated: bool = False
    mgmt_vlan_present: bool = False
    bgp_secure: bool = False
    fasttrack_selective: bool = False
    wan_dns_blocked: bool = False
    copp_rate_limit_present: bool = False
    mgmt_vrf_present: bool = False
    ospf_auth_present: bool = False
    send_redirects_no: bool = False
    proxy_socks_disabled: bool = False
    btest_disabled: bool = False
    mac_server_restricted: bool = False
    ssh_strong_crypto: bool = False
    dhcp_snooping_active: bool = False
    snmp_v3_secure: bool = False
    syslog_audit_active: bool = False
    romon_disabled: bool = False
    encrypted_backup_scheduled: bool = False
    unreachable: bool = False
    probed_groups: set[str] = field(default_factory=set)
    reachable_responses: int = 0

    @classmethod
    def unreachable_state(cls) -> "CisRouterTelemetryState":
        """Retorna un estado fail-closed cuando el router no es alcanzable para sondeo CIS."""
        return cls(unreachable=True)


def _inspect_mgmt_service_row(s: dict[str, Any], state: CisRouterTelemetryState) -> None:
    addr = str(s.get("address", "")).strip()
    if addr and addr != "0.0.0.0/0":
        state.winbox_restricted = True
    vrf_val = str(s.get("vrf", "")).strip()
    if vrf_val and vrf_val not in ("main", "default"):
        state.mgmt_vrf_present = True


def _inspect_ip_service_row(s: dict[str, Any], state: CisRouterTelemetryState) -> None:
    name = str(s.get("name", ""))
    disabled = s.get("disabled") in (True, "true", "yes")
    if name in state.services_state:
        state.services_state[name] = not disabled
    if name in ("winbox", "ssh", "www-ssl"):
        _inspect_mgmt_service_row(s, state)


async def _probe_ip_services(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        services = await client.get("/ip/service")
        if isinstance(services, list):
            state.reachable_responses += 1
            state.probed_groups.add("ip_services")
            for s in services:
                _inspect_ip_service_row(s, state)
    except Exception as exc:
        logger.debug("Sondeo /ip/service en CIS audit: %s", exc)


async def _probe_users(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        users = await client.get("/user")
        if isinstance(users, list):
            state.reachable_responses += 1
            state.probed_groups.add("users")
            admin_active = any(
                u.get("name") == "admin" and u.get("disabled") not in (True, "true", "yes") for u in users
            )
            state.admin_user_disabled = not admin_active
    except Exception as exc:
        logger.debug("Sondeo /user en CIS audit: %s", exc)


async def _probe_dns(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        dns_cfg = await client.get("/ip/dns")
        if isinstance(dns_cfg, dict):
            state.reachable_responses += 1
            if dns_cfg:
                state.probed_groups.add("dns")
                state.dns_allow_remote_no = dns_cfg.get("allow-remote-requests") not in (True, "true", "yes")
    except Exception as exc:
        logger.debug("Sondeo /ip/dns en CIS audit: %s", exc)


async def _probe_neighbor_discovery(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        disc = await client.get("/ip/neighbor/discovery-settings")
        if isinstance(disc, dict):
            state.reachable_responses += 1
            if disc:
                state.probed_groups.add("neighbor")
            iface_list = str(disc.get("discover-interface-list", "")).lower()
            state.neighbor_discovery_restricted = iface_list in ("none", "lan", "static", "management")
    except Exception as exc:
        logger.debug("Sondeo /ip/neighbor/discovery-settings en CIS audit: %s", exc)


def _is_bruteforce_rule(comment: str, src_list: str, addr_list: str) -> bool:
    return (
        "CIS-1.8" in comment or "bruteforce" in src_list or "ssh_blacklist" in src_list or "ssh_blacklist" in addr_list
    )


def _is_bogon_filter_rule(comment: str, src_list: str) -> bool:
    return "CIS-1.7" in comment or "BOGON" in comment or "bogon" in src_list


def _is_selective_fasttrack_rule(r: dict[str, Any], comment: str) -> bool:
    if str(r.get("action", "")).lower() != "fasttrack-connection":
        return False
    return "!qos-shaped" in str(r.get("packet-mark", "")) or "CIS-2.2" in comment


def _is_wan_dns_block_rule(r: dict[str, Any], comment: str, chain: str, act: str) -> bool:
    return (
        chain == "input"
        and act in ("drop", "reject")
        and ("53" in str(r.get("dst-port", "")) or "CIS-ISP-2" in comment)
    )


def _is_copp_rule(r: dict[str, Any], comment: str, chain: str) -> bool:
    return chain == "input" and (bool(str(r.get("limit", ""))) or "COPP" in comment or "LIMIT" in comment)


def _inspect_fw_filter_row(r: dict[str, Any], state: CisRouterTelemetryState) -> None:
    comment = str(r.get("comment", "")).upper()
    src_list = str(r.get("src-address-list", "")).lower()
    addr_list = str(r.get("address-list", "")).lower()
    act = str(r.get("action", "")).lower()
    chain = str(r.get("chain", "")).lower()

    if _is_bruteforce_rule(comment, src_list, addr_list):
        state.bruteforce_defense_present = True
    if _is_bogon_filter_rule(comment, src_list):
        state.bogon_rules_present = True
    if _is_selective_fasttrack_rule(r, comment):
        state.fasttrack_selective = True
    if _is_wan_dns_block_rule(r, comment, chain, act):
        state.wan_dns_blocked = True
    if _is_copp_rule(r, comment, chain):
        state.copp_rate_limit_present = True


async def _probe_firewall_filter(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        fw_rules = await client.get("/ip/firewall/filter")
        if isinstance(fw_rules, list):
            state.reachable_responses += 1
            state.probed_groups.add("fw_filter")
            for r in fw_rules:
                _inspect_fw_filter_row(r, state)
    except Exception as exc:
        logger.debug("Sondeo /ip/firewall/filter en CIS audit: %s", exc)


def _is_raw_bogon_rule(r: dict[str, Any]) -> bool:
    comment = str(r.get("comment", "")).upper()
    src_list = str(r.get("src-address-list", "")).lower()
    return "CIS-1.7" in comment or "CIS-ISP-1" in comment or "BOGON" in comment or "bogon" in src_list


async def _probe_firewall_raw(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        raw_rules = await client.get("/ip/firewall/raw")
        if isinstance(raw_rules, list):
            state.reachable_responses += 1
            state.probed_groups.add("fw_raw")
            if any(_is_raw_bogon_rule(r) for r in raw_rules):
                state.bogon_rules_present = True
    except Exception as exc:
        logger.debug("Sondeo /ip/firewall/raw en CIS audit: %s", exc)


def _is_mgmt_vlan(v: dict[str, Any]) -> bool:
    vname = str(v.get("name", "")).lower()
    vcomment = str(v.get("comment", "")).lower()
    return "mgmt" in vname or "management" in vname or "vlan99" in vname or "cis-1.10" in vcomment


async def _probe_vlans(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        vlans = await client.get("/interface/vlan")
        if isinstance(vlans, list):
            state.reachable_responses += 1
            state.probed_groups.add("vlans")
            if any(_is_mgmt_vlan(v) for v in vlans):
                state.mgmt_vlan_present = True
    except Exception as exc:
        logger.debug("Sondeo /interface/vlan en CIS audit: %s", exc)


def _is_bgp_conn_secure(b: dict[str, Any]) -> bool:
    return b.get("tcp-md5-key") in (True, "true", "yes") or b.get("tcp-ao") in (True, "true", "yes")


async def _probe_bgp(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        bgp_conns = await client.get("/routing/bgp/connection")
        if isinstance(bgp_conns, list):
            state.reachable_responses += 1
            state.probed_groups.add("bgp")
            state.bgp_secure = any(_is_bgp_conn_secure(b) for b in bgp_conns)
    except Exception as exc:
        logger.debug("Sondeo /routing/bgp/connection en CIS audit: %s", exc)


async def _probe_bandwidth_server(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        bw = await client.get("/tool/bandwidth-server")
        if isinstance(bw, dict):
            state.reachable_responses += 1
            if bw:
                state.probed_groups.add("bandwidth_server")
                state.btest_disabled = bw.get("enabled") not in (True, "true", "yes")
    except Exception as exc:
        logger.debug("Sondeo /tool/bandwidth-server en CIS audit: %s", exc)


async def _probe_mac_server(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        mac_srv = await client.get("/tool/mac-server")
        if isinstance(mac_srv, dict):
            state.reachable_responses += 1
            if mac_srv:
                state.probed_groups.add("mac_server")
            allowed = str(mac_srv.get("allowed-interface-list", "")).lower()
            state.mac_server_restricted = allowed in ("none", "mgmt", "lan")
    except Exception as exc:
        logger.debug("Sondeo /tool/mac-server en CIS audit: %s", exc)


async def _probe_ssh(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        ssh_cfg = await client.get("/ip/ssh")
        if isinstance(ssh_cfg, dict):
            state.reachable_responses += 1
            if ssh_cfg:
                state.probed_groups.add("ssh")
            state.ssh_strong_crypto = ssh_cfg.get("strong-crypto") in (True, "true", "yes")
    except Exception as exc:
        logger.debug("Sondeo /ip/ssh en CIS audit: %s", exc)


async def _probe_bridges(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        bridges = await client.get("/interface/bridge")
        if isinstance(bridges, list):
            state.reachable_responses += 1
            state.probed_groups.add("bridges")
            state.dhcp_snooping_active = any(b.get("dhcp-snooping") in (True, "true", "yes") for b in bridges)
    except Exception as exc:
        logger.debug("Sondeo /interface/bridge en CIS audit: %s", exc)


async def _probe_snmp(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        snmp_cfg = await client.get("/snmp")
        if isinstance(snmp_cfg, dict):
            state.reachable_responses += 1
            if snmp_cfg:
                state.probed_groups.add("snmp")
            state.snmp_v3_secure = str(snmp_cfg.get("trap-version", "")) == "3"
    except Exception as exc:
        logger.debug("Sondeo /snmp en CIS audit: %s", exc)


def _is_rosgrid_audit_log_rule(log_rule: dict[str, Any]) -> bool:
    return log_rule.get("action") == "rosgridsyslog" and any(
        t in str(log_rule.get("topics", "")) for t in ("account", "info")
    )


async def _probe_syslog(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        logs = await client.get("/system/logging")
        if isinstance(logs, list):
            state.reachable_responses += 1
            state.probed_groups.add("syslog")
            state.syslog_audit_active = any(_is_rosgrid_audit_log_rule(log_rule) for log_rule in logs)
    except Exception as exc:
        logger.debug("Sondeo /system/logging en CIS audit: %s", exc)


async def _probe_romon(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        romon = await client.get("/tool/romon")
        if isinstance(romon, dict):
            state.reachable_responses += 1
            if romon:
                state.probed_groups.add("romon")
                state.romon_disabled = romon.get("enabled") not in (True, "true", "yes")
    except Exception as exc:
        logger.debug("Sondeo /tool/romon en CIS audit: %s", exc)


async def _probe_scheduler(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        scheds = await client.get("/system/scheduler")
        if isinstance(scheds, list):
            state.reachable_responses += 1
            state.probed_groups.add("scheduler")
            state.encrypted_backup_scheduled = any(
                "backup" in str(s.get("name", "")).lower() or "encryption" in str(s.get("on-event", "")).lower()
                for s in scheds
            )
    except Exception as exc:
        logger.debug("Sondeo /system/scheduler en CIS audit: %s", exc)


async def _probe_ip_settings(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        ip_set = await client.get("/ip/settings")
        if isinstance(ip_set, dict):
            state.reachable_responses += 1
            if ip_set:
                state.probed_groups.add("ip_settings")
            state.send_redirects_no = ip_set.get("send-redirects") in (False, "false", "no")
    except Exception as exc:
        logger.debug("Sondeo /ip/settings en CIS audit: %s", exc)


async def _probe_proxy_socks(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        prx = await client.get("/ip/proxy")
        sck = await client.get("/ip/socks")
        if isinstance(prx, dict) or isinstance(sck, dict):
            state.reachable_responses += 1
            if prx or sck:
                state.probed_groups.add("proxy_socks")
        p_off = isinstance(prx, dict) and prx.get("enabled") in (False, "false", "no")
        s_off = isinstance(sck, dict) and sck.get("enabled") in (False, "false", "no")
        state.proxy_socks_disabled = p_off and s_off
    except Exception as exc:
        logger.debug("Sondeo /ip/proxy y /ip/socks en CIS audit: %s", exc)


async def _probe_ospf(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        ospf_tpl = await client.get("/routing/ospf/interface-template")
        if isinstance(ospf_tpl, list):
            state.reachable_responses += 1
            state.probed_groups.add("ospf")
            state.ospf_auth_present = any(str(t.get("auth", "")).lower() in ("sha256", "md5") for t in ospf_tpl)
    except Exception as exc:
        logger.debug("Sondeo /routing/ospf/interface-template en CIS audit: %s", exc)


def _is_weak_ipsec_profile(p: dict[str, Any]) -> bool:
    enc = str(p.get("enc-algorithm", "")).lower()
    h_alg = str(p.get("hash-algorithm", "")).lower()
    return "des" in enc or "3des" in enc or "md5" in h_alg


async def _probe_ipsec(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        ipsec_profs = await client.get("/ip/ipsec/profile")
        if isinstance(ipsec_profs, list):
            state.reachable_responses += 1
            state.probed_groups.add("ipsec")
            state.ipsec_crypto_secure = not any(_is_weak_ipsec_profile(p) for p in ipsec_profs)
    except Exception as exc:
        logger.debug("Sondeo /ip/ipsec/profile en CIS audit: %s", exc)


def _is_routerboard_outdated(rb_info: dict[str, Any]) -> bool:
    cur_fw = str(rb_info.get("current-firmware", "")).strip()
    upg_fw = str(rb_info.get("upgrade-firmware", "")).strip()
    return bool(cur_fw and upg_fw and cur_fw != upg_fw)


async def _probe_routerboard(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        rb_info = await client.get("/system/routerboard")
        if isinstance(rb_info, dict):
            state.reachable_responses += 1
            if rb_info:
                state.probed_groups.add("routerboard")
                state.ros_routerboot_updated = not _is_routerboard_outdated(rb_info)
    except Exception as exc:
        logger.debug("Sondeo /system/routerboard en CIS audit: %s", exc)


_PROBE_PIPELINE = (
    _probe_ip_services,
    _probe_users,
    _probe_dns,
    _probe_neighbor_discovery,
    _probe_firewall_filter,
    _probe_firewall_raw,
    _probe_vlans,
    _probe_bgp,
    _probe_bandwidth_server,
    _probe_mac_server,
    _probe_ssh,
    _probe_bridges,
    _probe_snmp,
    _probe_syslog,
    _probe_romon,
    _probe_scheduler,
    _probe_ip_settings,
    _probe_proxy_socks,
    _probe_ospf,
    _probe_ipsec,
    _probe_routerboard,
)


async def collect_cis_router_state(client: Any, router_id: uuid.UUID) -> CisRouterTelemetryState:
    """Ejecuta las 21 sondas REST de seguridad sobre el cliente MikroTik."""
    state = CisRouterTelemetryState()
    try:
        for probe_fn in _PROBE_PIPELINE:
            await probe_fn(client, state)
    except Exception as exc:
        logger.debug("Sondeo en vivo de RouterOS en CIS audit para %s: %s (fail-closed)", router_id, exc)
        return CisRouterTelemetryState.unreachable_state()
    if state.reachable_responses == 0:
        return CisRouterTelemetryState.unreachable_state()
    return state
