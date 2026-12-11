# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Utilidades comunes para endpoints WebFig: resolución de router, RBAC, caché Redis y Safe Mode."""

import base64
import hashlib
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from fastapi import HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.core.audit import sanitize_sensitive_data
from src.core.crypto import decrypt_aes_gcm, encrypt_aes_gcm
from src.core.dispatch_security import (
    DEFERRED_OP_KEY,
    DISPATCH_SIG_KEY,
    ENCRYPTED_META_KEY,
    TRUSTED_DEFERRED_OPS,
    assert_no_reserved_internal_keys,
    sign_internal_dispatch,
    strip_reserved_internal_keys,
)
from src.mikrotik.client import MikrotikClientError, MikrotikRestClient
from src.mikrotik.safemode import build_rollback_command, execute_with_safemode
from src.mikrotik.ssl_tofu import MikrotikSSLError
from src.mikrotik.vault_client import MissingRouterVaultError, create_client_from_vault
from src.models.core import SystemRoleEnum, UserRouterPermission
from src.models.inventory import Router, SSLTrustStatusEnum
from src.models.operations import (
    ApprovalRequest,
    ApprovalStatusEnum,
    CriticalActionTypeEnum,
)

logger = logging.getLogger(__name__)

_GLOBAL_ACCESS_ROLES = {
    SystemRoleEnum.SUPERADMIN_GLOBAL.value,
    SystemRoleEnum.TENANT_ADMIN.value,
    SystemRoleEnum.SUPERVISOR.value,
    SystemRoleEnum.INVENTORY_MANAGER.value,
    SystemRoleEnum.NOC_MONITOR.value,
    SystemRoleEnum.AUDITOR.value,
}

_READ_ONLY_ROLES = {
    SystemRoleEnum.AUDITOR.value,
    SystemRoleEnum.NOC_MONITOR.value,
    SystemRoleEnum.SERVICE_ACCOUNT.value,
}


def assert_router_write_role(claims: dict[str, Any]) -> None:
    """Rechaza con 403 cualquier intento de mutación sobre un router desde un rol de solo lectura."""
    role = str(claims.get("rol") or "")
    if role in _READ_ONLY_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="El rol actual es de solo lectura y no tiene autorización para modificar el router",
        )


_PERM_FLAG_DEFAULTS: dict[str, bool] = {
    "can_read": True,
    "can_execute_diagnostics": True,
    "can_export_l2_rsc": True,
}


async def _check_router_permission(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    router_id: uuid.UUID,
    claims: dict[str, Any],
    require_write: bool = False,
    required_perm_flag: str | None = None,
) -> None:
    if require_write:
        assert_router_write_role(claims)
    role = claims.get("rol")
    has_all = claims.get("all_r", False)
    if role in _GLOBAL_ACCESS_ROLES or has_all:
        return

    stmt = select(UserRouterPermission).where(
        UserRouterPermission.tenant_id == tenant_id,
        UserRouterPermission.user_id == user_id,
        UserRouterPermission.router_id == router_id,
        UserRouterPermission.can_read.is_(True),
    )
    effective_flag = required_perm_flag or ("can_write_layer1" if require_write else None)
    if effective_flag:
        if not hasattr(UserRouterPermission, effective_flag):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Permiso granular de router no válido",
            )
        stmt = stmt.where(getattr(UserRouterPermission, effective_flag).is_(True))
    perm = (await db.execute(stmt)).scalar_one_or_none()
    if not perm:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permiso asignado para acceder a este router",
        )
    raw_read = getattr(perm, "can_read", None)
    if not (True if raw_read is None else bool(raw_read)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permiso asignado para acceder a este router",
        )
    if effective_flag:
        raw_flag = getattr(perm, effective_flag, None)
        flag_allowed = _PERM_FLAG_DEFAULTS.get(effective_flag, False) if raw_flag is None else bool(raw_flag)
        if not flag_allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"No tienes el permiso granular '{effective_flag}' asignado para este router",
            )


def _create_client_from_vault(r: Router, tenant_id: uuid.UUID) -> MikrotikRestClient:
    try:
        client = create_client_from_vault(r, tenant_id)
        client.tenant_id = tenant_id
        client.router_id = r.id
        return client
    except MissingRouterVaultError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


async def get_router_and_client(
    router_id: uuid.UUID,
    claims: dict[str, Any],
    db: AsyncSession,
    require_write: bool = False,
    required_perm_flag: str | None = None,
) -> tuple[Router, MikrotikRestClient]:
    """Valida permisos del usuario y devuelve el router junto con su cliente REST configurado."""
    tenant_id = uuid.UUID(claims["tid"])
    user_id = uuid.UUID(claims["sub"])

    await _check_router_permission(
        db,
        tenant_id,
        user_id,
        router_id,
        claims,
        require_write=require_write,
        required_perm_flag=required_perm_flag,
    )

    query = (
        select(Router).options(selectinload(Router.vault)).where(Router.id == router_id, Router.tenant_id == tenant_id)
    )
    r = (await db.execute(query)).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Router no encontrado")

    client = _create_client_from_vault(r, tenant_id)
    client.tenant_id = tenant_id
    client.router_id = r.id
    cast(Any, client).user_id = user_id

    if r.ssl_trust_status == SSLTrustStatusEnum.PENDING_TOFU or not r.ssl_sha256_fingerprint:
        try:
            fp = await client.ensure_ssl_verified()
            if fp:
                r.ssl_sha256_fingerprint = fp
                r.ssl_trust_status = SSLTrustStatusEnum.TRUSTED_PINNED
                r.ssl_pinned_at = datetime.now(UTC)
                client.ssl_pinned_fingerprint = fp
                r.is_reachable = True
                r.last_seen_at = datetime.now(UTC)
                if not r.ros_version or not r.ros_identity:
                    from src.mikrotik.discovery import discover_hardware

                    await discover_hardware(client, r)
                    r.last_discovery_sync_at = datetime.now(UTC)
                await db.commit()
                logger.info("Auto-pinning TOFU exitoso en WebFig para router %s: %s", r.display_name, fp)
        except Exception as exc:
            logger.warning("Fallo al auto-fijar TOFU en WebFig para %s: %s", r.display_name, exc)

    return r, client


async def cached_mikrotik_get(
    redis: Any,
    tenant_id: uuid.UUID,
    router_id: uuid.UUID,
    endpoint: str,
    client: MikrotikRestClient,
    refresh: bool = False,
    ttl_seconds: int = 5,
) -> Any:
    """Ejecuta una petición GET con caché corto en Redis de 5s para evitar sobrecarga del router."""
    ep_hash = hashlib.sha256(endpoint.encode("utf-8")).hexdigest()[:16]
    cache_key = f"rg:{tenant_id}:rcache:{router_id}:{ep_hash}"

    if not refresh:
        raw_cached = await redis.get(cache_key)
        if raw_cached:
            try:
                return json.loads(raw_cached)
            except Exception as exc:
                logger.debug("Error al deserializar caché: %s", exc)

    try:
        data = await client.get(endpoint)
    except HTTPException:
        raise
    except (ConnectionError, TimeoutError, OSError, MikrotikClientError, MikrotikSSLError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"No se pudo conectar al router MikroTik en {endpoint}: {exc}",
        ) from exc
    if data is not None:
        try:
            await redis.set(cache_key, json.dumps(data), ex=ttl_seconds)
        except Exception as exc:
            logger.debug("Fallo al escribir en caché Redis: %s", exc)
    return data


async def invalidate_webfig_cache(
    redis: Any,
    tenant_id: uuid.UUID,
    router_id: uuid.UUID,
    endpoint: str,
) -> None:
    """Invalida las entradas de caché corto de un endpoint WebFig tras una mutación."""
    if not redis:
        return
    clean_ep = endpoint.strip("/").split("?", 1)[0]
    candidates = [f"/{clean_ep}", clean_ep]
    if clean_ep == "interface":
        for q_type in ("ether", "vlan", "bridge", "wg", "wlan"):
            candidates.extend((f"/interface?type={q_type}", f"interface?type={q_type}"))
    for candidate in candidates:
        ep_hash = hashlib.sha256(candidate.encode("utf-8")).hexdigest()[:16]
        cache_key = f"rg:{tenant_id}:rcache:{router_id}:{ep_hash}"
        try:
            await redis.delete(cache_key)
        except Exception as exc:
            logger.debug("Fallo al invalidar caché Redis %s: %s", cache_key, exc)


_MAKER_CHECKER_INTERCEPT_ROLES = {
    SystemRoleEnum.SUPPORT_L2.value,
    SystemRoleEnum.SUPPORT_L1.value,
}


async def _resolve_tenant_governance_flag(tenant_id: uuid.UUID, flag_name: str) -> bool:
    """Resuelve un flag booleano de gobernanza en Tenant vía KeyDB L2 o PostgreSQL (fail-safe True si no existe)."""
    from src.api.deps import _read_cached_feature, _store_cached_feature

    cache_key = f"rg:{tenant_id}:features"
    cached = await _read_cached_feature(cache_key, flag_name)
    if cached is not None:
        return cached
    try:
        from sqlalchemy import select

        from src.db.session import async_session_maker, set_tenant_context
        from src.models.core import Tenant

        column = getattr(Tenant, flag_name)
        async with async_session_maker() as session:
            await set_tenant_context(session, tenant_id, is_superadmin=False)
            row = (await session.execute(select(column).where(Tenant.id == tenant_id))).fetchone()
        if row is not None and isinstance(row[0], bool):
            await _store_cached_feature(cache_key, flag_name, row[0])
            return row[0]
    except Exception as exc:
        logger.debug("Fallback auto_safemode_enforced=True para tenant %s: %s", tenant_id, exc)
    return True


async def _is_maker_checker_enforced(tenant_id: uuid.UUID) -> bool:
    """Resuelve Tenant.enforce_maker_checker vía KeyDB L2 o PostgreSQL (fail-safe True si no existe)."""
    return await _resolve_tenant_governance_flag(tenant_id, "enforce_maker_checker")


async def is_auto_safemode_enforced(tenant_id: uuid.UUID) -> bool:
    """Resuelve Tenant.auto_safemode_enforced vía KeyDB L2 o PostgreSQL (fail-safe True si no existe)."""
    return await _resolve_tenant_governance_flag(tenant_id, "auto_safemode_enforced")


def _infer_maker_checker_action_key(
    ros_rest_path: str,
    action_type: CriticalActionTypeEnum,
    explicit_action_key: str | None = None,
) -> str:
    if explicit_action_key:
        return explicit_action_key
    norm_path = f"/{ros_rest_path.strip('/')}".lower()
    if norm_path.startswith(("/system/reboot", "/system/shutdown", "/system/reset-configuration")) or (
        action_type == CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN
    ):
        return "REBOOT_SHUTDOWN"
    if norm_path.startswith(("/system/script", "/system/scheduler", "/system/backup/load", "/import")) or (
        action_type == CriticalActionTypeEnum.BACKUP_RESTORE_OR_CUSTOM_SCRIPT
    ):
        return "RESTORE_BACKUP_CUSTOM_SCRIPT"
    if norm_path.startswith(
        ("/ip/firewall", "/ipv6/firewall", "/routing", "/ip/service", "/ip/address", "/ipv6/address")
    ):
        return "CRITICAL_NETWORK_ACTIONS"
    if norm_path.startswith(("/interface/wifi", "/caps-man")):
        return "WIFI_CAPSMAN_PROVISIONING"
    return "CONFIG_STANDARD_L1"


_APPROVAL_ENCRYPTED_META_KEY = ENCRYPTED_META_KEY
_APPROVAL_SCRUB_SKIP_KEYS = frozenset({_APPROVAL_ENCRYPTED_META_KEY, DEFERRED_OP_KEY, DISPATCH_SIG_KEY})
_APPROVAL_SENSITIVE_KEY_TOKENS = (
    "password",
    "secret",
    "preshared",
    "private",
    "passphrase",
    "auth_key",
    "auth-key",
    "wpa_key",
    "wpa-key",
    "encryption_key",
    "master_key",
    "token",
)


def _is_sensitive_approval_key(key: str) -> bool:
    if key == _APPROVAL_ENCRYPTED_META_KEY:
        return False
    lower_k = key.lower()
    return any(tok in lower_k for tok in _APPROVAL_SENSITIVE_KEY_TOKENS)


def _encrypt_approval_list(items: list[Any], aad: bytes) -> list[Any]:
    result: list[Any] = []
    for item in items:
        if isinstance(item, dict):
            result.append(encrypt_approval_payload_secrets(item, aad))
        elif isinstance(item, list):
            result.append(_encrypt_approval_list(item, aad))
        else:
            result.append(item)
    return result


def encrypt_approval_payload_secrets(payload: dict[str, Any], aad: bytes) -> dict[str, Any]:
    """Cifra claves sensibles con AES-256-GCM en __encrypted_fields__ y redacta la clave visible."""
    out: dict[str, Any] = {}
    encrypted_fields: dict[str, dict[str, str]] = {}
    for k, v in payload.items():
        key_str = str(k)
        if key_str in (_APPROVAL_ENCRYPTED_META_KEY, DISPATCH_SIG_KEY):
            continue
        if _is_sensitive_approval_key(key_str) and isinstance(v, str) and v and v != "[REDACTED]":
            ct, iv, tag = encrypt_aes_gcm(v.encode("utf-8"), aad)
            out[key_str] = "[REDACTED]"
            encrypted_fields[key_str] = {
                "ct": base64.b64encode(ct).decode("ascii"),
                "iv": base64.b64encode(iv).decode("ascii"),
                "tag": base64.b64encode(tag).decode("ascii"),
            }
        elif isinstance(v, dict):
            out[key_str] = encrypt_approval_payload_secrets(v, aad)
        elif isinstance(v, list):
            out[key_str] = _encrypt_approval_list(v, aad)
        elif _is_sensitive_approval_key(key_str) and v is not None:
            out[key_str] = "[REDACTED]"
        else:
            out[key_str] = v
    if encrypted_fields:
        out[_APPROVAL_ENCRYPTED_META_KEY] = encrypted_fields
    return out


def _decrypt_approval_list(items: list[Any], aad: bytes) -> list[Any]:
    result: list[Any] = []
    for item in items:
        if isinstance(item, dict):
            result.append(decrypt_approval_payload_secrets(item, aad))
        elif isinstance(item, list):
            result.append(_decrypt_approval_list(item, aad))
        else:
            result.append(item)
    return result


def decrypt_approval_payload_secrets(payload: dict[str, Any], aad: bytes) -> dict[str, Any]:
    """Descifra en memoria __encrypted_fields__ para ejecutar la mutación diferida aprobada."""
    enc_map = payload.get(_APPROVAL_ENCRYPTED_META_KEY)
    enc_dict = enc_map if isinstance(enc_map, dict) else {}
    out: dict[str, Any] = {}
    for k, v in payload.items():
        key_str = str(k)
        if key_str in (_APPROVAL_ENCRYPTED_META_KEY, DISPATCH_SIG_KEY):
            continue
        if isinstance(v, dict):
            out[key_str] = decrypt_approval_payload_secrets(v, aad)
        elif isinstance(v, list):
            out[key_str] = _decrypt_approval_list(v, aad)
        else:
            out[key_str] = v
    for field_name, blob in enc_dict.items():
        if isinstance(blob, dict) and all(isinstance(blob.get(part), str) for part in ("ct", "iv", "tag")):
            ct = base64.b64decode(blob["ct"])
            iv = base64.b64decode(blob["iv"])
            tag = base64.b64decode(blob["tag"])
            out[str(field_name)] = decrypt_aes_gcm(ct, iv, tag, aad).decode("utf-8")
    return out


def _scrub_approval_list(items: list[Any]) -> list[Any]:
    result: list[Any] = []
    for item in items:
        if isinstance(item, dict):
            result.append(scrub_approval_payload(item))
        elif isinstance(item, list):
            result.append(_scrub_approval_list(item))
        else:
            result.append(item)
    return result


def scrub_approval_payload(payload: Any) -> dict[str, Any]:
    """Elimina metadatos internos y enmascara claves sensibles para respuestas HTTP y auditoría WORM."""
    if not isinstance(payload, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in payload.items():
        key_str = str(k)
        if key_str in _APPROVAL_SCRUB_SKIP_KEYS:
            continue
        if _is_sensitive_approval_key(key_str):
            out[key_str] = "[REDACTED]"
        elif isinstance(v, dict):
            out[key_str] = scrub_approval_payload(v)
        elif isinstance(v, list):
            out[key_str] = _scrub_approval_list(v)
        else:
            out[key_str] = v
    return out


def _prepare_trusted_approval_payload(
    *,
    tenant_id: uuid.UUID,
    router_id: uuid.UUID,
    ros_rest_method: str,
    clean_path: str,
    effective_action_type: CriticalActionTypeEnum,
    request_payload: dict[str, Any],
    trusted_deferred_op: str | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Valida, cifra secretos y firma metadatos internos únicamente para llamadores de confianza."""
    aad = f"{tenant_id}:{router_id}".encode("utf-8")
    if trusted_deferred_op is not None:
        if trusted_deferred_op not in TRUSTED_DEFERRED_OPS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Operación diferida interna no reconocida: '{trusted_deferred_op}'",
            )
        clean_req = strip_reserved_internal_keys(request_payload)
        stored_payload = encrypt_approval_payload_secrets(clean_req, aad)
        stored_payload[DEFERRED_OP_KEY] = trusted_deferred_op
        stored_payload[DISPATCH_SIG_KEY] = sign_internal_dispatch(
            tenant_id=tenant_id,
            router_id=router_id,
            ros_rest_method=ros_rest_method.upper(),
            ros_rest_path=clean_path,
            action_type=effective_action_type,
            dispatch_kind="deferred_op",
            dispatch_op=trusted_deferred_op,
            payload=stored_payload,
        )
        expected_plain = {**clean_req, DEFERRED_OP_KEY: trusted_deferred_op}
        return stored_payload, expected_plain
    assert_no_reserved_internal_keys(request_payload, field_name="request_payload")
    stored_payload = encrypt_approval_payload_secrets(request_payload, aad)
    return stored_payload, request_payload


async def intercept_maker_checker_if_needed(
    db: AsyncSession,
    claims: dict[str, Any],
    router_id: uuid.UUID,
    summary: str,
    ros_rest_method: str,
    ros_rest_path: str,
    request_payload: dict[str, Any],
    action_type: CriticalActionTypeEnum = CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
    previous_state_snapshot: dict[str, Any] | None = None,
    requester_justification: str | None = None,
    intercept_roles: set[str] | None = None,
    action_key: str | None = None,
    *,
    trusted_deferred_op: str | None = None,
) -> JSONResponse | None:
    """Intercepta mutaciones según POLICY_MATRIX, overrides dinámicos, Tenant.enforce_maker_checker y firma crítica."""
    from src.api.deps import _load_role_and_user_overrides
    from src.rbac.checker import classify_critical_mikrotik_operation, evaluate_role_permission
    from src.rbac.policy_matrix import MAKER_CHECKER

    if trusted_deferred_op is None:
        assert_no_reserved_internal_keys(request_payload, field_name="request_payload")

    role = str(claims.get("rol", ""))
    try:
        role_enum = SystemRoleEnum(role)
    except ValueError:
        return None
    if role_enum == SystemRoleEnum.SUPERADMIN_GLOBAL:
        return None

    tenant_id = uuid.UUID(str(claims["tid"]))
    user_id = uuid.UUID(str(claims["sub"]))

    if not await _is_maker_checker_enforced(tenant_id):
        return None

    clean_path = f"/{ros_rest_path.strip('/')}"
    overrides = await _load_role_and_user_overrides(str(tenant_id), str(user_id), role_enum.value, fail_closed=True)
    effective_action_key = _infer_maker_checker_action_key(ros_rest_path, action_type, action_key)
    decision = evaluate_role_permission(role_enum, effective_action_key, overrides=overrides or None)

    critical_cls = classify_critical_mikrotik_operation(ros_rest_method, f"/rest{clean_path}", request_payload)
    effective_action_type = action_type
    if critical_cls is not None:
        effective_action_type = critical_cls
        if effective_action_key in {
            "L1_OPERATIONS",
            "CONFIG_STANDARD_L1",
            "WEBFIG_L2_UNIVERSAL",
            "WEBFIG_L2_BULK_OPS",
            "WEBFIG_L2_RPC_COMMANDS",
        }:
            if critical_cls == CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN:
                crit_key = "REBOOT_SHUTDOWN"
            elif critical_cls == CriticalActionTypeEnum.BACKUP_RESTORE_OR_CUSTOM_SCRIPT:
                crit_key = "RESTORE_BACKUP_CUSTOM_SCRIPT"
            else:
                crit_key = "CRITICAL_NETWORK_ACTIONS"
            if evaluate_role_permission(role_enum, crit_key, overrides=overrides or None) == MAKER_CHECKER:
                decision = MAKER_CHECKER

    if intercept_roles is not None and role in intercept_roles:
        decision = MAKER_CHECKER

    if decision != MAKER_CHECKER:
        return None

    now_utc = datetime.now(UTC)
    aad = f"{tenant_id}:{router_id}".encode("utf-8")
    stored_payload, expected_plain = _prepare_trusted_approval_payload(
        tenant_id=tenant_id,
        router_id=router_id,
        ros_rest_method=ros_rest_method,
        clean_path=clean_path,
        effective_action_type=effective_action_type,
        request_payload=request_payload,
        trusted_deferred_op=trusted_deferred_op,
    )
    safe_snapshot = sanitize_sensitive_data(previous_state_snapshot) if previous_state_snapshot is not None else None

    try:
        perm_stmt = select(UserRouterPermission).where(
            UserRouterPermission.tenant_id == tenant_id,
            UserRouterPermission.user_id == user_id,
            UserRouterPermission.router_id == router_id,
        )
        perm_res = await db.execute(perm_stmt)
        perm = (
            perm_res.scalar_one_or_none() if perm_res is not None and hasattr(perm_res, "scalar_one_or_none") else None
        )
        if isinstance(perm, UserRouterPermission) and perm.bypass_maker_checker is True:
            return None

        dup_stmt = select(ApprovalRequest).where(
            ApprovalRequest.tenant_id == tenant_id,
            ApprovalRequest.router_id == router_id,
            ApprovalRequest.status == ApprovalStatusEnum.PENDING,
            ApprovalRequest.ros_rest_method == ros_rest_method.upper(),
            ApprovalRequest.ros_rest_path == clean_path,
        )
        dup_res = await db.execute(dup_stmt)
        scalars_obj = dup_res.scalars() if dup_res is not None and hasattr(dup_res, "scalars") else None
        candidates = scalars_obj.all() if scalars_obj is not None and hasattr(scalars_obj, "all") else []
        if isinstance(candidates, list):
            for existing in candidates:
                if not isinstance(existing, ApprovalRequest) or existing.expires_at <= now_utc:
                    continue
                existing_payload = existing.request_payload if isinstance(existing.request_payload, dict) else {}
                existing_without_sig = {k: v for k, v in existing_payload.items() if k != DISPATCH_SIG_KEY}
                try:
                    decrypted_existing = decrypt_approval_payload_secrets(existing_payload, aad)
                except ValueError:
                    decrypted_existing = existing_without_sig
                if existing_without_sig == expected_plain or decrypted_existing == expected_plain:
                    return JSONResponse(
                        status_code=status.HTTP_202_ACCEPTED,
                        content={
                            "status": "INTERCEPTED_FOR_APPROVAL",
                            "approval_request_id": str(existing.id),
                            "deduplicated": True,
                            "detail": "Esta solicitud ya se encuentra en espera de aprobación humana en la bandeja Maker-Checker.",
                        },
                    )
    except Exception as exc:
        logger.debug("Omitiendo verificación previa de Maker-Checker: %s", exc)

    approval_id = uuid.uuid4()
    justification = (
        requester_justification
        or str(request_payload.get("comment") or "")
        or f"Cambio solicitado desde consola WebFig por operador ({role})"
    )

    approval = ApprovalRequest(
        id=approval_id,
        tenant_id=tenant_id,
        router_id=router_id,
        action_type=effective_action_type,
        status=ApprovalStatusEnum.PENDING,
        summary=summary[:255],
        requester_justification=justification,
        ros_rest_method=ros_rest_method.upper(),
        ros_rest_path=clean_path,
        request_payload=stored_payload,
        previous_state_snapshot=safe_snapshot,
        requested_by=user_id,
        expires_at=now_utc + timedelta(hours=24),
        created_at=now_utc,
    )
    db.add(approval)
    await db.commit()

    await publish_maker_checker_event(
        tenant_id=tenant_id,
        event_name="MAKER_CHECKER_REQUESTED",
        approval_id=approval.id,
        summary=approval.summary,
        router_id=router_id,
    )

    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content={
            "status": "INTERCEPTED_FOR_APPROVAL",
            "approval_request_id": str(approval.id),
            "detail": "Operación enviada a Maker-Checker. En espera de aprobación humana por Nivel 3, Supervisor o Administrador.",
        },
    )


async def publish_maker_checker_event(
    tenant_id: uuid.UUID,
    event_name: str,
    approval_id: uuid.UUID,
    summary: str,
    router_id: uuid.UUID | None = None,
    resolution_status: str | None = None,
) -> None:
    """Publica notificación en tiempo real en KeyDB Pub/Sub para actualizar bandejas Maker-Checker."""
    try:
        from src.redis_layer.client import get_redis_client

        redis = get_redis_client()
        if not redis:
            return
        payload = {
            "id": str(uuid.uuid4()),
            "event_name": event_name,
            "approval_request_id": str(approval_id),
            "router_id": str(router_id) if router_id else None,
            "severity": "WARNING" if event_name == "MAKER_CHECKER_REQUESTED" else "INFO",
            "message": summary,
            "status": resolution_status or "PENDING",
            "timestamp_iso": datetime.now(UTC).isoformat(),
        }
        await redis.publish(f"rg:pubsub:events:{tenant_id}", json.dumps(payload))
    except Exception as exc:
        logger.debug("No se pudo publicar evento Maker-Checker en Pub/Sub: %s", exc)


async def _store_active_safemode_job(
    host: str,
    router_id: uuid.UUID | None,
    job_data: dict[str, Any],
    tenant_id: uuid.UUID | str | None = None,
) -> None:
    try:
        from src.redis_layer.client import get_redis_client

        redis = get_redis_client()
        if not redis:
            return
        tid_prefix = str(tenant_id) if tenant_id is not None else "default"
        raw_json = json.dumps(job_data)
        await redis.set(f"rg:{tid_prefix}:safemode:host:{host}", raw_json, ex=90)
        if router_id is not None:
            await redis.set(f"rg:{tid_prefix}:safemode:router:{router_id}", raw_json, ex=90)
    except Exception as exc:
        logger.debug("No se pudo persistir metadatos de Safe Mode en KeyDB: %s", exc)


def _parse_optional_uuid(raw_val: Any) -> uuid.UUID | None:
    if isinstance(raw_val, uuid.UUID):
        return raw_val
    if isinstance(raw_val, str):
        try:
            return uuid.UUID(raw_val)
        except ValueError:
            return None
    return None


def _resolve_safemode_ids(
    client: MikrotikRestClient,
    router_id: uuid.UUID | None,
    tenant_id: uuid.UUID | str | None,
    owner_user_id: uuid.UUID | str | None,
) -> tuple[str, uuid.UUID | None, str | None]:
    raw_tid = tenant_id if tenant_id is not None else getattr(client, "tenant_id", None)
    effective_tid = str(raw_tid) if isinstance(raw_tid, (uuid.UUID, str)) and str(raw_tid) else "default"
    raw_rid = router_id if router_id is not None else getattr(client, "router_id", None)
    effective_rid = _parse_optional_uuid(raw_rid)
    raw_uid = owner_user_id if owner_user_id is not None else getattr(client, "user_id", None)
    effective_owner = str(raw_uid) if isinstance(raw_uid, (uuid.UUID, str)) and str(raw_uid) else None
    return effective_tid, effective_rid, effective_owner


async def _acquire_safemode_router_lock(
    redis: Any,
    effective_tid: str,
    effective_rid: uuid.UUID | None,
    effective_owner: str | None,
) -> bool:
    if not redis or effective_rid is None:
        return False
    lock_key = f"rg:{effective_tid}:safemode_lock:{effective_rid}"
    lock_owner = effective_owner or "system"
    acquired = await redis.set(lock_key, lock_owner, ex=75, nx=True)
    if acquired:
        return True
    cur_raw = await redis.get(lock_key)
    cur_owner = cur_raw.decode() if isinstance(cur_raw, bytes) else str(cur_raw or "")
    if effective_owner is not None and cur_owner == effective_owner:
        await redis.set(lock_key, lock_owner, ex=75)
        return False
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="Otro operador tiene una sesión Safe Mode pendiente de confirmación en este router.",
    )


async def _release_safemode_router_lock(
    redis: Any,
    effective_tid: str,
    effective_rid: uuid.UUID | None,
) -> None:
    if not redis or effective_rid is None:
        return
    try:
        await redis.delete(f"rg:{effective_tid}:safemode_lock:{effective_rid}")
    except Exception as exc:
        logger.debug("No se pudo liberar safemode_lock en KeyDB para %s/%s: %s", effective_tid, effective_rid, exc)


async def _cleanup_prior_safemode_scheduler(
    redis: Any,
    client: MikrotikRestClient,
    effective_tid: str,
) -> None:
    from src.mikrotik.safemode import remove_deadmans_switch

    try:
        prev_raw = await redis.get(f"rg:{effective_tid}:safemode:host:{client.host}") if redis else None
        if prev_raw:
            prev_job = json.loads(prev_raw)
            prev_name = prev_job.get("job_name")
            if prev_name:
                await remove_deadmans_switch(client, prev_name)
    except Exception as exc:
        logger.debug("Omitiendo limpieza de Safe Mode previo: %s", exc)


async def _patch_named_ros_resource(
    client: MikrotikRestClient,
    endpoint: str,
    job_name: str,
    patch_body: dict[str, Any],
) -> None:
    try:
        items = await client.get(endpoint, params={"name": job_name})
        if not isinstance(items, list):
            return
        for item in items:
            if isinstance(item, dict) and item.get("name") == job_name:
                item_id = item.get(".id") or item.get("id")
                if item_id:
                    await client.patch(f"{endpoint}/{item_id}", json_data=patch_body)
    except Exception as exc:
        logger.debug("No se pudo actualizar %s '%s' con .id definitivo: %s", endpoint, job_name, exc)


async def _patch_safemode_script_rollback(
    client: MikrotikRestClient,
    job_name: str,
    rollback_cmd: str,
) -> None:
    """Actualiza /system/script/{id} y on-event de /system/scheduler/{id} tras obtener .id de creación."""
    from src.mikrotik.safemode import build_scheduler_payload, build_script_payload

    script_payload = build_script_payload(job_name, rollback_cmd)
    await _patch_named_ros_resource(client, "/system/script", job_name, {"source": script_payload["source"]})
    sched_event = build_scheduler_payload(job_name, rollback_cmd)["on-event"]
    await _patch_named_ros_resource(client, "/system/scheduler", job_name, {"on-event": sched_event})


async def execute_safe_mutation(
    client: MikrotikRestClient,
    menu: str,
    action: str,
    coro_fn: Callable[[], Awaitable[Any]],
    item_id: str | None = None,
    before_state: dict[str, Any] | None = None,
    mutated_keys: list[str] | set[str] | None = None,
    router_id: uuid.UUID | None = None,
    summary: str | None = None,
    tenant_id: uuid.UUID | str | None = None,
    owner_user_id: uuid.UUID | str | None = None,
    allow_noop: bool = True,
    keep_alive_for_confirmation: bool = True,
) -> Any:
    """Envuelve una mutación sensible en el motor Dead Man's Switch de 2 fases (Safe Mode a 60s)."""
    from src.mikrotik.safemode import SafeModeRollbackTriggeredError, generate_safemode_job_name
    from src.redis_layer.client import get_redis_client

    effective_tid, effective_rid, effective_owner = _resolve_safemode_ids(client, router_id, tenant_id, owner_user_id)
    redis = get_redis_client()
    acquired_lock = await _acquire_safemode_router_lock(redis, effective_tid, effective_rid, effective_owner)
    await _cleanup_prior_safemode_scheduler(redis, client, effective_tid)

    job_name = generate_safemode_job_name()
    try:
        rollback_cmd = build_rollback_command(
            menu_path=menu,
            action=action,
            item_id=item_id,
            before_state=before_state,
            mutated_keys=mutated_keys,
            allow_noop=allow_noop,
        )
        result = await execute_with_safemode(
            client=client,
            rollback_cli=rollback_cmd,
            operation_fn=coro_fn,
            interval_seconds=60,
            job_name=job_name,
            keep_alive_for_confirmation=keep_alive_for_confirmation,
        )
    except SafeModeRollbackTriggeredError:
        raise
    except HTTPException:
        if acquired_lock:
            await _release_safemode_router_lock(redis, effective_tid, effective_rid)
        raise
    except (ConnectionError, TimeoutError, OSError, MikrotikClientError, MikrotikSSLError) as exc:
        if acquired_lock:
            await _release_safemode_router_lock(redis, effective_tid, effective_rid)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"No se pudo ejecutar mutación en el router MikroTik ({menu}): {exc}",
        ) from exc
    except Exception:
        if acquired_lock:
            await _release_safemode_router_lock(redis, effective_tid, effective_rid)
        raise

    if not keep_alive_for_confirmation:
        if acquired_lock:
            await _release_safemode_router_lock(redis, effective_tid, effective_rid)
        return result

    effective_item_id = item_id
    if action.lower() in {"create", "put", "add"} and isinstance(result, dict):
        effective_item_id = str(result.get(".id") or result.get("ret") or item_id or "") or None
        if effective_item_id:
            rollback_cmd = build_rollback_command(
                menu_path=menu,
                action="create",
                item_id=effective_item_id,
                before_state=before_state,
                allow_noop=allow_noop,
            )
            await _patch_safemode_script_rollback(client, job_name, rollback_cmd)

    now_utc = datetime.now(UTC)
    job_metadata = {
        "job_name": job_name,
        "menu": menu.strip("/"),
        "action": action.lower(),
        "item_id": effective_item_id,
        "owner_user_id": effective_owner,
        "before_state": before_state or {},
        "mutated_keys": list(mutated_keys) if mutated_keys else [],
        "rollback_cli": rollback_cmd,
        "summary": summary
        or f"{action.upper()} /{menu.strip('/')}" + (f" ({effective_item_id})" if effective_item_id else ""),
        "created_at": now_utc.isoformat(),
        "expires_at": (now_utc + timedelta(seconds=60)).isoformat(),
    }
    await _store_active_safemode_job(client.host, effective_rid, job_metadata, tenant_id=effective_tid)

    if isinstance(result, dict):
        return {
            **result,
            "_safemode": {
                "job_name": job_name,
                "expires_in": 60,
                "rollback_cli": rollback_cmd,
                "summary": job_metadata["summary"],
            },
        }
    return result


async def _audit_webfig_mutation(
    db: AsyncSession,
    claims: dict[str, Any],
    *,
    event_action: str,
    router_id: uuid.UUID | None = None,
    router_display_name: str | None = None,
    ros_rest_method: str | None = None,
    ros_rest_endpoint: str | None = None,
    before_state: dict[str, Any] | None = None,
    after_state: dict[str, Any] | None = None,
    event_category: str = "WEBFIG_MUTATION",
    status_code: int = 200,
    request: Any = None,
    error_message: str | None = None,
) -> None:
    """Registra auditoría WORM encadenada y ejecuta commit para mutaciones WebFig/operativas."""
    from src.core.audit import audit_actor_from_claims, write_audit_log

    actor = audit_actor_from_claims(claims, request=request)
    safe_display_name = router_display_name if isinstance(router_display_name, str) else None
    await write_audit_log(
        session=db,
        tenant_id=actor["tenant_id"],
        actor_user_id=actor["actor_user_id"],
        actor_username=actor["actor_username"],
        actor_role=actor["actor_role"],
        actor_ip=actor["actor_ip"],
        actor_user_agent=actor["actor_user_agent"],
        event_category=event_category,
        event_action=event_action,
        router_id=router_id,
        router_display_name=safe_display_name,
        ros_rest_method=ros_rest_method,
        ros_rest_endpoint=ros_rest_endpoint,
        before_state=before_state,
        after_state=after_state,
        status_code=status_code,
        error_message=error_message,
    )
    await db.commit()
