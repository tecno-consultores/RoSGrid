# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Contratos unitarios de endurecimiento Ola 0A (REQ-001..REQ-008, REQ-010 y WORM rsc_export)."""

from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import jwt
import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.responses import Response

from src.api.v1 import auth as auth_api
from src.api.v1 import compliance as compliance_api
from src.api.v1 import users as users_api
from src.api.v1 import vault as vault_api
from src.api.v1 import webfig_firewall as wf_fw
from src.api.v1 import webfig_layer2 as wf_l2
from src.api.v1 import webfig_system_tools as wf_sys
from src.core.config import settings
from src.core.crypto import encrypt_aes_gcm
from src.db import session as db_session_mod
from src.main import app
from src.mikrotik import client as ros_client_mod
from src.mikrotik import rsc_export as rsc_mod
from src.mikrotik import safemode as safemode_mod
from src.mikrotik import vault_client as vault_client_mod
from src.models.core import SystemCveCatalog, SystemRoleEnum, SystemRuntimeSetting, Tenant
from src.models.inventory import Router, RouterCredentialsVault
from src.redis_layer import idempotency as idemp_mod
from src.redis_layer import sessions as sessions_mod
from src.schemas.cve import CveItem, UnanalyzedCveItem
from src.schemas.diagnostics_siem import SiemForwarderConfigUpdateRequest
from src.schemas.inventory import VaultRotateRequest, validate_router_target_url
from src.services import cve_matcher as cve_mod
from src.services import diagnostics_and_siem as siem_mod
from src.services.compliance import cis_catalog as cis_mod
from src.workers import runner as runner_mod
from src.workers import syslog_collector as syslog_mod
from src.workers import vault_rotation_worker as vault_worker_mod
from tests.conftest import FakeAsyncRedis, make_asserting_audit_mock


class _ScalarResult:
    def __init__(self, item: Any = None, items: list[Any] | None = None) -> None:
        self._item = item
        self._items = items if items is not None else ([] if item is None else [item])

    def scalar_one_or_none(self) -> Any:
        return self._item

    def scalars(self) -> Any:
        items = self._items

        class _Scalars:
            def all(self) -> list[Any]:
                return items

        return _Scalars()


def _make_req(
    method: str = "POST",
    path: str = "/api/v1/inventory/routers",
    headers: list[tuple[bytes, bytes]] | None = None,
    body: bytes = b"{}",
    app_obj: Any = None,
) -> Request:
    scope: dict[str, Any] = {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": b"",
        "headers": headers or [],
    }
    if app_obj is not None:
        scope["app"] = app_obj
    sent = False

    async def _receive() -> dict[str, Any]:
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(scope, _receive)


def test_req_001_feature_flags_and_tenants_privilege_escalation_blocked() -> None:
    """REQ-001: TENANT_ADMIN no puede asignar TENANT_MANAGEMENT ni acciones donde su decisión es DENY."""
    with pytest.raises(HTTPException) as exc_tm:
        users_api._enforce_no_flag_privilege_escalation(
            actor_role=SystemRoleEnum.TENANT_ADMIN,
            actor_overrides={},
            incoming={"TENANT_MANAGEMENT": "ALLOW"},
        )
    assert exc_tm.value.status_code == 403

    with pytest.raises(HTTPException) as exc_deny:
        users_api._enforce_no_flag_privilege_escalation(
            actor_role=SystemRoleEnum.SUPPORT_L1,
            actor_overrides={},
            incoming={"USER_MANAGEMENT": "ALLOW"},
        )
    assert exc_deny.value.status_code == 403

    # SUPERADMIN_GLOBAL sí puede otorgar TENANT_MANAGEMENT
    users_api._enforce_no_flag_privilege_escalation(
        actor_role=SystemRoleEnum.SUPERADMIN_GLOBAL,
        actor_overrides={},
        incoming={"TENANT_MANAGEMENT": "ALLOW"},
    )


def test_req_002_system_scripts_endpoints_removed() -> None:
    """REQ-002: endpoints /webfig/system/scripts* eliminados por completo (SECURITY.md §3.7)."""
    assert not hasattr(wf_sys, "list_scripts")
    assert not hasattr(wf_sys, "create_script")
    assert not hasattr(wf_sys, "run_script")
    paths = {getattr(r, "path", "") for r in app.routes}
    assert "/api/v1/routers/{router_id}/webfig/system/scripts" not in paths
    assert "/api/v1/routers/{router_id}/webfig/system/scripts/{item_id}/run" not in paths


def test_req_003_safemode_firewall_and_layer2_reject_cli_injection_keys() -> None:
    """REQ-003: claves de atributo con metacaracteres CLI RouterOS rechazadas en safemode, firewall y L2."""
    assert safemode_mod.validate_ros_attribute_key("dst-address") == "dst-address"
    assert safemode_mod.validate_ros_attribute_key("in.interface_1") == "in.interface-1"

    for bad_key in ("comment; /user add", "foo\nbar", "a[0]", "BadUpper", "a" * 65, "", "$var"):
        with pytest.raises(ValueError):
            safemode_mod.validate_ros_attribute_key(bad_key)

        with pytest.raises(HTTPException) as exc_fw:
            wf_fw._validate_extra_firewall_keys({bad_key: "1"})
        assert exc_fw.value.status_code == 422

        with pytest.raises(HTTPException) as exc_l2:
            wf_l2._strip_identity_keys({bad_key: "1"})
        assert exc_l2.value.status_code == 422

    escaped = safemode_mod._escape_ros_selector_val("a[b]$c\\d")
    assert "\\[" in escaped and "\\$" in escaped and "\\\\" in escaped
    with pytest.raises(ValueError):
        safemode_mod._build_set_command("/ip/firewall/filter", "*1", {"bad;cmd": "x"})
    with pytest.raises(ValueError):
        safemode_mod.build_rollback_command("/ip/firewall; /quit", "create", item_id="*1")


@pytest.mark.asyncio
async def test_req_004_pool_in_flight_tofu_fail_closed_and_prod_https_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """REQ-004: pool in_flight/draining, TOFU fail-closed, bloqueo http:// y FTP plano en producción."""
    # 1. Bloqueo de http:// en producción y permiso en development
    monkeypatch.setattr(settings, "ROSGRID_ENV", "production")
    with pytest.raises(ValueError, match=r"(?i)https"):
        validate_router_target_url("http://192.0.2.10:80")
    with pytest.raises(ValueError, match=r"(?i)http"):
        ros_client_mod.MikrotikRestClient(host="192.0.2.10", port=80, username="api", password="pwd", use_ssl=False)
    monkeypatch.setattr(settings, "ROSGRID_ENV", "development")
    assert validate_router_target_url("http://192.0.2.10:80") == "http://192.0.2.10:80"

    # 2. Pool defers aclose while in_flight > 0
    fake_async_client = MagicMock(spec=httpx.AsyncClient)
    fake_async_client.is_closed = False
    fake_async_client.aclose = AsyncMock()
    entry = ros_client_mod._PooledTargetClient(
        client=fake_async_client,
        loop=asyncio.get_running_loop(),
        semaphore=asyncio.Semaphore(4),
        in_flight=1,
    )
    evicted_busy: list[httpx.AsyncClient] = []
    ros_client_mod._collect_evictable_client(entry, asyncio.get_running_loop(), evicted_busy)
    assert evicted_busy == []
    assert entry.draining is True
    fake_async_client.aclose.assert_not_awaited()

    entry.in_flight = 0
    evicted_idle: list[httpx.AsyncClient] = []
    ros_client_mod._collect_evictable_client(entry, asyncio.get_running_loop(), evicted_idle)
    assert evicted_idle == [fake_async_client]

    # 3. Fail-closed TOFU cuando falta _pool._network_backend
    bad_transport = MagicMock()
    bad_transport._pool = object()
    https_cli = ros_client_mod.MikrotikRestClient(
        host="192.0.2.10", port=443, username="api", password="pwd", use_ssl=True, ssl_pinned_fingerprint="a" * 64
    )
    with patch("src.mikrotik.client.httpx.AsyncHTTPTransport", return_value=bad_transport):
        with pytest.raises(RuntimeError, match="TOFU"):
            https_cli._build_pooled_httpx_client([])
    ros_client_mod._SHARED_CLIENT_POOL.clear()

    # 4. FTPS verifica huella ANTES de ftp.login() y bloquea FTP en texto claro en producción
    call_order: list[str] = []

    class _FakeFtpTls:
        def __init__(self, context: Any = None) -> None:
            self.sock = MagicMock()

        def connect(self, host: str, port: int, timeout: float) -> None:
            call_order.append("connect")

        def auth(self) -> None:
            call_order.append("auth")

        def login(self, user: str, passwd: str) -> None:
            call_order.append("login")

        def prot_p(self) -> None:
            call_order.append("prot_p")

        def retrbinary(self, cmd: str, cb: Any) -> None:
            call_order.append("retrbinary")
            cb(b"/system identity set name=ok\n")

        def quit(self) -> None:
            call_order.append("quit")

        def close(self) -> None:
            call_order.append("close")

    with (
        patch("src.mikrotik.rsc_export.ftplib.FTP_TLS", _FakeFtpTls),
        patch(
            "src.mikrotik.rsc_export._verify_ftps_peer_fingerprint",
            side_effect=lambda *_a, **_kw: call_order.append("verify_fp"),
        ),
    ):
        data = rsc_mod._download_rsc_via_ftp_sync("192.0.2.10", 21, "api", "pwd", "bkp.rsc", True, "f" * 64)
    assert "identity" in data
    assert call_order.index("auth") < call_order.index("verify_fp") < call_order.index("login")

    monkeypatch.setattr(settings, "ROSGRID_ENV", "production")
    with pytest.raises(rsc_mod.RouterExportError, match="FTPS"):
        rsc_mod._download_rsc_via_ftp_sync("192.0.2.10", 21, "api", "pwd", "bkp.rsc", False, None)
    monkeypatch.setattr(settings, "ROSGRID_ENV", "development")

    # 5. REQ-009: _write_rsc_audit_on_session usa SystemRoleEnum.SERVICE_ACCOUNT
    db_mock = AsyncMock()
    with patch("src.mikrotik.rsc_export.write_audit_log", make_asserting_audit_mock()) as mock_rsc_audit:
        await rsc_mod._write_rsc_audit_on_session(
            db_mock,
            uuid.uuid4(),
            "system:rsc_export",
            "RSC_EXPORT_FAILED",
            uuid.uuid4(),
            "R1",
            "timeout",
        )
    mock_rsc_audit.assert_awaited_once()
    assert mock_rsc_audit.await_args is not None
    assert mock_rsc_audit.await_args.kwargs["actor_role"] == SystemRoleEnum.SERVICE_ACCOUNT.value


@pytest.mark.asyncio
async def test_req_005_durable_pg17_write_through_and_rehydration_on_keydb_miss() -> None:
    """REQ-005: SIEM, CIS policies/applied, public_registration y CVE persisten en PG17 y rehidratan KeyDB."""
    fake_redis = FakeAsyncRedis()
    tid = uuid.uuid4()
    rid = uuid.uuid4()

    # 1. SIEM config write-through + rehydration con AsyncSession real-like
    tenant_row = Tenant(id=tid, slug="isp-pg17", name="ISP PG17")
    pg_db = AsyncMock(spec=AsyncSession)
    pg_db.execute = AsyncMock(side_effect=[_ScalarResult(item=tenant_row), _ScalarResult(item=None)])
    with patch("src.services.diagnostics_and_siem.get_redis_client", return_value=fake_redis):
        payload = SiemForwarderConfigUpdateRequest(
            enabled=True,
            protocol="LOKI_HTTP",
            host="loki.isp.local",
            port=3100,
            endpoint_path="/loki/api/v1/push",
            use_tls=True,
            auth_token="placeholder-siem-token",
        )
        # Simular miss inicial y escritura write-through
        pg_db.execute = AsyncMock(side_effect=[_ScalarResult(item=None), _ScalarResult(item=tenant_row)])
        resp = await siem_mod.update_siem_forwarder_config(str(tid), payload, db=pg_db)
        assert resp.enabled is True
        assert isinstance(tenant_row.siem_config_json, dict)

        # Vaciar KeyDB y verificar rehidratación desde PG17
        await fake_redis.delete(siem_mod._siem_config_redis_key(str(tid)))
        pg_db.execute = AsyncMock(return_value=_ScalarResult(item=tenant_row.siem_config_json))
        loaded = await siem_mod._load_raw_siem_config(str(tid), db=pg_db)
        assert loaded["enabled"] is True
        assert loaded["host"] == "loki.isp.local"
        assert loaded["auth_token"] == "placeholder-siem-token"
        assert await fake_redis.get(siem_mod._siem_config_redis_key(str(tid))) is not None

    # 2. CIS policies + applied codes PG17 write-through & rehydration
    pg_cis = {"profile": "ISP_EDGE", "updated_at": datetime.now(UTC).isoformat(), "rules": []}
    pg_db_cis = AsyncMock(spec=AsyncSession)
    pg_db_cis.execute = AsyncMock(return_value=_ScalarResult(item=pg_cis))
    cis_resp = await cis_mod.get_tenant_cis_policies(tid, redis_factory=lambda: fake_redis, db=pg_db_cis)
    assert cis_resp.profile == "ISP_EDGE"
    assert await fake_redis.get(f"rg:{tid}:cis_policies_config") is not None

    router_row = Router(id=rid, tenant_id=tid, display_name="R-CIS", cis_applied_state_json=["CIS-01"])
    pg_db_r = AsyncMock(spec=AsyncSession)
    pg_db_r.execute = AsyncMock(return_value=_ScalarResult(item=router_row))
    with patch("src.api.v1.compliance.get_redis_client", return_value=fake_redis):
        await compliance_api._persist_cis_applied_codes(tid, rid, ["CIS-02"], db=pg_db_r)
        assert router_row.cis_applied_state_json == ["CIS-01", "CIS-02"]
        await fake_redis.delete(f"rg:{tid}:router:{rid}:cis_applied")
        pg_db_r.execute = AsyncMock(return_value=_ScalarResult(item=router_row.cis_applied_state_json))
        rehydrated_codes = await compliance_api._load_applied_cis_codes(tid, rid, db=pg_db_r)
        assert rehydrated_codes == {"CIS-01", "CIS-02"}

    # 3. public_registration_enabled PG17 write-through & rehydration (tenant + global)
    pg_db_reg = AsyncMock(spec=AsyncSession)
    pg_db_reg.add = MagicMock()
    pg_db_reg.commit = AsyncMock()
    pg_db_reg.execute = AsyncMock(return_value=_ScalarResult(item=None))
    sa_claims = {
        "tid": str(tid),
        "sub": str(uuid.uuid4()),
        "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value,
        "preferred_username": "sa",
    }
    with (
        patch("src.api.v1.users.get_redis_client", return_value=fake_redis),
        patch("src.api.v1.users.set_tenant_context", AsyncMock()),
        patch("src.api.v1.users.write_audit_log", make_asserting_audit_mock()) as mock_reg_audit,
    ):
        await users_api.toggle_registration(
            users_api.ToggleRegistrationRequest(enabled=True),
            claims=sa_claims,
            db=pg_db_reg,
        )
        mock_reg_audit.assert_awaited_once()
        pg_db_reg.add.assert_called_once()
        added_setting = pg_db_reg.add.call_args.args[0]
        assert isinstance(added_setting, SystemRuntimeSetting)
        assert added_setting.value_json == {"enabled": True}

    await fake_redis.delete("rg:config:public_registration_enabled")
    pg_db_auth = AsyncMock(spec=AsyncSession)
    pg_db_auth.execute = AsyncMock(side_effect=[_ScalarResult(item=None), _ScalarResult(item={"enabled": True})])
    assert await auth_api._resolve_public_registration_enabled(fake_redis, tid, db=pg_db_auth) is True
    assert await fake_redis.get("rg:config:public_registration_enabled") == "true"

    # 4. CVE catalog & unanalyzed PG17 persistence + rehydration
    sample_cve = CveItem(
        cve_id="CVE-2026-99999",
        severity="CRITICAL",
        cvss_score=9.8,
        title="RouterOS Test CVE",
        description_es="Vulnerabilidad de prueba para verificación PG17",
        remediation="Actualizar a 7.16.2",
        affected_versions_expr="<7.16.2",
        fixed_in_version="7.16.2",
        published_date="2026-10-01",
    )
    sample_unan = UnanalyzedCveItem(
        cve_id="CVE-2026-88888",
        description_es="Boletín NVD en análisis pendiente",
        published_date="2026-10-02",
        vuln_status="Awaiting Analysis",
        nvd_url="https://nvd.nist.gov/vuln/detail/CVE-2026-88888",
    )
    cve_row = SystemCveCatalog(
        id=1,
        catalog_json=[sample_cve.model_dump()],
        unanalyzed_json=[sample_unan.model_dump()],
    )
    pg_db_cve = AsyncMock(spec=AsyncSession)
    pg_db_cve.execute = AsyncMock(return_value=_ScalarResult(item=cve_row))

    @asynccontextmanager
    async def _cve_session_ctx() -> Any:
        yield pg_db_cve

    with (
        patch("src.services.cve_matcher.get_redis_client", return_value=fake_redis),
        patch("src.db.session.async_session_maker", side_effect=_cve_session_ctx),
        patch("src.db.session.set_tenant_context", AsyncMock()),
    ):
        await cve_mod._persist_catalog_keydb([sample_cve])
        await cve_mod._persist_unanalyzed_keydb([sample_unan])
        await fake_redis.delete(cve_mod.CVE_CATALOG_REDIS_KEY, cve_mod.CVE_UNANALYZED_REDIS_KEY)
        cat = await cve_mod.load_cve_catalog_async(force_reload=True)
        unan = await cve_mod.load_unanalyzed_cves_async(force_reload=True)
        assert [c.cve_id for c in cat] == ["CVE-2026-99999"]
        assert [u.cve_id for u in unan] == ["CVE-2026-88888"]
        assert await fake_redis.get(cve_mod.CVE_CATALOG_REDIS_KEY) is not None
        assert await fake_redis.get(cve_mod.CVE_UNANALYZED_REDIS_KEY) is not None


@pytest.mark.asyncio
async def test_req_006_vault_atomic_lock_pending_and_reconciliation() -> None:
    """REQ-006: lock distribuido, pending_password persistido pre-PATCH, fallback client, 409 y reconciliación."""
    fake_redis = FakeAsyncRedis()
    tid = uuid.uuid4()
    rid = uuid.uuid4()

    with patch("src.redis_layer.client.get_redis_client", return_value=fake_redis):
        tok1 = await vault_worker_mod.acquire_vault_rotation_lock(tid, rid)
        assert tok1 is not None
        tok2 = await vault_worker_mod.acquire_vault_rotation_lock(tid, rid)
        assert tok2 is None

        # rotate_now rechaza con 409 mientras el lock distribuido está activo
        claims = {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": SystemRoleEnum.TENANT_ADMIN.value}
        with (
            patch("src.api.v1.vault._verify_admin_totp", AsyncMock()),
            patch("src.api.v1.vault._check_router_permission", AsyncMock()),
            pytest.raises(HTTPException) as exc_409,
        ):
            await vault_api.rotate_now(
                rid,
                _make_req(),
                claims=claims,
                db=AsyncMock(),
                payload=VaultRotateRequest(totp_code="123456"),
            )
        assert exc_409.value.status_code == 409

        await vault_worker_mod.release_vault_rotation_lock(tid, rid, tok1)
        tok3 = await vault_worker_mod.acquire_vault_rotation_lock(tid, rid)
        assert tok3 is not None
        await vault_worker_mod.release_vault_rotation_lock(tid, rid, tok3)

    # Vault client decrypts pending_password for fallback auth
    aad = f"{tid}:{rid}".encode()
    cur_ct, cur_iv, cur_tag = encrypt_aes_gcm(b"OldPass123!", aad)
    pen_ct, pen_iv, pen_tag = encrypt_aes_gcm(b"PendingPass456!", aad)
    vault = RouterCredentialsVault(
        router_id=rid,
        tenant_id=tid,
        api_username="rosgrid-api",
        current_password_ciphertext=cur_ct,
        current_password_iv=cur_iv,
        current_password_tag=cur_tag,
        pending_password_ciphertext=pen_ct,
        pending_password_iv=pen_iv,
        pending_password_tag=pen_tag,
        last_rotation_status="PENDING",
    )
    router = Router(
        id=rid,
        tenant_id=tid,
        display_name="CCR-Vault-Test",
        api_base_url="https://192.0.2.50:443",
        api_port=443,
    )
    router.vault = vault
    vault.router = router

    client = vault_client_mod.create_client_from_vault(router, tid)
    assert client.password == "OldPass123!"
    assert client.pending_password == "PendingPass456!"

    # 1. Reconciliación completa (reconcile_pending_vault_rotations) -> PROMOTED
    disc_sess = AsyncMock(spec=AsyncSession)
    disc_sess.execute = AsyncMock(return_value=_ScalarResult(items=[vault]))
    rec_sess = AsyncMock(spec=AsyncSession)
    rec_sess.execute = AsyncMock(return_value=_ScalarResult(item=vault))
    rec_sess.commit = AsyncMock()
    sess_iter = iter([disc_sess, rec_sess])

    @asynccontextmanager
    async def _rec_session_ctx() -> Any:
        yield next(sess_iter)

    with (
        patch("src.redis_layer.client.get_redis_client", return_value=fake_redis),
        patch("src.workers.vault_rotation_worker.async_session_maker", side_effect=_rec_session_ctx),
        patch("src.workers.vault_rotation_worker.set_tenant_context", AsyncMock()),
        patch("src.workers.vault_rotation_worker._probe_password_on_router", AsyncMock(return_value=True)),
        patch("src.workers.vault_rotation_worker.write_audit_log", make_asserting_audit_mock()) as mock_rec_audit,
        patch("src.workers.vault_rotation_worker._clear_pending_rotation_candidate", AsyncMock()),
        patch("src.workers.vault_rotation_worker._clear_vault_failure_attempt", AsyncMock()),
    ):
        reconciled_cnt = await vault_worker_mod.reconcile_pending_vault_rotations()
    assert reconciled_cnt == 1
    mock_rec_audit.assert_awaited_once()
    assert vault.last_rotation_status == "SUCCESS"
    assert vault.current_password_ciphertext == pen_ct
    assert vault.previous_password_ciphertext == cur_ct
    assert vault.pending_password_ciphertext is None

    # 2. Reconciliación -> REVERTED cuando RouterOS conserva current_password
    vault.pending_password_ciphertext = cur_ct
    vault.pending_password_iv = cur_iv
    vault.pending_password_tag = cur_tag
    vault.last_rotation_status = "PENDING"
    with (
        patch("src.workers.vault_rotation_worker._probe_password_on_router", AsyncMock(side_effect=[False, True])),
        patch("src.workers.vault_rotation_worker.write_audit_log", make_asserting_audit_mock()) as mock_rev_audit,
        patch("src.workers.vault_rotation_worker._clear_pending_rotation_candidate", AsyncMock()),
    ):
        outcome_rev = await vault_worker_mod._reconcile_single_pending_vault(rec_sess, vault, router)
    assert outcome_rev == "REVERTED"
    mock_rev_audit.assert_awaited_once()
    assert vault.pending_password_ciphertext is None
    assert vault.last_rotation_status == "FAILED"

    # 3. Reconciliación -> DEFERRED cuando router está inalcanzable
    vault.pending_password_ciphertext = cur_ct
    vault.pending_password_iv = cur_iv
    vault.pending_password_tag = cur_tag
    with patch("src.workers.vault_rotation_worker._probe_password_on_router", AsyncMock(return_value=False)):
        outcome_def = await vault_worker_mod._reconcile_single_pending_vault(rec_sess, vault, router)
    assert outcome_def == "DEFERRED"
    assert vault.pending_password_ciphertext == cur_ct


@pytest.mark.asyncio
async def test_req_007_idempotency_session_validation_exclusions_and_210s_ttl() -> None:
    """REQ-007: rechazo 401 ante Kill-Switch/typ!=access, rutas excluidas, TTL >= 210s y purga en kill_all."""
    fake_redis = FakeAsyncRedis()
    tid = str(uuid.uuid4())
    uid = str(uuid.uuid4())
    sid = "sess-req007"
    ik = str(uuid.uuid4())

    assert idemp_mod._IDEMPOTENCY_IN_PROGRESS_TTL_SECONDS >= 210
    assert idemp_mod._should_bypass_idempotency("POST", f"/api/v1/users/{uid}/change-password") is True
    assert idemp_mod._should_bypass_idempotency("POST", f"/api/v1/users/{uid}/reset-password") is True
    assert idemp_mod._should_bypass_idempotency("POST", f"/api/v1/inventory/routers/{uid}/vault/rotate") is True
    assert idemp_mod._should_bypass_idempotency("POST", f"/api/v1/inventory/routers/{uid}/vault/rotate-now") is True

    mw = idemp_mod.IdempotencyMiddleware(app=None)  # type: ignore[arg-type]

    # 1. Refresh token (typ != "access") rechazado con 401
    refresh_tok = jwt.encode(
        {"tid": tid, "sub": uid, "sid": sid, "rol": "TENANT_ADMIN", "typ": "refresh"},
        settings.ROSGRID_JWT_SECRET_KEY,
        algorithm="HS256",
    )
    with patch("src.redis_layer.idempotency.get_redis_client", return_value=fake_redis):
        resp_ref = await mw.dispatch(
            _make_req(
                headers=[(b"idempotency-key", ik.encode()), (b"authorization", f"Bearer {refresh_tok}".encode())]
            ),
            AsyncMock(),
        )
        assert resp_ref.status_code == 401

        # 2. Sesión válida -> cachea respuesta -> Kill-Switch -> replay bloqueado con 401
        await fake_redis.hset(
            f"rg:{tid}:sess:{sid}", mapping={"session_id": sid, "user_id": uid, "role": "TENANT_ADMIN"}
        )
        await fake_redis.sadd(f"rg:{tid}:user_sessions:{uid}", sid)
        access_tok = jwt.encode(
            {"tid": tid, "sub": uid, "sid": sid, "rol": "TENANT_ADMIN", "typ": "access"},
            settings.ROSGRID_JWT_SECRET_KEY,
            algorithm="HS256",
        )
        hdrs = [(b"idempotency-key", ik.encode()), (b"authorization", f"Bearer {access_tok}".encode())]
        resp_ok = await mw.dispatch(
            _make_req(headers=hdrs),
            AsyncMock(return_value=Response(content=b'{"ok":true}', status_code=201)),
        )
        assert resp_ok.status_code == 201
        assert await fake_redis.hgetall(f"rg:{tid}:idemp:{uid}:{ik}") != {}

        # Ejecutar kill_all_user_sessions -> purga sesiones e idempotencia
        with patch("src.redis_layer.sessions.get_redis_client", return_value=fake_redis):
            await sessions_mod.kill_all_user_sessions(tid, uid)
        assert await fake_redis.hgetall(f"rg:{tid}:idemp:{uid}:{ik}") == {}

        # Re-sembrar clave de caché artificialmente y comprobar que sesión revocada aún retorna 401
        await fake_redis.hset(
            f"rg:{tid}:idemp:{uid}:{ik}",
            mapping={"status": "COMPLETED", "status_code": "201", "request_hash": "any", "response_body": "{}"},
        )
        resp_revoked = await mw.dispatch(_make_req(headers=hdrs), AsyncMock())
        assert resp_revoked.status_code == 401


@pytest.mark.asyncio
async def test_req_008_db_session_no_unverified_jwt_and_auth_before_db() -> None:
    """REQ-008: db/session.py nunca decodifica JWT ni eleva is_superadmin_global en 401."""
    sa_tok = jwt.encode(
        {"tid": str(uuid.uuid4()), "sub": str(uuid.uuid4()), "sid": "revoked", "rol": "SUPERADMIN_GLOBAL"},
        settings.ROSGRID_JWT_SECRET_KEY,
        algorithm="HS256",
    )
    req = _make_req(method="GET", headers=[(b"authorization", f"Bearer {sa_tok}".encode())])
    # _resolve_request_rls_state NO decodifica JWT crudos y descarta UUIDs malformados
    tid_res, is_sa_res = db_session_mod._resolve_request_rls_state(req)
    assert tid_res is None and is_sa_res is False
    assert getattr(req.state, "is_superadmin_global", False) is False

    req_bad_tid = _make_req(method="GET")
    req_bad_tid.state.tenant_id = "not-a-uuid"
    req_bad_tid.state.is_superadmin_global = True
    assert db_session_mod._resolve_request_rls_state(req_bad_tid) == (None, False)

    # get_tenant_db_session invoca validador de auth ANTES de abrir async_session_maker
    fake_maker = MagicMock()
    failing_auth = AsyncMock(side_effect=HTTPException(status_code=401, detail="Sesión revocada"))
    with (
        patch.object(db_session_mod, "_TENANT_AUTH_VALIDATOR", failing_auth),
        patch.object(db_session_mod, "async_session_maker", fake_maker),
    ):
        gen = db_session_mod.get_tenant_db_session(req)
        with pytest.raises(HTTPException) as exc_401:
            await anext(gen)
        assert exc_401.value.status_code == 401
        fake_maker.assert_not_called()
        assert getattr(req.state, "is_superadmin_global", False) is False

    # Override de FastAPI dependency_overrides soportado limpiamente en _ensure_verified_rls_state
    tid_ok = uuid.uuid4()
    validator_sentinel = AsyncMock()
    fake_app = SimpleNamespace(
        dependency_overrides={validator_sentinel: lambda: {"tid": str(tid_ok), "rol": "SUPERADMIN_GLOBAL"}}
    )
    req_ovr = _make_req(method="GET", app_obj=fake_app)
    with patch.object(db_session_mod, "_TENANT_AUTH_VALIDATOR", validator_sentinel):
        out_tid, out_sa = await db_session_mod._ensure_verified_rls_state(req_ovr)
    assert out_tid == tid_ok and out_sa is True
    assert req_ovr.state.rls_auth_verified is True


@pytest.mark.asyncio
async def test_req_010_syslog_truncation_and_runner_supervision() -> None:
    """REQ-010: truncado Syslog <= 2048 bytes, salidas limpias inesperadas y aislamiento de OPTIONAL_WORKERS."""
    huge_payload = "<134>system,info " + ("A" * 5000)
    ev = syslog_mod.parse_syslog_message(huge_payload)
    assert len(ev.raw.encode("utf-8")) <= syslog_mod.SYSLOG_MAX_DATAGRAM_BYTES

    # _supervise_mandatory_worker cuenta salidas limpias inesperadas y dispara stop_event
    stop_ev = asyncio.Event()
    calls = 0

    async def _clean_exit_worker() -> None:
        nonlocal calls
        calls += 1

    with patch("src.workers.runner._wait_backoff_or_stop", AsyncMock(return_value=False)):
        await runner_mod._supervise_mandatory_worker("CleanExitMandatory", _clean_exit_worker, stop_ev)
    assert stop_ev.is_set()
    assert calls == runner_mod._MAX_MANDATORY_WORKER_RESTARTS
    snap = runner_mod.get_worker_health_snapshot()
    assert snap["CleanExitMandatory"]["unexpected_exits"] == runner_mod._MAX_MANDATORY_WORKER_RESTARTS

    # Limpiar estado global de salud de prueba y validar racha de errores
    runner_mod._WORKER_HEALTH_STATE.pop("CleanExitMandatory", None)
    for _ in range(runner_mod._MAX_MANDATORY_WORKER_RESTARTS):
        runner_mod.record_worker_cycle_health("HealthMonitorWorker", ok=False, error="db_down")
    assert runner_mod._has_failed_sibling([]) is True
    runner_mod.record_worker_cycle_health("HealthMonitorWorker", ok=True)
    assert runner_mod._has_failed_sibling([]) is False
    runner_mod._WORKER_HEALTH_STATE.pop("HealthMonitorWorker", None)
