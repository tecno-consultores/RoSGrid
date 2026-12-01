# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Worker 1: Monitor de Salud Zero-Storage (cada 30s) con detección de transiciones en Redis."""

import asyncio
import json
import logging
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.db.session import async_session_maker
from src.mikrotik.client import MikrotikRestClient
from src.mikrotik.discovery import discover_hardware, inspect_router_syslog_config
from src.mikrotik.ssl_tofu import MikrotikSSLFingerprintMismatchError
from src.mikrotik.vault_client import create_client_from_vault as _create_client_from_vault
from src.models.core import Tenant, TenantStatusEnum
from src.models.inventory import MaintenanceWindow, Router, RouterAdminStateEnum, RouterTag, SSLTrustStatusEnum
from src.redis_layer.client import get_redis_client
from src.redis_layer.zero_metrics_monitor import (
    ALERT_CPU_RECOVERED,
    ALERT_HIGH_CPU,
    CPU_SEV_NORMAL,
    evaluate_router_monitoring_cycle,
    write_monitoring_state_pipeline,
)
from src.services.maintenance import purge_expired_maintenance_windows
from src.services.telemetry_multiplexer import normalize_health_payload

logger = logging.getLogger(__name__)

_UPTIME_MULTIPLIERS: dict[str, int] = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}


def _parse_uptime_seconds(uptime_raw: Any) -> int:
    if not uptime_raw:
        return 0
    raw_str = str(uptime_raw).strip()
    if raw_str.isdigit():
        return int(raw_str)
    return sum(int(val) * _UPTIME_MULTIPLIERS[unit] for val, unit in re.findall(r"(\d+)([wdhms])", raw_str.lower()))


async def _check_router_in_maintenance(session: Any, tenant_id: uuid.UUID, router_id: uuid.UUID) -> bool:
    """Evalúa ventanas de mantenimiento activas por router_id o target_tag respetando suppress_alerts."""
    now_utc = datetime.now(UTC)
    tag_subq = select(RouterTag.tag_name).where(
        RouterTag.tenant_id == tenant_id,
        RouterTag.router_id == router_id,
    )
    stmt = select(MaintenanceWindow).where(
        MaintenanceWindow.tenant_id == tenant_id,
        MaintenanceWindow.is_cancelled.is_(False),
        MaintenanceWindow.starts_at <= now_utc,
        MaintenanceWindow.ends_at >= now_utc,
        or_(
            MaintenanceWindow.router_id == router_id,
            MaintenanceWindow.router_id.is_(None) & MaintenanceWindow.target_tag.in_(tag_subq),
        ),
    )
    windows = (await session.execute(stmt)).scalars().all()
    return any(getattr(w, "suppress_alerts", True) is not False for w in windows)


async def _ping_router_resource(client: MikrotikRestClient) -> tuple[bool, int, int]:
    try:
        res = await asyncio.wait_for(client.get("system/resource"), timeout=5.0)
        if isinstance(res, dict) and "cpu-load" in res:
            cpu = int(res.get("cpu-load", 0))
            tot_mem = int(res.get("total-memory", 1))
            free_mem = int(res.get("free-memory", 0))
            pct_free = int((free_mem / tot_mem) * 100) if tot_mem > 0 else 100
            mem_ratio = round((tot_mem - free_mem) / tot_mem, 4) if tot_mem > 0 else 0.0
            try:
                client._last_resource_telemetry = {  # type: ignore[attr-defined]
                    "memory_usage_ratio": str(mem_ratio),
                    "uptime_seconds": str(_parse_uptime_seconds(res.get("uptime"))),
                }
            except Exception as exc:
                target_label = getattr(client, "router_id", None) or getattr(client, "host", "router")
                logger.debug("Error persistiendo telemetría de recurso en cliente %s: %s", target_label, exc)
            return True, cpu, pct_free
    except MikrotikSSLFingerprintMismatchError:
        raise
    except Exception as exc:
        logger.debug("Fallo en sondeo de salud del router: %s", exc)
    return False, 0, 0


async def _fetch_health_sensors(client: MikrotikRestClient) -> tuple[float, float]:
    """Consulta /system/health de forma tolerante y extrae temperatura y voltaje."""
    try:
        raw_health = await asyncio.wait_for(client.get("system/health"), timeout=4.0)
        health = normalize_health_payload(raw_health)
        temp_c = float(health["temperature"]) if health.get("temperature") is not None else 0.0
        volt_v = float(health["voltage"]) if health.get("voltage") is not None else 0.0
        return temp_c, volt_v
    except Exception as exc:
        logger.debug("Sensores /system/health no disponibles: %s", exc)
        return 0.0, 0.0


def _build_router_state_metrics(
    client: MikrotikRestClient,
    cpu: int,
    free_pct: int,
    temp_c: float,
    volt_v: float,
) -> dict[str, str]:
    extra = getattr(client, "_last_resource_telemetry", None)
    if isinstance(extra, dict):
        mem_ratio = str(extra.get("memory_usage_ratio", "0.0"))
        uptime_sec = str(extra.get("uptime_seconds", "0"))
    else:
        mem_ratio = str(round(max(0, 100 - free_pct) / 100.0, 4))
        uptime_sec = "0"
    return {
        "cpu_percent": str(float(cpu)),
        "memory_usage_ratio": mem_ratio,
        "uptime_seconds": uptime_sec,
        "temperature_celsius": str(temp_c),
        "voltage_volts": str(volt_v),
    }


async def _publish_alert_and_event(
    redis: Any,
    tenant_id: uuid.UUID,
    router_id: uuid.UUID,
    router_name: str,
    alert_name: str,
    new_status: str,
    *,
    cpu_load_pct: int | None = None,
    cpu_threshold_pct: int | None = None,
) -> None:
    now_iso = datetime.now(UTC).isoformat()
    payload: dict[str, Any] = {
        "event_name": alert_name,
        "router_id": str(router_id),
        "router_display_name": router_name,
        "operational_status": new_status,
        "timestamp_iso": now_iso,
    }
    if cpu_load_pct is not None:
        payload["cpu_load_pct"] = cpu_load_pct
    if cpu_threshold_pct is not None:
        payload["cpu_threshold_pct"] = cpu_threshold_pct
    alert_envelope = {
        "type": alert_name,
        "tenant_id": str(tenant_id),
        "router_id": str(router_id),
        "timestamp": now_iso,
        "payload": dict(payload),
        **payload,
    }
    await redis.publish(f"rg:pubsub:alerts:{tenant_id}", json.dumps(alert_envelope))
    await redis.publish(
        f"rg:pubsub:events:{tenant_id}",
        json.dumps(
            {
                "type": "ROUTER_STATE_CHANGED",
                "tenant_id": str(tenant_id),
                "router_id": str(router_id),
                "timestamp": now_iso,
                "timestamp_iso": now_iso,
                "event_name": alert_name,
                "event": alert_name,
                "payload": payload,
            }
        ),
    )


_DISCOVERY_RESYNC_INTERVAL = timedelta(hours=24)


def _needs_hardware_discovery(r: Router, now_utc: datetime) -> bool:
    if not r.ros_version or not r.ros_identity:
        return True
    last_sync = getattr(r, "last_discovery_sync_at", None)
    if not isinstance(last_sync, datetime):
        return True
    aware_sync = last_sync.replace(tzinfo=UTC) if last_sync.tzinfo is None else last_sync
    return (now_utc - aware_sync) >= _DISCOVERY_RESYNC_INTERVAL


async def _sync_ssl_and_discovery(client: MikrotikRestClient, r: Router) -> None:
    if r.ssl_trust_status == SSLTrustStatusEnum.PENDING_TOFU or not r.ssl_sha256_fingerprint:
        fp = getattr(client, "_observed_fingerprint", None)
        if not fp and hasattr(client, "ensure_ssl_verified"):
            try:
                fp = await client.ensure_ssl_verified()
            except MikrotikSSLFingerprintMismatchError:
                raise
            except Exception as ssl_err:
                logger.debug("Error extrayendo huella SSL en health monitor para %s: %s", r.display_name, ssl_err)
        if fp:
            r.ssl_sha256_fingerprint = fp
            r.ssl_trust_status = SSLTrustStatusEnum.TRUSTED_PINNED
            r.ssl_pinned_at = datetime.now(UTC)
            logger.info("Auto-pinning TOFU exitoso en monitor de salud para router %s: %s", r.display_name, fp)
    now_utc = datetime.now(UTC)
    if _needs_hardware_discovery(r, now_utc):
        try:
            await discover_hardware(client, r)
            r.last_discovery_sync_at = now_utc
        except Exception as d_exc:
            logger.debug("Fallo en autodescubrimiento durante monitor de salud para %s: %s", r.display_name, d_exc)


async def _sync_router_syslog_flags(client: MikrotikRestClient, redis: Any, r: Router) -> None:
    try:
        actions = await client.get("/system/logging/action")
        rules = await client.get("/system/logging")
        has_syslog = inspect_router_syslog_config(actions, rules)
        syslog_conf_key = f"rg:{r.tenant_id}:router:{r.id}:syslog:configured"
        syslog_active_key = f"rg:{r.tenant_id}:router:{r.id}:syslog:active"
        if has_syslog:
            await redis.set(syslog_conf_key, "1", ex=86400)
            await redis.set(syslog_active_key, "1", ex=3600)
        else:
            await redis.delete(syslog_conf_key)
            await redis.delete(syslog_active_key)
    except Exception as s_exc:
        logger.debug("Fallo al verificar acción Syslog para %s: %s", r.display_name, s_exc)


_ROUTER_SYNC_FIELDS: tuple[str, ...] = (
    "ssl_sha256_fingerprint",
    "ssl_trust_status",
    "ssl_pinned_at",
    "ros_identity",
    "display_name",
    "ros_version",
    "board_name",
    "architecture_name",
    "model_name",
    "firmware_version",
    "upgrade_firmware_version",
    "serial_number",
    "last_discovery_sync_at",
    "is_reachable",
    "last_seen_at",
    "last_connection_error",
)


def _snapshot_router_sync_fields(r: Router) -> dict[str, Any]:
    return {field: getattr(r, field, None) for field in _ROUTER_SYNC_FIELDS}


def _compute_router_delta(r: Router, before: dict[str, Any]) -> dict[str, Any]:
    return {
        field: getattr(r, field, None) for field in _ROUTER_SYNC_FIELDS if getattr(r, field, None) != before.get(field)
    }


def _resolve_router_cpu_policy(
    r: Router,
    tenant_warn: int = 75,
    tenant_crit: int = 90,
    tenant_cycles: int = 4,
) -> tuple[int, int, int]:
    """Resuelve umbrales efectivos de CPU combinando overrides del router con la política del tenant."""
    r_warn = getattr(r, "cpu_warning_threshold_pct", None)
    r_crit = getattr(r, "cpu_critical_threshold_pct", None)
    eff_warn = int(r_warn) if isinstance(r_warn, int) and not isinstance(r_warn, bool) else int(tenant_warn)
    eff_crit = int(r_crit) if isinstance(r_crit, int) and not isinstance(r_crit, bool) else int(tenant_crit)
    if eff_warn >= eff_crit:
        eff_warn = max(30, min(tenant_warn, eff_crit - 1))
    cycles = max(1, min(20, int(tenant_cycles)))
    return eff_warn, eff_crit, cycles


async def _evaluate_single_router(
    session: Any,
    redis: Any,
    r: Router,
    *,
    in_maintenance: bool | None = None,
    warning_cpu_pct: int = 75,
    critical_cpu_pct: int = 90,
    required_high_cpu_cycles: int = 4,
) -> None:
    in_maint = (
        in_maintenance if in_maintenance is not None else await _check_router_in_maintenance(session, r.tenant_id, r.id)
    )
    eff_warn, eff_crit, eff_cycles = _resolve_router_cpu_policy(
        r, warning_cpu_pct, critical_cpu_pct, required_high_cpu_cycles
    )
    state_key = f"rg:{r.tenant_id}:mon_state:{r.id}"
    cur_state = await redis.hgetall(state_key)

    is_reachable = False
    is_ssl_mismatch = False
    cpu, free_pct = 0, 100
    router_telemetry_state: dict[str, str] | None = None

    if r.vault:
        client = _create_client_from_vault(r, r.tenant_id)
        try:
            is_reachable, cpu, free_pct = await _ping_router_resource(client)
            if is_reachable:
                await _sync_ssl_and_discovery(client, r)
                await _sync_router_syslog_flags(client, redis, r)
                temp_c, volt_v = await _fetch_health_sensors(client)
                router_telemetry_state = _build_router_state_metrics(client, cpu, free_pct, temp_c, volt_v)
        except MikrotikSSLFingerprintMismatchError as ssl_exc:
            is_ssl_mismatch = True
            is_reachable = False
            r.ssl_trust_status = SSLTrustStatusEnum.FINGERPRINT_MISMATCH
            r.last_connection_error = str(ssl_exc)
            logger.critical("SSL Mismatch detectado en monitor de salud para %s: %s", r.display_name, ssl_exc)
        finally:
            await client.close()

    # El tráfico UDP Syslog no autenticado nunca marca ONLINE un router inalcanzable por REST/TLS
    effective_reachable = is_reachable and not is_ssl_mismatch

    new_status, alert, updated_state = evaluate_router_monitoring_cycle(
        current_state=cur_state,
        is_reachable=effective_reachable,
        cpu_load_pct=cpu,
        free_memory_pct=free_pct,
        is_ssl_mismatch=is_ssl_mismatch,
        in_maintenance=in_maint,
        warning_cpu_pct=eff_warn,
        critical_cpu_pct=eff_crit,
        required_high_cpu_cycles=eff_cycles,
    )
    if router_telemetry_state is not None:
        router_telemetry_state["cpu_warning_pct"] = str(eff_warn)
        router_telemetry_state["cpu_critical_pct"] = str(eff_crit)
        router_telemetry_state["cpu_severity"] = updated_state.get("cpu_severity", CPU_SEV_NORMAL)

    await write_monitoring_state_pipeline(
        redis,
        r.tenant_id,
        r.id,
        updated_state,
        router_telemetry_state=router_telemetry_state,
    )
    r.is_reachable = effective_reachable
    if effective_reachable:
        r.last_seen_at = datetime.now(UTC)
        r.last_connection_error = None

    if alert and (not in_maint or is_ssl_mismatch):
        is_cpu_alert = alert in (ALERT_HIGH_CPU, ALERT_CPU_RECOVERED)
        await _publish_alert_and_event(
            redis,
            r.tenant_id,
            r.id,
            r.display_name,
            alert,
            new_status,
            cpu_load_pct=cpu if is_cpu_alert else None,
            cpu_threshold_pct=eff_crit if is_cpu_alert else None,
        )


def _extract_tenant_cpu_settings(tenant_obj: Any) -> tuple[int, int, int]:
    if not isinstance(tenant_obj, Tenant):
        return 75, 90, 4
    w = getattr(tenant_obj, "cpu_warning_threshold_pct", None)
    c = getattr(tenant_obj, "cpu_critical_threshold_pct", None)
    cy = getattr(tenant_obj, "cpu_sustained_cycles", None)
    warn = int(w) if isinstance(w, int) and not isinstance(w, bool) else 75
    crit = int(c) if isinstance(c, int) and not isinstance(c, bool) else 90
    cycles = int(cy) if isinstance(cy, int) and not isinstance(cy, bool) else 4
    return warn, crit, cycles


async def _load_router_eval_context(
    r_id: uuid.UUID,
    t_id: uuid.UUID,
    fallback_r: Router,
) -> tuple[Router, bool, dict[str, Any], tuple[int, int, int]]:
    from src.db.session import set_tenant_context

    async with async_session_maker() as r_session:
        if isinstance(r_session, AsyncSession):
            await set_tenant_context(r_session, t_id, is_superadmin=False)
        reload_stmt = select(Router).options(selectinload(Router.vault)).where(Router.id == r_id)
        reloaded = (await r_session.execute(reload_stmt)).scalar_one_or_none()
        r_target = reloaded if isinstance(reloaded, Router) else fallback_r
        tenant_res = (await r_session.execute(select(Tenant).where(Tenant.id == t_id))).scalar_one_or_none()
        cpu_policy = _extract_tenant_cpu_settings(tenant_res)
        in_maint = await _check_router_in_maintenance(r_session, t_id, r_id)
        snapshot = _snapshot_router_sync_fields(r_target)
        if isinstance(r_session, AsyncSession):
            r_session.expunge_all()
        return r_target, in_maint, snapshot, cpu_policy


async def _persist_router_eval_delta(
    r_id: uuid.UUID,
    t_id: uuid.UUID,
    delta: dict[str, Any],
) -> None:
    from src.db.session import set_tenant_context

    if not delta:
        return
    async with async_session_maker() as w_session:
        if isinstance(w_session, AsyncSession):
            await set_tenant_context(w_session, t_id, is_superadmin=False)
        row = (await w_session.execute(select(Router).where(Router.id == r_id))).scalar_one_or_none()
        if row is not None:
            for field, val in delta.items():
                setattr(row, field, val)
        await w_session.commit()


_HEALTH_PERSIST_BATCH_SIZE = 50


def _window_matches_router(
    w: MaintenanceWindow,
    r_id: uuid.UUID,
    t_id: uuid.UUID,
    router_tags: set[str],
) -> bool:
    if getattr(w, "tenant_id", None) != t_id or getattr(w, "suppress_alerts", True) is False:
        return False
    if getattr(w, "router_id", None) == r_id:
        return True
    return getattr(w, "router_id", None) is None and getattr(w, "target_tag", None) in router_tags


async def _load_router_eval_contexts_batch(
    router_targets: list[tuple[uuid.UUID, uuid.UUID, Router]],
) -> dict[uuid.UUID, tuple[Router, bool, dict[str, Any], tuple[int, int, int]]]:
    """Carga en lote contextos de evaluación sin mantener sesión abierta durante I/O HTTP."""
    from src.db.session import set_tenant_context

    r_ids = [r_id for r_id, _, _ in router_targets]
    t_ids = list({t_id for _, t_id, _ in router_targets})
    now_utc = datetime.now(UTC)

    async with async_session_maker() as r_session:
        if isinstance(r_session, AsyncSession):
            await set_tenant_context(r_session, None, is_superadmin=True)
        stmt_r = select(Router).options(selectinload(Router.vault)).where(Router.id.in_(r_ids))
        reloaded_rows = (await r_session.execute(stmt_r)).scalars().all()
        routers_by_id = {row.id: row for row in reloaded_rows if isinstance(row, Router)}
        tenants_rows = (await r_session.execute(select(Tenant).where(Tenant.id.in_(t_ids)))).scalars().all()
        cpu_by_tenant = {t.id: _extract_tenant_cpu_settings(t) for t in tenants_rows if isinstance(t, Tenant)}
        stmt_mw = select(MaintenanceWindow).where(
            MaintenanceWindow.tenant_id.in_(t_ids),
            MaintenanceWindow.is_cancelled.is_(False),
            MaintenanceWindow.starts_at <= now_utc,
            MaintenanceWindow.ends_at >= now_utc,
        )
        mw_rows = (await r_session.execute(stmt_mw)).scalars().all()
        tag_rows = (await r_session.execute(select(RouterTag).where(RouterTag.router_id.in_(r_ids)))).scalars().all()
        tags_by_router: dict[uuid.UUID, set[str]] = {}
        for tg in tag_rows:
            if isinstance(tg, RouterTag):
                tags_by_router.setdefault(tg.router_id, set()).add(tg.tag_name)
        if isinstance(r_session, AsyncSession):
            r_session.expunge_all()

    contexts: dict[uuid.UUID, tuple[Router, bool, dict[str, Any], tuple[int, int, int]]] = {}
    for r_id, t_id, fallback_r in router_targets:
        r_target = routers_by_id.get(r_id, fallback_r)
        r_tags = tags_by_router.get(r_id, set())
        in_maint = any(_window_matches_router(w, r_id, t_id, r_tags) for w in mw_rows)
        contexts[r_id] = (
            r_target,
            in_maint,
            _snapshot_router_sync_fields(r_target),
            cpu_by_tenant.get(t_id, (75, 90, 4)),
        )
    return contexts


async def _persist_router_eval_deltas_batch(
    deltas: list[tuple[uuid.UUID, uuid.UUID, dict[str, Any]]],
) -> None:
    """Persiste cambios de estado de routers agrupados por lote (1 commit por lote)."""
    from src.db.session import set_tenant_context

    non_empty = [(r_id, t_id, d) for r_id, t_id, d in deltas if d]
    if not non_empty:
        return
    for idx in range(0, len(non_empty), _HEALTH_PERSIST_BATCH_SIZE):
        chunk = non_empty[idx : idx + _HEALTH_PERSIST_BATCH_SIZE]
        r_ids = [r_id for r_id, _, _ in chunk]
        delta_by_id = {r_id: d for r_id, _, d in chunk}
        async with async_session_maker() as w_session:
            if isinstance(w_session, AsyncSession):
                await set_tenant_context(w_session, None, is_superadmin=True)
            rows = (await w_session.execute(select(Router).where(Router.id.in_(r_ids)))).scalars().all()
            for row in rows:
                for field, val in delta_by_id.get(row.id, {}).items():
                    setattr(row, field, val)
            await w_session.commit()


async def run_health_monitor_cycle() -> None:
    """Ejecuta una ronda de sondeo de salud sin retener conexiones PostgreSQL durante el I/O a MikroTik."""
    from src.db.session import set_tenant_context

    redis = get_redis_client()
    async with async_session_maker() as session:
        if isinstance(session, AsyncSession):
            await set_tenant_context(session, None, is_superadmin=True)
        stmt = (
            select(Router)
            .options(selectinload(Router.vault))
            .join(Tenant, Router.tenant_id == Tenant.id)
            .where(
                Router.admin_state == RouterAdminStateEnum.PRODUCTION,
                Tenant.status == TenantStatusEnum.ACTIVE,
            )
        )
        routers = (await session.execute(stmt)).scalars().all()
        router_targets = [(r.id, r.tenant_id, r) for r in routers]
        try:
            await purge_expired_maintenance_windows(session)
            await session.commit()
        except Exception as m_exc:
            logger.error("Error al purgar ventanas de mantenimiento expiradas: %s", m_exc)

    if not router_targets:
        return

    contexts = await _load_router_eval_contexts_batch(router_targets)
    sem = asyncio.Semaphore(10)
    pending_deltas: list[tuple[uuid.UUID, uuid.UUID, dict[str, Any]]] = []

    async def _eval_with_sem(r_id: uuid.UUID, t_id: uuid.UUID) -> None:
        async with sem:
            try:
                r_target, in_maint, before_snapshot, (t_warn, t_crit, t_cycles) = contexts[r_id]
                await _evaluate_single_router(
                    None,
                    redis,
                    r_target,
                    in_maintenance=in_maint,
                    warning_cpu_pct=t_warn,
                    critical_cpu_pct=t_crit,
                    required_high_cpu_cycles=t_cycles,
                )
                delta = _compute_router_delta(r_target, before_snapshot)
                if delta:
                    pending_deltas.append((r_id, t_id, delta))
            except Exception as exc:
                logger.error("Error al monitorear router %s: %s", r_id, exc)

    await asyncio.gather(*[_eval_with_sem(r_id, t_id) for r_id, t_id, _ in router_targets])
    await _persist_router_eval_deltas_batch(pending_deltas)


async def health_monitor_worker_loop() -> None:
    """Bucle infinito del worker de salud cada 30 segundos."""
    logger.info("Iniciando Worker 1: Monitor de Salud Zero-Storage...")
    while True:
        try:
            await run_health_monitor_cycle()
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.error("Excepción en ciclo de salud: %s", exc)
        await asyncio.sleep(30.0)
