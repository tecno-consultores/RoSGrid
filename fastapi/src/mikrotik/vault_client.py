# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Constructor desacoplado de clientes MikrotikRestClient desde la bóveda AES-GCM del router."""

import urllib.parse
import uuid
from typing import Any

from src.core.config import settings
from src.core.crypto import decrypt_aes_gcm
from src.mikrotik.client import MikrotikRestClient


class MissingRouterVaultError(ValueError):
    """Lanzada cuando un router no posee registro de credenciales en bóveda."""


def _extract_host_from_base_url(api_base_url: str) -> str:
    raw = str(api_base_url or "").strip()
    if not raw:
        return ""
    candidate = raw if "://" in raw else f"https://{raw}"
    parsed = urllib.parse.urlparse(candidate)
    if parsed.hostname:
        return parsed.hostname
    return raw.replace("https://", "").replace("http://", "").split("/")[0].strip("[]")


def _resolve_use_ssl(router_obj: Any) -> bool:
    """Determina si el cliente REST debe usar TLS y bloquea http:// en producción (REQ-004)."""
    is_prod = str(getattr(settings, "ROSGRID_ENV", "")).strip().lower() == "production"
    explicit = getattr(router_obj, "use_ssl", None)
    if isinstance(explicit, bool):
        if not explicit and is_prod:
            raise ValueError("El protocolo HTTP en texto claro hacia RouterOS está prohibido en producción (REQ-004).")
        return explicit
    raw_url = str(getattr(router_obj, "api_base_url", "") or "").strip().lower()
    if raw_url.startswith("http://"):
        if is_prod:
            raise ValueError("El protocolo HTTP en texto claro hacia RouterOS está prohibido en producción (REQ-004).")
        return False
    return True


def create_client_from_vault(router_obj: Any, tenant_id: uuid.UUID) -> MikrotikRestClient:
    """Construye un MikrotikRestClient descifrando credenciales de bóveda con AAD multi-tenant."""
    vault = getattr(router_obj, "vault", None)
    if not vault:
        raise MissingRouterVaultError("El router no tiene credenciales en bóveda")

    aad = f"{tenant_id}:{router_obj.id}".encode()
    cur_pass = decrypt_aes_gcm(
        vault.current_password_ciphertext,
        vault.current_password_iv,
        vault.current_password_tag,
        aad,
    ).decode("utf-8")

    prev_pass: str | None = None
    if vault.previous_password_ciphertext and vault.previous_password_iv and vault.previous_password_tag:
        prev_pass = decrypt_aes_gcm(
            vault.previous_password_ciphertext,
            vault.previous_password_iv,
            vault.previous_password_tag,
            aad,
        ).decode("utf-8")

    pending_pass: str | None = None
    p_ct = getattr(vault, "pending_password_ciphertext", None)
    p_iv = getattr(vault, "pending_password_iv", None)
    p_tag = getattr(vault, "pending_password_tag", None)
    if (
        isinstance(p_ct, (bytes, bytearray))
        and isinstance(p_iv, (bytes, bytearray))
        and isinstance(p_tag, (bytes, bytearray))
    ):
        pending_pass = decrypt_aes_gcm(bytes(p_ct), bytes(p_iv), bytes(p_tag), aad).decode("utf-8")

    host = _extract_host_from_base_url(str(router_obj.api_base_url))
    return MikrotikRestClient(
        host=host,
        port=router_obj.api_port,
        username=vault.api_username,
        password=cur_pass,
        previous_password=prev_pass,
        pending_password=pending_pass,
        ssl_pinned_fingerprint=router_obj.ssl_sha256_fingerprint,
        timeout=float(settings.ROSGRID_MIKROTIK_TIMEOUT_SECONDS),
        use_ssl=_resolve_use_ssl(router_obj),
    )
