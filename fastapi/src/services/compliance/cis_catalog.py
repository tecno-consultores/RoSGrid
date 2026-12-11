# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Catálogo maestro de 36 directivas CIS Benchmark y resolución de políticas por tenant."""

import json
import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from src.redis_layer.client import get_redis_client
from src.schemas.enterprise import CisPoliciesConfigResponse, CisPolicyRule

logger = logging.getLogger(__name__)

CIS_CATALOG_BASE: list[dict[str, Any]] = [
    {
        "code": "CIS-1.1",
        "title": "Deshabilitar servicios inseguros (Telnet, FTP, HTTP sin TLS, API sin TLS)",
        "category": "CONTROL_PLANE",
        "weight": 15,
        "severity": "HIGH",
        "remediation_cmd": "/ip service set telnet,ftp,www,api disabled=yes",
        "profile_target": "ALL",
        "standard_ref": "CIS Benchmark v3.0 § 2.1 / NIST SP 800-123",
        "standard_url": "https://www.cisecurity.org/cis-benchmarks",
        "reference_url": "https://manual.mikrotik.com/docs/getting-started/securing-your-router.md#services-to-disable",
        "rationale": "Los protocolos en texto claro exponen credenciales administrativas y son vulnerables a intercepción y spoofing.",
    },
    {
        "code": "CIS-1.2",
        "title": "Deshabilitar o renombrar usuario administrador por defecto ('admin')",
        "category": "IDENTITY",
        "weight": 10,
        "severity": "HIGH",
        "remediation_cmd": "/user set [find name=admin] disabled=yes",
        "profile_target": "ALL",
        "standard_ref": "CIS Benchmark v3.0 § 1.1 / NIST SP 800-63B",
        "standard_url": "https://pages.nist.gov/800-63-3/sp800-63b.html",
        "reference_url": "https://manual.mikrotik.com/docs/getting-started/securing-your-router.md#users-and-passwords",
        "rationale": "El usuario admin predeterminado es el principal objetivo en ataques automatizados de fuerza bruta.",
    },
    {
        "code": "CIS-1.3",
        "title": "Restricción de direcciones IP autorizadas para WinBox y API REST",
        "category": "MANAGEMENT",
        "weight": 10,
        "severity": "HIGH",
        "remediation_cmd": "/ip service set winbox,www-ssl address=10.0.0.0/8,172.16.0.0/12,192.168.0.0/16",
        "profile_target": "ALL",
        "standard_ref": "CIS Benchmark v3.0 § 2.5 / PCI-DSS v4.0 Req 1.3",
        "standard_url": "https://www.pcisecuritystandards.org/",
        "reference_url": "https://manual.mikrotik.com/docs/getting-started/securing-your-router.md#ip-service-access-restriction",
        "rationale": "Limitar el acceso administrativo a subredes de confianza previene ataques desde el exterior e Internet.",
    },
    {
        "code": "CIS-1.4",
        "title": "Protección contra Open DNS Resolver en interfaces públicas",
        "category": "NETWORK",
        "weight": 10,
        "severity": "CRITICAL",
        "remediation_cmd": "/ip dns set allow-remote-requests=no",
        "profile_target": "ALL",
        "standard_ref": "IETF RFC 5358 / NIST SP 800-41 § 4.3",
        "standard_url": "https://datatracker.ietf.org/doc/html/rfc5358",
        "reference_url": "https://manual.mikrotik.com/docs/getting-started/securing-your-router.md#dns-cache-poisoning",
        "rationale": "Un resolver DNS abierto permite a actores maliciosos utilizar el router como amplificador en ataques DDoS volumétricos.",
    },
    {
        "code": "CIS-1.5",
        "title": "Desactivar MAC-Server y Neighbor Discovery en interfaces WAN",
        "category": "L2_DISCOVERY",
        "weight": 10,
        "severity": "MEDIUM",
        "remediation_cmd": "/tool mac-server set allowed-interface-list=LAN; /ip neighbor discovery-settings set discover-interface-list=LAN",
        "profile_target": "ALL",
        "standard_ref": "CIS Benchmark v3.0 § 2.2 / NIST SP 800-123",
        "standard_url": "https://www.cisecurity.org/cis-benchmarks",
        "reference_url": "https://manual.mikrotik.com/docs/getting-started/securing-your-router.md#neighbor-discovery",
        "rationale": "MNDP, CDP y LLDP transmiten datos de topología e identidad en texto plano en la capa de enlace hacia redes no confiables.",
    },
    {
        "code": "CIS-1.6",
        "title": "Actualización y parches de seguridad de RouterOS y firmware RouterBOOT",
        "category": "MAINTENANCE",
        "weight": 10,
        "severity": "MEDIUM",
        "remediation_cmd": "/system package update install; /system routerboard upgrade",
        "profile_target": "ALL",
        "standard_ref": "CIS Control 7.1 / NIST SP 800-53 SI-2 / ISO 27001",
        "standard_url": "https://csrc.nist.gov/publications/detail/sp/800-53/rev-5/final",
        "reference_url": "https://manual.mikrotik.com/docs/getting-started/installation-and-upgrade/upgrade.md",
        "rationale": "Mantener el sistema operativo y RouterBOOT en la rama de parches estables corrige CVEs y debilidades del kernel.",
    },
    {
        "code": "CIS-1.7",
        "title": "Filtrado estricto de paquetes Bogon / RFC 1918 en interfaz WAN",
        "category": "FIREWALL",
        "weight": 10,
        "severity": "HIGH",
        "remediation_cmd": "/ip firewall raw add chain=prerouting src-address-list=bogons in-interface-list=WAN action=drop",
        "profile_target": "ALL",
        "standard_ref": "IETF RFC 6890 / IETF BCP 84",
        "standard_url": "https://datatracker.ietf.org/doc/html/rfc6890",
        "reference_url": "https://manual.mikrotik.com/docs/getting-started/securing-your-router.md#firewall",
        "rationale": "El tráfico con orígenes privados o no asignados en WAN es indicativo de suplantación de IP (IP spoofing) y ataques DDoS.",
    },
    {
        "code": "CIS-1.8",
        "title": "Defensa dinámica contra ataques de fuerza bruta (Brute-Force SSH/WinBox)",
        "category": "FIREWALL",
        "weight": 10,
        "severity": "HIGH",
        "remediation_cmd": "/ip firewall filter add chain=input protocol=tcp dst-port=22 connection-state=new src-address-list=ssh_stage3 action=add-src-to-address-list address-list=ssh_blacklist address-list-timeout=1d",
        "profile_target": "ALL",
        "standard_ref": "CIS Benchmark v3.0 § 2.6 / MITRE ATT&CK T1110",
        "standard_url": "https://attack.mitre.org/techniques/T1110/",
        "reference_url": "https://manual.mikrotik.com/docs/firewall-and-quality-of-service/user-guides/bruteforce-prevention.md",
        "rationale": "Listas de bloqueo temporales mitigantes limitan la capacidad de escáneres masivos de adivinar claves operativas.",
    },
    {
        "code": "CIS-1.9",
        "title": "Criptografía robusta en túneles (prohibición de DES, 3DES y MD5)",
        "category": "VPN_CRYPTO",
        "weight": 8,
        "severity": "MEDIUM",
        "remediation_cmd": "/ip ipsec profile set default enc-algorithm=aes-256,aes-128-gcm hash-algorithm=sha256",
        "profile_target": "ALL",
        "standard_ref": "NIST SP 800-131A Rev 2 / RFC 8221",
        "standard_url": "https://csrc.nist.gov/pubs/sp/800/131/a/r2/final",
        "reference_url": "https://manual.mikrotik.com/docs/virtual-private-networks/ipsec.md",
        "rationale": "Algoritmos criptográficos deprecados (DES/3DES/MD5) son vulnerables a colisiones y descifrado por fuerza computacional.",
    },
    {
        "code": "CIS-1.10",
        "title": "Aislamiento de la gestión administrativa en VLAN dedicada",
        "category": "SEGMENTATION",
        "weight": 7,
        "severity": "LOW",
        "remediation_cmd": "/interface vlan add name=vlan99-mgmt vlan-id=99 interface=bridge",
        "profile_target": "CORPORATE",
        "standard_ref": "CIS Control 12.2 / NIST SP 800-125B",
        "standard_url": "https://www.cisecurity.org/controls",
        "reference_url": "https://manual.mikrotik.com/docs/bridging-and-switching/#vlan-filtering",
        "rationale": "Separar físicamente o mediante 802.1Q el plano de control y gestión del tráfico de datos de usuarios previene intercepciones.",
    },
    {
        "code": "CIS-1.11",
        "title": "Longitud mínima obligatoria de contraseñas nativas en RouterOS (>= 12 caracteres)",
        "category": "IDENTITY",
        "weight": 6,
        "severity": "MEDIUM",
        "remediation_cmd": "/user settings set minimum-password-length=12",
        "profile_target": "ALL",
        "standard_ref": "CIS Benchmark v3.0 § 1.2 / NIST SP 800-63B",
        "standard_url": "https://pages.nist.gov/800-63-3/sp800-63b.html",
        "reference_url": "https://manual.mikrotik.com/docs/getting-started/securing-your-router.md#users-and-passwords",
        "rationale": "Imponer longitud mínima de 12 caracteres en /user/settings evita contraseñas triviales o susceptibles a ataques de diccionario.",
    },
    {
        "code": "CIS-1.12",
        "title": "Restricción de IP origen en cuentas /user activas y prohibición de usuarios genéricos",
        "category": "IDENTITY",
        "weight": 8,
        "severity": "HIGH",
        "remediation_cmd": "/user set [find disabled=no] address=10.0.0.0/8,172.16.0.0/12,192.168.0.0/16",
        "profile_target": "ALL",
        "standard_ref": "CIS Benchmark v3.0 § 1.3 / PCI-DSS v4.0 Req 8.2",
        "standard_url": "https://www.cisecurity.org/cis-benchmarks",
        "reference_url": "https://manual.mikrotik.com/docs/getting-started/securing-your-router.md#users-and-passwords",
        "rationale": "Acotar el origen IP por cuenta y erradicar nombres predecibles (user, test, root, mikrotik, routeros, engineer) mitiga el uso lateral de credenciales.",
    },
    {
        "code": "CIS-1.13",
        "title": "Protección física de arranque RouterBOOT (protected-routerboot=enabled)",
        "category": "MAINTENANCE",
        "weight": 8,
        "severity": "HIGH",
        "remediation_cmd": "/system routerboard settings set protected-routerboot=enabled",
        "profile_target": "ALL",
        "standard_ref": "CIS Benchmark v3.0 § 1.5 / NIST SP 800-193",
        "standard_url": "https://csrc.nist.gov/publications/detail/sp/800-193/final",
        "reference_url": "https://manual.mikrotik.com/docs/cli-reference/system/routerboard.md#protected-routerboot",
        "rationale": "Activar protected-routerboot impide restablecimientos físicos no autorizados mediante el botón reset o carga Etherboot en hardware RouterBOARD (exento en CHR).",
    },
    {
        "code": "CIS-1.14",
        "title": "Desactivación de servidores SMB (/ip/smb) y UPnP (/ip/upnp)",
        "category": "CONTROL_PLANE",
        "weight": 8,
        "severity": "HIGH",
        "remediation_cmd": "/ip smb set enabled=no; /ip upnp set enabled=no",
        "profile_target": "ALL",
        "standard_ref": "CIS Control 4.8 / OWASP Top 10 A05",
        "standard_url": "https://www.cisecurity.org/controls",
        "reference_url": "https://manual.mikrotik.com/docs/getting-started/securing-your-router.md#services-to-disable",
        "rationale": "SMB y UPnP habilitan compartición de archivos y apertura dinámica de puertos NAT que amplían la superficie de ataque en el plano de control.",
    },
    {
        "code": "CIS-2.1",
        "title": "Seguridad y límites BGP (Prefix-Limit, BGP TCP-AO o MD5)",
        "category": "ROUTING_BGP",
        "weight": 10,
        "severity": "HIGH",
        "remediation_cmd": "/routing bgp connection set [find] tcp-md5-key=yes output.keep-sent-attributes=no",
        "profile_target": "ISP",
        "standard_ref": "RFC 2385 / RFC 5925 / CIS Benchmark v3.0 § 3.2",
        "standard_url": "https://datatracker.ietf.org/doc/html/rfc5925",
        "reference_url": "https://manual.mikrotik.com/docs/cli-reference/routing/bgp/connection.md",
        "rationale": "La autenticación criptográfica en sesiones BGP evita la inyección fraudulenta de prefijos (BGP hijacking) y RST attacks.",
    },
    {
        "code": "CIS-2.2",
        "title": "FastTrack selectivo de alto rendimiento (sin bypass de colas QoS)",
        "category": "PERFORMANCE",
        "weight": 10,
        "severity": "MEDIUM",
        "remediation_cmd": "/ip firewall filter add chain=forward action=fasttrack-connection connection-state=established,related packet-mark=!qos-shaped",
        "profile_target": "ISP",
        "standard_ref": "MikroTik FastPath Architectural Standard",
        "standard_url": "https://manual.mikrotik.com/docs/firewall-and-quality-of-service/packet-flow-in-routeros.md",
        "reference_url": "https://manual.mikrotik.com/docs/firewall-and-quality-of-service/firewall/filter.md",
        "rationale": "FastTrack debe omitir paquetes sujetos a políticas de conformación de tráfico QoS para evitar degradación de la latencia.",
    },
    {
        "code": "CIS-ISP-1",
        "title": "Filtrado de Paquetes Bogon / Martians en Ingress (RFC 1918, RFC 6598, RFC 5737)",
        "category": "FIREWALL",
        "weight": 10,
        "severity": "CRITICAL",
        "remediation_cmd": '/ip firewall raw add chain=prerouting in-interface-list=WAN src-address-list=bogons action=drop comment="CIS-ISP-1: Drop Bogons"',
        "profile_target": "ISP",
        "standard_ref": "IETF RFC 6890 / BCP 84",
        "standard_url": "https://datatracker.ietf.org/doc/html/rfc6890",
        "reference_url": "https://manual.mikrotik.com/docs/getting-started/securing-your-router.md#firewall",
        "rationale": "Descarta paquetes con orígenes no enrutables en el borde WAN antes de que consuman ciclos de CPU en el connection tracker.",
    },
    {
        "code": "CIS-ISP-2",
        "title": "Protección Total contra Open DNS Resolver en WAN",
        "category": "NETWORK",
        "weight": 10,
        "severity": "CRITICAL",
        "remediation_cmd": '/ip firewall filter add chain=input in-interface-list=WAN protocol=udp dst-port=53 action=drop comment="CIS-ISP-2: Block WAN DNS"',
        "profile_target": "ISP",
        "standard_ref": "NIST SP 800-41 § 4.3 / CERT VU#858729",
        "standard_url": "https://csrc.nist.gov/publications/detail/sp/800-41/rev-1/final",
        "reference_url": "https://manual.mikrotik.com/docs/getting-started/securing-your-router.md#dns-cache-poisoning",
        "rationale": "Bloquea consultas DNS entrantes por la interfaz pública, mitigando que el router sea cómplice en ataques de amplificación DNS.",
    },
    {
        "code": "CIS-ISP-3",
        "title": "Autenticación Criptográfica en Vecindades BGP (MD5 / TCP-AO)",
        "category": "ROUTING_BGP",
        "weight": 8,
        "severity": "HIGH",
        "remediation_cmd": "/routing bgp connection set [find] tcp-md5-key=yes",
        "profile_target": "ISP",
        "standard_ref": "RFC 2385 / RFC 5925 / CIS Benchmark v3.0 § 3.2",
        "standard_url": "https://datatracker.ietf.org/doc/html/rfc5925",
        "reference_url": "https://manual.mikrotik.com/docs/cli-reference/routing/bgp/connection.md",
        "rationale": "Exige firma TCP MD5 o TCP-AO en todos los peers BGP eBGP/iBGP para evitar la manipulación de rutas en tránsito.",
    },
    {
        "code": "CIS-ISP-4",
        "title": "Control Plane Policing (CoPP) para Tráfico de Señalización de Red",
        "category": "CONTROL_PLANE",
        "weight": 8,
        "severity": "HIGH",
        "remediation_cmd": '/ip firewall filter add chain=input protocol=tcp dst-port=179 limit=100,50:packet action=accept comment="CIS-ISP-4: CoPP BGP Limit"',
        "profile_target": "ISP",
        "standard_ref": "NSA Router Hardening Guide § 2.1 / CIS Control 4",
        "standard_url": "https://www.cisecurity.org/controls",
        "reference_url": "https://manual.mikrotik.com/docs/getting-started/securing-your-router.md#protect-the-router-itself",
        "rationale": "Establece cuotas y límites de tasa para tráfico de control (BGP, OSPF, ICMP) dirigido a la CPU del router.",
    },
    {
        "code": "CIS-ISP-5",
        "title": "Aislamiento de Gestión Administrativa en Management VRF",
        "category": "MANAGEMENT",
        "weight": 8,
        "severity": "HIGH",
        "remediation_cmd": "/ip service set winbox,www-ssl,ssh vrf=mgmt-vrf",
        "profile_target": "ISP",
        "standard_ref": "NIST SP 800-123 § 5.2 / CIS Benchmark v3.0 § 1.4",
        "standard_url": "https://csrc.nist.gov/publications/detail/sp/800-123/final",
        "reference_url": "https://manual.mikrotik.com/docs/user-guides/routing-and-networking-protocols/vrf.md",
        "rationale": "Aísla las tablas de enrutamiento y servicios administrativos en una VRF separada, inaccesible desde la tabla global de clientes.",
    },
    {
        "code": "CIS-ISP-6",
        "title": "Autenticación Criptográfica OSPFv2/v3 (SHA-256)",
        "category": "ROUTING_BGP",
        "weight": 6,
        "severity": "MEDIUM",
        "remediation_cmd": "/routing ospf interface-template set [find] auth=sha256 auth-key=<GENERADA_POR_ROUTER>",
        "profile_target": "ISP",
        "standard_ref": "RFC 5709 / CIS Benchmark v3.0 § 3.1",
        "standard_url": "https://datatracker.ietf.org/doc/html/rfc5709",
        "reference_url": "https://manual.mikrotik.com/docs/user-guides/routing-and-networking-protocols/unicast/ospf.md",
        "rationale": "Impide que atacantes en la red interna o enlaces de tránsito inyecten rutas espurias o alteren el árbol SPF de OSPF.",
    },
    {
        "code": "CIS-ISP-7",
        "title": "Supresión de ICMP Redirects y Limitación de Respuestas Unreachable",
        "category": "NETWORK",
        "weight": 5,
        "severity": "MEDIUM",
        "remediation_cmd": "/ip settings set send-redirects=no icmp-rate-limit=50",
        "profile_target": "ISP",
        "standard_ref": "RFC 1812 § 4.3.2.7 / NIST SP 800-41",
        "standard_url": "https://datatracker.ietf.org/doc/html/rfc1812",
        "reference_url": "https://manual.mikrotik.com/docs/cli-reference/ip/settings.md",
        "rationale": "Deshabilita el envío de ICMP redirects para mitigar ataques man-in-the-middle y limita la tasa de paquetes de error ICMP.",
    },
    {
        "code": "CIS-ISP-8",
        "title": "Desactivación de Servidores Proxy Web y SOCKS no autorizados",
        "category": "CONTROL_PLANE",
        "weight": 7,
        "severity": "HIGH",
        "remediation_cmd": "/ip proxy set enabled=no; /ip socks set enabled=no",
        "profile_target": "ISP",
        "standard_ref": "CIS Control 9 / OWASP Top 10 A05",
        "standard_url": "https://owasp.org/Top10/A05_2021-Security_Misconfiguration/",
        "reference_url": "https://manual.mikrotik.com/docs/network-management/proxy.md",
        "rationale": "Servidores proxy o SOCKS abiertos o mal configurados pueden ser abusados como pasarelas de anonimización o pivotes de ataque.",
    },
    {
        "code": "CIS-ISP-9",
        "title": "Desactivación de MikroTik Cloud DDNS público (/ip/cloud)",
        "category": "CONTROL_PLANE",
        "weight": 4,
        "severity": "LOW",
        "remediation_cmd": "/ip cloud set ddns-enabled=no",
        "profile_target": "ISP",
        "standard_ref": "CIS Control 4.8 / NSA Router Hardening Guide",
        "standard_url": "https://www.cisecurity.org/controls",
        "reference_url": "https://manual.mikrotik.com/docs/cli-reference/ip/cloud.md",
        "rationale": "Publicar automáticamente la dirección WAN en Cloud DDNS expone routers de borde mediante nombres DNS derivables del número de serie.",
    },
    {
        "code": "CIS-ISP-10",
        "title": "Certificado TLS válido asignado en servicios cifrados www-ssl y api-ssl",
        "category": "CONTROL_PLANE",
        "weight": 7,
        "severity": "HIGH",
        "remediation_cmd": "/ip service set www-ssl,api-ssl certificate=<CERTIFICADO_TLS_VALIDO>",
        "profile_target": "ISP",
        "standard_ref": "CIS Benchmark v3.0 § 2.1 / NIST SP 800-52 Rev 2",
        "standard_url": "https://csrc.nist.gov/publications/detail/sp/800-52/rev-2/final",
        "reference_url": "https://manual.mikrotik.com/docs/getting-started/securing-your-router.md#ip-service",
        "rationale": "Ejecutar www-ssl o api-ssl sin certificado asignado ('none') degrada la identidad TLS y facilita ataques Man-in-the-Middle.",
    },
    {
        "code": "CIS-CORP-1",
        "title": "Desactivación del Servidor Bandwidth-Test ('btest')",
        "category": "MAINTENANCE",
        "weight": 8,
        "severity": "HIGH",
        "remediation_cmd": "/tool bandwidth-server set enabled=no",
        "profile_target": "CORPORATE",
        "standard_ref": "CIS Benchmark v3.0 § 2.4 / MITRE ATT&CK T1499",
        "standard_url": "https://attack.mitre.org/techniques/T1499/",
        "reference_url": "https://manual.mikrotik.com/docs/cli-reference/tool/bandwidth-server.md",
        "rationale": "El servidor de prueba de ancho de banda no autenticado puede agotar la CPU y saturar enlaces WAN corporativos.",
    },
    {
        "code": "CIS-CORP-2",
        "title": "Desactivación de MAC-WinBox y MAC-Telnet en Interfaces de Acceso de Usuario",
        "category": "L2_DISCOVERY",
        "weight": 9,
        "severity": "HIGH",
        "remediation_cmd": "/tool mac-server set allowed-interface-list=none; /tool mac-server mac-winbox set allowed-interface-list=none",
        "profile_target": "CORPORATE",
        "standard_ref": "CIS Benchmark v3.0 § 2.2 / NIST SP 800-123",
        "standard_url": "https://www.cisecurity.org/cis-benchmarks",
        "reference_url": "https://manual.mikrotik.com/docs/getting-started/securing-your-router.md#mac-server",
        "rationale": "El acceso de gestión por dirección MAC elude políticas de firewall IP y no debe operar en puertos de usuarios finales.",
    },
    {
        "code": "CIS-CORP-3",
        "title": "Hardening Estricto de SSH (Solo Llaves Fuertes Ed25519, Deshabilitar Password)",
        "category": "IDENTITY",
        "weight": 9,
        "severity": "HIGH",
        "remediation_cmd": "/ip ssh set always-allow-password-login=no host-key-type=ed25519 strong-crypto=yes",
        "profile_target": "CORPORATE",
        "standard_ref": "CIS Control 4.3 / PCI-DSS v4.0 Req 8.3",
        "standard_url": "https://www.cisecurity.org/controls",
        "reference_url": "https://manual.mikrotik.com/docs/getting-started/securing-your-router.md#ssh-access",
        "rationale": "Impide la autenticación mediante contraseñas vulnerables y restringe SSH a cifrado moderno con llaves públicas Ed25519.",
    },
    {
        "code": "CIS-CORP-4",
        "title": "DHCP Snooping y Option 82 Activos en Bridges de Conmutación",
        "category": "NETWORK",
        "weight": 8,
        "severity": "HIGH",
        "remediation_cmd": "/interface bridge set [find] dhcp-snooping=yes add-dhcp-option82=yes",
        "profile_target": "CORPORATE",
        "standard_ref": "CIS Control 12.1 / NIST SP 800-115",
        "standard_url": "https://csrc.nist.gov/publications/detail/sp/800-115/final",
        "reference_url": "https://manual.mikrotik.com/docs/bridging-and-switching/#dhcp-snooping",
        "rationale": "Bloquea la presencia de servidores DHCP no autorizados (Rogue DHCP) e inyecta Option 82 para trazabilidad de puerto.",
    },
    {
        "code": "CIS-CORP-5",
        "title": "Erradicación de SNMP v1/v2c (Exigencia Exclusiva de SNMPv3 USM con SHA256/AES)",
        "category": "MANAGEMENT",
        "weight": 7,
        "severity": "MEDIUM",
        "remediation_cmd": "/snmp set trap-version=3; /snmp community set [find default=yes] security=private",
        "profile_target": "CORPORATE",
        "standard_ref": "CIS Benchmark v3.0 § 2.8 / NIST SP 800-123 § 5.3",
        "standard_url": "https://www.cisecurity.org/cis-benchmarks",
        "reference_url": "https://manual.mikrotik.com/docs/diagnostics-monitoring-and-troubleshooting/snmp.md",
        "rationale": "SNMP v1/v2c transmite comunidades en texto plano; SNMPv3 provee autenticación criptográfica y cifrado de carga útil.",
    },
    {
        "code": "CIS-CORP-6",
        "title": "Auditoría Forense Completa hacia Syslog Centralizado (Tópicos account, system,info, firewall,info)",
        "category": "MAINTENANCE",
        "weight": 9,
        "severity": "HIGH",
        "remediation_cmd": "/system logging add topics=system,info action=rosgridsyslog; /system logging add topics=account action=rosgridsyslog; /system logging add topics=firewall,info action=rosgridsyslog",
        "profile_target": "CORPORATE",
        "standard_ref": "PCI-DSS v4.0 Req 10.2 / CIS Control 8",
        "standard_url": "https://www.pcisecuritystandards.org/",
        "reference_url": "https://manual.mikrotik.com/docs/diagnostics-monitoring-and-troubleshooting/log.md",
        "rationale": "Garantiza la exportación en tiempo real de eventos de autenticación, cambios de configuración y bloqueos de cortafuegos.",
    },
    {
        "code": "CIS-CORP-7",
        "title": "Desactivación de RoMON y Protocolos de Descubrimiento (MNDP/CDP/LLDP) en Segmentos de Usuario",
        "category": "L2_DISCOVERY",
        "weight": 6,
        "severity": "MEDIUM",
        "remediation_cmd": "/tool romon set enabled=no; /ip neighbor discovery-settings set discover-interface-list=none",
        "profile_target": "CORPORATE",
        "standard_ref": "CIS Benchmark v3.0 § 2.3 / NSA Hardening § 3.4",
        "standard_url": "https://www.cisecurity.org/cis-benchmarks",
        "reference_url": "https://manual.mikrotik.com/docs/management-tools/romon.md",
        "rationale": "RoMON permite administración fuera de banda a nivel L2; debe mantenerse deshabilitado si no se utiliza activamente.",
    },
    {
        "code": "CIS-CORP-8",
        "title": "Cifrado Obligatorio en Respaldos Binarios y Exportaciones (AES-256)",
        "category": "MAINTENANCE",
        "weight": 8,
        "severity": "HIGH",
        "remediation_cmd": '/system scheduler add name=nightly-encrypted-backup start-time=03:00:00 interval=1d on-event="/system backup save encryption=aes-sha256 name=nightly-rosgrid-backup password=<GENERADA_POR_ROUTER>"',
        "profile_target": "CORPORATE",
        "standard_ref": "NIST SP 800-53 CP-9 / GDPR Art. 32 / ISO 27001",
        "standard_url": "https://csrc.nist.gov/publications/detail/sp/800-53/rev-5/final",
        "reference_url": "https://manual.mikrotik.com/docs/getting-started/configuration-management/backup.md",
        "rationale": "Los respaldos contienen credenciales y llaves de la red; deben cifrarse con AES para prevenir exfiltración de secretos.",
    },
    {
        "code": "CIS-CORP-9",
        "title": "Desactivación de PMKID (disable-pmkid=yes) y WPS en interfaces Wi-Fi / Wireless",
        "category": "WIFI_SECURITY",
        "weight": 6,
        "severity": "MEDIUM",
        "remediation_cmd": "/interface wifi security set [find] disable-pmkid=yes wps=disable",
        "profile_target": "CORPORATE",
        "standard_ref": "NIST SP 800-153 / Wi-Fi Alliance WPA3 Security",
        "standard_url": "https://csrc.nist.gov/publications/detail/sp/800-153/final",
        "reference_url": "https://manual.mikrotik.com/docs/networking/wifi.md",
        "rationale": "Habilitar disable-pmkid y desactivar WPS mitiga la captura offline de hashes PMKID y ataques de fuerza bruta sobre PIN WPS.",
    },
    {
        "code": "CIS-CORP-10",
        "title": "Prohibición de PoE en modo 'forced-on' sin detección en puertos Ethernet",
        "category": "MAINTENANCE",
        "weight": 4,
        "severity": "LOW",
        "remediation_cmd": "/interface ethernet poe set [find poe-out=forced-on] poe-out=auto-on",
        "profile_target": "CORPORATE",
        "standard_ref": "IEEE 802.3af/at / MikroTik Electrical Safety",
        "standard_url": "https://standards.ieee.org/ieee/802.3at/4553/",
        "reference_url": "https://manual.mikrotik.com/docs/cli-reference/interface/ethernet.md",
        "rationale": "Forzar alimentación PoE sin autodetección puede dañar interfaces de equipos no compatibles conectados físicamente al switch o router.",
    },
]

CIS_DIRECTIVES_DEF: list[dict[str, Any]] = CIS_CATALOG_BASE


def _is_rule_enabled_for_profile(item: dict[str, Any], profile: str) -> bool:
    target = item["profile_target"]
    if profile == "ISP":
        return target in ("ALL", "ISP") and item["code"] != "CIS-1.10"
    if profile == "DATACENTER":
        return True
    return target in ("ALL", "CORPORATE")


def build_default_cis_rules(profile: str = "CORPORATE") -> list[CisPolicyRule]:
    """Genera el conjunto de directivas por defecto según el perfil de empresa."""
    return [
        CisPolicyRule(
            code=item["code"],
            title=item["title"],
            category=item["category"],
            weight=item["weight"],
            severity=item["severity"],
            enabled=_is_rule_enabled_for_profile(item, profile),
            remediation_cmd=item["remediation_cmd"],
            profile_target=item["profile_target"],
            standard_ref=item.get("standard_ref", ""),
            standard_url=item.get("standard_url", ""),
            reference_url=item.get("reference_url", ""),
            rationale=item.get("rationale", ""),
        )
        for item in CIS_CATALOG_BASE
    ]


def _merge_missing_catalog_rules(saved_rules: list[CisPolicyRule], profile: str) -> list[CisPolicyRule]:
    """Fusiona nuevas directivas del catálogo si la caché KeyDB corresponde a una versión previa (>= 20 y < 36)."""
    if len(saved_rules) < 20 or len(saved_rules) >= len(CIS_CATALOG_BASE):
        return saved_rules
    existing_codes = {r.code for r in saved_rules}
    merged = list(saved_rules)
    for default_rule in build_default_cis_rules(profile):
        if default_rule.code not in existing_codes:
            merged.append(default_rule)
    return merged


_CIS_CACHE_TTL_SECONDS = 86400


def _parse_cached_cis_policies(raw: Any, tenant_id: uuid.UUID) -> CisPoliciesConfigResponse:
    if isinstance(raw, dict):
        data = raw
    else:
        raw_text = raw.decode() if isinstance(raw, bytes) else str(raw)
        data = json.loads(raw_text)
    profile = str(data.get("profile", "CORPORATE"))
    saved_rules = _merge_missing_catalog_rules([CisPolicyRule(**r) for r in data.get("rules", [])], profile)
    return CisPoliciesConfigResponse(
        tenant_id=tenant_id,
        profile=profile,
        updated_at=data.get("updated_at", datetime.now(UTC).isoformat()),
        rules=saved_rules,
    )


async def _load_cis_policies_pg(tenant_id: uuid.UUID, db: Any = None) -> dict[str, Any] | None:
    """Lee Tenant.cis_policies_config_json desde PostgreSQL 17 bajo RLS (REQ-005 / CONS-02)."""
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession

    from src.db.session import async_session_maker, set_tenant_context
    from src.models.core import Tenant

    try:
        if isinstance(db, AsyncSession):
            row = (
                await db.execute(select(Tenant.cis_policies_config_json).where(Tenant.id == tenant_id))
            ).scalar_one_or_none()
            return dict(row) if isinstance(row, dict) else None
        async with async_session_maker() as session:
            await set_tenant_context(session, tenant_id, is_superadmin=False)
            row = (
                await session.execute(select(Tenant.cis_policies_config_json).where(Tenant.id == tenant_id))
            ).scalar_one_or_none()
            return dict(row) if isinstance(row, dict) else None
    except Exception as exc:
        logger.debug("Lectura PG17 de políticas CIS omitida para tenant %s: %s", tenant_id, exc)
        return None


async def get_tenant_cis_policies(
    tenant_id: uuid.UUID,
    redis_factory: Callable[[], Any] | None = None,
    db: Any = None,
) -> CisPoliciesConfigResponse:
    """Recupera la política CIS personalizada desde caché L2 KeyDB o rehidrata desde PG17 (REQ-005)."""
    default_rules = build_default_cis_rules("CORPORATE")
    cache_key = f"rg:{tenant_id}:cis_policies_config"
    try:
        redis = (redis_factory or get_redis_client)()
        raw = await redis.get(cache_key)
        if raw:
            return _parse_cached_cis_policies(raw, tenant_id)
    except Exception as exc:
        logger.debug("Error leyendo políticas CIS de KeyDB para tenant %s: %s", tenant_id, exc)

    pg_data = await _load_cis_policies_pg(tenant_id, db=db)
    if pg_data is not None:
        try:
            redis = (redis_factory or get_redis_client)()
            await redis.set(cache_key, json.dumps(pg_data, ensure_ascii=False), ex=_CIS_CACHE_TTL_SECONDS)
        except Exception as exc:
            logger.debug("No se pudo rehidratar caché KeyDB de políticas CIS: %s", exc)
        return _parse_cached_cis_policies(pg_data, tenant_id)

    return CisPoliciesConfigResponse(
        tenant_id=tenant_id,
        profile="CORPORATE",
        updated_at=datetime.now(UTC).isoformat(),
        rules=default_rules,
    )
