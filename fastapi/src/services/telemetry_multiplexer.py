# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Multiplexor de Telemetría Efímera en Vivo: Poller bajo demanda gobernado por SCARD en Redis."""

import asyncio
import json
import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from src.db.session import async_session_maker
from src.mikrotik.client import MikrotikAuthFailedError, MikrotikRestClient
from src.mikrotik.vault_client import create_client_from_vault
from src.models.inventory import Router
from src.redis_layer.client import get_redis_client

logger = logging.getLogger(__name__)

_ACTIVE_POLLERS: dict[str, asyncio.Task[None]] = {}
_LAST_SNAPSHOTS: dict[str, tuple[float, dict[str, dict[str, int]]]] = {}


async def _resolve_router_client(tenant_id: uuid.UUID, router_id: uuid.UUID) -> MikrotikRestClient | None:
    from sqlalchemy.ext.asyncio import AsyncSession

    from src.db.session import set_tenant_context

    async with async_session_maker() as session:
        if isinstance(session, AsyncSession):
            await set_tenant_context(session, tenant_id, is_superadmin=False)
        stmt = (
            select(Router)
            .options(selectinload(Router.vault))
            .where(Router.id == router_id, Router.tenant_id == tenant_id)
        )
        router_obj = (await session.execute(stmt)).scalar_one_or_none()
        if not router_obj or not router_obj.vault:
            return None
        return create_client_from_vault(router_obj, tenant_id)


def _extract_sensor_entry(item: dict[str, Any], out: dict[str, Any]) -> None:
    name = str(item.get("name") or "").strip().lower()
    val = item.get("value")
    if val is not None:
        if "temperature" in name and ("temperature" not in out or name == "cpu-temperature"):
            out["temperature"] = val
        elif "voltage" in name and ("voltage" not in out or name == "voltage"):
            out["voltage"] = val
    for direct_key in ("temperature", "voltage"):
        if direct_key in item and direct_key not in out:
            out[direct_key] = item[direct_key]


def normalize_health_payload(health_raw: Any) -> dict[str, Any]:
    """Normaliza /system/health desde dict plano o lista de sensores de RouterOS v7."""
    if isinstance(health_raw, dict):
        return health_raw
    if not isinstance(health_raw, list):
        return {}
    normalized: dict[str, Any] = {}
    for entry in health_raw:
        if isinstance(entry, dict):
            _extract_sensor_entry(entry, normalized)
    return normalized


async def _fetch_raw_telemetry(
    client: MikrotikRestClient,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    res_task = client.get("system/resource")
    health_task = client.get("system/health")
    iface_task = client.get("interface?.proplist=.id,name,type,running,disabled,rx-byte,tx-byte,rx-packet,tx-packet")
    results = await asyncio.gather(res_task, health_task, iface_task, return_exceptions=True)
    res_raw: Any = results[0]
    health_raw: Any = results[1]
    iface_raw: Any = results[2]

    if isinstance(res_raw, BaseException):
        raise res_raw
    if not isinstance(res_raw, dict) or not res_raw:
        raise RuntimeError("Respuesta vacía o inválida de /system/resource")

    health_dict = normalize_health_payload(health_raw)
    iface_list = iface_raw if isinstance(iface_raw, list) else []
    return res_raw, health_dict, iface_list


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        if val is None or isinstance(val, bool):
            return default
        return int(float(str(val).strip()))
    except (TypeError, ValueError):
        return default


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or isinstance(val, bool):
            return default
        return float(str(val).strip())
    except (TypeError, ValueError):
        return default


def _compute_iface_delta(cur: dict[str, Any], prev: dict[str, int], dt: float) -> dict[str, Any]:
    rx_cur = _safe_int(cur.get("rx-byte"), 0)
    tx_cur = _safe_int(cur.get("tx-byte"), 0)
    rx_p_cur = _safe_int(cur.get("rx-packet"), 0)
    tx_p_cur = _safe_int(cur.get("tx-packet"), 0)

    rx_diff = max(0, rx_cur - prev.get("rx", rx_cur))
    tx_diff = max(0, tx_cur - prev.get("tx", tx_cur))
    rx_p_diff = max(0, rx_p_cur - prev.get("rx_p", rx_p_cur))
    tx_p_diff = max(0, tx_p_cur - prev.get("tx_p", tx_p_cur))

    return {
        "name": cur.get("name", "unknown"),
        "running": str(cur.get("running", "false")).lower() in ("true", "yes"),
        "disabled": str(cur.get("disabled", "false")).lower() in ("true", "yes"),
        "rx_bps": int((rx_diff * 8) / dt) if dt > 0 else 0,
        "tx_bps": int((tx_diff * 8) / dt) if dt > 0 else 0,
        "rx_pps": int(rx_p_diff / dt) if dt > 0 else 0,
        "tx_pps": int(tx_p_diff / dt) if dt > 0 else 0,
    }


def _process_interfaces(
    ifaces_raw: list[dict[str, Any]],
    prev_snap: dict[str, dict[str, int]],
    dt: float,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, int]]]:
    result: list[dict[str, Any]] = []
    new_snap: dict[str, dict[str, int]] = {}
    for item in ifaces_raw:
        if not isinstance(item, dict):
            continue
        name = item.get("name", "")
        if not name:
            continue
        prev = prev_snap.get(name, {})
        delta = _compute_iface_delta(item, prev, dt)
        result.append(delta)
        new_snap[name] = {
            "rx": _safe_int(item.get("rx-byte"), 0),
            "tx": _safe_int(item.get("tx-byte"), 0),
            "rx_p": _safe_int(item.get("rx-packet"), 0),
            "tx_p": _safe_int(item.get("tx-packet"), 0),
        }
    return result, new_snap


def _build_telemetry_frame(
    router_id: uuid.UUID,
    res: dict[str, Any],
    health: dict[str, Any],
    ifaces: list[dict[str, Any]],
) -> dict[str, Any]:
    raw_tot = _safe_int(res.get("total-memory"), 0) if "total-memory" in res else 0
    free_mem = _safe_int(res.get("free-memory"), 0)
    if raw_tot > 0:
        used_pct = max(0, min(100, round(((raw_tot - free_mem) / raw_tot) * 100)))
        free_pct = max(0, min(100, round((free_mem / raw_tot) * 100)))
    else:
        used_pct = 0
        free_pct = 0

    return {
        "type": "TELEMETRY_TICK",
        "router_id": str(router_id),
        "timestamp_iso": datetime.now(UTC).isoformat(),
        "system": {
            "uptime": res.get("uptime", "unknown"),
            "cpu_load_pct": _safe_int(res.get("cpu-load"), 0),
            "cpu_count": max(1, _safe_int(res.get("cpu-count"), 1)),
            "cpu_frequency_mhz": _safe_int(res.get("cpu-frequency"), 0) if "cpu-frequency" in res else None,
            "free_memory_bytes": free_mem,
            "total_memory_bytes": raw_tot,
            "memory_used_pct": used_pct,
            "free_memory_pct": free_pct,
            "free_hdd_bytes": _safe_int(res.get("free-hdd-space"), 0),
            "total_hdd_bytes": _safe_int(res.get("total-hdd-space"), 0),
            "temperature_c": _safe_float(health.get("temperature"), 0.0) if "temperature" in health else None,
            "voltage_v": _safe_float(health.get("voltage"), 0.0) if "voltage" in health else None,
        },
        "interfaces": ifaces,
    }


def _build_telemetry_error_frame(
    tenant_id: uuid.UUID,
    router_id: uuid.UUID,
    error_message: str,
) -> dict[str, Any]:
    now_iso = datetime.now(UTC).isoformat()
    return {
        "type": "TELEMETRY_ERROR",
        "status": "ERROR",
        "tenant_id": str(tenant_id),
        "router_id": str(router_id),
        "error": error_message,
        "timestamp": now_iso,
        "timestamp_iso": now_iso,
    }


async def _fetch_telemetry_with_auth_reload(
    tenant_id: uuid.UUID,
    router_id: uuid.UUID,
    client: MikrotikRestClient,
) -> tuple[MikrotikRestClient, dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    try:
        res, health, ifaces_raw = await _fetch_raw_telemetry(client)
        return client, res, health, ifaces_raw
    except MikrotikAuthFailedError:
        logger.info("HTTP 401 en telemetría para router %s; recargando credenciales desde Vault", router_id)
        reloaded = await _resolve_router_client(tenant_id, router_id)
        if reloaded is None:
            raise
        await client.close()
        res, health, ifaces_raw = await _fetch_raw_telemetry(reloaded)
        return reloaded, res, health, ifaces_raw


async def _poll_loop(tenant_id: uuid.UUID, router_id: uuid.UUID) -> None:
    poller_key = f"{tenant_id}:{router_id}"
    redis = get_redis_client()
    subs_key = f"rg:{tenant_id}:ws_subs:{router_id}"
    channel = f"rg:pubsub:telemetry:{tenant_id}:{router_id}"

    client = await _resolve_router_client(tenant_id, router_id)
    if not client:
        logger.warning("No se pudo obtener cliente MikroTik para telemetría: %s", router_id)
        if _ACTIVE_POLLERS.get(poller_key) is asyncio.current_task():
            _ACTIVE_POLLERS.pop(poller_key, None)
        return

    try:
        while True:
            subs_count = await redis.scard(subs_key)
            if subs_count <= 0:
                break

            now = time.monotonic()
            prev_time, prev_snap = _LAST_SNAPSHOTS.get(poller_key, (now - 2.0, {}))
            dt = max(0.5, now - prev_time)

            try:
                client, res, health, ifaces_raw = await _fetch_telemetry_with_auth_reload(tenant_id, router_id, client)
                ifaces_metrics, new_snap = _process_interfaces(ifaces_raw, prev_snap, dt)
                _LAST_SNAPSHOTS[poller_key] = (now, new_snap)
                frame = _build_telemetry_frame(router_id, res, health, ifaces_metrics)
            except asyncio.CancelledError:
                raise
            except Exception as probe_exc:
                logger.warning("Error sondeando telemetría del router %s: %s", router_id, probe_exc)
                frame = _build_telemetry_error_frame(tenant_id, router_id, str(probe_exc))

            await redis.publish(channel, json.dumps(frame))
            await asyncio.sleep(2.0)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.error("Error en bucle de telemetría para router %s: %s", router_id, exc)
    finally:
        current_task = asyncio.current_task()
        if _ACTIVE_POLLERS.get(poller_key) in (None, current_task):
            _ACTIVE_POLLERS.pop(poller_key, None)
            _LAST_SNAPSHOTS.pop(poller_key, None)
        await client.close()


def ensure_poller_active(tenant_id: uuid.UUID, router_id: uuid.UUID) -> None:
    """Activa el poller bajo demanda si no está ya en ejecución."""
    poller_key = f"{tenant_id}:{router_id}"
    task = _ACTIVE_POLLERS.get(poller_key)
    if task is None or task.done():
        _ACTIVE_POLLERS[poller_key] = asyncio.create_task(_poll_loop(tenant_id, router_id))


def cancel_poller_task(tenant_id: uuid.UUID, router_id: uuid.UUID) -> None:
    """Cancela inmediatamente el poller si ya no hay suscriptores."""
    poller_key = f"{tenant_id}:{router_id}"
    task = _ACTIVE_POLLERS.pop(poller_key, None)
    if task and not task.done():
        task.cancel()
