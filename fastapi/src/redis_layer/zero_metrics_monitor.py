# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import asyncio
import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

STATUS_ONLINE = "ONLINE"
STATUS_DEGRADED = "DEGRADED_HIGH_LOAD"
STATUS_OFFLINE = "OFFLINE"
STATUS_SSL_MISMATCH = "SSL_MISMATCH"

ALERT_ROUTER_DOWN = "ROUTER_DOWN"
ALERT_ROUTER_UP = "ROUTER_UP"
ALERT_HIGH_CPU = "HIGH_CPU"
ALERT_CPU_RECOVERED = "CPU_RECOVERED"
ALERT_SSL_MISMATCH = "SSL_MISMATCH"

CPU_SEV_NORMAL = "NORMAL"
CPU_SEV_WARNING = "WARNING"
CPU_SEV_CRITICAL = "CRITICAL"


def get_default_monitor_state(now_epoch: int) -> dict[str, str]:
    return {
        "operational_status": STATUS_ONLINE,
        "consecutive_failures": "0",
        "consecutive_high_cpu": "0",
        "last_cpu_load_pct": "0",
        "last_free_memory_pct": "100",
        "cpu_warning_pct": "75",
        "cpu_critical_pct": "90",
        "cpu_severity": CPU_SEV_NORMAL,
        "in_maintenance_window": "false",
        "last_state_change_epoch": str(now_epoch),
        "last_check_epoch": str(now_epoch),
    }


def _compute_cpu_severity(cpu_load: int, status: str, warning_cpu_pct: int, critical_cpu_pct: int) -> str:
    if status == STATUS_DEGRADED or cpu_load >= critical_cpu_pct:
        return CPU_SEV_CRITICAL
    if cpu_load >= warning_cpu_pct:
        return CPU_SEV_WARNING
    return CPU_SEV_NORMAL


def _process_failure(prev_status: str, failures: int, in_maint: bool, now_epoch: int) -> tuple[str, str | None, int]:
    failures += 1
    if failures >= 3 and prev_status != STATUS_OFFLINE:
        alert = None if in_maint else ALERT_ROUTER_DOWN
        return STATUS_OFFLINE, alert, now_epoch
    return prev_status, None, 0


def _process_success_cpu(
    prev_status: str,
    cpu_load: int,
    high_cpu_count: int,
    now_epoch: int,
    *,
    in_maintenance: bool = False,
    warning_cpu_pct: int = 75,
    critical_cpu_pct: int = 90,
    required_high_cpu_cycles: int = 4,
) -> tuple[str, str | None, int, int]:
    if cpu_load >= critical_cpu_pct:
        high_cpu_count += 1
        if high_cpu_count >= required_high_cpu_cycles and prev_status != STATUS_DEGRADED:
            alert_type = ALERT_ROUTER_UP if prev_status == STATUS_OFFLINE else ALERT_HIGH_CPU
            alert = None if in_maintenance else alert_type
            return STATUS_DEGRADED, alert, high_cpu_count, now_epoch
        if prev_status == STATUS_OFFLINE:
            alert = None if in_maintenance else ALERT_ROUTER_UP
            return STATUS_ONLINE, alert, high_cpu_count, now_epoch
        if prev_status == STATUS_SSL_MISMATCH:
            return STATUS_ONLINE, None, high_cpu_count, now_epoch
        return prev_status, None, high_cpu_count, 0

    if prev_status == STATUS_DEGRADED:
        hysteresis_floor = max(warning_cpu_pct, critical_cpu_pct - 5)
        if cpu_load >= hysteresis_floor:
            return STATUS_DEGRADED, None, high_cpu_count, 0
        alert = None if in_maintenance else ALERT_CPU_RECOVERED
        return STATUS_ONLINE, alert, 0, now_epoch

    if prev_status == STATUS_OFFLINE:
        alert = None if in_maintenance else ALERT_ROUTER_UP
        return STATUS_ONLINE, alert, 0, now_epoch

    return STATUS_ONLINE, None, 0, 0


def evaluate_router_monitoring_cycle(
    current_state: dict[str, str] | None,
    is_reachable: bool,
    cpu_load_pct: int = 0,
    free_memory_pct: int = 100,
    is_ssl_mismatch: bool = False,
    in_maintenance: bool = False,
    custom_epoch: int | None = None,
    *,
    warning_cpu_pct: int = 75,
    critical_cpu_pct: int = 90,
    required_high_cpu_cycles: int = 4,
) -> tuple[str, str | None, dict[str, str]]:
    now_epoch = custom_epoch if custom_epoch is not None else int(time.time())
    state = dict(current_state or get_default_monitor_state(now_epoch))

    prev_status = state.get("operational_status", STATUS_ONLINE)
    failures = int(state.get("consecutive_failures", "0"))
    high_cpu_count = int(state.get("consecutive_high_cpu", "0"))
    last_change_epoch = int(state.get("last_state_change_epoch", str(now_epoch)))

    if is_ssl_mismatch:
        new_status = STATUS_SSL_MISMATCH
        alert = ALERT_SSL_MISMATCH if prev_status != STATUS_SSL_MISMATCH else None
        last_change_epoch = now_epoch if prev_status != STATUS_SSL_MISMATCH else last_change_epoch
        cpu_severity = CPU_SEV_NORMAL
    elif not is_reachable:
        new_status, alert, change_epoch = _process_failure(prev_status, failures, in_maintenance, now_epoch)
        failures += 1
        if change_epoch:
            last_change_epoch = change_epoch
        cpu_severity = CPU_SEV_NORMAL
    else:
        failures = 0
        new_status, alert, high_cpu_count, change_epoch = _process_success_cpu(
            prev_status,
            cpu_load_pct,
            high_cpu_count,
            now_epoch,
            in_maintenance=in_maintenance,
            warning_cpu_pct=warning_cpu_pct,
            critical_cpu_pct=critical_cpu_pct,
            required_high_cpu_cycles=required_high_cpu_cycles,
        )
        if change_epoch:
            last_change_epoch = change_epoch
        cpu_severity = _compute_cpu_severity(cpu_load_pct, new_status, warning_cpu_pct, critical_cpu_pct)

    state.update(
        {
            "operational_status": new_status,
            "consecutive_failures": str(failures),
            "consecutive_high_cpu": str(high_cpu_count),
            "last_cpu_load_pct": str(cpu_load_pct),
            "last_free_memory_pct": str(free_memory_pct),
            "cpu_warning_pct": str(warning_cpu_pct),
            "cpu_critical_pct": str(critical_cpu_pct),
            "cpu_severity": cpu_severity,
            "in_maintenance_window": "true" if in_maintenance else "false",
            "last_state_change_epoch": str(last_change_epoch),
            "last_check_epoch": str(now_epoch),
        }
    )
    return new_status, alert, state


def _open_pipeline_compat(redis: Any) -> Any:
    try:
        pipe = redis.pipeline(transaction=False)
    except TypeError:
        pipe = redis.pipeline()
    if asyncio.iscoroutine(pipe):
        pipe.close()
        return None
    return pipe


async def _expire_key_compat(redis: Any, key: str, ttl_seconds: int) -> None:
    expire_fn = getattr(redis, "expire", None)
    if not callable(expire_fn):
        return
    res = expire_fn(key, ttl_seconds)
    if asyncio.iscoroutine(res):
        await res


async def _write_monitoring_state_fallback(
    redis: Any,
    state_key: str,
    updated_state: dict[str, str],
    ttl_seconds: int,
    router_telemetry_state: dict[str, str] | None,
    telem_key: str,
) -> None:
    await redis.hset(state_key, mapping=updated_state)
    await _expire_key_compat(redis, state_key, ttl_seconds)
    if router_telemetry_state:
        await redis.hset(telem_key, mapping=router_telemetry_state)
        await _expire_key_compat(redis, telem_key, min(ttl_seconds, 300))


async def write_monitoring_state_pipeline(
    redis: Any,
    tenant_id: Any,
    router_id: Any,
    updated_state: dict[str, str],
    ttl_seconds: int = 86400,
    router_telemetry_state: dict[str, str] | None = None,
) -> None:
    """Escribe el estado del monitor y métricas de telemetría en KeyDB mediante un pipeline atómico."""
    state_key = f"rg:{tenant_id}:mon_state:{router_id}"
    telem_key = f"rg:{tenant_id}:router:{router_id}:state"
    try:
        pipe = _open_pipeline_compat(redis)
        if pipe is not None and hasattr(pipe, "hset"):
            pipe.hset(state_key, mapping=updated_state)
            pipe.expire(state_key, ttl_seconds)
            if router_telemetry_state:
                pipe.hset(telem_key, mapping=router_telemetry_state)
                pipe.expire(telem_key, min(ttl_seconds, 300))
            await pipe.execute()
            return
    except Exception as exc:  # nosec B110
        logger.debug("Fallback en write_monitoring_state_pipeline para %s/%s: %s", tenant_id, router_id, exc)
    await _write_monitoring_state_fallback(
        redis,
        state_key,
        updated_state,
        ttl_seconds,
        router_telemetry_state,
        telem_key,
    )
