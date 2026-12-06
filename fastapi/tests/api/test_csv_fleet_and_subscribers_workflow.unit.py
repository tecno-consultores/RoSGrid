# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias encadenadas del flujo de importación masiva de 2 CSV (routers + clientes)
y validación de esquema contra los archivos locales en ``local-test-data/`` cuando estén montados."""

from __future__ import annotations

import csv
import importlib.util
import io
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from src.api.v1.auth import create_jwt_access_token
from src.db.session import get_tenant_db_session
from src.main import app
from src.models.core import SystemRoleEnum, Tenant, TenantStatusEnum
from src.models.inventory import (
    Router,
    RouterCredentialsVault,
    RouterTag,
    TenantCustomRole,
)
from src.models.ipam import OpticalBox, SubscriberDevice
from tests.conftest import FakeAsyncRedis, make_asserting_audit_mock

SYNTHETIC_ROUTERS_CSV = (
    "display_name,ip_address,api_port,ros_username,ros_password,network_role,serial_number,latitude,longitude,tags\r\n"
    "r1,198.51.100.41,443,rosgrid_agent,fake-csv-router-pass-01!,EDGE_BGP,SYNTH4011001,10.232347,-67.879893,core;zona-norte\r\n"
    "r2,198.51.100.42,443,rosgrid_agent,fake-csv-router-pass-02!,core,SYNTH4011002,10.231808,-67.878387,Zona-sur\r\n"
    "r3,198.51.100.43,443,rosgrid_agent,fake-csv-router-pass-03!,L1,SYNTH4011003,10.230144,-67.878108,anexo\r\n"
    "r4,198.51.100.44,443,rosgrid_agent,fake-csv-router-pass-04!,L2,SYNTH4011004,10.228970,-67.879516,l2\r\n"
    "r5,198.51.100.45,443,rosgrid_agent,fake-csv-router-pass-05!,L3,SYNTH4011005,10.227993,-67.881118,l3\r\n"
    "r6,198.51.100.46,443,rosgrid_agent,fake-csv-router-pass-06!,L4,SYNTH4011006,10.227732,-67.882969,l4\r\n"
    "caps1,198.51.100.40,443,rosgrid_agent,fake-csv-router-pass-07!,caps,SYNTH4011007,10.230878,-67.883650,caps1\r\n"
)

SYNTHETIC_CLIENTES_CSV = (
    "endpoint_identifier,onu_serial_number,onu_mac_address,assigned_ipv4,"
    "router_name,optical_box_name,box_port_number,latitude,longitude,service_status\r\n"
    "CLI-FTTH-001,SYNTHONU0001,02:00:5E:10:00:01,100.64.10.15,r1,NAP-NORTE-01,1,10.232085,-67.879866,ACTIVE\r\n"
    "CLI-FTTH-002,SYNTHONU0002,02:00:5E:10:00:02,100.64.10.16,r1,NAP-NORTE-01,2,10.232170,-67.879372,ACTIVE\r\n"
)


class _MockScalars:
    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def all(self) -> list[Any]:
        return list(self._items)


class _MockResult:
    def __init__(self, items: list[Any] | None = None, scalar_val: Any = None) -> None:
        self._items = list(items) if items is not None else []
        self._scalar_val = scalar_val

    def scalars(self) -> _MockScalars:
        return _MockScalars(self._items)

    def scalar(self) -> Any:
        if self._scalar_val is not None:
            return self._scalar_val
        return self._items[0] if self._items else 0

    def scalar_one_or_none(self) -> Any:
        return self._items[0] if self._items else None

    def all(self) -> list[Any]:
        return list(self._items)


class _ChainedCsvDbSession:
    """Sesión en memoria fiel para probar el encadenamiento routers.csv -> clientes.csv."""

    def __init__(self, tenant_id: uuid.UUID, max_routers_quota: int = 50) -> None:
        self.tenant_id = tenant_id
        self.tenant = Tenant(
            id=tenant_id,
            slug="csv-workflow-isp",
            name="CSV Workflow ISP",
            status=TenantStatusEnum.ACTIVE,
            max_routers_quota=max_routers_quota,
            max_users_quota=25,
        )
        self.routers: list[Router] = []
        self.router_tags: list[RouterTag] = []
        self.vaults: list[RouterCredentialsVault] = []
        self.custom_roles: list[TenantCustomRole] = []
        self.optical_boxes: list[OpticalBox] = []
        self.subscribers: list[SubscriberDevice] = []
        self.commit_count = 0

    def add(self, obj: Any) -> None:
        now = datetime.now(UTC)
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        if hasattr(obj, "created_at") and getattr(obj, "created_at", None) is None:
            obj.created_at = now
        if hasattr(obj, "updated_at") and getattr(obj, "updated_at", None) is None:
            obj.updated_at = now
        if isinstance(obj, Router):
            self.routers.append(obj)
        elif isinstance(obj, RouterTag):
            self.router_tags.append(obj)
        elif isinstance(obj, RouterCredentialsVault):
            self.vaults.append(obj)
        elif isinstance(obj, TenantCustomRole):
            self.custom_roles.append(obj)
        elif isinstance(obj, OpticalBox):
            self.optical_boxes.append(obj)
        elif isinstance(obj, SubscriberDevice):
            self.subscribers.append(obj)

    async def get(self, model: type[Any], ident: Any) -> Any:
        if model is Tenant and ident == self.tenant_id:
            return self.tenant
        return None

    async def execute(self, stmt: Any, *_args: Any, **_kwargs: Any) -> _MockResult:
        sql = str(stmt).lower()
        if "count(" in sql and "routers" in sql:
            return _MockResult(scalar_val=len(self.routers))
        if "tenant_custom_roles" in sql:
            return _MockResult(items=[r.role_name for r in self.custom_roles])
        if "routers.serial_number" in sql and "routers.id" not in sql:
            return _MockResult(items=[r.serial_number for r in self.routers if r.serial_number])
        if "from optical_boxes" in sql:
            return _MockResult(items=self.optical_boxes)
        if "from subscriber_devices" in sql:
            return _MockResult(items=self.subscribers)
        if "from ipam_addresses" in sql:
            return _MockResult(items=[])
        if "from routers" in sql:
            return _MockResult(items=self.routers)
        return _MockResult(items=[])

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.commit_count += 1

    async def rollback(self) -> None:
        return None


async def _register_session_headers(
    fake_redis: FakeAsyncRedis,
    tenant_id: uuid.UUID,
    role: SystemRoleEnum = SystemRoleEnum.TENANT_ADMIN,
    username: str = "admin_csv_workflow",
) -> dict[str, str]:
    user_id = uuid.uuid4()
    sid = f"sess-csv-{uuid.uuid4().hex[:8]}"
    await fake_redis.hset(
        f"rg:{tenant_id}:sess:{sid}",
        mapping={
            "user_id": str(user_id),
            "username": username,
            "role": role.value,
            "is_active": "1",
        },
    )
    token = create_jwt_access_token(
        user_id=str(user_id),
        tenant_id=str(tenant_id),
        tenant_slug="csv-workflow-isp",
        session_id=sid,
        role=role.value,
        all_routers=True,
        preferred_username=username,
    )
    return {"Authorization": f"Bearer {token}"}


def _resolve_repo_root() -> Path | None:
    for candidate in (Path(__file__).resolve().parents[3], Path("/workspace")):
        if (candidate / "scripts" / "validar-flota-csv-completa.py").is_file():
            return candidate
    return None


def _load_live_validator_module() -> ModuleType:
    repo_root = _resolve_repo_root()
    assert repo_root is not None, "No se localizó scripts/validar-flota-csv-completa.py"
    script_path = repo_root / "scripts" / "validar-flota-csv-completa.py"
    spec = importlib.util.spec_from_file_location("validar_flota_csv_completa", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["validar_flota_csv_completa"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.asyncio
async def test_chained_routers_and_clientes_csv_dry_run_commit_and_duplicate_guards(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
) -> None:
    """Valida el flujo completo routers.csv (7 equipos multi-rol) -> clientes.csv (2 ONUs + NAP auto-creada)."""
    tid = uuid.uuid4()
    headers = await _register_session_headers(fake_redis, tid)
    db = _ChainedCsvDbSession(tid)
    audit_calls: list[dict[str, Any]] = []
    audit_validator = make_asserting_audit_mock()

    async def _capture_audit(**kwargs: Any) -> Any:
        audit_calls.append(dict(kwargs))
        return await audit_validator(**kwargs)

    app.dependency_overrides[get_tenant_db_session] = lambda: db
    try:
        with (
            patch("src.api.v1.inventory.write_audit_log", side_effect=_capture_audit),
            patch("src.api.v1.subscribers.write_audit_log", side_effect=_capture_audit),
            patch("src.api.v1.inventory.perform_discovery", new=AsyncMock(return_value=True)),
        ):
            # 1. Dry-Run de routers.csv (7 filas, roles personalizados y etiquetas con ';')
            r_dry = await async_client.post(
                "/api/v1/inventory/import-csv/dry-run",
                files={"file": ("routers.csv", SYNTHETIC_ROUTERS_CSV.encode("utf-8"), "text/csv")},
                headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert r_dry.status_code == 200, r_dry.text
            r_dry_body = r_dry.json()
            assert r_dry_body["total_rows"] == 7
            assert r_dry_body["valid_rows_count"] == 7
            assert r_dry_body["invalid_rows_count"] == 0
            assert r_dry_body["can_proceed"] is True

            registered_custom_roles = {r.role_name for r in db.custom_roles}
            assert registered_custom_roles == {"L1", "L2", "L3", "L4", "CAPS"}

            # 2. Commit multipart de routers.csv
            r_commit = await async_client.post(
                "/api/v1/inventory/import-csv/commit",
                files={"file": ("routers.csv", SYNTHETIC_ROUTERS_CSV.encode("utf-8"), "text/csv")},
                headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert r_commit.status_code == 200, r_commit.text
            r_commit_body = r_commit.json()
            assert r_commit_body["imported_count"] == 7
            assert len(r_commit_body["created_router_ids"]) == 7
            assert len(db.routers) == 7
            assert len(db.vaults) == 7

            r1_obj = next(r for r in db.routers if r.display_name == "r1")
            r1_tags = {t.tag_name for t in db.router_tags if t.router_id == r1_obj.id}
            assert r1_tags == {"core", "zona-norte"}

            # 3. Re-importar routers.csv en dry-run debe detectar los 7 seriales duplicados
            r_dup = await async_client.post(
                "/api/v1/inventory/import-csv/dry-run",
                files={"file": ("routers.csv", SYNTHETIC_ROUTERS_CSV.encode("utf-8"), "text/csv")},
                headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert r_dup.status_code == 200
            assert r_dup.json()["can_proceed"] is False
            assert r_dup.json()["invalid_rows_count"] == 7

            # 4. Dry-Run de clientes.csv resolviendo router_name='r1' recién importado
            c_dry = await async_client.post(
                "/api/v1/subscriber-devices/import-csv/dry-run",
                files={"file": ("clientes.csv", SYNTHETIC_CLIENTES_CSV.encode("utf-8"), "text/csv")},
                headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert c_dry.status_code == 200, c_dry.text
            c_dry_body = c_dry.json()
            assert c_dry_body["total_rows"] == 2
            assert c_dry_body["valid_rows_count"] == 2
            assert c_dry_body["invalid_rows_count"] == 0
            assert c_dry_body["can_proceed"] is True

            # 5. Commit multipart de clientes.csv: auto-crea caja NAP-NORTE-01 y enlaza puertos 1 y 2
            c_commit = await async_client.post(
                "/api/v1/subscriber-devices/import-csv/commit",
                files={"file": ("clientes.csv", SYNTHETIC_CLIENTES_CSV.encode("utf-8"), "text/csv")},
                headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert c_commit.status_code == 200, c_commit.text
            c_commit_body = c_commit.json()
            assert c_commit_body["imported_count"] == 2
            assert len(c_commit_body["created_ids"]) == 2
            assert len(db.optical_boxes) == 1
            assert db.optical_boxes[0].box_code == "NAP-NORTE-01"
            assert db.optical_boxes[0].router_id == r1_obj.id
            assert len(db.subscribers) == 2
            assert {s.endpoint_identifier for s in db.subscribers} == {"CLI-FTTH-001", "CLI-FTTH-002"}
            assert {s.optical_box_port for s in db.subscribers} == {1, 2}
            assert all(s.optical_box_id == db.optical_boxes[0].id for s in db.subscribers)

            # 6. Re-importar clientes.csv debe bloquear duplicados (dry-run can_proceed=False y JSON commit 409)
            c_dup_dry = await async_client.post(
                "/api/v1/subscriber-devices/import-csv/dry-run",
                files={"file": ("clientes.csv", SYNTHETIC_CLIENTES_CSV.encode("utf-8"), "text/csv")},
                headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert c_dup_dry.status_code == 200
            assert c_dup_dry.json()["can_proceed"] is False
            assert c_dup_dry.json()["invalid_rows_count"] == 2

            c_dup_commit = await async_client.post(
                "/api/v1/subscriber-devices/import-csv/commit",
                json={"rows": c_dry_body["rows"]},
                headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert c_dup_commit.status_code == 409

            # 7. Verificación semántica Anti-Silo de auditoría WORM
            assert len(audit_calls) == 2
            assert audit_calls[0]["event_category"] == "INVENTORY"
            assert audit_calls[0]["event_action"] == "ROUTER_IMPORT_CSV_COMMITTED"
            assert audit_calls[0]["actor_username"] == "admin_csv_workflow"
            assert audit_calls[0]["after_state"]["imported_count"] == 7

            assert audit_calls[1]["event_category"] == "SUBSCRIBERS"
            assert audit_calls[1]["event_action"] == "SUBSCRIBERS_CSV_BULK_IMPORTED"
            assert audit_calls[1]["actor_username"] == "admin_csv_workflow"
            assert audit_calls[1]["after_state"]["imported_count"] == 2
    finally:
        app.dependency_overrides.pop(get_tenant_db_session, None)


@pytest.mark.asyncio
async def test_csv_workflow_rbac_blocks_noc_monitor_on_both_csv_imports(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
) -> None:
    """Verifica que el rol NOC_MONITOR reciba HTTP 403 al intentar importar CSV de routers o clientes."""
    tid = uuid.uuid4()
    noc_headers = await _register_session_headers(
        fake_redis,
        tid,
        role=SystemRoleEnum.NOC_MONITOR,
        username="noc_readonly_csv",
    )
    db = _ChainedCsvDbSession(tid)
    app.dependency_overrides[get_tenant_db_session] = lambda: db
    try:
        res_r = await async_client.post(
            "/api/v1/inventory/import-csv/dry-run",
            files={"file": ("routers.csv", SYNTHETIC_ROUTERS_CSV.encode("utf-8"), "text/csv")},
            headers={**noc_headers, "Idempotency-Key": str(uuid.uuid4())},
        )
        res_c = await async_client.post(
            "/api/v1/subscriber-devices/import-csv/dry-run",
            files={"file": ("clientes.csv", SYNTHETIC_CLIENTES_CSV.encode("utf-8"), "text/csv")},
            headers={**noc_headers, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert res_r.status_code == 403
        assert res_c.status_code == 403
    finally:
        app.dependency_overrides.pop(get_tenant_db_session, None)


def test_local_test_data_csv_schema_and_live_validator_helpers() -> None:
    """Valida helpers de scripts/validar-flota-csv-completa.py y el esquema de local-test-data/*.csv si existen."""
    mod = _load_live_validator_module()

    # 1. Validación de sanitización y parseo de CSV sintético sin exponer contraseñas
    r_rows = mod.parse_csv_summary(SYNTHETIC_ROUTERS_CSV, required_columns=mod.ROUTERS_REQUIRED_COLUMNS)
    c_rows = mod.parse_csv_summary(SYNTHETIC_CLIENTES_CSV, required_columns=mod.CLIENTES_REQUIRED_COLUMNS)
    assert len(r_rows) == 7
    assert len(c_rows) == 2
    assert all("ros_password" not in row for row in r_rows)
    assert {row["display_name"] for row in r_rows} == {"r1", "r2", "r3", "r4", "r5", "r6", "caps1"}
    assert {row["router_name"] for row in c_rows} == {"r1"}

    # 2. Si local-test-data/{routers,clientes}.csv existen localmente, certificar su esquema RFC 4180 sin imprimir secretos
    repo_root = _resolve_repo_root()
    assert repo_root is not None
    local_dir = repo_root / "local-test-data"
    routers_file = local_dir / "routers.csv"
    clientes_file = local_dir / "clientes.csv"
    if routers_file.is_file() and clientes_file.is_file():
        r_text = routers_file.read_text(encoding="utf-8-sig")
        c_text = clientes_file.read_text(encoding="utf-8-sig")
        local_r = mod.parse_csv_summary(r_text, required_columns=mod.ROUTERS_REQUIRED_COLUMNS)
        local_c = mod.parse_csv_summary(c_text, required_columns=mod.CLIENTES_REQUIRED_COLUMNS)
        assert len(local_r) >= 1
        assert len(local_c) >= 1
        assert all("ros_password" not in row for row in local_r)
        router_names = {row["display_name"].strip().lower() for row in local_r}
        for client_row in local_c:
            assert client_row["router_name"].strip().lower() in router_names

        # Verificar consistencia de columnas frente a DictReader estándar
        r_reader = csv.DictReader(io.StringIO(r_text))
        c_reader = csv.DictReader(io.StringIO(c_text))
        assert set(mod.ROUTERS_REQUIRED_COLUMNS).issubset(set(r_reader.fieldnames or []))
        assert set(mod.CLIENTES_REQUIRED_COLUMNS).issubset(set(c_reader.fieldnames or []))


@pytest.mark.asyncio
async def test_audit_logs_export_serializes_postgres_inet_ipv4_and_ipv6_addresses(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
) -> None:
    """Regresión: GET /api/v1/audit/logs/export debe serializar IPv4Address/IPv6Address de PostgreSQL INET sin 500."""
    import ipaddress

    from src.models.operations import AuditLog

    tid = uuid.uuid4()
    headers = await _register_session_headers(fake_redis, tid)
    now = datetime.now(UTC)

    rec_v4 = AuditLog(
        id=uuid.uuid4(),
        tenant_id=tid,
        seq_num=1,
        actor_username="auditor_inet",
        actor_role=SystemRoleEnum.TENANT_ADMIN,
        actor_ip=ipaddress.IPv4Address("198.51.100.10"),  # type: ignore[arg-type]
        event_category="INVENTORY",
        event_action="ROUTER_IMPORT_CSV_COMMITTED",
        router_display_name="r1",
        status_code=200,
        prev_record_hash="0" * 64,
        record_sha256_hash="a" * 64,
        created_at=now,
    )
    rec_v6 = AuditLog(
        id=uuid.uuid4(),
        tenant_id=tid,
        seq_num=2,
        actor_username="auditor_inet",
        actor_role=SystemRoleEnum.TENANT_ADMIN,
        actor_ip=ipaddress.IPv6Address("2001:db8::1"),  # type: ignore[arg-type]
        event_category="SUBSCRIBERS",
        event_action="SUBSCRIBERS_CSV_BULK_IMPORTED",
        router_display_name="r1",
        status_code=200,
        prev_record_hash="a" * 64,
        record_sha256_hash="b" * 64,
        created_at=now,
    )

    class _AuditInetDb:
        async def execute(self, _stmt: Any, *_args: Any, **_kwargs: Any) -> _MockResult:
            return _MockResult(items=[rec_v6, rec_v4])

    app.dependency_overrides[get_tenant_db_session] = lambda: _AuditInetDb()
    try:
        json_res = await async_client.get("/api/v1/audit/logs/export?format=json", headers=headers)
        assert json_res.status_code == 200, json_res.text
        assert "x-audit-digest" in json_res.headers
        body = json_res.json()
        assert body["total_records"] == 2
        ips = {item["actor_ip"] for item in body["records"]}
        assert ips == {"198.51.100.10", "2001:db8::1"}

        csv_res = await async_client.get("/api/v1/audit/logs/export?format=csv", headers=headers)
        assert csv_res.status_code == 200, csv_res.text
        assert "198.51.100.10" in csv_res.text
        assert "2001:db8::1" in csv_res.text
    finally:
        app.dependency_overrides.pop(get_tenant_db_session, None)


@pytest.mark.asyncio
async def test_check_config_drift_query_orders_and_limits_golden_template_to_avoid_multiple_results() -> None:
    """Regresión: check_config_drift debe ordenar y aplicar LIMIT 1 si un tenant crea múltiples Golden Templates del mismo rol."""
    from datetime import UTC, datetime

    from src.api.v1 import compliance as compliance_mod
    from src.models.inventory import Router
    from src.models.operations import GoldenConfigTemplate

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    now = datetime.now(UTC)
    router_obj = Router(
        id=rid,
        tenant_id=tid,
        display_name="r1",
        network_role="EDGE_BGP",
        api_base_url="https://198.51.100.1:443/rest",
    )
    newest_tpl = GoldenConfigTemplate(
        id=uuid.uuid4(),
        tenant_id=tid,
        name="Golden EDGE_BGP Latest",
        network_role="EDGE_BGP",
        baseline_rsc_content="/ip service set telnet disabled=yes",
        enforce_strict_firewall=False,
        enforce_ntp_dns=False,
        created_at=now,
        updated_at=now,
    )

    executed_sql: list[str] = []

    class _DriftDb:
        async def execute(self, stmt: Any, *_args: Any, **_kwargs: Any) -> _MockResult:
            sql_str = str(stmt)
            executed_sql.append(sql_str)
            if len(executed_sql) == 1:
                return _MockResult(items=[router_obj])
            return _MockResult(items=[newest_tpl])

    claims = {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": SystemRoleEnum.TENANT_ADMIN.value, "all_r": True}
    with patch.object(
        compliance_mod, "_fetch_live_router_export", AsyncMock(return_value="/ip service set telnet disabled=yes")
    ):
        res = await compliance_mod.check_config_drift(router_id=rid, db=_DriftDb(), claims=claims)  # type: ignore[arg-type]

    assert res.baseline_template_name == "Golden EDGE_BGP Latest"
    assert res.drift_detected is False
    assert len(executed_sql) == 2
    tpl_sql = executed_sql[1].upper()
    assert "ORDER BY" in tpl_sql
    assert "LIMIT" in tpl_sql
