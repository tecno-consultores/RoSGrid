#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""Simulador HTTPS/TOFU de MikroTik RouterOS v7 REST API (/rest/*) para E2E."""

from __future__ import annotations

import base64
import binascii
import datetime as dt
import hashlib
import hmac
import json
import os
import pathlib
import tempfile
import time
from typing import Any

import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

SHARED_DIR = pathlib.Path(os.environ.get("E2E_SHARED_DIR", "/tmp/e2e-shared"))
MOCK_PORT = int(os.environ.get("MIKROTIK_MOCK_PORT", "8443"))
DEFAULT_ROUTER_PASSWORD = os.environ.get("E2E_ROUTER_PASSWORD", "MockRouterApiPass2026!")
CHR_HOSTS = {
    h.strip().lower() for h in os.environ.get("MIKROTIK_MOCK_CHR_HOSTS", "mikrotik-mock-chr").split(",") if h.strip()
}


def generate_ephemeral_tls_bundle(
    target_dir: pathlib.Path,
) -> tuple[pathlib.Path, pathlib.Path, str]:
    """Genera certificado X.509 efímero, clave privada PEM y huella DER SHA-256."""
    target_dir.mkdir(parents=True, exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "RoSGrid E2E Simulator"),
            x509.NameAttribute(NameOID.COMMON_NAME, "mikrotik-mock"),
        ]
    )
    now = dt.datetime.now(dt.UTC)
    san = x509.SubjectAlternativeName(
        [
            x509.DNSName("mikrotik-mock"),
            x509.DNSName("mikrotik-mock-1"),
            x509.DNSName("mikrotik-mock-2"),
            x509.DNSName("mikrotik-mock-3"),
            x509.DNSName("mikrotik-mock-4"),
            x509.DNSName("mikrotik-mock-chr"),
        ]
    )
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=30))
        .add_extension(san, critical=False)
        .sign(key, hashes.SHA256())
    )

    cert_path = target_dir / "mikrotik_tls.crt"
    key_path = target_dir / "mikrotik_tls.key"
    fp_path = target_dir / "mikrotik_cert.sha256"

    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    os.chmod(key_path, 0o600)

    der_fp = hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest().lower()
    with tempfile.NamedTemporaryFile("w", dir=target_dir, delete=False, encoding="utf-8") as tmp:
        tmp.write(der_fp + "\n")
        tmp_name = tmp.name
    os.replace(tmp_name, fp_path)
    os.chmod(fp_path, 0o644)
    os.chmod(cert_path, 0o644)
    return cert_path, key_path, der_fp


def _initial_tables() -> dict[str, list[dict[str, Any]]]:
    """Construye tablas base RouterOS v7 por defecto para pruebas E2E."""
    users_table = [
        {
            ".id": "*1",
            "name": "rosgrid-api",
            "group": "full",
            "disabled": "false",
            "password": DEFAULT_ROUTER_PASSWORD,
        },
        {
            ".id": "*2",
            "name": "rosgrid_api_admin",
            "group": "full",
            "disabled": "false",
            "password": DEFAULT_ROUTER_PASSWORD,
        },
    ]
    return {
        "interface": [
            {
                ".id": "*1",
                "name": "ether1-wan",
                "type": "ether",
                "mtu": "1500",
                "running": "true",
                "disabled": "false",
                "mac-address": "D4:CA:6D:11:22:01",
                "rx-byte": "104857600",
                "tx-byte": "52428800",
            },
            {
                ".id": "*2",
                "name": "sfp-sfpplus1-core",
                "type": "ether",
                "mtu": "1500",
                "running": "true",
                "disabled": "false",
                "mac-address": "D4:CA:6D:11:22:02",
                "rx-byte": "204857600",
                "tx-byte": "152428800",
            },
            {
                ".id": "*3",
                "name": "wg-sdwan0",
                "type": "wg",
                "mtu": "1420",
                "running": "true",
                "disabled": "false",
                "mac-address": "00:00:00:00:00:00",
            },
            {
                ".id": "*4",
                "name": "bridge-lan",
                "type": "bridge",
                "mtu": "1500",
                "running": "true",
                "disabled": "false",
            },
        ],
        "interface/ethernet": [
            {
                ".id": "*1",
                "name": "ether1-wan",
                "speed": "1Gbps",
                "running": "true",
                "disabled": "false",
            },
            {
                ".id": "*2",
                "name": "sfp-sfpplus1-core",
                "speed": "10Gbps",
                "sfp-rx-power": "-4.2",
                "sfp-tx-power": "-2.1",
                "sfp-temperature": "41",
                "running": "true",
                "disabled": "false",
            },
        ],
        "interface/bridge": [
            {
                ".id": "*1",
                "name": "bridge-lan",
                "vlan-filtering": "yes",
                "disabled": "false",
            }
        ],
        "interface/bridge/port": [
            {
                ".id": "*1",
                "interface": "ether1-wan",
                "bridge": "bridge-lan",
                "pvid": "1",
                "disabled": "false",
            }
        ],
        "interface/vlan": [
            {
                ".id": "*1",
                "name": "vlan100-mgmt",
                "vlan-id": "100",
                "interface": "bridge-lan",
                "disabled": "false",
            }
        ],
        "interface/wireguard": [
            {
                ".id": "*1",
                "name": "wg-sdwan0",
                "listen-port": "51820",
                "public-key": "MockWgPubKeyForE2ETestsOnly000000000000000=",
                "disabled": "false",
            }
        ],
        "interface/wireguard/peers": [
            {
                ".id": "*1",
                "interface": "wg-sdwan0",
                "public-key": "MockPeerPubKeyForE2ETestsOnly000000000000=",
                "allowed-address": "10.200.0.2/32",
                "disabled": "false",
            }
        ],
        "interface/list": [{".id": "*1", "name": "WAN"}, {".id": "*2", "name": "LAN"}],
        "interface/list/member": [{".id": "*1", "list": "WAN", "interface": "ether1-wan"}],
        "ip/address": [
            {
                ".id": "*1",
                "address": "10.10.0.1/24",
                "network": "10.10.0.0",
                "interface": "ether1-wan",
                "disabled": "false",
            },
            {
                ".id": "*2",
                "address": "172.16.10.1/24",
                "network": "172.16.10.0",
                "interface": "bridge-lan",
                "disabled": "false",
            },
        ],
        "ip/pool": [{".id": "*1", "name": "pool-ftth", "ranges": "100.64.0.10-100.64.0.250"}],
        "ip/dhcp-server": [
            {
                ".id": "*1",
                "name": "dhcp-ftth",
                "interface": "bridge-lan",
                "address-pool": "pool-ftth",
                "disabled": "false",
            }
        ],
        "ip/dhcp-server/network": [{".id": "*1", "address": "100.64.0.0/24", "gateway": "100.64.0.1"}],
        "ip/dhcp-server/lease": [
            {
                ".id": "*1",
                "address": "100.64.0.25",
                "mac-address": "AA:BB:CC:DD:EE:01",
                "host-name": "ONU-Cliente-01",
                "server": "dhcp-ftth",
                "status": "bound",
                "disabled": "false",
            }
        ],
        "ip/dhcp-client": [
            {
                ".id": "*1",
                "interface": "ether1-wan",
                "status": "bound",
                "disabled": "false",
            }
        ],
        "ip/dns/static": [
            {
                ".id": "*1",
                "name": "rosgrid.local",
                "address": "10.10.0.1",
                "disabled": "false",
            }
        ],
        "ip/dns/cache": [
            {
                ".id": "*1",
                "name": "example.com",
                "type": "A",
                "data": "93.184.216.34",
                "ttl": "1d",
                "static": "false",
            }
        ],
        "ip/route": [
            {
                ".id": "*1",
                "dst-address": "0.0.0.0/0",
                "gateway": "10.10.0.254",
                "distance": "1",
                "active": "true",
            }
        ],
        "ip/arp": [
            {
                ".id": "*1",
                "address": "100.64.0.25",
                "mac-address": "AA:BB:CC:DD:EE:01",
                "interface": "bridge-lan",
            }
        ],
        "ip/firewall/filter": [
            {
                ".id": "*1",
                "chain": "input",
                "action": "accept",
                "connection-state": "established,related",
                "comment": "E2E Base Accept",
                "disabled": "false",
            }
        ],
        "ip/firewall/nat": [
            {
                ".id": "*1",
                "chain": "srcnat",
                "action": "masquerade",
                "out-interface-list": "WAN",
                "comment": "E2E NAT",
                "disabled": "false",
            }
        ],
        "ip/firewall/mangle": [],
        "ip/firewall/raw": [],
        "ip/firewall/address-list": [
            {
                ".id": "*1",
                "list": "MGMT_ALLOW",
                "address": "10.0.0.0/8",
                "disabled": "false",
            }
        ],
        "ip/firewall/connection": [
            {
                ".id": "*1",
                "protocol": "tcp",
                "src-address": "100.64.0.25:51234",
                "dst-address": "1.1.1.1:443",
            }
        ],
        "ip/service": [
            {".id": "*1", "name": "www-ssl", "port": "443", "disabled": "false"},
            {".id": "*2", "name": "telnet", "port": "23", "disabled": "true"},
            {".id": "*3", "name": "ftp", "port": "21", "disabled": "false"},
            {".id": "*4", "name": "www", "port": "80", "disabled": "false"},
            {".id": "*5", "name": "ssh", "port": "22", "disabled": "false"},
            {".id": "*6", "name": "api", "port": "8728", "disabled": "false"},
            {".id": "*7", "name": "winbox", "port": "8291", "disabled": "false"},
            {".id": "*8", "name": "api-ssl", "port": "8729", "disabled": "false"},
        ],
        "ip/neighbor": [
            {
                ".id": "*1",
                "identity": "CRS326-Dist-01",
                "interface": "sfp-sfpplus1-core",
                "address": "10.10.0.2",
                "mac-address": "D4:CA:6D:99:88:77",
                "board": "CRS326-24G-2S+",
                "platform": "MikroTik",
            }
        ],
        "ipv6/address": [
            {
                ".id": "*1",
                "address": "2001:db8:10::1/64",
                "interface": "ether1-wan",
                "disabled": "false",
            }
        ],
        "ipv6/route": [
            {
                ".id": "*1",
                "dst-address": "::/0",
                "gateway": "2001:db8:10::fe",
                "active": "true",
            }
        ],
        "ipv6/dhcp-server": [],
        "ipv6/pool": [
            {
                ".id": "*1",
                "name": "pool-v6",
                "prefix": "2001:db8:100::/48",
                "prefix-length": "56",
            }
        ],
        "ipv6/nd": [{".id": "*1", "interface": "bridge-lan", "disabled": "false"}],
        "ipv6/firewall/filter": [],
        "ipv6/firewall/nat": [],
        "ipv6/firewall/mangle": [],
        "ipv6/firewall/raw": [],
        "ipv6/firewall/address-list": [],
        "routing/bgp/connection": [
            {
                ".id": "*1",
                "name": "peer-upstream-isp",
                "as": "65001",
                "remote.address": "198.51.100.1",
                "remote.as": "65000",
                "disabled": "false",
            }
        ],
        "routing/bgp/session": [
            {
                ".id": "*1",
                "name": "peer-upstream-isp-1",
                "remote.address": "198.51.100.1",
                "remote.as": "65000",
                "local.as": "65001",
                "established": "true",
                "uptime": "4d12h",
            }
        ],
        "routing/ospf/instance": [
            {
                ".id": "*1",
                "name": "default-v2",
                "version": "2",
                "router-id": "10.255.0.1",
            }
        ],
        "routing/ospf/area": [
            {
                ".id": "*1",
                "name": "backbone",
                "area-id": "0.0.0.0",
                "instance": "default-v2",
            }
        ],
        "routing/ospf/neighbor": [
            {
                ".id": "*1",
                "address": "10.10.0.2",
                "router-id": "10.255.0.2",
                "state": "Full",
            }
        ],
        "routing/filter/rule": [{".id": "*1", "chain": "bgp-in", "rule": "accept", "disabled": "false"}],
        "ppp/secret": [
            {
                ".id": "*1",
                "name": "cliente_ftth_01",
                "service": "pppoe",
                "profile": "prof-50m",
                "remote-address": "100.64.1.10",
                "caller-id": "AA:BB:CC:DD:EE:02",
                "disabled": "false",
            }
        ],
        "ppp/active": [
            {
                ".id": "*1",
                "name": "cliente_ftth_01",
                "service": "pppoe",
                "address": "100.64.1.10",
                "caller-id": "AA:BB:CC:DD:EE:02",
                "uptime": "12h15m",
            }
        ],
        "ppp/profile": [
            {
                ".id": "*1",
                "name": "prof-50m",
                "only-one": "yes",
                "rate-limit": "50M/50M",
            }
        ],
        "interface/pppoe-server/server": [
            {
                ".id": "*1",
                "service-name": "pppoe-ftth",
                "interface": "bridge-lan",
                "keepalive-timeout": "10",
                "one-session-per-host": "yes",
                "disabled": "false",
            }
        ],
        "queue/simple": [
            {
                ".id": "*1",
                "name": "q-cliente-01",
                "target": "100.64.0.25/32",
                "max-limit": "50M/50M",
                "disabled": "false",
            }
        ],
        "queue/tree": [{".id": "*1", "name": "qt-global", "parent": "global", "max-limit": "1G"}],
        "system/package": [
            {".id": "*1", "name": "routeros", "version": "7.16.1", "disabled": "false", "available": "false"},
            {
                ".id": "*2",
                "name": "wifi-qcom",
                "version": "7.16.1",
                "disabled": "false",
                "available": "false",
            },
            {".id": "*3", "name": "container", "version": "", "disabled": "true", "available": "true"},
            {".id": "*4", "name": "zerotier", "version": "", "disabled": "true", "available": "true"},
        ],
        "system/health": [
            {".id": "*1", "name": "voltage", "value": "24.2", "type": "V"},
            {".id": "*2", "name": "temperature", "value": "38", "type": "C"},
            {".id": "*3", "name": "poe-out-consumption", "value": "14.5", "type": "W"},
        ],
        "tool/netwatch": [
            {
                ".id": "*1",
                "host": "1.1.1.1",
                "interval": "00:00:10",
                "timeout": "00:00:01",
                "status": "up",
                "disabled": "false",
                "comment": "E2E Netwatch Probe",
            }
        ],
        "console/inspect": [
            {"text": "name", "type": "arg", "desc": "Resource name"},
            {"text": "comment", "type": "arg", "desc": "Short comment"},
            {"text": "disabled", "type": "arg", "desc": "Disable entry (yes | no)"},
        ],
        "system/script": [{".id": "*1", "name": "backup-diario", "source": "/export file=e2e"}],
        "system/scheduler": [],
        "system/logging": [{".id": "*1", "topics": "critical", "action": "memory", "disabled": "false"}],
        "system/logging/action": [{".id": "*1", "name": "remote", "target": "remote"}],
        "user": users_table,
        "system/user": users_table,
        "user/active": [{".id": "*1", "name": "rosgrid-api", "via": "rest", "address": "172.18.0.10"}],
        "user/group": [
            {
                ".id": "*1",
                "name": "full",
                "policy": "local,telnet,ssh,ftp,reboot,read,write,policy,test,winbox,password,web,sniff,sensitive,api,romon,rest-api",
            },
            {
                ".id": "*2",
                "name": "rosgrid-api-group",
                "policy": "api,rest-api,read,write,ftp,test,reboot,policy,sensitive",
            },
        ],
        "file": [
            {
                ".id": "*1",
                "name": "rosgrid-backup.rsc",
                "type": "script",
                "size": "256",
                "contents": "/system identity set name=CCR2004-Core-01\n",
            },
            {
                ".id": "*2",
                "name": "rosgrid-e2e.backup",
                "type": "backup",
                "size": "1024",
                "contents": "MOCK_ROS_BACKUP_BINARY",
            },
        ],
        "log": [
            {
                ".id": "*1",
                "time": "12:00:00",
                "topics": "system,info",
                "message": "router boot e2e mock ok",
            }
        ],
        "interface/bridge/vlan": [
            {
                ".id": "*1",
                "bridge": "bridge-lan",
                "vlan-ids": "100",
                "tagged": "ether1-wan",
                "untagged": "",
                "disabled": "false",
            }
        ],
        "interface/ethernet/poe": [
            {
                ".id": "*1",
                "name": "ether5-poe",
                "poe-out": "auto-on",
                "poe-out-status": "delivering-power",
                "poe-out-voltage": "53.2",
                "poe-out-current": "235",
                "poe-out-power": "12.5",
                "disabled": "false",
            }
        ],
        "interface/wifi": [
            {
                ".id": "*1",
                "name": "wifi1",
                "configuration": "cfg-corp",
                "security": "sec-wpa3",
                "disabled": "false",
                "running": "true",
            }
        ],
        "interface/wifi/security": [
            {
                ".id": "*1",
                "name": "sec-wpa3",
                "authentication-types": "wpa2-psk,wpa3-psk",
                "disable-pmkid": "yes",
                "wps": "disable",
            }
        ],
        "interface/wifi/configuration": [
            {
                ".id": "*1",
                "name": "cfg-corp",
                "ssid": "RoSGrid-Corp",
                "security": "sec-wpa3",
                "disabled": "false",
            }
        ],
        "interface/wifi/provisioning": [
            {
                ".id": "*1",
                "action": "create-dynamic-enabled",
                "master-configuration": "cfg-corp",
                "disabled": "false",
            }
        ],
        "interface/wifi/datapath": [
            {
                ".id": "*1",
                "name": "dp-lan",
                "bridge": "bridge-lan",
                "disabled": "false",
            }
        ],
        "interface/wifi/radio": [
            {
                ".id": "*1",
                "radio-mac": "D4:CA:6D:11:22:AA",
                "interface": "wifi1",
                "provisioned": "yes",
            }
        ],
        "interface/wifi/capsman/remote-cap": [
            {
                ".id": "*1",
                "identity": "cAP-ax-01",
                "address": "172.16.10.20",
                "board": "cAPGi-5HaxD2HaxD",
                "state": "authorized",
            }
        ],
        "interface/wifi/registration-table": [],
        "caps-man/configuration": [],
        "caps-man/provisioning": [],
        "caps-man/registration-table": [],
        "caps-man/remote-cap": [],
        "caps-man/security": [],
        "ip/pool/used": [
            {
                ".id": "*1",
                "pool": "pool-ftth",
                "address": "100.64.0.25",
                "owner": "dhcp-ftth",
                "info": "AA:BB:CC:DD:EE:01",
            }
        ],
        "ip/ipsec/profile": [
            {
                ".id": "*1",
                "name": "default",
                "hash-algorithm": "sha256",
                "enc-algorithm": "aes-256",
                "dh-group": "modp2048",
            }
        ],
        "ip/traffic-flow/target": [
            {
                ".id": "*1",
                "dst-address": "10.10.0.10",
                "port": "2055",
                "version": "ipfix",
                "disabled": "false",
            }
        ],
        "ipv6/dhcp-client": [],
        "routing/ospf/interface-template": [
            {
                ".id": "*1",
                "area": "backbone",
                "interfaces": "sfp-sfpplus1-core",
                "auth": "sha256",
                "disabled": "false",
            }
        ],
        "routing/rule": [],
        "routing/table": [{".id": "*1", "name": "main", "fib": "true"}],
        "routing/bfd/configuration": [
            {
                ".id": "*1",
                "interfaces": "all",
                "min-rx": "200ms",
                "min-tx": "200ms",
                "multiplier": "5",
                "disabled": "false",
            }
        ],
        "routing/bfd/session": [
            {
                ".id": "*1",
                "local-address": "10.10.0.1",
                "remote-address": "10.10.0.2",
                "state": "up",
                "uptime": "2d04h10m",
                "vrf": "main",
            }
        ],
        "snmp/community": [
            {
                ".id": "*1",
                "name": "rosgrid-noc",
                "addresses": "10.0.0.0/8",
                "security": "none",
                "read-access": "yes",
                "write-access": "no",
            }
        ],
        "certificate": [],
        "ip/dhcp-server/alert": [],
        "container": [],
        "zerotier": [],
    }


def _singleton_payloads(router_name: str) -> dict[str, dict[str, Any]]:
    now_utc = dt.datetime.now(dt.UTC)
    return {
        "system/identity": {"name": router_name},
        "system/resource": {
            "uptime": "5d04h12m",
            "version": "7.16.1 (stable)",
            "build-time": "2026-10-15 10:00:00",
            "cpu-load": "12",
            "free-memory": "3221225472",
            "total-memory": "4294967296",
            "architecture-name": "arm64",
            "board-name": "CCR2004-16G-2S+",
            "platform": "MikroTik",
        },
        "system/routerboard": {
            "routerboard": "true",
            "model": "CCR2004-16G-2S+",
            "serial-number": "E2E00001CCR",
            "current-firmware": "7.16.1",
            "upgrade-firmware": "7.16.1",
        },
        "system/routerboard/settings": {
            "protected-routerboot": "disabled",
            "silent-boot": "no",
        },
        "system/clock": {
            "time": now_utc.strftime("%H:%M:%S"),
            "date": now_utc.strftime("%Y-%m-%d"),
            "time-zone-name": "America/Caracas",
        },
        "system/ntp/client": {"enabled": "true", "servers": "pool.ntp.org"},
        "system/package/update": {
            "channel": "stable",
            "installed-version": "7.16.1",
            "latest-version": "7.16.1",
        },
        "ip/dns": {"servers": "1.1.1.1,8.8.8.8", "allow-remote-requests": "true"},
        "ip/settings": {"send-redirects": "no", "icmp-rate-limit": "50"},
        "ip/proxy": {"enabled": "no"},
        "ip/socks": {"enabled": "no"},
        "ip/cloud": {"ddns-enabled": "no"},
        "ip/ssh": {"strong-crypto": "yes"},
        "ip/neighbor/discovery-settings": {"discover-interface-list": "none"},
        "ip/traffic-flow": {
            "enabled": "yes",
            "interfaces": "all",
            "cache-entries": "64k",
            "active-flow-timeout": "00:05:00",
            "inactive-flow-timeout": "00:00:15",
        },
        "user/settings": {"minimum-password-length": "12"},
        "snmp": {"enabled": "yes", "trap-version": "2"},
        "tool/bandwidth-server": {"enabled": "no"},
        "tool/mac-server": {"allowed-interface-list": "none"},
        "tool/mac-server/mac-winbox": {"allowed-interface-list": "none"},
        "tool/mac-server/ping": {"enabled": "no"},
        "tool/romon": {"enabled": "no"},
        "interface/wifi/capsman": {
            "enabled": "yes",
            "interfaces": "bridge-lan",
            "ca-certificate": "auto",
            "certificate": "auto",
        },
        "caps-man/manager": {"enabled": "no"},
    }


def _router_name_from_host(host_hdr: str) -> str:
    host = (host_hdr or "").split(":")[0].lower()
    mapping = {
        "mikrotik-mock-1": "CCR2004-Core-01",
        "mikrotik-mock-2": "RB4011-Borde-Naguanagua",
        "mikrotik-mock-3": "CRS326-Dist-01",
        "mikrotik-mock-4": "CCR2116-BNG-01",
        "mikrotik-mock-chr": "CHR-Edge-E2E",
    }
    return mapping.get(host, "CCR2004-Core-01")


def _host_key(host_hdr: str) -> str:
    return (host_hdr or "default").split(":")[0].lower()


def _is_pkg_active(tables: dict[str, list[dict[str, Any]]], pkg_name: str) -> bool:
    for pkg in tables.get("system/package", []):
        if str(pkg.get("name", "")).strip() != pkg_name:
            continue
        if str(pkg.get("disabled", "false")).lower() in {"true", "yes", "1"}:
            return False
        if str(pkg.get("available", "false")).lower() in {"true", "yes", "1"}:
            return False
        return bool(str(pkg.get("version", "")).strip())
    return False


def _parse_proplist(raw_prop: Any) -> list[str]:
    if isinstance(raw_prop, list):
        return [str(p).strip() for p in raw_prop if str(p).strip()]
    if isinstance(raw_prop, str) and raw_prop.strip():
        return [p.strip() for p in raw_prop.split(",") if p.strip()]
    return []


def _apply_rpn_ops(stack: list[bool], ops: str) -> None:
    for op in ops:
        if op == "!" and stack:
            stack.append(not stack.pop())
        elif op == "|" and len(stack) >= 2:
            right = stack.pop()
            left = stack.pop()
            stack.append(left or right)
        elif op == "&" and len(stack) >= 2:
            right = stack.pop()
            left = stack.pop()
            stack.append(left and right)


def _match_query_tokens(row: dict[str, Any], tokens: list[str]) -> bool:
    """Evalúa la pila booleana RPN .query de RouterOS v7 (#|, #&, #!, #|!, #&!)."""
    stack: list[bool] = []
    for tok in tokens:
        s = str(tok).strip()
        if not s:
            continue
        if s.startswith("?#"):
            _apply_rpn_ops(stack, s[2:])
            continue
        if s.startswith("#"):
            _apply_rpn_ops(stack, s[1:])
            continue
        expr = s.lstrip("?=") if s.startswith(("?=", "?", "=")) else s
        if "=" in expr:
            k, v = expr.split("=", 1)
            stack.append(str(row.get(k.strip(), "")) == v.strip())
    return all(stack) if stack else True


def _filter_rows(
    rows: list[dict[str, Any]],
    filters: dict[str, str],
    query_tokens: list[str],
    proplist: list[str],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in rows:
        if any(str(row.get(k, "")) != v for k, v in filters.items()):
            continue
        if query_tokens and not _match_query_tokens(row, query_tokens):
            continue
        if proplist:
            result.append({k: row[k] for k in proplist if k in row})
        else:
            result.append(dict(row))
    return result


def _extract_get_filters(query_params: Any) -> tuple[dict[str, str], list[str], list[str]]:
    filters: dict[str, str] = {}
    query_tokens: list[str] = []
    proplist: list[str] = []
    for k, v in query_params.items():
        clean_k = str(k).lstrip("?")
        if clean_k == ".proplist":
            proplist = _parse_proplist(v)
        elif clean_k == ".query":
            query_tokens.extend(p.strip() for p in str(v).split(",") if p.strip())
        elif clean_k:
            filters[clean_k] = str(v)
    return filters, query_tokens, proplist


def _bad_command_response() -> JSONResponse:
    return JSONResponse(
        {"error": 400, "message": "Bad Request", "detail": "no such command or directory"},
        status_code=400,
    )


def _not_found_response(detail: str = "no such item") -> JSONResponse:
    return JSONResponse(
        {"error": 404, "message": "Not Found", "detail": detail},
        status_code=404,
    )


def _unauthorized_response() -> JSONResponse:
    return JSONResponse(
        {"error": 401, "message": "Unauthorized", "detail": "invalid user name or password (6)"},
        status_code=401,
        headers={"WWW-Authenticate": 'Basic realm="RouterOS REST API"'},
    )


def _sanitize_row(table_key: str, row: dict[str, Any]) -> dict[str, Any]:
    if table_key in {"user", "system/user"} and "password" in row:
        return {k: v for k, v in row.items() if k != "password"}
    return dict(row)


def _verify_basic_auth(request: Request, tables: dict[str, list[dict[str, Any]]]) -> JSONResponse | None:
    auth_header = request.headers.get("authorization", "")
    if not auth_header or not auth_header.lower().startswith("basic "):
        return _unauthorized_response()
    encoded = auth_header[6:].strip()
    if not encoded:
        return _unauthorized_response()
    try:
        decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return _unauthorized_response()
    if ":" not in decoded:
        return _unauthorized_response()
    username, password = decoded.split(":", 1)
    for user_row in tables.get("user", []):
        if str(user_row.get("name", "")) != username:
            continue
        if str(user_row.get("disabled", "false")).lower() in {"true", "yes", "1"}:
            return _unauthorized_response()
        expected = str(user_row.get("password", ""))
        if expected and hmac.compare_digest(expected, password):
            return None
    return _unauthorized_response()


def create_mock_app() -> FastAPI:
    app = FastAPI(title="RoSGrid MikroTik v7 Mock")
    state: dict[str, dict[str, list[dict[str, Any]]]] = {}
    singleton_overrides: dict[str, dict[str, dict[str, Any]]] = {}
    timeout_counters: dict[str, int] = {}
    cpu_spikes: dict[str, dict[str, Any]] = {}
    seq_counter = {"n": 100}

    def get_tables(host: str) -> dict[str, list[dict[str, Any]]]:
        key = _host_key(host)
        if key not in state:
            state[key] = _initial_tables()
        return state[key]

    def _effective_cpu_load(h_key: str, base_cpu: str) -> str:
        spike = cpu_spikes.get(h_key)
        if not spike:
            return base_cpu
        expires_at = spike.get("expires_at")
        if isinstance(expires_at, float):
            if time.monotonic() < expires_at:
                return str(spike["cpu_load"])
            cpu_spikes.pop(h_key, None)
            return base_cpu
        remaining = int(spike.get("remaining_cycles", 0))
        if remaining > 0:
            spike["remaining_cycles"] = remaining - 1
            val = str(spike["cpu_load"])
            if spike["remaining_cycles"] <= 0:
                cpu_spikes.pop(h_key, None)
            return val
        cpu_spikes.pop(h_key, None)
        return base_cpu

    def get_singletons(host: str, *, consume_cpu_spike: bool = False) -> dict[str, dict[str, Any]]:
        key = _host_key(host)
        base = _singleton_payloads(_router_name_from_host(host))
        overrides = singleton_overrides.get(key, {})
        for k, vals in overrides.items():
            if k in base:
                base[k] = {**base[k], **vals}
        if consume_cpu_spike and "system/resource" in base:
            base["system/resource"]["cpu-load"] = _effective_cpu_load(
                key, str(base["system/resource"].get("cpu-load", "12"))
            )
        return base

    def _trigger_safemode_cleanup(
        tables: dict[str, list[dict[str, Any]]], job_prefix: str | tuple[str, ...]
    ) -> list[str]:
        removed: list[str] = []
        scheds = tables.get("system/scheduler", [])
        kept_scheds = []
        for s in scheds:
            name = str(s.get("name", ""))
            if name.startswith(job_prefix):
                removed.append(name)
            else:
                kept_scheds.append(s)
        tables["system/scheduler"] = kept_scheds
        scripts = tables.get("system/script", [])
        tables["system/script"] = [sc for sc in scripts if not str(sc.get("name", "")).startswith(job_prefix)]
        return removed

    async def _parse_json_object(request: Request) -> tuple[dict[str, Any] | None, JSONResponse | None]:
        raw_body = await request.body()
        if not raw_body:
            return {}, None
        try:
            parsed = json.loads(raw_body)
        except ValueError:
            return None, JSONResponse({"error": 400, "detail": "Invalid JSON payload"}, status_code=400)
        if not isinstance(parsed, dict):
            return None, JSONResponse({"error": 400, "detail": "JSON payload must be an object"}, status_code=400)
        return parsed, None

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/__mock/safemode-timeout")
    async def set_safemode_timeout(request: Request) -> JSONResponse:
        body, err = await _parse_json_object(request)
        if err is not None:
            return err
        assert body is not None
        host = _host_key(str(body.get("host", "mikrotik-mock-1")))
        raw_count = body.get("fail_identity_count", 1)
        if isinstance(raw_count, bool):
            return JSONResponse({"error": 400, "detail": "fail_identity_count must be an integer"}, status_code=400)
        try:
            count = int(raw_count)
        except (TypeError, ValueError, OverflowError):
            return JSONResponse({"error": 400, "detail": "fail_identity_count must be an integer"}, status_code=400)
        timeout_counters[host] = max(0, count)
        removed: list[str] = []
        if body.get("trigger_scheduler_rollback"):
            removed = _trigger_safemode_cleanup(get_tables(host), ("rosgrid-safemode-", "rosgrid_safemode_"))
        return JSONResponse({"host": host, "fail_identity_count": timeout_counters[host], "rolled_back": removed})

    @app.post("/__mock/cpu-spike")
    async def set_cpu_spike(request: Request) -> JSONResponse:
        body, err = await _parse_json_object(request)
        if err is not None:
            return err
        assert body is not None
        host = _host_key(str(body.get("host", "mikrotik-mock-1")))
        try:
            cpu_load = max(0, min(100, int(body.get("cpu_load", 96))))
            cycles = int(body.get("cycles", 10))
            duration_sec = float(body.get("duration_seconds", 0))
        except (TypeError, ValueError, OverflowError):
            return JSONResponse({"error": 400, "detail": "Invalid cpu-spike numeric parameter"}, status_code=400)

        if duration_sec > 0:
            cpu_spikes[host] = {
                "cpu_load": str(cpu_load),
                "remaining_cycles": max(cycles, 0),
                "expires_at": time.monotonic() + duration_sec,
            }
            active = True
        elif cycles > 0:
            cpu_spikes[host] = {
                "cpu_load": str(cpu_load),
                "remaining_cycles": cycles,
                "expires_at": None,
            }
            active = True
        else:
            cpu_spikes.pop(host, None)
            active = False

        return JSONResponse(
            {
                "host": host,
                "cpu_load": str(cpu_load),
                "cycles": cycles,
                "duration_seconds": duration_sec,
                "active": active,
            }
        )

    @app.post("/__mock/reset")
    async def reset_mock_state(request: Request) -> JSONResponse:
        body, err = await _parse_json_object(request)
        if err is not None:
            return err
        assert body is not None
        host = body.get("host")
        if host:
            key = _host_key(str(host))
            state.pop(key, None)
            singleton_overrides.pop(key, None)
            timeout_counters.pop(key, None)
            cpu_spikes.pop(key, None)
        else:
            state.clear()
            singleton_overrides.clear()
            timeout_counters.clear()
            cpu_spikes.clear()
        return JSONResponse({"status": "reset"})

    def _synthesize_export_rsc(table_name: str, rows: list[dict[str, Any]], host: str) -> str:
        ts_iso = dt.datetime.now(dt.UTC).strftime("%Y-%m-%d %H:%M:%S")
        rname = _router_name_from_host(host)
        if not table_name:
            return f"# {ts_iso} by RouterOS 7.16.1\n/system identity set name={rname}\n"
        lines = [f"# {ts_iso} by RouterOS 7.16.1", f"/{table_name}"]
        for row in rows:
            attrs = " ".join(
                f'{k}="{v}"' if " " in str(v) else f"{k}={v}"
                for k, v in row.items()
                if k not in {".id", "password"}
            )
            lines.append(f"add {attrs}".strip())
        return "\n".join(lines) + "\n"

    def _handle_move_rpc(table_name: str, payload: dict[str, Any], tables: dict[str, list[dict[str, Any]]]) -> JSONResponse | None:
        if table_name not in tables:
            return None
        rows = tables[table_name]
        raw_nums = payload.get("numbers", "")
        if isinstance(raw_nums, list):
            num_ids = [str(x).strip() for x in raw_nums if str(x).strip()]
        else:
            num_ids = [x.strip() for x in str(raw_nums).split(",") if x.strip()]
        if not num_ids:
            return JSONResponse({"error": 400, "message": "Bad Request", "detail": "missing numbers"}, status_code=400)
        moving = [r for r in rows if str(r.get(".id")) in num_ids or str(r.get("name")) in num_ids]
        if not moving:
            return _not_found_response(f"no such item ({','.join(num_ids)})")
        remaining = [r for r in rows if r not in moving]
        dest_raw = payload.get("destination")
        if dest_raw is not None and str(dest_raw).strip():
            dest_id = str(dest_raw).strip()
            dest_idx = next(
                (i for i, r in enumerate(remaining) if str(r.get(".id")) == dest_id or str(r.get("name")) == dest_id),
                None,
            )
            if dest_idx is None:
                return _not_found_response(f"no such destination ({dest_id})")
            tables[table_name] = remaining[:dest_idx] + moving + remaining[dest_idx:]
        else:
            tables[table_name] = remaining + moving
        return JSONResponse([])

    async def _handle_rpc(subpath: str, payload: dict[str, Any], host: str, headers: Any) -> JSONResponse | None:
        tables = get_tables(host)
        if subpath in {"tool/ping", "ping"}:
            addr = str(payload.get("address", "8.8.8.8"))
            try:
                cnt = max(1, min(int(payload.get("count", 1) or 1), 20))
            except (TypeError, ValueError, OverflowError):
                cnt = 1
            return JSONResponse(
                [
                    {
                        "seq": str(i),
                        "host": addr,
                        "size": "56",
                        "ttl": "57",
                        "time": "2ms",
                        "sent": "1",
                        "received": "1",
                        "packet-loss": "0",
                        "avg-rtt": "2ms",
                    }
                    for i in range(cnt)
                ]
            )
        if subpath in {"tool/traceroute", "traceroute"}:
            addr = str(payload.get("address", "8.8.8.8"))
            return JSONResponse(
                [
                    {"address": "10.10.0.254", "loss": "0", "last": "1.2ms"},
                    {"address": addr, "loss": "0", "last": "4.5ms"},
                ]
            )
        if subpath in {"tool/torch", "torch"}:
            return JSONResponse(
                [
                    {
                        "tx": "125000",
                        "rx": "384000",
                        "protocol": "tcp",
                        "src-address": "100.64.0.25",
                    }
                ]
            )
        if subpath == "interface/monitor-traffic":
            return JSONResponse(
                [
                    {
                        "name": str(payload.get("interface", "ether1-wan")),
                        "rx-bits-per-second": "15400000",
                        "tx-bits-per-second": "4200000",
                    }
                ]
            )
        if subpath == "interface/ethernet/monitor":
            target = str(payload.get("numbers", "sfp-sfpplus1-core"))
            eth_row = next(
                (
                    r
                    for r in tables.get("interface/ethernet", [])
                    if str(r.get(".id")) == target or str(r.get("name")) == target
                ),
                None,
            )
            iface_name = str(eth_row.get("name", target)) if eth_row else target
            return JSONResponse(
                [
                    {
                        "name": iface_name,
                        "status": "link-ok",
                        "rate": str(eth_row.get("speed", "10Gbps")) if eth_row else "10Gbps",
                        "full-duplex": "true",
                        "sfp-module-present": "true",
                        "sfp-vendor-name": "MikroTik",
                        "sfp-vendor-part-number": "S+85DLC03D",
                        "sfp-wavelength": "850",
                        "sfp-temperature": str(eth_row.get("sfp-temperature", "41")) if eth_row else "41",
                        "sfp-supply-voltage": "3.28",
                        "sfp-tx-bias-current": "6.4",
                        "sfp-tx-power": str(eth_row.get("sfp-tx-power", "-2.1")) if eth_row else "-2.1",
                        "sfp-rx-power": str(eth_row.get("sfp-rx-power", "-4.2")) if eth_row else "-4.2",
                    }
                ]
            )
        if subpath == "interface/ethernet/cable-test":
            target = str(payload.get("numbers", "ether1-wan"))
            eth_row = next(
                (
                    r
                    for r in tables.get("interface/ethernet", [])
                    if str(r.get(".id")) == target or str(r.get("name")) == target
                ),
                None,
            )
            iface_name = str(eth_row.get("name", target)) if eth_row else target
            return JSONResponse(
                [
                    {
                        "name": iface_name,
                        "status": "link-ok",
                        "pair-1-status": "ok",
                        "pair-1-cable-distance": "18",
                        "pair-2-status": "ok",
                        "pair-2-cable-distance": "18",
                        "pair-3-status": "ok",
                        "pair-3-cable-distance": "18",
                        "pair-4-status": "ok",
                        "pair-4-cable-distance": "18",
                    }
                ]
            )
        if subpath == "interface/ethernet/poe/monitor":
            target = str(payload.get("numbers", "ether5-poe"))
            poe_rows = tables.get("interface/ethernet/poe", [])
            poe_row = next(
                (r for r in poe_rows if str(r.get(".id")) == target or str(r.get("name")) == target),
                poe_rows[0] if poe_rows else {"name": target},
            )
            return JSONResponse(
                [
                    {
                        "name": str(poe_row.get("name", target)),
                        "poe-out": str(poe_row.get("poe-out", "auto-on")),
                        "poe-out-status": str(poe_row.get("poe-out-status", "delivering-power")),
                        "poe-out-voltage": str(poe_row.get("poe-out-voltage", "53.2")),
                        "poe-out-current": str(poe_row.get("poe-out-current", "235")),
                        "poe-out-power": str(poe_row.get("poe-out-power", "12.5")),
                    }
                ]
            )
        if subpath == "export" or subpath.endswith("/export"):
            sub_table = "" if subpath == "export" else subpath[: -len("/export")]
            if sub_table and sub_table not in tables and sub_table not in _singleton_payloads(""):
                return None
            rsc_text = _synthesize_export_rsc(sub_table, tables.get(sub_table, []), host)
            fname = str(payload.get("file", "")).strip()
            if fname:
                out_name = fname if fname.endswith(".rsc") else f"{fname}.rsc"
                seq_counter["n"] += 1
                tables["file"].append(
                    {
                        ".id": f"*{seq_counter['n']}",
                        "name": out_name,
                        "type": "script",
                        "size": str(len(rsc_text)),
                        "contents": rsc_text,
                    }
                )
            return JSONResponse({"ret": rsc_text})
        if subpath.endswith("/move"):
            return _handle_move_rpc(subpath[: -len("/move")], payload, tables)
        if subpath == "console/inspect":
            return JSONResponse(tables.get("console/inspect", []))
        if subpath == "system/package/update/check-for-updates":
            return JSONResponse(
                [
                    {
                        "channel": str(payload.get("channel", "stable")),
                        "installed-version": "7.16.1",
                        "latest-version": "7.16.1",
                        "status": "System is already up to date",
                    }
                ]
            )
        if subpath == "system/package/update/install":
            if str(headers.get("x-mock-update-error", "")).lower() == "true":
                return JSONResponse([{"status": "ERROR: bad HTTP response"}])
            return JSONResponse([{"status": "Downloaded, please reboot router to upgrade it"}])
        if subpath == "tool/fetch":
            dst_path = str(payload.get("dst-path", "")).strip()
            if dst_path:
                seq_counter["n"] += 1
                tables["file"].append(
                    {
                        ".id": f"*{seq_counter['n']}",
                        "name": dst_path,
                        "type": "package" if dst_path.endswith(".npk") else "file",
                        "size": "20971520",
                    }
                )
            data_val = "7.16.1\n" if str(payload.get("output", "")) == "user" else ""
            return JSONResponse([{"status": "finished", "downloaded": "20480", "total": "20480", "data": data_val}])
        if subpath == "system/script/run":
            target = str(payload.get("number") or payload.get("name") or "")
            if target.startswith(("rosgrid-safemode-", "rosgrid_safemode_")):
                _trigger_safemode_cleanup(tables, target)
            return JSONResponse({"status": "ok", "executed": target})
        if subpath == "system/backup/load":
            bname = str(payload.get("name", "")).strip()
            if not bname:
                return JSONResponse({"error": 400, "message": "Bad Request", "detail": "missing backup name"}, status_code=400)
            return JSONResponse({"status": "ok", "loaded": bname})
        if subpath == "file/get":
            target = str(payload.get("number") or payload.get("name") or "")
            found = next(
                (r for r in tables.get("file", []) if str(r.get(".id")) == target or str(r.get("name")) == target),
                None,
            )
            if found is None:
                return _not_found_response(f"no such file ({target})")
            return JSONResponse({"ret": str(found.get("contents", ""))})
        if subpath == "interface/wifi/radio/provision" or (
            (subpath.startswith("interface/wifi/radio/") or subpath.startswith("caps-man/remote-cap/"))
            and subpath.endswith("/provision")
        ):
            return JSONResponse({"status": "ok"})
        if subpath == "interface/wifi/quick-setup":
            ssid = str(payload.get("ssid", "RoSGrid-Quick")).strip()
            seq_counter["n"] += 1
            tables["interface/wifi/configuration"].append(
                {".id": f"*{seq_counter['n']}", "name": f"cfg-{ssid}", "ssid": ssid, "disabled": "false"}
            )
            return JSONResponse({"status": "ok", "ssid": ssid})
        if subpath == "ip/dhcp-server/lease/make-static":
            target = str(payload.get("numbers") or payload.get(".id") or "")
            row = next(
                (r for r in tables.get("ip/dhcp-server/lease", []) if str(r.get(".id")) == target),
                None,
            )
            if row is None:
                return _not_found_response(f"no such lease ({target})")
            row["dynamic"] = "false"
            return JSONResponse(row)
        if subpath == "ppp/active/remove":
            target = str(payload.get("numbers") or payload.get(".id") or "")
            before = len(tables.get("ppp/active", []))
            tables["ppp/active"] = [r for r in tables.get("ppp/active", []) if str(r.get(".id")) != target]
            if len(tables["ppp/active"]) == before:
                return _not_found_response(f"no such active session ({target})")
            return JSONResponse([])
        if subpath.endswith("/print"):
            table_name = subpath[: -len("/print")]
            if table_name == "system/resource":
                singletons = get_singletons(host, consume_cpu_spike=True)
                return JSONResponse([singletons["system/resource"]])
            if table_name in _singleton_payloads(""):
                singletons = get_singletons(host)
                return JSONResponse([singletons[table_name]])
            if table_name not in tables:
                return None
            rows = tables[table_name]
            filters = {k.lstrip("?="): str(v) for k, v in payload.items() if k.startswith("?")}
            q_tokens = payload.get(".query", [])
            if not isinstance(q_tokens, list):
                q_tokens = [str(q_tokens)]
            plist = _parse_proplist(payload.get(".proplist"))
            filtered = _filter_rows(rows, filters, [str(x) for x in q_tokens], plist)
            return JSONResponse([_sanitize_row(table_name, r) for r in filtered])
        if subpath in {
            "system/backup/save",
            "system/reboot",
            "system/package/update/set",
            "system/routerboard/settings/set",
            "system/routerboard/upgrade",
            "ip/dns/cache/flush",
            "ip/dhcp-client/release",
            "ip/dhcp-client/renew",
            "ip/traffic-flow/flush",
            "certificate/export-certificate",
            "import",
        }:
            return JSONResponse({"status": "ok"})
        if subpath.endswith("/set"):
            table_name = subpath[:-4]
            if table_name not in tables:
                return None
            raw_nums = payload.get("numbers")
            if raw_nums is None or raw_nums == "":
                raw_nums = payload.get(".id", "")
            if isinstance(raw_nums, list):
                num_ids = [str(x).strip() for x in raw_nums if str(x).strip()]
            else:
                num_ids = [x.strip() for x in str(raw_nums).split(",") if x.strip()]
            if not num_ids:
                return JSONResponse(
                    {"error": 400, "message": "Bad Request", "detail": "missing numbers"},
                    status_code=400,
                )
            matched = [
                r
                for r in tables[table_name]
                if any(
                    str(r.get(field)) in num_ids
                    for field in (".id", "name", "interface")
                    if r.get(field) is not None
                )
            ]
            if not matched:
                return _not_found_response(f"no such item ({','.join(num_ids)})")
            updates = {k: v for k, v in payload.items() if k not in {"numbers", ".id"}}
            for row in matched:
                row.update(updates)
            return JSONResponse([])
        return None

    @app.api_route("/rest/{subpath:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def rest_catchall(subpath: str, request: Request) -> Response:
        clean_path = subpath.strip("/")
        host_hdr = request.headers.get("host", "mikrotik-mock-1")
        h_key = _host_key(host_hdr)
        tables = get_tables(host_hdr)

        auth_err = _verify_basic_auth(request, tables)
        if auth_err is not None:
            return auth_err

        if clean_path == "system/identity" and (
            timeout_counters.get(h_key, 0) > 0
            or str(request.headers.get("x-mock-safemode-timeout", "")).lower() == "true"
        ):
            if timeout_counters.get(h_key, 0) > 0:
                timeout_counters[h_key] -= 1
            return JSONResponse(
                {"error": 504, "message": "Gateway Timeout", "detail": "Simulated Safe Mode connectivity loss"},
                status_code=504,
            )

        is_chr = h_key in CHR_HOSTS or str(request.headers.get("x-mock-router-type", "")).lower() == "chr"
        if is_chr and clean_path.startswith("system/routerboard"):
            return JSONResponse(
                {"error": 400, "message": "Bad Request", "detail": "no such command or directory (routerboard)"},
                status_code=400,
            )

        pkg_root = clean_path.split("/")[0]
        if pkg_root in {"container", "zerotier"} and not _is_pkg_active(tables, pkg_root):
            return JSONResponse(
                {"error": 400, "message": "Bad Request", "detail": f"no such command or directory ({pkg_root})"},
                status_code=400,
            )

        payload: dict[str, Any] = {}
        if request.method in {"POST", "PUT", "PATCH"}:
            try:
                raw = await request.json()
                if isinstance(raw, dict):
                    payload = raw
            except (ValueError, UnicodeDecodeError):
                payload = {}

        if request.method == "POST":
            rpc_resp = await _handle_rpc(clean_path, payload, host_hdr, request.headers)
            if rpc_resp is not None:
                return rpc_resp

        singleton_key = clean_path.removesuffix("/set")
        singletons = get_singletons(
            host_hdr,
            consume_cpu_spike=(request.method == "GET" and singleton_key == "system/resource"),
        )
        if singleton_key in singletons:
            if request.method == "GET":
                return JSONResponse(singletons[singleton_key])
            if request.method == "DELETE":
                return JSONResponse(
                    {"error": 400, "message": "Bad Request", "detail": f"cannot delete singleton ({singleton_key})"},
                    status_code=400,
                )
            singleton_overrides.setdefault(h_key, {}).setdefault(singleton_key, {}).update(payload)
            return JSONResponse({**singletons[singleton_key], **payload})

        parts = clean_path.split("/")
        item_id = None
        is_add_path = clean_path.endswith("/add")
        table_key = clean_path[:-4] if is_add_path else clean_path
        if (
            clean_path not in tables
            and not is_add_path
            and len(parts) >= 2
            and "/".join(parts[:-1]) in tables
        ):
            item_id = parts[-1]
            table_key = "/".join(parts[:-1])

        if table_key not in tables:
            return _bad_command_response()

        rows = tables[table_key]
        if request.method == "GET":
            if item_id:
                found = next(
                    (r for r in rows if str(r.get(".id")) == item_id or str(r.get("name")) == item_id),
                    None,
                )
                return JSONResponse(
                    _sanitize_row(table_key, found) if found is not None else {},
                    status_code=200 if found else 404,
                )
            filters, query_tokens, proplist = _extract_get_filters(request.query_params)
            if filters or query_tokens or proplist:
                filtered = _filter_rows(rows, filters, query_tokens, proplist)
                return JSONResponse([_sanitize_row(table_key, r) for r in filtered])
            return JSONResponse([_sanitize_row(table_key, r) for r in rows])

        if request.method in {"PUT", "POST"}:
            if item_id is not None:
                return _bad_command_response()
            seq_counter["n"] += 1
            new_row = {".id": f"*{seq_counter['n']}", **payload}
            rows.append(new_row)
            return JSONResponse(_sanitize_row(table_key, new_row), status_code=201 if request.method == "PUT" else 200)

        if request.method == "PATCH":
            if not item_id:
                return _not_found_response("missing item id")
            target = next(
                (r for r in rows if str(r.get(".id")) == str(item_id) or str(r.get("name")) == str(item_id)),
                None,
            )
            if target is None:
                return _not_found_response(f"no such item ({item_id})")
            target.update(payload)
            return JSONResponse(_sanitize_row(table_key, target))

        if not item_id:
            return _not_found_response("missing item id")
        kept = [r for r in rows if str(r.get(".id")) != str(item_id) and str(r.get("name")) != str(item_id)]
        if len(kept) == len(rows):
            return _not_found_response(f"no such item ({item_id})")
        tables[table_key] = kept
        return Response(status_code=204)

    return app


app = create_mock_app()

if __name__ == "__main__":
    cert_path, key_path, der_fp = generate_ephemeral_tls_bundle(SHARED_DIR)
    print(f"[mikrotik_mock_server] Cert TLS TOFU SHA-256={der_fp} escrito en {SHARED_DIR}")
    uvicorn.run(
        app,
        host="0.0.0.0",  # nosec B104
        port=MOCK_PORT,
        ssl_certfile=str(cert_path),
        ssl_keyfile=str(key_path),
        log_level="warning",
    )


__all__ = ["app", "create_mock_app", "generate_ephemeral_tls_bundle"]
