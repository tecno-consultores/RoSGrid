# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Worker de Telemetría Anónima de Instancias Activas (Spec 55 / Hito 27.18).

Envía latidos anónimos periódicos (Zero-PII) hacia https://rosgrid.net/api/telemetry/heartbeat
de forma estrictamente fail-silent para censar el número de instalaciones activas en el mundo.
"""

import asyncio
import hashlib
import hmac
import logging
import time
import uuid
from typing import Any

import httpx
from sqlalchemy import func, select, text

from src.core.config import settings
from src.core.ssrf import is_safe_outbound_url_async
from src.db.session import async_session_maker, set_tenant_context
from src.models.inventory import Router, RouterAdminStateEnum
from src.redis_layer.client import get_redis_client

logger = logging.getLogger(__name__)

BEACON_STATE_KEY = "rg:system:telemetry_beacon_state"
BEACON_INSTANCE_UUID_KEY = "rg:system:beacon_instance_uuid"
_FALLBACK_EPHEMERAL_UUID = str(uuid.uuid4())
BEACON_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; RoSGrid-Beacon/1.0; +https://rosgrid.net)",
    "Accept": "application/json",
}


def compute_anonymous_instance_id(seed: str) -> str:
    """Genera un identificador anónimo irreversible SHA-256 de 64 caracteres hex (CC = 1)."""
    normalized_seed = (seed or "rosgrid-default-seed").strip()
    return hmac.new(b"rosgrid-anonymous-beacon-v1", normalized_seed.encode("utf-8"), hashlib.sha256).hexdigest()


def resolve_fleet_bucket(router_count: int) -> str:
    """Clasifica el tamaño de la flota en un rango anónimo sin revelar el número exacto (CC = 4)."""
    if router_count <= 0:
        return "0"
    if router_count <= 10:
        return "1-10"
    if router_count <= 50:
        return "11-50"
    return "51-250" if router_count <= 250 else "250+"


async def _count_active_routers_safe() -> int:
    """Cuenta routers activos globalmente (bypass RLS SuperAdmin) de forma fail-silent (CC = 2)."""
    try:
        async with async_session_maker() as session:
            await set_tenant_context(session, None, is_superadmin=True)
            stmt = select(func.count(Router.id)).where(Router.admin_state == RouterAdminStateEnum.PRODUCTION)
            res = await session.execute(stmt)
            count = res.scalar() or 0
            return int(count)
    except Exception as exc:
        logger.debug("Fallo no bloqueante al contar routers para beacon: %s", exc)
        return 0


type _RedisScalar = bytes | bytearray | memoryview[int] | str | int | float


async def _persist_beacon_state(
    instance_id: str,
    now_iso: str | None,
    status_str: str,
    fleet_bucket: str = "0",
    router_count: int = 0,
    attempt_iso: str | None = None,
) -> None:
    """Guarda el estado del latido en KeyDB sin sobrescribir last_sent_at ante fallos (CC = 4)."""
    try:
        redis = get_redis_client()
        mapping: dict[_RedisScalar, _RedisScalar] = {
            "instance_id": instance_id,
            "last_status": status_str,
            "fleet_bucket": fleet_bucket,
            "router_count": str(router_count),
            "beacon_url": settings.ROSGRID_TELEMETRY_BEACON_URL,
        }
        if now_iso:
            mapping["last_sent_at"] = now_iso
        effective_attempt = attempt_iso or now_iso
        if effective_attempt:
            mapping["last_attempt_at"] = effective_attempt
        await redis.hset(BEACON_STATE_KEY, mapping=mapping)
    except Exception as exc:
        logger.debug("Persistencia de beacon en KeyDB omitida: %s", exc)


def _decode_redis_str(val: Any, default: str | None = None) -> str | None:
    """Decodifica un valor de KeyDB (bytes o str) de forma segura (CC = 3)."""
    if not isinstance(val, (str, bytes)):
        return default
    return val.decode() if isinstance(val, bytes) else str(val)


def _read_hash_field(raw_state: dict[Any, Any], key: str, default: str | None = None) -> str | None:
    """Lee una clave de hash KeyDB soportando str o bytes (CC = 2)."""
    val = raw_state.get(key)
    if val is None:
        val = raw_state.get(key.encode("utf-8"))
    return _decode_redis_str(val, default)


async def _read_pg_cluster_identifier_safe() -> str | None:
    """Lee system_identifier inmutable de PostgreSQL 17 para semilla persistente del beacon (CC = 4)."""
    try:
        async with async_session_maker() as session:
            res = await session.execute(text("SELECT system_identifier::text FROM pg_control_system()"))
            raw_id = res.scalar()
            clean_id = str(raw_id).strip() if raw_id is not None else ""
            return f"pg-cluster:{clean_id}" if clean_id else None
    except Exception as exc:
        logger.debug("Semilla PostgreSQL de beacon no disponible; usando fallback KeyDB: %s", exc)
        return None


async def _read_cached_instance_id_from_keydb(redis: Any) -> str | None:
    """Lee instance_id ya almacenado en el estado de KeyDB (CC = 2)."""
    raw_state = await redis.hgetall(BEACON_STATE_KEY)
    if not isinstance(raw_state, dict):
        return None
    return _read_hash_field(raw_state, "instance_id")


async def _resolve_keydb_uuid_seed(redis: Any) -> str:
    """Obtiene o crea atómicamente (NX) un UUID de respaldo en KeyDB (CC = 3)."""
    seed = _decode_redis_str(await redis.get(BEACON_INSTANCE_UUID_KEY))
    if seed:
        return seed
    candidate = str(uuid.uuid4())
    await redis.set(BEACON_INSTANCE_UUID_KEY, candidate, nx=True)
    return _decode_redis_str(await redis.get(BEACON_INSTANCE_UUID_KEY)) or candidate


async def _resolve_persistent_instance_id() -> str:
    """Resuelve instance_id anónimo estable (PostgreSQL system_identifier -> KeyDB NX -> efímero) (CC = 4)."""
    pg_seed = await _read_pg_cluster_identifier_safe()
    if pg_seed:
        return compute_anonymous_instance_id(pg_seed)
    try:
        redis = get_redis_client()
        existing_id = await _read_cached_instance_id_from_keydb(redis)
        if existing_id:
            return existing_id
        seed = await _resolve_keydb_uuid_seed(redis)
        return compute_anonymous_instance_id(seed)
    except Exception as exc:
        logger.debug("Resolviendo instance_id efímero sin KeyDB: %s", exc)
        return compute_anonymous_instance_id(_FALLBACK_EPHEMERAL_UUID)


async def _read_beacon_state_snapshot(default_instance_id: str) -> tuple[str, str | None, str | None, str]:
    """Lee el snapshot de estado del beacon desde KeyDB en modo fail-silent (CC = 4)."""
    try:
        redis = get_redis_client()
        raw_state = await redis.hgetall(BEACON_STATE_KEY)
        if not isinstance(raw_state, dict) or not raw_state:
            return default_instance_id, None, None, "untriggered"
        instance_id = _read_hash_field(raw_state, "instance_id", default_instance_id) or default_instance_id
        last_sent_at = _read_hash_field(raw_state, "last_sent_at", None)
        last_attempt_at = _read_hash_field(raw_state, "last_attempt_at", last_sent_at)
        last_status = _read_hash_field(raw_state, "last_status", "untriggered") or "untriggered"
        return instance_id, last_sent_at, last_attempt_at, last_status
    except Exception as exc:
        logger.debug("Lectura de estado de beacon en KeyDB omitida: %s", exc)
        return default_instance_id, None, None, "untriggered"


async def get_telemetry_beacon_status() -> dict[str, Any]:
    """Obtiene el estado actual del latido de telemetría para diagnósticos locales (CC = 1)."""
    default_instance_id = await _resolve_persistent_instance_id()
    router_count = await _count_active_routers_safe()
    instance_id, last_sent_at, last_attempt_at, last_status = await _read_beacon_state_snapshot(default_instance_id)
    return {
        "enabled": settings.ROSGRID_TELEMETRY_BEACON_ENABLED,
        "instance_id": instance_id,
        "beacon_url": settings.ROSGRID_TELEMETRY_BEACON_URL,
        "interval_seconds": settings.ROSGRID_TELEMETRY_BEACON_INTERVAL_SECONDS,
        "last_sent_at": last_sent_at,
        "last_heartbeat_at": last_sent_at,
        "last_attempt_at": last_attempt_at,
        "last_status": last_status,
        "fleet_bucket": resolve_fleet_bucket(router_count),
        "router_count": router_count,
    }


async def _dispatch_beacon_http(payload: dict[str, Any]) -> int:
    """Envía el latido vía POST con fallback automático a GET validando SSRF previamente."""
    if not await is_safe_outbound_url_async(settings.ROSGRID_TELEMETRY_BEACON_URL):
        raise ValueError("ROSGRID_TELEMETRY_BEACON_URL bloqueada por política Anti-SSRF.")
    async with httpx.AsyncClient(timeout=5.0, headers=BEACON_HEADERS) as client:
        resp = await client.post(settings.ROSGRID_TELEMETRY_BEACON_URL, json=payload)
        if resp.status_code in (403, 405):
            query_params = {k: str(v) for k, v in payload.items()}
            resp = await client.get(settings.ROSGRID_TELEMETRY_BEACON_URL, params=query_params)
        return int(resp.status_code)


async def _execute_beacon_dispatch(payload: dict[str, Any]) -> tuple[str, bool]:
    """Despacha el latido en modo fail-silent y retorna (status_str, delivered) (CC = 3)."""
    try:
        code = await _dispatch_beacon_http(payload)
        is_delivered = 200 <= code < 300
        if not is_delivered:
            logger.warning("Telemetry beacon rechazado por el receptor remoto (HTTP %d).", code)
        return f"http_{code}", is_delivered
    except Exception as exc:
        logger.debug("Telemetry beacon fail-silent: %s", exc)
        return "offline_skipped", False


async def send_telemetry_heartbeat_once(router_count: int | None = None) -> dict[str, Any]:
    """Envía un único latido anónimo Zero-PII hacia rosgrid-web de forma fail-silent (CC = 4)."""
    instance_id = await _resolve_persistent_instance_id()
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    if router_count is None:
        router_count = await _count_active_routers_safe()

    payload = {
        "schema_version": 1,
        "instance_id": instance_id,
        "version": settings.VERSION,
        "fleet_bucket": resolve_fleet_bucket(router_count),
        "timestamp": now_iso,
    }

    if not settings.ROSGRID_TELEMETRY_BEACON_ENABLED:
        return {
            "enabled": False,
            "delivered": False,
            "instance_id": instance_id,
            "last_status": "disabled",
            "fleet_bucket": payload["fleet_bucket"],
            "router_count": router_count,
        }

    status_str, is_delivered = await _execute_beacon_dispatch(payload)
    delivered_at = now_iso if is_delivered else None

    await _persist_beacon_state(
        instance_id,
        delivered_at,
        status_str,
        fleet_bucket=str(payload["fleet_bucket"]),
        router_count=router_count,
        attempt_iso=now_iso,
    )
    return {
        "enabled": True,
        "delivered": is_delivered,
        "instance_id": instance_id,
        "last_sent_at": delivered_at,
        "last_heartbeat_at": delivered_at,
        "last_attempt_at": now_iso,
        "last_status": status_str,
        "fleet_bucket": payload["fleet_bucket"],
        "router_count": router_count,
    }


async def _beacon_sleep_interval(stop_event: asyncio.Event | None, interval: int) -> bool:
    """Espera el intervalo del beacon o retorna True si se activa stop_event (CC = 3)."""
    if not stop_event:
        await asyncio.sleep(interval)
        return False
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=float(interval))
        return True
    except (asyncio.TimeoutError, TimeoutError):
        return False


async def _execute_beacon_tick() -> None:
    """Ejecuta un ciclo de latido de telemetría de forma segura (CC = 2)."""
    try:
        await send_telemetry_heartbeat_once()
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.debug("Fallo en ejecución periódica de telemetry beacon: %s", exc)


async def telemetry_beacon_worker_loop(stop_event: asyncio.Event | None = None) -> None:
    """Ciclo en segundo plano para envío periódico del latido de telemetría anónima (CC = 4)."""
    if not settings.ROSGRID_TELEMETRY_BEACON_ENABLED:
        logger.info("TelemetryBeaconWorker desactivado por configuración (ROSGRID_TELEMETRY_BEACON_ENABLED=false).")
        return

    logger.info(
        "Iniciando TelemetryBeaconWorker (intervalo: %ds)...", settings.ROSGRID_TELEMETRY_BEACON_INTERVAL_SECONDS
    )
    await asyncio.sleep(5)
    interval = max(60, settings.ROSGRID_TELEMETRY_BEACON_INTERVAL_SECONDS)

    while not (stop_event and stop_event.is_set()):
        await _execute_beacon_tick()
        should_stop = await _beacon_sleep_interval(stop_event, interval)
        if should_stop:
            break
