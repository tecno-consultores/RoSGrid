# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Plantillas Golden Baseline por defecto y normalización/diff de Config Drift."""

import difflib

DEFAULT_BASELINE_TEMPLATES: dict[str, str] = {
    "BRANCH": (
        "/ip service set telnet disabled=yes\n"
        "/ip service set ftp disabled=yes\n"
        "/ip service set www disabled=yes\n"
        "/ip service set api disabled=yes\n"
        "/ip service set winbox address=10.0.0.0/8,172.16.0.0/12\n"
        "/ip dns set allow-remote-requests=no servers=1.1.1.1,8.8.8.8\n"
        "/tool mac-server set allowed-interface-list=none\n"
        "/ip neighbor discovery-settings set discover-interface-list=none\n"
        "/system ntp client set enabled=yes servers=pool.ntp.org\n"
        '/ip firewall filter add chain=input connection-state=invalid action=drop comment="Drop invalid input"\n'
        '/ip firewall filter add chain=input protocol=icmp action=accept comment="Accept ICMP"\n'
        '/ip firewall filter add chain=input in-interface-list=WAN action=drop comment="Drop unauthorized WAN input"\n'
    ),
    "EDGE": (
        "/ip service set telnet disabled=yes\n"
        "/ip service set ftp disabled=yes\n"
        "/ip service set www disabled=yes\n"
        "/ip service set api disabled=yes\n"
        "/ip service set winbox address=10.0.0.0/8\n"
        "/ip dns set allow-remote-requests=no\n"
        "/system ntp client set enabled=yes servers=pool.ntp.org\n"
        "/ip firewall filter add chain=input connection-state=invalid action=drop\n"
        "/ip firewall raw add chain=prerouting src-address-list=bogons in-interface-list=WAN action=drop\n"
    ),
    "CORE": (
        "/ip service set telnet disabled=yes\n"
        "/ip service set ftp disabled=yes\n"
        "/ip service set www disabled=yes\n"
        "/ip service set api disabled=yes\n"
        "/system ntp client set enabled=yes servers=10.0.0.1\n"
        "/routing bfd configuration add name=core-bfd min-rx=100ms min-tx=100ms\n"
    ),
    "CAMPUS": (
        "/ip service set telnet disabled=yes\n"
        "/ip service set ftp disabled=yes\n"
        "/ip service set www disabled=yes\n"
        "/ip dns set allow-remote-requests=no\n"
        "/interface bridge set dhcp-snooping=yes\n"
    ),
}

_VOLATILE_COMMENT_MARKERS: tuple[str, ...] = (
    "jan/",
    "feb/",
    "mar/",
    "apr/",
    "may/",
    "jun/",
    "jul/",
    "aug/",
    "sep/",
    "oct/",
    "nov/",
    "dec/",
    "by routeros",
    "model =",
    "serial number =",
)


def _is_volatile_comment(trimmed: str) -> bool:
    if not trimmed.startswith("#"):
        return False
    lowered = trimmed.lower()
    return any(marker in lowered for marker in _VOLATILE_COMMENT_MARKERS)


def normalize_rsc_content(content: str) -> list[str]:
    """Elimina comentarios volátiles, timestamps y cabeceras dinámicas de RouterOS."""
    normalized: list[str] = []
    for line in content.splitlines():
        trimmed = line.strip()
        if not trimmed or _is_volatile_comment(trimmed):
            continue
        normalized.append(trimmed)
    return normalized


def _extract_diff_added_removed(diff_lines: list[str]) -> tuple[list[str], list[str]]:
    added = [line[1:] for line in diff_lines if line.startswith("+") and not line.startswith("+++")]
    removed = [line[1:] for line in diff_lines if line.startswith("-") and not line.startswith("---")]
    return added, removed


def compute_config_drift_diff(
    baseline_content: str,
    active_rsc: str,
    baseline_name: str,
    router_display_name: str,
) -> tuple[bool, list[str], list[str], str]:
    """Computa diferencias semánticas entre la Golden Baseline y la configuración viva."""
    baseline_lines = normalize_rsc_content(baseline_content)
    active_lines = normalize_rsc_content(active_rsc)
    diff_lines = list(
        difflib.unified_diff(
            baseline_lines,
            active_lines,
            fromfile=f"golden://{baseline_name}",
            tofile=f"router://{router_display_name}",
            lineterm="",
        )
    )
    added_lines, removed_lines = _extract_diff_added_removed(diff_lines)
    drift_detected = bool(added_lines or removed_lines)
    diff_unified = (
        "\n".join(diff_lines) if diff_lines else "Sin desviaciones detectadas. Configuración 100% homologada."
    )
    return drift_detected, added_lines, removed_lines, diff_unified
