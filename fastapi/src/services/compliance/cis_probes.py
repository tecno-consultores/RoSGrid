# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Sondas REST modulares (CC <= 5) para recopilar el estado de seguridad CIS (36 directivas) en RouterOS v7."""

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

_GENERIC_USERNAMES: frozenset[str] = frozenset({"user", "test", "root", "mikrotik", "routeros", "engineer"})
_DEFAULT_SNMP_COMMUNITIES: frozenset[str] = frozenset({"public", "private", "admin", "mikrotik", "snmp"})
_MGMT_SERVICE_NAMES: frozenset[str] = frozenset({"winbox", "ssh", "www-ssl", "api-ssl"})
_TLS_SERVICE_NAMES: frozenset[str] = frozenset({"www-ssl", "api-ssl"})
_RESTRICTED_IFACE_LISTS: frozenset[str] = frozenset({"none", "mgmt", "lan"})
_MAX_EVIDENCE_PER_DIRECTIVE = 15


@dataclass
class CisRouterTelemetryState:
    """Estado de telemetría de seguridad recopilado en vivo para evaluar las 36 directivas CIS."""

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
    min_password_length_ok: bool = False
    users_hardened: bool = False
    protected_routerboot_enabled: bool = False
    is_chr_platform: bool = False
    smb_upnp_disabled: bool = False
    bgp_secure: bool = False
    fasttrack_selective: bool = False
    wan_dns_blocked: bool = False
    copp_rate_limit_present: bool = False
    mgmt_vrf_present: bool = False
    ospf_auth_present: bool = False
    send_redirects_no: bool = False
    proxy_socks_disabled: bool = False
    cloud_ddns_disabled: bool = False
    tls_service_cert_valid: bool = False
    btest_disabled: bool = False
    mac_server_restricted: bool = False
    ssh_strong_crypto: bool = False
    dhcp_snooping_active: bool = False
    snmp_v3_secure: bool = False
    syslog_audit_active: bool = False
    romon_disabled: bool = False
    encrypted_backup_scheduled: bool = False
    wifi_security_hardened: bool = False
    poe_safe_mode: bool = False
    wifi_applicable: bool = True
    poe_applicable: bool = True
    bgp_applicable: bool = True
    ospf_applicable: bool = True
    unreachable: bool = False
    probed_groups: set[str] = field(default_factory=set)
    reachable_responses: int = 0
    evidence: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def unreachable_state(cls) -> "CisRouterTelemetryState":
        """Retorna un estado fail-closed cuando el router no es alcanzable para sondeo CIS."""
        return cls(unreachable=True)


def _is_ros_true(val: Any) -> bool:
    return val in (True, "true", "yes")


def _is_ros_false(val: Any) -> bool:
    return val in (False, "false", "no")


def _add_evidence(state: CisRouterTelemetryState, code: str, message: str) -> None:
    clean = message.strip()
    if not clean:
        return
    bucket = state.evidence.setdefault(code, [])
    if clean not in bucket and len(bucket) < _MAX_EVIDENCE_PER_DIRECTIVE:
        bucket.append(clean)


def _is_restricted_ip_expr(raw_addr: str) -> bool:
    clean = raw_addr.strip()
    if not clean:
        return False
    tokens = [tok.strip() for tok in clean.split(",") if tok.strip()]
    return bool(tokens) and not any(tok in ("0.0.0.0/0", "::/0") for tok in tokens)


def _check_service_vrf(name: str, s: dict[str, Any], state: CisRouterTelemetryState) -> None:
    vrf_val = str(s.get("vrf", "")).strip()
    if vrf_val and vrf_val not in ("main", "default"):
        state.mgmt_vrf_present = True
    else:
        _add_evidence(state, "CIS-ISP-5", f"/ip/service {name}: vrf={vrf_val or 'main'}")


def _check_service_tls_cert(
    name: str, s: dict[str, Any], state: CisRouterTelemetryState, tracker: dict[str, Any]
) -> None:
    if name not in _TLS_SERVICE_NAMES:
        return
    cert = str(s.get("certificate", "")).strip()
    if not cert or cert.lower() == "none":
        tracker["tls_invalid"] = True
        _add_evidence(state, "CIS-ISP-10", f"/ip/service {name}: certificate={cert or 'none'}")


def _inspect_mgmt_service_row(
    name: str, s: dict[str, Any], state: CisRouterTelemetryState, tracker: dict[str, Any]
) -> None:
    tracker["active_mgmt"] += 1
    raw_addr = str(s.get("available-from") or s.get("address") or "").strip()
    if not _is_restricted_ip_expr(raw_addr):
        tracker["unrestricted_mgmt"] = True
        _add_evidence(state, "CIS-1.3", f"/ip/service {name}: sin restricción IP ({raw_addr or '0.0.0.0/0'})")
    _check_service_vrf(name, s, state)
    _check_service_tls_cert(name, s, state, tracker)


def _inspect_ip_service_row(s: dict[str, Any], state: CisRouterTelemetryState, tracker: dict[str, Any]) -> None:
    if not isinstance(s, dict) or _is_ros_true(s.get("dynamic")):
        return
    name = str(s.get("name", ""))
    disabled = _is_ros_true(s.get("disabled"))
    if name in state.services_state:
        state.services_state[name] = not disabled
        if not disabled:
            _add_evidence(state, "CIS-1.1", f"/ip/service {name} activo (puerto {s.get('port', '?')})")
    if name in _MGMT_SERVICE_NAMES and not disabled:
        _inspect_mgmt_service_row(name, s, state, tracker)


async def _probe_ip_services(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        services = await client.get("/ip/service")
        if isinstance(services, list):
            state.reachable_responses += 1
            state.probed_groups.add("ip_services")
            tracker: dict[str, Any] = {"active_mgmt": 0, "unrestricted_mgmt": False, "tls_invalid": False}
            for s in services:
                _inspect_ip_service_row(s, state, tracker)
            state.winbox_restricted = tracker["active_mgmt"] > 0 and not tracker["unrestricted_mgmt"]
            state.tls_service_cert_valid = not tracker["tls_invalid"]
    except Exception as exc:
        logger.debug("Sondeo /ip/service en CIS audit: %s", exc)


def _inspect_single_active_user(u: dict[str, Any], state: CisRouterTelemetryState) -> bool:
    name = str(u.get("name", "")).strip()
    low_name = name.lower()
    ok = True
    if low_name in _GENERIC_USERNAMES:
        ok = False
        _add_evidence(state, "CIS-1.12", f"/user '{name}': nombre genérico prohibido")
    addr = str(u.get("address", "")).strip()
    if not _is_restricted_ip_expr(addr):
        ok = False
        _add_evidence(state, "CIS-1.12", f"/user '{name}': sin restricción IP (address={addr or 'any'})")
    return ok


def _inspect_users_list(users: list[Any], state: CisRouterTelemetryState) -> None:
    active_users = [u for u in users if isinstance(u, dict) and not _is_ros_true(u.get("disabled"))]
    admin_active = any(str(u.get("name", "")).strip() == "admin" for u in active_users)
    state.admin_user_disabled = not admin_active
    if admin_active:
        _add_evidence(state, "CIS-1.2", "/user 'admin' activo y habilitado")
    all_hardened = bool(active_users)
    for u in active_users:
        if not _inspect_single_active_user(u, state):
            all_hardened = False
    state.users_hardened = all_hardened


async def _probe_users(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        users = await client.get("/user")
        if isinstance(users, list):
            state.reachable_responses += 1
            state.probed_groups.add("users")
            _inspect_users_list(users, state)
    except Exception as exc:
        logger.debug("Sondeo /user en CIS audit: %s", exc)


def _parse_int_safe(raw: Any) -> int:
    try:
        return int(str(raw).strip())
    except (ValueError, TypeError):
        return 0


async def _probe_user_settings(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        cfg = await client.get("/user/settings")
        if isinstance(cfg, dict) and cfg:
            state.reachable_responses += 1
            state.probed_groups.add("user_settings")
            min_len = _parse_int_safe(cfg.get("minimum-password-length", 0))
            state.min_password_length_ok = min_len >= 12
            if not state.min_password_length_ok:
                _add_evidence(state, "CIS-1.11", f"/user/settings minimum-password-length={min_len} (< 12)")
    except Exception as exc:
        logger.debug("Sondeo /user/settings en CIS audit: %s", exc)


async def _probe_dns(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        dns_cfg = await client.get("/ip/dns")
        if isinstance(dns_cfg, dict):
            state.reachable_responses += 1
            if dns_cfg:
                state.probed_groups.add("dns")
                state.dns_allow_remote_no = not _is_ros_true(dns_cfg.get("allow-remote-requests"))
                if not state.dns_allow_remote_no:
                    _add_evidence(state, "CIS-1.4", "/ip/dns allow-remote-requests=yes")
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
            if not state.neighbor_discovery_restricted:
                _add_evidence(state, "CIS-1.5", f"/ip/neighbor discovery-settings={iface_list or 'all'}")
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
    md5_val = str(b.get("tcp-md5-key") or "").strip()
    ao_val = str(b.get("tcp-ao") or "").strip()
    md5_ok = bool(md5_val) and md5_val.lower() not in {"no", "false", "none", "disabled"}
    ao_ok = bool(ao_val) and ao_val.lower() not in {"no", "false", "none", "disabled"}
    return md5_ok or ao_ok


def _record_insecure_bgp_peers(bgp_conns: list[Any], state: CisRouterTelemetryState) -> bool:
    peers = [b for b in bgp_conns if isinstance(b, dict)]
    insecure = [str(b.get("name") or b.get(".id") or "bgp") for b in peers if not _is_bgp_conn_secure(b)]
    for pname in insecure:
        _add_evidence(state, "CIS-2.1", f"/routing/bgp/connection '{pname}': sin tcp-md5-key ni tcp-ao")
    return not insecure


async def _probe_bgp(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        bgp_conns = await client.get("/routing/bgp/connection")
        if not isinstance(bgp_conns, list):
            return
        state.reachable_responses += 1
        state.probed_groups.add("bgp")
        state.bgp_applicable = bool(bgp_conns)
        state.bgp_secure = _record_insecure_bgp_peers(bgp_conns, state) if bgp_conns else True
    except Exception as exc:
        logger.debug("Sondeo /routing/bgp/connection en CIS audit: %s", exc)


async def _probe_bandwidth_server(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        bw = await client.get("/tool/bandwidth-server")
        if isinstance(bw, dict):
            state.reachable_responses += 1
            if bw:
                state.probed_groups.add("bandwidth_server")
                state.btest_disabled = not _is_ros_true(bw.get("enabled"))
                if not state.btest_disabled:
                    _add_evidence(state, "CIS-CORP-1", "/tool/bandwidth-server enabled=yes")
    except Exception as exc:
        logger.debug("Sondeo /tool/bandwidth-server en CIS audit: %s", exc)


async def _probe_mac_list_endpoint(client: Any, state: CisRouterTelemetryState, path: str) -> tuple[bool, bool]:
    try:
        data = await client.get(path)
        if not isinstance(data, dict) or not data:
            return False, True
        state.reachable_responses += 1
        allowed = str(data.get("allowed-interface-list", "")).strip().lower()
        if allowed in _RESTRICTED_IFACE_LISTS:
            return True, True
        msg = f"{path}: allowed-interface-list={allowed or 'all'}"
        _add_evidence(state, "CIS-CORP-2", msg)
        _add_evidence(state, "CIS-1.5", msg)
        return True, False
    except Exception as exc:
        logger.debug("Sondeo %s en CIS audit: %s", path, exc)
        return False, True


async def _probe_mac_ping_endpoint(client: Any, state: CisRouterTelemetryState) -> tuple[bool, bool]:
    try:
        ping = await client.get("/tool/mac-server/ping")
        if not isinstance(ping, dict) or not ping:
            return False, True
        state.reachable_responses += 1
        if _is_ros_true(ping.get("enabled")):
            _add_evidence(state, "CIS-CORP-2", "/tool/mac-server/ping: enabled=yes")
            _add_evidence(state, "CIS-1.5", "/tool/mac-server/ping: enabled=yes")
            return True, False
        return True, True
    except Exception as exc:
        logger.debug("Sondeo /tool/mac-server/ping en CIS audit: %s", exc)
        return False, True


async def _probe_mac_server(client: Any, state: CisRouterTelemetryState) -> None:
    seen_mac, ok_mac = await _probe_mac_list_endpoint(client, state, "/tool/mac-server")
    seen_wb, ok_wb = await _probe_mac_list_endpoint(client, state, "/tool/mac-server/mac-winbox")
    seen_ping, ok_ping = await _probe_mac_ping_endpoint(client, state)
    if seen_mac or seen_wb or seen_ping:
        state.probed_groups.add("mac_server")
        state.mac_server_restricted = ok_mac and ok_wb and ok_ping


async def _probe_ssh(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        ssh_cfg = await client.get("/ip/ssh")
        if isinstance(ssh_cfg, dict):
            state.reachable_responses += 1
            if ssh_cfg:
                state.probed_groups.add("ssh")
            state.ssh_strong_crypto = _is_ros_true(ssh_cfg.get("strong-crypto"))
            if not state.ssh_strong_crypto:
                _add_evidence(state, "CIS-CORP-3", "/ip/ssh strong-crypto=no")
    except Exception as exc:
        logger.debug("Sondeo /ip/ssh en CIS audit: %s", exc)


async def _probe_bridges(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        bridges = await client.get("/interface/bridge")
        if isinstance(bridges, list):
            state.reachable_responses += 1
            state.probed_groups.add("bridges")
            state.dhcp_snooping_active = any(_is_ros_true(b.get("dhcp-snooping")) for b in bridges)
    except Exception as exc:
        logger.debug("Sondeo /interface/bridge en CIS audit: %s", exc)


def _inspect_single_snmp_community(comm: dict[str, Any], state: CisRouterTelemetryState) -> bool:
    if _is_ros_true(comm.get("disabled")):
        return True
    cname = str(comm.get("name", "")).strip()
    ok = True
    if cname.lower() in _DEFAULT_SNMP_COMMUNITIES:
        ok = False
        _add_evidence(state, "CIS-CORP-5", f"/snmp/community '{cname}': nombre de comunidad por defecto")
    if _is_ros_true(comm.get("write-access")):
        ok = False
        _add_evidence(state, "CIS-CORP-5", f"/snmp/community '{cname}': write-access=yes")
    return ok


async def _probe_snmp_communities(client: Any, state: CisRouterTelemetryState) -> bool:
    try:
        comms = await client.get("/snmp/community")
        if not isinstance(comms, list):
            return True
        ok = True
        for comm in comms:
            if isinstance(comm, dict) and not _inspect_single_snmp_community(comm, state):
                ok = False
        return ok
    except Exception as exc:
        logger.debug("Sondeo /snmp/community en CIS audit: %s", exc)
        return True


async def _probe_snmp(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        snmp_cfg = await client.get("/snmp")
        if not isinstance(snmp_cfg, dict):
            return
        state.reachable_responses += 1
        if not snmp_cfg:
            return
        state.probed_groups.add("snmp")
        if _is_ros_false(snmp_cfg.get("enabled")):
            state.snmp_v3_secure = True
            return
        trap_v3 = str(snmp_cfg.get("trap-version", "")) == "3"
        if not trap_v3:
            _add_evidence(state, "CIS-CORP-5", f"/snmp trap-version={snmp_cfg.get('trap-version') or 'unset'}")
        comms_ok = await _probe_snmp_communities(client, state)
        state.snmp_v3_secure = trap_v3 and comms_ok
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
                state.romon_disabled = not _is_ros_true(romon.get("enabled"))
                if not state.romon_disabled:
                    _add_evidence(state, "CIS-CORP-7", "/tool/romon enabled=yes")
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
            state.send_redirects_no = _is_ros_false(ip_set.get("send-redirects"))
            if not state.send_redirects_no:
                _add_evidence(state, "CIS-ISP-7", f"/ip/settings send-redirects={ip_set.get('send-redirects', 'yes')}")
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
        p_off = isinstance(prx, dict) and _is_ros_false(prx.get("enabled"))
        s_off = isinstance(sck, dict) and _is_ros_false(sck.get("enabled"))
        if isinstance(prx, dict) and not p_off:
            _add_evidence(state, "CIS-ISP-8", "/ip/proxy enabled=yes")
        if isinstance(sck, dict) and not s_off:
            _add_evidence(state, "CIS-ISP-8", "/ip/socks enabled=yes")
        state.proxy_socks_disabled = p_off and s_off
    except Exception as exc:
        logger.debug("Sondeo /ip/proxy y /ip/socks en CIS audit: %s", exc)


async def _probe_singleton_disabled(
    client: Any, path: str, code: str, state: CisRouterTelemetryState
) -> tuple[bool, bool]:
    try:
        cfg = await client.get(path)
        if not isinstance(cfg, dict) or not cfg:
            return False, True
        state.reachable_responses += 1
        if _is_ros_true(cfg.get("enabled")):
            _add_evidence(state, code, f"{path}: enabled=yes")
            return True, False
        return True, True
    except Exception as exc:
        logger.debug("Sondeo %s en CIS audit: %s", path, exc)
        return False, True


async def _probe_smb_upnp(client: Any, state: CisRouterTelemetryState) -> None:
    seen_smb, smb_off = await _probe_singleton_disabled(client, "/ip/smb", "CIS-1.14", state)
    seen_upnp, upnp_off = await _probe_singleton_disabled(client, "/ip/upnp", "CIS-1.14", state)
    if seen_smb or seen_upnp:
        state.probed_groups.add("smb_upnp")
        state.smb_upnp_disabled = smb_off and upnp_off


async def _probe_ip_cloud(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        cfg = await client.get("/ip/cloud")
        if isinstance(cfg, dict) and cfg:
            state.reachable_responses += 1
            state.probed_groups.add("ip_cloud")
            raw_ddns = cfg.get("ddns-enabled")
            disabled = raw_ddns is False or str(raw_ddns or "").strip().lower() in ("no", "false", "")
            state.cloud_ddns_disabled = disabled
            if not disabled:
                _add_evidence(state, "CIS-ISP-9", f"/ip/cloud ddns-enabled={raw_ddns}")
    except Exception as exc:
        logger.debug("Sondeo /ip/cloud en CIS audit: %s", exc)


def _record_insecure_ospf_templates(ospf_tpl: list[Any], state: CisRouterTelemetryState) -> bool:
    templates = [t for t in ospf_tpl if isinstance(t, dict)]
    insecure = [
        str(t.get("interfaces") or t.get(".id") or "ospf")
        for t in templates
        if str(t.get("auth", "")).lower() not in ("sha256", "md5")
    ]
    for tname in insecure:
        _add_evidence(state, "CIS-ISP-6", f"/routing/ospf/interface-template '{tname}': sin auth sha256/md5")
    return not insecure


async def _probe_ospf(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        ospf_tpl = await client.get("/routing/ospf/interface-template")
        if not isinstance(ospf_tpl, list):
            return
        state.reachable_responses += 1
        state.probed_groups.add("ospf")
        state.ospf_applicable = bool(ospf_tpl)
        state.ospf_auth_present = _record_insecure_ospf_templates(ospf_tpl, state) if ospf_tpl else True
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
            weak = [
                str(p.get("name", "default")) for p in ipsec_profs if isinstance(p, dict) and _is_weak_ipsec_profile(p)
            ]
            for pname in weak:
                _add_evidence(state, "CIS-1.9", f"/ip/ipsec/profile '{pname}': algoritmo DES/3DES/MD5")
            state.ipsec_crypto_secure = not weak
    except Exception as exc:
        logger.debug("Sondeo /ip/ipsec/profile en CIS audit: %s", exc)


def _is_routerboard_outdated(rb_info: dict[str, Any]) -> bool:
    cur_fw = str(rb_info.get("current-firmware", "")).strip()
    upg_fw = str(rb_info.get("upgrade-firmware", "")).strip()
    return bool(cur_fw and upg_fw and cur_fw != upg_fw)


def _is_chr_resource(res: Any) -> bool:
    if not isinstance(res, dict):
        return False
    marker = " ".join(str(res.get(k, "")).lower() for k in ("board-name", "platform", "architecture-name"))
    return "chr" in marker


async def _detect_chr_platform(client: Any, state: CisRouterTelemetryState) -> None:
    try:
        res = await client.get("/system/resource")
        if isinstance(res, dict) and res:
            state.reachable_responses += 1
            state.is_chr_platform = _is_chr_resource(res)
    except Exception as exc:
        logger.debug("Sondeo /system/resource en CIS audit: %s", exc)


async def _probe_routerboot_settings(client: Any, state: CisRouterTelemetryState, rb_info: Any) -> None:
    rb_flag = str(rb_info.get("routerboard", "")).strip().lower() if isinstance(rb_info, dict) else ""
    if state.is_chr_platform or rb_flag in ("false", "no"):
        state.is_chr_platform = True
        state.probed_groups.add("routerboard_settings")
        state.protected_routerboot_enabled = True
        return
    raw_val: Any = None
    try:
        rb_set = await client.get("/system/routerboard/settings")
        if isinstance(rb_set, dict) and rb_set:
            state.reachable_responses += 1
            raw_val = rb_set.get("protected-routerboot")
    except Exception as exc:
        logger.debug("Sondeo /system/routerboard/settings en CIS audit: %s", exc)
    if raw_val is None and isinstance(rb_info, dict) and "protected-routerboot" in rb_info:
        raw_val = rb_info.get("protected-routerboot")
    if raw_val is not None:
        state.probed_groups.add("routerboard_settings")
        prot = str(raw_val).strip().lower()
        state.protected_routerboot_enabled = prot == "enabled"
        if not state.protected_routerboot_enabled:
            _add_evidence(state, "CIS-1.13", f"/system/routerboard/settings protected-routerboot={prot or 'disabled'}")


async def _probe_routerboard(client: Any, state: CisRouterTelemetryState) -> None:
    await _detect_chr_platform(client, state)
    rb_info: Any = None
    try:
        rb_info = await client.get("/system/routerboard")
        if isinstance(rb_info, dict):
            state.reachable_responses += 1
            if rb_info:
                state.probed_groups.add("routerboard")
                outdated = _is_routerboard_outdated(rb_info)
                state.ros_routerboot_updated = not outdated
                if outdated:
                    _add_evidence(
                        state,
                        "CIS-1.6",
                        f"RouterBOOT {rb_info.get('current-firmware')} != {rb_info.get('upgrade-firmware')}",
                    )
    except Exception as exc:
        logger.debug("Sondeo /system/routerboard en CIS audit: %s", exc)
    await _probe_routerboot_settings(client, state, rb_info)


def _is_missing_menu_error(exc: Exception) -> bool:
    status_code = getattr(exc, "status_code", None)
    if status_code in (400, 404):
        return True
    msg = str(exc).lower()
    return any(tok in msg for tok in ("400", "bad command", "no such command", "not found", "unknown command"))


async def _safe_get_optional_menu(client: Any, path: str) -> tuple[bool, bool, list[dict[str, Any]]]:
    try:
        res = await client.get(path)
        if isinstance(res, list):
            return True, False, [item for item in res if isinstance(item, dict)]
    except Exception as exc:
        if _is_missing_menu_error(exc):
            logger.debug("Menú opcional %s inexistente en este hardware/paquete: %s", path, exc)
            return False, True, []
        logger.debug("Sondeo opcional %s omitido en CIS audit: %s", path, exc)
    return False, False, []


async def _safe_get_list(client: Any, path: str) -> tuple[bool, list[dict[str, Any]]]:
    responded, _, items = await _safe_get_optional_menu(client, path)
    return responded, items


def _check_wifi_qcom_profile(prof: dict[str, Any], state: CisRouterTelemetryState) -> bool:
    name = str(prof.get("name", "default"))
    ok = True
    if not _is_ros_true(prof.get("disable-pmkid")):
        ok = False
        _add_evidence(state, "CIS-CORP-9", f"/interface/wifi/security '{name}': disable-pmkid!=yes")
    wps = str(prof.get("wps", "disable")).strip().lower()
    if wps not in ("", "disable", "disabled"):
        ok = False
        _add_evidence(state, "CIS-CORP-9", f"/interface/wifi/security '{name}': wps={wps}")
    return ok


def _check_legacy_wireless_profile(prof: dict[str, Any], state: CisRouterTelemetryState) -> bool:
    name = str(prof.get("name", "default"))
    ok = True
    if not _is_ros_true(prof.get("disable-pmkid")):
        ok = False
        _add_evidence(state, "CIS-CORP-9", f"/interface/wireless/security-profiles '{name}': disable-pmkid!=yes")
    wps_mode = str(prof.get("wps-mode", "disabled")).strip().lower()
    if wps_mode not in ("", "disabled", "disable"):
        ok = False
        _add_evidence(state, "CIS-CORP-9", f"/interface/wireless/security-profiles '{name}': wps-mode={wps_mode}")
    return ok


def _check_wireless_ifaces_wps(ifaces: list[dict[str, Any]], state: CisRouterTelemetryState) -> bool:
    ok = True
    for iface in ifaces:
        if _is_ros_true(iface.get("disabled")):
            continue
        wps_mode = str(iface.get("wps-mode", "disabled")).strip().lower()
        if wps_mode not in ("", "disabled", "disable"):
            ok = False
            _add_evidence(state, "CIS-CORP-9", f"/interface/wireless '{iface.get('name', '?')}': wps-mode={wps_mode}")
    return ok


async def _probe_wifi_security(client: Any, state: CisRouterTelemetryState) -> None:
    menus = await asyncio.gather(
        _safe_get_optional_menu(client, "/interface/wifi/security"),
        _safe_get_optional_menu(client, "/interface/wifi"),
        _safe_get_optional_menu(client, "/interface/wireless/security-profiles"),
        _safe_get_optional_menu(client, "/interface/wireless"),
    )
    any_responded = any(m[0] for m in menus)
    any_missing = any(m[1] for m in menus)
    if not any_responded:
        if any_missing:
            state.wifi_applicable = False
            state.wifi_security_hardened = True
            state.probed_groups.add("wifi_security")
            state.reachable_responses += 1
        return
    wifi_sec, wifi_ifaces, legacy_sec, legacy_ifaces = (m[2] for m in menus)
    state.probed_groups.add("wifi_security")
    if not (wifi_sec or wifi_ifaces or legacy_sec or legacy_ifaces):
        state.wifi_applicable = False
        state.wifi_security_hardened = True
        return
    state.wifi_applicable = True
    state.reachable_responses += 1
    ok_qcom = all(_check_wifi_qcom_profile(p, state) for p in wifi_sec)
    ok_leg = all(_check_legacy_wireless_profile(p, state) for p in legacy_sec)
    ok_if = _check_wireless_ifaces_wps(legacy_ifaces, state)
    state.wifi_security_hardened = ok_qcom and ok_leg and ok_if


async def _probe_poe(client: Any, state: CisRouterTelemetryState) -> None:
    responded, menu_missing, poe_ports = await _safe_get_optional_menu(client, "/interface/ethernet/poe")
    if not responded:
        if menu_missing:
            state.poe_applicable = False
            state.poe_safe_mode = True
            state.probed_groups.add("poe")
            state.reachable_responses += 1
        return
    if not poe_ports:
        state.poe_applicable = False
        state.probed_groups.add("poe")
        state.poe_safe_mode = True
        return
    state.poe_applicable = True
    state.reachable_responses += 1
    state.probed_groups.add("poe")
    forced = [
        str(p.get("name", "?"))
        for p in poe_ports
        if not _is_ros_true(p.get("disabled")) and str(p.get("poe-out", "")).strip().lower() == "forced-on"
    ]
    for pname in forced:
        _add_evidence(state, "CIS-CORP-10", f"/interface/ethernet/poe '{pname}': poe-out=forced-on")
    state.poe_safe_mode = not forced


_PROBE_PIPELINE = (
    _probe_ip_services,
    _probe_users,
    _probe_user_settings,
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
    _probe_smb_upnp,
    _probe_ip_cloud,
    _probe_ospf,
    _probe_ipsec,
    _probe_routerboard,
    _probe_wifi_security,
    _probe_poe,
)


class _SemaphoreProbeClient:
    """Envuelve un cliente MikroTik para acotar concurrencia real de GET HTTP con asyncio.Semaphore."""

    def __init__(self, inner: Any, semaphore: asyncio.Semaphore) -> None:
        self._inner = inner
        self._semaphore = semaphore

    async def get(self, *args: Any, **kwargs: Any) -> Any:
        async with self._semaphore:
            return await self._inner.get(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


async def collect_cis_router_state(client: Any, router_id: uuid.UUID) -> CisRouterTelemetryState:
    """Ejecuta en paralelo acotado (Semaphore(4)) las sondas REST de seguridad sobre el cliente MikroTik."""
    state = CisRouterTelemetryState()
    bounded_client = _SemaphoreProbeClient(client, asyncio.Semaphore(4))

    try:
        await asyncio.gather(*(probe_fn(bounded_client, state) for probe_fn in _PROBE_PIPELINE))
    except Exception as exc:
        logger.debug("Sondeo en vivo de RouterOS en CIS audit para %s: %s (fail-closed)", router_id, exc)
        return CisRouterTelemetryState.unreachable_state()
    if state.reachable_responses == 0:
        return CisRouterTelemetryState.unreachable_state()
    return state
