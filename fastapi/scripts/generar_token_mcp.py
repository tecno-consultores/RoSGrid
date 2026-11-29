#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""
Script de Generación de Tokens de Servicio de Larga Duración (Bearer JWT) para Agentes IA MCP.
Permite emitir tokens estables para Hermes Agent y Claude Desktop asociados al rol SERVICE_ACCOUNT,
registrando la sesión activa en KeyDB sin requerir interacción web ni códigos 2FA efímeros.
"""

import argparse
import asyncio
import ipaddress
import json
import os
import secrets
import sys
import time
import uuid
from pathlib import Path

import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

_APP_ROOT = Path(__file__).resolve().parents[1]
if str(_APP_ROOT) not in sys.path:
    sys.path.insert(0, str(_APP_ROOT))

from src.core.config import settings  # noqa: E402
from src.core.crypto import hash_password  # noqa: E402
from src.db.session import set_tenant_context  # noqa: E402
from src.models.core import SystemRoleEnum, Tenant, User  # noqa: E402
from src.redis_layer.client import close_redis_client, get_redis_client  # noqa: E402

DEFAULT_MCP_CIDRS: list[str] = [
    "127.0.0.1/32",
    "172.16.0.0/12",
    "10.0.0.0/8",
    "192.168.0.0/16",
    "::1/128",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generar Token Bearer JWT de Larga Duración para Agentes IA MCP (SERVICE_ACCOUNT)"
    )
    parser.add_argument("--username", help="Nombre de usuario del Service Account (ej: mcp-agent)", required=True)
    parser.add_argument("--tenant-slug", help="Slug de la organización (opcional)", default=None)
    parser.add_argument(
        "--expiry-days",
        help="Días de validez del token (default: 90 días, max: 365)",
        type=int,
        default=90,
    )
    parser.add_argument(
        "--allowed-cidrs",
        help="Lista de CIDRs separados por coma autorizados para el SERVICE_ACCOUNT",
        default=None,
    )
    parser.add_argument(
        "--raw-token",
        help="Imprimir únicamente la cadena del token JWT en stdout (ideal para pipelines y scripts)",
        action="store_true",
    )
    return parser.parse_args()


def _parse_and_validate_cidrs(allowed_cidrs: str | None) -> list[str]:
    if allowed_cidrs is None:
        return list(DEFAULT_MCP_CIDRS)
    raw_items = [c.strip() for c in allowed_cidrs.split(",") if c.strip()]
    if not raw_items:
        print("[ERROR] --allowed-cidrs no puede estar vacío.", file=sys.stderr)
        sys.exit(1)
    validated: list[str] = []
    for item in raw_items:
        try:
            validated.append(str(ipaddress.ip_network(item, strict=False)))
        except ValueError as exc:
            print(f"[ERROR] CIDR inválido '{item}': {exc}", file=sys.stderr)
            sys.exit(1)
    return validated


async def _resolve_or_provision_service_account(
    session: AsyncSession,
    username: str,
    tenant_slug: str | None,
    allowed_cidrs: str | None,
) -> tuple[User, Tenant]:
    clean_tenant_slug = tenant_slug.strip().lower() if tenant_slug and tenant_slug.strip() else None
    cidrs_list = _parse_and_validate_cidrs(allowed_cidrs)

    stmt = select(User).where(User.username == username)
    user_res = await session.execute(stmt)
    raw_rows = user_res.scalars().all()
    if isinstance(raw_rows, (list, tuple)):
        matched_users = list(raw_rows)
        if len(matched_users) > 1:
            if not clean_tenant_slug:
                print(
                    f"[ERROR] Existen múltiples usuarios '{username}' en distintas organizaciones; "
                    "especifique --tenant-slug.",
                    file=sys.stderr,
                )
                sys.exit(1)
            t_obj = (await session.execute(select(Tenant).where(Tenant.slug == clean_tenant_slug))).scalar_one_or_none()
            if not t_obj:
                print(f"[ERROR] Organización '{clean_tenant_slug}' no encontrada.", file=sys.stderr)
                sys.exit(1)
            user = next((u for u in matched_users if u.tenant_id == t_obj.id), None)
        else:
            user = matched_users[0] if matched_users else None
    else:
        user = user_res.scalar_one_or_none()

    if user:
        tenant = (await session.execute(select(Tenant).where(Tenant.id == user.tenant_id))).scalar_one_or_none()
        if not tenant:
            print(f"[ERROR] Organización asociada a '{username}' no encontrada.", file=sys.stderr)
            sys.exit(1)
        if clean_tenant_slug and tenant.slug != clean_tenant_slug:
            print(
                f"[ERROR] El usuario pertenece al tenant '{tenant.slug}', no a '{clean_tenant_slug}'.",
                file=sys.stderr,
            )
            sys.exit(1)

        if user.role != SystemRoleEnum.SERVICE_ACCOUNT:
            svc_username = f"{username}_mcp"
            print(
                f"[INFO] El usuario '{username}' tiene rol '{user.role.value}'. "
                f"Resolviendo cuenta SERVICE_ACCOUNT dedicada ('{svc_username}') para Zero-Trust MCP...",
                file=sys.stderr,
            )
            svc_stmt = select(User).where(
                User.tenant_id == tenant.id,
                User.username == svc_username,
            )
            svc_user = (await session.execute(svc_stmt)).scalar_one_or_none()
            if not svc_user:
                svc_pwd_hash = hash_password(secrets.token_urlsafe(24))
                svc_user = User(
                    id=uuid.uuid4(),
                    tenant_id=tenant.id,
                    username=svc_username,
                    email=f"{svc_username}@{tenant.slug}.local",
                    full_name=f"MCP Service Account ({svc_username})",
                    password_hash=svc_pwd_hash,
                    password_history_hashes=[svc_pwd_hash],
                    role=SystemRoleEnum.SERVICE_ACCOUNT,
                    is_active=True,
                    is_locked=False,
                    failed_login_attempts=0,
                    totp_enabled=False,
                    has_all_routers_access=True,
                    allowed_cidr_list=cidrs_list,
                )
                session.add(svc_user)
                await session.commit()
                await session.refresh(svc_user)
            user = svc_user
    else:
        if clean_tenant_slug:
            tenant = (
                await session.execute(select(Tenant).where(Tenant.slug == clean_tenant_slug))
            ).scalar_one_or_none()
        else:
            tenant = (await session.execute(select(Tenant).limit(1))).scalar_one_or_none()

        if not tenant:
            print(
                f"[ERROR] No se encontró la organización '{clean_tenant_slug or 'principal'}' "
                f"para aprovisionar '{username}'.",
                file=sys.stderr,
            )
            sys.exit(1)

        print(
            f"[INFO] Aprovisionando cuenta SERVICE_ACCOUNT '{username}' en organización '{tenant.slug}'...",
            file=sys.stderr,
        )
        pwd_hash = hash_password(secrets.token_urlsafe(24))
        user = User(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            username=username,
            email=f"{username}@{tenant.slug}.local",
            full_name=f"MCP Service Account ({username})",
            password_hash=pwd_hash,
            password_history_hashes=[pwd_hash],
            role=SystemRoleEnum.SERVICE_ACCOUNT,
            is_active=True,
            is_locked=False,
            failed_login_attempts=0,
            totp_enabled=False,
            has_all_routers_access=True,
            allowed_cidr_list=cidrs_list,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

    if not user.allowed_cidr_list or allowed_cidrs is not None:
        user.allowed_cidr_list = cidrs_list
        await session.commit()
        await session.refresh(user)

    return user, tenant


async def _generate_mcp_token_details(
    session: AsyncSession,
    username: str,
    tenant_slug: str | None,
    expiry_days: int,
    allowed_cidrs: str | None = None,
) -> tuple[str, str, str, str, str]:
    user, tenant = await _resolve_or_provision_service_account(
        session=session,
        username=username,
        tenant_slug=tenant_slug,
        allowed_cidrs=allowed_cidrs,
    )

    # 4. Generar identificador de sesión y registrar en KeyDB
    session_id = str(uuid.uuid4())
    redis = get_redis_client()
    sess_key = f"rg:{user.tenant_id}:sess:{session_id}"
    now = int(time.time())
    ttl_seconds = expiry_days * 86400

    allowed_ip = (
        user.allowed_cidr_list[0] if (user.allowed_cidr_list and len(user.allowed_cidr_list) > 0) else "127.0.0.1"
    )

    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    exp_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now + ttl_seconds))
    active_sess_key = f"rg:{user.tenant_id}:active_sessions"
    user_sess_key = f"rg:{user.tenant_id}:user_sessions:{user.id}"

    mapping = {
        "session_id": session_id,
        "user_id": str(user.id),
        "username": user.username,
        "full_name": user.full_name or user.username,
        "role": user.role.value,
        "tenant_id": str(user.tenant_id),
        "created_at": now_iso,
        "last_activity_at": now_iso,
        "idle_timeout_seconds": "0",
        "expires_at": exp_iso,
        "ip_address": allowed_ip,
        "ip": allowed_ip,
        "user_agent": "RoSGrid-MCP-Daemon/1.0",
        "is_service_account": "true",
        "issued_by_username": "CLI (Terminal)",
        "allowed_cidr_list": json.dumps(user.allowed_cidr_list),
    }
    current_active_ttl = await redis.ttl(active_sess_key) if hasattr(redis, "ttl") else -2
    pipe = redis.pipeline()
    pipe.hset(sess_key, mapping=mapping)  # type: ignore[arg-type]
    pipe.expire(sess_key, ttl_seconds)
    pipe.set(f"rg:sess_idx:{session_id}", str(user.tenant_id), ex=ttl_seconds)
    pipe.zadd(active_sess_key, {session_id: float(now)})
    if not isinstance(current_active_ttl, int) or current_active_ttl < ttl_seconds:
        pipe.expire(active_sess_key, ttl_seconds)
    pipe.sadd(user_sess_key, session_id)
    pipe.expire(user_sess_key, ttl_seconds)
    await pipe.execute()

    # 5. Emitir JWT de larga duración
    payload = {
        "sub": str(user.id),
        "tid": str(user.tenant_id),
        "tslug": tenant.slug,
        "sid": session_id,
        "rol": user.role.value,
        "scope": "mcp_only",
        "typ": "mcp",
        "preferred_username": user.username,
        "all_r": user.has_all_routers_access,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    token = jwt.encode(payload, settings.ROSGRID_JWT_SECRET_KEY, algorithm="HS256")
    return token, tenant.slug, user.role.value, session_id, user.username


async def generate_mcp_token(
    session: AsyncSession,
    username: str,
    tenant_slug: str | None,
    expiry_days: int,
    allowed_cidrs: str | None = None,
) -> tuple[str, str, str, str]:
    token, tslug, role, session_id, _real_username = await _generate_mcp_token_details(
        session=session,
        username=username,
        tenant_slug=tenant_slug,
        expiry_days=expiry_days,
        allowed_cidrs=allowed_cidrs,
    )
    return token, tslug, role, session_id


async def main() -> None:
    args = parse_args()
    if args.expiry_days < 1 or args.expiry_days > 365:
        print("[ERROR] --expiry-days debe estar entre 1 y 365.", file=sys.stderr)
        sys.exit(1)
    engine = create_async_engine(settings.ROSGRID_DATABASE_URL, echo=False)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    try:
        async with session_factory() as session:
            await set_tenant_context(session, None, is_superadmin=True)
            token, tslug, role, sid, real_username = await _generate_mcp_token_details(
                session=session,
                username=args.username,
                tenant_slug=args.tenant_slug,
                expiry_days=args.expiry_days,
                allowed_cidrs=args.allowed_cidrs,
            )

            if args.raw_token:
                print(token)
                return

            web_port = os.getenv("ROSGRID_WEB_PORT", os.getenv("ROSGRID_HTTP_PORT", "8085"))
            print("==============================================================================")
            print("      🤖 Token de Servicio MCP Generado Exitosamente para Agente IA          ")
            print("==============================================================================")
            print(f"  • Usuario (SERVICE_ACCOUNT): {real_username}")
            print(f"  • Organización (Tenant):     {tslug}")
            print(f"  • Rol Validado:              {role}")
            print(f"  • ID de Sesión en KeyDB:     {sid}")
            print(f"  • Vigencia:                  {args.expiry_days} días")
            print("------------------------------------------------------------------------------")
            print("Cabecera HTTP requerida para invocar POST /api/v1/mcp:")
            print(f"Authorization: Bearer {token}")
            print("------------------------------------------------------------------------------")
            print("Ejemplo de configuración en Claude Desktop (claude_desktop_config.json):")
            print('  "rosgrid-noc": {')
            print('    "command": "npx",')
            print('    "args": [')
            print('      "-y",')
            print('      "mcp-remote",')
            print(f'      "http://localhost:{web_port}/api/v1/mcp",')
            print('      "--header",')
            print(f'      "Authorization: Bearer {token}"')
            print("    ]")
            print("  }")
            print("==============================================================================")
    finally:
        await close_redis_client()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
