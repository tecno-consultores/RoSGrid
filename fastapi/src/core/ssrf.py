# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Validador Anti-SSRF unificado (síncrono y asíncrono) para webhooks, colectores SIEM y canales SMTP."""

import asyncio
import ipaddress
import logging
import socket
import urllib.parse
from typing import Any

from src.core.config import settings

logger = logging.getLogger(__name__)

BLOCKED_OUTBOUND_HOSTS: frozenset[str] = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "127.0.0.1",
        "::1",
        "0.0.0.0",  # nosec B104
        "169.254.169.254",
        "metadata.google.internal",
        "localtest.me",
        "rosgrid-db",
        "rosgrid_db",
        "rosgrid-redis",
        "rosgrid_redis",
        "rosgrid-api",
        "rosgrid_api",
        "rosgrid-worker",
        "rosgrid_worker",
        "rosgrid-frontend",
        "rosgrid_frontend",
        "db",
        "redis",
        "keydb",
        "postgres",
    }
)

BLOCKED_DOMAIN_SUFFIXES: tuple[str, ...] = (
    ".localhost",
    ".internal",
    ".localtest.me",
    ".nip.io",
    ".sslip.io",
    ".xip.io",
)

ROUTER_BLOCKED_SUFFIXES: tuple[str, ...] = (".local", *BLOCKED_DOMAIN_SUFFIXES)

ALLOWED_SMTP_PORTS: frozenset[int] = frozenset({25, 465, 587, 2525})
_CGNAT_NETWORK = ipaddress.IPv4Network("100.64.0.0/10")
_THIS_NETWORK_V4 = ipaddress.IPv4Network("0.0.0.0/8")
_NAT64_NETWORK = ipaddress.IPv6Network("64:ff9b::/96")
_NAT64_LOCAL_NETWORK = ipaddress.IPv6Network("64:ff9b:1::/48")
_SIIT_TRANSLATED_NETWORK = ipaddress.IPv6Network("::ffff:0:0:0/96")
_V4_COMPAT_NETWORK = ipaddress.IPv6Network("::/96")
_EMBEDDED_V4_PREFIXES: tuple[ipaddress.IPv6Network, ...] = (
    _NAT64_NETWORK,
    _NAT64_LOCAL_NETWORK,
    _SIIT_TRANSLATED_NETWORK,
)
_IPV6_UNSPECIFIED = ipaddress.IPv6Address("::")
_IPV6_LOOPBACK = ipaddress.IPv6Address("::1")


def _allow_dns_error_fallback() -> bool:
    """Permite tolerar OSError en resolución DNS solo en entornos de prueba offline (test/qa)."""
    env = settings.ROSGRID_ENV.strip().lower()
    return env in {"test", "qa"} or env.startswith(("test_", "qa_"))


def _unwrap_ipv6_tunnels(ip_obj: ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
    """Extrae direcciones IPv4 encapsuladas en IPv6 (mapped, 6to4, Teredo, NAT64, SIIT e IPv4-compat)."""
    nested: list[ipaddress.IPv4Address] = []
    if ip_obj.ipv4_mapped is not None:
        nested.append(ip_obj.ipv4_mapped)
    if ip_obj.sixtofour is not None:
        nested.append(ip_obj.sixtofour)
    if ip_obj.teredo is not None:
        nested.extend(ip_obj.teredo)
    is_v4_compat = ip_obj in _V4_COMPAT_NETWORK and ip_obj not in (_IPV6_UNSPECIFIED, _IPV6_LOOPBACK)
    if is_v4_compat or any(ip_obj in prefix for prefix in _EMBEDDED_V4_PREFIXES):
        nested.append(ipaddress.IPv4Address(int(ip_obj) & 0xFFFFFFFF))
    return nested


def _is_ip_allowed_by_cidrs(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
    allow_cidrs: list[str] | None = None,
) -> bool:
    cidrs = allow_cidrs if allow_cidrs is not None else settings.outbound_allowed_cidrs_list
    for cidr_str in cidrs:
        if not isinstance(cidr_str, str) or not cidr_str.strip():
            continue
        try:
            if ip_obj in ipaddress.ip_network(cidr_str.strip(), strict=False):
                return True
        except (ValueError, TypeError):
            continue
    return False


def _is_ipv6_safe(
    ip_obj: ipaddress.IPv6Address,
    allow_private_cidrs: list[str] | None,
) -> bool:
    nested = _unwrap_ipv6_tunnels(ip_obj)
    if nested and not all(_is_ip_safe(inner, allow_private_cidrs=allow_private_cidrs) for inner in nested):
        return False
    if ip_obj in _NAT64_NETWORK:
        return _is_ip_allowed_by_cidrs(ip_obj, allow_private_cidrs)
    if ip_obj.ipv4_mapped is not None or ip_obj.sixtofour is not None or ip_obj.teredo is not None:
        return True
    if ip_obj.is_private or ip_obj.is_reserved:
        return _is_ip_allowed_by_cidrs(ip_obj, allow_private_cidrs)
    return True


def _is_ip_safe(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_private_cidrs: list[str] | None = None,
) -> bool:
    if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _THIS_NETWORK_V4:
        return False
    if ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_unspecified or ip_obj.is_multicast:
        return False
    if isinstance(ip_obj, ipaddress.IPv6Address):
        return _is_ipv6_safe(ip_obj, allow_private_cidrs)
    if ip_obj in _CGNAT_NETWORK or ip_obj.is_private or ip_obj.is_reserved:
        return _is_ip_allowed_by_cidrs(ip_obj, allow_private_cidrs)
    return True


def _strip_ip_brackets(host: str) -> str:
    """Normaliza host eliminando espacios, puntos finales, corchetes IPv6 y zone-id."""
    clean = (host or "").strip().lower().rstrip(".")
    if clean.startswith("[") and clean.endswith("]"):
        clean = clean[1:-1]
    if "%" in clean and ":" in clean:
        clean = clean.split("%", 1)[0]
    return clean


def _is_noncanonical_ipv4(host: str) -> bool:
    """Detecta literales IPv4 no canónicos (octal, hexadecimal, entero decimal o abreviado)."""
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass
    try:
        socket.inet_aton(host)
        return True
    except OSError:
        return False


def extract_host_from_target(target: str | None) -> str:
    """Extrae el host/IP de una URL o literal destino preservando direcciones IPv6 sin corchetes."""
    raw = str(target or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        bare_candidate = raw[1:-1] if raw.startswith("[") and raw.endswith("]") else raw
        try:
            ipaddress.ip_address(bare_candidate.split("%", 1)[0])
            return bare_candidate
        except ValueError:
            pass
    candidate = raw if "://" in raw else f"https://{raw}"
    parsed = urllib.parse.urlsplit(candidate)
    if parsed.hostname:
        return parsed.hostname
    return raw.split("://")[-1].split("/")[0].strip("[]")


def _validate_hostname_structure(hostname: str) -> bool:
    clean = _strip_ip_brackets(hostname)
    norm = clean.replace("_", "-")
    if (
        not clean
        or clean in BLOCKED_OUTBOUND_HOSTS
        or norm in BLOCKED_OUTBOUND_HOSTS
        or norm.startswith("rosgrid-")
        or clean.endswith(BLOCKED_DOMAIN_SUFFIXES)
        or _is_noncanonical_ipv4(clean)
    ):
        return False
    return True


def _check_router_ip_ssrf(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address, host: str) -> None:
    """Valida que la IP de un router no sea loopback, link-local, no especificada, 0.0.0.0/8 ni multicast."""
    if isinstance(ip_obj, ipaddress.IPv6Address):
        for inner in _unwrap_ipv6_tunnels(ip_obj):
            _check_router_ip_ssrf(inner, host)
    if ip_obj.is_loopback:
        raise ValueError(f"Dirección loopback no permitida para routers: '{host}'")
    if ip_obj.is_link_local:
        raise ValueError(f"Dirección link-local / metadatos cloud no permitida para routers: '{host}'")
    if ip_obj.is_unspecified or ip_obj.is_multicast:
        raise ValueError(f"Dirección no especificada o multicast no permitida para routers: '{host}'")
    if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _THIS_NETWORK_V4:
        raise ValueError(f"Dirección de red local (0.0.0.0/8) no permitida para routers: '{host}'")


def verify_router_host_ssrf(host: str, *, resolve_dns: bool = False) -> None:
    """Valida un host/IP destino de router MikroTik contra SSRF (permite RFC1918/CGNAT, bloquea infra interna)."""
    host_lower = _strip_ip_brackets(host)
    norm_host = host_lower.replace("_", "-")
    if (
        not host_lower
        or host_lower in BLOCKED_OUTBOUND_HOSTS
        or norm_host in BLOCKED_OUTBOUND_HOSTS
        or norm_host.startswith("rosgrid-")
        or host_lower.endswith(ROUTER_BLOCKED_SUFFIXES)
    ):
        raise ValueError(f"Host de infraestructura interna no permitido para routers: '{host}'")
    if _is_noncanonical_ipv4(host_lower):
        raise ValueError(f"Representación IPv4 no canónica no permitida para routers: '{host}'")

    try:
        ip_obj = ipaddress.ip_address(host_lower)
        _check_router_ip_ssrf(ip_obj, host)
        return
    except ValueError as err:
        if "no permitida" in str(err):
            raise

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host_lower, None)
            for info in infos:
                resolved_str = str(info[4][0]).split("%")[0]
                resolved_ip = ipaddress.ip_address(resolved_str)
                _check_router_ip_ssrf(resolved_ip, host)
        except ValueError:
            raise
        except OSError as exc:
            if not _allow_dns_error_fallback():
                raise ValueError(f"No se pudo resolver DNS para host de router '{host}': {exc}") from exc


async def verify_router_host_ssrf_async(host: str, *, resolve_dns: bool = False) -> None:
    """Valida de forma asíncrona (sin bloquear el event loop) un host/IP destino de router MikroTik contra SSRF."""
    host_lower = _strip_ip_brackets(host)
    norm_host = host_lower.replace("_", "-")
    if (
        not host_lower
        or host_lower in BLOCKED_OUTBOUND_HOSTS
        or norm_host in BLOCKED_OUTBOUND_HOSTS
        or norm_host.startswith("rosgrid-")
        or host_lower.endswith(ROUTER_BLOCKED_SUFFIXES)
    ):
        raise ValueError(f"Host de infraestructura interna no permitido para routers: '{host}'")
    if _is_noncanonical_ipv4(host_lower):
        raise ValueError(f"Representación IPv4 no canónica no permitida para routers: '{host}'")

    try:
        ip_obj = ipaddress.ip_address(host_lower)
        _check_router_ip_ssrf(ip_obj, host)
        return
    except ValueError as err:
        if "no permitida" in str(err):
            raise

    if resolve_dns:
        try:
            loop = asyncio.get_running_loop()
            infos = await loop.getaddrinfo(host_lower, None)
            for info in infos:
                resolved_str = str(info[4][0]).split("%")[0]
                resolved_ip = ipaddress.ip_address(resolved_str)
                _check_router_ip_ssrf(resolved_ip, host)
        except ValueError:
            raise
        except OSError as exc:
            if not _allow_dns_error_fallback():
                raise ValueError(f"No se pudo resolver DNS para host de router '{host}': {exc}") from exc


def _all_resolved_ips_safe(infos: list[Any], allow_private_cidrs: list[str] | None) -> bool:
    """Verifica que todas las direcciones devueltas por DNS pasen el filtro anti-SSRF."""
    for info in infos:
        resolved_str = str(info[4][0]).split("%")[0]
        resolved_ip = ipaddress.ip_address(resolved_str)
        if not _is_ip_safe(resolved_ip, allow_private_cidrs=allow_private_cidrs):
            return False
    return True


def is_safe_outbound_url(
    url: str,
    *,
    allow_private_cidrs: list[str] | None = None,
    resolve_dns: bool = True,
) -> bool:
    """Valida de forma síncrona que una URL HTTP/HTTPS saliente sea segura frente a SSRF."""
    try:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        hostname = _strip_ip_brackets(parsed.hostname or "")
        if not _validate_hostname_structure(hostname):
            return False
        try:
            ip_obj = ipaddress.ip_address(hostname)
            return _is_ip_safe(ip_obj, allow_private_cidrs=allow_private_cidrs)
        except ValueError:
            if not resolve_dns:
                return True
            try:
                infos = socket.getaddrinfo(hostname, None, proto=socket.IPPROTO_TCP)
                return _all_resolved_ips_safe(infos, allow_private_cidrs)
            except OSError:
                return _allow_dns_error_fallback()
    except Exception as exc:
        logger.debug("Validación SSRF síncrona rechazada por error inesperado (%s)", type(exc).__name__)
        return False


async def is_safe_outbound_url_async(
    url: str,
    *,
    allow_private_cidrs: list[str] | None = None,
) -> bool:
    """Valida de forma asíncrona (sin bloquear el event loop) una URL saliente frente a SSRF."""
    try:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        hostname = _strip_ip_brackets(parsed.hostname or "")
        if not _validate_hostname_structure(hostname):
            return False
        try:
            ip_obj = ipaddress.ip_address(hostname)
            return _is_ip_safe(ip_obj, allow_private_cidrs=allow_private_cidrs)
        except ValueError:
            try:
                loop = asyncio.get_running_loop()
                infos = await loop.getaddrinfo(hostname, None, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
                return _all_resolved_ips_safe(infos, allow_private_cidrs)
            except OSError:
                return _allow_dns_error_fallback()
    except Exception as exc:
        logger.debug("Validación SSRF asíncrona rechazada por error inesperado (%s)", type(exc).__name__)
        return False


def _parse_smtp_port_and_host(host: str, port: int, allow_localhost_fallback: bool) -> tuple[str | None, bool, int]:
    """Valida puerto y estructura básica de host SMTP; retorna (host_limpio, bypass_localhost, puerto)."""
    try:
        port_int = int(port)
    except (TypeError, ValueError):
        return None, False, 0
    is_whitelisted_e2e_smtp = port_int == 1025 and bool(settings.outbound_allowed_cidrs_list)
    if port_int not in ALLOWED_SMTP_PORTS and not is_whitelisted_e2e_smtp:
        return None, False, 0
    clean_host = _strip_ip_brackets(host)
    if allow_localhost_fallback and clean_host == "localhost":
        return clean_host, True, port_int
    if not _validate_hostname_structure(clean_host):
        return None, False, 0
    return clean_host, False, port_int


def _is_smtp_ip_or_resolved_allowed(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
    port_int: int,
) -> bool:
    if not _is_ip_safe(ip_obj, allow_private_cidrs=None):
        return False
    if port_int == 1025:
        return _is_ip_allowed_by_cidrs(ip_obj, settings.outbound_allowed_cidrs_list)
    return True


def is_safe_smtp_target(
    host: str,
    port: int,
    *,
    allow_localhost_fallback: bool = False,
) -> bool:
    """Valida que un servidor y puerto SMTP no apunten a servicios internos no autorizados."""
    clean_host, bypass, port_int = _parse_smtp_port_and_host(host, port, allow_localhost_fallback)
    if clean_host is None:
        return False
    if bypass:
        return True
    try:
        ip_obj = ipaddress.ip_address(clean_host)
        return _is_smtp_ip_or_resolved_allowed(ip_obj, port_int)
    except ValueError:
        try:
            infos = socket.getaddrinfo(clean_host, None, proto=socket.IPPROTO_TCP)
            return all(
                _is_smtp_ip_or_resolved_allowed(ipaddress.ip_address(str(info[4][0]).split("%")[0]), port_int)
                for info in infos
            )
        except OSError:
            return _allow_dns_error_fallback()


async def is_safe_smtp_target_async(
    host: str,
    port: int,
    *,
    allow_localhost_fallback: bool = False,
) -> bool:
    """Valida de forma asíncrona (sin bloquear el event loop) que un destino SMTP sea seguro frente a SSRF."""
    clean_host, bypass, port_int = _parse_smtp_port_and_host(host, port, allow_localhost_fallback)
    if clean_host is None:
        return False
    if bypass:
        return True
    try:
        ip_obj = ipaddress.ip_address(clean_host)
        return _is_smtp_ip_or_resolved_allowed(ip_obj, port_int)
    except ValueError:
        try:
            loop = asyncio.get_running_loop()
            infos = await loop.getaddrinfo(clean_host, None, proto=socket.IPPROTO_TCP)
            return all(
                _is_smtp_ip_or_resolved_allowed(ipaddress.ip_address(str(info[4][0]).split("%")[0]), port_int)
                for info in infos
            )
        except OSError:
            return _allow_dns_error_fallback()
