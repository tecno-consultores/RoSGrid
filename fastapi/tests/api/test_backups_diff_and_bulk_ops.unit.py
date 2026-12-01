# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias para Backups, Diffs, Maker-Checker, Actualizaciones Masivas, Auditoría y Notificaciones."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from src.api.v1.approvals import (
    _execute_approval_lifecycle,
    _verify_pending_and_not_expired,
)
from src.api.v1.audit import (
    _build_export_csv,
    _verify_single_audit_record,
)
from src.api.v1.backups import (
    _build_side_by_side_hunks,
    _compute_diff_stats,
    _decrypt_backup_rsc,
    _extract_raw_rsc_text,
    clean_rsc_export_comments,
    export_router_rsc,
)
from src.api.v1.bulk_and_updates import (
    _perform_pre_upgrade_backup,
    _render_template_steps,
    _resolve_target_router_ids,
)
from src.api.v1.notification_channels import (
    _decrypt_channel_config,
    _encrypt_channel_config,
)
from src.core.crypto import encrypt_aes_gcm
from src.models.core import SystemRoleEnum
from src.models.inventory import Router
from src.models.operations import (
    ApprovalRequest,
    ApprovalStatusEnum,
    RouterBackup,
)

# ============================================================================
# BACKUPS & DIFFS TESTS
# ============================================================================


def test_clean_rsc_export_comments_backups() -> None:
    raw = """# oct/15/2026 12:00:00 by RouterOS 7.16.1
# software id = 1234
/interface ethernet
set ether1 comment="WAN"
"""
    cleaned = clean_rsc_export_comments(raw)
    assert "# oct/15/2026" not in cleaned
    assert 'set ether1 comment="WAN"' in cleaned


def test_extract_raw_rsc_text() -> None:
    assert _extract_raw_rsc_text("plain text") == "plain text"
    assert _extract_raw_rsc_text(["line 1", "line 2"]) == "line 1\nline 2"
    assert _extract_raw_rsc_text({"ret": "config text"}) == "config text"


def test_compute_diff_stats_and_hunks() -> None:
    base = ["/interface ethernet", "set ether1 comment=WAN", "set ether2 comment=LAN"]
    target = ["/interface ethernet", "set ether1 comment=WAN_NEW", "set ether3 comment=DMZ"]

    added, removed, diff_gen = _compute_diff_stats(base, target)
    assert added >= 1
    assert removed >= 1

    hunks = _build_side_by_side_hunks(diff_gen)
    types = [h.change_type for h in hunks]
    assert "ADDED" in types or "REMOVED" in types


def test_decrypt_backup_rsc() -> None:
    tenant_id = uuid.uuid4()
    router_id = uuid.uuid4()
    aad = f"{tenant_id}:{router_id}".encode()
    ct, iv, tag = encrypt_aes_gcm(b"/system identity set name=MyRouter", aad)

    b = RouterBackup(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        router_id=router_id,
        rsc_ciphertext=ct,
        rsc_iv=iv,
        rsc_tag=tag,
    )
    decrypted = _decrypt_backup_rsc(b, tenant_id)
    assert decrypted == "/system identity set name=MyRouter"


# ============================================================================
# MAKER-CHECKER TESTS
# ============================================================================


def test_verify_pending_and_not_expired() -> None:
    now = datetime.now(UTC)
    valid_req = ApprovalRequest(
        status=ApprovalStatusEnum.PENDING,
        expires_at=now + timedelta(hours=1),
    )
    _verify_pending_and_not_expired(valid_req)

    # Not pending
    already_approved = ApprovalRequest(
        status=ApprovalStatusEnum.APPROVED_AND_EXECUTED,
        expires_at=now + timedelta(hours=1),
    )
    with pytest.raises(HTTPException) as exc1:
        _verify_pending_and_not_expired(already_approved)
    assert exc1.value.status_code == 400

    # Expired
    expired_req = ApprovalRequest(
        status=ApprovalStatusEnum.PENDING,
        expires_at=now - timedelta(seconds=10),
    )
    with pytest.raises(HTTPException) as exc2:
        _verify_pending_and_not_expired(expired_req)
    assert exc2.value.status_code == 400
    assert expired_req.status == ApprovalStatusEnum.EXPIRED


@pytest.mark.asyncio
async def test_execute_approval_lifecycle_success_and_failure() -> None:
    client = AsyncMock()
    now_utc = datetime.now(UTC)

    req = ApprovalRequest(
        id=uuid.uuid4(),
        ros_rest_method="PATCH",
        ros_rest_path="/ip/firewall/filter/*1",
        request_payload={"disabled": True},
        status=ApprovalStatusEnum.PENDING,
    )

    with patch("src.api.v1.approvals._execute_deferred_operation", return_value={"ret": "ok"}):
        action, code = await _execute_approval_lifecycle(client, req, now_utc)
        assert action == "MAKER_CHECKER_APPROVED_AND_EXECUTED"
        assert code == 200
        assert req.status == ApprovalStatusEnum.APPROVED_AND_EXECUTED

    # Failure case
    with patch("src.api.v1.approvals._execute_deferred_operation", side_effect=Exception("MikroTik Error")):
        action_fail, code_fail = await _execute_approval_lifecycle(client, req, now_utc)
        assert action_fail == "MAKER_CHECKER_EXECUTION_FAILED"
        assert code_fail == 500
        assert req.status == ApprovalStatusEnum.APPROVED_EXECUTION_FAILED


# ============================================================================
# BULK & UPDATES TESTS
# ============================================================================


def test_render_template_steps() -> None:
    steps = [{"path": "/interface", "data": {"comment": "{{ comment_val }}"}}]
    rendered = _render_template_steps(steps, {"comment_val": "RenderedComment"})
    assert rendered[0]["data"]["comment"] == "RenderedComment"


@pytest.mark.asyncio
async def test_resolve_target_router_ids() -> None:
    from src.schemas.bulk_and_updates import BulkJobCreateRequest

    db = AsyncMock()
    t_id = uuid.uuid4()
    r_id = uuid.uuid4()

    req = BulkJobCreateRequest(
        job_type="TEMPLATE_EXECUTION",
        title="Test Job",
        target_router_ids=[str(r_id)],
    )
    res = await _resolve_target_router_ids(db, t_id, req)
    assert res == [r_id]


@pytest.mark.asyncio
async def test_perform_pre_upgrade_backup() -> None:
    db = AsyncMock()
    db.add = MagicMock()
    mock_exec = MagicMock()
    mock_exec.scalar_one_or_none.return_value = None
    db.execute.return_value = mock_exec
    client = AsyncMock()

    t_id = uuid.uuid4()
    u_id = uuid.uuid4()
    r = Router(
        id=uuid.uuid4(),
        tenant_id=t_id,
        display_name="Router-To-Upgrade",
    )

    with patch(
        "src.api.v1.backups.export_router_rsc",
        AsyncMock(return_value="/interface ethernet set ether1 comment=test"),
    ):
        success = await _perform_pre_upgrade_backup(client, r, t_id, u_id, db)
        assert success is True
        db.add.assert_called_once()


# ============================================================================
# AUDIT TESTS
# ============================================================================


def test_build_export_csv() -> None:
    from src.models.operations import AuditLog

    now = datetime.now(UTC)
    log = AuditLog(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        actor_username="admin",
        actor_role=SystemRoleEnum.TENANT_ADMIN,
        actor_ip="192.168.1.100",
        event_category="INVENTORY",
        event_action="ROUTER_CREATED",
        router_display_name="Core-01",
        status_code=201,
        prev_record_hash="0" * 64,
        record_sha256_hash="hash123",
        created_at=now,
    )
    csv_str = _build_export_csv([log])
    assert "ROUTER_CREATED" in csv_str
    assert "Core-01" in csv_str
    assert "hash123" in csv_str


def test_verify_single_audit_hash() -> None:
    from src.core.audit import compute_audit_record_hash
    from src.models.operations import AuditLog

    tenant_id = uuid.uuid4()
    prev_hash = "0" * 64
    payload: dict[str, Any] = {
        "tenant_id": str(tenant_id),
        "actor_user_id": None,
        "actor_username": "admin",
        "actor_role": SystemRoleEnum.TENANT_ADMIN.value,
        "actor_ip": "127.0.0.1",
        "event_category": "INVENTORY",
        "event_action": "ROUTER_CREATED",
        "router_id": None,
        "ros_rest_method": None,
        "ros_rest_endpoint": None,
        "idempotency_key": None,
        "status_code": 201,
        "error_message": None,
        "before_state": None,
        "after_state": {"name": "R1"},
        "seq_num": 1,
    }
    rec_hash = compute_audit_record_hash(prev_hash, payload)

    log = AuditLog(
        tenant_id=tenant_id,
        actor_username="admin",
        actor_role=SystemRoleEnum.TENANT_ADMIN,
        actor_ip="127.0.0.1",
        event_category="INVENTORY",
        event_action="ROUTER_CREATED",
        status_code=201,
        before_state=None,
        after_state={"name": "R1"},
        seq_num=1,
        prev_record_hash=prev_hash,
        record_sha256_hash=rec_hash,
    )
    assert _verify_single_audit_record(log, prev_hash) is True
    assert _verify_single_audit_record(log, "different_prev") is False
    log.after_state = {"name": "TAMPERED"}
    assert _verify_single_audit_record(log, prev_hash) is False


# ============================================================================
# NOTIFICATION CHANNELS VALIDATION
# ============================================================================


def test_channel_config_encryption_and_decryption() -> None:
    from src.models.operations import NotificationChannel

    tenant_id = uuid.uuid4()
    ch_id = uuid.uuid4()
    config = {"bot_token": "123:ABC", "chat_id": "456"}

    ct, iv, tag = _encrypt_channel_config(tenant_id, ch_id, config)
    ch = NotificationChannel(
        id=ch_id,
        tenant_id=tenant_id,
        config_ciphertext=ct,
        config_iv=iv,
        config_tag=tag,
    )
    decrypted = _decrypt_channel_config(tenant_id, ch)
    assert decrypted == config


# ============================================================================
# HITO 28.3: BACKUP EXPORT FTP POLICY STALE SESSION BYPASS AND 502 DIAGNOSTIC
# ============================================================================


@pytest.mark.asyncio
async def test_export_router_rsc_bypass_stale_session_when_group_has_ftp() -> None:
    client = AsyncMock()
    client.host = "10.250.3.20"
    client.port = 443
    client.username = "rosgrid_agent"
    client.ssl_pinned_fingerprint = "AA:BB"
    client.timeout = 10.0

    # 1. Primary post export fails with permission error (stale session cache in RouterOS)
    client.post.side_effect = Exception("RouterOS REST API Error [500]: not enough permissions (9)")

    async def fake_get(path: str) -> list[dict[str, Any]]:
        if path == "user":
            return [{"name": "rosgrid_agent", "group": "rosgrid-api-group"}]
        if path == "user/group":
            return [
                {
                    "name": "rosgrid-api-group",
                    "policy": "api,rest-api,read,write,ftp,test,reboot,policy,sensitive",
                }
            ]
        return []

    client.get.side_effect = fake_get

    with patch(
        "src.api.v1.backups._export_via_fresh_ephemeral_session",
        new=AsyncMock(return_value="/ip address add address=10.250.3.20/24 interface=ether1"),
    ) as mock_fresh:
        with pytest.raises(HTTPException) as exc_502:
            await export_router_rsc(client)
        assert exc_502.value.status_code == 502
        mock_fresh.assert_not_awaited()


@pytest.mark.asyncio
async def test_export_router_rsc_raises_detailed_502_when_group_lacks_ftp() -> None:
    client = AsyncMock()
    client.host = "10.250.3.20"
    client.port = 443
    client.username = "rosgrid_agent"
    client.ssl_pinned_fingerprint = "AA:BB"
    client.timeout = 10.0

    client.post.side_effect = Exception("RouterOS REST API Error [500]: not enough permissions (9)")

    async def fake_get(path: str) -> list[dict[str, Any]]:
        if path == "user":
            return [{"name": "rosgrid_agent", "group": "rosgrid-api-group"}]
        if path == "user/group":
            return [
                {
                    "name": "rosgrid-api-group",
                    "policy": "api,rest-api,read,write,!ftp,test,reboot,policy,sensitive",
                }
            ]
        return []

    client.get.side_effect = fake_get

    with pytest.raises(HTTPException) as exc_info:
        await export_router_rsc(client)

    assert exc_info.value.status_code == 502
    assert (
        "El grupo 'rosgrid-api-group' del usuario 'rosgrid_agent' en MikroTik no tiene la política 'ftp'"
        in exc_info.value.detail
    )
    assert (
        "/user group set rosgrid-api-group policy=api,rest-api,read,write,ftp,test,reboot,policy,sensitive"
        in exc_info.value.detail
    )


@pytest.mark.asyncio
async def test_export_router_rsc_large_file_over_4kb_via_file_get_and_read() -> None:
    """Verifica lectura de archivos .rsc > 4 KB (ej. r1 con 4129 bytes donde GET /rest/file omite contents)."""
    client = AsyncMock()

    async def fake_get_file(path: str) -> list[dict[str, Any]]:
        fname = client.post.call_args_list[0][1]["json_data"]["file"]
        return [{"name": f"{fname}.rsc", "size": "4129", ".id": "*99"}]

    client.get.side_effect = fake_get_file

    # 1. Lectura mediante file/get (ret)
    async def fake_post_file_get(ep: str, json_data: dict[str, Any] | None = None) -> Any:
        if ep == "file/get":
            return {"ret": "# 2026-11-01\n/interface bridge\nadd name=bridge-anillo vlan-filtering=yes\n"}
        return []

    client.post.side_effect = fake_post_file_get
    res1 = await export_router_rsc(client)
    assert "bridge-anillo" in res1

    # 2. Fallback a file/read por bloques cuando file/get falla
    client.post.reset_mock()

    async def fake_post_file_read(ep: str, json_data: dict[str, Any] | None = None) -> Any:
        if ep == "file/get":
            raise RuntimeError("file/get unsupported")
        if ep == "file/read":
            return [{"data": "/ip address\nadd address=192.168.10.254/24 interface=bridge-anillo\n"}]
        return []

    client.post.side_effect = fake_post_file_read
    res2 = await export_router_rsc(client)
    assert "192.168.10.254/24" in res2


@pytest.mark.asyncio
async def test_export_router_rsc_forbids_group_escalation_and_fails_actionably() -> None:
    """D5: Nunca mutar /user/group ni crear usuarios efímeros; fallar con mensaje accionable y evento WORM."""
    from src.mikrotik.rsc_export import _export_via_fresh_ephemeral_session, _try_self_heal_group_ftp_policy

    client = AsyncMock()
    client.host = "10.250.3.19"
    client.port = 443
    client.username = "rosgrid_agent"
    client.ssl_pinned_fingerprint = "AA:BB"
    client.timeout = 10.0
    client.tenant_id = uuid.uuid4()
    client.router_id = uuid.uuid4()
    client.post.side_effect = Exception("RouterOS REST API Error [500]: not enough permissions (9)")

    # 1. _try_self_heal_group_ftp_policy nunca modifica /user/group
    healed = await _try_self_heal_group_ftp_policy(
        client,
        {".id": "*4", "name": "rosgrid-api-group", "policy": "read,write,policy,!ftp"},
    )
    assert healed is False
    client.patch.assert_not_awaited()

    # 2. _export_via_fresh_ephemeral_session prohibido por D5
    with pytest.raises(Exception, match="D5"):
        await _export_via_fresh_ephemeral_session(client, "full", "rosgrid_bk_test")

    # 3. Falta policy=ftp -> falla con detalle accionable y evento WORM
    async def fake_get_no_ftp(path: str) -> list[dict[str, Any]]:
        if path == "user":
            return [{"name": "rosgrid_agent", "group": "rosgrid-api-group"}]
        if path == "user/group":
            return [{".id": "*4", "name": "rosgrid-api-group", "policy": "read,write,test,api,rest-api,!ftp"}]
        return []

    client.get.side_effect = fake_get_no_ftp
    with pytest.raises(HTTPException) as exc_no_ftp:
        await export_router_rsc(client)
    assert exc_no_ftp.value.status_code == 502
    assert "no tiene la política 'ftp'" in exc_no_ftp.value.detail
    client.patch.assert_not_awaited()

    # 4. /ip/service ftp deshabilitado -> falla con mensaje accionable
    async def fake_get_ftp_disabled(path: str) -> list[dict[str, Any]]:
        if path == "ip/service":
            return [{"name": "ftp", "port": 21, "disabled": "true"}]
        return []

    client.get.side_effect = fake_get_ftp_disabled
    with pytest.raises(HTTPException) as exc_ftp_dis:
        await export_router_rsc(client)
    assert exc_ftp_dis.value.status_code == 502
    assert "/ip/service ftp" in exc_ftp_dis.value.detail
