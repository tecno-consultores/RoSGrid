# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.redis_layer.zero_metrics_monitor import (
    ALERT_CPU_RECOVERED,
    ALERT_HIGH_CPU,
    ALERT_ROUTER_DOWN,
    ALERT_ROUTER_UP,
    ALERT_SSL_MISMATCH,
    CPU_SEV_CRITICAL,
    CPU_SEV_NORMAL,
    CPU_SEV_WARNING,
    STATUS_DEGRADED,
    STATUS_OFFLINE,
    STATUS_ONLINE,
    STATUS_SSL_MISMATCH,
    _compute_cpu_severity,
    _process_failure,
    _process_success_cpu,
    evaluate_router_monitoring_cycle,
    get_default_monitor_state,
    write_monitoring_state_pipeline,
)


def test_default_monitor_state() -> None:
    epoch = 1700000000
    state = get_default_monitor_state(epoch)
    assert state == {
        "operational_status": STATUS_ONLINE,
        "consecutive_failures": "0",
        "consecutive_high_cpu": "0",
        "last_cpu_load_pct": "0",
        "last_free_memory_pct": "100",
        "cpu_warning_pct": "75",
        "cpu_critical_pct": "90",
        "cpu_severity": CPU_SEV_NORMAL,
        "in_maintenance_window": "false",
        "last_state_change_epoch": str(epoch),
        "last_check_epoch": str(epoch),
    }


def test_boundary_reachability_failures_offline_transition() -> None:
    # Ciclo 0: Estado inicial ONLINE
    state = get_default_monitor_state(1000)

    # Fallo 1: no debe pasar a OFFLINE
    new_status, alert, state = evaluate_router_monitoring_cycle(state, is_reachable=False, custom_epoch=1010)
    assert new_status == STATUS_ONLINE
    assert alert is None
    assert state["consecutive_failures"] == "1"

    # Fallo 2 (Límite inferior exacto: failures=2): debe permanecer ONLINE
    new_status, alert, state = evaluate_router_monitoring_cycle(state, is_reachable=False, custom_epoch=1020)
    assert new_status == STATUS_ONLINE
    assert alert is None
    assert state["consecutive_failures"] == "2"

    # Fallo 3 (Límite de transición exacto: failures=3): debe pasar a OFFLINE con alerta
    new_status, alert, state = evaluate_router_monitoring_cycle(state, is_reachable=False, custom_epoch=1030)
    assert new_status == STATUS_OFFLINE
    assert alert == ALERT_ROUTER_DOWN
    assert state["consecutive_failures"] == "3"
    assert state["last_state_change_epoch"] == "1030"

    # Fallo 4: Sigue en OFFLINE, pero no debe disparar alerta repetida
    new_status, alert, state = evaluate_router_monitoring_cycle(state, is_reachable=False, custom_epoch=1040)
    assert new_status == STATUS_OFFLINE
    assert alert is None
    assert state["consecutive_failures"] == "4"


def test_maintenance_window_suppresses_router_down_alert() -> None:
    state = get_default_monitor_state(1000)

    # 3 fallos consecutivos dentro de ventana de mantenimiento
    _, _, state = evaluate_router_monitoring_cycle(state, is_reachable=False, in_maintenance=True, custom_epoch=1010)
    _, _, state = evaluate_router_monitoring_cycle(state, is_reachable=False, in_maintenance=True, custom_epoch=1020)
    new_status, alert, state = evaluate_router_monitoring_cycle(
        state, is_reachable=False, in_maintenance=True, custom_epoch=1030
    )

    assert new_status == STATUS_OFFLINE
    assert alert is None  # Alerta suprimida
    assert state["in_maintenance_window"] == "true"


def test_router_recovery_online_triggers_router_up() -> None:
    # Iniciar en OFFLINE con 3 fallos
    state = get_default_monitor_state(1000)
    state["operational_status"] = STATUS_OFFLINE
    state["consecutive_failures"] = "3"

    # Recuperación exitosa
    new_status, alert, state = evaluate_router_monitoring_cycle(
        state, is_reachable=True, cpu_load_pct=25, custom_epoch=1040
    )

    assert new_status == STATUS_ONLINE
    assert alert == ALERT_ROUTER_UP
    assert state["consecutive_failures"] == "0"
    assert state["last_state_change_epoch"] == "1040"


def test_boundary_cpu_load_degraded_transition() -> None:
    state = get_default_monitor_state(1000)

    # CPU al 89% (Límite < 90%): no incrementa high_cpu_count
    new_status, alert, state = evaluate_router_monitoring_cycle(
        state, is_reachable=True, cpu_load_pct=89, custom_epoch=1010
    )
    assert new_status == STATUS_ONLINE
    assert alert is None
    assert state["consecutive_high_cpu"] == "0"

    # CPU al 90% (Límite exacto de carga alta): Ciclos 1, 2, 3
    for ep in (1020, 1030, 1040):
        new_status, alert, state = evaluate_router_monitoring_cycle(
            state, is_reachable=True, cpu_load_pct=90, custom_epoch=ep
        )
        assert new_status == STATUS_ONLINE
        assert alert is None

    assert state["consecutive_high_cpu"] == "3"

    # Ciclo 4 (Límite de transición exacto: high_cpu_count=4) -> DEGRADED_HIGH_LOAD
    new_status, alert, state = evaluate_router_monitoring_cycle(
        state, is_reachable=True, cpu_load_pct=95, custom_epoch=1050
    )
    assert new_status == STATUS_DEGRADED
    assert alert == ALERT_HIGH_CPU
    assert state["consecutive_high_cpu"] == "4"
    assert state["last_state_change_epoch"] == "1050"

    # Ciclo 5 al 95%: se mantiene DEGRADED, sin repetir alerta
    new_status, alert, state = evaluate_router_monitoring_cycle(
        state, is_reachable=True, cpu_load_pct=95, custom_epoch=1060
    )
    assert new_status == STATUS_DEGRADED
    assert alert is None

    # Reducción de CPU a nivel normal (ej. 40%) -> Regresa a ONLINE con evento CPU_RECOVERED
    new_status, alert, state = evaluate_router_monitoring_cycle(
        state, is_reachable=True, cpu_load_pct=40, custom_epoch=1070
    )
    assert new_status == STATUS_ONLINE
    assert alert == ALERT_CPU_RECOVERED
    assert state["consecutive_high_cpu"] == "0"
    assert state["cpu_severity"] == CPU_SEV_NORMAL


def test_configurable_cpu_thresholds_hysteresis_and_severity() -> None:
    """Verifica umbrales configurables (warning/critical/ciclos), severidad y banda de histéresis -5%."""
    state = get_default_monitor_state(2000)

    # Umbrales personalizados: warning=60%, critical=80%, ciclos=2 -> piso histéresis = max(60, 75) = 75%
    status, alert, state = evaluate_router_monitoring_cycle(
        state,
        is_reachable=True,
        cpu_load_pct=65,
        warning_cpu_pct=60,
        critical_cpu_pct=80,
        required_high_cpu_cycles=2,
        custom_epoch=2010,
    )
    assert status == STATUS_ONLINE
    assert alert is None
    assert state["cpu_severity"] == CPU_SEV_WARNING
    assert state["consecutive_high_cpu"] == "0"

    # Ciclo 1 sobre crítico (80%)
    status, alert, state = evaluate_router_monitoring_cycle(
        state,
        is_reachable=True,
        cpu_load_pct=80,
        warning_cpu_pct=60,
        critical_cpu_pct=80,
        required_high_cpu_cycles=2,
        custom_epoch=2020,
    )
    assert status == STATUS_ONLINE
    assert alert is None
    assert state["cpu_severity"] == CPU_SEV_CRITICAL
    assert state["consecutive_high_cpu"] == "1"

    # Ciclo 2 sobre crítico (82%) -> DEGRADED_HIGH_LOAD + HIGH_CPU
    status, alert, state = evaluate_router_monitoring_cycle(
        state,
        is_reachable=True,
        cpu_load_pct=82,
        warning_cpu_pct=60,
        critical_cpu_pct=80,
        required_high_cpu_cycles=2,
        custom_epoch=2030,
    )
    assert status == STATUS_DEGRADED
    assert alert == ALERT_HIGH_CPU

    # Histéresis: baja a 78% (>= 75% recovery floor) -> sigue DEGRADED sin flapping ni CPU_RECOVERED
    status, alert, state = evaluate_router_monitoring_cycle(
        state,
        is_reachable=True,
        cpu_load_pct=78,
        warning_cpu_pct=60,
        critical_cpu_pct=80,
        required_high_cpu_cycles=2,
        custom_epoch=2040,
    )
    assert status == STATUS_DEGRADED
    assert alert is None

    # Baja a 74% (< 75% recovery floor) -> regresa a ONLINE y emite CPU_RECOVERED
    status, alert, state = evaluate_router_monitoring_cycle(
        state,
        is_reachable=True,
        cpu_load_pct=74,
        warning_cpu_pct=60,
        critical_cpu_pct=80,
        required_high_cpu_cycles=2,
        custom_epoch=2050,
    )
    assert status == STATUS_ONLINE
    assert alert == ALERT_CPU_RECOVERED
    assert state["cpu_severity"] == CPU_SEV_WARNING

    # Mantenimiento suprime alerta CPU_RECOVERED
    state_maint = get_default_monitor_state(3000)
    state_maint["operational_status"] = STATUS_DEGRADED
    status, alert, _ = evaluate_router_monitoring_cycle(
        state_maint,
        is_reachable=True,
        in_maintenance=True,
        cpu_load_pct=30,
        warning_cpu_pct=75,
        critical_cpu_pct=90,
        required_high_cpu_cycles=4,
        custom_epoch=3010,
    )
    assert status == STATUS_ONLINE
    assert alert is None

    # Caso warning > critical - 5 (ej. warning=88, critical=90 -> recovery_floor = 88)
    state_tight = get_default_monitor_state(4000)
    state_tight["operational_status"] = STATUS_DEGRADED
    status, alert, _ = evaluate_router_monitoring_cycle(
        state_tight,
        is_reachable=True,
        cpu_load_pct=88,
        warning_cpu_pct=88,
        critical_cpu_pct=90,
        required_high_cpu_cycles=2,
        custom_epoch=4010,
    )
    assert status == STATUS_DEGRADED
    assert alert is None

    status, alert, _ = evaluate_router_monitoring_cycle(
        state_tight,
        is_reachable=True,
        cpu_load_pct=87,
        warning_cpu_pct=88,
        critical_cpu_pct=90,
        required_high_cpu_cycles=2,
        custom_epoch=4020,
    )
    assert status == STATUS_ONLINE
    assert alert == ALERT_CPU_RECOVERED


def test_ssl_mismatch_transition() -> None:
    state = get_default_monitor_state(1000)

    # Disparo de SSL Mismatch
    new_status, alert, state = evaluate_router_monitoring_cycle(
        state, is_reachable=True, is_ssl_mismatch=True, custom_epoch=1010
    )
    assert new_status == STATUS_SSL_MISMATCH
    assert alert == ALERT_SSL_MISMATCH
    assert state["last_state_change_epoch"] == "1010"

    # Siguiente ciclo con SSL Mismatch repetido -> no repite alerta
    new_status, alert, state = evaluate_router_monitoring_cycle(
        state, is_reachable=True, is_ssl_mismatch=True, custom_epoch=1020
    )
    assert new_status == STATUS_SSL_MISMATCH
    assert alert is None


@pytest.mark.asyncio
async def test_write_monitoring_state_pipeline() -> None:
    redis = MagicMock()
    pipe = MagicMock()
    pipe.execute = AsyncMock()
    redis.pipeline.return_value = pipe
    state = {"operational_status": "ONLINE"}
    res = await write_monitoring_state_pipeline(redis, "tenant1", "router1", state, 3600)
    assert res is None
    assert redis.pipeline.call_count == 1
    assert pipe.hset.call_args.args == ("rg:tenant1:mon_state:router1",)
    assert pipe.hset.call_args.kwargs == {"mapping": state}
    assert pipe.expire.call_args.args == ("rg:tenant1:mon_state:router1", 3600)
    assert pipe.execute.await_count == 1


def test_compute_cpu_severity_exact_boundaries() -> None:
    """Verifica fronteras exactas de _compute_cpu_severity (== warning_cpu_pct, == critical_cpu_pct y STATUS_DEGRADED)."""
    assert _compute_cpu_severity(74, STATUS_ONLINE, 75, 90) == CPU_SEV_NORMAL
    assert _compute_cpu_severity(75, STATUS_ONLINE, 75, 90) == CPU_SEV_WARNING
    assert _compute_cpu_severity(90, STATUS_ONLINE, 75, 90) == CPU_SEV_CRITICAL
    assert _compute_cpu_severity(10, STATUS_DEGRADED, 75, 90) == CPU_SEV_CRITICAL


def test_process_failure_and_success_cpu_defaults_and_maintenance() -> None:
    """Cubre retornos exactos de _process_failure y defaults/ramas in_maintenance de _process_success_cpu."""
    assert _process_failure(STATUS_ONLINE, 0, False, 5000) == (STATUS_ONLINE, None, 0)
    assert _process_failure(STATUS_ONLINE, 2, False, 5000) == (STATUS_OFFLINE, ALERT_ROUTER_DOWN, 5000)

    # Defaults de _process_success_cpu: in_maintenance=False, warning=75, critical=90, cycles=4
    assert _process_success_cpu(STATUS_ONLINE, 90, 3, 5000) == (STATUS_DEGRADED, ALERT_HIGH_CPU, 4, 5000)
    assert _process_success_cpu(STATUS_ONLINE, 90, 0, 5000) == (STATUS_ONLINE, None, 1, 0)
    assert _process_success_cpu(STATUS_OFFLINE, 90, 0, 5000) == (STATUS_ONLINE, ALERT_ROUTER_UP, 1, 5000)
    assert _process_success_cpu(STATUS_OFFLINE, 90, 0, 5000, in_maintenance=True) == (STATUS_ONLINE, None, 1, 5000)
    assert _process_success_cpu(STATUS_OFFLINE, 10, 0, 5000) == (STATUS_ONLINE, ALERT_ROUTER_UP, 0, 5000)
    assert _process_success_cpu(STATUS_OFFLINE, 10, 0, 5000, in_maintenance=True) == (STATUS_ONLINE, None, 0, 5000)
    assert _process_success_cpu(STATUS_DEGRADED, 85, 4, 5000) == (STATUS_DEGRADED, None, 4, 0)
    assert _process_success_cpu(STATUS_DEGRADED, 75, 4, 5000, critical_cpu_pct=78) == (
        STATUS_DEGRADED,
        None,
        4,
        0,
    )
    assert _process_success_cpu(STATUS_ONLINE, 10, 0, 5000) == (STATUS_ONLINE, None, 0, 0)


def test_evaluate_cycle_full_state_fields_partial_input_and_degraded_severity() -> None:
    """Verifica todos los campos de estado retornados, entrada parcial, SSL repeat y severidad en DEGRADED."""
    # Entrada parcial (sin operational_status, consecutive_failures, last_state_change_epoch) y defaults
    status, alert, state = evaluate_router_monitoring_cycle(
        {"last_cpu_load_pct": "10"},
        is_reachable=True,
        custom_epoch=6000,
    )
    assert status == STATUS_ONLINE
    assert alert is None
    assert state == {
        "operational_status": STATUS_ONLINE,
        "consecutive_failures": "0",
        "consecutive_high_cpu": "0",
        "last_cpu_load_pct": "0",
        "last_free_memory_pct": "100",
        "cpu_warning_pct": "75",
        "cpu_critical_pct": "90",
        "cpu_severity": CPU_SEV_NORMAL,
        "in_maintenance_window": "false",
        "last_state_change_epoch": "6000",
        "last_check_epoch": "6000",
    }

    # CPU exactamente igual a warning_cpu_pct=75 a través de evaluate_router_monitoring_cycle
    _, _, warn_state = evaluate_router_monitoring_cycle(None, is_reachable=True, cpu_load_pct=75, custom_epoch=6010)
    assert warn_state["cpu_severity"] == CPU_SEV_WARNING

    # DEGRADED mantenido por histéresis (86% < 90%) debe mantener cpu_severity == CRITICAL vía new_status
    degraded_state = get_default_monitor_state(7000)
    degraded_state["operational_status"] = STATUS_DEGRADED
    degraded_state["consecutive_high_cpu"] = "4"
    st_deg, al_deg, out_deg = evaluate_router_monitoring_cycle(
        degraded_state,
        is_reachable=True,
        cpu_load_pct=86,
        custom_epoch=7010,
    )
    assert st_deg == STATUS_DEGRADED
    assert al_deg is None
    assert out_deg["cpu_severity"] == CPU_SEV_CRITICAL

    # Fallo de conectividad y SSL mismatch repetido preservan cpu_severity == NORMAL y last_state_change_epoch
    _, _, fail_state = evaluate_router_monitoring_cycle(None, is_reachable=False, custom_epoch=7020)
    assert fail_state["cpu_severity"] == CPU_SEV_NORMAL

    _, al_ssl1, ssl_s1 = evaluate_router_monitoring_cycle(
        None, is_reachable=True, is_ssl_mismatch=True, custom_epoch=8000
    )
    assert al_ssl1 == ALERT_SSL_MISMATCH
    assert ssl_s1["cpu_severity"] == CPU_SEV_NORMAL
    assert ssl_s1["last_state_change_epoch"] == "8000"

    _, al_ssl2, ssl_s2 = evaluate_router_monitoring_cycle(
        ssl_s1, is_reachable=True, is_ssl_mismatch=True, custom_epoch=8010
    )
    assert al_ssl2 is None
    assert ssl_s2["cpu_severity"] == CPU_SEV_NORMAL
    assert ssl_s2["last_state_change_epoch"] == "8000"
