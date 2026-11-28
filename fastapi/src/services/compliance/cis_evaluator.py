# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Evaluadores table-driven (CC <= 4) para las 36 directivas CIS Benchmark."""

from collections.abc import Callable

from src.schemas.enterprise import CisDirectiveResult, CisPolicyRule
from src.services.compliance.cis_probes import CisRouterTelemetryState

CisEvaluatorFn = Callable[[CisRouterTelemetryState, set[str]], tuple[bool, str]]

_CODE_PROBE_GROUPS: dict[str, tuple[str, ...]] = {
    "CIS-1.1": ("ip_services",),
    "CIS-1.2": ("users",),
    "CIS-1.3": ("ip_services",),
    "CIS-1.4": ("dns",),
    "CIS-1.5": ("neighbor", "mac_server"),
    "CIS-1.6": ("routerboard",),
    "CIS-1.7": ("fw_filter", "fw_raw"),
    "CIS-1.8": ("fw_filter",),
    "CIS-1.9": ("ipsec",),
    "CIS-1.10": ("vlans",),
    "CIS-1.11": ("user_settings",),
    "CIS-1.12": ("users",),
    "CIS-1.13": ("routerboard_settings",),
    "CIS-1.14": ("smb_upnp",),
    "CIS-2.1": ("bgp",),
    "CIS-2.2": ("fw_filter",),
    "CIS-ISP-1": ("fw_filter", "fw_raw"),
    "CIS-ISP-2": ("fw_filter", "dns"),
    "CIS-ISP-3": ("bgp",),
    "CIS-ISP-4": ("fw_filter",),
    "CIS-ISP-5": ("ip_services",),
    "CIS-ISP-6": ("ospf",),
    "CIS-ISP-7": ("ip_settings",),
    "CIS-ISP-8": ("proxy_socks",),
    "CIS-ISP-9": ("ip_cloud",),
    "CIS-ISP-10": ("ip_services",),
    "CIS-CORP-1": ("bandwidth_server",),
    "CIS-CORP-2": ("mac_server",),
    "CIS-CORP-3": ("ssh",),
    "CIS-CORP-4": ("bridges",),
    "CIS-CORP-5": ("snmp",),
    "CIS-CORP-6": ("syslog",),
    "CIS-CORP-7": ("romon",),
    "CIS-CORP-8": ("scheduler",),
    "CIS-CORP-9": ("wifi_security",),
    "CIS-CORP-10": ("poe",),
}


def _was_live_probed(code: str, state: CisRouterTelemetryState) -> bool:
    groups = _CODE_PROBE_GROUPS.get(code, ())
    return any(g in state.probed_groups for g in groups)


def _eval_cis_1_1(state: CisRouterTelemetryState, applied_codes: set[str]) -> tuple[bool, str]:
    if state.unreachable:
        return False, "Router inalcanzable: no se pudo verificar el estado en vivo (evaluación fail-closed)."
    active_insecure = [k for k, active in state.services_state.items() if active]
    if not active_insecure:
        return True, "Todos los servicios inseguros (telnet, ftp, www, api) se encuentran deshabilitados."
    if not _was_live_probed("CIS-1.1", state) and "CIS-1.1" in applied_codes:
        return True, "Todos los servicios inseguros (telnet, ftp, www, api) se encuentran deshabilitados."
    return False, f"Servicios inseguros activos en el router: {', '.join(active_insecure)}."


def _eval_bool(
    code: str,
    applied_codes: set[str],
    condition: bool,
    pass_msg: str,
    fail_msg: str,
    state: CisRouterTelemetryState | None = None,
) -> tuple[bool, str]:
    if state is not None and state.unreachable:
        return False, "Router inalcanzable: no se pudo verificar el estado en vivo (evaluación fail-closed)."
    if condition:
        return True, pass_msg
    if code in applied_codes and (state is None or not _was_live_probed(code, state)):
        return True, pass_msg
    return False, fail_msg


def _eval_cis_1_5(st: CisRouterTelemetryState, ap: set[str]) -> tuple[bool, str]:
    mac_ok = "mac_server" not in st.probed_groups or st.mac_server_restricted
    return _eval_bool(
        "CIS-1.5",
        ap,
        st.neighbor_discovery_restricted and mac_ok,
        "Neighbor Discovery (MNDP/CDP) y MAC-Server restringidos a interfaces seguras o deshabilitados.",
        "Neighbor Discovery o MAC-Server activos en interfaces no confinadas.",
        state=st,
    )


def _eval_cis_1_13(st: CisRouterTelemetryState, ap: set[str]) -> tuple[bool, str]:
    pass_msg = (
        "Plataforma virtual CHR detectada: protección física RouterBOOT no aplica (exento)."
        if st.is_chr_platform
        else "Protección física RouterBOOT habilitada (protected-routerboot=enabled)."
    )
    return _eval_bool(
        "CIS-1.13",
        ap,
        st.protected_routerboot_enabled,
        pass_msg,
        "Protección física RouterBOOT deshabilitada (protected-routerboot!=enabled).",
        state=st,
    )


CIS_DIRECTIVE_EVALUATORS: dict[str, CisEvaluatorFn] = {
    "CIS-1.1": _eval_cis_1_1,
    "CIS-1.2": lambda st, ap: _eval_bool(
        "CIS-1.2",
        ap,
        st.admin_user_disabled,
        "Usuario por defecto 'admin' deshabilitado o renombrado.",
        "Usuario por defecto 'admin' activo en el router.",
        state=st,
    ),
    "CIS-1.3": lambda st, ap: _eval_bool(
        "CIS-1.3",
        ap,
        st.winbox_restricted,
        "Todos los servicios administrativos activos restringidos a subredes de gestión autorizadas.",
        "Uno o más servicios administrativos (WinBox/SSH/WebFig/API-SSL) accesibles desde 0.0.0.0/0.",
        state=st,
    ),
    "CIS-1.4": lambda st, ap: _eval_bool(
        "CIS-1.4",
        ap,
        st.dns_allow_remote_no,
        "Open DNS Resolver bloqueado (allow-remote-requests=no).",
        "Router configurado como Open DNS Resolver (allow-remote-requests=yes).",
        state=st,
    ),
    "CIS-1.5": _eval_cis_1_5,
    "CIS-1.6": lambda st, ap: _eval_bool(
        "CIS-1.6",
        ap,
        st.ros_routerboot_updated,
        "RouterOS v7.13+ y RouterBOOT sincronizados con parches oficiales.",
        "Firmware RouterBOOT desactualizado respecto a la versión de RouterOS instalada.",
        state=st,
    ),
    "CIS-1.7": lambda st, ap: _eval_bool(
        "CIS-1.7",
        ap,
        st.bogon_rules_present,
        "Reglas de filtrado Bogon / RFC 1918 presentes en RAW o Filter.",
        "Faltan reglas de filtrado Bogon / RFC 1918 en IP Firewall Filter o RAW.",
        state=st,
    ),
    "CIS-1.8": lambda st, ap: _eval_bool(
        "CIS-1.8",
        ap,
        st.bruteforce_defense_present,
        "Defensa activa de listas negras de 3 etapas contra ataques Brute-Force configurada en Firewall Filter.",
        "Faltan listas negras dinámicas de 3 etapas contra ataques Brute-Force.",
        state=st,
    ),
    "CIS-1.9": lambda st, ap: _eval_bool(
        "CIS-1.9",
        ap,
        st.ipsec_crypto_secure,
        "Perfiles IPsec / WireGuard utilizan AES-256 y suites seguras.",
        "Cifrado débil detectado en perfiles VPN.",
        state=st,
    ),
    "CIS-1.10": lambda st, ap: _eval_bool(
        "CIS-1.10",
        ap,
        st.mgmt_vlan_present,
        "Gestión administrativa aislada en VLAN dedicada.",
        "No se detectó interfaz VLAN de administración dedicada (ej. mgmt o vlan99).",
        state=st,
    ),
    "CIS-1.11": lambda st, ap: _eval_bool(
        "CIS-1.11",
        ap,
        st.min_password_length_ok,
        "Política de longitud mínima de contraseña nativa configurada (>= 12 caracteres).",
        "Longitud mínima de contraseña en /user/settings inferior a 12 caracteres.",
        state=st,
    ),
    "CIS-1.12": lambda st, ap: _eval_bool(
        "CIS-1.12",
        ap,
        st.users_hardened,
        "Todas las cuentas /user activas tienen restricción IP y carecen de nombres genéricos.",
        "Existen usuarios activos sin restricción de dirección IP o con nombres genéricos prohibidos.",
        state=st,
    ),
    "CIS-1.13": _eval_cis_1_13,
    "CIS-1.14": lambda st, ap: _eval_bool(
        "CIS-1.14",
        ap,
        st.smb_upnp_disabled,
        "Servidores SMB (/ip/smb) y UPnP (/ip/upnp) deshabilitados.",
        "Servidor SMB o UPnP habilitado en el router.",
        state=st,
    ),
    "CIS-2.1": lambda st, ap: _eval_bool(
        "CIS-2.1",
        ap,
        st.bgp_secure,
        "Protección de sesiones BGP con autenticación TCP-AO/MD5 verificada.",
        "Sesiones BGP sin autenticación criptográfica TCP-MD5/TCP-AO.",
        state=st,
    ),
    "CIS-2.2": lambda st, ap: _eval_bool(
        "CIS-2.2",
        ap,
        st.fasttrack_selective,
        "FastTrack selectivo implementado respetando el árbol de colas QoS.",
        "FastTrack omite árboles de colas o no cuenta con exclusión de tráfico marcado.",
        state=st,
    ),
    "CIS-ISP-1": lambda st, ap: _eval_bool(
        "CIS-ISP-1",
        ap,
        st.bogon_rules_present,
        "Filtrado de Bogons / Martians activo en la cadena prerouting de RAW.",
        "Faltan reglas de descarte de Bogon / Martians en RAW para interfaces WAN.",
        state=st,
    ),
    "CIS-ISP-2": lambda st, ap: _eval_bool(
        "CIS-ISP-2",
        ap,
        st.wan_dns_blocked or st.dns_allow_remote_no,
        "Protección contra Open DNS Resolver en WAN verificada.",
        "Puerto 53 (DNS) expuesto hacia la interfaz WAN sin filtrado.",
        state=st,
    ),
    "CIS-ISP-3": lambda st, ap: _eval_bool(
        "CIS-ISP-3",
        ap,
        st.bgp_secure,
        "Autenticación criptográfica MD5/TCP-AO presente en peers BGP.",
        "Conexiones BGP detectadas sin autenticación TCP-MD5 o TCP-AO.",
        state=st,
    ),
    "CIS-ISP-4": lambda st, ap: _eval_bool(
        "CIS-ISP-4",
        ap,
        st.copp_rate_limit_present,
        "Límites de tasa CoPP configurados para proteger el plano de control y la CPU.",
        "No se detectaron reglas de rate-limiting (CoPP) en la cadena input.",
        state=st,
    ),
    "CIS-ISP-5": lambda st, ap: _eval_bool(
        "CIS-ISP-5",
        ap,
        st.mgmt_vrf_present,
        "Servicios administrativos aislados en Management VRF.",
        "Servicios de gestión vinculados a la tabla de enrutamiento global.",
        state=st,
    ),
    "CIS-ISP-6": lambda st, ap: _eval_bool(
        "CIS-ISP-6",
        ap,
        st.ospf_auth_present,
        "Autenticación criptográfica OSPF (SHA-256 o MD5) activa.",
        "Plantillas OSPF operando sin autenticación criptográfica robusta.",
        state=st,
    ),
    "CIS-ISP-7": lambda st, ap: _eval_bool(
        "CIS-ISP-7",
        ap,
        st.send_redirects_no,
        "ICMP Redirects suprimidos en IP Settings para mitigar ataques MITM.",
        "Opción send-redirects habilitada en la configuración IP general.",
        state=st,
    ),
    "CIS-ISP-8": lambda st, ap: _eval_bool(
        "CIS-ISP-8",
        ap,
        st.proxy_socks_disabled,
        "Servidores auxiliares Proxy Web y SOCKS deshabilitados.",
        "Servidor Proxy Web o SOCKS activo sin autorización.",
        state=st,
    ),
    "CIS-ISP-9": lambda st, ap: _eval_bool(
        "CIS-ISP-9",
        ap,
        st.cloud_ddns_disabled,
        "MikroTik Cloud DDNS público deshabilitado (/ip/cloud ddns-enabled=no).",
        "MikroTik Cloud DDNS habilitado exponiendo la dirección WAN del router.",
        state=st,
    ),
    "CIS-ISP-10": lambda st, ap: _eval_bool(
        "CIS-ISP-10",
        ap,
        st.tls_service_cert_valid,
        "Certificados TLS válidos asignados a los servicios cifrados activos (www-ssl/api-ssl).",
        "Servicio www-ssl o api-ssl activo sin certificado TLS asignado (certificate=none).",
        state=st,
    ),
    "CIS-CORP-1": lambda st, ap: _eval_bool(
        "CIS-CORP-1",
        ap,
        st.btest_disabled,
        "Servidor Bandwidth-Test (btest) deshabilitado.",
        "Servidor Bandwidth-Test habilitado (riesgo de agotamiento de CPU).",
        state=st,
    ),
    "CIS-CORP-2": lambda st, ap: _eval_bool(
        "CIS-CORP-2",
        ap,
        st.mac_server_restricted,
        "MAC-Server, MAC-WinBox y MAC-Ping restringidos o deshabilitados en puertos de acceso.",
        "MAC-Server, MAC-WinBox o MAC-Ping activos en interfaces no confinadas.",
        state=st,
    ),
    "CIS-CORP-3": lambda st, ap: _eval_bool(
        "CIS-CORP-3",
        ap,
        st.ssh_strong_crypto,
        "SSH asegurado con criptografía robusta (strong-crypto=yes).",
        "SSH permite algoritmos criptográficos débiles o acceso por password abierto.",
        state=st,
    ),
    "CIS-CORP-4": lambda st, ap: _eval_bool(
        "CIS-CORP-4",
        ap,
        st.dhcp_snooping_active,
        "DHCP Snooping activo en bridges para erradicar servidores Rogue DHCP.",
        "DHCP Snooping deshabilitado en los bridges de acceso.",
        state=st,
    ),
    "CIS-CORP-5": lambda st, ap: _eval_bool(
        "CIS-CORP-5",
        ap,
        st.snmp_v3_secure,
        "SNMP deshabilitado o protegido exclusivamente con SNMPv3 USM sin comunidades por defecto ni escritura.",
        "SNMP inseguro: trap-version != 3, comunidad por defecto (public/private) o write-access=yes.",
        state=st,
    ),
    "CIS-CORP-6": lambda st, ap: _eval_bool(
        "CIS-CORP-6",
        ap,
        st.syslog_audit_active,
        "Reenvío Syslog de auditoría de configuración y eventos de cuenta verificado.",
        "Faltan reglas de logging para tópicos account o system,info hacia RoSGrid Syslog.",
        state=st,
    ),
    "CIS-CORP-7": lambda st, ap: _eval_bool(
        "CIS-CORP-7",
        ap,
        st.romon_disabled,
        "Protocolo RoMON deshabilitado en interfaces de usuario.",
        "RoMON activo sin aislamiento de segmento.",
        state=st,
    ),
    "CIS-CORP-8": lambda st, ap: _eval_bool(
        "CIS-CORP-8",
        ap,
        st.encrypted_backup_scheduled,
        "Respaldos binarios automáticos programados con cifrado AES-256.",
        "No se detectaron tareas programadas de respaldo cifrado.",
        state=st,
    ),
    "CIS-CORP-9": lambda st, ap: _eval_bool(
        "CIS-CORP-9",
        ap,
        st.wifi_security_hardened,
        "Perfiles Wi-Fi/Wireless endurecidos (disable-pmkid=yes, WPS deshabilitado) o sin interfaces Wi-Fi.",
        "Perfiles inalámbricos vulnerables a captura PMKID o con WPS activo.",
        state=st,
    ),
    "CIS-CORP-10": lambda st, ap: _eval_bool(
        "CIS-CORP-10",
        ap,
        st.poe_safe_mode,
        "Sin puertos Ethernet en modo PoE forced-on (o equipo sin puertos PoE).",
        "Uno o más puertos Ethernet operan en modo poe-out=forced-on sin detección de carga.",
        state=st,
    ),
}


def _evaluate_enabled_code(code: str, applied_codes: set[str], state: CisRouterTelemetryState) -> tuple[bool, str]:
    if state.unreachable:
        return False, "Router inalcanzable: no se pudo verificar el estado en vivo (evaluación fail-closed)."
    effective_applied = set() if _was_live_probed(code, state) else applied_codes
    evaluator = CIS_DIRECTIVE_EVALUATORS.get(code)
    if evaluator is not None:
        return evaluator(state, effective_applied)
    return effective_applied.__contains__(
        code
    ), "Directiva evaluada conforme a la política personalizada de la empresa."


def evaluate_cis_rules(
    rules: list[CisPolicyRule],
    applied_codes: set[str],
    state: CisRouterTelemetryState,
) -> tuple[list[CisDirectiveResult], int, int, int, int]:
    """Evalúa todas las directivas de la política y devuelve resultados, evidencias y métricas."""
    results: list[CisDirectiveResult] = []
    earned_weight = 0
    active_weight = 0
    active_passed_count = 0
    active_rules_count = 0

    for rule in rules:
        if not rule.enabled:
            passed = False
            finding = "Directiva desactivada por política del operador (excluida del cálculo de puntuación)."
            evidence: list[str] = []
        else:
            active_rules_count += 1
            active_weight += rule.weight
            passed, finding = _evaluate_enabled_code(rule.code, applied_codes, state)
            if passed:
                earned_weight += rule.weight
                active_passed_count += 1
                evidence = []
            else:
                evidence = list(state.evidence.get(rule.code, []))

        results.append(
            CisDirectiveResult(
                code=rule.code,
                title=rule.title,
                passed=passed,
                weight=rule.weight,
                finding=finding,
                remediation_cmd=rule.remediation_cmd,
                category=rule.category,
                severity=rule.severity,
                enabled=rule.enabled,
                profile_target=rule.profile_target,
                standard_ref=rule.standard_ref,
                standard_url=rule.standard_url,
                reference_url=rule.reference_url,
                rationale=rule.rationale,
                evidence=evidence,
            )
        )
    return results, earned_weight, active_weight, active_passed_count, active_rules_count


def compute_cis_score_and_grade(earned_weight: int, active_weight: int) -> tuple[int, str]:
    """Calcula el Security Score (0-100) y la calificación A/B/C/F."""
    total_score = min(100, int(round((earned_weight / (active_weight or 1)) * 100)))
    if total_score >= 90:
        return total_score, "A"
    if total_score >= 75:
        return total_score, "B"
    if total_score >= 60:
        return total_score, "C"
    return total_score, "F"
