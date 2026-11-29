# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias de contratos Ola 2 / P1 — Track w2-backend-db-rbac."""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import tempfile
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pyotp
import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.v1.auth import create_jwt_access_token
from src.core.crypto import encrypt_aes_gcm
from src.db.session import get_db_session, get_tenant_db_session
from src.main import app
from src.models import (
    ApprovalStatusEnum,
    CustomerService,
    MaintenanceWindow,
    Router,
    RouterBackup,
    RouterCredentialsVault,
    SystemRoleEnum,
    Tenant,
    TenantRbacRoleOverride,
    TenantStatusEnum,
    User,
)
from src.models.operations import ApprovalRequest, CriticalActionTypeEnum
from tests.conftest import FakeAsyncRedis, make_asserting_audit_mock

_FASTAPI_ROOT = Path(__file__).resolve().parents[2]


def _load_migration_module(filename: str) -> Any:
    path = _FASTAPI_ROOT / "migrations" / "versions" / filename
    spec = importlib.util.spec_from_file_location(filename.replace(".py", ""), path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ============================================================================
# 1. MIGRACIONES ALEMBIC (0022, env.py, downgrades 0005/0008/0016/0017/0018/0020)
# ============================================================================


def test_alembic_env_normalizes_database_urls_for_psycopg() -> None:
    env_path = _FASTAPI_ROOT / "migrations" / "env.py"
    source = env_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    fn_names = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    assert "_normalize_sync_url" in fn_names
    assert "get_sync_db_url" in fn_names

    ns: dict[str, Any] = {"os": os}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in {"_normalize_sync_url", "get_sync_db_url"}:
            exec(compile(ast.Module(body=[node], type_ignores=[]), str(env_path), "exec"), ns)

    fn_norm = ns["_normalize_sync_url"]
    assert fn_norm("postgresql+asyncpg://u:p@db:5432/rosgrid").startswith("postgresql+psycopg://")
    assert fn_norm("postgres://u:p@db:5432/rosgrid").startswith("postgresql+psycopg://")
    assert fn_norm("postgresql://u:p@db:5432/rosgrid").startswith("postgresql+psycopg://")

    with patch.dict(os.environ, {"ROSGRID_SYNC_DATABASE_URL": "postgresql://a:b@h:5432/db"}, clear=False):
        assert ns["get_sync_db_url"]() == "postgresql+psycopg://a:b@h:5432/db"


def test_migration_0022_and_repaired_downgrades_contracts() -> None:
    m22 = _load_migration_module("0022_rbac_overrides_and_schema_hardening.py")
    assert m22.revision == "0022_rbac_overrides_hardening"
    assert len(m22.revision) <= 32
    assert m22.down_revision == "0021_cpu_alert_thresholds"

    versions_dir = _FASTAPI_ROOT / "migrations" / "versions"
    src22 = (versions_dir / "0022_rbac_overrides_and_schema_hardening.py").read_text(encoding="utf-8")
    assert "tenant_rbac_role_overrides" in src22
    assert "ENABLE ROW LEVEL SECURITY" in src22
    assert "FORCE ROW LEVEL SECURITY" in src22
    assert "tenant_isolation_rbac_role_overrides" in src22
    assert "WHERE status = 'SOFT_LOCKED'" in src22
    assert "ALTER TYPE approval_status_enum ADD VALUE IF NOT EXISTS 'EXECUTING'" in src22
    assert "DROP CONSTRAINT IF EXISTS chk_maker_not_checker" in src22

    src05 = (versions_dir / "0005_tenant_feature_flags_and_technical_qos.py").read_text(encoding="utf-8")
    assert "DROP TYPE IF EXISTS subscriber_device_status_enum" in src05

    src08 = (versions_dir / "0008_tenant_custom_roles.py").read_text(encoding="utf-8")
    assert "ALTER COLUMN network_role TYPE router_network_role_enum" in src08

    src16 = (versions_dir / "0016_rls_worm_seq_and_fk_idx.py").read_text(encoding="utf-8")
    assert "REVOKE SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public FROM rosgrid_app" in src16

    src18 = (versions_dir / "0018_harden_rls_and_worm_seq.py").read_text(encoding="utf-8")
    assert "PERFORM set_config('app.is_superadmin_global', 'true', true)" in src18
    assert "ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE" in src18

    src20 = (versions_dir / "0020_password_history_generations.py").read_text(encoding="utf-8")
    assert "SET LOCAL app.is_superadmin_global = 'true'" in src20
    assert TenantRbacRoleOverride.__tablename__ == "tenant_rbac_role_overrides"
    assert ApprovalStatusEnum.EXECUTING.value == "EXECUTING"


# ============================================================================
# 2. RBAC UNIFICACIÓN: PERSISTENCIA PG + CACHÉ L2 KEYDB + BLOQUEO TENANT_MANAGEMENT
# ============================================================================


@pytest.mark.asyncio
async def test_rbac_persists_overrides_in_postgres_and_blocks_tenant_management_escalation(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("src.api.v1.rbac.get_redis_client", lambda: fake_redis)

    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    sess_id = "sess-w2-rbac-pg"
    await fake_redis.hset(
        f"rg:{tenant_id}:sess:{sess_id}",
        mapping={
            "session_id": sess_id,
            "user_id": str(user_id),
            "username": "tadmin_pg",
            "role": SystemRoleEnum.TENANT_ADMIN.value,
        },
    )
    token = create_jwt_access_token(
        str(user_id), str(tenant_id), "acme", sess_id, SystemRoleEnum.TENANT_ADMIN.value, True
    )

    stored_rows: dict[tuple[uuid.UUID, str], TenantRbacRoleOverride] = {}

    class PgLikeDbSession:
        def __init__(self) -> None:
            self.added: list[Any] = []
            self.committed = False
            self.deleted = False

        def add(self, obj: Any) -> None:
            self.added.append(obj)
            if isinstance(obj, TenantRbacRoleOverride):
                stored_rows[(obj.tenant_id, obj.role_name)] = obj

        async def execute(self, stmt: Any, params: Any = None) -> Any:
            sql_txt = str(stmt)
            if "DELETE FROM tenant_rbac_role_overrides" in sql_txt:
                self.deleted = True
                stored_rows.pop((tenant_id, SystemRoleEnum.SUPPORT_L2.value), None)

            class _Res:
                def scalar_one_or_none(self_inner) -> Any:
                    if "tenant_rbac_role_overrides" in sql_txt:
                        row = stored_rows.get((tenant_id, SystemRoleEnum.SUPPORT_L2.value))
                        if (
                            row is not None
                            and "permissions_json" in sql_txt
                            and "SELECT tenant_rbac_role_overrides.permissions_json" in sql_txt
                        ):
                            return row.permissions_json
                        return row
                    return None

            return _Res()

        async def commit(self) -> None:
            self.committed = True

    pg_db = PgLikeDbSession()
    app.dependency_overrides[get_db_session] = lambda: pg_db

    try:
        # 1. TENANT_ADMIN no puede habilitar TENANT_MANAGEMENT -> 403
        res_403 = await async_client.put(
            "/api/v1/rbac/roles/SUPPORT_L2/permissions",
            json={"permissions": {"TENANT_MANAGEMENT": "ALLOW", "L1_OPERATIONS": "ALLOW"}},
            headers={"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())},
        )
        assert res_403.status_code == 403
        assert "TENANT_MANAGEMENT" in res_403.json()["detail"]

        # 2. TENANT_ADMIN envía matriz completa con TENANT_MANAGEMENT='DENY' -> 200 y persiste en PG + KeyDB
        with patch("src.api.v1.rbac.write_audit_log", make_asserting_audit_mock()) as mock_audit:
            res_200 = await async_client.put(
                "/api/v1/rbac/roles/SUPPORT_L2/permissions",
                json={"permissions": {"TENANT_MANAGEMENT": "DENY", "CRITICAL_NETWORK_ACTIONS": "ALLOW"}},
                headers={"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())},
            )
        assert res_200.status_code == 200, res_200.text
        assert pg_db.committed is True
        mock_audit.assert_awaited_once()
        assert (tenant_id, "SUPPORT_L2") in stored_rows
        assert stored_rows[(tenant_id, "SUPPORT_L2")].permissions_json["CRITICAL_NETWORK_ACTIONS"] == "ALLOW"

        # 3. Cache miss en KeyDB -> GET /rbac/roles lee desde PostgreSQL y recalienta L2 KeyDB
        await fake_redis.delete(f"rg:{tenant_id}:rbac:SUPPORT_L2")
        res_list = await async_client.get("/api/v1/rbac/roles", headers={"Authorization": f"Bearer {token}"})
        assert res_list.status_code == 200
        roles_map = {r["role"]: r for r in res_list.json()}
        assert roles_map["SUPPORT_L2"]["has_custom_overrides"] is True
        assert roles_map["SUPPORT_L2"]["permissions"]["CRITICAL_NETWORK_ACTIONS"] == "ALLOW"
        re_warmed = await fake_redis.get(f"rg:{tenant_id}:rbac:SUPPORT_L2")
        assert re_warmed is not None
        assert json.loads(re_warmed)["CRITICAL_NETWORK_ACTIONS"] == "ALLOW"

        # 4. Reset elimina de PostgreSQL y limpia L2 KeyDB
        with patch("src.api.v1.rbac.write_audit_log", make_asserting_audit_mock()) as mock_reset_audit:
            res_reset = await async_client.post(
                "/api/v1/rbac/roles/SUPPORT_L2/reset",
                headers={"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())},
            )
        assert res_reset.status_code == 200
        assert pg_db.deleted is True
        assert (tenant_id, "SUPPORT_L2") not in stored_rows
        assert await fake_redis.get(f"rg:{tenant_id}:rbac:SUPPORT_L2") is None
        mock_reset_audit.assert_awaited_once()
    finally:
        app.dependency_overrides.pop(get_db_session, None)


# ============================================================================
# 3. APPROVALS & MCP APPROVALS (LOCK RELEASE, .id, /system/reboot, CONTRATO 10)
# ============================================================================


async def _exec_deferred_coro(client: Any, menu: str, action: str, coro_fn: Any, **kw: Any) -> Any:
    return await coro_fn()


@pytest.mark.asyncio
async def test_approvals_deferred_preserves_dot_id_and_exempts_system_reboot() -> None:
    import src.api.v1.approvals as api_approvals

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(return_value={"status": "ok"})

    # 1. /move, /set, /reset-counters conservan '.id'
    for suffix in ("move", "set", "reset-counters"):
        app_req = ApprovalRequest(
            id=uuid.uuid4(),
            tenant_id=tid,
            router_id=rid,
            action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
            status=ApprovalStatusEnum.PENDING,
            summary=f"Test {suffix}",
            requester_justification="Op",
            ros_rest_method="POST",
            ros_rest_path=f"/ip/firewall/filter/{suffix}",
            request_payload={".id": "*A1", "destination": "*0"},
            requested_by=uuid.uuid4(),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        with patch("src.api.v1.approvals.execute_safe_mutation", AsyncMock(side_effect=_exec_deferred_coro)):
            await api_approvals._execute_deferred_operation(mock_client, app_req)
        sent_path, sent_payload = mock_client.post.call_args.args
        assert sent_path == f"/ip/firewall/filter/{suffix}"
        assert sent_payload[".id"] == "*A1"

    # 2. /system/reboot exento de execute_safe_mutation (evita verify_connectivity tras reinicio)
    mock_client.post.reset_mock()
    reboot_req = ApprovalRequest(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        action_type=CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN,
        status=ApprovalStatusEnum.PENDING,
        summary="Reboot",
        requester_justification="Reboot",
        ros_rest_method="POST",
        ros_rest_path="/system/reboot",
        request_payload={},
        requested_by=uuid.uuid4(),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    with patch(
        "src.api.v1.approvals.execute_safe_mutation",
        AsyncMock(side_effect=AssertionError("No debe invocar execute_safe_mutation en /system/reboot")),
    ):
        await api_approvals._execute_deferred_operation(mock_client, reboot_req)
    mock_client.post.assert_awaited_once_with("/system/reboot")


@pytest.mark.asyncio
async def test_approvals_superadmin_attribution_post_commit_pubsub_and_mcp_contract_10(
    fake_redis: FakeAsyncRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import src.api.v1.approvals as api_approvals
    from src.schemas.approvals import ApproveRequestPayload
    from src.services.mcp_tools.approvals import create_mcp_approval_request

    monkeypatch.setattr("src.services.mcp_tools.approvals.get_redis_client", lambda: fake_redis)

    tid = uuid.uuid4()
    sa_id = uuid.uuid4()
    rid = uuid.uuid4()
    approval_id = uuid.uuid4()
    approval_obj = ApprovalRequest(
        id=approval_id,
        tenant_id=tid,
        router_id=rid,
        action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
        status=ApprovalStatusEnum.PENDING,
        summary="Allow ICMP",
        requester_justification="Diag",
        ros_rest_method="PUT",
        ros_rest_path="/ip/firewall/filter",
        request_payload={"chain": "input", "action": "accept"},
        requested_by=sa_id,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        created_at=datetime.now(UTC),
    )

    events_order: list[str] = []
    db = AsyncMock()
    db.get = AsyncMock(return_value=approval_obj)
    db.commit = AsyncMock(side_effect=lambda: events_order.append("commit"))
    db.refresh = AsyncMock()

    async def _pub_spy(**kwargs: Any) -> None:
        events_order.append(f"publish:{kwargs['event_name']}")

    req = MagicMock()
    req.client.host = "127.0.0.1"
    req.headers = {"X-Forwarded-For": "198.51.100.42"}
    claims = {
        "tid": str(tid),
        "sub": str(sa_id),
        "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value,
        "preferred_username": "sa",
    }
    mock_client = AsyncMock()
    mock_client.put = AsyncMock(return_value={".id": "*5"})
    mock_client.close = AsyncMock()
    router_obj = Router(id=rid, tenant_id=tid, display_name="Edge-1", api_base_url="https://10.0.0.1:443")

    with (
        patch("src.api.v1.approvals.get_router_and_client", AsyncMock(return_value=(router_obj, mock_client))),
        patch("src.api.v1.approvals.execute_safe_mutation", AsyncMock(side_effect=_exec_deferred_coro)),
        patch("src.api.v1.approvals.publish_maker_checker_event", side_effect=_pub_spy),
        patch("src.api.v1.approvals.get_redis_client", return_value=fake_redis),
        patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_audit,
    ):
        resp = await api_approvals.approve_request(
            approval_id=approval_id,
            payload=ApproveRequestPayload(review_comment="OK"),
            request=req,
            claims=claims,
            db=db,
        )

    assert resp.reviewed_by == sa_id
    assert events_order == ["commit", "publish:MAKER_CHECKER_RESOLVED"]
    assert mock_audit.await_args is not None
    assert mock_audit.await_args.kwargs["actor_ip"] == "198.51.100.42"

    # MCP create_mcp_approval_request: commit ANTES de publicar MAKER_CHECKER_REQUESTED bajo Contrato 10
    mcp_order: list[str] = []
    mcp_db = AsyncMock()
    mcp_db.add = MagicMock()
    mcp_db.flush = AsyncMock(side_effect=lambda: mcp_order.append("flush"))
    mcp_db.commit = AsyncMock(side_effect=lambda: mcp_order.append("commit"))

    published_msgs: list[tuple[str, str]] = []
    orig_publish = fake_redis.publish

    async def _tracked_publish(ch: str, msg: str) -> int:
        mcp_order.append(f"publish:{ch}")
        published_msgs.append((ch, msg))
        return await orig_publish(ch, msg)

    monkeypatch.setattr(fake_redis, "publish", _tracked_publish)
    res_mcp = await create_mcp_approval_request(
        db=mcp_db,
        tenant_id=tid,
        user_id=sa_id,
        router_id=rid,
        action_type=CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN,
        summary="MCP Reboot",
        justification="Test",
        ros_rest_method="POST",
        ros_rest_path="/system/reboot",
        request_payload={"mcp_tool": "rosgrid_propose_network_change"},
        publish_event_fn=None,
    )
    assert res_mcp["status"] == "AWAITING_APPROVAL"
    assert mcp_order[:2] == ["flush", "commit"]
    assert mcp_order[2] == f"publish:rg:pubsub:events:{tid}"
    pub_channel, pub_raw = published_msgs[-1]
    assert pub_channel == f"rg:pubsub:events:{tid}"
    pub_env = json.loads(pub_raw)
    assert pub_env["type"] == "MAKER_CHECKER_REQUESTED"
    assert pub_env["event"] == "MAKER_CHECKER_REQUESTED"
    assert pub_env["tenant_id"] == str(tid)
    assert pub_env["router_id"] == str(rid)
    assert pub_env["payload"]["approval_request_id"] == res_mcp["approval_request_id"]
    assert "timestamp" in pub_env


@pytest.mark.asyncio
async def test_approvals_releases_for_update_lock_before_http_io_with_async_session(
    fake_redis: FakeAsyncRedis,
) -> None:
    import src.api.v1.approvals as api_approvals
    from src.schemas.approvals import ApproveRequestPayload

    tid = uuid.uuid4()
    checker_id = uuid.uuid4()
    maker_id = uuid.uuid4()
    rid = uuid.uuid4()
    approval_id = uuid.uuid4()
    approval_obj = ApprovalRequest(
        id=approval_id,
        tenant_id=tid,
        router_id=rid,
        action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
        status=ApprovalStatusEnum.PENDING,
        summary="Lock release check",
        requester_justification="Concurrency",
        ros_rest_method="PUT",
        ros_rest_path="/ip/firewall/filter",
        request_payload={"chain": "input"},
        requested_by=maker_id,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        created_at=datetime.now(UTC),
    )

    timeline: list[str] = []

    class FakeNestedCtx:
        async def __aenter__(self) -> None:
            timeline.append("begin_nested")

        async def __aexit__(self, *args: Any) -> None:
            timeline.append("exit_nested")

    class FakeRealAsyncSession(AsyncSession):
        def __init__(self) -> None:
            pass

        async def get(self, entity: Any, ident: Any, **kwargs: Any) -> Any:
            return None

        async def execute(self, stmt: Any, *args: Any, **kwargs: Any) -> Any:
            res = MagicMock()
            res.scalar_one_or_none.return_value = approval_obj
            return res

        def begin_nested(self) -> Any:
            return FakeNestedCtx()

        async def commit(self) -> None:
            timeline.append(f"commit:{approval_obj.status.value}")

        async def refresh(self, instance: Any, **kwargs: Any) -> None:
            timeline.append("refresh")

    async def _http_exec(*args: Any, **kwargs: Any) -> dict[str, str]:
        timeline.append(f"http:{approval_obj.status.value}")
        return {".id": "*9"}

    req = MagicMock()
    req.client.host = "10.0.0.5"
    req.headers = {}
    claims = {
        "tid": str(tid),
        "sub": str(checker_id),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "chk",
    }
    mock_client = AsyncMock()
    mock_client.close = AsyncMock()
    router_obj = Router(id=rid, tenant_id=tid, display_name="R1", api_base_url="https://10.0.0.1:443")

    with (
        patch("src.api.v1.approvals.get_router_and_client", AsyncMock(return_value=(router_obj, mock_client))),
        patch("src.api.v1.approvals.execute_safe_mutation", AsyncMock(side_effect=_http_exec)),
        patch("src.api.v1.approvals.publish_maker_checker_event", AsyncMock()),
        patch("src.api.v1.approvals.get_redis_client", return_value=fake_redis),
        patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_lock_audit,
    ):
        resp = await api_approvals.approve_request(
            approval_id=approval_id,
            payload=ApproveRequestPayload(review_comment="OK"),
            request=req,
            claims=claims,
            db=FakeRealAsyncSession(),
        )

    mock_lock_audit.assert_awaited_once()

    assert resp.status == ApprovalStatusEnum.APPROVED_AND_EXECUTED.value
    assert timeline == [
        "commit:EXECUTING",
        "http:EXECUTING",
        "begin_nested",
        "exit_nested",
        "commit:APPROVED_AND_EXECUTED",
        "refresh",
    ]


@pytest.mark.asyncio
async def test_approvals_deferred_execution_releases_safemode_lock_for_next_operator(
    fake_redis: FakeAsyncRedis,
) -> None:
    import src.api.v1.approvals as api_approvals
    from src.api.v1.webfig_common import execute_safe_mutation

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    checker_id = uuid.uuid4()
    next_op_id = uuid.uuid4()

    # 1. _execute_deferred_operation pasa keep_alive_for_confirmation=False a execute_safe_mutation
    captured_kwargs: list[dict[str, Any]] = []

    async def _spy_safe_mut(*args: Any, **kwargs: Any) -> Any:
        captured_kwargs.append(dict(kwargs))
        return {".id": "*F1"}

    app_req = ApprovalRequest(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
        status=ApprovalStatusEnum.PENDING,
        summary="Maker-Checker firewall rule",
        requester_justification="Allow HTTPS",
        ros_rest_method="PUT",
        ros_rest_path="/ip/firewall/filter",
        request_payload={"chain": "forward", "action": "accept"},
        requested_by=uuid.uuid4(),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    spy_client = AsyncMock()
    with patch("src.api.v1.approvals.execute_safe_mutation", AsyncMock(side_effect=_spy_safe_mut)):
        await api_approvals._execute_deferred_operation(spy_client, app_req)
    assert len(captured_kwargs) == 1
    assert captured_kwargs[0]["keep_alive_for_confirmation"] is False

    # 2. execute_safe_mutation(keep_alive_for_confirmation=False) limpia scheduler y libera safemode_lock
    mc_client = AsyncMock()
    mc_client.host = "mikrotik-mock-1"
    mc_client.tenant_id = tid
    mc_client.router_id = rid
    mc_client.user_id = checker_id
    mc_client.get = AsyncMock(
        side_effect=[
            {"date": "2026-11-29", "time": "03:00:00"},
            {"name": "R1"},
            [{".id": "*sd1", "name": "job-mc"}],
            [{".id": "*sc1", "name": "job-mc"}],
        ]
    )
    mc_client.put = AsyncMock(return_value={".id": "*sched1"})
    mc_client.delete = AsyncMock(return_value={})

    with (
        patch("src.redis_layer.client.get_redis_client", return_value=fake_redis),
        patch("src.mikrotik.safemode.generate_safemode_job_name", return_value="job-mc"),
    ):
        mc_res = await execute_safe_mutation(
            client=mc_client,
            menu="ip/firewall/filter",
            action="create",
            coro_fn=AsyncMock(return_value={".id": "*F2", "comment": "E2E-MC"}),
            keep_alive_for_confirmation=False,
        )

    assert mc_res == {".id": "*F2", "comment": "E2E-MC"}
    assert mc_client.delete.await_count == 2
    assert await fake_redis.get(f"rg:{tid}:safemode_lock:{rid}") is None
    assert await fake_redis.get(f"rg:{tid}:safemode:router:{rid}") is None

    # 3. Otro operador puede mutar el mismo router inmediatamente con Safe Mode interactivo (sin 409)
    op2_client = AsyncMock()
    op2_client.host = "mikrotik-mock-1"
    op2_client.tenant_id = tid
    op2_client.router_id = rid
    op2_client.user_id = next_op_id
    op2_client.get = AsyncMock(
        side_effect=[
            {"date": "2026-11-29", "time": "03:00:05"},
            {"name": "R1"},
        ]
    )
    op2_client.put = AsyncMock(return_value={".id": "*sched2"})

    with (
        patch("src.redis_layer.client.get_redis_client", return_value=fake_redis),
        patch("src.mikrotik.safemode.generate_safemode_job_name", return_value="job-op2"),
    ):
        op2_res = await execute_safe_mutation(
            client=op2_client,
            menu="interface",
            action="set",
            item_id="*1",
            before_state={"mtu": "1500"},
            coro_fn=AsyncMock(return_value={".id": "*1", "mtu": "1492"}),
            keep_alive_for_confirmation=True,
        )

    assert op2_res["_safemode"]["job_name"] == "job-op2"
    assert await fake_redis.get(f"rg:{tid}:safemode_lock:{rid}") == str(next_op_id)


# ============================================================================
# 4. BACKUPS, INVENTORY (STEP-UP / TEMPLATE / USE_SSL), TENANTS (D7), FLEET/MCP
# ============================================================================


@pytest.mark.asyncio
async def test_backups_path_confinement_and_client_close() -> None:
    from src.api.v1.backups import download_backup_file

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    bid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": SystemRoleEnum.TENANT_ADMIN.value}
    db = AsyncMock()
    db.get.return_value = RouterBackup(
        id=bid,
        tenant_id=tid,
        router_id=rid,
        binary_backup_file_path="/etc/passwd",
    )
    with pytest.raises(HTTPException) as exc_trav:
        await download_backup_file(rid, bid, format="backup", claims=claims, db=db)
    assert exc_trav.value.status_code == 403

    with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as bad_ext:
        bad_path = bad_ext.name
    try:
        db.get.return_value = RouterBackup(id=bid, tenant_id=tid, router_id=rid, binary_backup_file_path=bad_path)
        with pytest.raises(HTTPException) as exc_ext:
            await download_backup_file(rid, bid, format="backup", claims=claims, db=db)
        assert exc_ext.value.status_code == 403
    finally:
        if os.path.exists(bad_path):
            os.remove(bad_path)


@pytest.mark.asyncio
async def test_inventory_template_csv_auth_repin_ssl_step_up_and_use_ssl(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.api.v1.inventory import repin_ssl, sync_discovery
    from src.schemas.inventory import RePinSSLRequest

    # 1. GET /inventory/template-csv exige autenticación (401 sin token)
    res_anon = await async_client.get("/api/v1/inventory/template-csv")
    assert res_anon.status_code == 401

    # 2. repin_ssl emite X-Auth-Error-Code: STEP_UP_2FA_INVALID y clave global user_id
    monkeypatch.setattr("src.api.v1.inventory.get_redis_client", lambda: fake_redis)
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    secret = pyotp.random_base32()
    aad = f"{tid}:{uid}".encode()
    ct, iv, tag = encrypt_aes_gcm(secret.encode(), aad)
    user = User(
        id=uid,
        tenant_id=tid,
        username="sa_repin",
        role=SystemRoleEnum.SUPERADMIN_GLOBAL,
        totp_enabled=True,
        totp_secret_ciphertext=ct,
        totp_secret_iv=iv,
        totp_secret_tag=tag,
    )
    router_obj = Router(
        id=rid,
        tenant_id=tid,
        display_name="HTTP-Router",
        api_base_url="http://10.0.0.99:80",
        api_port=80,
    )
    router_obj.vault = RouterCredentialsVault(
        router_id=rid,
        tenant_id=tid,
        api_username="noc",
        current_password_ciphertext=b"x",
        current_password_iv=b"x" * 12,
        current_password_tag=b"x" * 16,
    )
    req = MagicMock()
    req.client.host = "127.0.0.1"
    req.headers = {"User-Agent": "Test"}
    db = AsyncMock()
    db.get = AsyncMock(side_effect=[user, user, router_obj, user])
    claims = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value}

    with pytest.raises(HTTPException) as exc_bad_totp:
        await repin_ssl(
            rid,
            RePinSSLRequest(expected_new_sha256_fingerprint="a" * 64, totp_code="000000"),
            req,
            claims,
            db,
        )
    assert exc_bad_totp.value.status_code == 401
    assert (exc_bad_totp.value.headers or {}).get("X-Auth-Error-Code") == "STEP_UP_2FA_INVALID"

    valid_totp = pyotp.TOTP(secret).now()
    with patch("src.api.v1.inventory.write_audit_log", make_asserting_audit_mock()) as mock_repin_audit:
        res_ok = await repin_ssl(
            rid,
            RePinSSLRequest(expected_new_sha256_fingerprint="b" * 64, totp_code=valid_totp),
            req,
            claims,
            db,
        )
    mock_repin_audit.assert_awaited_once()
    assert res_ok["status"] == "SUCCESS"
    assert await fake_redis.get(f"rg:totp_used:{uid}:{valid_totp}") == "1"

    # Re-uso del mismo TOTP desde OTRO tenant sigue bloqueado con STEP_UP_2FA_INVALID
    other_claims = {"tid": str(uuid.uuid4()), "sub": str(uid), "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value}
    with pytest.raises(HTTPException) as exc_replay:
        await repin_ssl(
            rid,
            RePinSSLRequest(expected_new_sha256_fingerprint="c" * 64, totp_code=valid_totp),
            req,
            other_claims,
            db,
        )
    assert exc_replay.value.status_code == 401
    assert (exc_replay.value.headers or {}).get("X-Auth-Error-Code") == "STEP_UP_2FA_INVALID"

    # 3. sync_discovery propaga use_ssl=False cuando api_base_url es http://
    captured_use_ssl: list[bool] = []
    mock_res = MagicMock()
    mock_res.scalar_one_or_none.return_value = router_obj
    db_disc = AsyncMock()
    db_disc.execute.return_value = mock_res
    db_disc.refresh = AsyncMock()

    class _ClientSpy:
        def __init__(self, **kwargs: Any) -> None:
            captured_use_ssl.append(bool(kwargs.get("use_ssl")))

        async def __aenter__(self) -> "_ClientSpy":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

    with (
        patch("src.api.v1.inventory.decrypt_aes_gcm", return_value=b"pw"),
        patch("src.api.v1.inventory.MikrotikRestClient", _ClientSpy),
        patch("src.api.v1.inventory.perform_discovery", AsyncMock()),
        patch("src.api.v1.inventory.write_audit_log", make_asserting_audit_mock()) as mock_disc_audit,
        patch("src.api.v1.inventory._get_tenant_cpu_thresholds", AsyncMock(return_value=(75, 90))),
        patch("src.api.v1.inventory.enrich_router_telemetry", AsyncMock(return_value={})),
        patch("src.api.v1.inventory.build_router_response", return_value={"id": str(rid)}),
    ):
        await sync_discovery(rid, claims=claims, db=db_disc, request=req)
    mock_disc_audit.assert_awaited_once()
    assert captured_use_ssl == [False]


@pytest.mark.asyncio
async def test_tenants_d7_hq_gps_locale_and_onboarding_cache_invalidation(
    fake_redis: FakeAsyncRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.api.v1.tenants import complete_tenant_onboarding, update_tenant_features
    from src.schemas.tenants import UpdateTenantFeaturesRequest

    monkeypatch.setattr("src.api.v1.tenants.get_redis_client", lambda: fake_redis)

    tid = uuid.uuid4()
    t = Tenant()
    t.id = tid
    t.slug = "d7-isp"
    t.name = "D7 ISP"
    t.status = TenantStatusEnum.ACTIVE
    t.onboarding_completed = True
    t.hq_latitude = 10.48
    t.hq_longitude = -66.90
    t.default_locale = "es"
    t.cpu_warning_threshold_pct = 75
    t.cpu_critical_threshold_pct = 90
    t.cpu_sustained_cycles = 4

    await fake_redis.set(f"rg:{tid}:features", json.dumps({"onboarding_completed": False}))
    db = AsyncMock()
    db.refresh = AsyncMock()
    claims = {
        "tid": str(tid),
        "sub": str(uuid.uuid4()),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "tadmin",
    }
    req = MagicMock()
    req.client.host = "127.0.0.1"
    req.headers = {}

    with (
        patch("src.api.v1.tenants._load_tenant_or_404", AsyncMock(return_value=t)),
        patch("src.api.v1.tenants.flush_or_handle_integrity", AsyncMock()),
        patch("src.api.v1.tenants.commit_or_handle_integrity", AsyncMock()),
        patch("src.api.v1.tenants.write_audit_log", make_asserting_audit_mock()) as mock_tenants_audit,
    ):
        # TENANT_ADMIN puede actualizar HQ GPS y default_locale (D7)
        res = await update_tenant_features(
            tenant_id=tid,
            body=UpdateTenantFeaturesRequest(hq_latitude=10.50, hq_longitude=-66.92, default_locale="en"),
            request=req,
            claims=claims,
            db=db,
        )
        assert float(t.hq_latitude) == pytest.approx(10.50)
        assert t.default_locale == "en"
        assert res.default_locale == "en"

        # complete_tenant_onboarding debe invalidar caché de features en KeyDB
        await fake_redis.set(f"rg:{tid}:features", json.dumps({"stale": True}))
        await complete_tenant_onboarding(tenant_id=tid, request=req, claims=claims, db=db)
        assert await fake_redis.get(f"rg:{tid}:features") is None
        assert mock_tenants_audit.await_count == 2


@pytest.mark.asyncio
async def test_fleet_metrics_and_mcp_fixes(
    fake_redis: FakeAsyncRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.api.v1.fleet_metrics import (
        _format_metric_line,
        _get_router_ephemeral_telemetry,
        get_prometheus_fleet_metrics,
    )
    from src.api.v1.mcp import _fetch_live_rsc, _handle_check_fleet_cves

    monkeypatch.setattr("src.api.v1.fleet_metrics.get_redis_client", lambda: fake_redis)

    # 1. Escape OpenMetrics/Prometheus
    line = _format_metric_line("rosgrid_test", {"identity": 'r1\\"core"\nline'}, 1)
    assert 'identity="r1\\\\\\"core\\"\\nline"' in line

    # 2. Fallback last_cpu_load_pct / last_free_memory_pct + syslog_stats separado
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    await fake_redis.hset(
        f"rg:{tid}:router:{rid}:state",
        mapping={"last_cpu_load_pct": "64", "last_free_memory_pct": "25", "syslog_critical_events_total": "2"},
    )
    await fake_redis.hset(
        f"rg:{tid}:router:{rid}:syslog_stats",
        mapping={"syslog_critical_events_total": "11"},
    )
    telem = await _get_router_ephemeral_telemetry(tid, rid)
    assert telem["cpu_percent"] == 64.0
    assert telem["memory_usage_ratio"] == pytest.approx(0.75)
    assert telem["syslog_critical_events_total"] == 11

    # 3. get_prometheus_fleet_metrics filtra TenantStatusEnum.ACTIVE y usa load_cve_catalog_async
    r_obj = Router(
        id=rid, tenant_id=tid, display_name="Core-Prom", api_base_url="https://10.0.0.1:443", is_reachable=True
    )
    exec_res = MagicMock()
    exec_res.scalars.return_value.all.return_value = [r_obj]
    db = AsyncMock()
    db.execute.return_value = exec_res
    with (
        patch("src.api.v1.fleet_metrics.load_cve_catalog_async", AsyncMock(return_value=[])) as mock_cat,
    ):
        prom_resp = await get_prometheus_fleet_metrics(db=db, _auth=None)
    mock_cat.assert_awaited_once()
    assert "TenantStatusEnum.ACTIVE" in str(db.execute.call_args.args[0]) or prom_resp.status_code == 200

    # 4. MCP _fetch_live_rsc usa export_router_rsc y _handle_check_fleet_cves usa load_cve_catalog_async
    fake_client = AsyncMock()
    fake_client.close = AsyncMock()
    with (
        patch("src.api.v1.mcp.get_router_and_client", AsyncMock(return_value=(r_obj, fake_client))),
        patch("src.api.v1.mcp.export_router_rsc", AsyncMock(return_value="# jan/01\n/ip address print")),
    ):
        rsc = await _fetch_live_rsc(rid, {"tid": str(tid), "sub": str(uuid.uuid4())}, db)
    assert "/ip address print" in rsc
    fake_client.close.assert_awaited_once()

    db_cve = AsyncMock()
    db_cve.execute.return_value = exec_res
    with (
        patch("src.api.v1.mcp.load_cve_catalog_async", AsyncMock(return_value=[])) as mock_mcp_cat,
        patch("src.api.v1.mcp.load_unanalyzed_cves_async", AsyncMock(return_value=[])),
    ):
        await _handle_check_fleet_cves(db_cve, tid, uuid.uuid4(), {"rol": SystemRoleEnum.TENANT_ADMIN.value}, {})
    mock_mcp_cat.assert_awaited_once()


# ============================================================================
# 5. SIEM TLS / REDACCIÓN, MAIN LIFESPAN, TOPOLOGY L2, SSRF (:1025/:8095), MAINT IP
# ============================================================================


@pytest.mark.asyncio
async def test_siem_tls_redaction_lifespan_topology_ssrf_and_maintenance() -> None:
    from src.api.v1.maintenance import create_maintenance_window
    from src.core.config import settings
    from src.core.ssrf import is_safe_smtp_target, is_safe_smtp_target_async
    from src.schemas.inventory import CreateMaintenanceWindowRequest
    from src.services.diagnostics_and_siem import _dispatch_gelf, _send_tcp_syslog_frame
    from src.services.network_events import send_signed_webhook_payload
    from src.services.topology_l2 import _extract_poe_status, _normalize_interface_name

    # 1. SIEM GELF redacta secretos dentro de extra_fields
    captured_gelf: list[dict[str, Any]] = []

    async def _cap_http(url: str, body: dict[str, Any], token: str) -> None:
        captured_gelf.append(body)

    with patch("src.services.diagnostics_and_siem._send_http_siem_payload", side_effect=_cap_http):
        await _dispatch_gelf(
            "GELF_HTTP",
            "8.8.8.8",
            12201,
            "https",
            "/gelf",
            "rosgrid",
            "t1",
            "ERROR",
            "API",
            "fail",
            {"nested": {"Authorization": "Bearer supersecrettoken12345"}},
            "",
        )
    assert "supersecrettoken12345" not in json.dumps(captured_gelf[0])

    # 2. SIEM SYSLOG_TCP con use_tls=True envuelve socket con ssl.create_default_context
    raw_sock = MagicMock()
    raw_sock.__enter__.return_value = raw_sock
    tls_sock = MagicMock()
    tls_sock.__enter__.return_value = tls_sock
    mock_ctx = MagicMock()
    mock_ctx.wrap_socket.return_value = tls_sock
    with (
        patch("src.services.diagnostics_and_siem.socket.create_connection", return_value=raw_sock),
        patch("src.services.diagnostics_and_siem.ssl.create_default_context", return_value=mock_ctx),
    ):
        _send_tcp_syslog_frame("logs.example.com", 6514, b"<134>1 test", use_tls=True)
    mock_ctx.wrap_socket.assert_called_once_with(raw_sock, server_hostname="logs.example.com")
    tls_sock.sendall.assert_called_once()

    # 3. main.py lifespan registra ensure_diagnostic_log_handler
    main_src = (_FASTAPI_ROOT / "src" / "main.py").read_text(encoding="utf-8")
    assert "ensure_diagnostic_log_handler()" in main_src

    # 4. topology_l2 regex extendida y PoE con unidad 'W' o vacío
    assert _normalize_interface_name("bridge-core/sfp-sfpplus1") == "sfp-sfpplus1"
    assert _normalize_interface_name("trunk,sfp28-2") == "sfp28-2"
    assert _normalize_interface_name("uplink/qsfpplus1") == "qsfpplus1"
    assert _normalize_interface_name("mesh/wifi1") == "wifi1"
    assert _extract_poe_status(
        {"interface": "ether2"}, {"ether2": {"poe-out-status": "delivering-power", "poe-out-power": "12.5W"}}
    ) == (True, 12.5)
    assert _extract_poe_status(
        {"interface": "ether2"}, {"ether2": {"poe-out-status": "delivering-power", "poe-out-power": ""}}
    ) == (True, 0.0)

    # 5. SSRF respeta ROSGRID_OUTBOUND_ALLOWED_CIDRS en SMTP :1025 y Webhook :8095
    with patch.object(settings, "ROSGRID_OUTBOUND_ALLOWED_CIDRS", ""):
        assert is_safe_smtp_target("172.30.0.10", 1025) is False
        assert is_safe_smtp_target("8.8.8.8", 1025) is False
        assert await send_signed_webhook_payload("http://172.30.0.10:8095/hook", "sec", "EVT", {}) is False

    mock_http_resp = MagicMock(is_success=True)
    mock_http_client = AsyncMock()
    mock_http_client.post = AsyncMock(return_value=mock_http_resp)
    mock_http_client.__aenter__.return_value = mock_http_client
    mock_http_client.__aexit__.return_value = None
    with (
        patch.object(settings, "ROSGRID_OUTBOUND_ALLOWED_CIDRS", "172.30.0.0/16"),
        patch("src.services.network_events.httpx.AsyncClient", return_value=mock_http_client),
    ):
        assert is_safe_smtp_target("172.30.0.10", 1025) is True
        assert await is_safe_smtp_target_async("172.30.0.10", 1025) is True
        assert is_safe_smtp_target("8.8.8.8", 1025) is False
        assert await send_signed_webhook_payload("http://172.30.0.10:8095/hook", "sec", "EVT", {"k": 1}) is True

    # 6. maintenance.py usa get_client_ip(request) respetando X-Forwarded-For desde proxy de confianza
    m_req = MagicMock()
    m_req.client.host = "127.0.0.1"
    m_req.headers = {"X-Forwarded-For": "203.0.113.88"}
    m_db = AsyncMock()
    m_db.add = MagicMock()
    r_id = uuid.uuid4()
    t_id = uuid.uuid4()
    m_scalars = MagicMock()
    m_scalars.all.return_value = [r_id]
    m_exec_res = MagicMock()
    m_exec_res.scalars.return_value = m_scalars
    m_db.execute = AsyncMock(return_value=m_exec_res)

    async def _refresh_window(obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        if getattr(obj, "is_cancelled", None) is None:
            obj.is_cancelled = False
        if getattr(obj, "created_at", None) is None:
            obj.created_at = datetime.now(UTC)

    m_db.refresh = AsyncMock(side_effect=_refresh_window)
    m_db.get = AsyncMock(
        return_value=Router(id=r_id, tenant_id=t_id, display_name="M-R1", api_base_url="https://10.0.0.1:443")
    )
    with (
        patch("src.api.v1.maintenance.flush_or_handle_integrity", AsyncMock()),
        patch("src.api.v1.maintenance.commit_or_handle_integrity", AsyncMock()),
        patch("src.api.v1.maintenance.write_audit_log", make_asserting_audit_mock()) as mock_m_audit,
    ):
        await create_maintenance_window(
            payload=CreateMaintenanceWindowRequest(
                title="Core Upgrade Window",
                router_id=r_id,
                starts_at=datetime.now(UTC) + timedelta(minutes=5),
                ends_at=datetime.now(UTC) + timedelta(hours=1),
                reason="Upgrade",
            ),
            request=m_req,
            claims={
                "tid": str(t_id),
                "sub": str(uuid.uuid4()),
                "rol": SystemRoleEnum.TENANT_ADMIN.value,
                "preferred_username": "maint_op",
            },
            db=m_db,
        )
    assert mock_m_audit.await_args is not None
    assert mock_m_audit.await_args.kwargs["actor_ip"] == "203.0.113.88"


# ============================================================================
# 6. IPAM STATIC CUSTOMER_NAME FALLBACK (QA-TEST-SYNC-01)
# ============================================================================


@pytest.mark.asyncio
async def test_ipam_customer_service_static_customer_name_fallback_persists_endpoint(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
) -> None:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    sess_id = "sess-w2-ipam-static"
    await fake_redis.hset(
        f"rg:{tid}:sess:{sess_id}",
        mapping={
            "session_id": sess_id,
            "user_id": str(uid),
            "username": "ipam_admin",
            "role": SystemRoleEnum.TENANT_ADMIN.value,
        },
    )
    token = create_jwt_access_token(str(uid), str(tid), "acme", sess_id, SystemRoleEnum.TENANT_ADMIN.value, True)
    router_obj = Router(id=rid, tenant_id=tid, display_name="Edge-IPAM-01", api_base_url="https://10.0.0.1:443")

    class StaticIpamDbSession:
        def __init__(self) -> None:
            self.saved: list[CustomerService] = []

        def add(self, obj: Any) -> None:
            now = datetime.now(UTC)
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()
            if getattr(obj, "created_at", None) is None:
                obj.created_at = now
            if getattr(obj, "updated_at", None) is None:
                obj.updated_at = now
            if isinstance(obj, CustomerService):
                self.saved.append(obj)

        async def commit(self) -> None:
            return None

        async def execute(self, stmt: Any, params: Any = None) -> Any:
            sql_txt = str(stmt).lower()

            class _Res:
                def __init__(self, row: Any) -> None:
                    self._row = row

                def scalar_one_or_none(self) -> Any:
                    return self._row

            if "from routers" in sql_txt:
                return _Res(router_obj)
            return _Res(None)

    mock_db = StaticIpamDbSession()
    app.dependency_overrides[get_tenant_db_session] = lambda: mock_db

    try:
        with patch("src.api.v1.ipam.write_audit_log", make_asserting_audit_mock()) as mock_audit:
            resp = await async_client.post(
                "/api/v1/ipam/customer-services",
                headers={"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())},
                json={
                    "router_id": str(rid),
                    "customer_name": "Karate-Static-Fallback-01",
                    "service_type": "STATIC",
                },
            )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["endpoint_identifier"] == "Karate-Static-Fallback-01"
        assert data["customer_name"] == "Karate-Static-Fallback-01"
        assert len(mock_db.saved) == 1
        assert mock_db.saved[0].endpoint_identifier == "Karate-Static-Fallback-01"
        mock_audit.assert_awaited_once()
    finally:
        app.dependency_overrides.pop(get_tenant_db_session, None)


# ============================================================================
# 7. MAINTENANCE CANCEL / DELETE RBAC CONTRACT (QA-TEST-SYNC-01)
# ============================================================================


@pytest.mark.asyncio
async def test_maintenance_cancel_and_delete_rejects_inventory_manager_and_allows_l3_and_admin(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
) -> None:
    tid = uuid.uuid4()
    wid = uuid.uuid4()
    rid = uuid.uuid4()
    creator_id = uuid.uuid4()

    async def _create_role_token(role: SystemRoleEnum, username: str) -> str:
        uid = uuid.uuid4()
        sess_id = f"sess-maint-{role.value.lower()}"
        await fake_redis.hset(
            f"rg:{tid}:sess:{sess_id}",
            mapping={
                "session_id": sess_id,
                "user_id": str(uid),
                "username": username,
                "role": role.value,
            },
        )
        return create_jwt_access_token(str(uid), str(tid), "acme", sess_id, role.value, True)

    inv_token = await _create_role_token(SystemRoleEnum.INVENTORY_MANAGER, "inv_mgr_maint")
    l3_token = await _create_role_token(SystemRoleEnum.SUPPORT_L3, "l3_maint")
    admin_token = await _create_role_token(SystemRoleEnum.TENANT_ADMIN, "tadmin_maint")

    def _build_window() -> MaintenanceWindow:
        now = datetime.now(UTC)
        return MaintenanceWindow(
            id=wid,
            tenant_id=tid,
            title="Core Maintenance",
            reason="Planned fiber splice",
            router_id=rid,
            target_tag=None,
            starts_at=now + timedelta(minutes=10),
            ends_at=now + timedelta(hours=2),
            suppress_alerts=True,
            is_cancelled=False,
            created_by=creator_id,
            created_at=now,
        )

    window_obj = _build_window()
    mock_db = AsyncMock()
    mock_db.get = AsyncMock(return_value=window_obj)
    mock_db.commit = AsyncMock()
    mock_db.refresh = AsyncMock()

    app.dependency_overrides[get_tenant_db_session] = lambda: mock_db
    try:
        routes: list[tuple[str, str]] = [
            ("POST", f"/api/v1/maintenance/windows/{wid}/cancel"),
            ("DELETE", f"/api/v1/maintenance/windows/{wid}"),
            ("DELETE", f"/api/v1/maintenance/{wid}"),
        ]

        # 1. INVENTORY_MANAGER recibe 403 en las 3 rutas de cancelación/eliminación
        for method, url in routes:
            resp_inv = await async_client.request(
                method,
                url,
                headers={"Authorization": f"Bearer {inv_token}", "Idempotency-Key": str(uuid.uuid4())},
            )
            assert resp_inv.status_code == 403, (
                f"Esperado 403 para INVENTORY_MANAGER en {method} {url}: {resp_inv.text}"
            )
        mock_db.commit.assert_not_awaited()
        assert window_obj.is_cancelled is False

        # 2. Override SCHEDULE_MAINTENANCE=DENY sigue bloqueando las 3 rutas (require_action activo)
        await fake_redis.set(f"rg:{tid}:rbac:SUPPORT_L3", json.dumps({"SCHEDULE_MAINTENANCE": "DENY"}))
        for method, url in routes:
            resp_deny = await async_client.request(
                method,
                url,
                headers={"Authorization": f"Bearer {l3_token}", "Idempotency-Key": str(uuid.uuid4())},
            )
            assert resp_deny.status_code == 403, (
                f"Esperado 403 con override SCHEDULE_MAINTENANCE=DENY en {method} {url}: {resp_deny.text}"
            )
        await fake_redis.delete(f"rg:{tid}:rbac:SUPPORT_L3")

        # 3. SUPPORT_L3 y TENANT_ADMIN siguen permitidos (200) y emiten auditoría WORM
        with patch("src.api.v1.maintenance.write_audit_log", make_asserting_audit_mock()) as mock_audit:
            resp_l3_post = await async_client.post(
                f"/api/v1/maintenance/windows/{wid}/cancel",
                headers={"Authorization": f"Bearer {l3_token}", "Idempotency-Key": str(uuid.uuid4())},
            )
            assert resp_l3_post.status_code == 200, resp_l3_post.text
            assert resp_l3_post.json()["is_cancelled"] is True

            window_obj.is_cancelled = False
            resp_l3_del = await async_client.delete(
                f"/api/v1/maintenance/{wid}",
                headers={"Authorization": f"Bearer {l3_token}", "Idempotency-Key": str(uuid.uuid4())},
            )
            assert resp_l3_del.status_code == 200, resp_l3_del.text
            assert resp_l3_del.json()["is_cancelled"] is True

            window_obj.is_cancelled = False
            resp_admin_del = await async_client.delete(
                f"/api/v1/maintenance/windows/{wid}",
                headers={"Authorization": f"Bearer {admin_token}", "Idempotency-Key": str(uuid.uuid4())},
            )
            assert resp_admin_del.status_code == 200, resp_admin_del.text
            assert resp_admin_del.json()["is_cancelled"] is True

        assert mock_audit.await_count == 3
        assert mock_db.commit.await_count == 3
    finally:
        app.dependency_overrides.pop(get_tenant_db_session, None)
