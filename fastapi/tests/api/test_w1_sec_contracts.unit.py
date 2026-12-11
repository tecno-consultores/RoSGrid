# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias de contratos P0 para w1-backend-sec (RoSGrid v1.3.0)."""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import jwt
import pyotp
import pytest
from fastapi import HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from httpx import AsyncClient
from pydantic import ValidationError

from src.api import deps
from src.api.v1 import auth as auth_api
from src.api.v1 import ipam as ipam_api
from src.api.v1 import sessions as sessions_api
from src.api.v1 import users as users_api
from src.core.audit import extract_client_ip, extract_forwarded_proto
from src.core.config import settings
from src.core.crypto import decrypt_aes_gcm, encrypt_aes_gcm, hash_password
from src.core.csrf import _is_same_origin_request
from src.db.session import get_db_session
from src.main import app
from src.models.core import SystemRoleEnum, Tenant, TenantStatusEnum, User
from src.models.inventory import Router
from src.models.ipam import (
    CustomerService,
    IPAddressStatusEnum,
    IPAMAddress,
    IPAMPrefix,
    IPFamilyEnum,
    OpticalBox,
)
from src.redis_layer import idempotency as idemp_mod
from src.redis_layer import sessions as sess_mod
from src.schemas.auth import RegisterUserRequest, SwitchTenantRequest, UserProfileResponse, Verify2FARequest
from src.schemas.ipam import CustomerServiceCreate, IPAMAddressCreate, IPAMPrefixCreate
from src.schemas.tenants import TENANT_FEATURE_DEFAULTS, CreateTenantRequest, UpdateTenantRequest
from src.schemas.users import (
    AssignUserTenantRequest,
    ChangePasswordRequest,
    GenerateMcpTokenRequest,
    UpdateUserFeatureFlagsRequest,
)
from src.services.mcp_tools import security as mcp_sec
from tests.conftest import FakeAsyncRedis, make_asserting_audit_mock


@pytest.mark.asyncio
async def test_idempotency_exclusions_no_body_replay_no_store_and_fail_closed_lock() -> None:
    assert idemp_mod._should_bypass_idempotency("POST", "/api/v1/inventory/routers/r1/vault/reveal") is True
    assert idemp_mod._should_bypass_idempotency("POST", "/api/v1/users/u1/mcp-token") is True
    assert idemp_mod._should_bypass_idempotency("POST", "/api/v1/auth/2fa/verify") is True
    assert idemp_mod._should_bypass_idempotency("POST", "/api/v1/users/u1/reset-2fa") is True
    assert idemp_mod._should_bypass_idempotency("POST", "/api/v1/ipam/prefixes") is False

    fake_redis = FakeAsyncRedis()
    key = "rg:t1:idemp:u1:k1"
    req_hash = "hash-abc"
    await fake_redis.hset(
        key,
        mapping={"status": "COMPLETED", "status_code": "204", "response_body": "", "request_hash": req_hash},
    )
    replay_204, is_new = await idemp_mod.check_idempotency_state(fake_redis, key, req_hash)
    assert is_new is False
    assert replay_204 is not None
    assert type(replay_204) is Response
    assert replay_204.status_code == 204
    assert replay_204.headers["X-Idempotent-Replay"] == "true"

    # Cache-Control: no-store must not cache response body and must release lock atomically
    await fake_redis.set(f"{key}:lock", req_hash, ex=60)
    resp_no_store = Response(content=b'{"secret":"123"}', status_code=200, headers={"Cache-Control": "no-store"})
    await idemp_mod._cache_completed_idempotency(fake_redis, key, resp_no_store, req_hash=req_hash)
    assert await fake_redis.get(f"{key}:lock") is None

    # Lock owned by another request must NOT be deleted when req_hash differs
    await fake_redis.set(f"{key}:lock", "other-owner-hash", ex=60)
    await idemp_mod._release_atomic_lock(fake_redis, f"{key}:lock", req_hash)
    assert await fake_redis.get(f"{key}:lock") == "other-owner-hash"

    # Fail-closed 503 on KeyDB exception during lock acquisition
    broken_redis = AsyncMock()
    broken_redis.set = AsyncMock(side_effect=RuntimeError("KeyDB down"))
    lock_resp = await idemp_mod._acquire_atomic_lock(broken_redis, key, req_hash)
    assert lock_resp is not None and lock_resp.status_code == 503

    # Lock conflict returns 409; non-eval release fallback deletes matching owner lock
    busy_redis = AsyncMock()
    busy_redis.set = AsyncMock(return_value=False)
    busy_resp = await idemp_mod._acquire_atomic_lock(busy_redis, key, req_hash)
    assert busy_resp is not None and busy_resp.status_code == 409

    no_eval_redis = AsyncMock(spec=["get", "delete"])
    no_eval_redis.get = AsyncMock(return_value=req_hash.encode("utf-8"))
    no_eval_redis.delete = AsyncMock()
    await idemp_mod._release_atomic_lock(no_eval_redis, f"{key}:lock", req_hash)
    no_eval_redis.delete.assert_awaited_once_with(f"{key}:lock")


def test_audit_ip_precedence_forwarded_proto_and_mcp_no_testclient_backdoor() -> None:
    req = MagicMock()
    req.client.host = "127.0.0.1"
    req.url.scheme = "http"
    req.headers = {
        "X-Forwarded-For": "198.51.100.77, 127.0.0.1",
        "X-Real-IP": "203.0.113.10",
        "X-Forwarded-Proto": "https",
    }
    assert extract_client_ip(req) == "198.51.100.77"
    assert extract_forwarded_proto(req) == "https"
    assert mcp_sec.is_trusted_proxy_peer("testclient") is False
    assert mcp_sec.extract_client_ip(req) == "198.51.100.77"

    req_untrusted = MagicMock()
    req_untrusted.client.host = "8.8.8.8"
    req_untrusted.url.scheme = "http"
    req_untrusted.headers = {"X-Forwarded-Proto": "https", "X-Forwarded-For": "127.0.0.1"}
    assert extract_forwarded_proto(req_untrusted) == "http"
    assert extract_client_ip(req_untrusted) == "8.8.8.8"


def test_csrf_same_site_and_cross_site_validate_allowed_origins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ROSGRID_CORS_ORIGINS", "https://noc.rosgrid.local")

    req_allowed = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/ipam/vrfs",
            "headers": [
                (b"sec-fetch-site", b"cross-site"),
                (b"origin", b"https://noc.rosgrid.local"),
                (b"host", b"api.rosgrid.local"),
            ],
        }
    )
    assert _is_same_origin_request(req_allowed) is True

    req_evil = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/ipam/vrfs",
            "headers": [
                (b"sec-fetch-site", b"cross-site"),
                (b"origin", b"https://evil.attacker.example"),
                (b"host", b"api.rosgrid.local"),
            ],
        }
    )
    assert _is_same_origin_request(req_evil) is False

    req_no_origin = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/ipam/vrfs",
            "headers": [(b"sec-fetch-site", b"same-site"), (b"host", b"api.rosgrid.local")],
        }
    )
    assert _is_same_origin_request(req_no_origin) is False


@pytest.mark.asyncio
async def test_deps_typ_access_passive_poll_and_fail_closed_features(
    fake_redis: FakeAsyncRedis,
) -> None:
    tid = str(uuid.uuid4())
    uid = str(uuid.uuid4())
    sid = "sess-passive-1"
    old_ts = "2026-11-28T10:00:00Z"
    await fake_redis.hset(
        f"rg:{tid}:sess:{sid}",
        mapping={
            "session_id": sid,
            "user_id": uid,
            "role": SystemRoleEnum.TENANT_ADMIN.value,
            "last_activity_at": old_ts,
            "idle_timeout_seconds": "600",
        },
    )

    # 1. Token without typ == "access" rejected with 401
    bad_jwt = jwt.encode(
        {"sub": uid, "tid": tid, "sid": sid, "rol": "TENANT_ADMIN", "typ": "refresh"},
        settings.ROSGRID_JWT_SECRET_KEY,
        algorithm="HS256",
    )
    req_bad = MagicMock()
    req_bad.cookies = {}
    req_bad.headers = {"Authorization": f"Bearer {bad_jwt}"}
    req_bad.method = "GET"
    req_bad.url.path = "/api/v1/auth/me"
    with pytest.raises(HTTPException) as exc_typ:
        await deps.get_current_user_claims(req_bad)
    assert exc_typ.value.status_code == 401

    # 1b. Token MCP (typ == "mcp" or scope == "mcp_only" without typ) -> 403 outside /api/v1/mcp, allowed on /api/v1/mcp
    mcp_sid = "sess-mcp-typ"
    await fake_redis.hset(
        f"rg:{tid}:sess:{mcp_sid}",
        mapping={
            "session_id": mcp_sid,
            "user_id": uid,
            "role": SystemRoleEnum.SERVICE_ACCOUNT.value,
            "last_activity_at": old_ts,
            "idle_timeout_seconds": "0",
        },
    )
    mcp_jwt = jwt.encode(
        {
            "sub": uid,
            "tid": tid,
            "sid": mcp_sid,
            "rol": SystemRoleEnum.SERVICE_ACCOUNT.value,
            "scope": "mcp_only",
            "typ": "mcp",
        },
        settings.ROSGRID_JWT_SECRET_KEY,
        algorithm="HS256",
    )
    req_mcp_out = MagicMock()
    req_mcp_out.cookies = {}
    req_mcp_out.headers = {"Authorization": f"Bearer {mcp_jwt}"}
    req_mcp_out.method = "GET"
    req_mcp_out.url.path = "/api/v1/auth/me"
    with pytest.raises(HTTPException) as exc_mcp_403:
        await deps.get_current_user_claims(req_mcp_out)
    assert exc_mcp_403.value.status_code == 403

    req_mcp_in = MagicMock()
    req_mcp_in.cookies = {}
    req_mcp_in.headers = {"Authorization": f"Bearer {mcp_jwt}"}
    req_mcp_in.method = "POST"
    req_mcp_in.url.path = "/api/v1/mcp"
    mcp_claims = await deps.get_current_user_claims(req_mcp_in)
    assert mcp_claims["typ"] == "mcp"

    # 2. Passive poll header must NOT touch last_activity_at
    good_jwt = jwt.encode(
        {"sub": uid, "tid": tid, "sid": sid, "rol": "TENANT_ADMIN", "typ": "access"},
        settings.ROSGRID_JWT_SECRET_KEY,
        algorithm="HS256",
    )
    req_passive = MagicMock()
    req_passive.cookies = {}
    req_passive.headers = {"Authorization": f"Bearer {good_jwt}", "X-RoSGrid-Passive-Poll": "1"}
    req_passive.method = "GET"
    req_passive.url.path = "/api/v1/dashboard"
    with (
        patch("src.redis_layer.sessions.time.time", return_value=1795860100.0),
        patch("src.api.deps.cancel_session_closing", AsyncMock()) as mock_cancel,
    ):
        await deps.get_current_user_claims(req_passive)
        mock_cancel.assert_not_awaited()
    assert (await fake_redis.hgetall(f"rg:{tid}:sess:{sid}"))["last_activity_at"] == old_ts

    # 3. NOC_MONITOR heartbeat DOES touch activity even if X-RoSGrid-Passive-Poll is sent
    noc_sid = "sess-noc-hb"
    await fake_redis.hset(
        f"rg:{tid}:sess:{noc_sid}",
        mapping={
            "session_id": noc_sid,
            "user_id": uid,
            "role": SystemRoleEnum.NOC_MONITOR.value,
            "last_activity_at": old_ts,
            "idle_timeout_seconds": "900",
        },
    )
    noc_jwt = jwt.encode(
        {"sub": uid, "tid": tid, "sid": noc_sid, "rol": "NOC_MONITOR", "typ": "access"},
        settings.ROSGRID_JWT_SECRET_KEY,
        algorithm="HS256",
    )
    req_hb = MagicMock()
    req_hb.cookies = {}
    req_hb.headers = {"Authorization": f"Bearer {noc_jwt}", "X-RoSGrid-Passive-Poll": "1"}
    req_hb.method = "POST"
    req_hb.url.path = "/api/v1/sessions/heartbeat"
    with patch("src.redis_layer.sessions.time.time", return_value=1795860100.0):
        await deps.get_current_user_claims(req_hb)
    assert (await fake_redis.hgetall(f"rg:{tid}:sess:{noc_sid}"))["last_activity_at"] != old_ts

    # 4. resolve_tenant_feature fails closed on DB exception for critical security flags
    with patch("src.api.deps._read_db_feature", AsyncMock(side_effect=RuntimeError("pg down"))):
        assert await deps.resolve_tenant_feature(uuid.UUID(tid), "ai_mcp_integration_enabled") is False
        assert await deps.resolve_tenant_feature(uuid.UUID(tid), "enforce_maker_checker") is True


@pytest.mark.asyncio
async def test_sessions_lru_locks_and_purge_cleans_sess_idx(fake_redis: FakeAsyncRedis) -> None:
    sess_mod._LOCAL_RT_LOCKS.clear()
    first_lock = sess_mod._get_rt_family_lock("rt:0")
    await first_lock.acquire()
    try:
        for i in range(1, sess_mod._MAX_LOCAL_RT_LOCKS + 10):
            sess_mod._get_rt_family_lock(f"rt:{i}")
        assert len(sess_mod._LOCAL_RT_LOCKS) <= sess_mod._MAX_LOCAL_RT_LOCKS
        assert "rt:0" in sess_mod._LOCAL_RT_LOCKS
    finally:
        first_lock.release()
        sess_mod._LOCAL_RT_LOCKS.clear()

    tid = str(uuid.uuid4())
    uid = str(uuid.uuid4())
    dead_sid = "sess-dead-idx"
    await fake_redis.zadd(f"rg:{tid}:active_sessions", {dead_sid: 1.0})
    await fake_redis.sadd(f"rg:{tid}:user_sessions:{uid}", dead_sid)
    await fake_redis.set(f"rg:sess_idx:{dead_sid}", tid)

    removed = await sess_mod.purge_expired_active_sessions(tid, uid)
    assert removed >= 1
    assert await fake_redis.get(f"rg:sess_idx:{dead_sid}") is None


@pytest.mark.asyncio
async def test_auth_contracts_features_hmac_recovery_rate_limit_and_safemode(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
) -> None:
    # 1. Tenant safemode bounds ge=15, le=300
    with pytest.raises(ValidationError):
        CreateTenantRequest(
            slug="acme-bounds",
            name="Acme Bounds",
            default_safemode_seconds=14,
            admin_username="admin1",
            admin_email="a@acme.test",
            admin_password="StigValidPassword#2026!",  # qa-secret-fixture-ok
        )
    with pytest.raises(ValidationError):
        UpdateTenantRequest(default_safemode_seconds=10)
    assert UpdateTenantRequest(default_safemode_seconds=15).default_safemode_seconds == 15

    # 2. All 27 keys of TENANT_FEATURE_DEFAULTS aligned in _extract_tenant_features
    t = Tenant(id=uuid.uuid4(), slug="feat-co", name="Feat Co", status=TenantStatusEnum.ACTIVE)
    extracted = auth_api._extract_tenant_features(t)
    assert set(extracted.keys()) == set(TENANT_FEATURE_DEFAULTS.keys())
    assert len(extracted) == 27
    assert extracted["cpu_warning_threshold_pct"] == 75
    assert extracted["cpu_critical_threshold_pct"] == 90
    assert extracted["cpu_sustained_cycles"] == 4

    # 3. HMAC-SHA256 recovery codes verification + legacy compatibility
    uid = uuid.uuid4()
    code_plain = "ABCDEF0123456789"
    hmac_hash = auth_api._hash_recovery_code(uid, code_plain)
    assert hmac_hash.startswith("hmac-v1:")
    u = User(
        id=uid,
        tenant_id=t.id,
        username="recov_u",
        email="recov@acme.test",
        full_name="Recovery User",
        password_hash=hash_password("ValidStigPwd2026!"),
        role=SystemRoleEnum.TENANT_ADMIN,
        is_active=True,
        is_locked=False,
        totp_enabled=True,
        has_all_routers_access=True,
        totp_recovery_codes_hashes=[hmac_hash],
    )
    mock_db = AsyncMock()
    await auth_api._execute_2fa_verification(mock_db, u, code_plain.lower(), f"{t.id}:{uid}".encode())
    assert u.totp_recovery_codes_hashes == []
    mock_db.commit.assert_awaited_once()

    # 4. ENROLL_2FA_REQUIRED exposes totp_secret, qr_uri, expires_in_seconds=180
    u_enroll = User(
        id=uuid.uuid4(),
        tenant_id=t.id,
        username="enroll_u",
        email="enroll@acme.test",
        full_name="Enroll User",
        role=SystemRoleEnum.TENANT_ADMIN,
        totp_enabled=False,
    )
    step1_resp = await auth_api._dispatch_preauth_challenge(fake_redis, t, u_enroll)
    assert step1_resp.next_step == "ENROLL_2FA_REQUIRED"
    assert step1_resp.totp_secret and len(step1_resp.totp_secret) >= 16
    assert step1_resp.qr_uri and step1_resp.qr_uri.startswith("otpauth://totp/")
    assert step1_resp.expires_in_seconds == 180

    # 5. UserProfileResponse has new fields
    prof = UserProfileResponse(
        id=uid,
        username="u",
        email="u@x.io",
        full_name="U",
        role=SystemRoleEnum.TENANT_ADMIN,
        tenant_id=t.id,
        tenant_slug="feat-co",
        tenant_name="Feat Co",
        has_all_routers_access=False,
        totp_enabled=True,
        feature_flags_override={"WEBFIG_L2_UNIVERSAL": "ALLOW"},
        assigned_router_ids=[uuid.uuid4()],
        features=extracted,
    )
    assert prof.totp_enabled is True
    assert len(prof.assigned_router_ids) == 1

    # 6. Refresh fails closed (503) if DB fails
    sid, _fam, initial_rt = await sess_mod.create_session(
        str(t.id), str(uid), "recov_u", "Recovery User", "TENANT_ADMIN", "127.0.0.1", "Test"
    )
    from src.core.csrf import generate_csrf_token

    csrf_tok = generate_csrf_token(sid, str(t.id))
    broken_db = AsyncMock()
    broken_db.execute = AsyncMock(side_effect=RuntimeError("PG connection lost"))
    app.dependency_overrides[get_db_session] = lambda: broken_db
    try:
        at_tok = auth_api.create_jwt_access_token(
            str(uid), str(t.id), "feat-co", sid, "TENANT_ADMIN", True, preferred_username="recov_u"
        )
        async_client.cookies.update({"rg_rt": initial_rt, "rg_at": at_tok})
        res_503 = await async_client.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": csrf_tok})
        assert res_503.status_code == 503
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        async_client.cookies.clear()

    # 7. Rate limit returns 429 on login bursts
    await fake_redis.set("rg:rl:login:127.0.0.1", "15")
    res_429 = await async_client.post(
        "/api/v1/auth/login",
        json={"tenant_slug": "feat-co", "email": "x@y.com", "password": "pw"},
    )
    assert res_429.status_code == 429


@pytest.mark.asyncio
async def test_login_ip_rate_limit_defaults_and_configurable_override(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert settings.ROSGRID_LOGIN_IP_RATE_LIMIT == 15
    assert settings.ROSGRID_LOGIN_IP_RATE_WINDOW_SECONDS == 60

    mock_db = AsyncMock()
    mock_db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=None)))
    app.dependency_overrides[get_db_session] = lambda: mock_db

    monkeypatch.setattr(settings, "ROSGRID_LOGIN_IP_RATE_LIMIT", 600)
    monkeypatch.setattr(settings, "ROSGRID_LOGIN_IP_RATE_WINDOW_SECONDS", 120)
    try:
        res_first = await async_client.post(
            "/api/v1/auth/login",
            json={"tenant_slug": "feat-co", "email": "x@y.com", "password": "pw"},
        )
        assert res_first.status_code == 401
        ttl_window = await fake_redis.ttl("rg:rl:login:127.0.0.1")
        assert 61 <= ttl_window <= 120

        await fake_redis.set("rg:rl:login:127.0.0.1", "15")
        res_under_override = await async_client.post(
            "/api/v1/auth/login",
            json={"tenant_slug": "feat-co", "email": "x@y.com", "password": "pw"},
        )
        assert res_under_override.status_code == 401

        await fake_redis.set("rg:rl:login:127.0.0.1", "600")
        res_over_override = await async_client.post(
            "/api/v1/auth/login",
            json={"tenant_slug": "feat-co", "email": "x@y.com", "password": "pw"},
        )
        assert res_over_override.status_code == 429
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_sessions_reason_superadmin_guard_and_idle_filter(
    fake_redis: FakeAsyncRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tid = uuid.uuid4()
    sa_uid = uuid.uuid4()
    admin_uid = uuid.uuid4()
    sa_sid = "sess-sa-protected"
    stale_sid = "sess-stale-idle"

    await fake_redis.hset(
        f"rg:{tid}:sess:{sa_sid}",
        mapping={
            "session_id": sa_sid,
            "user_id": str(sa_uid),
            "username": "root_sa",
            "full_name": "Root SA",
            "role": SystemRoleEnum.SUPERADMIN_GLOBAL.value,
            "last_activity_at": "2026-11-28T21:00:00Z",
            "idle_timeout_seconds": "600",
        },
    )
    await fake_redis.sadd(f"rg:{tid}:user_sessions:{sa_uid}", sa_sid)
    await fake_redis.zadd(f"rg:{tid}:active_sessions", {sa_sid: 9999999999.0})

    await fake_redis.hset(
        f"rg:{tid}:sess:{stale_sid}",
        mapping={
            "session_id": stale_sid,
            "user_id": str(admin_uid),
            "username": "stale_op",
            "full_name": "Stale Op",
            "role": SystemRoleEnum.SUPPORT_L1.value,
            "last_activity_at": "2020-01-01T00:00:00Z",
            "idle_timeout_seconds": "600",
        },
    )
    await fake_redis.zadd(f"rg:{tid}:active_sessions", {stale_sid: 9999999999.0})

    # TENANT_ADMIN cannot revoke all sessions of SUPERADMIN_GLOBAL (KeyDB & DB protection)
    ta_claims = {"tid": str(tid), "sub": str(admin_uid), "rol": SystemRoleEnum.TENANT_ADMIN.value}
    with pytest.raises(HTTPException) as exc_403:
        await sessions_api.terminate_all_user_sessions(
            user_id=sa_uid,
            reason="unauthorized attempt",
            claims=ta_claims,
            db=None,  # type: ignore[arg-type]
        )
    assert exc_403.value.status_code == 403

    # SUPERADMIN_GLOBAL can revoke with explicit reason & audit log receives reason
    sa_claims = {
        "tid": str(tid),
        "sub": str(sa_uid),
        "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value,
        "preferred_username": "root_sa",
    }
    mock_audit = make_asserting_audit_mock()
    monkeypatch.setattr("src.api.v1.sessions.write_audit_log", mock_audit)
    mock_db = AsyncMock()
    mock_db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=None)))
    mock_db.add = MagicMock()
    res_kill_all = await sessions_api.terminate_all_user_sessions(
        user_id=sa_uid,
        reason="Rotación de credenciales de emergencia",
        claims=sa_claims,
        db=mock_db,
    )
    assert res_kill_all["revoked_count"] == 1
    mock_audit.assert_awaited_once()
    assert mock_audit.await_args is not None
    assert mock_audit.await_args.kwargs["after_state"]["reason"] == "Rotación de credenciales de emergencia"

    # GET /sessions/active filters idle-expired sessions
    listed = await sessions_api.list_active_sessions(claims=sa_claims)
    assert all(item.session_id != stale_sid for item in listed.items)


@pytest.mark.asyncio
async def test_users_step_up_header_reject_context_and_mcp_typ(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tid = uuid.uuid4()
    uid = uuid.uuid4()

    # 1. _verify_step_up_totp appends X-Auth-Error-Code: STEP_UP_2FA_INVALID on 401
    with patch(
        "src.api.v1.vault._verify_admin_totp",
        AsyncMock(side_effect=HTTPException(status_code=401, detail="Código TOTP inválido")),
    ):
        with pytest.raises(HTTPException) as exc_stepup:
            await users_api._verify_step_up_totp(AsyncMock(), tid, uid, "000000")
        assert exc_stepup.value.status_code == 401
        assert (exc_stepup.value.headers or {}).get("X-Auth-Error-Code") == "STEP_UP_2FA_INVALID"

    # 2. reject_user calls set_tenant_context after rollback before reloading user
    target_u = User(id=uid, tenant_id=tid, username="pending_u", email="p@t.io", role=SystemRoleEnum.NOC_MONITOR)
    reloaded_u = User(
        id=uid,
        tenant_id=tid,
        username="pending_u",
        email="p@t.io",
        role=SystemRoleEnum.NOC_MONITOR,
        is_active=False,
    )
    mock_db = AsyncMock()
    mock_db.execute = AsyncMock(
        side_effect=[
            MagicMock(scalar_one_or_none=MagicMock(return_value=target_u)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=reloaded_u)),
        ]
    )
    mock_db.delete = AsyncMock(side_effect=RuntimeError("FK constraint on audit"))
    ctx_calls: list[tuple[uuid.UUID, bool]] = []

    async def _rec_ctx(_db: object, t_arg: uuid.UUID, is_superadmin: bool = False) -> None:
        ctx_calls.append((t_arg, is_superadmin))

    with (
        monkeypatch.context() as mp,
        patch("src.api.v1.users.write_audit_log", make_asserting_audit_mock()) as mock_audit,
    ):
        mp.setattr(users_api, "set_tenant_context", _rec_ctx)
        mp.setattr(users_api, "kill_all_user_sessions", AsyncMock(return_value=0))
        mp.setattr(users_api, "flush_or_handle_integrity", AsyncMock())
        mp.setattr(users_api, "commit_or_handle_integrity", AsyncMock())

        await users_api.reject_user(
            user_id=uid,
            claims={"tid": str(tid), "sub": str(uuid.uuid4()), "rol": "TENANT_ADMIN", "preferred_username": "admin"},
            db=mock_db,
        )
    assert len(ctx_calls) == 2
    mock_db.rollback.assert_awaited_once()
    mock_audit.assert_awaited_once()


@pytest.mark.asyncio
async def test_ipam_prefix_overlap_addr_membership_customer_service_and_dhcp_sync(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tid = uuid.uuid4()
    vrf_id = uuid.uuid4()
    pfx_id = uuid.uuid4()
    router_id = uuid.uuid4()
    nap_id = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uuid.uuid4()), "rol": "TENANT_ADMIN", "preferred_username": "ipam_op"}

    # 1. create_prefix detects CIDR overlap (10.10.0.0/25 overlaps existing 10.10.0.0/24)
    existing_pfx = IPAMPrefix(
        id=pfx_id,
        tenant_id=tid,
        vrf_id=vrf_id,
        prefix="10.10.0.0/24",
        ip_family=IPFamilyEnum.IPv4,
    )
    db_ov = AsyncMock()
    db_ov.execute = AsyncMock(
        return_value=MagicMock(scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=[existing_pfx]))))
    )
    with monkeypatch.context() as mp:
        mp.setattr(ipam_api, "ensure_tenant_fk_exists", AsyncMock())
        with pytest.raises(HTTPException) as exc_ov:
            await ipam_api.create_prefix(
                IPAMPrefixCreate(vrf_id=vrf_id, prefix="10.10.0.0/25", ip_family=IPFamilyEnum.IPv4),
                db=db_ov,
                claims=claims,
            )
    assert exc_ov.value.status_code == 409

    # 2. create_address rejects IP outside prefix CIDR with 422
    db_mem = AsyncMock()
    db_mem.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=existing_pfx)))
    with pytest.raises(HTTPException) as exc_422:
        await ipam_api.create_address(
            IPAMAddressCreate(prefix_id=pfx_id, address="192.168.1.5", ip_family=IPFamilyEnum.IPv4),
            db=db_mem,
            claims=claims,
        )
    assert exc_422.value.status_code == 422

    # 3. _collect_allocated_ips ignores expired SOFT_LOCKED addresses
    now = datetime.now(UTC)
    expired_soft = IPAMAddress(
        prefix_id=pfx_id,
        address="10.10.0.1/32",
        status=IPAddressStatusEnum.SOFT_LOCKED,
        soft_lock_until=now - timedelta(minutes=1),
    )
    active_soft = IPAMAddress(
        prefix_id=pfx_id,
        address="10.10.0.2/32",
        status=IPAddressStatusEnum.SOFT_LOCKED,
        soft_lock_until=now + timedelta(minutes=3),
    )
    allocated = ipam_api._collect_allocated_ips([expired_soft, active_soft], now)
    assert "10.10.0.1" not in allocated
    assert "10.10.0.2" in allocated

    # 4. create_customer_service persists optical_box_id and sets UNKNOWN reachability
    added_objs: list[object] = []
    db_cs = AsyncMock()
    db_cs.add = lambda o: added_objs.append(o)
    db_cs.execute = AsyncMock(
        side_effect=[
            MagicMock(
                scalar_one_or_none=MagicMock(return_value=Router(id=router_id, tenant_id=tid, display_name="R1"))
            ),
            MagicMock(scalar_one_or_none=MagicMock(return_value=None)),
            MagicMock(
                scalar_one_or_none=MagicMock(
                    return_value=OpticalBox(id=nap_id, tenant_id=tid, router_id=router_id, box_code="NAP-1")
                )
            ),
            MagicMock(scalar_one_or_none=MagicMock(return_value=None)),
        ]
    )
    with (
        monkeypatch.context() as mp,
        patch("src.api.v1.ipam.write_audit_log", make_asserting_audit_mock()) as cs_audit,
    ):
        mp.setattr(ipam_api, "commit_or_handle_integrity", AsyncMock())
        await ipam_api.create_customer_service(
            CustomerServiceCreate(
                router_id=router_id,
                endpoint_identifier="SUB-NAP-1",
                optical_box_id=nap_id,
                optical_box="NAP-1",
            ),
            db=db_cs,
            claims=claims,
        )
    created_cs = next(o for o in added_objs if isinstance(o, CustomerService))
    assert created_cs.optical_box_id == nap_id
    assert created_cs.last_reachability_status == "UNKNOWN"
    cs_audit.assert_awaited_once()

    # 5. _is_lease_dynamic & _count_pool_ranges_capacity & _get_router_client 503
    assert ipam_api._is_lease_dynamic({"dynamic": False}) is False
    assert ipam_api._is_lease_dynamic({"dynamic": "false"}) is False
    assert ipam_api._is_lease_dynamic({}) is False
    assert ipam_api._is_lease_dynamic({"dynamic": True}) is True
    assert ipam_api._count_pool_ranges_capacity("192.168.50.10-192.168.50.20") == 11

    with pytest.raises(HTTPException) as exc_novault:
        ipam_api._get_router_client(SimpleNamespace(display_name="R1", vault=None), tid)  # type: ignore[arg-type]
    assert exc_novault.value.status_code == 503

    # 6. POST /ipam/sync & POST /prefixes/{id}/reserve-next routes registered
    route_paths = {getattr(r, "path", "") for r in ipam_api.router.routes}
    assert any(p.endswith("/sync") for p in route_paths)
    assert any(p.endswith("/reserve-next") for p in route_paths)


def _make_idemp_request(
    *,
    method: str = "POST",
    path: str = "/api/v1/ipam/vrfs",
    headers: list[tuple[bytes, bytes]] | None = None,
    body: bytes = b'{"name":"vrf-a"}',
    query: bytes = b"",
) -> Request:
    sent = False

    async def _receive() -> dict[str, Any]:
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "query_string": query,
            "headers": headers or [],
        },
        receive=_receive,
    )


@pytest.mark.asyncio
async def test_idempotency_middleware_full_lifecycle_streaming_and_errors(
    fake_redis: FakeAsyncRedis,
) -> None:
    assert idemp_mod.is_valid_uuid("not-a-uuid") is False
    assert idemp_mod._acquire_atomic_lock is not None
    assert await idemp_mod._acquire_atomic_lock(object(), "k", "h") is None

    # _release_atomic_lock fallback when eval fails & when req_hash is empty
    eval_fail_redis = AsyncMock()
    eval_fail_redis.eval = AsyncMock(side_effect=RuntimeError("NOSCRIPT"))
    eval_fail_redis.get = AsyncMock(return_value="h1")
    eval_fail_redis.delete = AsyncMock()
    await idemp_mod._release_atomic_lock(eval_fail_redis, "k:lock", "h1")
    eval_fail_redis.delete.assert_awaited_once_with("k:lock")

    empty_hash_redis = AsyncMock(spec=["delete"])
    empty_hash_redis.delete = AsyncMock()
    await idemp_mod._release_atomic_lock(empty_hash_redis, "k:lock", "")
    empty_hash_redis.delete.assert_awaited_once_with("k:lock")

    # check_idempotency_state: new -> IN_PROGRESS (409) -> hash mismatch (422) -> corrupted JSON replay
    k_state = "rg:t1:idemp:u1:state1"
    resp_new, is_new = await idemp_mod.check_idempotency_state(fake_redis, k_state, "h1")
    assert resp_new is None and is_new is True
    resp_prog, _ = await idemp_mod.check_idempotency_state(fake_redis, k_state, "h1")
    assert resp_prog is not None and resp_prog.status_code == 409
    resp_diff, _ = await idemp_mod.check_idempotency_state(fake_redis, k_state, "h2")
    assert resp_diff is not None and resp_diff.status_code == 422

    await fake_redis.hset(
        k_state,
        mapping={"status": "COMPLETED", "status_code": "200", "response_body": "raw-non-json", "request_hash": "h1"},
    )
    resp_raw, _ = await idemp_mod.check_idempotency_state(fake_redis, k_state, "h1")
    assert resp_raw is not None and resp_raw.body == b'"raw-non-json"'

    # _capture_response_body with 204 and StreamingResponse + _cache_completed_idempotency 4xx/5xx/oversize
    assert await idemp_mod._capture_response_body(Response(status_code=204)) == ""
    stream_resp = StreamingResponse(iter([b'{"a":', b"1}"]), status_code=200)
    await idemp_mod._cache_completed_idempotency(fake_redis, "rg:t1:idemp:u1:s1", stream_resp, req_hash="hs")
    cached_s1 = await fake_redis.hgetall("rg:t1:idemp:u1:s1")
    assert cached_s1["response_body"] == '{"a":1}'
    replayed_chunks = [chunk async for chunk in stream_resp.body_iterator]
    assert b"".join(replayed_chunks) == b'{"a":1}'

    await idemp_mod._cache_completed_idempotency(
        fake_redis,
        "rg:t1:idemp:u1:big",
        Response(content=b"x" * 20, status_code=200),
        max_body_bytes=5,
        req_hash="hb",
    )
    assert await fake_redis.hgetall("rg:t1:idemp:u1:big") == {}

    await idemp_mod._cache_completed_idempotency(fake_redis, "rg:t1:idemp:u1:e5", Response(status_code=502))
    await idemp_mod._cache_completed_idempotency(fake_redis, "rg:t1:idemp:u1:e4", Response(status_code=400))

    # _extract_raw_token_idemp / _decode_actors_from_token / _read_bounded_request_body (REQ-007)
    tid = str(uuid.uuid4())
    uid = str(uuid.uuid4())
    sid = "sess-idemp-w1"
    await fake_redis.hset(
        f"rg:{tid}:sess:{sid}",
        mapping={"session_id": sid, "user_id": uid, "role": "SUPERADMIN_GLOBAL"},
    )
    sa_tok = jwt.encode(
        {"tid": tid, "sub": uid, "sid": sid, "rol": "SUPERADMIN_GLOBAL", "typ": "access"},
        settings.ROSGRID_JWT_SECRET_KEY,
        algorithm="HS256",
    )
    req_bearer = _make_idemp_request(headers=[(b"authorization", f"Bearer {sa_tok}".encode())])
    t_res, u_res = idemp_mod._resolve_idempotency_actors(req_bearer)
    assert (t_res, u_res) == (tid, uid)
    # REQ-008: IdempotencyMiddleware no eleva prematuramente request.state.is_superadmin_global
    assert getattr(req_bearer.state, "is_superadmin_global", False) is False

    assert idemp_mod._decode_actors_from_token("invalid.jwt.tok") == (None, None, False)
    req_cl_big = _make_idemp_request(headers=[(b"content-length", b"99999999")])
    assert await idemp_mod._read_bounded_request_body(req_cl_big, max_bytes=100) is None
    req_cl_bad = _make_idemp_request(headers=[(b"content-length", b"abc")], body=b"0123456789")
    assert await idemp_mod._read_bounded_request_body(req_cl_bad, max_bytes=5) is None

    # IdempotencyMiddleware.dispatch: GET bypass, missing key 400, 413 oversize, preauth, replay & exception cleanup
    mw = idemp_mod.IdempotencyMiddleware(app=None)  # type: ignore[arg-type]
    r_get = await mw.dispatch(_make_idemp_request(method="GET"), AsyncMock(return_value=Response(status_code=200)))
    assert r_get.status_code == 200

    r_400 = await mw.dispatch(_make_idemp_request(), AsyncMock())
    assert r_400.status_code == 400

    ik = str(uuid.uuid4())
    r_413 = await mw.dispatch(
        _make_idemp_request(headers=[(b"idempotency-key", ik.encode()), (b"content-length", b"9999999")]),
        AsyncMock(),
    )
    assert r_413.status_code == 413

    r_preauth = await mw.dispatch(
        _make_idemp_request(headers=[(b"idempotency-key", ik.encode())]),
        AsyncMock(return_value=Response(content=b'{"step":1}', status_code=200)),
    )
    assert r_preauth.status_code == 200

    auth_headers = [(b"idempotency-key", ik.encode()), (b"cookie", f"__Host-rg_at={sa_tok}".encode())]
    r_ok = await mw.dispatch(
        _make_idemp_request(headers=auth_headers),
        AsyncMock(return_value=Response(content=b'{"created":true}', status_code=201)),
    )
    assert r_ok.status_code == 201
    r_rep = await mw.dispatch(_make_idemp_request(headers=auth_headers), AsyncMock())
    assert r_rep.status_code == 201 and r_rep.headers["X-Idempotent-Replay"] == "true"

    ik_err = str(uuid.uuid4())
    err_headers = [(b"idempotency-key", ik_err.encode()), (b"authorization", f"Bearer {sa_tok}".encode())]
    with pytest.raises(RuntimeError, match="boom"):
        await mw.dispatch(_make_idemp_request(headers=err_headers), AsyncMock(side_effect=RuntimeError("boom")))
    assert await fake_redis.get(f"rg:{tid}:idemp:{uid}:{ik_err}:lock") is None


@pytest.mark.asyncio
async def test_users_reset2fa_change_password_approve_mcp_flags_and_reassign_tenant(
    fake_redis: FakeAsyncRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tid = uuid.uuid4()
    other_tid = uuid.uuid4()
    admin_id = uuid.uuid4()
    uid = uuid.uuid4()
    now_dt = datetime.now(UTC)

    # 1. _require_reset_2fa_permission & _revoke_superadmin_sessions_across_tenants & _verify_self_2fa_reset
    req_dummy = _make_idemp_request(path="/api/v1/users/reset-2fa")
    self_claims = {"sub": str(uid), "tid": str(tid), "rol": SystemRoleEnum.SUPPORT_L1.value}
    assert await users_api._require_reset_2fa_permission(uid, req_dummy, self_claims) == self_claims

    await fake_redis.sadd(f"rg:{other_tid}:user_sessions:{uid}", "s-sa-other")
    await fake_redis.hset(f"rg:{other_tid}:sess:s-sa-other", mapping={"user_id": str(uid)})
    db_sa_rev = AsyncMock()
    db_sa_rev.scalars = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[tid])))
    await users_api._revoke_superadmin_sessions_across_tenants(
        db_sa_rev, uid, primary_tenant_id=str(tid), killed_by=str(admin_id)
    )
    assert await fake_redis.hgetall(f"rg:{other_tid}:sess:s-sa-other") == {}

    u_self = User(
        id=uid,
        tenant_id=tid,
        username="op_self",
        email="self@acme.io",
        full_name="Op Self",
        password_hash=hash_password("ValidStigPwd#2026!"),
        role=SystemRoleEnum.SUPERADMIN_GLOBAL,
        is_active=True,
        is_locked=False,
        totp_enabled=True,
        has_all_routers_access=True,
        allowed_cidr_list=[],
        failed_login_attempts=0,
        created_at=now_dt,
        updated_at=now_dt,
    )
    with pytest.raises(HTTPException) as exc_400_self:
        await users_api._verify_self_2fa_reset(AsyncMock(), tid, uid, u_self, None)
    assert exc_400_self.value.status_code == 400

    req_wrong_2fa = users_api.Reset2FARequest(current_password="WrongPassword123!")  # qa-secret-fixture-ok
    with pytest.raises(HTTPException) as exc_401_self:
        await users_api._verify_self_2fa_reset(AsyncMock(), tid, uid, u_self, req_wrong_2fa)
    assert exc_401_self.value.status_code == 401
    assert (exc_401_self.value.headers or {}).get("X-Auth-Error-Code") == "STEP_UP_2FA_INVALID"

    # 2. reset_user_2fa guards: non-admin 403, TENANT_ADMIN -> SUPERADMIN 403, missing admin_totp_code 400
    with pytest.raises(HTTPException) as exc_r2fa_403:
        await users_api.reset_user_2fa(
            admin_id,
            None,
            req_dummy,
            claims={"sub": str(uid), "tid": str(tid), "rol": SystemRoleEnum.SUPPORT_L1.value},
            db=AsyncMock(),
        )
    assert exc_r2fa_403.value.status_code == 403

    caller_totp = User(id=admin_id, tenant_id=tid, username="adm", totp_enabled=True, role=SystemRoleEnum.TENANT_ADMIN)
    db_r2fa = AsyncMock()
    db_r2fa.get = AsyncMock(return_value=caller_totp)
    with pytest.raises(HTTPException) as exc_missing_totp:
        await users_api.reset_user_2fa(
            uid,
            users_api.Reset2FARequest(),
            req_dummy,
            claims={"sub": str(admin_id), "tid": str(tid), "rol": SystemRoleEnum.TENANT_ADMIN.value},
            db=db_r2fa,
        )
    assert exc_missing_totp.value.status_code == 400

    db_ta_sa = AsyncMock()
    db_ta_sa.get = AsyncMock(return_value=User(id=admin_id, totp_enabled=False))
    db_ta_sa.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=u_self)))
    with pytest.raises(HTTPException) as exc_ta_sa:
        await users_api.reset_user_2fa(
            uid,
            None,
            req_dummy,
            claims={"sub": str(admin_id), "tid": str(tid), "rol": SystemRoleEnum.TENANT_ADMIN.value},
            db=db_ta_sa,
        )
    assert exc_ta_sa.value.status_code == 403

    # 3. change_password guards & history enforcement + admin reset
    with pytest.raises(HTTPException) as exc_cp_403:
        await users_api.change_password(
            ChangePasswordRequest(user_id=admin_id, new_password="NewStigValidPwd#2026!"),  # qa-secret-fixture-ok
            req_dummy,
            claims={"sub": str(uid), "tid": str(tid), "rol": SystemRoleEnum.SUPPORT_L1.value},
            db=AsyncMock(),
        )
    assert exc_cp_403.value.status_code == 403

    db_cp_reuse = AsyncMock()
    db_cp_reuse.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=u_self)))
    with pytest.raises(HTTPException) as exc_cp_reuse:
        await users_api.change_password(
            ChangePasswordRequest(
                current_password="ValidStigPwd#2026!",  # qa-secret-fixture-ok
                new_password="ValidStigPwd#2026!",  # qa-secret-fixture-ok
            ),
            req_dummy,
            claims={"sub": str(uid), "tid": str(tid), "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value},
            db=db_cp_reuse,
        )
    assert exc_cp_reuse.value.status_code == 400

    u_target = User(
        id=uid,
        tenant_id=tid,
        username="svc_op",
        email="svc@acme.io",
        full_name="Svc Op",
        password_hash=hash_password("OldStigPwd#2026!"),
        password_history_hashes=[hash_password("OlderStigPwd#2026!")],
        role=SystemRoleEnum.SERVICE_ACCOUNT,
        is_active=True,
        is_locked=False,
        totp_enabled=False,
        has_all_routers_access=False,
        allowed_cidr_list=["10.0.0.0/24"],
        failed_login_attempts=0,
        created_at=now_dt,
        updated_at=now_dt,
    )
    db_cp_ok = AsyncMock()
    db_cp_ok.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=u_target)))
    with (
        monkeypatch.context() as mp,
        patch("src.api.v1.users.write_audit_log", make_asserting_audit_mock()) as cp_audit,
    ):
        mp.setattr(users_api, "_USER_MGMT_CHECKER", AsyncMock(return_value={}))
        res_cp = await users_api.change_password(
            ChangePasswordRequest(user_id=uid, new_password="BrandNewStigPwd#2026!"),  # qa-secret-fixture-ok
            req_dummy,
            claims={
                "sub": str(admin_id),
                "tid": str(tid),
                "rol": SystemRoleEnum.TENANT_ADMIN.value,
                "preferred_username": "ta_admin",
            },
            db=db_cp_ok,
        )
    assert res_cp["status"] == "password_changed"
    cp_audit.assert_awaited_once()

    # 4. toggle_registration & approve_user & generate_user_mcp_token
    db_reg = AsyncMock()
    db_reg.add = MagicMock()
    with patch("src.api.v1.users.write_audit_log", make_asserting_audit_mock()) as reg_audit:
        res_tog_ta = await users_api.toggle_registration(
            users_api.ToggleRegistrationRequest(enabled=False),
            req_dummy,
            claims={
                "sub": str(admin_id),
                "tid": str(tid),
                "rol": SystemRoleEnum.TENANT_ADMIN.value,
                "preferred_username": "ta_admin",
            },
            db=db_reg,
        )
    assert res_tog_ta["registration_enabled"] is False
    assert await fake_redis.get(f"rg:{tid}:config:public_registration_enabled") == "false"
    reg_audit.assert_awaited_once()

    with pytest.raises(HTTPException) as exc_svc_cidr:
        await users_api.approve_user(
            uid,
            users_api.ApproveUserRequest(role=SystemRoleEnum.SERVICE_ACCOUNT, allowed_cidr_list=[]),
            req_dummy,
            claims={"sub": str(admin_id), "tid": str(tid), "rol": SystemRoleEnum.TENANT_ADMIN.value},
            db=AsyncMock(),
        )
    assert exc_svc_cidr.value.status_code == 400

    u_pending = User(
        id=uid,
        tenant_id=tid,
        username="pend_svc",
        email="pend@acme.io",
        full_name="Pending Svc",
        role=SystemRoleEnum.NOC_MONITOR,
        is_active=False,
        is_locked=False,
        totp_enabled=False,
        has_all_routers_access=False,
        allowed_cidr_list=[],
        failed_login_attempts=0,
        created_at=now_dt,
        updated_at=now_dt,
    )
    db_app = AsyncMock()
    db_app.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=u_pending)))
    with (
        monkeypatch.context() as mp,
        patch("src.api.v1.users.write_audit_log", make_asserting_audit_mock()) as app_audit,
    ):
        mp.setattr(users_api, "_check_tenant_user_quota", AsyncMock())
        res_app = await users_api.approve_user(
            uid,
            users_api.ApproveUserRequest(role=SystemRoleEnum.SERVICE_ACCOUNT, allowed_cidr_list=["10.10.0.0/24"]),
            req_dummy,
            claims={
                "sub": str(admin_id),
                "tid": str(tid),
                "rol": SystemRoleEnum.TENANT_ADMIN.value,
                "preferred_username": "ta_admin",
            },
            db=db_app,
        )
    assert res_app.is_active is True and res_app.role == SystemRoleEnum.SERVICE_ACCOUNT
    app_audit.assert_awaited_once()

    # generate_user_mcp_token
    tenant_obj = Tenant(id=tid, slug="acme-mcp", name="Acme MCP", status=TenantStatusEnum.ACTIVE)
    db_mcp = AsyncMock()
    db_mcp.execute = AsyncMock(
        side_effect=[
            MagicMock(),
            MagicMock(),
            MagicMock(scalar_one_or_none=MagicMock(return_value=u_target)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=tenant_obj)),
        ]
    )
    with (
        monkeypatch.context() as mp,
        patch("src.api.v1.users.write_audit_log", make_asserting_audit_mock()) as mcp_audit,
    ):
        mp.setattr(users_api, "_verify_step_up_totp", AsyncMock())
        res_mcp = await users_api.generate_user_mcp_token(
            uid,
            GenerateMcpTokenRequest(expiry_days=30, totp_code="123456"),
            req_dummy,
            claims={
                "sub": str(admin_id),
                "tid": str(tid),
                "rol": SystemRoleEnum.TENANT_ADMIN.value,
                "preferred_username": "ta_admin",
            },
            db=db_mcp,
        )
    decoded_mcp = jwt.decode(res_mcp.token, settings.ROSGRID_JWT_SECRET_KEY, algorithms=["HS256"])
    assert decoded_mcp["typ"] == "access" and decoded_mcp["scope"] == "mcp_only"
    mcp_audit.assert_awaited_once()

    # 5. Feature flag overrides & get_user_effective_permissions & update_user_feature_flags
    assert users_api._normalize_flag_override_value(True) == "ALLOW"
    assert users_api._normalize_flag_override_value(False) == "DENY"
    assert users_api._normalize_flag_override_value("invalid") is None
    with pytest.raises(HTTPException) as exc_unk_flag:
        users_api._sanitize_user_flag_overrides({}, {"UNKNOWN_FLAG": "ALLOW"}, {"USER_MANAGEMENT"})
    assert exc_unk_flag.value.status_code == 400

    u_target.feature_flags_override = {"USER_MANAGEMENT": "READ_ONLY"}
    db_flags = AsyncMock()
    db_flags.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=u_target)))
    eff = await users_api.get_user_effective_permissions(
        uid,
        claims={"sub": str(admin_id), "tid": str(tid), "rol": SystemRoleEnum.TENANT_ADMIN.value},
        db=db_flags,
    )
    assert eff["effective_permissions"]["USER_MANAGEMENT"] == "READ_ONLY"

    with patch("src.api.v1.users.write_audit_log", make_asserting_audit_mock()) as flags_audit:
        res_flags = await users_api.update_user_feature_flags(
            uid,
            UpdateUserFeatureFlagsRequest(feature_flags_override={"USER_MANAGEMENT": None}),
            req_dummy,
            claims={
                "sub": str(admin_id),
                "tid": str(tid),
                "rol": SystemRoleEnum.TENANT_ADMIN.value,
                "preferred_username": "ta_admin",
            },
            db=db_flags,
        )
    assert "USER_MANAGEMENT" not in res_flags["feature_flags_override"]
    flags_audit.assert_awaited_once()

    # 6. reassign_user_tenant re-encrypts TOTP secret with new tenant AAD
    totp_sec = pyotp.random_base32()
    ct_old, iv_old, tag_old = encrypt_aes_gcm(totp_sec.encode(), f"{tid}:{uid}".encode())
    u_target.totp_secret_ciphertext = ct_old
    u_target.totp_secret_iv = iv_old
    u_target.totp_secret_tag = tag_old
    dest_tenant = Tenant(id=other_tid, slug="dest-co", name="Dest Co", status=TenantStatusEnum.ACTIVE)
    db_reass = AsyncMock()
    db_reass.execute = AsyncMock(
        side_effect=[
            MagicMock(),
            MagicMock(),
            MagicMock(scalar_one_or_none=MagicMock(return_value=u_target)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=dest_tenant)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=None)),
            MagicMock(),
        ]
    )
    with (
        monkeypatch.context() as mp,
        patch("src.api.v1.users.write_audit_log", make_asserting_audit_mock()) as reass_audit,
    ):
        mp.setattr(users_api, "flush_or_handle_integrity", AsyncMock())
        mp.setattr(users_api, "commit_or_handle_integrity", AsyncMock())
        res_reass = await users_api.reassign_user_tenant(
            uid,
            AssignUserTenantRequest(tenant_id=other_tid, role=SystemRoleEnum.SUPPORT_L2),
            req_dummy,
            claims={
                "sub": str(admin_id),
                "tid": str(tid),
                "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value,
                "preferred_username": "root_sa",
            },
            db=db_reass,
        )
    assert res_reass.tenant_id == other_tid
    assert res_reass.tenant_slug == "dest-co"
    redec = decrypt_aes_gcm(
        u_target.totp_secret_ciphertext,
        u_target.totp_secret_iv,
        u_target.totp_secret_tag,
        f"{other_tid}:{uid}".encode(),
    )
    assert redec.decode() == totp_sec
    reass_audit.assert_awaited_once()


@pytest.mark.asyncio
async def test_auth_2fa_refresh_logout_session_closing_switch_tenant_and_register(
    fake_redis: FakeAsyncRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tid = uuid.uuid4()
    other_tid = uuid.uuid4()
    uid = uuid.uuid4()
    req_https = _make_idemp_request(
        path="/api/v1/auth/2fa/verify",
        headers=[(b"x-forwarded-proto", b"https")],
    )
    req_https.scope["client"] = ("127.0.0.1", 50000)

    # 1. _resolve_is_secure_request & legacy SHA-256 _match_recovery_code & _enforce_ip_rate_limit
    assert auth_api._resolve_is_secure_request(None) is False
    assert auth_api._resolve_is_secure_request(req_https) is True
    legacy_hash = hashlib.sha256(b"LEGACYCODE1").hexdigest()
    assert auth_api._match_recovery_code(uid, "LEGACYCODE1", [legacy_hash]) == legacy_hash
    assert auth_api._match_recovery_code(uid, "NOPE", [legacy_hash]) is None

    await auth_api._enforce_ip_rate_limit(req_https, "unitrl", limit=1, window_seconds=30)
    with pytest.raises(HTTPException) as exc_rl:
        await auth_api._enforce_ip_rate_limit(req_https, "unitrl", limit=1, window_seconds=30)
    assert exc_rl.value.status_code == 429

    # 2. verify_2fa: too many attempts (401), enrollment flow & confirm_2fa_enrollment
    cid = "chal-enroll-1"
    await fake_redis.set(f"rg:preauth_idx:{cid}", str(tid))
    await fake_redis.hset(
        f"rg:{tid}:preauth:{cid}",
        mapping={"user_id": str(uid), "tenant_id": str(tid), "attempts": str(auth_api._PREAUTH_MAX_ATTEMPTS)},
    )
    with pytest.raises(HTTPException) as exc_max_2fa:
        await auth_api.verify_2fa(
            Verify2FARequest(challenge_id=cid, totp_code="123456"),
            req_https,
            Response(),
            AsyncMock(),
        )
    assert exc_max_2fa.value.status_code == 401

    totp_sec = pyotp.random_base32()
    cid_ok = "chal-enroll-ok"
    await fake_redis.set(f"rg:preauth_idx:{cid_ok}", str(tid))
    await fake_redis.hset(
        f"rg:{tid}:preauth:{cid_ok}",
        mapping={
            "user_id": str(uid),
            "tenant_id": str(tid),
            "status": "ENROLL_2FA_REQUIRED",
            "temp_totp_secret": totp_sec,
            "attempts": "0",
        },
    )
    t_obj = Tenant(id=tid, slug="auth-co", name="Auth Co", status=TenantStatusEnum.ACTIVE)
    u_auth = User(
        id=uid,
        tenant_id=tid,
        username="auth_u",
        email="auth@acme.io",
        full_name="Auth User",
        role=SystemRoleEnum.SUPERADMIN_GLOBAL,
        is_active=True,
        is_locked=False,
        totp_enabled=False,
        has_all_routers_access=True,
        failed_login_attempts=0,
    )
    db_2fa = AsyncMock()
    db_2fa.execute = AsyncMock(
        side_effect=[
            MagicMock(),
            MagicMock(),
            MagicMock(scalar_one_or_none=MagicMock(return_value=u_auth)),
            MagicMock(scalar_one=MagicMock(return_value=t_obj)),
        ]
    )
    with patch("src.api.v1.auth.write_audit_log", make_asserting_audit_mock()) as auth_audit:
        res_2fa = await auth_api.confirm_2fa_enrollment(
            Verify2FARequest(challenge_id=cid_ok, totp_code=pyotp.TOTP(totp_sec).now()),
            req_https,
            Response(),
            db_2fa,
        )
    assert res_2fa.user.username == "auth_u"
    assert u_auth.totp_enabled is True
    assert auth_audit.await_count >= 1

    # 3. _extract_refresh_cookies, _decode_refresh_claims, refresh_access_token & logout
    with pytest.raises(HTTPException):
        auth_api._extract_refresh_cookies(_make_idemp_request(path="/api/v1/auth/refresh"))

    old_at = jwt.encode(
        {"sub": str(uid), "tid": str(tid), "sid": "s1", "iat": 1000},
        settings.ROSGRID_JWT_SECRET_KEY,
        algorithm="HS256",
    )
    with pytest.raises(HTTPException) as exc_iat:
        auth_api._decode_refresh_claims(old_at)
    assert exc_iat.value.status_code == 401

    sid, _fam, rt_tok = await sess_mod.create_session(
        str(tid), str(uid), "auth_u", "Auth User", "SUPERADMIN_GLOBAL", "127.0.0.1", "Test"
    )
    at_tok = auth_api.create_jwt_access_token(
        str(uid), str(tid), "auth-co", sid, "SUPERADMIN_GLOBAL", True, preferred_username="auth_u"
    )
    req_ref = _make_idemp_request(
        path="/api/v1/auth/refresh",
        headers=[(b"cookie", f"rg_rt={rt_tok}; rg_at={at_tok}".encode())],
    )
    db_ref = AsyncMock()
    db_ref.get = AsyncMock(side_effect=[u_auth, t_obj])
    with patch("src.api.v1.auth.write_audit_log", make_asserting_audit_mock()) as ref_audit:
        res_ref = await auth_api.refresh_access_token(req_ref, Response(), db_ref)
    assert res_ref["status"] == "refreshed"
    ref_audit.assert_awaited_once()

    resp_out = Response()
    with patch("src.api.v1.auth.write_audit_log", make_asserting_audit_mock()) as logout_audit:
        await auth_api.logout(
            req_https,
            resp_out,
            claims={
                "tid": str(tid),
                "sid": sid,
                "sub": str(uid),
                "rol": "SUPERADMIN_GLOBAL",
                "preferred_username": "auth_u",
            },
            db=AsyncMock(),
        )
    assert "Clear-Site-Data" in resp_out.headers
    logout_audit.assert_awaited_once()

    # 4. session_closing (401/403/404/202)
    with pytest.raises(HTTPException) as exc_sc_401:
        await auth_api.session_closing(_make_idemp_request(path="/api/v1/auth/session-closing"))
    assert exc_sc_401.value.status_code == 401

    sid_c, _, _ = await sess_mod.create_session(
        str(tid), str(uid), "auth_u", "Auth User", "TENANT_ADMIN", "127.0.0.1", "Test"
    )
    at_c = auth_api.create_jwt_access_token(str(uid), str(tid), "auth-co", sid_c, "TENANT_ADMIN", True)
    req_sc_bad = _make_idemp_request(
        path="/api/v1/auth/session-closing",
        headers=[(b"authorization", f"Bearer {at_c}".encode())],
        body=b'{"session_id":"other-sid"}',
    )
    with pytest.raises(HTTPException) as exc_sc_403:
        await auth_api.session_closing(req_sc_bad)
    assert exc_sc_403.value.status_code == 403

    req_sc_ok = _make_idemp_request(
        path="/api/v1/auth/session-closing",
        headers=[(b"authorization", f"Bearer {at_c}".encode())],
        body=b'{"session_id":"current"}',
    )
    res_sc = await auth_api.session_closing(req_sc_ok)
    assert res_sc.status == "GRACE_PERIOD_ACTIVE" and res_sc.session_id == sid_c

    # 5. switch_tenant & get_me & register_user
    with pytest.raises(HTTPException) as exc_sw_403:
        await auth_api.switch_tenant(
            SwitchTenantRequest(target_tenant_slug="dest"),
            req_https,
            Response(),
            claims={"rol": "TENANT_ADMIN", "tid": str(tid), "sid": sid_c, "sub": str(uid)},
            db=AsyncMock(),
        )
    assert exc_sw_403.value.status_code == 403

    dest_t = Tenant(id=other_tid, slug="dest-co", name="Dest Co", status=TenantStatusEnum.ACTIVE)
    db_sw = AsyncMock()
    db_sw.scalar = AsyncMock(side_effect=[dest_t, u_auth])
    with patch("src.api.v1.auth.write_audit_log", make_asserting_audit_mock()) as sw_audit:
        res_sw = await auth_api.switch_tenant(
            SwitchTenantRequest(target_tenant_id=other_tid),
            req_https,
            Response(),
            claims={
                "rol": "SUPERADMIN_GLOBAL",
                "tid": str(tid),
                "sid": sid_c,
                "sub": str(uid),
                "preferred_username": "auth_u",
            },
            db=db_sw,
        )
    assert res_sw.user.tenant_slug == "dest-co"
    assert sw_audit.await_count >= 1

    db_me = AsyncMock()
    db_me.get = AsyncMock(return_value=None)
    me_fallback = await auth_api.get_me(
        claims={"tid": str(tid), "sub": str(uid), "rol": "AUDITOR", "tslug": "auth-co", "preferred_username": "aud1"},
        db=db_me,
    )
    assert me_fallback["username"] == "aud1"

    await fake_redis.set(f"rg:{tid}:config:public_registration_enabled", "true")
    t_obj.max_users_quota = 10
    db_reg_u = AsyncMock()
    db_reg_u.scalar = AsyncMock(return_value=1)
    db_reg_u.execute = AsyncMock(
        side_effect=[
            MagicMock(scalar_one_or_none=MagicMock(return_value=t_obj)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=None)),
        ]
    )
    db_reg_u.add = MagicMock()
    with patch("src.api.v1.auth.write_audit_log", make_asserting_audit_mock()) as reg_u_audit:
        res_reg_u = await auth_api.register_user(
            RegisterUserRequest(
                tenant_slug="auth-co",
                username="new_reg_u",
                email="new_reg@acme.io",
                full_name="New Registered",
                password="ValidStigRegPwd#2026!",  # qa-secret-fixture-ok
            ),
            request=req_https,
            db=db_reg_u,
        )
    assert res_reg_u.status == "PENDING_APPROVAL" and res_reg_u.is_active is False
    reg_u_audit.assert_awaited_once()


@pytest.mark.asyncio
async def test_auth_uncovered_branches_cross_origin_tenant_lookup_and_2fa_guards(
    fake_redis: FakeAsyncRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy.ext.asyncio import AsyncSession

    from src.models.core import UserRouterPermission
    from src.schemas.auth import BootstrapInitRequest

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    t_obj = Tenant(id=tid, slug="edge-isp", name="Edge ISP", status=TenantStatusEnum.ACTIVE, max_users_quota=2)
    req_https = _make_idemp_request(
        path="/api/v1/auth/login",
        headers=[(b"x-forwarded-proto", b"https"), (b"user-agent", b"PytestAgent/1.0")],
    )
    req_https.scope["client"] = ("127.0.0.1", 50001)

    # 1. set_auth_cookies cross-origin branch
    monkeypatch.setattr(settings, "ROSGRID_CROSS_ORIGIN_COOKIES", True)
    resp_xo = Response()
    auth_api.set_auth_cookies(resp_xo, "at-v", "rt-v", "csrf-v", is_secure=False)
    set_cookies_hdr = "\n".join(resp_xo.headers.getlist("set-cookie"))
    assert "rg_at=at-v" in set_cookies_hdr
    assert "SameSite=none" in set_cookies_hdr
    monkeypatch.setattr(settings, "ROSGRID_CROSS_ORIGIN_COOKIES", False)

    # 2. _get_active_tenant: name fallback, empty slug single-tenant auto-resolve, and empty slug multi-tenant 401
    db_name = AsyncMock()
    db_name.execute = AsyncMock(
        side_effect=[
            MagicMock(scalar_one_or_none=MagicMock(return_value=None)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=t_obj)),
        ]
    )
    assert (await auth_api._get_active_tenant(db_name, "Edge ISP")).id == tid

    db_single = AsyncMock()
    db_single.scalar = AsyncMock(return_value=1)
    db_single.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=t_obj)))
    assert (await auth_api._get_active_tenant(db_single, "")).id == tid

    db_multi = AsyncMock()
    db_multi.scalar = AsyncMock(return_value=2)
    with pytest.raises(HTTPException) as exc_multi:
        await auth_api._get_active_tenant(db_multi, "")
    assert exc_multi.value.status_code == 401

    # 3. _log_login_event when rollback also raises
    db_rb_err = AsyncMock()
    db_rb_err.commit = AsyncMock(side_effect=RuntimeError("commit fail"))
    db_rb_err.rollback = AsyncMock(side_effect=RuntimeError("rollback fail"))
    with patch("src.api.v1.auth.write_audit_log", make_asserting_audit_mock()) as rb_audit:
        await auth_api._log_login_event(
            db=db_rb_err,
            tenant_id=tid,
            actor_username="rb_op",
            actor_role=SystemRoleEnum.AUDITOR,
            event_action="LOGIN_FAILED",
            status_code=500,
            request=req_https,
        )
    rb_audit.assert_awaited_once()

    # 4. _verify_user_credentials: inactive user 403 + mocked verify_password branch
    u_inactive = User(
        id=uid,
        tenant_id=tid,
        username="inact_u",
        email="inact@edge.io",
        full_name="Inactive",
        password_hash=hash_password("ValidStigPwd#2026!"),
        role=SystemRoleEnum.SUPPORT_L1,
        is_active=False,
        is_locked=False,
        failed_login_attempts=0,
    )
    db_cred = AsyncMock()
    with (
        patch("src.api.v1.auth.write_audit_log", make_asserting_audit_mock()) as inact_audit,
        pytest.raises(HTTPException) as exc_inact,
    ):
        await auth_api._verify_user_credentials(db_cred, u_inactive, "ValidStigPwd#2026!", request=req_https)
    assert exc_inact.value.status_code == 403
    inact_audit.assert_awaited_once()

    u_inactive.is_active = True
    with patch("src.api.v1.auth.verify_password", return_value=True) as mock_vp:
        await auth_api._verify_user_credentials(db_cred, u_inactive, "ValidStigPwd#2026!", request=req_https)
    mock_vp.assert_called_once()

    # 5. _resolve_preauth_tenant_ref / _scan_preauth_key / _fetch_preauth_state
    get_only_redis = AsyncMock(spec=["get", "hgetall"])
    get_only_redis.get = AsyncMock(return_value=str(tid).encode("utf-8"))
    assert await auth_api._resolve_preauth_tenant_ref(get_only_redis, "cid1") == str(tid)

    async def _scan_gen(*_args: Any, **_kwargs: Any) -> Any:
        yield f"rg:{tid}:preauth:cid2".encode("utf-8")

    scan_redis = MagicMock()
    scan_redis.scan_iter = _scan_gen
    assert await auth_api._scan_preauth_key(scan_redis, "cid2") == f"rg:{tid}:preauth:cid2"

    keys_redis = AsyncMock(spec=["keys"])
    keys_redis.keys = AsyncMock(return_value=[f"rg:{tid}:preauth:cid3".encode("utf-8")])
    assert await auth_api._scan_preauth_key(keys_redis, "cid3") == f"rg:{tid}:preauth:cid3"
    assert await auth_api._scan_preauth_key(object(), "cid4") is None

    with pytest.raises(HTTPException):
        await auth_api._fetch_preauth_state(fake_redis, "bad/challenge")

    await fake_redis.set("rg:preauth_idx:cid-full", f"rg:{tid}:preauth:cid-full")
    with pytest.raises(HTTPException):
        await auth_api._fetch_preauth_state(fake_redis, "cid-full")

    # 6. _record_totp_used_once, _consume_preauth_challenge, _execute_2fa_verification
    await auth_api._record_totp_used_once(tid, uid, "112233")
    with pytest.raises(HTTPException):
        await auth_api._record_totp_used_once(tid, uid, "112233")

    zero_eval_redis = AsyncMock(spec=["eval"])
    zero_eval_redis.eval = AsyncMock(return_value=0)
    with pytest.raises(HTTPException):
        await auth_api._consume_preauth_challenge(zero_eval_redis, "pk", "cid")

    zero_del_redis = AsyncMock(spec=["delete"])
    zero_del_redis.delete = AsyncMock(return_value=0)
    with pytest.raises(HTTPException):
        await auth_api._consume_preauth_challenge(zero_del_redis, "pk", "cid")

    u_corrupt = User(id=uid, tenant_id=tid, username="corrupt_u", totp_recovery_codes_hashes=[])
    with pytest.raises(HTTPException):
        await auth_api._execute_2fa_verification(AsyncMock(), u_corrupt, "123456", f"{tid}:{uid}".encode())

    totp_sec = pyotp.random_base32()
    ct_t, iv_t, tag_t = encrypt_aes_gcm(totp_sec.encode(), f"{tid}:{uid}".encode())
    u_totp = User(
        id=uid,
        tenant_id=tid,
        username="totp_u",
        email="totp@edge.io",
        full_name="Totp User",
        role=SystemRoleEnum.TENANT_ADMIN,
        is_active=True,
        is_locked=False,
        totp_enabled=True,
        has_all_routers_access=False,
        totp_secret_ciphertext=ct_t,
        totp_secret_iv=iv_t,
        totp_secret_tag=tag_t,
        totp_recovery_codes_hashes=[],
        failed_login_attempts=0,
    )
    with pytest.raises(HTTPException):
        await auth_api._execute_2fa_verification(AsyncMock(), u_totp, "000000", f"{tid}:{uid}".encode())
    good_totp = pyotp.TOTP(totp_sec).now()
    await auth_api._execute_2fa_verification(AsyncMock(), u_totp, good_totp, f"{tid}:{uid}".encode())
    with pytest.raises(HTTPException):
        await auth_api._execute_2fa_verification(AsyncMock(), u_totp, good_totp, f"{tid}:{uid}".encode())

    # 7. _fetch_assigned_router_ids & _normalize_feature_overrides
    db_rids = AsyncMock()
    db_rids.scalars = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[rid])))
    assert await auth_api._fetch_assigned_router_ids(db_rids, u_totp) == [rid]
    db_rids_err = AsyncMock()
    db_rids_err.scalars = AsyncMock(side_effect=RuntimeError("scalars error"))
    assert await auth_api._fetch_assigned_router_ids(db_rids_err, u_totp) == []
    assert auth_api._normalize_feature_overrides("invalid") == {}
    assert UserRouterPermission is not None

    # 8. verify_2fa: 429 lock, user not found, locked user, failed attempts lockout, and duplicate session kill audit
    await fake_redis.set("rg:lock:challenge:cid-busy", "1", ex=15)
    with pytest.raises(HTTPException) as exc_busy:
        await auth_api.verify_2fa(
            Verify2FARequest(challenge_id="cid-busy", totp_code="123456"),
            req_https,
            Response(),
            AsyncMock(),
        )
    assert exc_busy.value.status_code == 429

    await fake_redis.set("rg:preauth_idx:cid-nouser", str(tid))
    await fake_redis.hset(
        f"rg:{tid}:preauth:cid-nouser",
        mapping={"user_id": str(uid), "tenant_id": str(tid), "attempts": "bad"},
    )
    db_nouser = AsyncMock()
    db_nouser.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=None)))
    with pytest.raises(HTTPException) as exc_nou:
        await auth_api.verify_2fa(
            Verify2FARequest(challenge_id="cid-nouser", totp_code="123456"),
            req_https,
            Response(),
            db_nouser,
        )
    assert exc_nou.value.status_code == 401

    u_totp.is_locked = True
    u_totp.locked_until = None
    await fake_redis.set("rg:preauth_idx:cid-locked", str(tid))
    await fake_redis.hset(
        f"rg:{tid}:preauth:cid-locked",
        mapping={"user_id": str(uid), "tenant_id": str(tid), "attempts": "0"},
    )
    db_locked = AsyncMock()
    db_locked.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=u_totp)))
    with pytest.raises(HTTPException) as exc_lck:
        await auth_api.verify_2fa(
            Verify2FARequest(challenge_id="cid-locked", totp_code="123456"),
            req_https,
            Response(),
            db_locked,
        )
    assert exc_lck.value.status_code == 423

    u_totp.is_locked = False
    u_totp.failed_login_attempts = settings.ROSGRID_MAX_LOGIN_ATTEMPTS - 1
    with (
        patch("src.api.v1.auth.write_audit_log", make_asserting_audit_mock()) as fail2fa_audit,
        pytest.raises(HTTPException) as exc_lockout,
    ):
        await auth_api.verify_2fa(
            Verify2FARequest(challenge_id="cid-locked", totp_code="000000"),
            req_https,
            Response(),
            db_locked,
        )
    assert exc_lockout.value.status_code == 401
    assert u_totp.is_locked is True and u_totp.locked_until is not None
    fail2fa_audit.assert_awaited_once()

    u_totp.is_locked = False
    u_totp.failed_login_attempts = 0
    db_dup_sess = AsyncMock()
    db_dup_sess.scalars = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[])))
    with (
        patch("src.api.v1.auth.kill_all_user_sessions", AsyncMock(return_value=1)),
        patch("src.api.v1.auth.write_audit_log", make_asserting_audit_mock()) as dup_audit,
    ):
        sess_resp = await auth_api._build_auth_session_response(
            req_https,
            Response(),
            tid,
            t_obj.slug,
            t_obj.name,
            u_totp,
            db=db_dup_sess,
        )
    assert sess_resp.session_id
    assert dup_audit.await_count == 2

    # 9. refresh, logout, session_closing & get_me edge branches
    with pytest.raises(HTTPException):
        auth_api._extract_refresh_cookies(_make_idemp_request(headers=[(b"cookie", b"rg_rt=rt1")]))

    u_totp.is_active = False
    db_ref_inact = AsyncMock()
    db_ref_inact.get = AsyncMock(return_value=u_totp)
    with pytest.raises(HTTPException) as exc_ref_inact:
        await auth_api._load_refresh_db_entities(
            db_ref_inact,
            tid,
            uid,
            str(tid),
            "sid-inact",
            "TENANT_ADMIN",
            True,
            "totp_u",
        )
    assert exc_ref_inact.value.status_code == 401
    u_totp.is_active = True

    sid_ref, _, rt_ref = await sess_mod.create_session(
        str(tid),
        str(uid),
        "totp_u",
        "Totp User",
        "TENANT_ADMIN",
        "127.0.0.1",
        "Test",
    )
    at_ref = auth_api.create_jwt_access_token(str(uid), str(tid), "edge-isp", sid_ref, "TENANT_ADMIN", True)
    with (
        patch("src.api.v1.auth.validate_and_touch_session_activity", AsyncMock(return_value=(False, "Expirada"))),
        pytest.raises(HTTPException) as exc_idle,
    ):
        await auth_api.refresh_access_token(
            _make_idemp_request(headers=[(b"cookie", f"rg_rt={rt_ref}; rg_at={at_ref}".encode())]),
            Response(),
            AsyncMock(),
        )
    assert exc_idle.value.status_code == 401

    fallback_dump = await auth_api._build_refresh_user_payload(
        db=AsyncMock(),
        db_user=None,
        db_tenant=t_obj,
        tid_uuid=tid,
        uid_uuid=uid,
        tslug="edge-isp",
        username="totp_u",
        role="TENANT_ADMIN",
        all_r=True,
        sess_data={"full_name": "Fallback Name"},
    )
    assert fallback_dump["username"] == "totp_u"

    db_logout_err = AsyncMock()
    db_logout_err.execute = AsyncMock(side_effect=RuntimeError("rls err"))
    resp_logout = Response()
    with patch("src.api.v1.auth.write_audit_log", make_asserting_audit_mock()) as lo_audit:
        await auth_api.logout(
            req_https,
            resp_logout,
            claims={
                "tid": str(tid),
                "sid": sid_ref,
                "sub": str(uid),
                "rol": "TENANT_ADMIN",
                "preferred_username": "totp_u",
            },
            db=db_logout_err,
        )
    assert "Clear-Site-Data" in resp_logout.headers
    lo_audit.assert_awaited_once()

    with pytest.raises(HTTPException) as exc_sc_badjwt:
        await auth_api.session_closing(_make_idemp_request(headers=[(b"authorization", b"Bearer bad.jwt")]))
    assert exc_sc_badjwt.value.status_code == 401

    no_sid_jwt = jwt.encode({"sub": str(uid)}, settings.ROSGRID_JWT_SECRET_KEY, algorithm="HS256")
    with pytest.raises(HTTPException) as exc_sc_nosid:
        await auth_api.session_closing(
            _make_idemp_request(headers=[(b"authorization", f"Bearer {no_sid_jwt}".encode())])
        )
    assert exc_sc_nosid.value.status_code == 401

    with pytest.raises(HTTPException) as exc_sc_badjson:
        await auth_api.session_closing(
            _make_idemp_request(headers=[(b"authorization", f"Bearer {at_ref}".encode())], body=b"{bad")
        )
    assert exc_sc_badjson.value.status_code == 400

    bad_sid_jwt = jwt.encode(
        {"sub": str(uid), "tid": str(tid), "sid": "bad/sid"},
        settings.ROSGRID_JWT_SECRET_KEY,
        algorithm="HS256",
    )
    with pytest.raises(HTTPException) as exc_sc_rxsid:
        await auth_api.session_closing(
            _make_idemp_request(headers=[(b"authorization", f"Bearer {bad_sid_jwt}".encode())], body=b"")
        )
    assert exc_sc_rxsid.value.status_code == 400

    db_me_ok = AsyncMock()
    db_me_ok.get = AsyncMock(side_effect=[u_totp, t_obj])
    db_me_ok.scalars = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[rid])))
    me_full = await auth_api.get_me(
        claims={"tid": str(tid), "sub": str(uid), "rol": "TENANT_ADMIN", "tslug": "edge-isp"},
        db=db_me_ok,
    )
    assert me_full["assigned_router_ids"] == [str(rid)]

    raw_claims = {"tid": "not-uuid", "sub": "not-uuid", "rol": "AUDITOR"}
    assert await auth_api.get_me(claims=raw_claims, db=AsyncMock()) == raw_claims

    # 10. _parse_bool_flag, _resolve_public_registration_enabled, get_bootstrap_status, register_user, bootstrap
    assert auth_api._parse_bool_flag(b"false") is False
    assert auth_api._parse_bool_flag(None) is None
    await fake_redis.set("rg:config:public_registration_enabled", "true")
    assert await auth_api._resolve_public_registration_enabled(fake_redis, uuid.uuid4()) is True
    assert await auth_api._resolve_public_registration_enabled(object(), None) is False
    with monkeypatch.context() as mp:
        mp.setattr(settings, "ROSGRID_ENV", "production")
        assert await auth_api._resolve_public_registration_enabled(FakeAsyncRedis(), None) is False

    db_boot_multi = AsyncMock()
    db_boot_multi.scalar = AsyncMock(side_effect=[1, 2])
    boot_st = await auth_api.get_bootstrap_status(db=db_boot_multi)
    assert boot_st.default_tenant_slug is None and boot_st.is_bootstrapped is True

    db_reg_empty = AsyncMock()
    db_reg_empty.scalar = AsyncMock(return_value=0)
    with pytest.raises(HTTPException) as exc_reg0:
        await auth_api.register_user(
            RegisterUserRequest(
                tenant_slug="edge-isp",
                username="op_reg",
                email="op@edge.io",
                full_name="Op Reg",
                password="ValidStigRegPwd#2026!",  # qa-secret-fixture-ok
            ),
            request=req_https,
            db=db_reg_empty,
        )
    assert exc_reg0.value.status_code == 400

    susp_t = Tenant(id=tid, slug="susp", name="Suspended", status=TenantStatusEnum.SUSPENDED)
    db_reg_susp = AsyncMock()
    db_reg_susp.scalar = AsyncMock(return_value=1)
    db_reg_susp.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=susp_t)))
    with pytest.raises(HTTPException) as exc_susp:
        await auth_api.register_user(
            RegisterUserRequest(
                tenant_slug="susp",
                username="op_reg",
                email="op@edge.io",
                full_name="Op Reg",
                password="ValidStigRegPwd#2026!",  # qa-secret-fixture-ok
            ),
            request=req_https,
            db=db_reg_susp,
        )
    assert exc_susp.value.status_code == 403

    db_reg_quota = AsyncMock()
    db_reg_quota.scalar = AsyncMock(side_effect=[1, 2])
    db_reg_quota.execute = AsyncMock(
        side_effect=[
            MagicMock(scalar_one_or_none=MagicMock(return_value=None)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=t_obj)),
        ]
    )
    with pytest.raises(HTTPException) as exc_quota:
        await auth_api.register_user(
            RegisterUserRequest(
                tenant_slug="edge-isp",
                username="op_reg",
                email="op@edge.io",
                full_name="Op Reg",
                password="ValidStigRegPwd#2026!",  # qa-secret-fixture-ok
            ),
            request=req_https,
            db=db_reg_quota,
        )
    assert exc_quota.value.status_code == 403

    t_obj.max_users_quota = 10
    db_reg_dup = AsyncMock()
    db_reg_dup.scalar = AsyncMock(side_effect=[1, 1])
    db_reg_dup.execute = AsyncMock(
        side_effect=[
            MagicMock(scalar_one_or_none=MagicMock(return_value=t_obj)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=u_totp)),
        ]
    )
    with pytest.raises(HTTPException) as exc_dup:
        await auth_api.register_user(
            RegisterUserRequest(
                tenant_slug="edge-isp",
                username="op_reg",
                email="op@edge.io",
                full_name="Op Reg",
                password="ValidStigRegPwd#2026!",  # qa-secret-fixture-ok
            ),
            request=req_https,
            db=db_reg_dup,
        )
    assert exc_dup.value.status_code == 409

    db_reg_weak = AsyncMock()
    db_reg_weak.scalar = AsyncMock(side_effect=[1, 1])
    db_reg_weak.execute = AsyncMock(
        side_effect=[
            MagicMock(scalar_one_or_none=MagicMock(return_value=t_obj)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=None)),
        ]
    )
    with pytest.raises(HTTPException) as exc_weak:
        await auth_api.register_user(
            RegisterUserRequest(
                tenant_slug="edge-isp",
                username="op_reg",
                email="op@edge.io",
                full_name="Op Reg",
                password="alllowercaseweakpwd",  # qa-secret-fixture-ok
            ),
            request=req_https,
            db=db_reg_weak,
        )
    assert exc_weak.value.status_code == 400

    db_boot_weak = AsyncMock(spec=AsyncSession)
    db_boot_weak.scalar = AsyncMock(return_value=0)
    db_boot_weak.execute = AsyncMock()
    db_boot_weak.add = MagicMock()
    db_boot_weak.flush = AsyncMock()
    with pytest.raises(HTTPException) as exc_bweak:
        await auth_api.bootstrap_initial_admin(
            BootstrapInitRequest(
                tenant_name="Boot Co",
                tenant_slug="boot-co",
                admin_username="rootadm",
                admin_email="root@boot.io",
                admin_password="alllowercaseweakpwd",  # qa-secret-fixture-ok
                admin_full_name="Root Admin",
            ),
            db=db_boot_weak,
        )
    assert exc_bweak.value.status_code == 400


@pytest.mark.asyncio
async def test_users_uncovered_branches_quotas_filters_perms_history_and_reassign(
    fake_redis: FakeAsyncRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy.ext.asyncio import AsyncSession

    from src.models.core import UserRouterPermission
    from src.schemas.users import AssignUserRoutersRequest, CreateUserRequest, RouterAssignmentItem

    tid = uuid.uuid4()
    other_tid = uuid.uuid4()
    admin_id = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()
    now_dt = datetime.now(UTC)
    req_dummy = _make_idemp_request(path="/api/v1/users")
    sa_claims = {
        "sub": str(admin_id),
        "tid": str(tid),
        "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value,
        "preferred_username": "root_sa",
    }
    ta_claims = {
        "sub": str(admin_id),
        "tid": str(tid),
        "rol": SystemRoleEnum.TENANT_ADMIN.value,
        "preferred_username": "ta_admin",
    }

    t_quota = Tenant(id=tid, slug="q-co", name="Quota Co", status=TenantStatusEnum.ACTIVE, max_users_quota=2)

    # 1. _check_tenant_user_quota DB lookup + count exceeded 403
    db_quota = AsyncMock()
    db_quota.execute = AsyncMock(
        side_effect=[
            MagicMock(scalar_one_or_none=MagicMock(return_value=t_quota)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=2)),
        ]
    )
    with pytest.raises(HTTPException) as exc_q403:
        await users_api._check_tenant_user_quota(db_quota, tid)
    assert exc_q403.value.status_code == 403

    # 2. list_users with role, pending_only/is_active, search, all_tenants, tenant_map + error fallback
    u_item = User(
        id=uid,
        tenant_id=tid,
        username="op_filtered",
        email="op@q.io",
        full_name="Op Filtered",
        role=SystemRoleEnum.SUPPORT_L2,
        is_active=False,
        is_locked=False,
        failed_login_attempts=0,
        totp_enabled=False,
        has_all_routers_access=False,
        allowed_cidr_list=[],
        created_at=now_dt,
        updated_at=now_dt,
    )
    db_list = AsyncMock()
    db_list.execute = AsyncMock(
        side_effect=[
            MagicMock(),
            MagicMock(),
            MagicMock(scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=[u_item])))),
            MagicMock(scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=[t_quota])))),
            MagicMock(),
            MagicMock(),
            MagicMock(scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=[u_item])))),
            RuntimeError("tenant lookup error"),
        ]
    )
    res_l1 = await users_api.list_users(
        role=SystemRoleEnum.SUPPORT_L2,
        pending_only=True,
        search="op",
        all_tenants=True,
        claims=sa_claims,
        db=db_list,
    )
    assert len(res_l1) == 1 and res_l1[0].tenant_slug == "q-co"

    res_l2 = await users_api.list_users(is_active=False, claims=ta_claims, db=db_list)
    assert len(res_l2) == 1 and res_l2[0].tenant_slug is None

    # 3. create_user: cross-tenant 403, missing tenant 404, weak pwd 400, fallback tenant lookup
    with pytest.raises(HTTPException) as exc_ct:
        await users_api.create_user(
            CreateUserRequest(
                username="xuser",
                email="x@q.io",
                full_name="X User",
                temporary_password="ValidStigPwd#2026!",  # qa-secret-fixture-ok
                role=SystemRoleEnum.SUPPORT_L1,
                tenant_id=other_tid,
            ),
            request=req_dummy,
            claims=ta_claims,
            db=AsyncMock(),
        )
    assert exc_ct.value.status_code == 403

    db_notenant = AsyncMock()
    db_notenant.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=None)))
    with pytest.raises(HTTPException) as exc_nt404:
        await users_api.create_user(
            CreateUserRequest(
                username="xuser",
                email="x@q.io",
                full_name="X User",
                temporary_password="ValidStigPwd#2026!",  # qa-secret-fixture-ok
                role=SystemRoleEnum.SUPPORT_L1,
                tenant_id=other_tid,
            ),
            request=req_dummy,
            claims=sa_claims,
            db=db_notenant,
        )
    assert exc_nt404.value.status_code == 404

    db_weak_cu = AsyncMock()
    db_weak_cu.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=None)))
    with pytest.raises(HTTPException) as exc_wcu:
        await users_api.create_user(
            CreateUserRequest(
                username="weak_cu",
                email="weak@q.io",
                full_name="Weak User",
                temporary_password="alllowercaseweakpwd",  # qa-secret-fixture-ok
                role=SystemRoleEnum.SUPPORT_L1,
            ),
            request=req_dummy,
            claims=ta_claims,
            db=db_weak_cu,
        )
    assert exc_wcu.value.status_code == 400

    # 4. get_user_router_permissions (404 + populated routers/tags) & assign_router_permissions (403 SA + 400 invalid)
    db_nf = AsyncMock()
    db_nf.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=None)))
    with pytest.raises(HTTPException) as exc_gp404:
        await users_api.get_user_router_permissions(uid, claims=ta_claims, db=db_nf)
    assert exc_gp404.value.status_code == 404

    fake_router = SimpleNamespace(
        id=rid,
        display_name="Core-01",
        network_role=SimpleNamespace(value="CORE"),
        tags=[SimpleNamespace(tag_name="BGP")],
    )
    fake_perm = UserRouterPermission(
        tenant_id=tid,
        user_id=uid,
        router_id=rid,
        can_read=True,
        can_write_layer1=False,
        can_write_layer2=True,
        can_execute_l2_rpc=False,
        can_bulk_edit_l2=False,
        can_export_l2_rsc=True,
        can_execute_diagnostics=True,
        can_trigger_backup=False,
        can_reboot=False,
        bypass_maker_checker=False,
    )
    db_gp = AsyncMock()
    db_gp.execute = AsyncMock(
        side_effect=[
            MagicMock(),
            MagicMock(),
            MagicMock(scalar_one_or_none=MagicMock(return_value=u_item)),
            MagicMock(scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=[fake_router])))),
            MagicMock(scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=[fake_perm])))),
        ]
    )
    gp_res = await users_api.get_user_router_permissions(uid, claims=ta_claims, db=db_gp)
    assert gp_res["permissions"][0]["tag"] == "BGP" and gp_res["permissions"][0]["can_write_layer2"] is True

    u_sa = User(
        id=uid,
        tenant_id=tid,
        username="sa_target",
        email="sa@q.io",
        full_name="SA Target",
        password_hash=hash_password("ValidStigPwd#2026!"),
        password_history_hashes=[hash_password("PriorStigPwd#2026!")],
        role=SystemRoleEnum.SUPERADMIN_GLOBAL,
        is_active=False,
        is_locked=True,
        has_all_routers_access=True,
        allowed_cidr_list=[],
        failed_login_attempts=0,
        created_at=now_dt,
        updated_at=now_dt,
    )
    db_sa_target = AsyncMock()
    db_sa_target.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=u_sa)))
    with pytest.raises(HTTPException) as exc_arp403:
        await users_api.assign_router_permissions(
            uid,
            AssignUserRoutersRequest(has_all_routers_access=False),
            req_dummy,
            claims=ta_claims,
            db=db_sa_target,
        )
    assert exc_arp403.value.status_code == 403

    db_arp_bad = AsyncMock(spec=AsyncSession)
    db_arp_bad.execute = AsyncMock(
        side_effect=[
            MagicMock(),
            MagicMock(),
            MagicMock(scalar_one_or_none=MagicMock(return_value=u_item)),
            MagicMock(scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=[])))),
        ]
    )
    with pytest.raises(HTTPException) as exc_arp400:
        await users_api.assign_router_permissions(
            uid,
            AssignUserRoutersRequest(router_assignments=[RouterAssignmentItem(router_id=rid)]),
            req_dummy,
            claims=ta_claims,
            db=db_arp_bad,
        )
    assert exc_arp400.value.status_code == 400

    # 5. _load_caller_for_admin_reset, _verify_step_up_totp 500, _revoke_superadmin_sessions_across_tenants scan_iter
    db_list_users = SimpleNamespace(users=[u_sa])
    assert await users_api._load_caller_for_admin_reset(db_list_users, uid) is u_sa  # type: ignore[arg-type]

    db_sa_sess = AsyncMock(spec=AsyncSession)
    db_sa_sess.get = AsyncMock(return_value=None)
    db_sa_sess.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=u_sa)))
    assert await users_api._load_caller_for_admin_reset(db_sa_sess, uid) is u_sa

    with (
        patch(
            "src.api.v1.vault._verify_admin_totp",
            AsyncMock(side_effect=HTTPException(status_code=500, detail="err")),
        ),
        pytest.raises(HTTPException) as exc_500,
    ):
        await users_api._verify_step_up_totp(AsyncMock(), tid, admin_id, "123456")
    assert exc_500.value.status_code == 500

    async def _scan_sess(*_a: Any, **_kw: Any) -> Any:
        yield f"rg:{other_tid}:user_sessions:{uid}".encode("utf-8")

    scan_sess_redis = MagicMock()
    scan_sess_redis.scan_iter = _scan_sess
    db_rev_err = AsyncMock()
    db_rev_err.scalars = AsyncMock(side_effect=RuntimeError("db down"))
    with (
        patch("src.api.v1.users.get_redis_client", return_value=scan_sess_redis),
        patch("src.api.v1.users.kill_all_user_sessions", AsyncMock()) as mock_kill_sa,
    ):
        await users_api._revoke_superadmin_sessions_across_tenants(
            db_rev_err,
            uid,
            primary_tenant_id=str(tid),
            killed_by=str(admin_id),
        )
    mock_kill_sa.assert_awaited_once()

    with patch.object(users_api, "_verify_step_up_totp", AsyncMock()) as mock_step:
        await users_api._verify_self_2fa_reset(
            AsyncMock(),
            tid,
            uid,
            u_sa,
            users_api.Reset2FARequest(totp_code="654321"),
        )
    mock_step.assert_awaited_once()

    # 6. Password history reuse + change_password guards (404, 403 SA, 403 locked self, 400 weak)
    with pytest.raises(HTTPException) as exc_hist:
        await users_api._enforce_and_rotate_password_history(u_sa, "PriorStigPwd#2026!")
    assert exc_hist.value.status_code == 400

    with monkeypatch.context() as mp:
        mp.setattr(users_api, "_USER_MGMT_CHECKER", AsyncMock(return_value={}))
        with pytest.raises(HTTPException) as exc_cp404:
            await users_api.change_password(
                ChangePasswordRequest(user_id=uid, new_password="NewValidStigPwd#2026!"),  # qa-secret-fixture-ok
                req_dummy,
                claims=ta_claims,
                db=db_nf,
            )
        assert exc_cp404.value.status_code == 404

        with pytest.raises(HTTPException) as exc_cpsa:
            await users_api.change_password(
                ChangePasswordRequest(user_id=uid, new_password="NewValidStigPwd#2026!"),  # qa-secret-fixture-ok
                req_dummy,
                claims=ta_claims,
                db=db_sa_target,
            )
        assert exc_cpsa.value.status_code == 403

    with pytest.raises(HTTPException) as exc_self_lck:
        await users_api.change_password(
            ChangePasswordRequest(
                current_password="ValidStigPwd#2026!",  # qa-secret-fixture-ok
                new_password="NewValidStigPwd#2026!",  # qa-secret-fixture-ok
            ),
            req_dummy,
            claims={"sub": str(uid), "tid": str(tid), "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value},
            db=db_sa_target,
        )
    assert exc_self_lck.value.status_code == 403

    u_sa.is_active = True
    u_sa.is_locked = False
    with pytest.raises(HTTPException) as exc_weak_cp:
        await users_api.change_password(
            ChangePasswordRequest(
                current_password="ValidStigPwd#2026!",  # qa-secret-fixture-ok
                new_password="alllowercaseweakpwd",  # qa-secret-fixture-ok
            ),
            req_dummy,
            claims={"sub": str(uid), "tid": str(tid), "rol": SystemRoleEnum.SUPERADMIN_GLOBAL.value},
            db=db_sa_target,
        )
    assert exc_weak_cp.value.status_code == 400

    # 7. approve_user / reject_user / generate_user_mcp_token guards
    with pytest.raises(HTTPException) as exc_app404:
        await users_api.approve_user(
            uid,
            users_api.ApproveUserRequest(role=SystemRoleEnum.SUPPORT_L1),
            req_dummy,
            claims=ta_claims,
            db=db_nf,
        )
    assert exc_app404.value.status_code == 404

    with pytest.raises(HTTPException) as exc_app403:
        await users_api.approve_user(
            uid,
            users_api.ApproveUserRequest(role=SystemRoleEnum.SUPPORT_L1),
            req_dummy,
            claims=ta_claims,
            db=db_sa_target,
        )
    assert exc_app403.value.status_code == 403

    with pytest.raises(HTTPException) as exc_rej404:
        await users_api.reject_user(uid, req_dummy, claims=ta_claims, db=db_nf)
    assert exc_rej404.value.status_code == 404

    with pytest.raises(HTTPException) as exc_rej403:
        await users_api.reject_user(uid, req_dummy, claims=ta_claims, db=db_sa_target)
    assert exc_rej403.value.status_code == 403

    with (
        monkeypatch.context() as mp,
        pytest.raises(HTTPException) as exc_mcp404,
    ):
        mp.setattr(users_api, "_verify_step_up_totp", AsyncMock())
        await users_api.generate_user_mcp_token(
            uid,
            GenerateMcpTokenRequest(expiry_days=30, totp_code="123456"),
            req_dummy,
            claims=ta_claims,
            db=db_nf,
        )
    assert exc_mcp404.value.status_code == 404

    # 8. feature flags invalid value, 404, 403, redis warn, actor_username fallback & reassign_user_tenant guards
    with pytest.raises(HTTPException) as exc_bad_val:
        users_api._sanitize_user_flag_overrides({}, {"USER_MANAGEMENT": "BOGUS"}, {"USER_MANAGEMENT"})
    assert exc_bad_val.value.status_code == 400

    with pytest.raises(HTTPException) as exc_eff404:
        await users_api.get_user_effective_permissions(uid, claims=ta_claims, db=db_nf)
    assert exc_eff404.value.status_code == 404

    with pytest.raises(HTTPException) as exc_ff403:
        await users_api.update_user_feature_flags(
            uid,
            UpdateUserFeatureFlagsRequest(feature_flags_override={}),
            req_dummy,
            claims=ta_claims,
            db=db_sa_target,
        )
    assert exc_ff403.value.status_code == 403

    db_ff_fallback = AsyncMock()
    db_ff_fallback.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=u_item)))
    db_ff_fallback.get = AsyncMock(side_effect=RuntimeError("get err"))
    broken_redis = AsyncMock()
    broken_redis.delete = AsyncMock(side_effect=RuntimeError("redis del err"))
    with (
        patch("src.api.v1.users.get_redis_client", return_value=broken_redis),
        patch("src.api.v1.users.write_audit_log", make_asserting_audit_mock()) as ff_audit,
    ):
        res_ff = await users_api.update_user_feature_flags(
            uid,
            UpdateUserFeatureFlagsRequest(feature_flags_override={"USER_MANAGEMENT": True}),
            req_dummy,
            claims={"sub": str(admin_id), "tid": str(tid), "rol": SystemRoleEnum.TENANT_ADMIN.value},
            db=db_ff_fallback,
        )
    assert res_ff["feature_flags_override"]["USER_MANAGEMENT"] == "ALLOW"
    assert ff_audit.await_args.kwargs["actor_username"] == "operator"

    with pytest.raises(HTTPException) as exc_ru404:
        await users_api.reassign_user_tenant(
            uid,
            AssignUserTenantRequest(tenant_id=other_tid),
            req_dummy,
            claims=sa_claims,
            db=db_nf,
        )
    assert exc_ru404.value.status_code == 404

    db_not_dest = AsyncMock()
    db_not_dest.execute = AsyncMock(
        side_effect=[
            MagicMock(),
            MagicMock(),
            MagicMock(scalar_one_or_none=MagicMock(return_value=u_item)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=None)),
        ]
    )
    with pytest.raises(HTTPException) as exc_dt404:
        await users_api.reassign_user_tenant(
            uid,
            AssignUserTenantRequest(tenant_id=other_tid),
            req_dummy,
            claims=sa_claims,
            db=db_not_dest,
        )
    assert exc_dt404.value.status_code == 404

    dest_t = Tenant(id=other_tid, slug="dest-q", name="Dest Q", status=TenantStatusEnum.ACTIVE)
    conflict_u = User(id=uuid.uuid4(), tenant_id=other_tid, username="op_filtered", email="op@q.io")
    db_conf = AsyncMock()
    db_conf.execute = AsyncMock(
        side_effect=[
            MagicMock(),
            MagicMock(),
            MagicMock(scalar_one_or_none=MagicMock(return_value=u_item)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=dest_t)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=conflict_u)),
        ]
    )
    with pytest.raises(HTTPException) as exc_conf409:
        await users_api.reassign_user_tenant(
            uid,
            AssignUserTenantRequest(tenant_id=other_tid),
            req_dummy,
            claims=sa_claims,
            db=db_conf,
        )
    assert exc_conf409.value.status_code == 409

    db_kill_warn = AsyncMock()
    db_kill_warn.execute = AsyncMock(
        side_effect=[
            MagicMock(),
            MagicMock(),
            MagicMock(scalar_one_or_none=MagicMock(return_value=u_item)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=dest_t)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=None)),
            MagicMock(),
        ]
    )
    with (
        patch("src.api.v1.users.kill_all_user_sessions", AsyncMock(side_effect=RuntimeError("redis down"))),
        patch("src.api.v1.users.flush_or_handle_integrity", AsyncMock()),
        patch("src.api.v1.users.commit_or_handle_integrity", AsyncMock()),
        patch("src.api.v1.users.write_audit_log", make_asserting_audit_mock()) as kw_audit,
    ):
        res_kw = await users_api.reassign_user_tenant(
            uid,
            AssignUserTenantRequest(tenant_id=other_tid),
            req_dummy,
            claims=sa_claims,
            db=db_kill_warn,
        )
    assert res_kw.tenant_id == other_tid
    kw_audit.assert_awaited_once()
