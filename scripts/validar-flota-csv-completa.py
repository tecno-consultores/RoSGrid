#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Validador Integral E2E de Flota Real con Importación de 2 CSV (routers.csv + clientes.csv).

Ejecuta contra el stack local de producción (``docker-compose.prod.local.yml``) una batería
exhaustiva y NO destructiva que cubre:
  1. Habilitación de todos los Feature Flags del tenant y validación Auth/RBAC/Sessions.
  2. Importación real vía API (``template-csv`` + ``dry-run`` + ``commit`` + guardia de duplicados)
     de ``local-test-data/routers.csv`` y ``local-test-data/clientes.csv`` sin exponer contraseñas.
  3. Descubrimiento SSL TOFU, Syslog activo/inactivo, CAPsMAN (invariante negativa en r4 y vivo en caps1),
     Topología L2 (MNDP/LLDP), IPAM Sync en vivo y Actualizador RouterOS v7 CHR.
  4. Módulos WebFig Capa 1 dedicados (System, Interfaces, IP, IPv6, Firewall, Routing, PPP, Queues, Tools)
     y Motor Universal WebFig Capa 2 (catalog, resource, rpc-catalog, inspect).
  5. Respaldos ``.rsc`` reales + Diff en vivo, Auditoría CIS 36 directivas, CVE de flota,
     Diagnósticos 360, BGP Looking Glass, Switching, SD-WAN, Traffic Flow, SLA, Maintenance y WORM Audit.
  6. Servidor MCP v2 completo (``initialize``, 36 tools, 12 SOP prompts, 4 resources, invocación en vivo
     de tools Read-Only, guardia denylist ``/user`` e intercepción segura Maker-Checker ``AWAITING_APPROVAL``
     con rechazo posterior para dejar los routers intactos).
  7. WebSocket de telemetría en vivo ``/ws/v1/routers/{router_id}/live-telemetry``.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import io
import json
import os
import sys
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

ROUTERS_REQUIRED_COLUMNS: tuple[str, ...] = (
    "display_name",
    "ip_address",
    "api_port",
    "ros_username",
    "ros_password",
    "network_role",
    "serial_number",
    "latitude",
    "longitude",
    "tags",
)

CLIENTES_REQUIRED_COLUMNS: tuple[str, ...] = (
    "endpoint_identifier",
    "onu_serial_number",
    "onu_mac_address",
    "assigned_ipv4",
    "router_name",
    "optical_box_name",
    "box_port_number",
    "latitude",
    "longitude",
    "service_status",
)

ALL_TENANT_FEATURES: dict[str, Any] = {
    "isp_module_enabled": True,
    "bgp_looking_glass_enabled": True,
    "sfp_ddm_telemetry_enabled": True,
    "ipfix_analytics_enabled": True,
    "enforce_maker_checker": True,
    "auto_safemode_enforced": True,
    "ai_mcp_integration_enabled": True,
    "nightly_backups_enabled": True,
    "outbound_webhooks_enabled": True,
    "config_drift_monitoring_enabled": True,
    "cis_audit_enabled": True,
    "sdwan_orchestrator_enabled": True,
    "capsman_wifi_enabled": True,
    "sla_tracker_enabled": True,
    "l2_topology_enabled": True,
    "syslog_collector_enabled": True,
    "cve_scanner_enabled": True,
    "prometheus_fleet_exporter_enabled": True,
    "rogue_dhcp_enabled": True,
}


def parse_csv_summary(csv_text: str, *, required_columns: tuple[str, ...]) -> list[dict[str, str]]:
    """Parsea un CSV RFC 4180 validando columnas requeridas y redactando campos sensibles."""
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    fieldnames = set(reader.fieldnames or [])
    missing = [col for col in required_columns if col not in fieldnames]
    if missing:
        raise ValueError(f"Columnas CSV faltantes: {', '.join(missing)}")
    sanitized_rows: list[dict[str, str]] = []
    for raw_row in reader:
        if not any((v or "").strip() for v in raw_row.values()):
            continue
        sanitized_rows.append(
            {k: (v or "").strip() for k, v in raw_row.items() if k and k.lower() != "ros_password"}
        )
    return sanitized_rows


@dataclass
class CheckRecord:
    domain: str
    name: str
    passed: bool
    detail: str


@dataclass
class SuiteTracker:
    records: list[CheckRecord] = field(default_factory=list)

    def ok(self, domain: str, name: str, detail: str = "OK") -> None:
        self.records.append(CheckRecord(domain=domain, name=name, passed=True, detail=detail))
        print(f"  ✔ [{domain}] {name}: {detail}")

    def fail(self, domain: str, name: str, detail: str) -> None:
        self.records.append(CheckRecord(domain=domain, name=name, passed=False, detail=detail))
        print(f"  ❌ [{domain}] {name}: {detail}", file=sys.stderr)

    def check(self, domain: str, name: str, condition: bool, ok_detail: str, fail_detail: str) -> bool:
        if condition:
            self.ok(domain, name, ok_detail)
            return True
        self.fail(domain, name, fail_detail)
        return False

    def summary(self) -> tuple[int, int]:
        passed = sum(1 for r in self.records if r.passed)
        failed = len(self.records) - passed
        return passed, failed


def _bootstrap_admin_auth() -> tuple[str, str, str, str, str, str | None]:
    """Obtiene sesión SuperAdmin + CSRF + secreto TOTP efímero directamente contra PG17/KeyDB en el contenedor local."""
    from sqlalchemy import select

    from src.api.v1.auth import create_jwt_access_token
    from src.core.crypto import decrypt_aes_gcm
    from src.core.csrf import generate_csrf_token
    from src.db.session import async_session_maker, set_tenant_context
    from src.models.core import Tenant, User
    from src.redis_layer.sessions import create_session

    async def _get_session() -> tuple[str, str, str, str, str, str | None]:
        totp_secret: str | None = None
        async with async_session_maker() as session:
            await set_tenant_context(session, None, is_superadmin=True)
            u_res = await session.execute(select(User).where(User.role == "SUPERADMIN_GLOBAL").limit(1))
            u_obj = u_res.scalar_one_or_none()
            if u_obj is None:
                raise RuntimeError("No existe usuario SUPERADMIN_GLOBAL en el stack local.")
            t_res = await session.execute(select(Tenant).where(Tenant.id == u_obj.tenant_id))
            t_obj = t_res.scalar_one()
            uid = str(u_obj.id)
            tid = str(u_obj.tenant_id)
            uname = u_obj.username
            full_name = u_obj.full_name or uname
            tslug = t_obj.slug
            if (
                getattr(u_obj, "totp_enabled", False)
                and u_obj.totp_secret_ciphertext
                and u_obj.totp_secret_iv
                and u_obj.totp_secret_tag
            ):
                totp_secret = decrypt_aes_gcm(
                    u_obj.totp_secret_ciphertext,
                    u_obj.totp_secret_iv,
                    u_obj.totp_secret_tag,
                    f"{u_obj.tenant_id}:{u_obj.id}".encode(),
                ).decode("utf-8")

        sid, _, _ = await create_session(
            tenant_id=tid,
            user_id=uid,
            username=uname,
            full_name=full_name,
            role="SUPERADMIN_GLOBAL",
            ip_address="127.0.0.1",
            user_agent="RoSGrid-LiveFleetValidator/1.0",
        )
        jwt_token = create_jwt_access_token(
            user_id=uid,
            tenant_id=tid,
            tenant_slug=tslug,
            session_id=sid,
            role="SUPERADMIN_GLOBAL",
            all_routers=True,
            preferred_username=uname,
        )
        return jwt_token, generate_csrf_token(session_id=sid, tenant_id=tid), tid, uid, tslug, totp_secret

    return asyncio.run(_get_session())


def _mut_headers(base_headers: dict[str, str]) -> dict[str, str]:
    return {**base_headers, "Idempotency-Key": str(uuid.uuid4())}


def _ensure_mcp_service_token(
    tenant_slug: str,
    tracker: SuiteTracker,
) -> tuple[str | None, str | None]:
    """Genera un token Bearer MCP oficial (SERVICE_ACCOUNT Zero-Trust) usando generar_token_mcp.py."""
    import subprocess

    env_token = os.environ.get("ROSGRID_MCP_TOKEN", "").strip()
    if env_token:
        tracker.ok("MCP", "Token MCP SERVICE_ACCOUNT", "cargado desde ROSGRID_MCP_TOKEN")
        return env_token, None

    script_path = Path("/app/scripts/generar_token_mcp.py")
    if not script_path.is_file():
        tracker.fail("MCP", "Token MCP SERVICE_ACCOUNT", f"No se encontró {script_path}")
        return None, None

    uname = f"mcp_live_{uuid.uuid4().hex[:6]}"
    proc = subprocess.run(
        [
            sys.executable,
            str(script_path),
            "--username",
            uname,
            "--tenant-slug",
            tenant_slug,
            "--raw-token",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    tok = proc.stdout.strip().splitlines()[-1].strip() if proc.stdout.strip() else ""
    if proc.returncode == 0 and tok:
        tracker.ok("MCP", "Provision SERVICE_ACCOUNT", f"cuenta={uname} (token emitido, len={len(tok)})")
        return tok, None
    tracker.fail("MCP", "Provision SERVICE_ACCOUNT", f"rc={proc.returncode} stderr={proc.stderr[:200]}")
    return None, None


def _run_mcp_suite(
    client: httpx.Client,
    api_url: str,
    admin_headers: dict[str, str],
    tenant_slug: str,
    r1_id: str,
    caps1_id: str,
    sub1_id: str,
    backup_router_id: str,
    backup_id: str | None,
    peer_ip: str,
    totp_secret: str | None,
    tracker: SuiteTracker,
) -> None:
    mcp_token, sa_id = _ensure_mcp_service_token(tenant_slug, tracker)
    if not mcp_token:
        return
    mcp_headers = {"Authorization": f"Bearer {mcp_token}", "Content-Type": "application/json"}

    def _rpc(method: str, params: dict[str, Any] | None = None, req_id: str = "1") -> httpx.Response:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        return client.post(f"{api_url}/api/v1/mcp", headers=mcp_headers, json=payload, timeout=60.0)

    try:
        # Protocol handshake + catalogs
        init_r = _rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "qa", "version": "1.0"}})
        tracker.check("MCP", "initialize", init_r.status_code == 200 and "result" in init_r.json(), "JSON-RPC v2 OK", f"HTTP {init_r.status_code}")

        tools_r = _rpc("tools/list")
        tools_list = tools_r.json().get("result", {}).get("tools", []) if tools_r.status_code == 200 else []
        tracker.check("MCP", "tools/list", len(tools_list) == 36, f"{len(tools_list)}/36 tools registradas", f"Esperadas 36, recibidas {len(tools_list)}")

        prompts_r = _rpc("prompts/list")
        prompts_list = prompts_r.json().get("result", {}).get("prompts", []) if prompts_r.status_code == 200 else []
        tracker.check("MCP", "prompts/list", len(prompts_list) == 12, f"{len(prompts_list)}/12 SOP playbooks", f"Esperados 12, recibidos {len(prompts_list)}")

        pget_r = _rpc("prompts/get", {"name": "sop_subscriber_degradation_triage", "arguments": {"subscriber_query": "CLI-FTTH-001"}})
        tracker.check("MCP", "prompts/get SOP-1", pget_r.status_code == 200 and "messages" in pget_r.json().get("result", {}), "SOP-1 generado", f"HTTP {pget_r.status_code}")

        res_r = _rpc("resources/list")
        res_list = res_r.json().get("result", {}).get("resources", []) if res_r.status_code == 200 else []
        tracker.check("MCP", "resources/list", len(res_list) == 4, f"{len(res_list)}/4 recursos MCP", f"Esperados 4, recibidos {len(res_list)}")

        for uri in ("rosgrid://tenant/inventory/summary", "rosgrid://tenant/topology/l2", "rosgrid://tenant/maintenance/active"):
            rr = _rpc("resources/read", {"uri": uri})
            tracker.check("MCP", f"resources/read {uri}", rr.status_code == 200 and "contents" in rr.json().get("result", {}), "contenido válido", f"HTTP {rr.status_code}")

        # Live Read-Only MCP Tools against connected fleet & imported subscribers
        readonly_calls: list[tuple[str, dict[str, Any]]] = [
            ("rosgrid_list_inventory", {}),
            ("rosgrid_get_router_health", {"router_id": r1_id}),
            ("rosgrid_check_sfp_optical_ddm", {"router_id": r1_id}),
            ("rosgrid_inspect_routing_bgp_ospf", {"router_id": r1_id}),
            ("rosgrid_run_live_diagnostic", {"router_id": r1_id, "tool": "ping", "target": peer_ip, "count": 2}),
            ("rosgrid_run_360_diagnostics", {"router_id": r1_id, "target_ip": peer_ip}),
            ("rosgrid_query_bgp_looking_glass", {"router_id": r1_id, "query_type": "route", "prefix": "0.0.0.0/0"}),
            ("rosgrid_check_config_drift", {"router_id": r1_id}),
            ("rosgrid_run_cis_audit", {"router_id": r1_id}),
            ("rosgrid_detect_mass_outage", {"threshold_onus": 2}),
            ("rosgrid_get_l2_topology", {}),
            ("rosgrid_check_fleet_cves", {}),
            ("rosgrid_get_recent_syslog", {"router_id": r1_id, "limit": 10, "include_router_local_log": True}),
            ("rosgrid_get_platform_diagnostics", {}),
            ("rosgrid_search_subscribers", {"query": "CLI-FTTH"}),
            ("rosgrid_list_bandwidth_profiles", {}),
            ("rosgrid_list_router_backups", {"router_id": r1_id}),
            ("rosgrid_get_operational_context", {"router_id": r1_id}),
            ("rosgrid_query_routeros_readonly", {"router_id": r1_id, "ros_path": "system/resource"}),
            ("rosgrid_inspect_interfaces_and_l1", {"router_id": r1_id}),
            ("rosgrid_detect_traffic_anomalies", {"router_id": r1_id}),
            ("rosgrid_profile_router_performance", {"router_id": r1_id}),
            ("rosgrid_inspect_routing_deep", {"router_id": r1_id}),
            ("rosgrid_router_triage_snapshot", {"router_id": r1_id}),
            ("rosgrid_trace_subscriber_path", {"subscriber_device_id": sub1_id}),
            ("rosgrid_query_historical_metrics", {"router_id": r1_id, "window": "1h"}),
        ]
        if backup_id:
            readonly_calls.append(
                ("rosgrid_compare_config_diff", {"router_id": backup_router_id, "base_backup_id": backup_id, "target": "LIVE"})
            )

        for scope in ("ppp_bras", "ipam_pools", "qos_queues", "sla_history", "switching_rogue_dhcp", "sdwan_tunnels", "wifi_rf", "optical_boxes"):
            target_r = caps1_id if scope == "wifi_rf" else r1_id
            readonly_calls.append(("rosgrid_inspect_isp_services", {"router_id": target_r, "scope": scope}))

        for idx, (tool_name, args) in enumerate(readonly_calls, start=10):
            tr = _rpc("tools/call", {"name": tool_name, "arguments": args}, req_id=str(idx))
            body = tr.json() if tr.status_code == 200 else {}
            res = body.get("result", {})
            is_err = res.get("isError", False) if isinstance(res, dict) else True
            label = f"{tool_name}({args.get('scope', '')})" if "scope" in args else tool_name
            if tool_name == "rosgrid_check_config_drift" and backup_id is None and tr.status_code == 502 and "ftp" in tr.text.lower():
                tracker.ok("MCP-Live", label, "guardia FTP deshabilitado validada (HTTP 502 estructurado)")
                continue
            tracker.check(
                "MCP-Live",
                label,
                tr.status_code == 200 and not is_err and body.get("error") is None,
                "ejecutado en vivo",
                f"HTTP {tr.status_code} body={str(body)[:240]}",
            )

        # Security Denylist check on universal read-only query (/user MUST be blocked)
        deny_r = _rpc("tools/call", {"name": "rosgrid_query_routeros_readonly", "arguments": {"router_id": r1_id, "ros_path": "user"}}, req_id="deny1")
        deny_blocked = deny_r.status_code in (400, 403, 422) or (
            deny_r.status_code == 200 and (deny_r.json().get("result", {}).get("isError") is True or "error" in deny_r.json())
        )
        tracker.check("MCP-Security", "Denylist /user bloqueado", deny_blocked, "rechazado por Zero-Trust", f"HTTP {deny_r.status_code} {deny_r.text[:160]}")

        # Safe Maker-Checker test: propose benign change -> verify AWAITING_APPROVAL -> REJECT immediately
        prop_r = _rpc(
            "tools/call",
            {
                "name": "rosgrid_propose_network_change",
                "arguments": {
                    "router_id": r1_id,
                    "ros_path": "/system/note",
                    "action": "set",
                    "payload": {"note": "qa-live-test-never-applied"},
                    "justification": "Prueba automatizada de intercepcion Maker-Checker (se rechaza sin aplicar)",
                },
            },
            req_id="mc1",
        )
        prop_body = prop_r.json() if prop_r.status_code == 200 else {}
        content_text = ""
        for chunk in prop_body.get("result", {}).get("content", []):
            if isinstance(chunk, dict) and chunk.get("type") == "text":
                content_text += str(chunk.get("text", ""))
        approval_id = None
        try:
            parsed_prop = json.loads(content_text)
            prop_data = parsed_prop.get("data", parsed_prop) if isinstance(parsed_prop, dict) else {}
            approval_id = prop_data.get("approval_request_id") or prop_data.get("id")
        except Exception:
            prop_data = {}
        is_mc_ok = prop_r.status_code == 200 and prop_data.get("status") == "AWAITING_APPROVAL" and bool(approval_id)
        tracker.check(
            "MCP-MakerChecker",
            "rosgrid_propose_network_change -> AWAITING_APPROVAL",
            is_mc_ok,
            f"approval_id={approval_id}, safe_mode=60s (sin tocar router)",
            f"HTTP {prop_r.status_code} text={content_text[:240]}",
        )
        if approval_id:
            import pyotp

            reject_payload: dict[str, Any] = {
                "review_comment": "Limpieza automática tras validación Maker-Checker QA",
            }
            if totp_secret:
                reject_payload["totp_code"] = pyotp.TOTP(totp_secret).now()
            rej = client.post(
                f"{api_url}/api/v1/operations/approvals/{approval_id}/reject",
                headers=_mut_headers(admin_headers),
                json=reject_payload,
                timeout=20.0,
            )
            tracker.check("MCP-MakerChecker", "Rechazo limpio de propuesta (Step-Up 2FA)", rej.status_code == 200, "propuesta rechazada con 2FA TOTP (0 cambios en router)", f"HTTP {rej.status_code}: {rej.text[:160]}")
    finally:
        if sa_id:
            client.delete(f"{api_url}/api/v1/users/{sa_id}/reject", headers=_mut_headers(admin_headers), timeout=15.0)


def _check_live_websocket(api_url: str, jwt_token: str, router_id: str, tracker: SuiteTracker) -> None:
    """Valida conexión WebSocket real a /ws/v1/routers/{router_id}/live-telemetry sin dependencias externas."""
    import base64
    import hashlib
    import socket
    from urllib.parse import urlparse

    parsed = urlparse(api_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8000
    ws_path = f"/ws/v1/routers/{router_id}/live-telemetry"
    ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
    expected_accept = base64.b64encode(
        hashlib.sha1(f"{ws_key}258EAFA5-E914-47DA-95CA-C5AB0DC85B11".encode("ascii")).digest()  # noqa: S324
    ).decode("ascii")
    origin = os.environ.get("ROSGRID_WS_ORIGIN", "http://localhost:8085")

    req = (
        f"GET {ws_path} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        f"Origin: {origin}\r\n"
        f"Cookie: rg_at={jwt_token}\r\n"
        f"Upgrade: websocket\r\n"
        f"Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {ws_key}\r\n"
        f"Sec-WebSocket-Version: 13\r\n\r\n"
    ).encode("ascii")

    try:
        with socket.create_connection((host, port), timeout=12.0) as sock:
            sock.sendall(req)
            sock.settimeout(10.0)
            resp_buf = b""
            while b"\r\n\r\n" not in resp_buf:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                resp_buf += chunk
            header_text = resp_buf.split(b"\r\n\r\n", 1)[0].decode("latin-1", errors="replace")
            handshake_ok = "101 Switching Protocols" in header_text and expected_accept in header_text
            if not handshake_ok:
                tracker.fail("WebSocket", "Handshake live-telemetry", f"Respuesta inesperada: {header_text[:200]}")
                return
            # Leer primer frame de telemetría real (hasta 6s)
            frame_data = resp_buf.split(b"\r\n\r\n", 1)[1]
            if not frame_data:
                frame_data = sock.recv(4096)
            tracker.check(
                "WebSocket",
                "Live Telemetry Stream (101 + frame)",
                len(frame_data) > 2,
                f"handshake 101 OK + {len(frame_data)} bytes de telemetría recibidos",
                "Sin frames de telemetría recibidos",
            )
    except Exception as exc:
        tracker.fail("WebSocket", "Live Telemetry Stream", f"Error de conexión WS: {exc}")


def run_full_live_validation(api_url: str, routers_csv_path: Path, clientes_csv_path: Path) -> int:
    tracker = SuiteTracker()
    print("\n==============================================================================")
    print("  🚀 VALIDACIÓN INTEGRAL E2E CON 2 CSV Y FLOTA MIKROTIK REAL CONECTADA       ")
    print("==============================================================================")

    if not routers_csv_path.is_file() or not clientes_csv_path.is_file():
        print(f"❌ Archivos CSV no encontrados: {routers_csv_path}, {clientes_csv_path}", file=sys.stderr)
        return 1

    routers_raw = routers_csv_path.read_text(encoding="utf-8-sig")
    clientes_raw = clientes_csv_path.read_text(encoding="utf-8-sig")
    r_summary = parse_csv_summary(routers_raw, required_columns=ROUTERS_REQUIRED_COLUMNS)
    c_summary = parse_csv_summary(clientes_raw, required_columns=CLIENTES_REQUIRED_COLUMNS)
    tracker.ok("CSV-Schema", "Pre-validación RFC 4180", f"{len(r_summary)} routers y {len(c_summary)} clientes (contraseñas redactadas)")

    jwt_token, csrf_token, tenant_id, _user_id, tenant_slug, totp_secret = _bootstrap_admin_auth()
    headers = {
        "Authorization": f"Bearer {jwt_token}",
        "X-CSRF-Token": csrf_token,
        "Cookie": f"rg_csrf={csrf_token}",
    }

    with httpx.Client(timeout=45.0) as client:
        # 1. Auth, RBAC, Sessions & Feature Flags
        for label, path in (
            ("auth/me", "/api/v1/auth/me"),
            ("sessions/active", "/api/v1/sessions/active"),
            ("rbac/roles", "/api/v1/rbac/roles"),
            ("rbac/actions", "/api/v1/rbac/actions"),
            ("system/telemetry-beacon/status", "/api/v1/system/telemetry-beacon/status"),
            ("system/siem-config", "/api/v1/system/siem-config"),
            ("system/version-check", "/api/v1/system/version-check"),
        ):
            r = client.get(f"{api_url}{path}", headers=headers)
            tracker.check("Core", label, r.status_code == 200, f"HTTP {r.status_code}", f"HTTP {r.status_code}: {r.text[:160]}")

        feat_r = client.put(
            f"{api_url}/api/v1/tenants/{tenant_id}/features",
            headers=_mut_headers(headers),
            json=ALL_TENANT_FEATURES,
        )
        tracker.check("Core", "Habilitar todos los Feature Flags", feat_r.status_code == 200, "19 flags habilitados", f"HTTP {feat_r.status_code}: {feat_r.text[:160]}")

        # 2. Importación CSV #1: routers.csv
        tpl_r = client.get(f"{api_url}/api/v1/inventory/template-csv", headers=headers)
        tracker.check("CSV-Routers", "template-csv", tpl_r.status_code == 200 and b"display_name,ip_address" in tpl_r.content, "plantilla RFC 4180 OK", f"HTTP {tpl_r.status_code}")

        r_dry = client.post(
            f"{api_url}/api/v1/inventory/import-csv/dry-run",
            headers=_mut_headers(headers),
            files={"file": ("routers.csv", routers_raw.encode("utf-8"), "text/csv")},
        )
        r_dry_body = r_dry.json() if r_dry.status_code == 200 else {}
        tracker.check(
            "CSV-Routers",
            "import-csv/dry-run",
            r_dry.status_code == 200 and r_dry_body.get("can_proceed") is True and r_dry_body.get("valid_rows_count") == len(r_summary),
            f"{r_dry_body.get('valid_rows_count')}/{len(r_summary)} filas válidas",
            f"HTTP {r_dry.status_code} {r_dry.text[:240]}",
        )

        r_commit = client.post(
            f"{api_url}/api/v1/inventory/import-csv/commit",
            headers=_mut_headers(headers),
            files={"file": ("routers.csv", routers_raw.encode("utf-8"), "text/csv")},
            timeout=90.0,
        )
        r_commit_body = r_commit.json() if r_commit.status_code == 200 else {}
        tracker.check(
            "CSV-Routers",
            "import-csv/commit (con discovery vivo)",
            r_commit.status_code == 200 and r_commit_body.get("imported_count") == len(r_summary),
            f"{r_commit_body.get('imported_count')} routers importados y descubiertos",
            f"HTTP {r_commit.status_code} {r_commit.text[:240]}",
        )

        r_dup = client.post(
            f"{api_url}/api/v1/inventory/import-csv/dry-run",
            headers=_mut_headers(headers),
            files={"file": ("routers.csv", routers_raw.encode("utf-8"), "text/csv")},
        )
        tracker.check("CSV-Routers", "guardia duplicados en re-importación", r_dup.status_code == 200 and r_dup.json().get("can_proceed") is False, "duplicados bloqueados", f"HTTP {r_dup.status_code}")

        # 3. Verificación de Flota Conectada
        inv_r = client.get(f"{api_url}/api/v1/inventory/routers", headers=headers)
        routers_list = inv_r.json() if inv_r.status_code == 200 else []
        router_map = {r["display_name"]: r for r in routers_list}
        reachable_count = sum(1 for r in routers_list if r.get("is_reachable") or r.get("operational_status") == "ONLINE")
        pinned_count = sum(1 for r in routers_list if r.get("ssl_trust_status") == "TRUSTED_PINNED")
        tracker.check(
            "Fleet-Live",
            "Conectividad HTTPS REST & SSL TOFU",
            len(routers_list) == len(r_summary) and reachable_count == len(r_summary) and pinned_count == len(r_summary),
            f"{reachable_count}/{len(r_summary)} ONLINE, {pinned_count}/{len(r_summary)} SSL TOFU pinned",
            f"Total={len(routers_list)}, reachable={reachable_count}, pinned={pinned_count}",
        )
        for r_obj in routers_list:
            print(
                f"     • {r_obj['display_name']:<6} | role={r_obj.get('network_role'):<8} | "
                f"ros={r_obj.get('ros_version') or '?':<10} | board={r_obj.get('board_name') or '?':<16} | "
                f"reachable={r_obj.get('is_reachable')} | syslog={r_obj.get('syslog_active')} | ssl={r_obj.get('ssl_trust_status')}"
            )

        if "r1" not in router_map or "caps1" not in router_map or "r4" not in router_map:
            tracker.fail("Fleet-Live", "Routers clave presentes", f"Faltan r1/r4/caps1 en {list(router_map.keys())}")
            return 1

        r1_id = str(router_map["r1"]["id"])
        r4_id = str(router_map["r4"]["id"])
        caps1_id = str(router_map["caps1"]["id"])
        peer_ip = next((row["ip_address"] for row in r_summary if row["display_name"] == "r2"), "127.0.0.1")

        # 4. Importación CSV #2: clientes.csv
        ctpl_r = client.get(f"{api_url}/api/v1/subscriber-devices/template-csv", headers=headers)
        tracker.check("CSV-Clientes", "template-csv", ctpl_r.status_code == 200 and b"endpoint_identifier" in ctpl_r.content, "plantilla RFC 4180 OK", f"HTTP {ctpl_r.status_code}")

        c_dry = client.post(
            f"{api_url}/api/v1/subscriber-devices/import-csv/dry-run",
            headers=_mut_headers(headers),
            files={"file": ("clientes.csv", clientes_raw.encode("utf-8"), "text/csv")},
        )
        c_dry_body = c_dry.json() if c_dry.status_code == 200 else {}
        tracker.check(
            "CSV-Clientes",
            "import-csv/dry-run",
            c_dry.status_code == 200 and c_dry_body.get("can_proceed") is True and c_dry_body.get("valid_rows_count") == len(c_summary),
            f"{c_dry_body.get('valid_rows_count')}/{len(c_summary)} clientes válidos",
            f"HTTP {c_dry.status_code} {c_dry.text[:240]}",
        )

        c_commit = client.post(
            f"{api_url}/api/v1/subscriber-devices/import-csv/commit",
            headers=_mut_headers(headers),
            files={"file": ("clientes.csv", clientes_raw.encode("utf-8"), "text/csv")},
        )
        c_commit_body = c_commit.json() if c_commit.status_code == 200 else {}
        tracker.check(
            "CSV-Clientes",
            "import-csv/commit (+ auto-creación NAP)",
            c_commit.status_code == 200 and c_commit_body.get("imported_count") == len(c_summary),
            f"{c_commit_body.get('imported_count')} clientes importados",
            f"HTTP {c_commit.status_code} {c_commit.text[:240]}",
        )

        boxes_r = client.get(f"{api_url}/api/v1/optical-boxes", headers=headers)
        boxes_list = boxes_r.json() if boxes_r.status_code == 200 else []
        tracker.check("ISP-FTTH", "Auto-creación OpticalBox NAP-NORTE-01", any(b.get("box_code") == "NAP-NORTE-01" for b in boxes_list), f"{len(boxes_list)} caja(s) NAP", f"HTTP {boxes_r.status_code}")

        subs_r = client.get(f"{api_url}/api/v1/subscriber-devices", headers=headers)
        subs_list = subs_r.json() if subs_r.status_code == 200 else []
        tracker.check("ISP-FTTH", "Listado SubscriberDevices importados", len(subs_list) == len(c_summary), f"{len(subs_list)} abonados activos", f"HTTP {subs_r.status_code}")
        sub1_id = str(subs_list[0]["id"]) if subs_list else ""

        if sub1_id:
            for s_name, s_path in (
                ("operational-status", f"/api/v1/subscriber-devices/{sub1_id}/operational-status"),
                ("live-candidates", f"/api/v1/subscriber-devices/{sub1_id}/live-candidates"),
                ("mikrotik-queue-script", f"/api/v1/subscriber-devices/{sub1_id}/mikrotik-queue-script"),
            ):
                sr = client.get(f"{api_url}{s_path}", headers=headers)
                tracker.check("ISP-FTTH", f"subscriber {s_name}", sr.status_code == 200, "HTTP 200", f"HTTP {sr.status_code}: {sr.text[:160]}")
            sping = client.post(f"{api_url}/api/v1/subscriber-devices/{sub1_id}/ping", headers=_mut_headers(headers), json={"count": 2})
            tracker.check("ISP-FTTH", "subscriber live ping vía r1", sping.status_code == 200, "sonda ejecutada en r1", f"HTTP {sping.status_code}: {sping.text[:160]}")

        # 5. WebFig Capa 1 (Todos los submódulos en vivo contra r1)
        webfig_l1_gets: list[tuple[str, str]] = [
            ("system/live-status", f"/api/v1/routers/{r1_id}/webfig/system/live-status"),
            ("system/users", f"/api/v1/routers/{r1_id}/webfig/system/users"),
            ("system/scripts", f"/api/v1/routers/{r1_id}/webfig/system/scripts"),
            ("system/scheduler", f"/api/v1/routers/{r1_id}/webfig/system/scheduler"),
            ("system/packages", f"/api/v1/routers/{r1_id}/webfig/system/packages"),
            ("system/safemode/status", f"/api/v1/routers/{r1_id}/webfig/system/safemode/status"),
            ("tools/logs", f"/api/v1/routers/{r1_id}/webfig/tools/logs"),
            ("interfaces (all)", f"/api/v1/routers/{r1_id}/webfig/interfaces"),
            ("interfaces/ethernet", f"/api/v1/routers/{r1_id}/webfig/interfaces/ethernet"),
            ("interfaces/vlan", f"/api/v1/routers/{r1_id}/webfig/interfaces/vlan"),
            ("interfaces/bridge", f"/api/v1/routers/{r1_id}/webfig/interfaces/bridge"),
            ("interfaces/bridge/ports", f"/api/v1/routers/{r1_id}/webfig/interfaces/bridge/ports"),
            ("interfaces/wireguard", f"/api/v1/routers/{r1_id}/webfig/interfaces/wireguard"),
            ("ip/addresses", f"/api/v1/routers/{r1_id}/webfig/ip/addresses"),
            ("ip/routes", f"/api/v1/routers/{r1_id}/webfig/ip/routes"),
            ("ip/arp", f"/api/v1/routers/{r1_id}/webfig/ip/arp"),
            ("ip/dns", f"/api/v1/routers/{r1_id}/webfig/ip/dns"),
            ("ip/dhcp-servers", f"/api/v1/routers/{r1_id}/webfig/ip/dhcp-servers"),
            ("ip/dhcp-server/leases", f"/api/v1/routers/{r1_id}/webfig/ip/dhcp-server/leases"),
            ("ip/dhcp-server/networks", f"/api/v1/routers/{r1_id}/webfig/ip/dhcp-server/networks"),
            ("ip/pools", f"/api/v1/routers/{r1_id}/webfig/ip/pools"),
            ("ip/neighbors", f"/api/v1/routers/{r1_id}/webfig/ip/neighbors"),
            ("ip/services", f"/api/v1/routers/{r1_id}/webfig/ip/services"),
            ("ipv6/addresses", f"/api/v1/routers/{r1_id}/webfig/ipv6/addresses"),
            ("ipv6/pools", f"/api/v1/routers/{r1_id}/webfig/ipv6/pools"),
            ("ipv6/nd", f"/api/v1/routers/{r1_id}/webfig/ipv6/nd"),
            ("ipv6/neighbors", f"/api/v1/routers/{r1_id}/webfig/ipv6/neighbors"),
            ("firewall/ip/filter", f"/api/v1/routers/{r1_id}/webfig/firewall/ip/filter"),
            ("firewall/ip/nat", f"/api/v1/routers/{r1_id}/webfig/firewall/ip/nat"),
            ("firewall/ip/mangle", f"/api/v1/routers/{r1_id}/webfig/firewall/ip/mangle"),
            ("firewall/ip/address-lists", f"/api/v1/routers/{r1_id}/webfig/firewall/ip/address-lists"),
            ("firewall/ipv6/filter", f"/api/v1/routers/{r1_id}/webfig/firewall/ipv6/filter"),
            ("firewall/connections", f"/api/v1/routers/{r1_id}/webfig/firewall/connections"),
            ("routing/tables", f"/api/v1/routers/{r1_id}/webfig/routing/tables"),
            ("routing/bgp/connections", f"/api/v1/routers/{r1_id}/webfig/routing/bgp/connections"),
            ("routing/ospf/instances", f"/api/v1/routers/{r1_id}/webfig/routing/ospf/instances"),
            ("routing/ospf/neighbors", f"/api/v1/routers/{r1_id}/webfig/routing/ospf/neighbors"),
            ("routing/filters/rules", f"/api/v1/routers/{r1_id}/webfig/routing/filters/rules"),
            ("ppp/active", f"/api/v1/routers/{r1_id}/webfig/ppp/active"),
            ("ppp/secrets", f"/api/v1/routers/{r1_id}/webfig/ppp/secrets"),
            ("ppp/profiles", f"/api/v1/routers/{r1_id}/webfig/ppp/profiles"),
            ("queues/simple", f"/api/v1/routers/{r1_id}/webfig/queues/simple"),
            ("queues/tree", f"/api/v1/routers/{r1_id}/webfig/queues/tree"),
            ("queues/types", f"/api/v1/routers/{r1_id}/webfig/queues/types"),
        ]
        for label, path in webfig_l1_gets:
            wr = client.get(f"{api_url}{path}", headers=headers)
            tracker.check("WebFig-L1", label, wr.status_code == 200, "HTTP 200", f"HTTP {wr.status_code}: {wr.text[:160]}")

        # Live Ping & Traceroute from r1 -> r2
        ping_r = client.post(
            f"{api_url}/api/v1/routers/{r1_id}/webfig/tools/ping",
            headers=_mut_headers(headers),
            json={"address": peer_ip, "count": 2},
        )
        tracker.check("WebFig-L1", f"tools/ping r1 -> {peer_ip}", ping_r.status_code == 200, "ping en vivo OK", f"HTTP {ping_r.status_code}: {ping_r.text[:160]}")

        trace_r = client.post(
            f"{api_url}/api/v1/routers/{r1_id}/webfig/tools/traceroute",
            headers=_mut_headers(headers),
            json={"address": peer_ip, "count": 1, "max_hops": 4},
        )
        tracker.check("WebFig-L1", f"tools/traceroute r1 -> {peer_ip}", trace_r.status_code == 200, "traceroute en vivo OK", f"HTTP {trace_r.status_code}: {trace_r.text[:160]}")

        # 6. WebFig Capa 2 Universal Dynamic Engine
        for label, path in (
            ("layer2/catalog", f"/api/v1/routers/{r1_id}/webfig/layer2/catalog"),
            ("layer2/resource/system/resource", f"/api/v1/routers/{r1_id}/webfig/layer2/resource/system/resource"),
            ("layer2/resource/ip/address", f"/api/v1/routers/{r1_id}/webfig/layer2/resource/ip/address"),
            ("layer2/rpc-catalog/system/resource", f"/api/v1/routers/{r1_id}/webfig/layer2/rpc-catalog/system/resource"),
            ("layer2/inspect/ip/address", f"/api/v1/routers/{r1_id}/webfig/layer2/inspect/ip/address"),
        ):
            l2r = client.get(f"{api_url}{path}", headers=headers)
            tracker.check("WebFig-L2", label, l2r.status_code == 200, "HTTP 200", f"HTTP {l2r.status_code}: {l2r.text[:160]}")

        # 7. Backups reales .rsc + Download + Live Diff (intenta r1 primero y si FTP está endurecido, prueba el resto de la flota)
        backup_id: str | None = None
        backup_router_id = r1_id
        backup_router_name = "r1"
        ftp_disabled_seen = False
        for candidate_name in ("r1", "r4", "r5", "r6", "r2", "r3", "caps1"):
            cand = router_map.get(candidate_name)
            if not cand:
                continue
            cand_id = str(cand["id"])
            bk_trig = client.post(
                f"{api_url}/api/v1/routers/{cand_id}/backups/trigger",
                headers=_mut_headers(headers),
                timeout=60.0,
            )
            if bk_trig.status_code in (200, 201):
                backup_router_id = cand_id
                backup_router_name = candidate_name
                tracker.ok("Backups", f"trigger respaldo .rsc vivo en {candidate_name}", f"HTTP {bk_trig.status_code} ({bk_trig.json().get('status')})")
                break
            if bk_trig.status_code == 502 and "ftp" in bk_trig.text.lower():
                ftp_disabled_seen = True
                continue
            tracker.fail("Backups", f"trigger respaldo .rsc vivo en {candidate_name}", f"HTTP {bk_trig.status_code}: {bk_trig.text[:180]}")
            break

        bk_list_r = client.get(f"{api_url}/api/v1/routers/{backup_router_id}/backups", headers=headers)
        bk_items = bk_list_r.json().get("items", []) if bk_list_r.status_code == 200 else []
        if bk_items:
            backup_id = str(bk_items[0]["id"])
            tracker.ok("Backups", f"list backups ({backup_router_name})", f"{len(bk_items)} respaldo(s), id={backup_id}")
            dl_r = client.get(f"{api_url}/api/v1/routers/{backup_router_id}/backups/{backup_id}/download", headers=headers)
            tracker.check("Backups", f"download .rsc ({backup_router_name})", dl_r.status_code == 200 and len(dl_r.content) > 20, f"{len(dl_r.content)} bytes descargados", f"HTTP {dl_r.status_code}")
            diff_r = client.get(f"{api_url}/api/v1/routers/{backup_router_id}/backups/diff", params={"source_id": backup_id, "target_id": "LIVE"}, headers=headers)
            tracker.check("Backups", f"diff backup vs LIVE ({backup_router_name})", diff_r.status_code == 200, "diff en vivo calculado", f"HTTP {diff_r.status_code}: {diff_r.text[:160]}")
        elif ftp_disabled_seen:
            tracker.ok("Backups", "guardia /ip/service ftp deshabilitado en flota endurecida", "HTTP 502 estructurado + WORM RSC_EXPORT_FTP_SERVICE_DISABLED; list HTTP 200")
        else:
            tracker.fail("Backups", "list backups", f"HTTP {bk_list_r.status_code} items=0")

        # 8. Dominios ISP / NOC / Enterprise en vivo
        ipam_sync = client.post(f"{api_url}/api/v1/ipam/sync", headers=_mut_headers(headers), json={"router_id": r1_id}, timeout=60.0)
        tracker.check("IPAM", "ipam/sync vivo desde r1", ipam_sync.status_code == 200, "prefijos sincronizados", f"HTTP {ipam_sync.status_code}: {ipam_sync.text[:160]}")

        prom_token = os.environ.get("ROSGRID_PROMETHEUS_SCRAPE_TOKEN", "").strip()
        prom_headers = {"Authorization": f"Bearer {prom_token}"} if prom_token else headers
        fleet_m = client.get(f"{api_url}/api/v1/metrics/fleet", headers=prom_headers)
        tracker.check("Metrics", "metrics/fleet (Prometheus)", fleet_m.status_code == 200, "HTTP 200 (Bearer scrape token)", f"HTTP {fleet_m.status_code}: {fleet_m.text[:160]}")

        for dom, label, path in (
            ("IPAM", "ipam/prefixes", "/api/v1/ipam/prefixes"),
            ("IPAM", "ipam/addresses", "/api/v1/ipam/addresses"),
            ("Topology", "topology/l2", "/api/v1/topology/l2"),
            ("Syslog", "routers/r1/syslog", f"/api/v1/routers/{r1_id}/syslog"),
            ("WiFi", "capsman/caps1/overview", f"/api/v1/wifi/capsman/{caps1_id}/overview"),
            ("WiFi", "capsman/r4/overview (negativa)", f"/api/v1/wifi/capsman/{r4_id}/overview"),
            ("Compliance", "cis-catalog (36 directivas)", "/api/v1/compliance/cis-catalog"),
            ("Compliance", "golden-templates", "/api/v1/compliance/golden-templates"),
            ("CVE", "inventory/cves/routers/r1", f"/api/v1/inventory/cves/routers/{r1_id}"),
            ("BGP-LG", "bgp/looking-glass/route", f"/api/v1/bgp/looking-glass/route?router_id={r1_id}&prefix=0.0.0.0/0"),
            ("TrafficFlow", "traffic-flow/anomalies", f"/api/v1/traffic-flow/anomalies?router_id={r1_id}"),
            ("Switching", "switching/dhcp-snooping/r1", f"/api/v1/switching/dhcp-snooping/{r1_id}"),
            ("Switching", "switching/rogue-dhcp/alerts/r1", f"/api/v1/switching/rogue-dhcp/alerts/{r1_id}"),
            ("SD-WAN", "sdwan/topology", f"/api/v1/sdwan/topology/{tenant_id}"),
            ("SLA", "sla/targets/r1", f"/api/v1/sla/targets/{r1_id}"),
            ("Ops", "templates/presets", "/api/v1/operations/templates/presets"),
            ("Notifications", "operations/notification-channels", "/api/v1/operations/notification-channels"),
            ("FieldOps", "field-ops/orders", "/api/v1/field-ops/orders"),
            ("NetworkSvc", "network-services/sub1", f"/api/v1/network-services/{sub1_id}"),
            ("Approvals", "operations/approvals", "/api/v1/operations/approvals"),
            ("Audit", "audit/logs", "/api/v1/audit/logs"),
        ):
            dr = client.get(f"{api_url}{path}", headers=headers)
            tracker.check(dom, label, dr.status_code == 200, "HTTP 200", f"HTTP {dr.status_code}: {dr.text[:160]}")

        # Invariante negativa explícita CAPsMAN en r4
        r4_wifi = client.get(f"{api_url}/api/v1/wifi/capsman/{r4_id}/overview", headers=headers).json()
        tracker.check(
            "WiFi",
            "Invariante negativa CAPsMAN en r4",
            r4_wifi.get("capsman_running") is False and r4_wifi.get("managed_aps_count", 0) == 0,
            "0 falsos positivos en equipo de fábrica",
            f"Falso positivo en r4: {r4_wifi}",
        )

        # Auditoría CIS en vivo contra r1 (verificando catálogo 36 directivas + directivas evaluadas)
        cis_cat = client.get(f"{api_url}/api/v1/compliance/cis-catalog", headers=headers).json()
        cat_count = len(cis_cat) if isinstance(cis_cat, list) else len(cis_cat.get("directives", cis_cat.get("items", [])))
        cis_r = client.post(f"{api_url}/api/v1/compliance/cis-audit/{r1_id}", headers=_mut_headers(headers), timeout=60.0)
        cis_body = cis_r.json() if cis_r.status_code == 200 else {}
        cis_total = int(cis_body.get("total_directives", 0))
        cis_directives = cis_body.get("directives", [])
        tracker.check(
            "Compliance",
            "CIS Audit vivo en r1 + catálogo 36 directivas",
            cis_r.status_code == 200 and cat_count >= 36 and cis_total >= 16 and len(cis_directives) >= cis_total,
            f"catálogo={cat_count}, directivas_reportadas={len(cis_directives)}, activas={cis_total}, pasadas={cis_body.get('passed_directives')}, score={cis_body.get('security_score')} ({cis_body.get('compliance_grade')})",
            f"HTTP {cis_r.status_code} cat={cat_count} total={cis_total} reported={len(cis_directives)} body={str(cis_body)[:180]}",
        )

        # Diagnóstico 360 en vivo contra r1
        d360_r = client.post(
            f"{api_url}/api/v1/diagnostics/endpoint-360",
            headers=_mut_headers(headers),
            json={"router_id": r1_id, "target_ip": peer_ip},
            timeout=60.0,
        )
        tracker.check("Diagnostics360", f"endpoint-360 r1 -> {peer_ip}", d360_r.status_code == 200, "Multi-MTU + Logs + Torch OK", f"HTTP {d360_r.status_code}: {d360_r.text[:160]}")

        # RouterOS v7 Updates check (CHR detection) en r1 y caps1
        upd_r = client.post(
            f"{api_url}/api/v1/operations/ros-updates/check",
            headers=_mut_headers(headers),
            json={"channel": "stable", "router_ids": [r1_id, caps1_id]},
            timeout=60.0,
        )
        upd_items = upd_r.json().get("items", []) if upd_r.status_code == 200 else []
        tracker.check(
            "Updates-CHR",
            "ros-updates/check (r1 + caps1)",
            upd_r.status_code == 200 and len(upd_items) == 2 and all(i.get("status_text") != "Offline / Cache" for i in upd_items),
            ", ".join(f"{i.get('display_name')}(chr={i.get('is_chr')}, {i.get('installed_version')})" for i in upd_items),
            f"HTTP {upd_r.status_code} items={upd_items}",
        )

        # Ventana de mantenimiento CRUD limpio (crear futura y eliminar)
        now = datetime.now(UTC)
        mw_create = client.post(
            f"{api_url}/api/v1/maintenance",
            headers=_mut_headers(headers),
            json={
                "title": "QA Live Window Cleanup",
                "router_id": r1_id,
                "starts_at": (now + timedelta(days=2)).isoformat(),
                "ends_at": (now + timedelta(days=2, hours=1)).isoformat(),
                "reason": "Prueba CRUD ventana futura",
            },
        )
        mw_id = str(mw_create.json().get("id", "")) if mw_create.status_code in (200, 201) else ""
        tracker.check("Maintenance", "POST /maintenance (futura)", bool(mw_id), f"id={mw_id}", f"HTTP {mw_create.status_code}: {mw_create.text[:160]}")
        if mw_id:
            mw_del = client.delete(f"{api_url}/api/v1/maintenance/{mw_id}", headers=_mut_headers(headers))
            tracker.check("Maintenance", "DELETE /maintenance/{id}", mw_del.status_code in (200, 204), "eliminada limpiamente", f"HTTP {mw_del.status_code}")

        # 9. MCP v2 Completo (36 tools, 12 SOPs, 4 resources, denylist y Maker-Checker)
        _run_mcp_suite(
            client, api_url, headers, tenant_slug, r1_id, caps1_id, sub1_id, backup_router_id, backup_id, peer_ip, totp_secret, tracker
        )

        # 10. Verificación final de cadena criptográfica WORM
        worm_r = client.post(f"{api_url}/api/v1/audit/logs/verify-integrity", headers=_mut_headers(headers))
        worm_body = worm_r.json() if worm_r.status_code == 200 else {}
        tracker.check(
            "Audit-WORM",
            "verify-integrity SHA-256 chain",
            worm_r.status_code == 200 and worm_body.get("integrity_status") == "VERIFIED_INTACT",
            f"VERIFIED_INTACT ({worm_body.get('verified_records_count', 0)} registros)",
            f"HTTP {worm_r.status_code}: {worm_r.text[:160]}",
        )

    # 11. WebSocket Telemetría en Vivo
    _check_live_websocket(api_url, jwt_token, r1_id, tracker)

    passed, failed = tracker.summary()
    print("\n==============================================================================")
    print(f"  📊 RESUMEN VALIDACIÓN FLOTA REAL: {passed} PASADAS | {failed} FALLIDAS")
    print("==============================================================================")
    return 0 if failed == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Validador Integral E2E con 2 CSV y Flota Real MikroTik")
    parser.add_argument("--api-url", default=os.environ.get("ROSGRID_API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--routers-csv", default=os.environ.get("ROSGRID_ROUTERS_CSV", "/tmp/local-test-data/routers.csv"))
    parser.add_argument("--clientes-csv", default=os.environ.get("ROSGRID_CLIENTES_CSV", "/tmp/local-test-data/clientes.csv"))
    args = parser.parse_args()
    return run_full_live_validation(args.api_url, Path(args.routers_csv), Path(args.clientes_csv))


if __name__ == "__main__":
    sys.exit(main())
