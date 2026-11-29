# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias de contratos P0 (Wave 1 w1-backend-ros): SafeMode, CIS D4, Vault, CVE, RBAC, WebFig y RSC D5."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pyotp
import pytest
from fastapi import HTTPException
from fastapi.responses import JSONResponse

from src.core.crypto import encrypt_aes_gcm
from src.mikrotik.client import MikrotikApiError
from src.models.core import SystemRoleEnum, User
from src.models.inventory import Router, RouterAdminStateEnum, RouterCredentialsVault
from src.models.operations import CriticalActionTypeEnum
from src.schemas.enterprise import CisAutoHardenRequest
from src.schemas.inventory import VaultRotateRequest
from tests.conftest import FakeAsyncRedis, make_asserting_audit_mock


class _OneResult:
    def __init__(self, item: Any = None, items: list[Any] | None = None) -> None:
        self._item = item
        self._items = items or ([] if item is None else [item])

    def scalar_one_or_none(self) -> Any:
        return self._item

    def scalars(self) -> Any:
        items = self._items

        class _Scalars:
            def all(self) -> list[Any]:
                return items

        return _Scalars()


# ============================================================================
# BLOQUE 1: SafeMode + KeyDB Lock + Owner RBAC + fail_closed + NOC_MONITOR
# ============================================================================


def test_safemode_build_rollback_command_update_allow_noop_and_v7_selectors() -> None:
    from src.mikrotik.safemode import build_rollback_command

    cmd_upd = build_rollback_command(
        menu_path="/ip/address",
        action="update",
        item_id="*1A",
        before_state={"address": "10.0.0.1/24", "disabled": False},
    )
    assert cmd_upd.startswith("/ip/address/set [find where .id=*1A] ")
    assert 'address="10.0.0.1/24"' in cmd_upd
    assert "disabled=no" in cmd_upd

    cmd_singleton = build_rollback_command(
        menu_path="/ip/dns",
        action="update_singleton",
        item_id=None,
        before_state={"servers": "1.1.1.1"},
    )
    assert cmd_singleton == '/ip/dns/set servers="1.1.1.1"'

    with pytest.raises(ValueError, match="allow_noop=False"):
        build_rollback_command("/system/script", "run")

    assert build_rollback_command("/system/script", "run", allow_noop=True) == ":nothing"


@pytest.mark.asyncio
async def test_safemode_scheduler_queries_router_clock_and_uses_single_shot_interval() -> None:
    from src.mikrotik.safemode import inject_deadmans_switch

    client = AsyncMock()
    client.get = AsyncMock(return_value={"date": "nov/28/2026", "time": "23:59:30"})
    await inject_deadmans_switch(
        client,
        "/ip/address/remove [find where .id=*1A]",
        interval_seconds=60,
        job_name="sm-clk",
    )

    client.get.assert_awaited_once_with("/system/clock")
    sched_payload = client.put.await_args_list[1].kwargs["json_data"]
    assert sched_payload["start-date"] == "2026-11-29"
    assert sched_payload["start-time"] == "00:00:30"
    assert sched_payload["interval"] == "00:00:00"
    assert sched_payload["start-time"] != "startup"


@pytest.mark.asyncio
async def test_execute_safe_mutation_patches_script_after_create_and_enforces_lock_409(
    fake_redis: FakeAsyncRedis,
) -> None:
    from src.api.v1.webfig_common import execute_safe_mutation

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    op1_id = uuid.uuid4()
    op2_id = uuid.uuid4()

    client = AsyncMock()
    client.host = "10.10.0.1"
    client.tenant_id = tid
    client.router_id = rid
    client.user_id = op1_id
    client.get = AsyncMock(
        side_effect=[
            {"date": "2026-11-28", "time": "12:00:00"},  # /system/clock
            {"name": "R1"},  # verify_connectivity
            [{".id": "*sc1", "name": "job-1"}],  # /system/script lookup post-create
            [{".id": "*sd1", "name": "job-1"}],  # /system/scheduler lookup post-create
        ]
    )
    client.put = AsyncMock(return_value={".id": "*55"})
    client.patch = AsyncMock(return_value={})

    with (
        patch("src.redis_layer.client.get_redis_client", return_value=fake_redis),
        patch("src.mikrotik.safemode.generate_safemode_job_name", return_value="job-1"),
    ):
        res = await execute_safe_mutation(
            client=client,
            menu="interface/vlan",
            action="create",
            before_state={"name": "vlan10"},
            coro_fn=AsyncMock(return_value={".id": "*55", "name": "vlan10"}),
            router_id=rid,
            tenant_id=tid,
            owner_user_id=op1_id,
        )
        assert res["_safemode"]["rollback_cli"] == "/interface/vlan/remove [find where .id=*55]"
        script_patch_calls = [c for c in client.patch.await_args_list if c.args[0] == "/system/script/*sc1"]
        assert len(script_patch_calls) == 1
        assert "/interface/vlan/remove [find where .id=*55]" in script_patch_calls[0].kwargs["json_data"]["source"]

        # Otro operador intenta mutar mientras el lock está activo -> 409 Conflict
        with pytest.raises(HTTPException) as exc_409:
            await execute_safe_mutation(
                client=client,
                menu="ip/address",
                action="set",
                item_id="*1",
                before_state={"disabled": False},
                coro_fn=AsyncMock(return_value={}),
                router_id=rid,
                tenant_id=tid,
                owner_user_id=op2_id,
            )
        assert exc_409.value.status_code == 409


@pytest.mark.asyncio
async def test_safemode_confirm_and_rollback_enforce_owner_or_supervisor_403(
    fake_redis: FakeAsyncRedis,
) -> None:
    from src.api.v1.webfig_system_tools import confirm_safemode_changes, rollback_safemode_changes

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    owner_id = uuid.uuid4()
    other_l2_id = uuid.uuid4()
    sup_id = uuid.uuid4()

    job_meta = {
        "job_name": "rosgrid-safemode-abc",
        "menu": "ip/address",
        "action": "set",
        "item_id": "*1",
        "owner_user_id": str(owner_id),
        "before_state": {"disabled": False},
    }
    await fake_redis.set(f"rg:{tid}:safemode:router:{rid}", json.dumps(job_meta))
    await fake_redis.set(f"rg:{tid}:safemode_lock:{rid}", str(owner_id), ex=75)

    client = AsyncMock()
    client.host = "10.10.0.2"
    client.get = AsyncMock(return_value=[])
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    db = AsyncMock()

    claims_other = {"tid": str(tid), "sub": str(other_l2_id), "rol": SystemRoleEnum.SUPPORT_L2.value}
    claims_sup = {
        "tid": str(tid),
        "sub": str(sup_id),
        "rol": SystemRoleEnum.SUPERVISOR.value,
        "preferred_username": "sup_noc",
    }

    with (
        patch("src.api.v1.webfig_system_tools.get_redis_client", return_value=fake_redis),
        patch("src.api.v1.webfig_system_tools.get_router_and_client", AsyncMock(return_value=(MagicMock(), client))),
    ):
        with pytest.raises(HTTPException) as exc_conf_403:
            await confirm_safemode_changes(rid, claims=claims_other, db=db)
        assert exc_conf_403.value.status_code == 403

        with pytest.raises(HTTPException) as exc_rb_403:
            await rollback_safemode_changes(rid, claims=claims_other, db=db)
        assert exc_rb_403.value.status_code == 403

        with patch("src.core.audit.write_audit_log", make_asserting_audit_mock()) as mock_sm_audit:
            res_sup = await confirm_safemode_changes(rid, claims=claims_sup, db=db)
        assert res_sup["status"] == "CONFIRMED"
        assert await fake_redis.get(f"rg:{tid}:safemode_lock:{rid}") is None
        mock_sm_audit.assert_awaited_once()
        assert mock_sm_audit.await_args is not None
        assert mock_sm_audit.await_args.kwargs["actor_username"] == "sup_noc"


@pytest.mark.asyncio
async def test_webfig_common_noc_monitor_and_fail_closed_overrides() -> None:
    from src.api.v1.webfig_common import _GLOBAL_ACCESS_ROLES, intercept_maker_checker_if_needed

    assert SystemRoleEnum.NOC_MONITOR.value in _GLOBAL_ACCESS_ROLES

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPPORT_L3.value, "all_r": False}
    db = AsyncMock()
    db.execute.return_value = _OneResult(item=None)

    with patch(
        "src.api.deps._load_role_and_user_overrides",
        AsyncMock(side_effect=HTTPException(status_code=503, detail="KeyDB down")),
    ) as mock_ov:
        with pytest.raises(HTTPException) as exc_503:
            await intercept_maker_checker_if_needed(
                db=db,
                claims=claims,
                router_id=rid,
                summary="Test fail_closed",
                ros_rest_method="POST",
                ros_rest_path="/system/reboot",
                request_payload={},
            )
        assert exc_503.value.status_code == 503
        mock_ov.assert_awaited_once()
        assert mock_ov.await_args.kwargs["fail_closed"] is True


# ============================================================================
# BLOQUE 2: CIS Hardening D4 + Probes (BGP/OSPF/WiFi/PoE/Semaphore) + Reaudit
# ============================================================================


@pytest.mark.asyncio
async def test_cis_hardening_skips_bgp_md5_without_key_and_checks_preconditions() -> None:
    from src.services.compliance.cis_hardening import (
        apply_cis_hardening_directives,
        resolve_harden_secrets,
    )

    client = AsyncMock()
    client.get = AsyncMock(return_value=[])

    secrets_no_bgp = resolve_harden_secrets(["CIS-2.1", "CIS-ISP-3"], None, None)
    assert secrets_no_bgp.bgp_md5_key is None

    res_missing = await apply_cis_hardening_directives(
        client,
        ["CIS-2.1", "CIS-ISP-3", "CIS-ISP-5", "CIS-1.7", "CIS-ISP-1", "CIS-1.10"],
        secrets_no_bgp,
    )
    assert res_missing["status"] == "REQUIERE_PRECONDICION"
    assert set(res_missing["skipped_codes"]) == {"CIS-2.1", "CIS-ISP-3"}
    assert set(res_missing["precondition_required_codes"]) == {"CIS-ISP-5", "CIS-1.7", "CIS-ISP-1", "CIS-1.10"}
    client.patch.assert_not_awaited()
    client.put.assert_not_awaited()

    # Con bgp_md5_key explícito aplica tcp-md5-key real (nunca "yes")
    client.get = AsyncMock(return_value=[{".id": "*b1"}])
    secrets_with_bgp = resolve_harden_secrets(["CIS-2.1"], None, None, bgp_md5_key="BgpSecret2026!")
    res_bgp = await apply_cis_hardening_directives(client, ["CIS-2.1"], secrets_with_bgp)
    assert res_bgp["applied_codes"] == ["CIS-2.1"]
    client.patch.assert_awaited_once_with("/routing/bgp/connection/*b1", json_data={"tcp-md5-key": "BgpSecret2026!"})


@pytest.mark.asyncio
async def test_cis_probes_bgp_ospf_all_peers_wifi_poe_400_and_semaphore() -> None:
    from src.services.compliance.cis_probes import (
        CisRouterTelemetryState,
        _is_bgp_conn_secure,
        _probe_bgp,
        _probe_ospf,
        _probe_poe,
        _probe_wifi_security,
        collect_cis_router_state,
    )

    assert _is_bgp_conn_secure({"tcp-md5-key": "StrongPass123"}) is True
    assert _is_bgp_conn_secure({"tcp-ao": "ao-key-prof"}) is True
    assert _is_bgp_conn_secure({"tcp-md5-key": "no"}) is False
    assert _is_bgp_conn_secure({}) is False

    # BGP y OSPF con 1 peer seguro y 1 inseguro -> False (all())
    cli_mixed = AsyncMock()
    cli_mixed.get = AsyncMock(
        side_effect=[
            [{"name": "p1", "tcp-md5-key": "s1"}, {"name": "p2", "tcp-md5-key": ""}],
            [{"interfaces": "ether1", "auth": "sha256"}, {"interfaces": "ether2", "auth": "none"}],
        ]
    )
    st_mixed = CisRouterTelemetryState()
    await _probe_bgp(cli_mixed, st_mixed)
    await _probe_ospf(cli_mixed, st_mixed)
    assert st_mixed.bgp_applicable is True and st_mixed.bgp_secure is False
    assert st_mixed.ospf_applicable is True and st_mixed.ospf_auth_present is False

    # 0 peers -> exento / PASS; HTTP 400 en WiFi y PoE -> exento / PASS
    cli_empty = AsyncMock()
    cli_empty.get = AsyncMock(
        side_effect=[
            [],  # bgp
            [],  # ospf
            MikrotikApiError(400, "no such command"),
            MikrotikApiError(400, "no such command"),
            MikrotikApiError(400, "no such command"),
            MikrotikApiError(400, "no such command"),
            MikrotikApiError(400, "no such command"),
        ]
    )
    st_empty = CisRouterTelemetryState()
    await _probe_bgp(cli_empty, st_empty)
    await _probe_ospf(cli_empty, st_empty)
    await _probe_wifi_security(cli_empty, st_empty)
    await _probe_poe(cli_empty, st_empty)
    assert st_empty.bgp_applicable is False and st_empty.bgp_secure is True
    assert st_empty.ospf_applicable is False and st_empty.ospf_auth_present is True
    assert st_empty.wifi_applicable is False and st_empty.wifi_security_hardened is True
    assert st_empty.poe_applicable is False and st_empty.poe_safe_mode is True

    # Concurrencia acotada con asyncio.Semaphore(4)
    active = 0
    max_seen = 0

    async def _slow_get(_path: str) -> Any:
        nonlocal active, max_seen
        active += 1
        max_seen = max(max_seen, active)
        await asyncio.sleep(0.005)
        active -= 1
        return []

    cli_par = AsyncMock()
    cli_par.get = AsyncMock(side_effect=_slow_get)
    await collect_cis_router_state(cli_par, uuid.uuid4())
    assert 1 <= max_seen <= 4


@pytest.mark.asyncio
async def test_auto_harden_router_runs_real_reaudit_or_pending_on_unreachable() -> None:
    from src.api.v1.compliance import auto_harden_router
    from src.schemas.enterprise import CisAuditResponse

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    claims = {
        "tid": str(tid),
        "sub": str(uuid.uuid4()),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "adm",
    }
    r_obj = Router(id=rid, tenant_id=tid, display_name="R-CIS", api_base_url="https://10.0.0.9:443")
    db = AsyncMock()
    db.execute.return_value = _OneResult(item=r_obj)
    cli = AsyncMock()
    cli.get = AsyncMock(return_value=[])
    cli.close = AsyncMock()
    req = MagicMock()
    req.client.host = "127.0.0.1"

    real_audit = CisAuditResponse(
        router_id=rid,
        router_name="R-CIS",
        security_score=82,
        compliance_grade="B",
        total_directives=1,
        passed_directives=1,
        failed_directives=0,
        directives=[],
        audited_at=datetime.now(UTC).isoformat(),
    )

    with (
        patch("src.api.v1.compliance.get_router_and_client", AsyncMock(return_value=(r_obj, cli))),
        patch("src.api.v1.compliance.execute_safe_mutation", AsyncMock(return_value={"applied_codes": ["CIS-1.1"]})),
        patch("src.api.v1.compliance.run_cis_audit", AsyncMock(return_value=real_audit)),
        patch("src.api.v1.compliance.write_audit_log", make_asserting_audit_mock()) as mock_audit,
    ):
        res = await auto_harden_router(
            rid,
            CisAutoHardenRequest(router_id=rid, directive_codes_to_apply=["CIS-1.1"]),
            req,
            db,
            claims,
        )
    assert res.new_security_score == 82
    assert mock_audit.await_args.kwargs["after_state"]["pending_reaudit"] is False

    with (
        patch("src.api.v1.compliance.get_router_and_client", AsyncMock(return_value=(r_obj, cli))),
        patch("src.api.v1.compliance.execute_safe_mutation", AsyncMock(return_value={"applied_codes": ["CIS-1.1"]})),
        patch("src.api.v1.compliance.run_cis_audit", AsyncMock(side_effect=RuntimeError("Router timeout"))),
        patch("src.api.v1.compliance.write_audit_log", make_asserting_audit_mock()) as mock_audit_pend,
    ):
        res_pend = await auto_harden_router(
            rid,
            CisAutoHardenRequest(router_id=rid, directive_codes_to_apply=["CIS-1.1"]),
            req,
            db,
            claims,
        )
    assert res_pend.new_security_score == 0
    assert mock_audit_pend.await_args.kwargs["after_state"]["pending_reaudit"] is True


# ============================================================================
# BLOQUE 3: Vault 401 Header + Revert Fail + Worker RLS / Pending / Filters
# ============================================================================


@pytest.mark.asyncio
async def test_vault_401_header_and_revert_failure_keeps_new_pass(fake_redis: FakeAsyncRedis) -> None:
    from src.api.v1.vault import _verify_admin_totp, rotate_now

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    totp_sec = pyotp.random_base32()
    ct_t, iv_t, tag_t = encrypt_aes_gcm(totp_sec.encode(), f"{tid}:{uid}".encode())
    user = User(
        id=uid,
        tenant_id=tid,
        username="vault_adm",
        role=SystemRoleEnum.TENANT_ADMIN,
        totp_enabled=True,
        totp_secret_ciphertext=ct_t,
        totp_secret_iv=iv_t,
        totp_secret_tag=tag_t,
    )
    ct_p, iv_p, tag_p = encrypt_aes_gcm(b"orig_pass_123", f"{tid}:{rid}".encode())
    vault = RouterCredentialsVault(
        router_id=rid,
        tenant_id=tid,
        api_username="rosgrid_svc",
        rotation_interval_days=45,
        current_password_ciphertext=ct_p,
        current_password_iv=iv_p,
        current_password_tag=tag_p,
    )
    router = Router(id=rid, tenant_id=tid, display_name="R-Vault", api_base_url="https://10.0.0.10:443", api_port=443)
    router.vault = vault

    db = AsyncMock()
    db.get.return_value = user
    db.execute.return_value = _OneResult(item=router)

    with pytest.raises(HTTPException) as exc_401:
        await _verify_admin_totp(db, tid, uid, "000000")
    assert exc_401.value.status_code == 401
    assert exc_401.value.headers is not None
    assert exc_401.value.headers.get("X-Auth-Error-Code") == "STEP_UP_2FA_INVALID"

    valid_code = pyotp.TOTP(totp_sec).now()
    claims = {
        "tid": str(tid),
        "sub": str(uid),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "vault_adm",
    }
    req = MagicMock()
    req.client.host = "127.0.0.1"
    req.headers = {"User-Agent": "pytest"}

    # Falla _rotate_on_device y falla revert -> previous conserva new_pass y status ROTATION_VERIFY_FAILED
    with (
        patch(
            "src.api.v1.vault._rotate_on_device",
            AsyncMock(side_effect=HTTPException(status_code=502, detail="verify fail")),
        ),
        patch("src.api.v1.vault._revert_manual_rotation_on_device", AsyncMock(return_value=False)),
        pytest.raises(HTTPException),
    ):
        await rotate_now(rid, req, claims=claims, db=db, payload=VaultRotateRequest(totp_code=valid_code))
    assert vault.last_rotation_status == "ROTATION_VERIFY_FAILED"
    assert vault.previous_password_ciphertext is not None

    # Éxito -> next_rotation_due_at actualizado a +45 días
    code2 = pyotp.TOTP(totp_sec).at(int(time.time()) + 30)
    with (
        patch("src.api.v1.vault._rotate_on_device", AsyncMock()),
        patch("src.api.v1.vault.write_audit_log", make_asserting_audit_mock()) as mock_vault_audit,
    ):
        before_call = datetime.now(UTC)
        res_ok = await rotate_now(rid, req, claims=claims, db=db, payload=VaultRotateRequest(totp_code=code2))
    assert res_ok.status == "SUCCESS"
    assert vault.next_rotation_due_at is not None
    assert vault.next_rotation_due_at >= before_call + timedelta(days=44)
    mock_vault_audit.assert_awaited_once()
    assert mock_vault_audit.await_args is not None
    assert mock_vault_audit.await_args.kwargs["actor_username"] == "vault_adm"


@pytest.mark.asyncio
async def test_vault_rotation_worker_preserves_previous_before_patch_and_reapplies_rls() -> None:
    from sqlalchemy.ext.asyncio import AsyncSession

    from src.workers.vault_rotation_worker import _persist_rotation_failure, _rotate_single_vault

    tid = uuid.uuid4()
    rid = uuid.uuid4()
    router = Router(
        id=rid,
        tenant_id=tid,
        display_name="R-W4",
        api_base_url="https://10.0.0.11:443",
        api_port=443,
        admin_state=RouterAdminStateEnum.PRODUCTION,
    )
    vault = MagicMock()
    vault.router_id = rid
    vault.tenant_id = tid
    vault.api_username = "svc"
    vault.rotation_interval_days = 30
    vault.current_password_ciphertext = b"cur-ct"
    vault.current_password_iv = b"cur-iv"
    vault.current_password_tag = b"cur-tag"
    vault.previous_password_ciphertext = b"orig-prev-ct"
    vault.previous_password_iv = b"orig-prev-iv"
    vault.previous_password_tag = b"orig-prev-tag"

    cli = AsyncMock()
    cli.password = "cur-pass"
    cli.patch = AsyncMock(side_effect=RuntimeError("PATCH failed before switch"))
    cli.close = AsyncMock()

    session = AsyncMock()
    session.execute.return_value = _OneResult(item=vault)

    with patch("src.workers.vault_rotation_worker._create_client_from_vault", return_value=cli):
        await _rotate_single_vault(session, vault, router)

    assert vault.previous_password_ciphertext == b"orig-prev-ct"
    assert vault.last_rotation_status == "FAILED"

    real_like_session = AsyncMock(spec=AsyncSession)
    real_like_session.execute.return_value = _OneResult(item=vault)
    with patch("src.workers.vault_rotation_worker.set_tenant_context", AsyncMock()) as mock_rls:
        await _persist_rotation_failure(real_like_session, vault, router)
    real_like_session.rollback.assert_awaited_once()
    mock_rls.assert_awaited_once_with(real_like_session, None, is_superadmin=True)


# ============================================================================
# BLOQUE 4: CVE + RBAC POST Destructivo + Firewall MC + Layer2 + RSC D5
# ============================================================================


@pytest.mark.asyncio
async def test_cve_inclusive_end_bound_disjoint_cpe_and_5min_ttl(tmp_path: Any) -> None:
    from src.services import cve_matcher as cve_mod

    payload = {
        "vulnerabilities": [
            {
                "cve": {
                    "id": "CVE-2026-77701",
                    "descriptions": [{"lang": "en", "value": "Disjoint inclusive ranges in RouterOS"}],
                    "metrics": {"cvssMetricV31": [{"cvssData": {"baseScore": 8.0, "baseSeverity": "HIGH"}}]},
                    "configurations": [
                        {
                            "nodes": [
                                {
                                    "cpeMatch": [
                                        {
                                            "criteria": "cpe:2.3:o:mikrotik:routeros:*:*:*:*:*:*:*:*",
                                            "versionStartIncluding": "7.0",
                                            "versionEndIncluding": "7.3",
                                        },
                                        {
                                            "criteria": "cpe:2.3:o:mikrotik:routeros:*:*:*:*:*:*:*:*",
                                            "versionStartIncluding": "7.10",
                                            "versionEndIncluding": "7.14.2",
                                        },
                                    ]
                                }
                            ]
                        }
                    ],
                    "published": "2026-06-01T00:00:00.000",
                }
            }
        ]
    }
    parsed = cve_mod._parse_nvd_response(payload, [])
    item = next(c for c in parsed if c.cve_id == "CVE-2026-77701")
    assert item.fixed_in_version == ">7.14.2"
    assert "superior a RouterOS v7.14.2" in item.remediation
    assert cve_mod.is_version_affected("7.2", item.affected_versions_expr) is True
    assert cve_mod.is_version_affected("7.6", item.affected_versions_expr) is False
    assert cve_mod.is_version_affected("7.14.2", item.affected_versions_expr) is True
    assert cve_mod.is_version_affected("7.14.3", item.affected_versions_expr) is False

    # TTL de 5 min en _CACHED_CATALOG
    disk_file = tmp_path / "catalog.json"
    disk_file.write_text(json.dumps([item.model_dump()]), encoding="utf-8")
    orig_cached, orig_at = cve_mod._CACHED_CATALOG, cve_mod._CACHED_CATALOG_LOADED_AT
    try:
        cve_mod._CACHED_CATALOG = []
        cve_mod._CACHED_CATALOG_LOADED_AT = time.monotonic() - 301.0
        with patch.object(cve_mod, "_CATALOG_PATH", disk_file):
            refreshed = cve_mod.load_cve_catalog()
        assert len(refreshed) == 1 and refreshed[0].cve_id == "CVE-2026-77701"
    finally:
        cve_mod._CACHED_CATALOG = orig_cached
        cve_mod._CACHED_CATALOG_LOADED_AT = orig_at


def test_rbac_checker_detects_all_destructive_post_rpcs() -> None:
    from src.rbac.checker import classify_critical_mikrotik_operation

    assert classify_critical_mikrotik_operation("POST", "/rest/ip/firewall/filter/remove", {"numbers": "*1"}) == (
        CriticalActionTypeEnum.FIREWALL_INPUT_OR_SERVICE_PORT_CHANGE
    )
    assert classify_critical_mikrotik_operation("POST", "/rest/interface/disable", {"numbers": "ether1"}) == (
        CriticalActionTypeEnum.WAN_TRUNK_INTERFACE_OR_IP_CHANGE
    )
    assert classify_critical_mikrotik_operation("POST", "/rest/system/routerboard/reset", {}) == (
        CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN
    )
    assert classify_critical_mikrotik_operation("POST", "/rest/system/package/update/install", {}) == (
        CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN
    )
    assert classify_critical_mikrotik_operation("POST", "/rest/system/reboot", {}) == (
        CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN
    )


@pytest.mark.asyncio
async def test_firewall_delete_connection_and_reset_counters_invoke_maker_checker() -> None:
    from src.api.v1.webfig_firewall import delete_connection, reset_counters

    rid = uuid.uuid4()
    claims = {"tid": str(uuid.uuid4()), "sub": str(uuid.uuid4()), "rol": SystemRoleEnum.SUPPORT_L2.value}
    client = AsyncMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    mc_resp = JSONResponse(status_code=202, content={"status": "INTERCEPTED_FOR_APPROVAL"})

    with (
        patch("src.api.v1.webfig_firewall.get_router_and_client", AsyncMock(return_value=(MagicMock(), client))),
        patch(
            "src.api.v1.webfig_firewall.intercept_maker_checker_if_needed",
            AsyncMock(return_value=mc_resp),
        ) as mc_mock,
    ):
        res_del = await delete_connection(rid, "*c1", proto="ip", claims=claims, db=AsyncMock())
        res_rst = await reset_counters(rid, proto="ip", table_type="filter", claims=claims, db=AsyncMock())

    assert res_del.status_code == 202
    assert res_rst.status_code == 202
    assert mc_mock.await_count == 2
    client.delete.assert_not_awaited()
    client.post.assert_not_awaited()


def test_webfig_layer2_blocks_all_forbidden_prefixes() -> None:
    from src.api.v1.webfig_layer2 import _validate_l2_path

    for forbidden in (
        "certificate",
        "file",
        "tool/fetch",
        "ip/ssh",
        "ip/cloud",
        "system/package",
        "system/routerboard/settings",
    ):
        with pytest.raises(HTTPException) as exc_403:
            _validate_l2_path(forbidden)
        assert exc_403.value.status_code == 403


@pytest.mark.asyncio
async def test_rsc_export_d5_ftps_polling_and_no_show_sensitive() -> None:
    from src.mikrotik.rsc_export import export_router_rsc

    client = AsyncMock()
    client.host = "10.250.3.20"
    client.port = 443
    client.username = "rosgrid_svc"
    client.password = "VaultSecret123"
    client.use_ssl = True
    client.ssl_pinned_fingerprint = None
    client.tenant_id = uuid.uuid4()
    client.router_id = uuid.uuid4()

    poll_count = 0

    async def _fake_get(path: str) -> Any:
        nonlocal poll_count
        if path == "ip/service":
            return [{"name": "ftp", "port": 21, "disabled": "false"}]
        if path.startswith("file?name="):
            poll_count += 1
            return [{"name": "rosgrid_bk.rsc", "size": "5120", ".id": "*f1"}]
        return []

    client.get = AsyncMock(side_effect=_fake_get)
    client.post = AsyncMock(return_value=[])
    client.delete = AsyncMock(return_value={})

    fake_ftp_tls = MagicMock()
    fake_ftp_tls.sock = None

    def _fake_retr(_cmd: str, cb: Any) -> None:
        cb(b"# header\n/interface bridge\nadd name=br0\n")

    fake_ftp_tls.retrbinary.side_effect = _fake_retr

    with (
        patch("src.mikrotik.rsc_export.ftplib.FTP_TLS", return_value=fake_ftp_tls) as mock_ftps,
        patch("src.mikrotik.rsc_export.asyncio.sleep", AsyncMock()) as mock_sleep,
    ):
        rsc = await export_router_rsc(client)

    assert "add name=br0" in rsc
    export_call = next(c for c in client.post.await_args_list if c.args[0] == "export")
    assert "show-sensitive" not in export_call.kwargs["json_data"]
    assert poll_count >= 2
    assert all(c.args[0] != 1.0 for c in mock_sleep.await_args_list)
    mock_ftps.assert_called_once()
    fake_ftp_tls.prot_p.assert_called_once()

    # Con use_ssl=False usa FTP plano y con /ip/service ftp disabled registra WORM en db
    client.use_ssl = False
    fake_ftp = MagicMock()
    fake_ftp.retrbinary.side_effect = _fake_retr
    with (
        patch("src.mikrotik.rsc_export.ftplib.FTP", return_value=fake_ftp) as mock_ftp,
        patch("src.mikrotik.rsc_export.asyncio.sleep", AsyncMock()),
    ):
        rsc_plain = await export_router_rsc(client)
    assert "add name=br0" in rsc_plain
    mock_ftp.assert_called_once()

    async def _ftp_off(_path: str) -> Any:
        return [{"name": "ftp", "port": 21, "disabled": "yes"}]

    client.get = AsyncMock(side_effect=_ftp_off)
    db_worm = AsyncMock()
    with (
        patch("src.mikrotik.rsc_export.write_audit_log", make_asserting_audit_mock()) as mock_worm,
        pytest.raises(Exception, match="/ip/service ftp"),
    ):
        await export_router_rsc(client, db=db_worm, router_display_name="R-D5", actor_username="noc_op")
    mock_worm.assert_awaited_once()
    assert mock_worm.await_args.kwargs["event_action"] == "RSC_EXPORT_FTP_SERVICE_DISABLED"


@pytest.mark.asyncio
async def test_rsc_export_fallbacks_large_read_cleanup_pin_verify_and_rest_synthesis() -> None:
    import ftplib
    import hashlib

    from src.mikrotik import rsc_export as rsc_mod

    # 1. clean_rsc_export_comments & _extract_raw_rsc_text variants
    assert rsc_mod.clean_rsc_export_comments("# header\n[]") == ""
    assert rsc_mod.clean_rsc_export_comments("# header\n{}") == ""
    cleaned_sample = rsc_mod.clean_rsc_export_comments("# header\n/system identity\nset name=R1")
    assert cleaned_sample == "/system identity\nset name=R1"
    assert rsc_mod._extract_raw_rsc_text("[]") == ""
    assert rsc_mod._extract_raw_rsc_text([{"data": "/ip pool"}, "[]"]) == "/ip pool"
    assert rsc_mod._extract_raw_rsc_text({"ret": "/ip route"}) == "/ip route"
    assert rsc_mod._extract_raw_rsc_text(12345) == ""

    # 2. _read_large_rsc_file: file/get direct vs chunked file/read fallback
    cli_get = AsyncMock()
    cli_get.post = AsyncMock(return_value={"ret": "/ip address add address=10.0.0.1/24"})
    assert await rsc_mod._read_large_rsc_file(cli_get, "bk.rsc", "*1", 8192) == "/ip address add address=10.0.0.1/24"
    assert await rsc_mod._try_file_get_contents(cli_get, "bk.rsc", "") is None

    cli_chunks = AsyncMock()
    cli_chunks.post = AsyncMock(
        side_effect=[
            RuntimeError("file/get unsupported"),
            {"ret": "A" * 32768},
            {"ret": "B" * 100},
        ]
    )
    large_txt = await rsc_mod._read_large_rsc_file(cli_chunks, "bk.rsc", "*1", 40000)
    assert len(large_txt) == 32868

    # 3. _list_router_files_metadata_safe fallback chain + _cleanup_stale_rosgrid_bk_files
    cli_meta = AsyncMock()
    cli_meta.get = AsyncMock(
        side_effect=[
            RuntimeError("filter unsupported"),
            [{"name": "rosgrid_bk_1.rsc", ".id": "*1"}, {"name": "other.txt", ".id": "*2"}],
        ]
    )
    cli_meta.post = AsyncMock(side_effect=RuntimeError("proplist unsupported"))
    found_meta = await rsc_mod._list_router_files_metadata_safe(cli_meta, "rosgrid_bk_1.rsc")
    assert len(found_meta) == 1 and found_meta[0]["name"] == "rosgrid_bk_1.rsc"

    cli_clean = AsyncMock()
    cli_clean.post = AsyncMock(
        return_value=[
            {"name": "rosgrid_bk_old.rsc", ".id": "*old"},
            {"name": "rosgrid_bk_keep.rsc", ".id": "*keep"},
            {"name": "manual.rsc", ".id": "*man"},
        ]
    )
    cli_clean.delete = AsyncMock(return_value={})
    await rsc_mod._cleanup_stale_rosgrid_bk_files(cli_clean, exclude_name="rosgrid_bk_keep.rsc")
    cli_clean.delete.assert_awaited_once_with("file/*old")

    # 4. _verify_ftps_peer_fingerprint: valid, empty cert, and mismatch
    cert_bytes = b"der-cert-bytes-rosgrid"
    fp_hex = hashlib.sha256(cert_bytes).hexdigest()
    fp_colon = ":".join(fp_hex[i : i + 2].upper() for i in range(0, len(fp_hex), 2))
    ftp_tls_ok = MagicMock()
    ftp_tls_ok.sock = MagicMock()
    ftp_tls_ok.sock.getpeercert = MagicMock(return_value=cert_bytes)
    rsc_mod._verify_ftps_peer_fingerprint(ftp_tls_ok, fp_colon)

    with pytest.raises(rsc_mod.RouterExportError, match="TOFU"):
        rsc_mod._verify_ftps_peer_fingerprint(ftp_tls_ok, "00" * 32)

    ftp_tls_empty = MagicMock()
    ftp_tls_empty.sock = MagicMock()
    ftp_tls_empty.sock.getpeercert = MagicMock(return_value=b"")
    with pytest.raises(rsc_mod.RouterExportError, match="certificado verificable"):
        rsc_mod._verify_ftps_peer_fingerprint(ftp_tls_empty, fp_colon)

    # 5. _download_rsc_via_ftp missing creds & FTP quit fallback
    no_cred_cli = MagicMock(host="", username="", password="")
    assert await rsc_mod._download_rsc_via_ftp(no_cred_cli, "f.rsc") is None

    ftp_err_quit = MagicMock()
    ftp_err_quit.retrbinary.side_effect = lambda _cmd, cb: cb(b"/ip dns set servers=1.1.1.1\n")
    ftp_err_quit.quit.side_effect = ftplib.error_temp("421 timeout")
    with patch("src.mikrotik.rsc_export.ftplib.FTP", return_value=ftp_err_quit):
        dl_txt = rsc_mod._download_rsc_via_ftp_sync("10.0.0.1", 21, "u", "p", "f.rsc", False, None)
    assert "1.1.1.1" in dl_txt
    ftp_err_quit.close.assert_called_once()

    # 6. _synthesize_rsc_from_rest, _export_via_fresh_ephemeral_session, missing ftp policy WORM
    cli_syn = AsyncMock()
    cli_syn.get = AsyncMock(
        side_effect=[
            [{"name": "br0", "vlan-filtering": "yes", "comment": "core bridge"}],
            [{"name": "dyn0", "dynamic": "true"}],
            RuntimeError("endpoint disabled"),
            [{"address": "10.0.0.1/24", "interface": "br0"}],
            [],
            [],
            [],
            [],
            [],
            [],
        ]
    )
    synth = await rsc_mod._synthesize_rsc_from_rest(cli_syn)
    assert "/interface bridge" in synth and 'comment="core bridge"' in synth
    assert "dyn0" not in synth

    with pytest.raises(rsc_mod.RouterExportError, match="D5"):
        await rsc_mod._export_via_fresh_ephemeral_session(cli_syn, "full", "bk")

    # Missing ftp policy path in export_router_rsc -> WORM RSC_EXPORT_MISSING_FTP_POLICY
    cli_perm = AsyncMock()
    cli_perm.host = "10.250.3.21"
    cli_perm.username = "svc_no_ftp"
    cli_perm.password = "pw"
    cli_perm.tenant_id = uuid.uuid4()
    cli_perm.router_id = uuid.uuid4()

    async def _perm_get(path: str) -> Any:
        if path == "ip/service":
            return [{"name": "ftp", "port": 21, "disabled": "false"}]
        if path == "user":
            return [{"name": "svc_no_ftp", "group": "rosgrid-limited"}]
        if path == "user/group":
            return [{"name": "rosgrid-limited", "policy": "api,rest-api,read,write"}]
        return []

    cli_perm.get = AsyncMock(side_effect=_perm_get)
    cli_perm.post = AsyncMock(side_effect=RuntimeError("not enough permissions"))
    db_perm = AsyncMock()
    with (
        patch("src.mikrotik.rsc_export.write_audit_log", make_asserting_audit_mock()) as mock_perm_worm,
        pytest.raises(rsc_mod.RouterExportError, match="política 'ftp'"),
    ):
        await rsc_mod.export_router_rsc(cli_perm, db=db_perm, router_display_name="R-Perm", actor_username="noc_op")
    mock_perm_worm.assert_awaited_once()
    assert mock_perm_worm.await_args.kwargs["event_action"] == "RSC_EXPORT_MISSING_FTP_POLICY"


@pytest.mark.asyncio
async def test_vault_rotation_worker_full_success_post_patch_revert_cycle_and_loop(
    fake_redis: FakeAsyncRedis,
) -> None:
    from src.models.core import Tenant, TenantStatusEnum
    from src.workers import vault_rotation_worker as vrw

    tid = uuid.uuid4()
    rid = uuid.uuid4()

    # 1. Password generator, backoff math, and failure tracking in KeyDB
    pwd = vrw._generate_safe_password()
    assert len(pwd) == 32 and all(ch in vrw._SAFE_ROS_CHARACTERS for ch in pwd)
    assert vrw._compute_backoff_timedelta(1) == timedelta(minutes=15)
    assert vrw._compute_backoff_timedelta(3) == timedelta(minutes=60)
    assert vrw._compute_backoff_timedelta(20) == timedelta(minutes=1440)

    att1 = await vrw._record_vault_failure_attempt(tid, rid)
    att2 = await vrw._record_vault_failure_attempt(tid, rid)
    assert (att1, att2) == (1, 2)
    await vrw._clear_vault_failure_attempt(tid, rid)
    assert await fake_redis.get(vrw._vault_failure_redis_key(tid, rid)) is None

    # 2. _resolve_old_password decrypts from vault when client.password is empty
    ct_old, iv_old, tag_old = encrypt_aes_gcm(b"OldVaultSecret#1", f"{tid}:{rid}".encode())
    vault = RouterCredentialsVault(
        router_id=rid,
        tenant_id=tid,
        api_username="rosgrid_svc",
        rotation_interval_days=30,
        current_password_ciphertext=ct_old,
        current_password_iv=iv_old,
        current_password_tag=tag_old,
        auto_rotate_enabled=True,
        next_rotation_due_at=datetime.now(UTC) - timedelta(hours=1),
    )
    router = Router(
        id=rid,
        tenant_id=tid,
        display_name="R-Rot-OK",
        api_base_url="https://10.20.0.1:443",
        api_port=443,
        admin_state=RouterAdminStateEnum.PRODUCTION,
    )
    vault.router = router
    assert vrw._resolve_old_password(MagicMock(password=""), vault, router) == "OldVaultSecret#1"

    # 3. _rotate_single_vault full success path: swaps current->previous, writes audit, clears pending/failures
    cli_ok = AsyncMock()
    cli_ok.password = "OldVaultSecret#1"  # qa-secret-fixture-ok
    cli_ok.patch = AsyncMock(return_value={})
    cli_ok.close = AsyncMock()
    sess_ok = AsyncMock()

    with (
        patch("src.redis_layer.client.get_redis_client", return_value=fake_redis),
        patch("src.workers.vault_rotation_worker._create_client_from_vault", return_value=cli_ok),
        patch("src.workers.vault_rotation_worker.write_audit_log", make_asserting_audit_mock()) as mock_vrw_audit,
    ):
        await vrw._rotate_single_vault(sess_ok, vault, router)

    assert vault.last_rotation_status == "SUCCESS"
    assert vault.previous_password_ciphertext == ct_old
    assert vault.current_password_ciphertext != ct_old
    assert await fake_redis.get(f"rg:{tid}:vault_rot_pending:{rid}") is None
    mock_vrw_audit.assert_awaited_once()
    assert mock_vrw_audit.await_args.kwargs["event_action"] == "VAULT_ROTATION_AUTOMATED"
    cli_ok.close.assert_awaited_once()

    # 4. Post-PATCH commit failure triggers _revert_router_password and sets FAILED with backoff
    cli_fail_commit = AsyncMock()
    cli_fail_commit.password = "OldVaultSecret#1"  # qa-secret-fixture-ok
    cli_fail_commit.patch = AsyncMock(return_value={})
    cli_fail_commit.close = AsyncMock()
    sess_fail = AsyncMock()
    sess_fail.commit = AsyncMock(side_effect=[None, RuntimeError("PG commit lost"), None])
    sess_fail.execute = AsyncMock(return_value=_OneResult(item=vault))

    with (
        patch("src.redis_layer.client.get_redis_client", return_value=fake_redis),
        patch("src.workers.vault_rotation_worker._create_client_from_vault", return_value=cli_fail_commit),
        patch("src.workers.vault_rotation_worker.write_audit_log", make_asserting_audit_mock()) as mock_fail_audit,
    ):
        await vrw._rotate_single_vault(sess_fail, vault, router)

    assert cli_fail_commit.patch.await_count == 2
    assert vault.last_rotation_status == "FAILED"
    mock_fail_audit.assert_awaited_once()

    # 5. run_vault_rotation_cycle & vault_rotation_worker_loop
    retired_router = Router(
        id=uuid.uuid4(),
        tenant_id=tid,
        display_name="R-Retired",
        api_base_url="https://10.20.0.2:443",
        api_port=443,
        admin_state=RouterAdminStateEnum.RETIRED,
    )
    retired_vault = RouterCredentialsVault(router_id=retired_router.id, tenant_id=tid, api_username="svc")
    retired_vault.router = retired_router

    sess_cycle = AsyncMock()
    sess_cycle.execute = AsyncMock(
        side_effect=[
            _OneResult(items=[vault, retired_vault]),
            _OneResult(item=vault),
        ]
    )

    class _CycleCtx:
        async def __aenter__(self) -> AsyncMock:
            return sess_cycle

        async def __aexit__(self, *_args: Any) -> None:
            return None

    with (
        patch("src.workers.vault_rotation_worker.async_session_maker", return_value=_CycleCtx()),
        patch("src.workers.vault_rotation_worker._rotate_single_vault", AsyncMock()) as mock_rot,
    ):
        await vrw.run_vault_rotation_cycle()
    mock_rot.assert_awaited_once_with(sess_cycle, vault, router)

    with (
        patch(
            "src.workers.vault_rotation_worker.run_vault_rotation_cycle",
            AsyncMock(side_effect=[RuntimeError("transient"), asyncio.CancelledError()]),
        ),
        patch("src.workers.vault_rotation_worker.asyncio.sleep", AsyncMock(return_value=None)),
    ):
        await vrw.vault_rotation_worker_loop()
    assert Tenant(id=tid, slug="t", name="T", status=TenantStatusEnum.ACTIVE).slug == "t"


@pytest.mark.asyncio
async def test_vault_rotation_worker_uncovered_error_fallbacks_and_real_session_cycle(
    fake_redis: FakeAsyncRedis,
) -> None:
    from sqlalchemy.ext.asyncio import AsyncSession

    from src.workers import vault_rotation_worker as vrw

    tid = uuid.uuid4()
    rid = uuid.uuid4()

    # 1. Redis failure fallbacks in failure tracking & pending rotation helpers
    with patch("src.redis_layer.client.get_redis_client", side_effect=RuntimeError("KeyDB down")):
        assert await vrw._record_vault_failure_attempt(tid, rid) == 1
        await vrw._clear_vault_failure_attempt(tid, rid)
        await vrw._store_pending_rotation_candidate(tid, rid, (b"c", b"i", b"t"))
        await vrw._clear_pending_rotation_candidate(tid, rid)

    with patch("src.redis_layer.client.get_redis_client", return_value=None):
        await vrw._store_pending_rotation_candidate(tid, rid, (b"c", b"i", b"t"))

    # 2. _reload_attached_vault edge paths (router_id=None and execute error)
    dummy_vault = RouterCredentialsVault(router_id=rid, tenant_id=tid, api_username="svc")
    assert await vrw._reload_attached_vault(AsyncMock(), dummy_vault, None) is dummy_vault

    err_sess = AsyncMock()
    err_sess.execute = AsyncMock(side_effect=RuntimeError("select fail"))
    assert await vrw._reload_attached_vault(err_sess, dummy_vault, rid) is dummy_vault

    # 3. _resolve_old_password: corrupt AES-GCM bytes and missing fields
    router = Router(
        id=rid,
        tenant_id=tid,
        display_name="R-Fallback",
        api_base_url="https://10.20.0.9:443",
        api_port=443,
        admin_state=RouterAdminStateEnum.PRODUCTION,
    )
    corrupt_vault = RouterCredentialsVault(
        router_id=rid,
        tenant_id=tid,
        api_username="svc",
        current_password_ciphertext=b"corrupt",
        current_password_iv=b"123456789012",
        current_password_tag=b"1234567890123456",
    )
    assert vrw._resolve_old_password(MagicMock(password=""), corrupt_vault, router) == ""
    assert vrw._resolve_old_password(MagicMock(password=""), dummy_vault, router) == ""

    # 4. _revert_router_password: empty old_password & patch exception
    cli_rev = AsyncMock()
    cli_rev.patch = AsyncMock(side_effect=RuntimeError("revert failed"))
    await vrw._revert_router_password(cli_rev, "svc", "new_p", "", "R-Fallback")
    cli_rev.patch.assert_not_awaited()
    await vrw._revert_router_password(cli_rev, "svc", "new_p", "old_p", "R-Fallback")
    cli_rev.patch.assert_awaited_once()

    # 5. _persist_rotation_failure when rollback and commit both fail
    broken_sess = AsyncMock()
    broken_sess.rollback = AsyncMock(side_effect=RuntimeError("rb fail"))
    broken_sess.execute = AsyncMock(return_value=_OneResult(item=dummy_vault))
    broken_sess.commit = AsyncMock(side_effect=RuntimeError("commit fail"))
    await vrw._persist_rotation_failure(broken_sess, dummy_vault, router)
    assert dummy_vault.last_rotation_status == "FAILED"

    # 6. run_vault_rotation_cycle with AsyncSession: reloaded is None -> skipped; reloaded present -> rotated
    vault_skip = RouterCredentialsVault(router_id=uuid.uuid4(), tenant_id=tid, api_username="svc_skip")
    router_skip = Router(
        id=vault_skip.router_id,
        tenant_id=tid,
        display_name="R-Skip",
        api_base_url="https://10.20.0.10:443",
        api_port=443,
        admin_state=RouterAdminStateEnum.PRODUCTION,
    )
    vault_skip.router = router_skip
    dummy_vault.router = router

    disc_sess = AsyncMock(spec=AsyncSession)
    disc_sess.info = {}
    disc_sess.execute = AsyncMock(
        side_effect=[
            MagicMock(),
            MagicMock(),
            _OneResult(items=[vault_skip, dummy_vault]),
        ]
    )

    v_sess_skip = AsyncMock(spec=AsyncSession)
    v_sess_skip.info = {}
    v_sess_skip.execute = AsyncMock(side_effect=[MagicMock(), MagicMock(), _OneResult(item=None)])

    v_sess_ok = AsyncMock(spec=AsyncSession)
    v_sess_ok.info = {}
    v_sess_ok.execute = AsyncMock(side_effect=[MagicMock(), MagicMock(), _OneResult(item=dummy_vault)])

    sessions_seq = [disc_sess, v_sess_skip, v_sess_ok]

    class _SeqCtx:
        def __init__(self, s: AsyncMock) -> None:
            self._s = s

        async def __aenter__(self) -> AsyncMock:
            return self._s

        async def __aexit__(self, *_args: Any) -> None:
            return None

    def _maker() -> _SeqCtx:
        return _SeqCtx(sessions_seq.pop(0))

    with (
        patch("src.workers.vault_rotation_worker.async_session_maker", side_effect=_maker),
        patch("src.workers.vault_rotation_worker._rotate_single_vault", AsyncMock()) as mock_rot_real,
    ):
        await vrw.run_vault_rotation_cycle()
    mock_rot_real.assert_awaited_once_with(v_sess_ok, dummy_vault, router)


@pytest.mark.asyncio
async def test_cve_matcher_uncovered_branches_ssrf_feeds_keydb_and_bounds(
    fake_redis: FakeAsyncRedis,
    tmp_path: Any,
) -> None:
    from src.schemas.cve import CveItem, UnanalyzedCveItem
    from src.services import cve_matcher as cve_mod

    # 1. parse_ros_version edge cases & _calculate_highest_fixed_version empty
    assert cve_mod.parse_ros_version("   ") is None
    assert cve_mod.parse_ros_version("100.1.0") is None
    assert cve_mod._calculate_highest_fixed_version([]) is None

    # 2. _is_exclusively_legacy_ros, _extract_fixed_version_from_text, _resolve_rss_fixed_version, _truncate_desc
    assert cve_mod._is_exclusively_legacy_ros("RouterOS version 7 is not affected", "CVE-2025-1111") is True
    assert cve_mod._is_exclusively_legacy_ros("Some generic flaw", "CVE-2016-1234") is True
    assert cve_mod._extract_fixed_version_from_text("fixed in RouterOS 6.49.10") == "6.49.10"
    assert cve_mod._resolve_rss_fixed_version("fixed in RouterOS 6.49.10", "CVE-2024-12345") is None
    truncated = cve_mod._truncate_desc("A" * 300, max_len=50)
    assert len(truncated) == 50 and truncated.endswith("...")

    # 3. Anti-XXE check in _parse_mikrotik_rss
    with pytest.raises(ValueError, match="Anti-XXE"):
        cve_mod._parse_mikrotik_rss("<!DOCTYPE foo><rss></rss>", [])

    # 4. _score_to_severity numeric thresholds
    assert cve_mod._score_to_severity(9.5, "") == "CRITICAL"
    assert cve_mod._score_to_severity(7.5, "") == "HIGH"
    assert cve_mod._score_to_severity(4.5, "") == "MEDIUM"
    assert cve_mod._score_to_severity(2.0, "") == "LOW"

    # 5. _resolve_all_nvd_version_bounds, _resolve_nvd_version_bounds, _extract_nvd_title, invalid items
    assert cve_mod._resolve_all_nvd_version_bounds([(None, False, None, True)], "no version here") == []
    assert cve_mod._resolve_all_nvd_version_bounds([], "fixed in RouterOS 7.16.1") == [("7.0.0", False, "7.16.1", True)]
    assert cve_mod._resolve_all_nvd_version_bounds([], "no version") == []
    assert cve_mod._resolve_nvd_version_bounds([], "fixed in 7.15.2") == ("7.0.0", False, "7.15.2", True)
    assert cve_mod._resolve_nvd_version_bounds([], "no version") is None

    cwe_title = cve_mod._extract_nvd_title(
        {"weaknesses": [{"description": [{"value": "CWE-78"}]}]},
        "CVE-2026-60001",
    )
    assert "CWE-78" in cwe_title
    assert cve_mod._parse_nvd_item({"id": "INVALID"}) is None
    assert cve_mod._parse_nvd_item({"id": "CVE-2026-60002", "descriptions": []}) is None

    assert cve_mod._parse_single_unanalyzed_nvd_item({"id": "BAD"}) is None
    assert cve_mod._parse_single_unanalyzed_nvd_item({"id": "CVE-2026-60003", "configurations": [{}]}) is None
    rej_item = {
        "id": "CVE-2026-60004",
        "vulnStatus": "Rejected",
        "descriptions": [{"lang": "en", "value": "RouterOS"}],
    }
    assert cve_mod._parse_single_unanalyzed_nvd_item(rej_item) is None
    other_item = {
        "id": "CVE-2026-60005",
        "vulnStatus": "Awaiting Analysis",
        "descriptions": [{"lang": "en", "value": "Other"}],
    }
    assert cve_mod._parse_single_unanalyzed_nvd_item(other_item) is None

    # 6. KeyDB catalog/unanalyzed async loaders + error fallbacks + _persist_catalog_safe
    sample_cve = CveItem(
        cve_id="CVE-2026-60010",
        title="Test CVE",
        cvss_score=7.5,
        severity="HIGH",
        affected_versions_expr=">=7.0.0,<7.16.0",
        fixed_in_version="7.16.0",
        description_es="Desc",
        remediation="Upgrade",
        published_date="2026-06-01",
        source="NIST_NVD",
    )
    sample_un = UnanalyzedCveItem(
        cve_id="CVE-2026-60011",
        vuln_status="Awaiting Analysis",
        published_date="2026-06-02",
        description_es="Pending",
        nvd_url="https://nvd.nist.gov/vuln/detail/CVE-2026-60011",
    )
    orig_cat = cve_mod._CACHED_CATALOG
    orig_at = cve_mod._CACHED_CATALOG_LOADED_AT
    orig_un = cve_mod._CACHED_UNANALYZED
    try:
        cve_mod._CACHED_CATALOG = None
        cve_mod._CACHED_CATALOG_LOADED_AT = None
        cve_mod._CACHED_UNANALYZED = [sample_un]

        await fake_redis.set(cve_mod.CVE_CATALOG_REDIS_KEY, json.dumps([sample_cve.model_dump()]))
        loaded_kdb = await cve_mod.load_cve_catalog_async(force_reload=True)
        assert len(loaded_kdb) == 1 and loaded_kdb[0].cve_id == "CVE-2026-60010"
        # Fresh cache hit
        assert len(await cve_mod.load_cve_catalog_async(force_reload=False)) == 1
        assert len(await cve_mod.load_unanalyzed_cves_async(force_reload=False)) == 1

        # Redis failure fallbacks
        disk_cat = tmp_path / "cat.json"
        disk_cat.write_text(json.dumps([sample_cve.model_dump()]), encoding="utf-8")
        with (
            patch("src.services.cve_matcher.get_redis_client", side_effect=RuntimeError("redis err")),
            patch.object(cve_mod, "_CATALOG_PATH", disk_cat),
        ):
            disk_loaded = await cve_mod.load_cve_catalog_async(force_reload=True)
            assert len(disk_loaded) == 1
            un_fallback = await cve_mod.load_unanalyzed_cves_async(force_reload=True)
            assert len(un_fallback) == 1
            await cve_mod._persist_catalog_keydb([sample_cve])
            await cve_mod._persist_unanalyzed_keydb([sample_un])

        cve_mod._persist_catalog_safe([sample_cve])
        assert cve_mod._CACHED_CATALOG == [sample_cve]
    finally:
        cve_mod._CACHED_CATALOG = orig_cat
        cve_mod._CACHED_CATALOG_LOADED_AT = orig_at
        cve_mod._CACHED_UNANALYZED = orig_un

    # 7. fetch_nvd_cves (SSRF block, apiKey header, non-200) & custom feeds & RSS SSRF
    http_cli = AsyncMock()
    with patch("src.services.cve_matcher.is_safe_outbound_url_async", AsyncMock(return_value=False)):
        assert await cve_mod.fetch_nvd_cves(http_cli, api_url="http://127.0.0.1/nvd") is None
        assert await cve_mod._sync_custom_feed_url(http_cli, "http://127.0.0.1/feed", {}, []) == []
        rss_blocked = await cve_mod._download_mikrotik_rss_safe(http_cli, "http://127.0.0.1/rss", {}, [sample_cve])
        assert rss_blocked == ([sample_cve], False)

    http_cli.get = AsyncMock(return_value=MagicMock(status_code=503, text="error"))
    with patch("src.services.cve_matcher.is_safe_outbound_url_async", AsyncMock(return_value=True)):
        assert await cve_mod.fetch_nvd_cves(http_cli, api_key="secret-nvd-key") is None
        assert http_cli.get.await_args.kwargs["headers"]["apiKey"] == "secret-nvd-key"
        assert await cve_mod._sync_custom_feed_url(http_cli, "https://example.com/feed", {}, []) == []

        # Corrupt JSON starting with '{'
        http_cli.get = AsyncMock(
            return_value=MagicMock(status_code=200, text="{corrupt", json=MagicMock(side_effect=ValueError("bad json")))
        )
        assert await cve_mod._sync_custom_feed_url(http_cli, "https://example.com/bad", {}, []) == []

        # Custom RSS feed URL
        rss_xml = (
            "<rss><channel><item><title>CVE-2026-60020</title>"
            "<description>Critical flaw fixed in RouterOS 7.20.1</description>"
            "</item></channel></rss>"
        )
        http_cli.get = AsyncMock(return_value=MagicMock(status_code=200, text=rss_xml))
        rss_items = await cve_mod._sync_custom_feed_url(http_cli, "https://example.com/rss", {}, [])
        assert len(rss_items) == 1 and rss_items[0].cve_id == "CVE-2026-60020"

        # Unknown plain text
        http_cli.get = AsyncMock(return_value=MagicMock(status_code=200, text="plain text"))
        assert await cve_mod._sync_custom_feed_url(http_cli, "https://example.com/txt", {}, []) == []

    assert cve_mod._parse_custom_json({"vulnerabilities": []}, []) == []
    assert cve_mod._parse_custom_json(42, []) == []
