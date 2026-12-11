# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias para el motor Safe Mode (Dead Man's Switch)."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

from src.mikrotik.safemode import (
    SafeModeRollbackTriggeredError,
    _build_set_command,
    _escape_ros_selector_val,
    _extract_writable_pairs,
    _format_cli_val,
    _format_id_selector,
    _format_selector_scalar,
    _normalize_ros_key,
    _parse_ros_clock,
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
    assert r'name="vlan1\"\]\$\[/quit\]"' in cmd_create_injected

    sched = build_scheduler_payload(
        job_name="rosgrid-sm-once",
        interval_seconds=60,
        rollback_cli="/ip/address/set [find where .id=*1] disabled=no",
    )
    on_event = sched["on-event"]
    assert on_event.count("/ip/address/set [find where .id=*1] disabled=no") == 1
    assert ':do { /system/script/run [find name="rosgrid-sm-once"] } on-error={' in on_event


def test_safemode_cli_escaping_selectors_and_readonly_filtering() -> None:
    """Cubre _format_cli_val, _escape_ros_selector_val, _format_selector_scalar, _extract_writable_pairs y _build_set_command."""
    assert _normalize_ros_key("dst_address") == "dst-address"
    assert _format_cli_val("false") == "no"
    assert _format_cli_val("FALSE") == "no"
    assert _format_cli_val("true") == "yes"
    assert _format_cli_val(False) == "no"
    assert _format_cli_val(True) == "yes"
    assert _format_cli_val('a\\b"c$d?e\rf\ng') == '"a\\\\b\\"c\\$d\\?e f g"'

    assert _escape_ros_selector_val('a\\b"c$d?e]f\rg\nh') == 'a\\\\b\\"c\\$d\\?e\\]f g h'
    assert _format_selector_scalar(True) == "yes"
    assert _format_selector_scalar(False) == "no"
    assert _format_selector_scalar(42) == "42"
    assert _format_id_selector("*bad id") == '[find where .id="*bad id"]'

    # _extract_writable_pairs filtra readonly, valores None y respeta mutated_keys sin break prematuro
    pairs = _extract_writable_pairs(
        {
            ".id": "*1",
            "rx_byte": 100,
            "mac-address": "AA:BB:CC:DD:EE:FF",
            "ignored_key": "skip",
            "none_key": None,
            "disabled": False,
            "comment": "keep",
        },
        mutated_keys=["rx_byte", "none_key", "disabled", "comment"],
    )
    assert pairs == ["disabled=no", 'comment="keep"']

    # _build_set_command con mutated_keys únicamente de solo lectura debe devolver :nothing
    assert (
        _build_set_command(
            "interface/ethernet",
            "*1",
            {"mac-address": "AA:BB:CC:DD:EE:FF", "comment": "wan"},
            mutated_keys=["mac-address"],
        )
        == ":nothing"
    )
    # _build_set_command fallback cuando before_state no contiene la clave modificada (pero sí writable)
    assert (
        _build_set_command(
            "ip/address",
            None,
            {".id": "*1", "rx-byte": "100"},
            mutated_keys=["comment"],
        )
        == '/ip/address/set comment=""'
    )


def test_build_rollback_command_actions_selectors_and_delete_recreate() -> None:
    """Cubre modify/put/add/remove, mutated_keys, selectores discriminantes (<=4) y genéricos (<=3)."""
    cmd_mod = build_rollback_command(
        menu_path="ip/address",
        action="modify",
        item_id="*5",
        before_state={"address": "10.0.0.1/24", "comment": "old"},
        mutated_keys=["comment"],
    )
    assert cmd_mod == '/ip/address/set [find where .id=*5] comment="old"'

    assert (
        build_rollback_command("/interface/vlan", "put", item_id="*8") == "/interface/vlan/remove [find where .id=*8]"
    )
    assert (
        build_rollback_command("/interface/vlan", "add", item_id="*9") == "/interface/vlan/remove [find where .id=*9]"
    )

    # Create sin name/comment usa hasta 4 claves discriminantes (incluyendo booleano False -> "no")
    cmd_disc = build_rollback_command(
        "/ip/firewall/filter",
        "create",
        before_state={
            "chain": "input",
            "action": "drop",
            "dst-address": "1.1.1.1",
            "src-address": "2.2.2.2",
            "protocol": "tcp",
            "empty": "",
            "missing": None,
        },
    )
    assert (
        cmd_disc
        == '/ip/firewall/filter/remove [find chain="input" action="drop" dst-address="1.1.1.1" src-address="2.2.2.2"]'
    )

    # Create con claves no discriminantes filtra readonly y limita a 3
    cmd_generic = build_rollback_command(
        "/system/note",
        "create",
        before_state={
            ".id": "*1",
            "rx-byte": "10",
            "disabled": False,
            "k1": "v1",
            "k2": "v2",
            "k3": "v3",
        },
    )
    assert cmd_generic == '/system/note/remove [find disabled="no" k1="v1" k2="v2"]'

    # Delete con before_state reconstruye /add filtrando readonly
    cmd_del_state = build_rollback_command(
        "/ip/address",
        "remove",
        item_id="*3",
        before_state={".id": "*3", "rx-byte": 10, "address": "10.0.0.2/24", "disabled": False},
    )
    assert cmd_del_state == '/ip/address/add address="10.0.0.2/24" disabled=no'
    assert build_rollback_command("/ip/address", "remove", item_id=None, allow_noop=True) == ":nothing"


def test_parse_ros_clock_and_build_scheduler_payload_defaults() -> None:
    """Cubre _parse_ros_clock (lista, vacíos) y defaults de build_scheduler_payload."""
    assert _parse_ros_clock([{"date": "2026-11-29", "time": "12:00:00"}]) == datetime(2026, 11, 29, 12, 0, 0)
    assert _parse_ros_clock({"date": "", "time": "12:00:00"}) is None
    assert _parse_ros_clock({"date": "2026-11-29", "time": ""}) is None
    assert _parse_ros_clock("invalid") is None

    # interval_seconds=1 debe respetarse con max(1, ...) (no max(2, ...))
    p_1s = build_scheduler_payload(
        "job-1s",
        "/cmd",
        interval_seconds=1,
        router_now=datetime(2026, 11, 29, 10, 0, 0),
    )
    assert p_1s["start-time"] == "10:00:01"
    assert p_1s["comment"] == "ROSGRID_DEADMAN_SWITCH_AUTO_ROLLBACK"

    # Default interval_seconds=60 y datetime.now(UTC) cuando router_now=None
    fixed_now = datetime(2026, 11, 29, 15, 0, 0, tzinfo=UTC)
    with patch("src.mikrotik.safemode.datetime") as mock_dt:
        mock_dt.now.return_value = fixed_now
        p_def = build_scheduler_payload("job-def", "/cmd")
    mock_dt.now.assert_called_once_with(UTC)
    assert p_def["start-date"] == "2026-11-29"
    assert p_def["start-time"] == "15:01:00"


@pytest.mark.asyncio
async def test_verify_connectivity_default_retries_and_delay() -> None:
    """Verifica default max_retries=3 (no 4 ni rango 0..3) y retry_delay=2.0."""
    client = AsyncMock()
    client.get.side_effect = [Exception("err1"), Exception("err2"), {"name": "RouterOK"}]
    with patch("src.mikrotik.safemode.asyncio.sleep", AsyncMock()) as mock_sleep:
        assert await verify_connectivity(client) is True
    assert client.get.await_count == 3
    assert mock_sleep.await_count == 2
    mock_sleep.assert_any_await(2.0)

    client_fail = AsyncMock()
    client_fail.get.side_effect = Exception("down")
    with patch("src.mikrotik.safemode.asyncio.sleep", AsyncMock()) as mock_sleep_fail:
        assert await verify_connectivity(client_fail) is False
    assert client_fail.get.await_count == 3
    assert mock_sleep_fail.await_count == 2


@pytest.mark.asyncio
async def test_execute_rollback_on_router_all_actions_and_readonly_filter() -> None:
    """Cubre set/modify/update/update_singleton (con y sin item_id), put/add y delete/remove con recreate."""
    for act in ("set", "modify", "update", "update_singleton"):
        client = AsyncMock()
        client.get.side_effect = [[], []]
        ok = await execute_rollback_on_router(
            client=client,
            job_name="job-act",
            menu="/ip/dns",
            action=act,
            item_id=None,
            before_state={"rx-byte": 10, "servers": "1.1.1.1"},
            mutated_keys=["rx-byte", "servers"],
        )
        assert ok is True
        client.post.assert_awaited_once_with("/ip/dns/set", json_data={"servers": "1.1.1.1"})
        client.patch.assert_not_awaited()

    for act_create in ("put", "add"):
        client_c = AsyncMock()
        client_c.get.side_effect = [[], []]
        ok_c = await execute_rollback_on_router(
            client=client_c,
            job_name="job-create",
            menu="/ip/pool",
            action=act_create,
            item_id="*p1",
            before_state=None,
        )
        assert ok_c is True
        client_c.delete.assert_awaited_once_with("/ip/pool/*p1")

    for act_del in ("delete", "remove"):
        client_d = AsyncMock()
        client_d.get.side_effect = [[], []]
        ok_d = await execute_rollback_on_router(
            client=client_d,
            job_name="job-del",
            menu="/ip/address",
            action=act_del,
            item_id="*a1",
            before_state={
                ".id": "*a1",
                "rx-byte": 99,
                "disabled": False,
                "comment": None,
                "dst_address": "10.0.0.0/24",
            },
        )
        assert ok_d is True
        client_d.put.assert_awaited_once_with(
            "/ip/address",
            json_data={"disabled": False, "dst-address": "10.0.0.0/24"},
        )

    # Acción desconocida con before_state debe hacer fallback a /system/script/run (no entrar a set/delete)
    client_unk = AsyncMock()
    client_unk.get.side_effect = [[], []]
    client_unk.post.side_effect = Exception("script already ran")
    ok_unk = await execute_rollback_on_router(
        client=client_unk,
        job_name="job-unk",
        menu="/ip/address",
        action="noop",
        item_id=None,
        before_state={"disabled": False},
    )
    assert ok_unk is False
    client_unk.patch.assert_not_awaited()
    client_unk.put.assert_not_awaited()
    client_unk.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_execute_with_safemode_defaults_and_interval_error() -> None:
    """Verifica defaults interval_seconds=60, keep_alive=False, rollback_cli y error con interval_seconds."""
    fixed_now = datetime(2026, 11, 29, 20, 0, 0, tzinfo=UTC)
    client = AsyncMock()
    client.get.side_effect = [
        Exception("clock unavailable"),
        {"name": "Alive"},
        [{".id": "*s1", "name": "job-def-sm"}],
        [{".id": "*sc1", "name": "job-def-sm"}],
    ]

    with patch("src.mikrotik.safemode.datetime") as mock_dt:
        mock_dt.now.return_value = fixed_now
        res = await execute_with_safemode(
            client=client,
            rollback_cli="/ip/address/set [find where .id=*1] disabled=no",
            operation_fn=AsyncMock(return_value="OK"),
            job_name="job-def-sm",
        )
    assert res == "OK"
    script_payload = client.put.await_args_list[0].kwargs["json_data"]
    sched_payload = client.put.await_args_list[1].kwargs["json_data"]
    assert "/ip/address/set [find where .id=*1] disabled=no" in script_payload["source"]
    assert sched_payload["start-time"] == "20:01:00"
    assert client.delete.await_count == 2

    # Error de conexión en operation_fn debe propagar interval_seconds en SafeModeRollbackTriggeredError
    client_conn = AsyncMock()
    client_conn.get.return_value = {"date": "2026-11-29", "time": "20:00:00"}

    async def drop_conn() -> None:
        raise TimeoutError("router dropped")

    with pytest.raises(SafeModeRollbackTriggeredError) as exc_info:
        await execute_with_safemode(
            client=client_conn,
            rollback_cli="/cmd",
            operation_fn=drop_conn,
            interval_seconds=60,
            job_name="job-conn",
        )
    assert exc_info.value.interval_seconds == 60
    assert "60s" in str(exc_info.value)

    # Error no de conectividad limpia el deadman switch y re-lanza
    client_err = AsyncMock()
    client_err.get.side_effect = [
        {"date": "2026-11-29", "time": "20:00:00"},
        [{".id": "*s2", "name": "job-val"}],
        [],
    ]

    async def bad_op() -> None:
        raise ValueError("bad input")

    with pytest.raises(ValueError, match="bad input"):
        await execute_with_safemode(
            client=client_err,
            rollback_cli="/cmd",
            operation_fn=bad_op,
            job_name="job-val",
        )
    client_err.delete.assert_awaited_once_with("/system/scheduler/*s2")
