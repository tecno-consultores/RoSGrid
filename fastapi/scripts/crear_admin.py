#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""
Script de Semilla (Seeder) y Creación del Super Administrador Inicial de RoSGrid.
Permite aprovisionar el primer Tenant y el usuario SUPERADMIN_GLOBAL tanto de forma
interactiva como desatendida mediante variables de entorno o argumentos CLI.
"""

import argparse
import asyncio
import getpass
import hashlib
import os
import secrets
import sys
import uuid
from pathlib import Path

import pyotp
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

_APP_ROOT = Path(__file__).resolve().parents[1]
if str(_APP_ROOT) not in sys.path:
    sys.path.insert(0, str(_APP_ROOT))

from src.core.audit import write_audit_log  # noqa: E402
from src.core.config import settings  # noqa: E402
from src.core.crypto import encrypt_aes_gcm, hash_password, validate_stig_password_complexity  # noqa: E402
from src.db.session import set_tenant_context  # noqa: E402
from src.models.core import SystemRoleEnum, Tenant, TenantStatusEnum, User  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Aprovisionar el Tenant Principal y Super Administrador Inicial de RoSGrid"
    )
    parser.add_argument("--tenant-name", help="Nombre descriptivo de la organización principal", default=None)
    parser.add_argument("--tenant-slug", help="Identificador único (slug) del tenant (ej: master)", default=None)
    parser.add_argument("--username", help="Nombre de usuario del Super Administrador", default=None)
    parser.add_argument("--email", help="Correo electrónico corporativo del Super Administrador", default=None)
    parser.add_argument("--password", help="Contraseña segura (mínimo 15 caracteres)", default=None)
    parser.add_argument(
        "--password-stdin",
        help="Leer la contraseña segura desde stdin (mínimo 15 caracteres, evita exponerla en argv)",
        action="store_true",
    )
    parser.add_argument("--full-name", help="Nombre completo del Super Administrador", default=None)
    parser.add_argument("--check-only", help="Solo verificar si el sistema ya está inicializado", action="store_true")
    return parser.parse_args()


async def check_is_initialized(session: AsyncSession) -> bool:
    count = await session.scalar(select(func.count(User.id)))
    return (count or 0) > 0


async def create_superadmin(
    session: AsyncSession,
    tenant_name: str,
    tenant_slug: str,
    username: str,
    email: str,
    password: str,
    full_name: str,
) -> tuple[Tenant, User, str, list[str]]:
    # 1. Crear o reutilizar Tenant
    stmt_t = select(Tenant).where(Tenant.slug == tenant_slug)
    res_t = await session.execute(stmt_t)
    tenant = res_t.scalar_one_or_none()
    if not tenant:
        tenant = Tenant(
            id=uuid.uuid4(),
            name=tenant_name,
            slug=tenant_slug,
            status=TenantStatusEnum.ACTIVE,
        )
        session.add(tenant)
        await session.flush()

    # 2. Generar TOTP Secret y Códigos de Respaldo
    totp_secret = pyotp.random_base32()
    backup_codes = [secrets.token_hex(4).upper() for _ in range(8)]
    backup_hashes = [hashlib.sha256(c.encode("utf-8")).hexdigest() for c in backup_codes]

    admin_id = uuid.uuid4()
    aad = f"{tenant.id}:{admin_id}".encode("utf-8")
    ct, iv, tag = encrypt_aes_gcm(totp_secret.encode("utf-8"), aad)

    # 3. Crear Usuario Super Administrador
    admin_pwd_hash = hash_password(password)
    admin_user = User(
        id=admin_id,
        tenant_id=tenant.id,
        username=username,
        email=email,
        full_name=full_name,
        password_hash=admin_pwd_hash,
        password_history_hashes=[admin_pwd_hash],
        role=SystemRoleEnum.SUPERADMIN_GLOBAL,
        is_active=True,
        is_locked=False,
        failed_login_attempts=0,
        totp_enabled=True,
        totp_secret_ciphertext=ct,
        totp_secret_iv=iv,
        totp_secret_tag=tag,
        totp_recovery_codes_hashes=backup_hashes,
        has_all_routers_access=True,
    )
    session.add(admin_user)
    await session.flush()
    await write_audit_log(
        session=session,
        tenant_id=tenant.id,
        actor_user_id=admin_user.id,
        actor_username=admin_user.username,
        actor_role=SystemRoleEnum.SUPERADMIN_GLOBAL,
        actor_ip="127.0.0.1",
        actor_user_agent="RoSGrid-CLI/crear_admin",
        event_category="AUTHENTICATION",
        event_action="SUPERADMIN_CREATED",
        status_code=201,
        after_state={
            "tenant_slug": tenant.slug,
            "username": admin_user.username,
            "role": SystemRoleEnum.SUPERADMIN_GLOBAL.value,
        },
    )
    await session.commit()
    await session.refresh(tenant)
    await session.refresh(admin_user)

    return tenant, admin_user, totp_secret, backup_codes


async def main() -> None:
    args = parse_args()
    engine = create_async_engine(settings.ROSGRID_DATABASE_URL, echo=False)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    try:
        async with session_factory() as session:
            await set_tenant_context(session, None, is_superadmin=True)
            is_init = await check_is_initialized(session)
            if args.check_only:
                if is_init:
                    print("[RoSGrid Seeder] El sistema ya está inicializado con al menos un usuario.")
                    sys.exit(0)
                else:
                    print("[RoSGrid Seeder] El sistema NO está inicializado (0 usuarios en base de datos).")
                    sys.exit(1)

            if is_init:
                print("[AVISO] Ya existen usuarios registrados en la base de datos de RoSGrid.")
                print("Para crear usuarios adicionales, utiliza la API administrativa o la consola web.")
                sys.exit(0)

            print("==============================================================================")
            print("          🛡️ Asistente de Inicialización de Super Administrador RoSGrid        ")
            print("==============================================================================")

            is_tty = sys.stdin.isatty()
            tenant_name = args.tenant_name or (
                input("Nombre de la Organización Principal [Empresa Principal]: ").strip() if is_tty else ""
            )
            tenant_name = tenant_name or "Empresa Principal"

            tenant_slug = args.tenant_slug or (
                input("Slug único de la Organización [master]: ").strip().lower() if is_tty else ""
            )
            tenant_slug = (tenant_slug or "master").strip().lower()

            username = args.username or (
                input("Nombre de usuario del Super Administrador [superadmin]: ").strip() if is_tty else ""
            )
            username = username or "superadmin"

            email = args.email or (
                input("Correo electrónico del Super Administrador [admin@rosgrid.local]: ").strip() if is_tty else ""
            )
            email = email or "admin@rosgrid.local"

            full_name = args.full_name or (
                input("Nombre completo del Super Administrador [Super Administrador]: ").strip() if is_tty else ""
            )
            full_name = full_name or "Super Administrador"

            env_password = os.getenv("ROSGRID_ADMIN_PASSWORD")
            non_interactive = bool(
                args.password_stdin or args.password is not None or env_password is not None or not is_tty
            )

            if args.password_stdin:
                password = sys.stdin.readline().rstrip("\r\n")
            elif args.password is not None:
                password = str(args.password)
            elif env_password is not None:
                password = env_password
            else:
                password = None

            if non_interactive:
                if not password:
                    print(
                        "[ERROR] Se requiere contraseña válida vía --password-stdin, ROSGRID_ADMIN_PASSWORD o --password en modo no interactivo.",
                        file=sys.stderr,
                    )
                    sys.exit(1)
                ok_pwd, pwd_err = validate_stig_password_complexity(password)
                if not ok_pwd:
                    print(f"[ERROR] {pwd_err}", file=sys.stderr)
                    sys.exit(1)
            else:
                while True:
                    if password:
                        ok_pwd, pwd_err = validate_stig_password_complexity(password)
                        if ok_pwd:
                            break
                        print(f"[ERROR] {pwd_err}")
                    password = getpass.getpass(
                        "Contraseña del Super Administrador (mínimo 15 caracteres, mayús/minús/número/símbolo): "
                    )

            print("\nAprovisionando organización y Super Administrador...")
            tenant, user, totp_secret, backup_codes = await create_superadmin(
                session=session,
                tenant_name=tenant_name,
                tenant_slug=tenant_slug,
                username=username,
                email=email,
                password=password,
                full_name=full_name,
            )

            totp = pyotp.totp.TOTP(totp_secret)
            uri = totp.provisioning_uri(name=email, issuer_name="RoSGrid")

            print("==============================================================================")
            print("🎉 ¡Super Administrador Inicial de RoSGrid Aprovisionado Exitosamente!")
            print("==============================================================================")
            print(f"  • Organización (Tenant Name): {tenant.name}")
            print(f"  • Slug de Organización:       {tenant.slug}")
            print(f"  • Usuario (Username):         {user.username}")
            print(f"  • Correo (Email):             {user.email}")
            print(f"  • Rol Asignado:               {user.role.value}")
            print("------------------------------------------------------------------------------")
            print("🔑 Credenciales de Autenticación de Dos Factores (2FA TOTP):")
            print(f"  • Secreto TOTP Manual:        {totp_secret}")
            print(f"  • URI de Aprovisionamiento:   {uri}")
            print("------------------------------------------------------------------------------")
            print("🛡️ Códigos de Respaldo de Emergencia (Guárdalos en un lugar seguro fuera de línea):")
            for i, code in enumerate(backup_codes, 1):
                print(f"    [{i}] {code}")
            print("==============================================================================")
            print("Accede a la interfaz web con el Slug, Usuario y Clave configurados.")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
