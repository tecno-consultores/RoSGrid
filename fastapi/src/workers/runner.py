# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Orquestador Principal de Workers en Segundo Plano (rosgrid-worker)."""

import asyncio
import logging
import signal
import sys
import time
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

from src.redis_layer.client import close_redis_client, get_redis_client
from src.workers.alert_dispatcher_worker import alert_dispatcher_worker_loop
from src.workers.health_monitor_worker import health_monitor_worker_loop
from src.workers.nightly_backup_worker import nightly_backup_worker_loop
from src.workers.session_lifecycle_worker import session_lifecycle_worker_loop
from src.workers.subscriber_status_poller import subscriber_status_poller_worker_loop
from src.workers.syslog_collector import syslog_collector_worker_loop
from src.workers.telemetry_beacon_worker import telemetry_beacon_worker_loop
from src.workers.vault_rotation_worker import vault_rotation_worker_loop
from src.workers.version_check_worker import version_check_worker_loop

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("rosgrid-workers")


def _setup_signal_handlers(stop_event: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass


def _on_worker_task_done(task: asyncio.Task[None]) -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error("Worker %s finalizó con excepción no controlada: %s", task.get_name(), exc)


WORKER_HEARTBEAT_PATH = Path("/tmp/worker_heartbeat")
WORKER_HEARTBEAT_REDIS_KEY = "rg:system:worker_heartbeat"
_MAX_MANDATORY_WORKER_RESTARTS = 5
_HEALTHY_FAILURE_RESET_SECONDS = 300.0
OPTIONAL_WORKERS: frozenset[str] = frozenset({"WorkerHeartbeat", "TelemetryBeaconWorker", "VersionCheckWorker"})
_WORKER_HEALTH_STATE: dict[str, dict[str, Any]] = {}


def record_worker_cycle_health(
    worker_name: str,
    *,
    ok: bool,
    error: str | None = None,
    now_monotonic: float | None = None,
) -> None:
    """Registra el resultado del último ciclo por worker obligatorio para supervisión real (REQ-010)."""
    now = now_monotonic if now_monotonic is not None else time.monotonic()
    state = _WORKER_HEALTH_STATE.setdefault(
        worker_name,
        {"last_ok_at": now, "consecutive_errors": 0, "last_error": None, "unexpected_exits": 0},
    )
    if ok:
        state["last_ok_at"] = now
        state["consecutive_errors"] = 0
        state["last_error"] = None
    else:
        state["consecutive_errors"] = int(state.get("consecutive_errors", 0)) + 1
        state["last_error"] = error


def get_worker_health_snapshot() -> dict[str, dict[str, Any]]:
    """Devuelve una copia del estado de salud acumulado por worker (REQ-010)."""
    return {k: dict(v) for k, v in _WORKER_HEALTH_STATE.items()}


def _is_sibling_worker_failed(task: asyncio.Task[Any]) -> bool:
    """Determina si un worker obligatorio cayó; aísla excepciones de OPTIONAL_WORKERS (REQ-010)."""
    if not task.done() or task.cancelled():
        return False
    if task.get_name() in OPTIONAL_WORKERS:
        return False
    return True


def _has_failed_sibling(sibling_tasks: list[asyncio.Task[Any]] | None) -> bool:
    """Evalúa si alguna tarea hermana obligatoria cayó o superó la racha máxima de errores (REQ-010)."""
    if sibling_tasks and any(_is_sibling_worker_failed(t) for t in sibling_tasks):
        return True
    for w_name, st in _WORKER_HEALTH_STATE.items():
        if w_name not in OPTIONAL_WORKERS and int(st.get("consecutive_errors", 0)) >= _MAX_MANDATORY_WORKER_RESTARTS:
            return True
    return False


def _write_heartbeat_tick() -> None:
    """Escribe la marca de tiempo actual en el archivo de healthcheck de Docker."""
    try:
        WORKER_HEARTBEAT_PATH.write_text(f"{int(time.time())}\n", encoding="utf-8")
    except OSError:
        pass


async def _write_keydb_heartbeat_tick() -> None:
    """Publica el latido del worker en KeyDB para consulta cross-contenedor desde rosgrid-api."""
    try:
        redis = get_redis_client()
        await redis.set(WORKER_HEARTBEAT_REDIS_KEY, str(int(time.time())), ex=60)
    except Exception as exc:
        logger.debug("No se pudo publicar heartbeat de workers en KeyDB: %s", exc)


async def _wait_backoff_or_stop(stop_event: asyncio.Event, delay_sec: float) -> bool:
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=delay_sec)
        return True
    except TimeoutError:
        return False


def _reset_failures_if_healthy(failures: int, started_at: float) -> int:
    if (time.monotonic() - started_at) >= _HEALTHY_FAILURE_RESET_SECONDS:
        return 0
    return failures


async def _supervise_mandatory_worker(
    name: str,
    worker_factory: Callable[[], Coroutine[Any, Any, None]],
    stop_event: asyncio.Event,
) -> None:
    """Supervisa un worker obligatorio contando excepciones y salidas limpias inesperadas (REQ-010)."""
    failures = 0
    _WORKER_HEALTH_STATE[name] = {
        "last_ok_at": 0.0,
        "consecutive_errors": 0,
        "last_error": None,
        "unexpected_exits": 0,
    }
    while not stop_event.is_set():
        started_at = time.monotonic()
        try:
            await worker_factory()
            if stop_event.is_set():
                break
            failures = _reset_failures_if_healthy(failures, started_at) + 1
            st = _WORKER_HEALTH_STATE[name]
            st["unexpected_exits"] = int(st.get("unexpected_exits", 0)) + 1
            st["consecutive_errors"] = failures
            st["last_error"] = "unexpected_clean_exit"
            logger.error(
                "Worker obligatorio %s finalizó inesperadamente sin excepción (%d/%d).",
                name,
                failures,
                _MAX_MANDATORY_WORKER_RESTARTS,
            )
            if failures >= _MAX_MANDATORY_WORKER_RESTARTS:
                logger.critical(
                    "Worker %s agotó reintentos tras salidas limpias inesperadas; iniciando parada controlada.",
                    name,
                )
                stop_event.set()
                break
            backoff = min(float(2 ** (failures - 1)), 30.0)
            if await _wait_backoff_or_stop(stop_event, backoff):
                break
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            failures = _reset_failures_if_healthy(failures, started_at) + 1
            record_worker_cycle_health(name, ok=False, error=f"{type(exc).__name__}: {exc}", now_monotonic=started_at)
            logger.error("Worker obligatorio %s falló (%d/%d): %s", name, failures, _MAX_MANDATORY_WORKER_RESTARTS, exc)
            if failures >= _MAX_MANDATORY_WORKER_RESTARTS:
                logger.critical("Worker %s agotó reintentos; iniciando parada controlada.", name)
                stop_event.set()
                break
            backoff = min(float(2 ** (failures - 1)), 30.0)
            if await _wait_backoff_or_stop(stop_event, backoff):
                break


async def _worker_heartbeat_loop(
    stop_event: asyncio.Event, sibling_tasks: list[asyncio.Task[Any]] | None = None
) -> None:
    """Actualiza periódicamente archivo local y KeyDB para healthcheck de workers (CC <= 4)."""
    while not stop_event.is_set():
        if not _has_failed_sibling(sibling_tasks):
            _write_heartbeat_tick()
            await _write_keydb_heartbeat_tick()
        if await _wait_backoff_or_stop(stop_event, 15.0):
            continue


async def main_workers_runner() -> None:
    """Inicia concurrentemente los workers de RoSGrid y gestiona el apagado ordenado."""
    logger.info("=== Iniciando Orquestador de Workers RoSGrid ===")
    stop_event = asyncio.Event()
    _setup_signal_handlers(stop_event)

    mandatory_factories: tuple[tuple[str, Callable[[], Coroutine[Any, Any, None]]], ...] = (
        ("HealthMonitorWorker", lambda: health_monitor_worker_loop()),
        ("AlertDispatcherWorker", lambda: alert_dispatcher_worker_loop()),
        ("NightlyBackupWorker", lambda: nightly_backup_worker_loop()),
        ("VaultRotationWorker", lambda: vault_rotation_worker_loop()),
        ("SyslogCollectorWorker", lambda: syslog_collector_worker_loop()),
        ("SubscriberStatusPollerWorker", lambda: subscriber_status_poller_worker_loop()),
        ("SessionLifecycleWorker", lambda: session_lifecycle_worker_loop()),
    )
    tasks: list[asyncio.Task[Any]] = [
        asyncio.create_task(_supervise_mandatory_worker(w_name, w_factory, stop_event), name=w_name)
        for w_name, w_factory in mandatory_factories
    ]
    tasks.extend(
        [
            asyncio.create_task(telemetry_beacon_worker_loop(stop_event), name="TelemetryBeaconWorker"),
            asyncio.create_task(version_check_worker_loop(stop_event), name="VersionCheckWorker"),
        ]
    )
    heartbeat_task = asyncio.create_task(_worker_heartbeat_loop(stop_event, tasks), name="WorkerHeartbeat")
    tasks.insert(0, heartbeat_task)
    for t in tasks:
        t.add_done_callback(_on_worker_task_done)

    try:
        await stop_event.wait()
        logger.info("Señal de parada recibida. Cancelando workers...")
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await close_redis_client()
        from src.db.session import engine
        from src.mikrotik.client import close_all_mikrotik_clients

        try:
            await close_all_mikrotik_clients()
        except Exception as c_exc:
            logger.debug("Error cerrando clientes MikroTik: %s", c_exc)
        try:
            await engine.dispose()
        except Exception as e_exc:
            logger.debug("Error liberando pool PostgreSQL: %s", e_exc)
        logger.info("=== Todos los workers finalizados ordenadamente ===")


def main() -> None:
    try:
        asyncio.run(main_workers_runner())
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
