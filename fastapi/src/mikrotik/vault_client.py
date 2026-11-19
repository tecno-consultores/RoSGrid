# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Constructor desacoplado de clientes MikrotikRestClient desde la bóveda AES-GCM del router."""

import uuid
from typing import Any

from src.core.crypto import decrypt_aes_gcm
from src.mikrotik.client import MikrotikRestClient


class MissingRouterVaultError(ValueError):
    """Lanzada cuando un router no posee registro de credenciales en bóveda."""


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

    host = str(router_obj.api_base_url).replace("https://", "").replace("http://", "").split("/")[0].split(":")[0]
    return MikrotikRestClient(
        host=host,
        port=router_obj.api_port,
        username=vault.api_username,
        password=cur_pass,
        previous_password=prev_pass,
        ssl_pinned_fingerprint=router_obj.ssl_sha256_fingerprint,
        timeout=4.0,
    )
