# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias para el motor Safe Mode (Dead Man's Switch)."""

from unittest.mock import AsyncMock

import pytest

from src.mikrotik.safemode import (
    SafeModeRollbackTriggeredError,
    build_rollback_command,
    build_scheduler_payload,
    build_script_payload,
    execute_rollback_on_router,
    execute_with_safemode,
    generate_safemode_job_name,
    inject_deadmans_switch,
    remove_deadmans_switch,
    verify_connectivity,
)


def test_generate_safemode_job_name() -> None:
    name1 = generate_safemode_job_name()
    assert name1.startswith("rosgrid-safemode-")
    name2 = generate_safemode_job_name("custom-op")
    assert name2 == "rosgrid-safemode-custom-op"


def test_build_rollback_command() -> None:
    # Set/patch/update con selector RouterOS v7 [find where .id=*1] y filtrado de llaves
    cmd_set = build_rollback_command(
        menu_path="/ip/firewall/filter",
        action="set",
        item_id="*1",
        before_state={".id": "*1", "disabled": True, "comment": "blocked"},
    )
    assert "/ip/firewall/filter/set [find where .id=*1]" in cmd_set
    assert "disabled=yes" in cmd_set
    assert 'comment="blocked"' in cmd_set

    cmd_update = build_rollback_command(
        menu_path="/ip/firewall/filter",
        action="update",
        item_id="*1A",
        before_state={"disabled": False},
    )
    assert cmd_update == "/ip/firewall/filter/set [find where .id=*1A] disabled=no"

    # Create/put con item_id
    cmd_create_id = build_rollback_command(
        menu_path="/interface/vlan",
        action="create",
        item_id="*2",
    )
    assert cmd_create_id == "/interface/vlan/remove [find where .id=*2]"

    # Create/put con comment en before_state
    cmd_create_comment = build_rollback_command(
        menu_path="/interface/vlan",
        action="create",
        before_state={"comment": "my-vlan"},
    )
    assert cmd_create_comment == '/interface/vlan/remove [find comment="my-vlan"]'

    # Create/put sin selector ni allow_noop lanza ValueError; con allow_noop=True retorna :nothing
    with pytest.raises(ValueError, match="allow_noop=False"):
        build_rollback_command(menu_path="/interface/vlan", action="create")
    assert build_rollback_command(menu_path="/interface/vlan", action="create", allow_noop=True) == ":nothing"

    # Delete
    cmd_delete = build_rollback_command(
        menu_path="/ip/address",
        action="delete",
        item_id="*3",
    )
    assert cmd_delete == "/ip/address/set [find where .id=*3] disabled=no"

    # Unknown sin allow_noop lanza ValueError; con allow_noop=True retorna :nothing
    with pytest.raises(ValueError, match="allow_noop=False"):
        build_rollback_command("/menu", "unknown")
    assert build_rollback_command("/menu", "unknown", allow_noop=True) == ":nothing"


def test_build_script_payload() -> None:
    payload = build_script_payload(
        job_name="rosgrid-safemode-test",
        rollback_cli="/ip/address/remove [find where .id=*1]",
    )
    assert payload["name"] == "rosgrid-safemode-test"
    assert payload["comment"] == "ROSGRID_DEADMAN_SWITCH_AUTO_ROLLBACK"
    assert "/ip/address/remove" in payload["source"]
    assert 'scheduler/remove [find name="rosgrid-safemode-test"]' in payload["source"]
    assert 'script/remove [find name="rosgrid-safemode-test"]' in payload["source"]


def test_build_scheduler_payload() -> None:
    from datetime import datetime

    payload = build_scheduler_payload(
        job_name="rosgrid-safemode-test",
        rollback_cli="/ip/address/remove [find where .id=*1]",
        interval_seconds=60,
        router_now=datetime(2026, 11, 28, 14, 0, 0),
    )
    assert payload["name"] == "rosgrid-safemode-test"
    assert payload["start-date"] == "2026-11-28"
    assert payload["start-time"] == "14:01:00"
    assert payload["interval"] == "00:00:00"
    assert "on-event" in payload
    assert "/system/script/run" in payload["on-event"]
    assert "/ip/address/remove" in payload["on-event"]
    assert "rosgrid-safemode-test" in payload["on-event"]


@pytest.mark.asyncio
async def test_inject_deadmans_switch() -> None:
    client = AsyncMock()
    client.get = AsyncMock(return_value={"date": "2026-11-28", "time": "10:00:00"})
    job_name = await inject_deadmans_switch(
        client=client,
        rollback_cli="/ip/address/remove [find where .id=*1]",
        interval_seconds=30,
        job_name="my-job",
    )
    assert job_name == "my-job"
    client.get.assert_awaited_once_with("/system/clock")
    # Debe haber inyectado script y scheduler
    assert client.put.await_count == 2
    call_args_list = client.put.await_args_list
    assert call_args_list[0][0][0] == "/system/script"
    assert call_args_list[0][1]["json_data"]["name"] == "my-job"
    assert call_args_list[1][0][0] == "/system/scheduler"
    assert call_args_list[1][1]["json_data"]["name"] == "my-job"
    assert call_args_list[1][1]["json_data"]["start-date"] == "2026-11-28"
    assert call_args_list[1][1]["json_data"]["start-time"] == "10:00:30"
    assert call_args_list[1][1]["json_data"]["interval"] == "00:00:00"


@pytest.mark.asyncio
async def test_verify_connectivity_success_and_failure() -> None:
    client = AsyncMock()
    # Success on first attempt
    client.get.return_value = {"name": "Router01"}
    assert await verify_connectivity(client, max_retries=2, retry_delay=0.01) is True

    # Failure all attempts
    client.get.side_effect = Exception("Connection lost")
    assert await verify_connectivity(client, max_retries=2, retry_delay=0.01) is False


@pytest.mark.asyncio
async def test_remove_deadmans_switch() -> None:
    client = AsyncMock()
    # Para /system/scheduler y luego /system/script
    client.get.side_effect = [
        [{".id": "*sched1", "name": "my-job"}],
        [{".id": "*script1", "name": "my-job"}],
    ]
    assert await remove_deadmans_switch(client, "my-job") is True
    assert client.delete.await_count == 2
    client.delete.assert_any_await("/system/scheduler/*sched1")
    client.delete.assert_any_await("/system/script/*script1")

    # Not found case
    client.get.side_effect = [[], []]
    assert await remove_deadmans_switch(client, "not-found") is False


@pytest.mark.asyncio
async def test_execute_rollback_on_router_patch() -> None:
    client = AsyncMock()
    client.get.side_effect = [[], []]  # Para remove_deadmans_switch
    result = await execute_rollback_on_router(
        client=client,
        job_name="test-rollback",
        menu="/ip/firewall/filter",
        action="patch",
        item_id="*rule1",
        before_state={"disabled": False, "comment": "old rule"},
        mutated_keys=["disabled"],
    )
    assert result is True
    client.patch.assert_awaited_once_with(
        "/ip/firewall/filter/*rule1",
        json_data={"disabled": False},
    )


@pytest.mark.asyncio
async def test_execute_rollback_on_router_delete() -> None:
    client = AsyncMock()
    client.get.side_effect = [[], []]
    result = await execute_rollback_on_router(
        client=client,
        job_name="test-rollback-del",
        menu="/interface/vlan",
        action="create",
        item_id="*vlan1",
        before_state=None,
    )
    assert result is True
    client.delete.assert_any_await("/interface/vlan/*vlan1")


@pytest.mark.asyncio
async def test_execute_rollback_on_router_fallback_script() -> None:
    client = AsyncMock()
    client.patch.side_effect = Exception("Patch failed")
    client.get.side_effect = [[], []]
    result = await execute_rollback_on_router(
        client=client,
        job_name="test-rollback-fallback",
        menu="/ip/firewall/filter",
        action="patch",
        item_id="*rule1",
        before_state={"disabled": False},
    )
    assert result is True
    client.post.assert_awaited_once_with(
        "/system/script/run",
        json_data={".id": "test-rollback-fallback"},
    )


@pytest.mark.asyncio
async def test_execute_with_safemode_success() -> None:
    client = AsyncMock()
    client.get.side_effect = [
        {"date": "2026-11-28", "time": "21:00:00"},  # inject_deadmans_switch (/system/clock)
        {"name": "AliveRouter"},  # verify_connectivity
        [{".id": "*sched1", "name": "rosgrid-safemode-1"}],  # scheduler
        [{".id": "*script1", "name": "rosgrid-safemode-1"}],  # script
    ]
    client.put.return_value = {".id": "*item1"}

    async def sample_mutation() -> str:
        return "MUTATION_DONE"

    result = await execute_with_safemode(
        client=client,
        rollback_cli="/interface/set ether1 disabled=no",
        operation_fn=sample_mutation,
        job_name="rosgrid-safemode-1",
        keep_alive_for_confirmation=False,
    )
    assert result == "MUTATION_DONE"
    assert client.delete.await_count == 2


@pytest.mark.asyncio
async def test_execute_with_safemode_keep_alive() -> None:
    client = AsyncMock()
    client.get.return_value = {"name": "AliveRouter"}  # verify_connectivity
    client.put.return_value = {".id": "*item1"}

    async def sample_mutation() -> str:
        return "MUTATION_HELD"

    result = await execute_with_safemode(
        client=client,
        rollback_cli="/interface/set ether1 disabled=no",
        operation_fn=sample_mutation,
        job_name="rosgrid-safemode-keep",
        keep_alive_for_confirmation=True,
    )
    assert result == "MUTATION_HELD"
    # Al mantener vivo para confirmación, client.delete NO debe ser llamado
    client.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_execute_with_safemode_loss_of_connectivity() -> None:
    client = AsyncMock()
    # verify_connectivity fails
    client.get.side_effect = Exception("Network down")

    async def suicidal_mutation() -> None:
        pass

    with pytest.raises(SafeModeRollbackTriggeredError) as exc_info:
        await execute_with_safemode(
            client=client,
            rollback_cli="/interface/set ether1 disabled=no",
            operation_fn=suicidal_mutation,
            interval_seconds=60,
            job_name="rosgrid-safemode-loss",
        )
    assert "rosgrid-safemode-loss" in str(exc_info.value)


@pytest.mark.asyncio
async def test_safemode_three_phase_temporal_lifecycle_and_rollback() -> None:
    """Certifica las 3 fases temporales de Safe Mode (60s): (1) Inyección, (2) Ventana Activa en Espera, (3) Confirmación o Reversión."""
    client = AsyncMock()
    client.get.return_value = {"name": "Core-BNG"}
    client.put.return_value = {".id": "*sched99"}

    # Fase 1 y Fase 2: Se inyecta el Dead Man's Switch y se mantiene activo durante la ventana de 60s
    res = await execute_with_safemode(
        client=client,
        rollback_cli='/ip/address/set [find address="10.250.3.8/24"] disabled=no',
        operation_fn=AsyncMock(return_value={"status": "APPLIED_IN_SAFEMODE"}),
        interval_seconds=60,
        job_name="rosgrid-sm-3phase",
        keep_alive_for_confirmation=True,
    )
    assert res == {"status": "APPLIED_IN_SAFEMODE"}
    client.delete.assert_not_awaited()

    # Fase 3a (Reversión explícita dentro o al vencer la ventana): restaura el estado previo y limpia scheduler
    client.get.side_effect = [
        [{".id": "*sched99", "name": "rosgrid-sm-3phase"}],
        [{".id": "*script99", "name": "rosgrid-sm-3phase"}],
    ]
    reverted = await execute_rollback_on_router(
        client=client,
        job_name="rosgrid-sm-3phase",
        menu="/ip/address",
        action="patch",
        item_id="*addr1",
        before_state={"disabled": False},
        mutated_keys=["disabled"],
    )
    assert reverted is True
    client.patch.assert_awaited_once_with("/ip/address/*addr1", json_data={"disabled": False})
    assert client.delete.await_count == 2


def test_safemode_anti_injection_escaping_and_single_execution_scheduler() -> None:
    """Certifica escape contra inyección $[comando] en RouterOS Scripting y ejecución única en scheduler."""
    cmd_injected = build_rollback_command(
        menu_path="/ip/address",
        action="patch",
        item_id='*1"] ; :put $[/system/identity/print]',
        before_state={"comment": 'x"$[/user/add]?\r\nline2'},
        mutated_keys=["comment"],
    )
    assert "$[" not in cmd_injected.replace(r"\$[", "")
    assert r"\$" in cmd_injected
    assert r"\?" in cmd_injected
    assert r"\]" in cmd_injected
    assert "\r" not in cmd_injected and "\n" not in cmd_injected

    cmd_create_injected = build_rollback_command(
        menu_path="/interface/vlan",
        action="create",
        before_state={"name": 'vlan1"]$[/quit]'},
    )
    assert r'name="vlan1\"\]\$[/quit\]"' in cmd_create_injected

    sched = build_scheduler_payload(
        job_name="rosgrid-sm-once",
        interval_seconds=60,
        rollback_cli="/ip/address/set [find where .id=*1] disabled=no",
    )
    on_event = sched["on-event"]
    assert on_event.count("/ip/address/set [find where .id=*1] disabled=no") == 1
    assert ':do { /system/script/run [find name="rosgrid-sm-once"] } on-error={' in on_event
