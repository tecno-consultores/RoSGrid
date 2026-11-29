# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Suite Completa de Pruebas Unitarias para Endpoints de Operaciones (Approvals, Backups, Bulk & Updates, Audit, Notification Channels)."""

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

import src.api.v1.approvals as api_approvals
import src.api.v1.audit as api_audit
import src.api.v1.backups as api_backups
import src.api.v1.bulk_and_updates as api_bulk
import src.api.v1.notification_channels as api_channels
from src.core.audit import GENESIS_AUDIT_HASH, compute_audit_record_hash
from src.core.crypto import encrypt_aes_gcm
from src.models.core import SystemRoleEnum
from src.models.inventory import Router
from src.models.operations import (
    AlertChannelTypeEnum,
    ApprovalRequest,
    ApprovalStatusEnum,
    AuditLog,
    BulkJob,
    BulkJobStatusEnum,
    ConfigTemplate,
    CriticalActionTypeEnum,
    NotificationChannel,
    RouterBackup,
)
from src.schemas.approvals import ApproveRequestPayload, RejectRequestPayload
from src.schemas.bulk_and_updates import (
    BulkJobCreateRequest,
    ConfigTemplateCreateRequest,
    RosUpdateExecuteRequest,
    TemplateRenderPreviewRequest,
)
from src.schemas.notifications import (
    NotificationChannelCreateRequest,
    NotificationChannelUpdateRequest,
    NotificationTestRequest,
)
from tests.conftest import make_asserting_audit_mock


@pytest.fixture
def fake_op_context() -> dict[str, Any]:
    t_id = uuid.uuid4()
    u_id = uuid.uuid4()
    r_id = uuid.uuid4()
    claims = {
        "tid": str(t_id),
        "sub": str(u_id),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "admin_test",
    }
    router_obj = Router(
        id=r_id,
        tenant_id=t_id,
        display_name="Edge-OP-Test",
        api_base_url="https://10.0.0.1:443",
        ros_version="7.16",
    )
    client = AsyncMock()
    client.get.return_value = {"ret": "ok"}
    client.post.return_value = {"ret": "ok"}
    client.put.return_value = {"ret": "ok"}
    client.patch.return_value = {"ret": "ok"}
    client.delete.return_value = {}
    client.close = AsyncMock()
    db = AsyncMock()
    db.add = MagicMock()
    db_exec_res = MagicMock()
    db_exec_res.scalar_one_or_none.return_value = None
    db.execute.return_value = db_exec_res

    async def fake_refresh(instance: Any) -> None:
        if getattr(instance, "id", None) is None:
            instance.id = uuid.uuid4()
        if getattr(instance, "created_at", None) is None:
            instance.created_at = datetime.now(UTC)
        if getattr(instance, "updated_at", None) is None:
            instance.updated_at = datetime.now(UTC)

    db.refresh.side_effect = fake_refresh

    return {
        "tenant_id": t_id,
        "user_id": u_id,
        "router_id": r_id,
        "claims": claims,
        "router": router_obj,
        "client": client,
        "db": db,
    }


# ============================================================================
# APPROVALS UNIT TESTS
# ============================================================================


@pytest.mark.asyncio
async def test_approvals_helpers_and_list(fake_op_context: dict[str, Any]) -> None:
    ctx = fake_op_context
    claims = ctx["claims"]
    db = ctx["db"]

    # _filter_approvals_by_role
    dummy_stmt = MagicMock()
    filtered = api_approvals._filter_approvals_by_role(claims, dummy_stmt)
    assert filtered is dummy_stmt

    op_claims = dict(claims)
    op_claims["rol"] = SystemRoleEnum.SUPPORT_L1.value
    filtered_l1 = api_approvals._filter_approvals_by_role(op_claims, dummy_stmt)
    dummy_stmt.where.assert_called_once()
    assert filtered_l1 is not None

    now_utc = datetime.now(UTC)
    # _verify_pending_and_not_expired
    app = ApprovalRequest(
        id=uuid.uuid4(),
        tenant_id=ctx["tenant_id"],
        action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
        status=ApprovalStatusEnum.REJECTED,
        summary="Test",
        requester_justification="Test",
        ros_rest_method="PUT",
        ros_rest_path="/ip/firewall/filter",
        request_payload={"chain": "input"},
        requested_by=ctx["user_id"],
        created_at=now_utc,
        expires_at=now_utc + timedelta(hours=1),
    )
    with pytest.raises(HTTPException) as exc_info:
        api_approvals._verify_pending_and_not_expired(app)
    assert exc_info.value.status_code == 400

    app.status = ApprovalStatusEnum.PENDING
    app.expires_at = now_utc - timedelta(hours=1)
    with pytest.raises(HTTPException):
        api_approvals._verify_pending_and_not_expired(app)
    assert app.status == ApprovalStatusEnum.EXPIRED

    # list_approvals
    app.expires_at = now_utc + timedelta(hours=1)
    app.status = ApprovalStatusEnum.PENDING
    mock_count_res = MagicMock()
    mock_count_res.scalar.return_value = 1
    mock_list_res = MagicMock()
    mock_list_res.scalars.return_value.all.return_value = [app]
    db.execute.side_effect = [mock_count_res, mock_list_res]

    res = await api_approvals.list_approvals(
        status_filter=ApprovalStatusEnum.PENDING, limit=10, offset=0, claims=claims, db=db
    )
    assert res.total == 1
    assert len(res.items) == 1

    # Test _execute_deferred_operation for PATCH, DELETE, POST, and unsupported
    async def fake_mut(client: Any, menu: Any, action: Any, coro_fn: Any, **kwargs: Any) -> Any:
        return await coro_fn()

    client_mock = AsyncMock()
    app_put = ApprovalRequest(
        ros_rest_method="PUT",
        ros_rest_path="/ip/address",
        request_payload={"address": "1.1.1.1/32"},
    )
    with patch("src.api.v1.approvals.execute_safe_mutation", side_effect=fake_mut):
        await api_approvals._execute_deferred_operation(client_mock, app_put)
        client_mock.put.assert_called_once()

    app_patch = ApprovalRequest(
        ros_rest_method="PATCH",
        ros_rest_path="/ip/dns",
        request_payload={"servers": "1.1.1.1"},
    )
    with patch("src.api.v1.approvals.execute_safe_mutation", side_effect=fake_mut):
        await api_approvals._execute_deferred_operation(client_mock, app_patch)
        client_mock.patch.assert_called_once()

    app_del = ApprovalRequest(
        ros_rest_method="DELETE",
        ros_rest_path="/ip/address/*1",
        request_payload={},
    )
    with patch("src.api.v1.approvals.execute_safe_mutation", side_effect=fake_mut):
        await api_approvals._execute_deferred_operation(client_mock, app_del)
        client_mock.delete.assert_called_once()

    app_post = ApprovalRequest(
        ros_rest_method="POST",
        ros_rest_path="/system/reboot",
        request_payload={},
    )
    with patch("src.api.v1.approvals.execute_safe_mutation", side_effect=fake_mut):
        await api_approvals._execute_deferred_operation(client_mock, app_post)
        client_mock.post.assert_called_once()

    app_invalid = ApprovalRequest(
        ros_rest_method="HEAD",
        ros_rest_path="/test",
        request_payload={},
    )
    with patch("src.api.v1.approvals.execute_safe_mutation", side_effect=fake_mut):
        with pytest.raises(ValueError):
            await api_approvals._execute_deferred_operation(client_mock, app_invalid)


@pytest.mark.asyncio
async def test_approvals_approve_and_reject(fake_op_context: dict[str, Any]) -> None:
    ctx = fake_op_context
    claims = ctx["claims"]
    db = ctx["db"]
    fake_req = MagicMock()
    fake_req.client.host = "127.0.0.1"

    now_utc = datetime.now(UTC)
    app = ApprovalRequest(
        id=uuid.uuid4(),
        tenant_id=ctx["tenant_id"],
        router_id=ctx["router_id"],
        action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
        status=ApprovalStatusEnum.PENDING,
        summary="Test rule",
        requester_justification="Required",
        ros_rest_method="PUT",
        ros_rest_path="ip/firewall/filter",
        request_payload={"chain": "input"},
        requested_by=uuid.uuid4(),  # Different from checker
        created_at=now_utc,
        expires_at=now_utc + timedelta(hours=1),
    )
    db.get.return_value = app

    with (
        patch("src.api.v1.approvals.get_router_and_client", return_value=(ctx["router"], ctx["client"])),
        patch("src.api.v1.approvals.execute_safe_mutation", return_value={"ret": "*1"}),
        patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_app_audit,
    ):
        approve_payload = ApproveRequestPayload(review_comment="Approved for maintenance")
        app_res = await api_approvals.approve_request(app.id, approve_payload, fake_req, claims=claims, db=db)
        assert app_res.status == ApprovalStatusEnum.APPROVED_AND_EXECUTED.value
        mock_app_audit.assert_awaited()

        # Test SoD violation (checker == requester)
        app.status = ApprovalStatusEnum.PENDING
        app.requested_by = ctx["user_id"]
        with pytest.raises(HTTPException) as exc_info:
            await api_approvals.approve_request(app.id, approve_payload, fake_req, claims=claims, db=db)
        assert exc_info.value.status_code == 403

        # Test reject_request
        app.requested_by = uuid.uuid4()
        reject_payload = RejectRequestPayload(review_comment="Not justified")
        rej_res = await api_approvals.reject_request(app.id, reject_payload, fake_req, claims=claims, db=db)
        assert rej_res.status == ApprovalStatusEnum.REJECTED.value

        # Approve not found -> 404
        db.get.return_value = None
        with pytest.raises(HTTPException) as exc_nf:
            await api_approvals.approve_request(uuid.uuid4(), approve_payload, fake_req, claims=claims, db=db)
        assert exc_nf.value.status_code == 404

        # Reject not found -> 404
        with pytest.raises(HTTPException) as exc_rnf:
            await api_approvals.reject_request(uuid.uuid4(), reject_payload, fake_req, claims=claims, db=db)
        assert exc_rnf.value.status_code == 404

        # Reject when not pending -> 400
        app.status = ApprovalStatusEnum.REJECTED
        db.get.return_value = app
        with pytest.raises(HTTPException) as exc_np:
            await api_approvals.reject_request(app.id, reject_payload, fake_req, claims=claims, db=db)
        assert exc_np.value.status_code == 400


# ============================================================================
# BACKUPS UNIT TESTS
# ============================================================================


@pytest.mark.asyncio
async def test_backups_helpers_and_diff(fake_op_context: dict[str, Any]) -> None:
    ctx = fake_op_context
    claims = ctx["claims"]
    db = AsyncMock()

    # RSC comments cleaning
    raw_rsc = "# oct/15/2026 by RouterOS\n/ip address\nadd address=10.0.0.1/24\n"
    cleaned = api_backups.clean_rsc_export_comments(raw_rsc)
    assert "#" not in cleaned
    assert "/ip address" in cleaned

    assert api_backups._extract_raw_rsc_text("string_res") == "string_res"
    assert api_backups._extract_raw_rsc_text(["line1", "line2"]) == "line1\nline2"
    assert api_backups._extract_raw_rsc_text({"ret": "ok"}) == "ok"

    added, removed, diff_lines = api_backups._compute_diff_stats(["a", "b"], ["a", "c"])
    assert added == 1
    assert removed == 1
    hunks = api_backups._build_side_by_side_hunks(diff_lines)
    assert len(hunks) >= 1

    # list_backups
    b_id = uuid.uuid4()
    aad = f"{ctx['tenant_id']}:{ctx['router_id']}".encode()
    ct, iv, tag = encrypt_aes_gcm(cleaned.encode("utf-8"), aad)
    backup_obj = RouterBackup(
        id=b_id,
        tenant_id=ctx["tenant_id"],
        router_id=ctx["router_id"],
        backup_type="MANUAL_OPERATOR",
        ros_version_at_backup="7.16",
        rsc_sha256_hash="hash123",
        rsc_size_bytes=len(cleaned),
        rsc_ciphertext=ct,
        rsc_iv=iv,
        rsc_tag=tag,
        diff_lines_added=0,
        diff_lines_removed=0,
        created_at=datetime.now(UTC),
        last_verified_identical_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    mock_list = MagicMock()
    mock_list.scalars.return_value.all.return_value = [backup_obj]
    db.execute.return_value = mock_list

    b_list = await api_backups.list_backups(ctx["router_id"], claims=claims, db=db)
    assert len(b_list.items) == 1

    # get_backup_diff against LIVE
    db.get.return_value = backup_obj
    with patch("src.api.v1.backups.get_router_and_client", return_value=(ctx["router"], ctx["client"])):
        ctx["client"].post.return_value = "/ip address\nadd address=10.0.0.2/24"
        diff_res = await api_backups.get_backup_diff(
            ctx["router_id"], base_backup_id=b_id, target_backup_id="LIVE", claims=claims, db=db
        )
        assert diff_res.target_backup_id == "LIVE"
        assert diff_res.lines_added >= 1

    # Target backup by UUID
    target_b_id = uuid.uuid4()
    target_backup_obj = RouterBackup(
        id=target_b_id,
        tenant_id=ctx["tenant_id"],
        router_id=ctx["router_id"],
        backup_type="MANUAL_OPERATOR",
        ros_version_at_backup="7.16",
        rsc_sha256_hash="hash456",
        rsc_size_bytes=len(cleaned),
        rsc_ciphertext=ct,
        rsc_iv=iv,
        rsc_tag=tag,
        diff_lines_added=0,
        diff_lines_removed=0,
        created_at=datetime.now(UTC),
        last_verified_identical_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    db.get.side_effect = [backup_obj, target_backup_obj]
    diff_res_uuid = await api_backups.get_backup_diff(
        ctx["router_id"], base_backup_id=b_id, target_backup_id=str(target_b_id), claims=claims, db=db
    )
    assert diff_res_uuid.target_backup_id == str(target_b_id)

    # Invalid UUID
    db.get.side_effect = None
    db.get.return_value = backup_obj
    with pytest.raises(HTTPException) as exc_diff:
        await api_backups.get_backup_diff(
            ctx["router_id"], base_backup_id=b_id, target_backup_id="not-a-valid-uuid", claims=claims, db=db
        )
    assert exc_diff.value.status_code == 400

    # Base backup not found -> 404
    db.get.return_value = None
    with pytest.raises(HTTPException) as exc_b404:
        await api_backups.get_backup_diff(
            ctx["router_id"], base_backup_id=uuid.uuid4(), target_backup_id="LIVE", claims=claims, db=db
        )
    assert exc_b404.value.status_code == 404

    # Target backup UUID not found -> 404
    db.get.side_effect = [backup_obj, None]
    with pytest.raises(HTTPException) as exc_t404:
        await api_backups.get_backup_diff(
            ctx["router_id"], base_backup_id=b_id, target_backup_id=str(uuid.uuid4()), claims=claims, db=db
        )
    assert exc_t404.value.status_code == 404


@pytest.mark.asyncio
async def test_backups_trigger_deduplication(fake_op_context: dict[str, Any]) -> None:
    ctx = fake_op_context
    claims = ctx["claims"]
    db = AsyncMock()
    db.add = MagicMock()
    fake_req = MagicMock()
    fake_req.client.host = "127.0.0.1"

    ctx["client"].post.return_value = "/ip address\nadd address=10.0.0.1/24"

    # 1. First trigger creates new backup
    mock_latest = MagicMock()
    mock_latest.scalar_one_or_none.return_value = None
    db.execute.return_value = mock_latest

    with (
        patch("src.api.v1.backups.get_router_and_client", return_value=(ctx["router"], ctx["client"])),
        patch("src.api.v1.backups.write_audit_log", make_asserting_audit_mock()) as mock_bkp_audit,
    ):
        res_create = await api_backups.trigger_backup(ctx["router_id"], fake_req, claims=claims, db=db)
        assert res_create.status == "CREATED"
        mock_bkp_audit.assert_awaited()

        # 2. Second trigger with identical content deduplicates
        existing_backup = RouterBackup(
            id=uuid.uuid4(),
            tenant_id=ctx["tenant_id"],
            router_id=ctx["router_id"],
            rsc_sha256_hash=res_create.rsc_sha256_hash,
            created_at=datetime.now(UTC),
        )
        mock_latest_dup = MagicMock()
        mock_latest_dup.scalar_one_or_none.return_value = existing_backup
        db.execute.return_value = mock_latest_dup

        res_dedup = await api_backups.trigger_backup(ctx["router_id"], fake_req, claims=claims, db=db)
        assert res_dedup.status == "IDENTICAL_SKIPPED_DEDUPLICATED"


# ============================================================================
# BULK OPERATIONS & UPDATES UNIT TESTS
# ============================================================================


@pytest.mark.asyncio
async def test_bulk_templates_and_jobs(fake_op_context: dict[str, Any]) -> None:
    ctx = fake_op_context
    claims = ctx["claims"]
    db = ctx["db"]

    # Template steps rendering
    steps = [{"method": "PUT", "path": "/ip/address", "data": {"address": "{{ ip_addr }}"}}]
    rendered = api_bulk._render_template_steps(steps, {"ip_addr": "10.10.10.1/24"})
    assert rendered[0]["data"]["address"] == "10.10.10.1/24"

    # Template CRUD
    t_id = uuid.uuid4()
    now_utc = datetime.now(UTC)
    tmpl = ConfigTemplate(
        id=t_id,
        tenant_id=ctx["tenant_id"],
        name="Base DNS",
        category="NETWORK",
        description="Base template",
        variables_schema=[{"name": "dns", "type": "string"}],
        rest_steps_template=[{"method": "PATCH", "path": "/ip/dns", "data": {"servers": "{{ dns }}"}}],
        requires_safemode=True,
        created_by=ctx["user_id"],
        created_at=now_utc,
        updated_at=now_utc,
    )
    mock_t_list = MagicMock()
    mock_t_list.scalars.return_value.all.return_value = [tmpl]
    mock_t_list.scalar_one_or_none.return_value = None
    db.execute.return_value = mock_t_list

    t_list = await api_bulk.list_templates(claims=claims, db=db)
    assert len(t_list) == 1

    # Test presets endpoint
    presets = await api_bulk.list_template_presets(claims=claims)
    assert len(presets) >= 4
    ntp_preset = next(p for p in presets if p["name"] == "CLIENTE_NTP")
    assert ntp_preset["category"] == "SYSTEM"
    assert ntp_preset["description"] == "Activa el cliente NTP"
    assert len(ntp_preset["variables_schema"]) == 4
    assert len(ntp_preset["rest_steps_template"]) == 5
    assert ntp_preset["rest_steps_template"][0]["endpoint"] == "system/ntp/client/set"
    assert ntp_preset["rest_steps_template"][0]["method"] == "POST"
    assert ntp_preset["rest_steps_template"][1]["endpoint"] == "system/ntp/client/servers"

    syslog_preset = next(p for p in presets if p["name"] == "SYSLOG_CENTRALIZADO_ROSGRID")
    assert syslog_preset["category"] == "SECURITY"
    assert "Syslog remoto" in syslog_preset["description"]
    assert len(syslog_preset["variables_schema"]) == 2
    assert syslog_preset["variables_schema"][0]["key"] == "rosgrid_server_ip"
    assert syslog_preset["variables_schema"][1]["key"] == "rosgrid_syslog_port"
    assert len(syslog_preset["rest_steps_template"]) == 11
    assert syslog_preset["rest_steps_template"][0]["endpoint"] == "system/logging/action"
    assert syslog_preset["rest_steps_template"][0]["method"] == "PUT"
    assert syslog_preset["rest_steps_template"][1]["endpoint"] == "system/logging"
    assert syslog_preset["rest_steps_template"][1]["method"] == "PUT"
    assert syslog_preset["requires_safemode"] is True

    # Test seed_default_templates
    seed_res = await api_bulk.seed_default_templates(claims=claims, db=db)
    assert len(seed_res) >= 1

    create_payload = ConfigTemplateCreateRequest(
        name="New Template",
        category="SECURITY",
        description="Security template",
        variables_schema=[],
        rest_steps_template=[{"method": "PUT", "path": "/ip/service"}],
        requires_safemode=False,
    )
    fake_req = MagicMock()
    fake_req.client.host = "127.0.0.1"
    fake_req.headers.get.return_value = "Pytest-Client"
    c_res = await api_bulk.create_template(create_payload, fake_req, claims=claims, db=db)
    assert c_res.name == "New Template"

    # Test update and delete template
    update_payload = api_bulk.ConfigTemplateUpdateRequest(description="Updated description")
    db.get.return_value = tmpl
    u_res = await api_bulk.update_template(t_id, update_payload, fake_req, claims=claims, db=db)
    assert u_res.description == "Updated description"

    await api_bulk.delete_template(t_id, fake_req, claims=claims, db=db)

    db.get.return_value = tmpl
    prev_res = await api_bulk.preview_template(
        t_id, TemplateRenderPreviewRequest(variables={"dns": "1.1.1.1"}), claims=claims, db=db
    )
    assert prev_res.rendered_steps[0]["data"]["servers"] == "1.1.1.1"

    # Bulk Jobs
    job_create = BulkJobCreateRequest(
        title="Deploy DNS",
        job_type="TEMPLATE_ROLLOUT",
        template_id=t_id,
        target_router_ids=[str(ctx["router_id"])],
        execution_parameters={"dns": "8.8.8.8"},
    )
    mock_job = BulkJob(
        id=uuid.uuid4(),
        tenant_id=ctx["tenant_id"],
        job_type="TEMPLATE_ROLLOUT",
        title="Deploy DNS",
        status=BulkJobStatusEnum.QUEUED,
        template_id=t_id,
        execution_parameters={"dns": "8.8.8.8"},
        target_router_ids=[str(ctx["router_id"])],
        total_routers=1,
        succeeded_count=0,
        failed_count=0,
        created_by=ctx["user_id"],
        created_at=datetime.now(UTC),
    )
    db.get.side_effect = lambda model, _id: tmpl if model is ConfigTemplate else mock_job
    mock_tpl_check = MagicMock()
    mock_tpl_check.scalar_one_or_none.return_value = tmpl
    mock_r_ids = MagicMock()
    mock_r_ids.scalars.return_value.all.return_value = [ctx["router_id"]]
    mock_items = MagicMock()
    mock_items.scalars.return_value.all.return_value = []
    mock_r_miss = MagicMock()
    mock_r_miss.scalar_one_or_none.return_value = None
    db.execute.side_effect = [mock_tpl_check, mock_r_ids, mock_items, mock_r_miss, mock_items]

    with patch("src.api.v1.bulk_and_updates.write_audit_log", make_asserting_audit_mock()) as mock_bulk_audit:
        job_detail = await api_bulk.create_bulk_job(job_create, claims=claims, db=db)
        assert job_detail.status == BulkJobStatusEnum.QUEUED.value
        mock_bulk_audit.assert_awaited_once()
    db.execute.side_effect = None

    # Test _resolve_target_router_ids by target_role
    req_role = BulkJobCreateRequest(
        title="Role job",
        job_type="TEMPLATE_ROLLOUT",
        template_id=t_id,
        target_role="EDGE_AGGREGATION",
        execution_parameters={},
    )
    mock_r_res = MagicMock()
    mock_r_res.scalars.return_value.all.return_value = [ctx["router_id"]]
    db.execute.return_value = mock_r_res
    r_ids = await api_bulk._resolve_target_router_ids(db, ctx["tenant_id"], req_role)
    assert r_ids == [ctx["router_id"]]

    # by target_tag
    req_tag = BulkJobCreateRequest(
        title="Tag job",
        job_type="TEMPLATE_ROLLOUT",
        template_id=t_id,
        target_tag="datacenter",
        execution_parameters={},
    )
    r_tag_ids = await api_bulk._resolve_target_router_ids(db, ctx["tenant_id"], req_tag)
    assert r_tag_ids == [ctx["router_id"]]

    # missing criteria raises 400
    req_none = BulkJobCreateRequest(
        title="None job",
        job_type="TEMPLATE_ROLLOUT",
        template_id=t_id,
        execution_parameters={},
    )
    with pytest.raises(HTTPException):
        await api_bulk._resolve_target_router_ids(db, ctx["tenant_id"], req_none)

    # L2 role creates job with AWAITING_APPROVAL status (requires explicit UserRouterPermission)
    import time

    import pyotp

    from src.models.core import User, UserRouterPermission

    l2_claims = dict(claims)
    l2_claims["rol"] = SystemRoleEnum.SUPPORT_L2.value
    mock_l2_job = BulkJob(
        id=uuid.uuid4(),
        tenant_id=ctx["tenant_id"],
        job_type="TEMPLATE_ROLLOUT",
        title="Deploy DNS",
        status=BulkJobStatusEnum.AWAITING_APPROVAL,
        template_id=t_id,
        execution_parameters={"dns": "8.8.8.8"},
        target_router_ids=[str(ctx["router_id"])],
        total_routers=1,
        succeeded_count=0,
        failed_count=0,
        created_by=ctx["user_id"],
        created_at=datetime.now(UTC),
    )
    db.get.side_effect = lambda model, _id: tmpl if model is ConfigTemplate else mock_l2_job
    perm_l2 = UserRouterPermission(
        tenant_id=ctx["tenant_id"],
        user_id=ctx["user_id"],
        router_id=ctx["router_id"],
        can_read=True,
        can_write_layer1=True,
        can_write_layer2=True,
    )
    mock_tpl_res = MagicMock()
    mock_tpl_res.scalar_one_or_none.return_value = tmpl
    mock_perm_res = MagicMock()
    mock_perm_res.scalar_one_or_none.return_value = perm_l2
    mock_items_l2 = MagicMock()
    mock_items_l2.scalars.return_value.all.return_value = []
    db.execute.side_effect = [mock_tpl_res, mock_perm_res, mock_r_ids, mock_items_l2]
    with patch("src.api.v1.bulk_and_updates.write_audit_log", make_asserting_audit_mock()) as mock_l2_audit:
        job_l2 = await api_bulk.create_bulk_job(job_create, claims=l2_claims, db=db)
        mock_l2_audit.assert_awaited_once()
    assert job_l2.status == BulkJobStatusEnum.AWAITING_APPROVAL.value
    db.execute.side_effect = None
    db.get.side_effect = None

    # preview_template 404
    db.get.return_value = None
    with pytest.raises(HTTPException) as exc_p404:
        await api_bulk.preview_template(uuid.uuid4(), TemplateRenderPreviewRequest(variables={}), claims=claims, db=db)
    assert exc_p404.value.status_code == 404

    # create_bulk_job 400 when no target routers resolved
    db.get.side_effect = lambda model, _id: tmpl if model is ConfigTemplate else mock_job
    with patch("src.api.v1.bulk_and_updates._resolve_target_router_ids", return_value=[]):
        with pytest.raises(HTTPException) as exc_no_r:
            await api_bulk.create_bulk_job(job_create, claims=claims, db=db)
        assert exc_no_r.value.status_code == 400
    db.get.side_effect = None

    # get_bulk_job 404
    db.get.return_value = None
    with pytest.raises(HTTPException) as exc_j404:
        await api_bulk.get_bulk_job(uuid.uuid4(), claims=claims, db=db)
    assert exc_j404.value.status_code == 404

    # Fleet update status and execution (with Step-Up 2FA mandatory check)
    mock_routers = MagicMock()
    mock_routers.scalars.return_value.all.return_value = [ctx["router"]]
    db.execute.return_value = mock_routers
    fleet_status = await api_bulk.get_fleet_updates_status(claims=claims, db=db)
    assert fleet_status.total_routers == 1

    totp_secret = pyotp.random_base32()
    t_aad = f"{ctx['tenant_id']}:{ctx['user_id']}".encode()
    t_ct, t_iv, t_tag = encrypt_aes_gcm(totp_secret.encode("utf-8"), t_aad)
    admin_user = User(
        id=ctx["user_id"],
        tenant_id=ctx["tenant_id"],
        username="admin_test",
        email="admin@test.local",
        password_hash="h",
        role=SystemRoleEnum.TENANT_ADMIN,
        is_active=True,
        is_locked=False,
        totp_enabled=True,
        totp_secret_ciphertext=t_ct,
        totp_secret_iv=t_iv,
        totp_secret_tag=t_tag,
    )
    db.get.return_value = admin_user
    totp_gen = pyotp.TOTP(totp_secret)
    now_ts = int(time.time())

    # Without totp_code -> 400
    with pytest.raises(HTTPException) as exc_no_totp:
        await api_bulk.execute_fleet_updates(
            RosUpdateExecuteRequest(router_ids=[ctx["router_id"]], auto_upgrade_firmware=True),
            claims=claims,
            db=db,
        )
    assert exc_no_totp.value.status_code == 400

    with (
        patch("src.api.v1.bulk_and_updates.get_router_and_client", return_value=(ctx["router"], ctx["client"])),
        patch("src.api.v1.bulk_and_updates._perform_pre_upgrade_backup", return_value=True),
        patch("src.api.v1.bulk_and_updates.write_audit_log", make_asserting_audit_mock()) as mock_up_audit,
    ):
        exec_payload = RosUpdateExecuteRequest(
            router_ids=[ctx["router_id"]],
            auto_upgrade_firmware=True,
            totp_code=totp_gen.at(now_ts - 30),
        )
        up_res = await api_bulk.execute_fleet_updates(exec_payload, claims=claims, db=db)
        assert up_res.status == "COMPLETED"
        mock_up_audit.assert_awaited_once()

    # Fleet updates: pre-backup fails -> ABORTED_PRE_BACKUP_FAILED
    with (
        patch("src.api.v1.bulk_and_updates.get_router_and_client", return_value=(ctx["router"], ctx["client"])),
        patch("src.api.v1.bulk_and_updates._perform_pre_upgrade_backup", return_value=False),
        patch("src.api.v1.bulk_and_updates.write_audit_log", make_asserting_audit_mock()) as mock_abort_audit,
    ):
        exec_fail = await api_bulk.execute_fleet_updates(
            RosUpdateExecuteRequest(
                router_ids=[ctx["router_id"]],
                auto_upgrade_firmware=True,
                totp_code=totp_gen.now(),
            ),
            claims=claims,
            db=db,
        )
        assert exec_fail.results[0]["status"] == "ABORTED_PRE_BACKUP_FAILED"
        mock_abort_audit.assert_awaited_once()

    # Fleet updates: exception -> FAILED
    with (
        patch("src.api.v1.bulk_and_updates.get_router_and_client", side_effect=RuntimeError("MikroTik timeout")),
        patch("src.api.v1.bulk_and_updates.write_audit_log", make_asserting_audit_mock()) as mock_err_audit,
    ):
        exec_err = await api_bulk.execute_fleet_updates(
            RosUpdateExecuteRequest(
                router_ids=[ctx["router_id"]],
                auto_upgrade_firmware=True,
                totp_code=totp_gen.at(now_ts + 30),
            ),
            claims=claims,
            db=db,
        )
        assert exec_err.results[0]["status"] == "FAILED"
        mock_err_audit.assert_awaited_once()

    # Test _execute_single_step: auto-redirección de snmp a snmp/set
    ctx["client"].post.reset_mock()
    step_snmp = {"method": "PATCH", "endpoint": "snmp", "payload": {"enabled": "yes"}}
    await api_bulk._execute_single_step(ctx["client"], step_snmp)
    ctx["client"].post.assert_awaited_once_with("snmp/set", {"enabled": "yes"})

    # Test _execute_single_step: idempotencia en system/logging/action ante 'already exists'
    from src.mikrotik.client import MikrotikApiError

    ctx["client"].put.side_effect = MikrotikApiError(400, "failure: action already exists with such a name")
    ctx["client"].get.return_value = [{"name": "rosgridsyslog", ".id": "*A"}]
    ctx["client"].patch.reset_mock()
    step_syslog_act = {
        "method": "PUT",
        "endpoint": "system/logging/action",
        "payload": {"name": "rosgridsyslog", "remote": "10.0.0.99"},
    }
    await api_bulk._execute_single_step(ctx["client"], step_syslog_act)
    ctx["client"].patch.assert_awaited_once_with(
        "system/logging/action/*A", {"name": "rosgridsyslog", "remote": "10.0.0.99"}
    )

    # Test _execute_single_step: tolerancia ante 'duplicate address' en servidores NTP
    ctx["client"].put.side_effect = MikrotikApiError(400, "failure: duplicate address")
    step_ntp = {"method": "PUT", "endpoint": "system/ntp/client/servers", "payload": {"address": "1.1.1.1"}}
    res_ntp_dup = await api_bulk._execute_single_step(ctx["client"], step_ntp)
    assert res_ntp_dup == []
    ctx["client"].put.side_effect = None


# ============================================================================
# AUDIT CONSOLE UNIT TESTS
# ============================================================================


@pytest.mark.asyncio
async def test_audit_filters_and_integrity(fake_op_context: dict[str, Any]) -> None:
    ctx = fake_op_context
    claims = ctx["claims"]
    db = AsyncMock()

    # Filter helpers
    stmt = MagicMock()
    stmt.where.return_value = stmt
    api_audit._apply_audit_filters(stmt, ctx["user_id"], ctx["router_id"], "SECURITY", "LOGIN")
    assert stmt.where.call_count == 4

    stmt_date = MagicMock()
    stmt_date.where.return_value = stmt_date
    now = datetime.now(UTC)
    api_audit._apply_date_filters(stmt_date, now, now, 200)
    assert stmt_date.where.call_count == 3

    # WORM chain integrity verification (16-field parity con src.core.audit)
    payload_rec = {
        "tenant_id": str(ctx["tenant_id"]),
        "actor_user_id": str(ctx["user_id"]),
        "actor_username": "admin",
        "actor_role": SystemRoleEnum.TENANT_ADMIN.value,
        "actor_ip": "127.0.0.1",
        "event_category": "AUTH",
        "event_action": "LOGIN",
        "router_id": None,
        "ros_rest_method": None,
        "ros_rest_endpoint": None,
        "idempotency_key": None,
        "status_code": 200,
        "error_message": None,
        "before_state": None,
        "after_state": None,
        "seq_num": 1,
    }
    rec_hash = compute_audit_record_hash(GENESIS_AUDIT_HASH, payload_rec)
    rec1 = AuditLog(
        id=uuid.uuid4(),
        tenant_id=ctx["tenant_id"],
        actor_user_id=ctx["user_id"],
        actor_username="admin",
        actor_role=SystemRoleEnum.TENANT_ADMIN,
        actor_ip="127.0.0.1",
        event_category="AUTH",
        event_action="LOGIN",
        status_code=200,
        seq_num=1,
        prev_record_hash=GENESIS_AUDIT_HASH,
        record_sha256_hash=rec_hash,
        created_at=datetime.now(UTC),
    )

    assert api_audit._verify_single_audit_record(rec1, GENESIS_AUDIT_HASH) is True
    assert api_audit._verify_single_audit_record(rec1, "wrong_prev") is False

    # verify_audit_integrity endpoint
    mock_chain = MagicMock()
    mock_chain.scalars.return_value.all.return_value = [rec1]
    db.execute.return_value = mock_chain

    intact_res = await api_audit.verify_audit_integrity(claims=claims, db=db)
    assert intact_res.integrity_status == "VERIFIED_INTACT"
    assert intact_res.verified_records_count == 1

    # list_audit_logs and export_audit_logs
    mock_count = MagicMock()
    mock_count.scalar.return_value = 1
    db.execute.side_effect = [mock_count, mock_chain]
    logs_res = await api_audit.list_audit_logs(limit=10, offset=0, claims=claims, db=db)
    assert logs_res.total == 1

    db.execute.side_effect = None
    db.execute.return_value = mock_chain
    csv_resp = await api_audit.export_audit_logs(export_format="csv", claims=claims, db=db)
    assert csv_resp.headers["Content-Disposition"].endswith('.csv"')
    assert "X-Audit-Digest" in csv_resp.headers

    json_resp = await api_audit.export_audit_logs(export_format="json", claims=claims, db=db)
    assert json_resp.headers["Content-Disposition"].endswith('.json"')


# ============================================================================
# NOTIFICATION CHANNELS UNIT TESTS
# ============================================================================


@pytest.mark.asyncio
async def test_notification_channels_crud(fake_op_context: dict[str, Any]) -> None:
    ctx = fake_op_context
    claims = ctx["claims"]
    db = ctx["db"]

    ch_id = uuid.uuid4()
    conf = {"bot_token": "secret_token", "chat_id": "123456"}
    ct, iv, tag = api_channels._encrypt_channel_config(ctx["tenant_id"], ch_id, conf)

    now_utc = datetime.now(UTC)
    channel = NotificationChannel(
        id=ch_id,
        tenant_id=ctx["tenant_id"],
        name="Telegram NOC",
        channel_type=AlertChannelTypeEnum.TELEGRAM_BOT,
        is_enabled=True,
        config_ciphertext=ct,
        config_iv=iv,
        config_tag=tag,
        subscribed_events=["ROUTER_OFFLINE", "CPU_OVERLOAD"],
        created_at=now_utc,
        updated_at=now_utc,
    )

    decrypted = api_channels._decrypt_channel_config(ctx["tenant_id"], channel)
    assert decrypted["bot_token"] == "secret_token"

    mock_ch_list = MagicMock()
    mock_ch_list.scalars.return_value.all.return_value = [channel]
    db.execute.return_value = mock_ch_list

    ch_list = await api_channels.list_channels(claims=claims, db=db)
    assert len(ch_list) == 1
    assert ch_list[0].config_summary.get("chat_id") == "123456"
    assert ch_list[0].config_summary.get("has_bot_token") is True

    create_payload = NotificationChannelCreateRequest(
        name="Webhook NOC",
        channel_type="GENERIC_WEBHOOK",
        is_enabled=True,
        config={"webhook_url": "https://hooks.example.com/alerts"},
        subscribed_events=["ALL"],
    )
    new_ch = await api_channels.create_channel(create_payload, claims=claims, db=db)
    assert new_ch.name == "Webhook NOC"
    assert new_ch.config_summary.get("webhook_url") == "https://hooks.example.com/alerts"

    db.get.return_value = channel
    up_payload = NotificationChannelUpdateRequest(name="Telegram NOC Updated", is_enabled=False)
    up_ch = await api_channels.update_channel(ch_id, up_payload, claims=claims, db=db)
    assert up_ch.name == "Telegram NOC Updated"
    # Update config with new token and chat_id
    up_cfg_payload = NotificationChannelUpdateRequest(config={"bot_token": "updated_token", "chat_id": "999"})
    up_cfg_ch = await api_channels.update_channel(ch_id, up_cfg_payload, claims=claims, db=db)
    assert up_cfg_ch is not None
    # Update config preserving existing secret (secret omitted or empty)
    up_preserve_payload = NotificationChannelUpdateRequest(config={"chat_id": "888", "bot_token": ""})
    up_preserve_ch = await api_channels.update_channel(ch_id, up_preserve_payload, claims=claims, db=db)
    assert up_preserve_ch is not None
    # Verify the preserved token by decrypting
    decrypted_merged = api_channels._decrypt_channel_config(ctx["tenant_id"], channel)
    assert decrypted_merged["chat_id"] == "888"
    assert decrypted_merged["bot_token"] == "updated_token"

    # Test Telegram channel dispatch
    with patch("src.api.v1.notification_channels._dispatch_telegram", new_callable=AsyncMock) as mock_tg:
        test_res = await api_channels.test_channel(ch_id, NotificationTestRequest(), claims=claims, db=db)
        assert test_res.status == "SUCCESS"
        assert "Telegram" in test_res.detail
        mock_tg.assert_awaited_once()

    # Test SMTP channel dispatch (Success and Failure)
    smtp_ch_id = uuid.uuid4()
    smtp_channel = NotificationChannel(
        id=smtp_ch_id,
        tenant_id=ctx["tenant_id"],
        name="SMTP NOC",
        channel_type=AlertChannelTypeEnum.SMTP_EMAIL,
        is_enabled=True,
        config_ciphertext=ct,
        config_iv=iv,
        config_tag=tag,
        subscribed_events=["ALL"],
        created_at=now_utc,
        updated_at=now_utc,
    )
    db.get.return_value = smtp_channel
    with patch(
        "src.api.v1.notification_channels._decrypt_channel_config",
        return_value={"smtp_host": "smtp.mail.com", "to_emails": ["admin@mail.com"]},
    ):
        with patch("src.api.v1.notification_channels._dispatch_smtp_sync") as mock_smtp_sync:
            test_smtp_ok = await api_channels.test_channel(smtp_ch_id, NotificationTestRequest(), claims=claims, db=db)
            assert test_smtp_ok.status == "SUCCESS"
            assert "Correo de prueba enviado con éxito" in test_smtp_ok.detail
            mock_smtp_sync.assert_called_once()

        # SMTP dispatch failure
        with patch("src.api.v1.notification_channels._dispatch_smtp_sync", side_effect=Exception("SMTP Auth Failed")):
            test_smtp_fail = await api_channels.test_channel(
                smtp_ch_id, NotificationTestRequest(), claims=claims, db=db
            )
            assert test_smtp_fail.status == "FAILED"
            assert "SMTP Auth Failed" in test_smtp_fail.detail

    # Test Webhook dispatch
    webhook_ch_id = uuid.uuid4()
    webhook_channel = NotificationChannel(
        id=webhook_ch_id,
        tenant_id=ctx["tenant_id"],
        name="Webhook NOC",
        channel_type=AlertChannelTypeEnum.GENERIC_WEBHOOK,
        is_enabled=True,
        config_ciphertext=ct,
        config_iv=iv,
        config_tag=tag,
        subscribed_events=["ALL"],
        created_at=now_utc,
        updated_at=now_utc,
    )
    db.get.return_value = webhook_channel
    with patch(
        "src.api.v1.notification_channels._decrypt_channel_config",
        return_value={"webhook_url": "https://hooks.example.com"},
    ):
        with patch("src.api.v1.notification_channels._dispatch_webhook", new_callable=AsyncMock) as mock_wh:
            test_wh_ok = await api_channels.test_channel(webhook_ch_id, NotificationTestRequest(), claims=claims, db=db)
            assert test_wh_ok.status == "SUCCESS"
            assert "Webhook de prueba despachado con éxito" in test_wh_ok.detail
            mock_wh.assert_awaited_once()

    # test_channel missing config fields
    bad_channel = NotificationChannel(
        id=uuid.uuid4(),
        tenant_id=ctx["tenant_id"],
        name="Bad Telegram",
        channel_type=AlertChannelTypeEnum.TELEGRAM_BOT,
        is_enabled=True,
        config_ciphertext=ct,
        config_iv=iv,
        config_tag=tag,
        subscribed_events=[],
        created_at=now_utc,
        updated_at=now_utc,
    )
    with patch("src.api.v1.notification_channels._decrypt_channel_config", return_value={}):
        db.get.return_value = bad_channel
        fail_res = await api_channels.test_channel(bad_channel.id, NotificationTestRequest(), claims=claims, db=db)
        assert fail_res.status == "FAILED"

        bad_channel.channel_type = AlertChannelTypeEnum.GENERIC_WEBHOOK
        fail_webhook = await api_channels.test_channel(bad_channel.id, NotificationTestRequest(), claims=claims, db=db)
        assert fail_webhook.status == "FAILED"

        bad_channel.channel_type = AlertChannelTypeEnum.SMTP_EMAIL
        fail_smtp_no_host = await api_channels.test_channel(
            bad_channel.id, NotificationTestRequest(), claims=claims, db=db
        )
        assert fail_smtp_no_host.status == "FAILED"

    # SMTP channel with host but no recipients
    with patch("src.api.v1.notification_channels._decrypt_channel_config", return_value={"smtp_host": "smtp.test.com"}):
        db.get.return_value = bad_channel
        bad_channel.channel_type = AlertChannelTypeEnum.SMTP_EMAIL
        fail_smtp_no_recip = await api_channels.test_channel(
            bad_channel.id, NotificationTestRequest(), claims=claims, db=db
        )
        assert fail_smtp_no_recip.status == "FAILED"

    db.get.return_value = channel
    await api_channels.delete_channel(ch_id, claims=claims, db=db)
    db.delete.assert_called_once_with(channel)

    # 404 error cases for channel not found
    db.get.return_value = None
    with pytest.raises(HTTPException) as exc_up_404:
        await api_channels.update_channel(uuid.uuid4(), up_payload, claims=claims, db=db)
    assert exc_up_404.value.status_code == 404

    with pytest.raises(HTTPException) as exc_del_404:
        await api_channels.delete_channel(uuid.uuid4(), claims=claims, db=db)
    assert exc_del_404.value.status_code == 404

    with pytest.raises(HTTPException) as exc_tst_404:
        await api_channels.test_channel(uuid.uuid4(), NotificationTestRequest(), claims=claims, db=db)
    assert exc_tst_404.value.status_code == 404


@pytest.mark.asyncio
async def test_approvals_bulk_job_execution(fake_op_context: dict[str, Any]) -> None:
    """Valida la ejecución y aprobación de solicitudes Maker-Checker para acciones masivas (BulkJob)."""
    ctx = fake_op_context
    claims = ctx["claims"]
    db = ctx["db"]
    fake_req = MagicMock()
    fake_req.client.host = "127.0.0.1"

    now_utc = datetime.now(UTC)
    app = ApprovalRequest(
        id=uuid.uuid4(),
        tenant_id=ctx["tenant_id"],
        router_id=None,
        action_type=CriticalActionTypeEnum.BULK_MULTI_ROUTER_EXECUTION,
        status=ApprovalStatusEnum.PENDING,
        summary="Acción masiva: NTP rollout",
        requester_justification="Despliegue flota",
        ros_rest_method="BULK",
        ros_rest_path="/operations/bulk-jobs",
        request_payload={"parameters": {"variables": {"ntp_server_0": "0.pool.ntp.org"}}},
        requested_by=uuid.uuid4(),
        created_at=now_utc,
        expires_at=now_utc + timedelta(hours=2),
    )
    db.get.return_value = app

    fake_bulk_job = BulkJob(
        id=uuid.uuid4(),
        tenant_id=ctx["tenant_id"],
        job_type="TEMPLATE_ROLLOUT",
        title="CLIENTE_NTP",
        status=BulkJobStatusEnum.AWAITING_APPROVAL,
        execution_parameters={"variables": {"ntp_server_0": "0.pool.ntp.org"}},
        target_router_ids=[str(ctx["router_id"])],
        total_routers=1,
        succeeded_count=1,
        failed_count=0,
        approval_request_id=app.id,
        created_by=app.requested_by,
    )

    mock_exec_result = MagicMock()
    mock_exec_result.scalar_one_or_none.return_value = fake_bulk_job
    db.execute.return_value = mock_exec_result

    completed_job = MagicMock()
    completed_job.status = BulkJobStatusEnum.COMPLETED
    completed_job.succeeded_count = 1
    completed_job.failed_count = 0
    completed_job.total_routers = 1

    with (
        patch("src.api.v1.approvals.execute_bulk_job_on_fleet", return_value=completed_job),
        patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_bulk_app_audit,
    ):
        approve_payload = ApproveRequestPayload(review_comment="Aprobado por Checker NOC")
        app_res = await api_approvals.approve_request(app.id, approve_payload, fake_req, claims=claims, db=db)
        assert app_res.status == ApprovalStatusEnum.APPROVED_AND_EXECUTED.value
        assert app.execution_result["succeeded_count"] == 1
        assert app.execution_result["job_status"] == BulkJobStatusEnum.COMPLETED.value
        mock_bulk_app_audit.assert_awaited_once()


@pytest.mark.asyncio
async def test_publish_maker_checker_event_unit() -> None:
    from src.api.v1.webfig_common import publish_maker_checker_event

    tenant_id = uuid.uuid4()
    approval_id = uuid.uuid4()
    router_id = uuid.uuid4()

    mock_redis = AsyncMock()

    with patch("src.redis_layer.client.get_redis_client", return_value=mock_redis):
        # 1. Probar evento MAKER_CHECKER_REQUESTED
        await publish_maker_checker_event(
            tenant_id=tenant_id,
            event_name="MAKER_CHECKER_REQUESTED",
            approval_id=approval_id,
            summary="Bloqueo puerto SSH",
            router_id=router_id,
        )

        assert mock_redis.publish.called
        call_args = mock_redis.publish.call_args[0]
        channel = call_args[0]
        payload = json.loads(call_args[1])

        assert channel == f"rg:pubsub:events:{tenant_id}"
        assert payload["event_name"] == "MAKER_CHECKER_REQUESTED"
        assert payload["approval_request_id"] == str(approval_id)
        assert payload["router_id"] == str(router_id)
        assert payload["severity"] == "WARNING"
        assert payload["message"] == "Bloqueo puerto SSH"
        assert payload["status"] == "PENDING"
        assert "timestamp_iso" in payload

        # 2. Probar evento MAKER_CHECKER_RESOLVED
        mock_redis.reset_mock()
        await publish_maker_checker_event(
            tenant_id=tenant_id,
            event_name="MAKER_CHECKER_RESOLVED",
            approval_id=approval_id,
            summary="Bloqueo puerto SSH aprobado",
            router_id=router_id,
            resolution_status="APPROVED_AND_EXECUTED",
        )

        assert mock_redis.publish.called
        call_args2 = mock_redis.publish.call_args[0]
        channel2 = call_args2[0]
        payload2 = json.loads(call_args2[1])

        assert channel2 == f"rg:pubsub:events:{tenant_id}"
        assert payload2["event_name"] == "MAKER_CHECKER_RESOLVED"
        assert payload2["severity"] == "INFO"
        assert payload2["status"] == "APPROVED_AND_EXECUTED"

    # 3. Probar tolerancia cuando get_redis_client devuelve None
    with patch("src.redis_layer.client.get_redis_client", return_value=None):
        await publish_maker_checker_event(
            tenant_id=tenant_id,
            event_name="MAKER_CHECKER_REQUESTED",
            approval_id=approval_id,
            summary="No redis client",
        )

    # 4. Probar tolerancia cuando redis.publish lanza excepción
    broken_redis = AsyncMock()
    broken_redis.publish.side_effect = RuntimeError("Redis connection broken")
    with patch("src.redis_layer.client.get_redis_client", return_value=broken_redis):
        await publish_maker_checker_event(
            tenant_id=tenant_id,
            event_name="MAKER_CHECKER_REQUESTED",
            approval_id=approval_id,
            summary="Falla de redis",
        )


@pytest.mark.asyncio
async def test_backups_filtered_file_query_with_pcap_and_corrupt_purge(fake_op_context: dict[str, Any]) -> None:
    """Verifica que _read_and_cleanup_rsc_file usa file?name= evitando corrupción por .pcap y list_backups purga '[]'."""
    ctx = fake_op_context
    claims = ctx["claims"]
    db = AsyncMock()
    client = AsyncMock()

    # Simular que GET 'file' sin filtro devuelve un str corrupto por culpa de chk.pcap,
    # mientras que GET 'file?name=rosgrid_bk_test.rsc' devuelve la lista JSON válida.
    async def mock_get(ep: str) -> Any:
        if ep == "file":
            return '[{".id":"*1","name":"chk.pcap","contents":"\\x00\\xffBINARY"}]'
        if ep.startswith("file?name="):
            return [
                {
                    ".id": "*99",
                    "name": "rosgrid_bk_test.rsc",
                    "size": "120",
                    "contents": "# 2026-11-05 by RouterOS 7.25.1\n/system identity\nset name=caps\n",
                }
            ]
        return []

    client.get = AsyncMock(side_effect=mock_get)
    client.post = AsyncMock(return_value=[])
    client.delete = AsyncMock(return_value=None)

    rsc_text = await api_backups._read_and_cleanup_rsc_file(client, "rosgrid_bk_test")
    assert "/system identity" in rsc_text
    assert "set name=caps" in rsc_text
    client.delete.assert_awaited_with("file/*99")

    # Verificar que clean_rsc_export_comments rechaza '[]'
    assert api_backups.clean_rsc_export_comments("[]") == ""
    assert api_backups.clean_rsc_export_comments("# comment\n[]") == ""

    # Verificar que list_backups purga automáticamente respaldos corruptos con hash de '[]' (4f53cda18c2baa...)
    empty_hash = hashlib.sha256(b"[]").hexdigest()
    corrupt_bk = RouterBackup(
        id=uuid.uuid4(),
        tenant_id=ctx["tenant_id"],
        router_id=ctx["router_id"],
        backup_type="PRE_UPGRADE",
        ros_version_at_backup="7.25",
        rsc_sha256_hash=empty_hash,
        rsc_size_bytes=2,
        rsc_ciphertext=b"x",
        rsc_iv=b"x",
        rsc_tag=b"x",
        diff_lines_added=0,
        diff_lines_removed=0,
        created_at=datetime.now(UTC),
        last_verified_identical_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    mock_list = MagicMock()
    mock_list.scalars.return_value.all.return_value = [corrupt_bk]
    db.execute.return_value = mock_list

    res_list = await api_backups.list_backups(ctx["router_id"], claims=claims, db=db)
    assert len(res_list.items) == 0
    db.delete.assert_not_awaited()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_batch_backups_trigger_flow(fake_op_context: dict[str, Any]) -> None:
    """Verifica la ejecución por lote de respaldos simultáneos con deduplicación y resumen de fallos."""
    from fastapi import Request

    import src.api.v1.backups as api_backups
    from src.schemas.backups import BackupTriggerResponse, BatchBackupTriggerRequest

    ctx = fake_op_context
    claims = ctx["claims"]
    db = AsyncMock()

    mock_request = MagicMock(spec=Request)
    mock_request.client.host = "10.0.0.99"

    r_id_1 = uuid.uuid4()
    r_id_2 = uuid.uuid4()
    r_id_3 = uuid.uuid4()

    router_1 = MagicMock(display_name="Core-MikroTik-01", ip_address="10.250.3.1")
    router_2 = MagicMock(display_name="Edge-MikroTik-02", ip_address="10.250.3.2")

    async def mock_execute_core(router_id: uuid.UUID, *args: Any, **kwargs: Any) -> tuple[Any, BackupTriggerResponse]:
        if router_id == r_id_1:
            return router_1, BackupTriggerResponse(
                status="CREATED",
                backup_id=uuid.uuid4(),
                rsc_sha256_hash="hash111",
                message="Respaldo creado con éxito",
            )
        elif router_id == r_id_2:
            return router_2, BackupTriggerResponse(
                status="IDENTICAL_SKIPPED_DEDUPLICATED",
                backup_id=uuid.uuid4(),
                rsc_sha256_hash="hash222",
                message="Configuración idéntica deduplicada",
            )
        else:
            raise HTTPException(status_code=502, detail="Conexión rechazada por el router")

    with patch("src.api.v1.backups._execute_router_backup_core", side_effect=mock_execute_core):
        req_body = BatchBackupTriggerRequest(router_ids=[r_id_1, r_id_2, r_id_3])
        response = await api_backups.trigger_batch_backups(
            body=req_body,
            request=mock_request,
            claims=claims,
            db=db,
        )

        assert response.total_requested == 3
        assert response.created_count == 1
        assert response.deduplicated_count == 1
        assert response.failed_count == 1
        assert len(response.results) == 3

        res_map = {str(r.router_id): r for r in response.results}
        assert res_map[str(r_id_1)].status == "CREATED"
        assert res_map[str(r_id_1)].display_name == "Core-MikroTik-01"
        assert res_map[str(r_id_2)].status == "IDENTICAL_SKIPPED_DEDUPLICATED"
        assert res_map[str(r_id_2)].display_name == "Edge-MikroTik-02"
        assert res_map[str(r_id_3)].status == "FAILED"
        assert "Conexión rechazada" in res_map[str(r_id_3)].message


@pytest.mark.asyncio
async def test_approve_request_releases_safemode_lock_and_surfaces_execution_failed(
    fake_redis: Any,
) -> None:
    """Certifica liberación de safemode_lock tras approve_request y contrato de error APPROVED_EXECUTION_FAILED."""
    from src.api.v1.webfig_common import execute_safe_mutation
    from src.mikrotik.client import MikrotikApiError

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    maker_id = uuid.uuid4()
    checker_id = uuid.uuid4()
    next_op_id = uuid.uuid4()
    now_utc = datetime.now(UTC)

    router_obj = Router(
        id=rid,
        tenant_id=tid,
        display_name="Core-E2E-01",
        api_base_url="https://mikrotik-mock-1:443",
        ros_version="7.16",
    )

    # 1. Aprobación exitosa ejecuta execute_safe_mutation(keep_alive_for_confirmation=False) y libera el lock
    app_ok = ApprovalRequest(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
        status=ApprovalStatusEnum.PENDING,
        summary="Permitir puerto 8443",
        requester_justification="Regla Flow 3",
        ros_rest_method="PUT",
        ros_rest_path="/ip/firewall/filter",
        request_payload={"chain": "forward", "action": "accept", "dst-port": "8443"},
        requested_by=maker_id,
        created_at=now_utc,
        expires_at=now_utc + timedelta(hours=1),
    )

    db_ok = AsyncMock()
    db_ok.get = AsyncMock(return_value=app_ok)
    db_ok.refresh = AsyncMock()

    client_ok = AsyncMock()
    client_ok.host = "mikrotik-mock-1"
    client_ok.tenant_id = tid
    client_ok.router_id = rid
    client_ok.user_id = checker_id
    client_ok.get = AsyncMock(
        side_effect=[
            {"date": "2026-11-29", "time": "03:00:00"},
            {"name": "Core-E2E-01"},
            [{".id": "*sched1", "name": "job-mc-ok"}],
            [{".id": "*script1", "name": "job-mc-ok"}],
        ]
    )
    client_ok.put = AsyncMock(
        side_effect=[
            {".id": "*sched1"},
            {".id": "*script1"},
            {".id": "*fw1", "comment": "E2E-MC"},
        ]
    )
    client_ok.delete = AsyncMock(return_value={})
    client_ok.close = AsyncMock()

    req_http = MagicMock()
    req_http.client.host = "10.10.0.10"
    req_http.headers = {}
    checker_claims = {
        "tid": str(tid),
        "sub": str(checker_id),
        "rol": SystemRoleEnum.SUPERVISOR.value,
        "preferred_username": "e2e_supervisor",
    }

    with (
        patch("src.api.v1.approvals.get_router_and_client", AsyncMock(return_value=(router_obj, client_ok))),
        patch("src.api.v1.approvals.get_redis_client", return_value=fake_redis),
        patch("src.redis_layer.client.get_redis_client", return_value=fake_redis),
        patch("src.mikrotik.safemode.generate_safemode_job_name", return_value="job-mc-ok"),
        patch("src.api.v1.approvals.publish_maker_checker_event", AsyncMock()),
        patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_audit_ok,
    ):
        res_ok = await api_approvals.approve_request(
            app_ok.id,
            ApproveRequestPayload(review_comment="Aprobado"),
            req_http,
            claims=checker_claims,
            db=db_ok,
        )

    assert res_ok.status == ApprovalStatusEnum.APPROVED_AND_EXECUTED.value
    assert client_ok.delete.await_count == 2
    assert await fake_redis.get(f"rg:{tid}:safemode_lock:{rid}") is None
    assert await fake_redis.get(f"rg:{tid}:safemode:router:{rid}") is None
    mock_audit_ok.assert_awaited_once()
    assert mock_audit_ok.await_args is not None
    assert mock_audit_ok.await_args.kwargs["event_action"] == "MAKER_CHECKER_APPROVED_AND_EXECUTED"
    assert mock_audit_ok.await_args.kwargs["status_code"] == 200

    # Segundo operador puede iniciar Safe Mode interactivo inmediatamente en el mismo router sin 409 Conflict
    client_op2 = AsyncMock()
    client_op2.host = "mikrotik-mock-1"
    client_op2.tenant_id = tid
    client_op2.router_id = rid
    client_op2.user_id = next_op_id
    client_op2.get = AsyncMock(side_effect=[{"date": "2026-11-29", "time": "03:00:05"}, {"name": "Core-E2E-01"}])
    client_op2.put = AsyncMock(side_effect=[{".id": "*sched2"}, {".id": "*script2"}])

    with (
        patch("src.redis_layer.client.get_redis_client", return_value=fake_redis),
        patch("src.mikrotik.safemode.generate_safemode_job_name", return_value="job-op2"),
    ):
        sm_res = await execute_safe_mutation(
            client=client_op2,
            menu="routing/bgp/connection",
            action="set",
            item_id="*1",
            before_state={"disabled": False},
            coro_fn=AsyncMock(return_value={".id": "*1", "disabled": True}),
            keep_alive_for_confirmation=True,
        )
    assert sm_res["_safemode"]["job_name"] == "job-op2"
    assert await fake_redis.get(f"rg:{tid}:safemode_lock:{rid}") == str(next_op_id)
    await fake_redis.delete(f"rg:{tid}:safemode_lock:{rid}")

    # 2. Fallo de ejecución en router -> APPROVED_EXECUTION_FAILED con detalle limpio, auditoría 500 y lock liberado
    app_fail = ApprovalRequest(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        action_type=CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE,
        status=ApprovalStatusEnum.PENDING,
        summary="Regla fallida",
        requester_justification="Prueba fallo ejecución",
        ros_rest_method="PUT",
        ros_rest_path="/ip/firewall/filter",
        request_payload={"chain": "input", "action": "drop"},
        requested_by=maker_id,
        created_at=now_utc,
        expires_at=now_utc + timedelta(hours=1),
    )

    db_fail = AsyncMock()
    db_fail.get = AsyncMock(return_value=app_fail)
    db_fail.refresh = AsyncMock()

    client_fail = AsyncMock()
    client_fail.host = "mikrotik-mock-1"
    client_fail.tenant_id = tid
    client_fail.router_id = rid
    client_fail.user_id = checker_id
    client_fail.get = AsyncMock(
        side_effect=[
            {"date": "2026-11-29", "time": "03:00:10"},
            [{".id": "*sched3", "name": "job-mc-fail"}],
            [{".id": "*script3", "name": "job-mc-fail"}],
        ]
    )
    client_fail.put = AsyncMock(
        side_effect=[
            {".id": "*sched3"},
            {".id": "*script3"},
            MikrotikApiError(400, "invalid dst-port value"),
        ]
    )
    client_fail.delete = AsyncMock(return_value={})
    client_fail.close = AsyncMock()

    pub_spy = AsyncMock()
    with (
        patch("src.api.v1.approvals.get_router_and_client", AsyncMock(return_value=(router_obj, client_fail))),
        patch("src.api.v1.approvals.get_redis_client", return_value=fake_redis),
        patch("src.redis_layer.client.get_redis_client", return_value=fake_redis),
        patch("src.mikrotik.safemode.generate_safemode_job_name", return_value="job-mc-fail"),
        patch("src.api.v1.approvals.publish_maker_checker_event", pub_spy),
        patch("src.api.v1.approvals.write_audit_log", make_asserting_audit_mock()) as mock_audit_fail,
    ):
        res_fail = await api_approvals.approve_request(
            app_fail.id,
            ApproveRequestPayload(review_comment="Aprobar fallo"),
            req_http,
            claims=checker_claims,
            db=db_fail,
        )

    assert res_fail.status == ApprovalStatusEnum.APPROVED_EXECUTION_FAILED.value
    assert res_fail.execution_result is not None
    assert "invalid dst-port value" in str(res_fail.execution_result.get("error", ""))
    assert not str(res_fail.execution_result.get("error", "")).startswith("502:")
    assert await fake_redis.get(f"rg:{tid}:safemode_lock:{rid}") is None
    mock_audit_fail.assert_awaited_once()
    assert mock_audit_fail.await_args is not None
    assert mock_audit_fail.await_args.kwargs["event_action"] == "MAKER_CHECKER_EXECUTION_FAILED"
    assert mock_audit_fail.await_args.kwargs["status_code"] == 500
    assert mock_audit_fail.await_args.kwargs["error_message"] == res_fail.execution_result["error"]
    pub_spy.assert_awaited_once()
    assert pub_spy.await_args is not None
    assert pub_spy.await_args.kwargs["resolution_status"] == ApprovalStatusEnum.APPROVED_EXECUTION_FAILED.value
