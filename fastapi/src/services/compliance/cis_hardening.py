# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Remediadores table-driven (CC <= 5) para auto-endurecimiento CIS bajo Safe Mode."""

import logging
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


class CisPreconditionError(RuntimeError):
    """Error lanzado cuando faltan precondiciones operativas (VRF, bogons, WAN, mgmt) para aplicar una directiva CIS."""


@dataclass
class CisHardenSecrets:
    """Credenciales efímeras generadas o provistas para CIS-ISP-6, CIS-CORP-8 y BGP MD5."""

    backup_password: str | None = None
    ospf_auth_key: str | None = None
    bgp_md5_key: str | None = None


CisRemediatorFn = Callable[[Any, CisHardenSecrets], Awaitable[None]]


def resolve_harden_secrets(
    target_codes: list[str],
    backup_encryption_password: str | None,
    ospf_auth_key: str | None,
    bgp_md5_key: str | None = None,
) -> CisHardenSecrets:
    """Genera secretos aleatorios seguros para CIS-CORP-8/CIS-ISP-6 y preserva bgp_md5_key solo si es explícito."""
    backup_pwd: str | None = None
    if "CIS-CORP-8" in target_codes:
        backup_pwd = backup_encryption_password.strip() if backup_encryption_password else secrets.token_urlsafe(24)
    ospf_key: str | None = None
    if "CIS-ISP-6" in target_codes:
        ospf_key = ospf_auth_key.strip() if ospf_auth_key else secrets.token_urlsafe(24)
    bgp_key = bgp_md5_key.strip() if bgp_md5_key and bgp_md5_key.strip() else None
    return CisHardenSecrets(backup_password=backup_pwd, ospf_auth_key=ospf_key, bgp_md5_key=bgp_key)


async def _has_existing_named_resource(client: Any, endpoint: str, key: str, expected: str) -> bool:
    rows = await client.get(endpoint)
    if not isinstance(rows, list):
        return False
    return any(isinstance(r, dict) and str(r.get(key, "")).strip() == expected for r in rows)


async def _resolve_mgmt_interface(client: Any) -> str:
    ifaces = await client.get("/interface")
    if not isinstance(ifaces, list) or not ifaces:
        raise CisPreconditionError(
            "REQUIERE_PRECONDICION: No existen interfaces en /interface para crear vlan99-mgmt (CIS-1.10)."
        )
    names = [str(i.get("name", "")).strip() for i in ifaces if isinstance(i, dict) and i.get("name")]
    for candidate in names:
        if candidate in {"ether1", "bridge"} or "mgmt" in candidate.lower():
            return candidate
    if names:
        return names[0]
    raise CisPreconditionError(
        "REQUIERE_PRECONDICION: No se encontró interfaz de gestión válida en /interface (CIS-1.10)."
    )


async def _harden_cis_1_1(client: Any, _secrets: CisHardenSecrets) -> None:
    srv_list = await client.get("/ip/service")
    if not isinstance(srv_list, list):
        return
    for s in srv_list:
        name = str(s.get("name", ""))
        if name in ("telnet", "ftp", "www", "api") and s.get("disabled") not in (True, "true", "yes"):
            s_id = s.get(".id", name)
            await client.patch(f"/ip/service/{s_id}", json_data={"disabled": "true"})


def _has_other_active_full_user(user_list: list[Any]) -> bool:
    return any(
        u.get("name") != "admin" and u.get("group") == "full" and u.get("disabled") not in (True, "true", "yes")
        for u in user_list
    )


def _is_active_default_admin(u: dict[str, Any]) -> bool:
    return u.get("name") == "admin" and u.get("disabled") not in (True, "true", "yes")


async def _harden_cis_1_2(client: Any, _secrets: CisHardenSecrets) -> None:
    user_list = await client.get("/user")
    if not isinstance(user_list, list) or not _has_other_active_full_user(user_list):
        return
    for u in user_list:
        if _is_active_default_admin(u):
            await client.patch(f"/user/{u.get('.id')}", json_data={"disabled": "true"})


async def _harden_cis_1_3(client: Any, _secrets: CisHardenSecrets) -> None:
    srv_list = await client.get("/ip/service")
    if not isinstance(srv_list, list):
        return
    restricted_nets = "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
    for s in srv_list:
        if not isinstance(s, dict) or s.get("dynamic") in (True, "true", "yes"):
            continue
        if s.get("name") in ("winbox", "ssh", "www-ssl", "api-ssl"):
            s_id = s.get(".id", s.get("name"))
            field_name = "available-from" if "available-from" in s else "address"
            await client.patch(f"/ip/service/{s_id}", json_data={field_name: restricted_nets})


async def _harden_cis_1_4(client: Any, _secrets: CisHardenSecrets) -> None:
    try:
        await client.post("/ip/dns/set", json_data={"allow-remote-requests": "no"})
    except Exception as exc:
        logger.debug("Fallback /ip/dns en CIS-1.4 tras fallo en /set: %s", exc)
        await client.post("/ip/dns", json_data={"allow-remote-requests": "no"})


async def _harden_cis_1_5(client: Any, _secrets: CisHardenSecrets) -> None:
    try:
        await client.post("/ip/neighbor/discovery-settings/set", json_data={"discover-interface-list": "none"})
    except Exception as exc:
        logger.debug("Fallback /ip/neighbor/discovery-settings en CIS-1.5 tras fallo en /set: %s", exc)
        await client.post("/ip/neighbor/discovery-settings", json_data={"discover-interface-list": "none"})
    for endpoint, payload in (
        ("/tool/mac-server/set", {"allowed-interface-list": "none"}),
        ("/tool/mac-server/mac-winbox/set", {"allowed-interface-list": "none"}),
        ("/tool/mac-server/ping/set", {"enabled": "no"}),
    ):
        try:
            await client.post(endpoint, json_data=payload)
        except Exception:
            logger.debug("Remediación auxiliar %s omitida en CIS-1.5", endpoint)


def _sanitize_ros_script_str(value: str) -> str:
    """Escapa y elimina caracteres de control para prevenir inyección en scripts on-event de RouterOS."""
    cleaned = "".join(ch for ch in value if ord(ch) >= 32 and ord(ch) != 127)
    return cleaned.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("[", "\\[").replace("]", "\\]")


async def _has_existing_item_with_comment(client: Any, endpoint: str, marker: str) -> bool:
    existing = await client.get(endpoint)
    return isinstance(existing, list) and any(
        marker in str(r.get("comment", "")) for r in existing if isinstance(r, dict)
    )


async def _harden_cis_1_6(client: Any, _secrets: CisHardenSecrets) -> None:
    rb_info = await client.get("/system/routerboard")
    if not isinstance(rb_info, dict):
        return
    cur_fw = str(rb_info.get("current-firmware", "")).strip()
    upg_fw = str(rb_info.get("upgrade-firmware", "")).strip()
    if cur_fw and upg_fw and cur_fw != upg_fw:
        await client.post("/system/routerboard/upgrade", json_data={})


async def _harden_cis_1_7(client: Any, _secrets: CisHardenSecrets) -> None:
    if await _has_existing_item_with_comment(client, "/ip/firewall/raw", "CIS-1.7"):
        return
    if not await _has_existing_named_resource(client, "/ip/firewall/address-list", "list", "bogons"):
        raise CisPreconditionError(
            "REQUIERE_PRECONDICION: address-list 'bogons' no existe en /ip/firewall/address-list para CIS-1.7."
        )
    await client.put(
        "/ip/firewall/raw",
        json_data={
            "chain": "prerouting",
            "src-address-list": "bogons",
            "action": "drop",
            "comment": "CIS-1.7: Bogon filtering",
        },
    )


_CIS_1_8_RULES: tuple[dict[str, str], ...] = (
    {
        "chain": "input",
        "protocol": "tcp",
        "dst-port": "22,8291",
        "connection-state": "new",
        "src-address-list": "ssh_blacklist",
        "action": "drop",
        "comment": "CIS-1.8: Drop Brute-Force Blacklist",
    },
    {
        "chain": "input",
        "protocol": "tcp",
        "dst-port": "22,8291",
        "connection-state": "new",
        "src-address-list": "ssh_stage3",
        "action": "add-src-to-address-list",
        "address-list": "ssh_blacklist",
        "address-list-timeout": "1d",
        "comment": "CIS-1.8: Stage 3 to Blacklist",
    },
    {
        "chain": "input",
        "protocol": "tcp",
        "dst-port": "22,8291",
        "connection-state": "new",
        "src-address-list": "ssh_stage2",
        "action": "add-src-to-address-list",
        "address-list": "ssh_stage3",
        "address-list-timeout": "1m",
        "comment": "CIS-1.8: Stage 2 to Stage 3",
    },
    {
        "chain": "input",
        "protocol": "tcp",
        "dst-port": "22,8291",
        "connection-state": "new",
        "src-address-list": "ssh_stage1",
        "action": "add-src-to-address-list",
        "address-list": "ssh_stage2",
        "address-list-timeout": "1m",
        "comment": "CIS-1.8: Stage 1 to Stage 2",
    },
    {
        "chain": "input",
        "protocol": "tcp",
        "dst-port": "22,8291",
        "connection-state": "new",
        "action": "add-src-to-address-list",
        "address-list": "ssh_stage1",
        "address-list-timeout": "1m",
        "comment": "CIS-1.8: Stage 1 Initial",
    },
)


async def _harden_cis_1_8(client: Any, _secrets: CisHardenSecrets) -> None:
    existing_fw = await client.get("/ip/firewall/filter")
    if isinstance(existing_fw, list) and any("CIS-1.8" in str(r.get("comment", "")) for r in existing_fw):
        return
    for rule_payload in _CIS_1_8_RULES:
        await client.put("/ip/firewall/filter", json_data=rule_payload)


async def _harden_cis_1_9(client: Any, _secrets: CisHardenSecrets) -> None:
    await client.post(
        "/ip/ipsec/profile/set",
        json_data={"numbers": "default", "enc-algorithm": "aes-256,aes-128-gcm", "hash-algorithm": "sha256"},
    )


async def _harden_cis_1_10(client: Any, _secrets: CisHardenSecrets) -> None:
    existing = await client.get("/interface/vlan")
    if isinstance(existing, list) and any(
        isinstance(v, dict) and (v.get("name") == "vlan99-mgmt" or "CIS-1.10" in str(v.get("comment", "")))
        for v in existing
    ):
        return
    mgmt_iface = await _resolve_mgmt_interface(client)
    await client.put(
        "/interface/vlan",
        json_data={
            "name": "vlan99-mgmt",
            "vlan-id": 99,
            "interface": mgmt_iface,
            "comment": "CIS-1.10: Management VLAN",
        },
    )


async def _harden_bgp_md5(client: Any, secrets_cfg: CisHardenSecrets) -> None:
    bgp_key = (secrets_cfg.bgp_md5_key or "").strip()
    if not bgp_key:
        raise CisPreconditionError("REQUIERE_PRECONDICION: bgp_md5_key explícito requerido para BGP MD5.")
    bgp_conns = await client.get("/routing/bgp/connection")
    if not isinstance(bgp_conns, list):
        return
    for c in bgp_conns:
        c_id = c.get(".id")
        if c_id:
            await client.patch(f"/routing/bgp/connection/{c_id}", json_data={"tcp-md5-key": bgp_key})


async def _harden_cis_2_2(client: Any, _secrets: CisHardenSecrets) -> None:
    if await _has_existing_item_with_comment(client, "/ip/firewall/filter", "CIS-2.2"):
        return
    await client.put(
        "/ip/firewall/filter",
        json_data={
            "chain": "forward",
            "action": "fasttrack-connection",
            "connection-state": "established,related",
            "packet-mark": "!qos-shaped",
            "comment": "CIS-2.2: Selective FastTrack QoS Compatible",
        },
    )


async def _harden_cis_isp_1(client: Any, _secrets: CisHardenSecrets) -> None:
    if await _has_existing_item_with_comment(client, "/ip/firewall/raw", "CIS-ISP-1"):
        return
    has_wan = await _has_existing_named_resource(client, "/interface/list", "name", "WAN")
    has_bogons = await _has_existing_named_resource(client, "/ip/firewall/address-list", "list", "bogons")
    if not (has_wan and has_bogons):
        raise CisPreconditionError(
            "REQUIERE_PRECONDICION: interface list 'WAN' y address-list 'bogons' requeridas para CIS-ISP-1."
        )
    await client.put(
        "/ip/firewall/raw",
        json_data={
            "chain": "prerouting",
            "in-interface-list": "WAN",
            "src-address-list": "bogons",
            "action": "drop",
            "comment": "CIS-ISP-1: Drop Bogons",
        },
    )


async def _harden_cis_isp_2(client: Any, _secrets: CisHardenSecrets) -> None:
    if await _has_existing_item_with_comment(client, "/ip/firewall/filter", "CIS-ISP-2"):
        return
    await client.put(
        "/ip/firewall/filter",
        json_data={
            "chain": "input",
            "in-interface-list": "WAN",
            "protocol": "udp",
            "dst-port": "53",
            "action": "drop",
            "comment": "CIS-ISP-2: Block WAN DNS",
        },
    )


async def _harden_cis_isp_4(client: Any, _secrets: CisHardenSecrets) -> None:
    if await _has_existing_item_with_comment(client, "/ip/firewall/filter", "CIS-ISP-4"):
        return
    await client.put(
        "/ip/firewall/filter",
        json_data={
            "chain": "input",
            "protocol": "tcp",
            "dst-port": "179",
            "limit": "100,50:packet",
            "action": "accept",
            "comment": "CIS-ISP-4: CoPP BGP Limit",
        },
    )


async def _harden_cis_isp_5(client: Any, _secrets: CisHardenSecrets) -> None:
    if not await _has_existing_named_resource(client, "/ip/vrf", "name", "mgmt-vrf"):
        raise CisPreconditionError("REQUIERE_PRECONDICION: VRF 'mgmt-vrf' no existe en /ip/vrf para CIS-ISP-5.")
    srv_list = await client.get("/ip/service")
    if not isinstance(srv_list, list):
        return
    for s in srv_list:
        if s.get("name") in ("winbox", "www-ssl", "ssh"):
            s_id = s.get(".id", s.get("name"))
            await client.patch(f"/ip/service/{s_id}", json_data={"vrf": "mgmt-vrf"})


async def _harden_cis_isp_6(client: Any, secrets_cfg: CisHardenSecrets) -> None:
    ospf_key = secrets_cfg.ospf_auth_key or secrets.token_urlsafe(24)
    tpls = await client.get("/routing/ospf/interface-template")
    if not isinstance(tpls, list):
        return
    for t in tpls:
        t_id = t.get(".id")
        if t_id:
            await client.patch(
                f"/routing/ospf/interface-template/{t_id}",
                json_data={"auth": "sha256", "auth-key": ospf_key},
            )


async def _harden_cis_isp_7(client: Any, _secrets: CisHardenSecrets) -> None:
    await client.post("/ip/settings/set", json_data={"send-redirects": "no", "icmp-rate-limit": "50"})


async def _harden_cis_isp_8(client: Any, _secrets: CisHardenSecrets) -> None:
    await client.post("/ip/proxy/set", json_data={"enabled": "no"})
    await client.post("/ip/socks/set", json_data={"enabled": "no"})


async def _harden_cis_corp_1(client: Any, _secrets: CisHardenSecrets) -> None:
    await client.post("/tool/bandwidth-server/set", json_data={"enabled": "no"})


async def _harden_cis_corp_2(client: Any, _secrets: CisHardenSecrets) -> None:
    await client.post("/tool/mac-server/set", json_data={"allowed-interface-list": "none"})
    await client.post("/tool/mac-server/mac-winbox/set", json_data={"allowed-interface-list": "none"})
    try:
        await client.post("/tool/mac-server/ping/set", json_data={"enabled": "no"})
    except Exception:
        logger.debug("Remediación /tool/mac-server/ping/set omitida en CIS-CORP-2")


async def _harden_cis_corp_3(client: Any, _secrets: CisHardenSecrets) -> None:
    await client.post(
        "/ip/ssh/set",
        json_data={"always-allow-password-login": "no", "host-key-type": "ed25519", "strong-crypto": "yes"},
    )


async def _harden_cis_corp_4(client: Any, _secrets: CisHardenSecrets) -> None:
    bridges = await client.get("/interface/bridge")
    if not isinstance(bridges, list):
        return
    for b in bridges:
        b_id = b.get(".id")
        if b_id:
            await client.patch(
                f"/interface/bridge/{b_id}", json_data={"dhcp-snooping": "yes", "add-dhcp-option82": "yes"}
            )


async def _harden_cis_corp_5(client: Any, _secrets: CisHardenSecrets) -> None:
    await client.post("/snmp/set", json_data={"trap-version": "3"})


async def _harden_cis_corp_6(client: Any, _secrets: CisHardenSecrets) -> None:
    existing = await client.get("/system/logging")
    existing_pairs = (
        {(str(r.get("topics", "")), str(r.get("action", ""))) for r in existing if isinstance(r, dict)}
        if isinstance(existing, list)
        else set()
    )
    for top in ("system,info", "account", "firewall,info"):
        if (top, "rosgridsyslog") not in existing_pairs:
            await client.put("/system/logging", json_data={"topics": top, "action": "rosgridsyslog"})


async def _harden_cis_corp_7(client: Any, _secrets: CisHardenSecrets) -> None:
    await client.post("/tool/romon/set", json_data={"enabled": "no"})


async def _harden_cis_corp_8(client: Any, secrets_cfg: CisHardenSecrets) -> None:
    existing = await client.get("/system/scheduler")
    if isinstance(existing, list) and any(
        isinstance(s, dict) and s.get("name") == "nightly-encrypted-backup" for s in existing
    ):
        return
    raw_pwd = secrets_cfg.backup_password or secrets.token_urlsafe(24)
    safe_pwd = _sanitize_ros_script_str(raw_pwd)
    await client.put(
        "/system/scheduler",
        json_data={
            "name": "nightly-encrypted-backup",
            "start-time": "03:00:00",
            "interval": "1d",
            "on-event": f'/system backup save encryption=aes-sha256 name=nightly-rosgrid-backup password="{safe_pwd}"',
            "comment": "Nightly Encrypted Backup",
        },
    )


async def _harden_cis_1_11(client: Any, _secrets: CisHardenSecrets) -> None:
    await client.post("/user/settings/set", json_data={"minimum-password-length": "12"})


async def _harden_cis_1_13(client: Any, _secrets: CisHardenSecrets) -> None:
    try:
        res = await client.get("/system/resource")
        if isinstance(res, dict):
            marker = " ".join(str(res.get(k, "")).lower() for k in ("board-name", "platform", "architecture-name"))
            if "chr" in marker:
                return
    except Exception as exc:
        logger.debug("No se pudo verificar plataforma CHR en CIS-1.13: %s", exc)
    await client.post("/system/routerboard/settings/set", json_data={"protected-routerboot": "enabled"})


async def _harden_cis_1_14(client: Any, _secrets: CisHardenSecrets) -> None:
    for endpoint in ("/ip/smb/set", "/ip/upnp/set"):
        try:
            await client.post(endpoint, json_data={"enabled": "no"})
        except Exception:
            logger.debug("Remediación opcional %s omitida en CIS-1.14", endpoint)


async def _harden_cis_isp_9(client: Any, _secrets: CisHardenSecrets) -> None:
    await client.post("/ip/cloud/set", json_data={"ddns-enabled": "no"})


async def _harden_wifi_collection(client: Any, path: str, patch_payload: dict[str, str]) -> None:
    try:
        profiles = await client.get(path)
        if not isinstance(profiles, list):
            return
        for prof in profiles:
            pid = prof.get(".id") if isinstance(prof, dict) else None
            if pid:
                await client.patch(f"{path}/{pid}", json_data=patch_payload)
    except Exception:
        logger.debug("Remediación Wi-Fi opcional %s omitida en CIS-CORP-9", path)


async def _harden_cis_corp_9(client: Any, _secrets: CisHardenSecrets) -> None:
    await _harden_wifi_collection(client, "/interface/wifi/security", {"disable-pmkid": "yes", "wps": "disable"})
    await _harden_wifi_collection(client, "/interface/wireless/security-profiles", {"disable-pmkid": "yes"})


async def _harden_cis_corp_10(client: Any, _secrets: CisHardenSecrets) -> None:
    try:
        poe_ports = await client.get("/interface/ethernet/poe")
    except Exception as exc:
        logger.debug("Interfaces PoE no disponibles en CIS-CORP-10: %s", exc)
        return
    if not isinstance(poe_ports, list):
        return
    for port in poe_ports:
        if isinstance(port, dict) and str(port.get("poe-out", "")).strip().lower() == "forced-on":
            pid = port.get(".id") or port.get("name")
            if pid:
                await client.patch(f"/interface/ethernet/poe/{pid}", json_data={"poe-out": "auto-on"})


CIS_REMEDIATION_HANDLERS: dict[str, CisRemediatorFn] = {
    "CIS-1.1": _harden_cis_1_1,
    "CIS-1.2": _harden_cis_1_2,
    "CIS-1.3": _harden_cis_1_3,
    "CIS-1.4": _harden_cis_1_4,
    "CIS-1.5": _harden_cis_1_5,
    "CIS-1.6": _harden_cis_1_6,
    "CIS-1.7": _harden_cis_1_7,
    "CIS-1.8": _harden_cis_1_8,
    "CIS-1.9": _harden_cis_1_9,
    "CIS-1.10": _harden_cis_1_10,
    "CIS-1.11": _harden_cis_1_11,
    "CIS-1.13": _harden_cis_1_13,
    "CIS-1.14": _harden_cis_1_14,
    "CIS-2.1": _harden_bgp_md5,
    "CIS-2.2": _harden_cis_2_2,
    "CIS-ISP-1": _harden_cis_isp_1,
    "CIS-ISP-2": _harden_cis_isp_2,
    "CIS-ISP-3": _harden_bgp_md5,
    "CIS-ISP-4": _harden_cis_isp_4,
    "CIS-ISP-5": _harden_cis_isp_5,
    "CIS-ISP-6": _harden_cis_isp_6,
    "CIS-ISP-7": _harden_cis_isp_7,
    "CIS-ISP-8": _harden_cis_isp_8,
    "CIS-ISP-9": _harden_cis_isp_9,
    "CIS-CORP-1": _harden_cis_corp_1,
    "CIS-CORP-2": _harden_cis_corp_2,
    "CIS-CORP-3": _harden_cis_corp_3,
    "CIS-CORP-4": _harden_cis_corp_4,
    "CIS-CORP-5": _harden_cis_corp_5,
    "CIS-CORP-6": _harden_cis_corp_6,
    "CIS-CORP-7": _harden_cis_corp_7,
    "CIS-CORP-8": _harden_cis_corp_8,
    "CIS-CORP-9": _harden_cis_corp_9,
    "CIS-CORP-10": _harden_cis_corp_10,
}


async def _run_cis_remediator(
    code: str,
    client: Any,
    secrets_cfg: CisHardenSecrets,
    has_bgp_key: bool,
) -> tuple[str, str | None]:
    if code in {"CIS-2.1", "CIS-ISP-3"} and not has_bgp_key:
        return "skipped", None
    handler = CIS_REMEDIATION_HANDLERS.get(code)
    if handler is None:
        return "skipped", None
    try:
        await handler(client, secrets_cfg)
        return "applied", None
    except CisPreconditionError as exc:
        logger.info("Directiva %s omitida por precondición faltante: %s", code, exc)
        return "precondition", str(exc)
    except Exception as exc:
        logger.warning("Fallo al aplicar %s en router: %s", code, exc)
        return "failed", str(exc)


async def apply_cis_hardening_directives(
    client: Any,
    target_codes: list[str],
    secrets_cfg: CisHardenSecrets,
) -> dict[str, Any]:
    """Aplica secuencialmente los remediadores CIS seleccionados registrando éxitos, precondiciones y fallos."""
    applied_codes: list[str] = []
    failed_codes: list[str] = []
    skipped_codes: list[str] = []
    precondition_required_codes: list[str] = []
    precondition_details: dict[str, str] = {}
    has_bgp_key = bool(secrets_cfg.bgp_md5_key and secrets_cfg.bgp_md5_key.strip())

    for code in target_codes:
        outcome, detail = await _run_cis_remediator(code, client, secrets_cfg, has_bgp_key)
        if outcome == "applied":
            applied_codes.append(code)
        elif outcome == "precondition":
            precondition_required_codes.append(code)
            precondition_details[code] = detail or "REQUIERE_PRECONDICION"
        elif outcome == "failed":
            failed_codes.append(code)
        else:
            skipped_codes.append(code)

    status_val = "REQUIERE_PRECONDICION" if precondition_required_codes and not applied_codes else "ok"
    return {
        "status": status_val,
        "applied_codes": applied_codes,
        "failed_codes": failed_codes,
        "skipped_codes": skipped_codes,
        "precondition_required_codes": precondition_required_codes,
        "precondition_details": precondition_details,
    }
