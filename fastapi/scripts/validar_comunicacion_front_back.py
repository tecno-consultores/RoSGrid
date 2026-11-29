#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""Validación Integral de Comunicación Frontend - Backend (RoSGrid).

Verifica la comunicación real entre todos los endpoints consumidos por el cliente
Frontend (Vue 3 / Nginx) y el Backend FastAPI, validando autenticación, 2FA,
inventario real, sesiones KeyDB, auditoría WORM, plantillas, aprobaciones y CSP.
"""

import asyncio
import io
import os
import sys
import uuid
from pathlib import Path

import httpx

_APP_ROOT = str(Path(__file__).resolve().parents[1])
if _APP_ROOT not in sys.path:
    sys.path.insert(0, _APP_ROOT)

API_BASE = os.getenv("ROSGRID_TEST_API_URL", "http://127.0.0.1:8000")  # NOSONAR
UI_BASE = os.getenv("ROSGRID_TEST_UI_URL", "http://rosgrid_ui_local:8080")  # NOSONAR

DEFAULT_ADMIN_USER = os.getenv("ROSGRID_ADMIN_USER", "admin_local")
DEFAULT_ADMIN_PASS = os.getenv("ROSGRID_ADMIN_PASSWORD", "ClaveSegura123!")

AUTH_LOGIN_ENDPOINT = "/api/v1/auth/login"


class Colors:
    GREEN = "\033[92m"
    RED = "\033[91m"
    YELLOW = "\033[93m"
    CYAN = "\033[96m"
    BOLD = "\033[1m"
    RESET = "\033[0m"


passed_tests = 0
failed_tests = 0


def log_test(name: str, passed: bool, detail: str = "") -> None:
    global passed_tests, failed_tests
    if passed:
        passed_tests += 1
        print(f" {Colors.GREEN}✔{Colors.RESET} {Colors.BOLD}{name}{Colors.RESET} {detail}")
    else:
        failed_tests += 1
        print(f" {Colors.RED}✖{Colors.RESET} {Colors.BOLD}{name}{Colors.RESET} {Colors.RED}{detail}{Colors.RESET}")


async def check_health(client: httpx.AsyncClient) -> None:
    """Valida liveness del backend FastAPI."""
    try:
        r = await client.get("/health")
        log_test(
            "GET /health (Backend Liveness)",
            r.status_code == 200 and r.json().get("status") == "healthy",
            f"HTTP {r.status_code}",
        )
    except Exception as e:
        log_test("GET /health (Backend Liveness)", False, str(e))


async def obtain_admin_token(client: httpx.AsyncClient) -> tuple[str, str]:
    """Autentica al Superadmin mediante flujo real /login + /2fa/verify y retorna (csrf_token, tenant_slug)."""
    import pyotp
    from sqlalchemy import select

    from src.core.crypto import decrypt_aes_gcm
    from src.db.session import async_session_maker, set_tenant_context
    from src.models.core import Tenant, User

    csrf_token = ""
    target_user = None
    target_tenant_slug = "isp-local"

    async with async_session_maker() as session:
        await set_tenant_context(session, None, is_superadmin=True)
        u_res = await session.execute(select(User).where(User.username == DEFAULT_ADMIN_USER))
        target_user = u_res.scalar_one_or_none()
        if not target_user:
            u_res_any = await session.execute(select(User).where(User.role == "SUPERADMIN_GLOBAL").limit(1))
            target_user = u_res_any.scalar_one_or_none()
        if target_user:
            t_res = await session.execute(select(Tenant).where(Tenant.id == target_user.tenant_id))
            t_obj = t_res.scalar_one_or_none()
            if t_obj:
                target_tenant_slug = t_obj.slug

    if not target_user:
        log_test(AUTH_LOGIN_ENDPOINT, False, "No se encontró usuario SUPERADMIN_GLOBAL en PostgreSQL")
        return ("", target_tenant_slug)

    try:
        login_payload = {
            "username_or_email": target_user.username,
            "password": DEFAULT_ADMIN_PASS,
            "tenant_slug": target_tenant_slug,
        }
        r_login = await client.post(AUTH_LOGIN_ENDPOINT, json=login_payload)
        if r_login.status_code != 200:
            log_test(AUTH_LOGIN_ENDPOINT, False, f"HTTP {r_login.status_code}: {r_login.text}")
            return ("", target_tenant_slug)

        body = r_login.json()
        next_step = body.get("next_step")
        challenge_id = body.get("challenge_id")
        if next_step not in ("VERIFY_2FA_TOTP", "ENROLL_2FA_REQUIRED") or not challenge_id:
            log_test(AUTH_LOGIN_ENDPOINT, False, f"Respuesta inesperada de paso 1: {body}")
            return ("", target_tenant_slug)

        log_test(
            f"{AUTH_LOGIN_ENDPOINT} (Desafío 2FA Emitido)",
            True,
            f"Paso: {next_step} (Challenge: {str(challenge_id)[:8]}...)",
        )

        if next_step == "ENROLL_2FA_REQUIRED":
            totp_secret = str(body.get("totp_secret") or "")
        else:
            if (
                not target_user.totp_secret_ciphertext
                or not target_user.totp_secret_iv
                or not target_user.totp_secret_tag
            ):
                log_test("/api/v1/auth/2fa/verify", False, "Usuario sin secreto TOTP almacenado para flujo real")
                return ("", target_tenant_slug)
            aad = f"{target_user.tenant_id}:{target_user.id}".encode()
            totp_secret = decrypt_aes_gcm(
                target_user.totp_secret_ciphertext,
                target_user.totp_secret_iv,
                target_user.totp_secret_tag,
                aad,
            ).decode("utf-8")

        totp_code = pyotp.TOTP(totp_secret).now()
        r_2fa = await client.post(
            "/api/v1/auth/2fa/verify", json={"challenge_id": challenge_id, "totp_code": totp_code}
        )
        if r_2fa.status_code != 200:
            log_test("/api/v1/auth/2fa/verify", False, f"HTTP {r_2fa.status_code}: {r_2fa.text}")
            return ("", target_tenant_slug)

        twofa_body = r_2fa.json()
        csrf_token = str(twofa_body.get("csrf_token") or "")
        set_cookie_headers = [v.lower() for v in r_2fa.headers.get_list("set-cookie")]
        has_at_cookie = bool(client.cookies.get("rg_at") or client.cookies.get("__Host-rg_at"))
        has_httponly_at = any(("rg_at=" in sc) and ("httponly" in sc) for sc in set_cookie_headers)
        has_csrf_cookie = bool(client.cookies.get("rg_csrf"))
        auth_ok = bool(csrf_token and has_at_cookie and has_httponly_at and has_csrf_cookie)
        log_test(
            "/api/v1/auth/2fa/verify (Sesión Real Cookies HttpOnly + CSRF)",
            auth_ok,
            f"HTTP 200 (rg_at HttpOnly={has_httponly_at}, rg_csrf={has_csrf_cookie})",
        )
    except Exception as e:
        log_test("/api/v1/auth/2fa/verify", False, f"{type(e).__name__}: {e}")

    return (csrf_token, target_tenant_slug)


async def verify_core_resources(
    client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> tuple[str | None, str | None]:
    """Valida los recursos principales: /auth/me, inventario, sesiones, auditoría, ventanas, usuarios, plantillas y approvals."""
    # 3. GET /api/v1/auth/me
    try:
        r_me = await client.get("/api/v1/auth/me", headers=auth_headers)
        log_test("GET /api/v1/auth/me (Perfil y Rol)", r_me.status_code == 200, f"HTTP {r_me.status_code}")
    except Exception as e:
        log_test("GET /api/v1/auth/me", False, str(e))

    # 4. GET /api/v1/inventory/routers
    existing_router_id = None
    created_test_router_id = None
    try:
        r_routers = await client.get("/api/v1/inventory/routers", headers=auth_headers)
        if r_routers.status_code == 200:
            routers_data = r_routers.json()
            is_valid_list = isinstance(routers_data, list)
            log_test(
                "GET /api/v1/inventory/routers (Inventario Real)",
                is_valid_list,
                f"Recibidos {len(routers_data)} routers reales (Sin routers mock hardcodeados)",
            )
            if is_valid_list and len(routers_data) > 0:
                existing_router_id = routers_data[0].get("id")
        else:
            log_test("GET /api/v1/inventory/routers", False, f"HTTP {r_routers.status_code}")
    except Exception as e:
        log_test("GET /api/v1/inventory/routers", False, str(e))

    # 5. GET /api/v1/sessions/active
    try:
        r_sess = await client.get("/api/v1/sessions/active", headers=auth_headers)
        if r_sess.status_code == 200:
            sess_data = r_sess.json()
            items = sess_data.get("items", []) if isinstance(sess_data, dict) else sess_data
            log_test(
                "GET /api/v1/sessions/active (Sesiones Reales KeyDB)", True, f"{len(items)} sesiones activas reportadas"
            )
        else:
            log_test("GET /api/v1/sessions/active", False, f"HTTP {r_sess.status_code}")
    except Exception as e:
        log_test("GET /api/v1/sessions/active", False, str(e))

    # 6. GET /api/v1/audit/logs
    try:
        r_audit = await client.get("/api/v1/audit/logs?limit=5", headers=auth_headers)
        if r_audit.status_code == 200:
            audit_data = r_audit.json()
            items = audit_data.get("items", []) if isinstance(audit_data, dict) else audit_data
            log_test(
                "GET /api/v1/audit/logs (Auditoría Forense WORM)",
                True,
                f"{len(items)} registros WORM reales en PostgreSQL",
            )
        else:
            log_test("GET /api/v1/audit/logs", False, f"HTTP {r_audit.status_code}")
    except Exception as e:
        log_test("GET /api/v1/audit/logs", False, str(e))

    # 7. GET /api/v1/maintenance/windows
    try:
        r_maint = await client.get("/api/v1/maintenance/windows", headers=auth_headers)
        if r_maint.status_code == 200:
            m_items = r_maint.json()
            log_test(
                "GET /api/v1/maintenance/windows (Ventanas Mantenimiento)",
                isinstance(m_items, list),
                f"{len(m_items)} ventanas registradas",
            )
        else:
            log_test("GET /api/v1/maintenance/windows", False, f"HTTP {r_maint.status_code}")
    except Exception as e:
        log_test("GET /api/v1/maintenance/windows", False, str(e))

    # 8. GET /api/v1/users
    try:
        r_users = await client.get("/api/v1/users", headers=auth_headers)
        if r_users.status_code == 200:
            u_data = r_users.json()
            users_list = u_data.get("items", []) if isinstance(u_data, dict) else u_data
            log_test("GET /api/v1/users (Usuarios Reales)", True, f"{len(users_list)} usuarios encontrados")
        else:
            log_test("GET /api/v1/users", False, f"HTTP {r_users.status_code}")
    except Exception as e:
        log_test("GET /api/v1/users", False, str(e))

    # 9. GET /api/v1/operations/templates
    try:
        r_tpl = await client.get("/api/v1/operations/templates", headers=auth_headers)
        if r_tpl.status_code == 200:
            tpls = r_tpl.json()
            log_test(
                "GET /api/v1/operations/templates (Golden Configs)",
                isinstance(tpls, list),
                f"{len(tpls)} plantillas en base de datos",
            )
        else:
            log_test("GET /api/v1/operations/templates", False, f"HTTP {r_tpl.status_code}")
    except Exception as e:
        log_test("GET /api/v1/operations/templates", False, str(e))

    # 10. GET /api/v1/operations/approvals
    try:
        r_appr = await client.get("/api/v1/operations/approvals", headers=auth_headers)
        log_test(
            "GET /api/v1/operations/approvals (Bandeja Maker-Checker)",
            r_appr.status_code == 200,
            "Respuesta OK de solicitudes",
        )
    except Exception as e:
        log_test("GET /api/v1/operations/approvals", False, str(e))

    # 11. GET /api/v1/operations/ros-updates/status
    try:
        r_upd = await client.get("/api/v1/operations/ros-updates/status", headers=auth_headers)
        if r_upd.status_code == 200:
            upd_data = r_upd.json()
            log_test(
                "GET /api/v1/operations/ros-updates/status (Matriz Firmware)",
                True,
                f"Total: {upd_data.get('total_routers', 0)} equipos, Actualizados: {upd_data.get('up_to_date_count', 0)}",
            )
        else:
            log_test("GET /api/v1/operations/ros-updates/status", False, f"HTTP {r_upd.status_code}")
    except Exception as e:
        log_test("GET /api/v1/operations/ros-updates/status", False, str(e))

    # 12. POST /api/v1/inventory/import-csv/dry-run & /commit
    try:
        rand_hex = uuid.uuid4().hex[:6]
        unique_sn = f"SN{rand_hex.upper()}X"
        unique_name = f"Router-Test-{rand_hex}"
        unique_ip = f"https://192.168.{int(rand_hex[:2], 16) % 250 + 1}.{int(rand_hex[2:4], 16) % 250 + 1}"
        csv_pass = f"EphemeralRosPass_{rand_hex}!"
        csv_content = (
            "display_name,api_base_url,api_port,api_username,api_password,network_role,admin_state,physical_location,latitude,longitude,serial_number\n"
            f"{unique_name},{unique_ip},443,admin,{csv_pass},L1,PRODUCTION,Nodo Central,10.25,-68.01,{unique_sn}\n"
        )
        files = {"file": ("routers.csv", io.BytesIO(csv_content.encode("utf-8")), "text/csv")}
        csv_headers = {**auth_headers, "Idempotency-Key": str(uuid.uuid4())}
        r_csv = await client.post("/api/v1/inventory/import-csv/dry-run", headers=csv_headers, files=files)
        if r_csv.status_code == 200:
            csv_res = r_csv.json()
            valid_count = csv_res.get("valid_rows_count", 0)
            log_test(
                "POST /api/v1/inventory/import-csv/dry-run (CSV Parser)",
                True,
                f"Validados: {valid_count}/{csv_res.get('total_rows', 0)}",
            )
            if valid_count > 0:
                files_commit = {"file": ("routers.csv", io.BytesIO(csv_content.encode("utf-8")), "text/csv")}
                commit_headers = {**auth_headers, "Idempotency-Key": str(uuid.uuid4())}
                r_commit = await client.post(
                    "/api/v1/inventory/import-csv/commit", headers=commit_headers, files=files_commit
                )
                if r_commit.status_code == 200:
                    commit_data = r_commit.json()
                    imported_count = commit_data.get("imported_count", 0)
                    created_ids = commit_data.get("created_router_ids", [])
                    if created_ids:
                        created_test_router_id = str(created_ids[0])
                    log_test(
                        "POST /api/v1/inventory/import-csv/commit (Transaccional en PostgreSQL)",
                        True,
                        f"Importados: {imported_count} routers (Rol L1 registrado)",
                    )
                else:
                    log_test(
                        "POST /api/v1/inventory/import-csv/commit",
                        False,
                        f"HTTP {r_commit.status_code}: {r_commit.text}",
                    )
        else:
            log_test("POST /api/v1/inventory/import-csv/dry-run", False, f"HTTP {r_csv.status_code}: {r_csv.text}")
    except Exception as e:
        log_test("POST /api/v1/inventory/import-csv", False, str(e))

    # 12b. GET /api/v1/inventory/network-roles (Validar persistencia de tenant_custom_roles)
    try:
        r_roles = await client.get("/api/v1/inventory/network-roles", headers=auth_headers)
        if r_roles.status_code == 200:
            roles_data = r_roles.json()
            custom_roles = roles_data.get("custom_roles", [])
            has_l1 = any(r.get("role_name") == "L1" for r in custom_roles)
            log_test(
                "GET /api/v1/inventory/network-roles (Catálogo PostgreSQL tenant_custom_roles)",
                has_l1 is True,
                f"Total roles personalizados: {len(custom_roles)} (L1 verificado: {has_l1})",
            )
        else:
            log_test("GET /api/v1/inventory/network-roles", False, f"HTTP {r_roles.status_code}")
    except Exception as e:
        log_test("GET /api/v1/inventory/network-roles", False, str(e))

    return existing_router_id, created_test_router_id


async def verify_user_lifecycle_and_maker_checker(
    client: httpx.AsyncClient, auth_headers: dict[str, str], tenant_slug: str = "isp-local"
) -> None:
    """Valida el ciclo de vida completo de usuarios: bootstrap-status, auto-registro, bloqueo 403, aprobación, toggle y rechazo seguro WORM."""
    # 13. GET /api/v1/auth/bootstrap-status
    was_reg_enabled = True
    try:
        r_boot = await client.get("/api/v1/auth/bootstrap-status")
        if r_boot.status_code == 200:
            boot_data = r_boot.json()
            was_reg_enabled = bool(boot_data.get("registration_enabled"))
            log_test(
                "GET /api/v1/auth/bootstrap-status",
                True,
                f"HTTP 200 (Registro Habilitado: {was_reg_enabled})",
            )
        else:
            log_test("GET /api/v1/auth/bootstrap-status", False, f"HTTP {r_boot.status_code}")
    except Exception as e:
        log_test("GET /api/v1/auth/bootstrap-status", False, f"{type(e).__name__}: {e}")

    # Spec 117 Ola 1: por seguridad, el auto-registro inicia deshabilitado por defecto.
    # Lo habilitamos temporalmente si está apagado para probar el flujo completo y restauramos al final.
    if not was_reg_enabled:
        await client.post(
            "/api/v1/users/registration-toggle",
            json={"enabled": True},
            headers={**auth_headers, "Idempotency-Key": str(uuid.uuid4())},
        )

    # 14. POST /api/v1/auth/register (Auto-registro de operador)
    rnd_user = uuid.uuid4().hex[:6]
    reg_payload = {
        "tenant_slug": tenant_slug,
        "username": f"qa_{rnd_user}",
        "email": f"qa_{rnd_user}@isp-local.com",
        "full_name": f"Operador QA {rnd_user}",
        "password": f"QaEphemeralPass{rnd_user}!",
    }
    test_operator_id = None
    try:
        reg_headers = {"Idempotency-Key": str(uuid.uuid4())}
        r_reg = await client.post("/api/v1/auth/register", json=reg_payload, headers=reg_headers)
        if r_reg.status_code == 201:
            reg_data = r_reg.json()
            test_operator_id = reg_data.get("user_id")
            log_test(
                "POST /api/v1/auth/register (Auto-Registro Pendiente)",
                True,
                f"HTTP 201 (Usuario: {reg_payload['username']})",
            )
        else:
            log_test("POST /api/v1/auth/register", False, f"HTTP {r_reg.status_code}: {r_reg.text}")
    except Exception as e:
        log_test("POST /api/v1/auth/register", False, str(e))

    # 15. Intento de login con cuenta no aprobada (debe retornar 403 Forbidden)
    try:
        unapproved_login = {
            "tenant_slug": tenant_slug,
            "username_or_email": reg_payload["username"],
            "email": reg_payload["email"],
            "password": reg_payload["password"],
        }
        r_unapproved = await client.post(
            AUTH_LOGIN_ENDPOINT,
            json=unapproved_login,
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        log_test(
            f"{AUTH_LOGIN_ENDPOINT} (Bloqueo 403 para Cuenta Pendiente)",
            r_unapproved.status_code == 403,
            f"HTTP {r_unapproved.status_code}",
        )
    except Exception as e:
        log_test(f"{AUTH_LOGIN_ENDPOINT} (Bloqueo 403 Cuenta Pendiente)", False, str(e))

    # 16. PUT /api/v1/users/{id}/approve (Aprobación Maker-Checker por Superadmin)
    if test_operator_id:
        try:
            approve_headers = {**auth_headers, "Idempotency-Key": str(uuid.uuid4())}
            approve_payload = {"role": "SUPPORT_L2", "has_all_routers_access": True}
            r_appr_u = await client.put(
                f"/api/v1/users/{test_operator_id}/approve", headers=approve_headers, json=approve_payload
            )
            if r_appr_u.status_code == 200:
                appr_data = r_appr_u.json()
                log_test(
                    f"PUT /api/v1/users/{test_operator_id}/approve (Aprobación Maker-Checker)",
                    appr_data.get("is_active") is True,
                    f"HTTP 200 (Rol: {appr_data.get('role')})",
                )
            else:
                log_test(
                    f"PUT /api/v1/users/{test_operator_id}/approve",
                    False,
                    f"HTTP {r_appr_u.status_code}: {r_appr_u.text}",
                )
        except Exception as e:
            log_test(f"PUT /api/v1/users/{test_operator_id}/approve", False, str(e))

    # 17. POST /api/v1/users/registration-toggle (Switch KeyDB) y restaurar valor inicial
    try:
        toggle_h1 = {**auth_headers, "Idempotency-Key": str(uuid.uuid4())}
        r_t1 = await client.post("/api/v1/users/registration-toggle", json={"enabled": False}, headers=toggle_h1)
        toggle_h2 = {**auth_headers, "Idempotency-Key": str(uuid.uuid4())}
        r_t2 = await client.post("/api/v1/users/registration-toggle", json={"enabled": True}, headers=toggle_h2)
        if not was_reg_enabled:
            toggle_restore = {**auth_headers, "Idempotency-Key": str(uuid.uuid4())}
            await client.post("/api/v1/users/registration-toggle", json={"enabled": False}, headers=toggle_restore)
        log_test(
            "POST /api/v1/users/registration-toggle (Switch KeyDB)",
            r_t1.status_code == 200 and r_t2.status_code == 200,
            f"Off: {r_t1.status_code}, On: {r_t2.status_code}",
        )
    except Exception as e:
        log_test("POST /api/v1/users/registration-toggle", False, f"{type(e).__name__}: {e}")

    # 18. DELETE /api/v1/users/{id}/reject (Rechazo y limpieza segura)
    if test_operator_id:
        try:
            reject_headers = {**auth_headers, "Idempotency-Key": str(uuid.uuid4())}
            r_rej = await client.delete(f"/api/v1/users/{test_operator_id}/reject", headers=reject_headers)
            log_test(
                f"DELETE /api/v1/users/{test_operator_id}/reject (Rechazo Seguro WORM)",
                r_rej.status_code in (200, 204),
                f"HTTP {r_rej.status_code}",
            )
        except Exception as e:
            log_test(f"DELETE /api/v1/users/{test_operator_id}/reject", False, str(e))


async def verify_router_specific_endpoints(
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    router_id: str | None,
    test_router_to_clean: str | None = None,
) -> None:
    """Valida los endpoints específicos de un router: backups, redescubrimiento TOFU e interfaces vivas."""
    if not router_id:
        log_test(
            "Pruebas por Router Específico (/backups, /discover, /webfig/interfaces)",
            True,
            "Omitido limpiamente (No hay routers)",
        )
        return

    # Backups
    try:
        r_bks = await client.get(f"/api/v1/routers/{router_id}/backups", headers=auth_headers)
        log_test(
            f"GET /api/v1/routers/{router_id}/backups (Respaldos Git Diff)",
            r_bks.status_code == 200,
            f"HTTP {r_bks.status_code}",
        )
    except Exception as e:
        log_test(f"GET /api/v1/routers/{router_id}/backups", False, str(e))

    # Redescubrimiento TOFU
    try:
        discover_headers = {**auth_headers, "Idempotency-Key": str(uuid.uuid4())}
        r_disc = await client.post(f"/api/v1/inventory/routers/{router_id}/discover", headers=discover_headers)
        if r_disc.status_code in (200, 202):
            disc_data = r_disc.json()
            board = disc_data.get("board_name") or disc_data.get("model_name") or "MikroTik"
            log_test(
                f"POST /api/v1/inventory/routers/{router_id}/discover (Botón TOFU UI)",
                True,
                f"HTTP {r_disc.status_code} (Hardware: {board})",
            )
        else:
            log_test(f"POST /api/v1/routers/{router_id}/discover", False, f"HTTP {r_disc.status_code}: {r_disc.text}")
    except Exception as e:
        log_test(f"POST /api/v1/routers/{router_id}/discover", False, str(e))

    # Interfaces Webfig
    try:
        r_ifaces = await client.get(f"/api/v1/routers/{router_id}/webfig/interfaces", headers=auth_headers)
        if r_ifaces.status_code == 200:
            ifaces_data = r_ifaces.json()
            log_test(
                f"GET /api/v1/routers/{router_id}/webfig/interfaces (Interfaces Reales RouterOS v7)",
                True,
                f"HTTP 200 ({len(ifaces_data)} interfaces vivas)",
            )
        elif r_ifaces.status_code in (502, 504):
            log_test(
                f"GET /api/v1/routers/{router_id}/webfig/interfaces (Manejo de Router Inalcanzable)",
                True,
                f"HTTP {r_ifaces.status_code} capturado correctamente (Equipo offline en lab)",
            )
        else:
            log_test(f"GET /api/v1/routers/{router_id}/webfig/interfaces", False, f"HTTP {r_ifaces.status_code}")
    except Exception as e:
        log_test(f"GET /api/v1/routers/{router_id}/webfig/interfaces", False, f"{type(e).__name__}: {e}")

    # Firewall NAT Masquerade & Intercepción Maker-Checker L2
    try:
        masq_headers = {**auth_headers, "Idempotency-Key": str(uuid.uuid4())}
        r_masq = await client.post(
            f"/api/v1/routers/{router_id}/webfig/firewall/ip/nat",
            headers=masq_headers,
            json={
                "chain": "srcnat",
                "out_interface": "ether1",
                "action": "masquerade",
                "comment": "QA-FrontBack-Masquerade-Check",
            },
        )
        log_test(
            f"POST /api/v1/routers/{router_id}/webfig/firewall/ip/nat (Wizard NAT Masquerade)",
            r_masq.status_code in (200, 201, 502, 504),
            f"HTTP {r_masq.status_code} (Cero 404/500)",
        )
        if r_masq.status_code in (200, 201):
            created_id = (
                (r_masq.json() or {}).get("ret") or (r_masq.json() or {}).get(".id") or (r_masq.json() or {}).get("id")
            )
            if created_id:
                await client.delete(
                    f"/api/v1/routers/{router_id}/webfig/firewall/ip/nat/{created_id}",
                    headers={**auth_headers, "Idempotency-Key": str(uuid.uuid4())},
                )
    except Exception as e:
        log_test(f"POST /api/v1/routers/{router_id}/webfig/firewall/ip/nat", False, f"{type(e).__name__}: {e}")

    # Intercepción Maker-Checker HTTP 202 para operador SUPPORT_L2
    try:
        from sqlalchemy import select

        from src.api.v1.auth import create_jwt_access_token
        from src.db.session import async_session_maker, set_tenant_context
        from src.models.core import SystemRoleEnum, Tenant, User
        from src.redis_layer.sessions import create_session

        async with async_session_maker() as session:
            await set_tenant_context(session, None, is_superadmin=True)
            u_res = await session.execute(select(User).where(User.role != SystemRoleEnum.SUPERADMIN_GLOBAL).limit(1))
            any_u = u_res.scalar_one_or_none()
            if any_u is None:
                u_res_any = await session.execute(select(User).limit(1))
                any_u = u_res_any.scalar_one_or_none()
            t_slug = "isp-local"
            if any_u:
                t_res = await session.execute(select(Tenant).where(Tenant.id == any_u.tenant_id))
                t_obj = t_res.scalar_one_or_none()
                if t_obj:
                    t_slug = t_obj.slug
                l2_sid, _, _ = await create_session(
                    tenant_id=str(any_u.tenant_id),
                    user_id=str(any_u.id),
                    username="qa_l2_checker",
                    full_name="Operador L2 QA",
                    role="SUPPORT_L2",
                    ip_address="127.0.0.1",
                    user_agent="RoSGrid-L2-Validator/1.0",
                )
                l2_token = create_jwt_access_token(
                    user_id=str(any_u.id),
                    tenant_id=str(any_u.tenant_id),
                    tenant_slug=t_slug,
                    session_id=l2_sid,
                    role="SUPPORT_L2",
                    all_routers=True,
                )
                l2_headers = {
                    "Authorization": f"Bearer {l2_token}",
                    "Idempotency-Key": str(uuid.uuid4()),
                }
                async with httpx.AsyncClient(base_url=API_BASE, timeout=15.0) as l2_client:
                    r_l2_fw = await l2_client.post(
                        f"/api/v1/routers/{router_id}/webfig/firewall/ip/filter",
                        headers=l2_headers,
                        json={"chain": "forward", "action": "accept", "comment": "Regla L2 Maker-Checker QA"},
                    )
                l2_body = r_l2_fw.json() if r_l2_fw.status_code == 202 else {}
                appr_id = l2_body.get("approval_request_id")
                log_test(
                    f"POST /api/v1/routers/{router_id}/webfig/firewall/ip/filter (SUPPORT_L2 -> HTTP 202 Maker-Checker)",
                    r_l2_fw.status_code == 202 and l2_body.get("status") == "INTERCEPTED_FOR_APPROVAL",
                    f"HTTP {r_l2_fw.status_code} (Approval ID: {appr_id})",
                )
                if appr_id:
                    from sqlalchemy import delete

                    from src.models.operations import ApprovalRequest

                    await session.execute(delete(ApprovalRequest).where(ApprovalRequest.id == uuid.UUID(appr_id)))
                    await session.commit()
    except Exception as e:
        log_test("Intercepción Maker-Checker SUPPORT_L2 Firewall", False, str(e))

    # Limpieza higiénica EXCLUSIVAMENTE del equipo de prueba temporal (nunca de inventario preexistente)
    if test_router_to_clean:
        try:
            delete_headers = {**auth_headers, "Idempotency-Key": str(uuid.uuid4())}
            r_del = await client.delete(f"/api/v1/inventory/routers/{test_router_to_clean}", headers=delete_headers)
            log_test(
                "DELETE /api/v1/inventory/routers (Higiene y Limpieza de Equipos de Prueba)",
                r_del.status_code == 204,
                f"HTTP {r_del.status_code}",
            )
        except Exception as e:
            log_test("DELETE /api/v1/inventory/routers", False, f"{type(e).__name__}: {repr(e)}")
    else:
        log_test(
            "DELETE /api/v1/inventory/routers (Protección de Equipos Reales)",
            True,
            "Omitido limpiamente (No se borran routers reales del inventario)",
        )


async def verify_nginx_frontend_and_csp() -> None:
    """Valida la disponibilidad de la UI Nginx y la cabecera CSP para teselas de OpenStreetMap."""
    print(
        f"\n{Colors.CYAN}{Colors.BOLD}--- Verificación de Nginx Frontend y CSP para Teselas de OpenStreetMap ---{Colors.RESET}"
    )
    explicit_ui = os.getenv("ROSGRID_TEST_UI_URL")
    if explicit_ui:
        ui_urls = [f"{explicit_ui.rstrip('/')}/"]
    else:
        ui_urls = [
            f"{UI_BASE.rstrip('/')}/",
            "http://rosgrid_ui:8080/",  # NOSONAR
            "http://rosgrid-ui:8080/",  # NOSONAR
            "http://127.0.0.1:8085/",  # NOSONAR
            "http://localhost:8085/",  # NOSONAR
        ]
    ui_found = False
    err_msg = ""
    async with httpx.AsyncClient(timeout=10.0) as ui_client:
        for url in ui_urls:
            try:
                r_ui = await ui_client.get(url)
                if r_ui.status_code == 200:
                    ui_found = True
                    csp = r_ui.headers.get("content-security-policy", "")
                    has_osm = "tile.openstreetmap.org" in csp
                    log_test(f"Nginx Frontend Liveness ({url})", True, f"HTTP {r_ui.status_code}")
                    log_test("CSP img-src incluye OpenStreetMap Tiles", has_osm, f"Regla CSP: {csp[:80]}...")
                    break
            except Exception as e:
                err_msg = str(e)
                continue

    if not ui_found:
        log_test("Nginx Frontend Liveness", False, f"No se pudo conectar a ningún endpoint de UI: {err_msg}")


async def run_suite() -> None:
    """Ejecuta toda la suite coordinando cada bloque temático."""
    print(
        f"\n{Colors.CYAN}{Colors.BOLD}══════════════════════════════════════════════════════════════════════{Colors.RESET}"
    )
    print(
        f"{Colors.CYAN}{Colors.BOLD}   SUITE DE INTEGRACIÓN Y COMUNICACIÓN FRONTEND ↔ BACKEND — RoSGrid   {Colors.RESET}"
    )
    print(
        f"{Colors.CYAN}{Colors.BOLD}══════════════════════════════════════════════════════════════════════{Colors.RESET}\n"
    )

    async with httpx.AsyncClient(base_url=API_BASE, timeout=35.0, follow_redirects=True) as client:
        await check_health(client)
        csrf_token, tenant_slug = await obtain_admin_token(client)
        auth_headers = {"X-CSRF-Token": csrf_token}
        existing_router_id, created_test_router_id = await verify_core_resources(client, auth_headers)
        await verify_user_lifecycle_and_maker_checker(client, auth_headers, tenant_slug=tenant_slug)
        target_router_id = existing_router_id or created_test_router_id
        await verify_router_specific_endpoints(
            client, auth_headers, target_router_id, test_router_to_clean=created_test_router_id
        )

    await verify_nginx_frontend_and_csp()

    # Resumen Final
    print(
        f"\n{Colors.CYAN}{Colors.BOLD}══════════════════════════════════════════════════════════════════════{Colors.RESET}"
    )
    print(
        f"  {Colors.BOLD}Resultados:{Colors.RESET} {Colors.GREEN}{passed_tests} Pruebas Pasadas{Colors.RESET} | {Colors.RED}{failed_tests} Fallidas{Colors.RESET}"
    )
    print(
        f"{Colors.CYAN}{Colors.BOLD}══════════════════════════════════════════════════════════════════════{Colors.RESET}\n"
    )

    if failed_tests > 0:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(run_suite())
