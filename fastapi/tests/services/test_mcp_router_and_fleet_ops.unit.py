# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias directas de capa de servicio y fronteras AST para services/mcp_tools/{router_ops,fleet_ops}."""

import ast
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from src.services.mcp_tools import fleet_ops, router_ops


def test_mcp_tools_package_enforces_zero_api_or_workers_imports() -> None:
    """Invariante arquitectónica: ningún módulo de src/services/mcp_tools/ importa src.api ni src.workers."""
    pkg_dir = Path(__file__).resolve().parents[2] / "src" / "services" / "mcp_tools"
    py_files = sorted(pkg_dir.glob("*.py"))
    assert len(py_files) >= 12
    violations: list[str] = []
    for file_path in py_files:
        tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith(("src.api", "src.workers")):
                        violations.append(f"{file_path.name}:{node.lineno} -> {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module.startswith(("src.api", "src.workers")):
                    violations.append(f"{file_path.name}:{node.lineno} -> {node.module}")
    assert violations == [], f"Acoplamiento prohibido en services/mcp_tools: {violations}"


@pytest.mark.asyncio
async def test_router_ops_live_diag_and_health_with_injected_ports() -> None:
    """Verifica build_live_diag_payload, handle_live_diagnostic y handle_get_router_health aislados."""
    rid = uuid.uuid4()
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uid), "rol": "SERVICE_ACCOUNT", "all_r": True}

    payload = router_ops.build_live_diag_payload(
        "ping",
        "198.51.100.1",
        3,
        {
            "vrf": "main",
            "src_address": "198.51.100.2",
            "interface": "ether1",
            "size": 1472,
            "do_not_fragment": True,
            "ip_version": "ipv4",
        },
    )
    assert payload == {
        "address": "198.51.100.1",
        "count": "3",
        "vrf": "main",
        "src-address": "198.51.100.2",
        "interface": "ether1",
        "size": "1472",
        "do-not-fragment": "yes",
    }

    with pytest.raises(HTTPException) as exc_fam:
        router_ops.validate_ip_family_consistency("2001:db8::1", None, "ipv4")
    assert exc_fam.value.status_code == 422

    fake_client = MagicMock()
    fake_client.get = AsyncMock(
        side_effect=[
            {
                "cpu-load": "14",
                "free-memory": str(256 * 1024 * 1024),
                "total-memory": str(512 * 1024 * 1024),
                "uptime": "3d",
            },
            [{"name": "temperature", "value": "41"}, {"name": "voltage", "value": "24.1"}],
        ]
    )
    fake_client.post = AsyncMock(return_value=[{"seq": "0", "time": "2ms", "sent": "1", "received": "1"}])
    fake_client.close = AsyncMock()
    router_stub = SimpleNamespace(id=rid)
    get_client_fn = AsyncMock(return_value=(router_stub, fake_client))

    health = await router_ops.handle_get_router_health(
        MagicMock(), tid, uid, claims, {"router_id": str(rid)}, get_router_and_client_fn=get_client_fn
    )
    assert health["router_id"] == str(rid)
    assert health["free_memory_mb"] == 256.0
    assert health["temperature_c"] == 41.0
    assert health["voltage_v"] == 24.1

    diag = await router_ops.handle_live_diagnostic(
        MagicMock(),
        tid,
        uid,
        claims,
        {"router_id": str(rid), "tool": "ping", "target": "198.51.100.1", "count": 2},
        get_router_and_client_fn=get_client_fn,
    )
    assert diag["tool"] == "ping"
    assert diag["count"] == 2
    assert fake_client.close.await_count == 2


@pytest.mark.asyncio
async def test_router_ops_config_diff_live_and_backup_paths() -> None:
    """Verifica handle_config_diff y fetch_target_rsc con dependencias inyectadas sin capa api."""
    rid = uuid.uuid4()
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    base_id = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uid), "rol": "SERVICE_ACCOUNT", "all_r": True}

    backup_obj = SimpleNamespace(id=base_id, tenant_id=tid, router_id=rid)
    db = MagicMock()
    db.get = AsyncMock(return_value=backup_obj)

    @asynccontextmanager
    async def _managed(cli: Any) -> Any:
        yield cli

    diff = await router_ops.handle_config_diff(
        db,
        tid,
        uid,
        claims,
        {"router_id": str(rid), "base_backup_id": str(base_id), "target_backup_id": "LIVE"},
        verify_router_perm_fn=AsyncMock(),
        decrypt_backup_rsc_fn=lambda _b, _t: "/system identity set name=old",
        compute_diff_stats_fn=lambda old_l, new_l: (1, 1, [f"-{old_l[0]}", f"+{new_l[0]}"]),
        get_router_and_client_fn=AsyncMock(return_value=(SimpleNamespace(id=rid), MagicMock())),
        managed_client_fn=_managed,
        export_rsc_fn=AsyncMock(return_value="# jan/01/2026\n/system identity set name=new"),
    )
    assert diff["lines_added"] == 1
    assert diff["lines_removed"] == 1
    assert "+/system identity set name=new" in diff["unified_diff"]


@pytest.mark.asyncio
async def test_fleet_ops_delegation_and_local_syslog_degradation() -> None:
    """Verifica delegación inyectada en fleet_ops y degradación controlada cuando /rest/log falla."""
    rid = uuid.uuid4()
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uid), "rol": "SERVICE_ACCOUNT", "all_r": True}

    evt = MagicMock()
    evt.model_dump.return_value = {"severity": "warning", "topic": "system", "message": "link down"}

    res = await fleet_ops.handle_get_recent_syslog(
        MagicMock(),
        tid,
        uid,
        claims,
        {"router_id": str(rid), "limit": 10, "include_router_local_log": True},
        verify_ownership_fn=AsyncMock(),
        verify_router_perm_fn=AsyncMock(),
        get_syslog_fn=AsyncMock(return_value=[evt]),
        get_router_and_client_fn=AsyncMock(side_effect=RuntimeError("offline")),
    )
    assert res["total_events"] == 1
    assert res["router_local_events_count"] == 0
    assert "router_local_log_error" in res

    outage = await fleet_ops.handle_detect_mass_outage(
        MagicMock(),
        tid,
        uid,
        claims,
        {"threshold_onus": 3},
        detect_fiber_cuts_fn=AsyncMock(return_value=[]),
    )
    assert outage == {"total_incidents": 0, "incidents": []}
