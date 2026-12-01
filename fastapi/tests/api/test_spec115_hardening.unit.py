# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias de endurecimiento integral Spec 115 / Hito 30.43."""

import json
import uuid
from typing import Any
from unittest.mock import AsyncMock, patch

import pyotp
import pytest
from fastapi import HTTPException
from httpx import AsyncClient

from src.api.v1.audit import _sanitize_csv_cell
from src.api.v1.auth import create_jwt_access_token
from src.api.v1.mcp import _is_trusted_proxy_peer, _verify_ip_in_cidrs
from src.api.v1.subscribers import _validate_target_ip_or_network
from src.core.crypto import hash_password
from src.db.session import get_db_session, get_tenant_db_session
from src.main import app
from src.models.core import SystemRoleEnum, Tenant, TenantStatusEnum, User
from src.models.inventory import Router, RouterAdminStateEnum, RouterNetworkRoleEnum
from src.models.ipam import CustomerService, CustomerServiceStatusEnum, CustomerServiceTypeEnum, ONUModeEnum
from src.schemas.backups import BackupTriggerResponse
from tests.conftest import FakeAsyncRedis


class _MockResult:
    def __init__(self, item: Any = None, items: list[Any] | None = None) -> None:
        self._item = item
        self._items = items if items is not None else ([item] if item is not None else [])

    def scalar_one_or_none(self) -> Any:
        return self._item

    def scalar_one(self) -> Any:
        return self._item

    def scalars(self) -> "_MockResult":
        return self

    def all(self) -> list[Any]:
        return self._items


class _HardeningMockDb:
    def __init__(
        self,
        *,
        tenant: Tenant | None = None,
        users: list[User] | None = None,
        routers: list[Router] | None = None,
        services: list[CustomerService] | None = None,
    ) -> None:
        self.tenant = tenant
        self.users = users or []
        self.routers = routers or []
        self.services = services or []
        self.added: list[Any] = []
        self.committed = False

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        self.added.append(obj)

    async def commit(self) -> None:
        self.committed = True

    async def refresh(self, obj: Any) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def flush(self) -> None:
        return None

    async def get(self, model: Any, pk: Any) -> Any:
        if model is Tenant and self.tenant and str(self.tenant.id) == str(pk):
            return self.tenant
        if model is Router:
            for r in self.routers:
                if str(r.id) == str(pk):
                    return r
        if model is User:
            for u in self.users:
                if str(u.id) == str(pk):
                    return u
        return None

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _MockResult:
        s = str(stmt).lower()
        if "from tenants" in s:
            return _MockResult(self.tenant, [self.tenant] if self.tenant else [])
        if "from users" in s:
            return _MockResult(self.users[0] if self.users else None, self.users)
        if "from routers" in s:
            return _MockResult(self.routers[0] if self.routers else None, self.routers)
        if "from customer_services" in s or "from subscriber_devices" in s:
            return _MockResult(self.services[0] if self.services else None, self.services)
        return _MockResult(None, [])


async def _register_session(
    fake_redis: FakeAsyncRedis,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    role: SystemRoleEnum,
    username: str = "spec115_op",
) -> tuple[str, dict[str, str]]:
    sid = f"sess-{uuid.uuid4().hex[:10]}"
    await fake_redis.hset(
        f"rg:{tenant_id}:sess:{sid}",
        mapping={
            "session_id": sid,
            "user_id": str(user_id),
            "username": username,
            "role": role.value,
        },
    )
    token = create_jwt_access_token(str(user_id), str(tenant_id), "isp-spec115", sid, role.value, True)
    return sid, {"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())}


@pytest.mark.asyncio
async def test_field_ops_rbac_blocks_auditor_and_noc_monitor(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
) -> None:
    tid = uuid.uuid4()
    svc_id = uuid.uuid4()
    await fake_redis.hset(f"rg:{tid}:features", "isp_module_enabled", "1")
    db = _HardeningMockDb()
    app.dependency_overrides[get_tenant_db_session] = lambda: db
    try:
        for role in (SystemRoleEnum.AUDITOR, SystemRoleEnum.NOC_MONITOR):
            _, headers = await _register_session(fake_redis, tid, uuid.uuid4(), role, f"user_{role.value.lower()}")
            res_verify = await async_client.post(
                f"/api/v1/field-ops/verify/{svc_id}",
                json={"customer_service_id": str(svc_id)},
                headers=headers,
            )
            assert res_verify.status_code == 403

            res_cert = await async_client.post(
                "/api/v1/field-ops/certify",
                json={
                    "customer_service_id": str(svc_id),
                    "onu_scanned_serial": "SN-01",
                    "tech_latitude": 10.48,
                    "tech_longitude": -66.90,
                },
                headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert res_cert.status_code == 403
    finally:
        app.dependency_overrides.pop(get_tenant_db_session, None)


@pytest.mark.asyncio
async def test_field_ops_verify_fail_closed_without_fake_online_simulation(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
) -> None:
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    uid = uuid.uuid4()
    await fake_redis.hset(f"rg:{tid}:features", "isp_module_enabled", "1")

    router_obj = Router(
        id=rid,
        tenant_id=tid,
        display_name="OLT-Core-01",
        api_base_url="https://198.51.100.2:443",
        api_port=443,
        network_role=RouterNetworkRoleEnum.BRAS_PPPOE,
        admin_state=RouterAdminStateEnum.PRODUCTION,
        physical_location="POP",
    )
    svc = CustomerService(
        id=uuid.uuid4(),
        tenant_id=tid,
        router_id=rid,
        endpoint_identifier="sub-fail-closed",
        device_serial="SN-FC-1",
        service_type=CustomerServiceTypeEnum.PPPOE,
        pppoe_username="cli_fc",
        onu_mode=ONUModeEnum.ROUTER,
        onu_mac_address="AA:BB:CC:11:22:33",
        last_reachability_status="OFFLINE",
        status=CustomerServiceStatusEnum.ACTIVE,
    )
    db = _HardeningMockDb(routers=[router_obj], services=[svc])
    app.dependency_overrides[get_tenant_db_session] = lambda: db
    try:
        _, headers = await _register_session(fake_redis, tid, uid, SystemRoleEnum.FIELD_TECH, "tech_fc")

        # 1. Sin bóveda -> HTTP 400 sin simulación falsa
        res_no_vault = await async_client.post(
            f"/api/v1/field-ops/verify/{svc.id}",
            json={"customer_service_id": str(svc.id)},
            headers=headers,
        )
        assert res_no_vault.status_code == 400

        # 2. Excepción de comunicación RouterOS -> session_active=False y BD no cambia a ONLINE
        broken_client = AsyncMock()
        broken_client.get.side_effect = RuntimeError("Connection timed out")
        with patch("src.api.v1.field_ops._create_client_from_vault") as mock_factory:
            mock_factory.return_value.__aenter__.return_value = broken_client
            res_err = await async_client.post(
                f"/api/v1/field-ops/verify/{svc.id}",
                json={"customer_service_id": str(svc.id)},
                headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
            )
        assert res_err.status_code == 200
        data = res_err.json()
        assert data["session_active"] is False
        assert data["ping_success"] is False
        assert data["ping_avg_ms"] is None
        assert data["uptime_seconds"] == 0
        assert data["traffic_rx_kbps"] == "0.00"
        assert data["traffic_tx_kbps"] == "0.00"
        assert data["assigned_ipv4"] is None
        assert svc.last_reachability_status == "OFFLINE"
    finally:
        app.dependency_overrides.pop(get_tenant_db_session, None)


@pytest.mark.asyncio
async def test_tenant_onboarding_strips_extra_license_flags(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
) -> None:
    tid = uuid.uuid4()
    tenant = Tenant(
        id=tid,
        slug="isp-onboard",
        name="ISP Onboarding Test",
        status=TenantStatusEnum.ACTIVE,
        onboarding_completed=False,
        bgp_looking_glass_enabled=False,
        sdwan_orchestrator_enabled=False,
        enforce_maker_checker=True,
        auto_safemode_enforced=True,
    )
    db = _HardeningMockDb(tenant=tenant)
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        _, headers = await _register_session(
            fake_redis, tid, uuid.uuid4(), SystemRoleEnum.TENANT_ADMIN, "admin_onboard"
        )
        res = await async_client.patch(
            f"/api/v1/tenants/{tid}/features",
            json={
                "onboarding_completed": True,
                "bgp_looking_glass_enabled": True,
                "sdwan_orchestrator_enabled": True,
                "enforce_maker_checker": False,
                "auto_safemode_enforced": False,
            },
            headers=headers,
        )
        assert res.status_code == 200
        body = res.json()
        assert body["onboarding_completed"] is True
        assert body["bgp_looking_glass_enabled"] is False
        assert body["sdwan_orchestrator_enabled"] is False
        assert tenant.onboarding_completed is True
        assert tenant.bgp_looking_glass_enabled is False
        assert tenant.sdwan_orchestrator_enabled is False
        assert tenant.enforce_maker_checker is True
        assert tenant.auto_safemode_enforced is True
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_auth_sec16_preauth_atomic_consume_and_attempt_cap(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
) -> None:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    tenant = Tenant(id=tid, slug="sec16-isp", name="SEC16 ISP", status=TenantStatusEnum.ACTIVE)
    user = User(
        id=uid,
        tenant_id=tid,
        username="sec16_admin",
        email="sec16@isp.test",
        full_name="SEC16 Admin",
        password_hash=hash_password("ValidStrongPass123!"),
        role=SystemRoleEnum.TENANT_ADMIN,
        is_active=True,
        is_locked=False,
        failed_login_attempts=0,
        totp_enabled=False,
        has_all_routers_access=True,
        allowed_cidr_list=[],
    )
    db = _HardeningMockDb(tenant=tenant, users=[user])
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        # 1. Flujo login -> 2FA consumo atómico y borrado simultáneo de preauth_idx
        login_res = await async_client.post(
            "/api/v1/auth/login",
            json={"tenant_slug": "sec16-isp", "email": "sec16@isp.test", "password": "ValidStrongPass123!"},
        )
        assert login_res.status_code == 200
        cid = login_res.json()["challenge_id"]
        preauth_key = f"rg:{tid}:preauth:{cid}"
        idx_key = f"rg:preauth_idx:{cid}"
        assert await fake_redis.exists(preauth_key) == 1
        assert await fake_redis.exists(idx_key) == 1

        # Enrolar desde el secreto temporal generado
        preauth_map = await fake_redis.hgetall(preauth_key)
        code = pyotp.TOTP(preauth_map["temp_totp_secret"]).now()
        verify_res = await async_client.post(
            "/api/v1/auth/2fa/verify",
            json={"challenge_id": cid, "totp_code": code},
        )
        assert verify_res.status_code == 200
        assert await fake_redis.exists(preauth_key) == 0
        assert await fake_redis.exists(idx_key) == 0
        assert await fake_redis.exists(f"rg:preauth_attempts:{cid}") == 0

        # Replay del mismo challenge_id -> 401
        replay_res = await async_client.post(
            "/api/v1/auth/2fa/verify",
            json={"challenge_id": cid, "totp_code": code},
        )
        assert replay_res.status_code == 401

        # 2. Contador de intentos > 5 destruye el challenge
        user.totp_enabled = False
        user.failed_login_attempts = 0
        user.is_locked = False
        login_res2 = await async_client.post(
            "/api/v1/auth/login",
            json={"tenant_slug": "sec16-isp", "email": "sec16@isp.test", "password": "ValidStrongPass123!"},
        )
        assert login_res2.status_code == 200
        cid2 = login_res2.json()["challenge_id"]
        await fake_redis.hset(f"rg:{tid}:preauth:{cid2}", "attempts", "5")
        cap_res = await async_client.post(
            "/api/v1/auth/2fa/verify",
            json={"challenge_id": cid2, "totp_code": "000000"},
        )
        assert cap_res.status_code == 401
        assert await fake_redis.exists(f"rg:{tid}:preauth:{cid2}") == 0
        assert await fake_redis.exists(f"rg:preauth_idx:{cid2}") == 0
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_session_closing_requires_authenticated_session(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
) -> None:
    res_anon = await async_client.post("/api/v1/auth/session-closing", json={"session_id": "any-sid"})
    assert res_anon.status_code == 401

    tid = uuid.uuid4()
    sid, headers = await _register_session(fake_redis, tid, uuid.uuid4(), SystemRoleEnum.TENANT_ADMIN, "grace_op")
    res_ok = await async_client.post(
        "/api/v1/auth/session-closing",
        json={"session_id": sid},
        headers={"Authorization": headers["Authorization"]},
    )
    assert res_ok.status_code == 202
    assert res_ok.json()["session_id"] == sid


@pytest.mark.asyncio
async def test_webfig_queues_and_batch_backups_http_endpoints(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
) -> None:
    tid = uuid.uuid4()
    rid = uuid.uuid4()
    uid = uuid.uuid4()
    db = _HardeningMockDb()
    app.dependency_overrides[get_tenant_db_session] = lambda: db
    mock_client = AsyncMock()
    mock_client.get.return_value = [{".id": "*Q1", "name": "q-client", "target": "10.0.0.2/32"}]
    mock_client.put.return_value = {"ret": "*Q2"}
    mock_client.patch.return_value = {}
    mock_client.delete.return_value = {}
    mock_client.post.return_value = {}
    mock_router = Router(id=rid, tenant_id=tid, display_name="Core-Q", api_base_url="https://198.51.100.3:443")

    try:
        _, admin_headers = await _register_session(fake_redis, tid, uid, SystemRoleEnum.TENANT_ADMIN, "queue_admin")
        _, ro_headers = await _register_session(fake_redis, tid, uuid.uuid4(), SystemRoleEnum.AUDITOR, "queue_auditor")

        with patch(
            "src.api.v1.webfig_queues.get_router_and_client", AsyncMock(return_value=(mock_router, mock_client))
        ):
            r_get = await async_client.get(f"/api/v1/routers/{rid}/webfig/queues/simple", headers=admin_headers)
            assert r_get.status_code == 200

            r_post = await async_client.post(
                f"/api/v1/routers/{rid}/webfig/queues/simple",
                json={"name": "q-vip", "target": "10.0.0.5/32", "max_limit": "100M/100M"},
                headers=admin_headers,
            )
            assert r_post.status_code == 201

            r_patch = await async_client.patch(
                f"/api/v1/routers/{rid}/webfig/queues/simple/*Q1",
                json={"max_limit": "200M/200M"},
                headers={**admin_headers, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert r_patch.status_code == 200

            r_move = await async_client.post(
                f"/api/v1/routers/{rid}/webfig/queues/simple/move",
                json={"numbers": "*Q1", "destination": "*0"},
                headers={**admin_headers, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert r_move.status_code == 200

            r_del = await async_client.delete(
                f"/api/v1/routers/{rid}/webfig/queues/simple/*Q1",
                headers={**admin_headers, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert r_del.status_code == 200

            r_tree_get = await async_client.get(f"/api/v1/routers/{rid}/webfig/queues/tree", headers=admin_headers)
            assert r_tree_get.status_code == 200

            r_tree_post = await async_client.post(
                f"/api/v1/routers/{rid}/webfig/queues/tree",
                json={"name": "qt-down", "parent": "global", "queue": "pcq-down"},
                headers={**admin_headers, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert r_tree_post.status_code == 201

            r_types = await async_client.get(f"/api/v1/routers/{rid}/webfig/queues/types", headers=admin_headers)
            assert r_types.status_code == 200

            r_ro_forbid = await async_client.post(
                f"/api/v1/routers/{rid}/webfig/queues/simple",
                json={"name": "q-ro", "target": "10.0.0.6/32", "max_limit": "10M/10M"},
                headers=ro_headers,
            )
            assert r_ro_forbid.status_code == 403

        # Batch backups endpoint
        rid_fail = uuid.uuid4()
        side_eff = [
            (
                mock_router,
                BackupTriggerResponse(
                    status="CREATED",
                    backup_id=uuid.uuid4(),
                    rsc_sha256_hash="a" * 64,
                    message="OK",
                ),
            ),
            HTTPException(status_code=404, detail="Router no encontrado"),
        ]
        with patch("src.api.v1.backups._execute_router_backup_core", AsyncMock(side_effect=side_eff)):
            r_batch = await async_client.post(
                "/api/v1/backups/batch-trigger",
                json={"router_ids": [str(rid), str(rid_fail)]},
                headers={**admin_headers, "Idempotency-Key": str(uuid.uuid4())},
            )
        assert r_batch.status_code == 200
        batch_data = r_batch.json()
        assert batch_data["total_requested"] == 2
        assert batch_data["created_count"] == 1
        assert batch_data["failed_count"] == 1

        r_batch_ro = await async_client.post(
            "/api/v1/backups/batch-trigger",
            json={"router_ids": [str(rid)]},
            headers={**ro_headers, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert r_batch_ro.status_code == 403
    finally:
        app.dependency_overrides.pop(get_tenant_db_session, None)


def test_hardening_helpers_csv_rsc_and_mcp_proxy_guards() -> None:
    # 1. Neutralización de fórmulas CSV
    assert _sanitize_csv_cell("=CMD|'/C calc'!A0") == "'=CMD|'/C calc'!A0"
    assert _sanitize_csv_cell("+1+1") == "'+1+1"
    assert _sanitize_csv_cell("-2+3") == "'-2+3"
    assert _sanitize_csv_cell("@SUM(A1:A2)") == "'@SUM(A1:A2)"
    assert _sanitize_csv_cell("normal_user") == "normal_user"

    # 2. Validación anti-inyección .rsc en target_ip
    assert _validate_target_ip_or_network("192.0.2.10") == ("192.0.2.10", "192.0.2.10/32")
    assert _validate_target_ip_or_network("192.0.2.0/24") == ("192.0.2.0", "192.0.2.0/24")
    with pytest.raises(HTTPException) as exc_rsc:
        _validate_target_ip_or_network('10.0.0.1"\n/system reboot')
    assert exc_rsc.value.status_code == 400

    # 3. MCP proxy fail-closed & CIDR validation
    assert _is_trusted_proxy_peer(None) is False
    assert _is_trusted_proxy_peer("testclient") is False
    assert _is_trusted_proxy_peer("127.0.0.1") is True
    _verify_ip_in_cidrs("203.0.113.10", ["not-a-cidr", "203.0.113.0/24"])
    with pytest.raises(HTTPException) as exc_cidr:
        _verify_ip_in_cidrs("198.51.100.1", ["invalid-cidr"])
    assert exc_cidr.value.status_code == 403


@pytest.mark.asyncio
async def test_deps_require_action_overrides_and_build_audit_actor() -> None:
    from unittest.mock import MagicMock

    from src.api.deps import (
        _load_role_and_user_overrides,
        _parse_json_str_map,
        build_audit_actor,
        require_action,
    )

    assert _parse_json_str_map(b'{"backups.trigger": "ALLOW"}') == {"backups.trigger": "ALLOW"}
    assert _parse_json_str_map(123) == {}

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    fake_redis = FakeAsyncRedis()
    await fake_redis.set(f"rg:{tid}:rbac:SUPPORT_L1", '{"backups.trigger": "ALLOW"}')

    fake_session = AsyncMock()
    fake_row = MagicMock()
    fake_row.__getitem__ = lambda _self, _idx: {"backups.trigger": "DENY"}
    fake_res = MagicMock()
    fake_res.fetchone.return_value = fake_row
    fake_session.execute.return_value = fake_res

    class _FakeCtx:
        async def __aenter__(self) -> Any:
            return fake_session

        async def __aexit__(self, *args: Any) -> None:
            return None

    fake_session_maker = MagicMock(return_value=_FakeCtx())
    mock_set_ctx = AsyncMock()

    with (
        patch("src.api.deps.get_redis_client", return_value=fake_redis),
        patch("src.db.session.async_session_maker", fake_session_maker),
        patch("src.db.session.set_tenant_context", mock_set_ctx),
    ):
        merged = await _load_role_and_user_overrides(str(tid), str(uid), "SUPPORT_L1")
        assert merged["backups.trigger"] == "DENY"
        mock_set_ctx.assert_awaited_once()

        checker = require_action("backups.trigger")
        with pytest.raises(HTTPException) as exc_deny:
            await checker(claims={"sub": str(uid), "tid": str(tid), "rol": "SUPPORT_L1"})
        assert exc_deny.value.status_code == 403

        with pytest.raises(HTTPException) as exc_bad_role:
            await checker(claims={"sub": str(uid), "tid": str(tid), "rol": "INVALID_ROLE"})
        assert exc_bad_role.value.status_code == 403

        ok_claims = await checker(claims={"sub": str(uid), "tid": str(tid), "rol": "SUPERADMIN_GLOBAL"})
        assert ok_claims["rol"] == "SUPERADMIN_GLOBAL"

    # Fail-closed 503 en mutaciones cuando Redis/DB falla al cargar overrides RBAC vs fallback GET
    broken_redis = MagicMock()
    broken_redis.get = AsyncMock(side_effect=RuntimeError("KeyDB down"))
    with patch("src.api.deps.get_redis_client", return_value=broken_redis):
        post_req = MagicMock()
        post_req.method = "POST"
        with pytest.raises(HTTPException) as exc_503:
            await require_action("REBOOT_SHUTDOWN")(
                request=post_req,
                claims={"sub": str(uid), "tid": str(tid), "rol": "SUPPORT_L1"},
            )
        assert exc_503.value.status_code == 503

        get_req = MagicMock()
        get_req.method = "GET"
        ok_get = await require_action("VIEW_OSM_MAP_NOC_CHARTS", allow_read_only=True)(
            request=get_req,
            claims={"sub": str(uid), "tid": str(tid), "rol": "NOC_MONITOR"},
        )
        assert ok_get["rol"] == "NOC_MONITOR"

    actor = build_audit_actor({"sub": str(uid), "tid": str(tid), "rol": "TENANT_ADMIN"})
    assert actor["actor_username"] == "operator"
    actor_named = build_audit_actor({"sub": str(uid), "tid": str(tid), "rol": "TENANT_ADMIN", "username": "alice"})
    assert actor_named["actor_username"] == "alice"


@pytest.mark.asyncio
async def test_deps_rbac_cold_start_fallback_rehydrates_keydb() -> None:
    """Verifica fallback a PostgreSQL TenantRbacRoleOverride ante reinicio en frío de KeyDB y rehidratación L2."""
    from unittest.mock import MagicMock

    from src.api.deps import _load_role_overrides_from_redis, require_action

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    cold_redis = FakeAsyncRedis()  # KeyDB recién reiniciado: sin clave rg:{tid}:rbac:SUPPORT_L2

    fake_session = AsyncMock()
    fake_res = MagicMock()
    fake_res.scalar_one_or_none.return_value = {"CRITICAL_NETWORK_ACTIONS": "DENY", "LIVE_DIAGNOSTICS": "ALLOW"}
    fake_session.execute.return_value = fake_res

    class _FakeDbCtx:
        async def __aenter__(self) -> Any:
            return fake_session

        async def __aexit__(self, *_args: Any) -> None:
            return None

    mock_set_ctx = AsyncMock()
    with (
        patch("src.api.deps.get_redis_client", return_value=cold_redis),
        patch("src.db.session.async_session_maker", lambda: _FakeDbCtx()),
        patch("src.db.session.set_tenant_context", mock_set_ctx),
    ):
        loaded = await _load_role_overrides_from_redis(str(tid), "SUPPORT_L2", fail_closed=True)
        assert loaded == {"CRITICAL_NETWORK_ACTIONS": "DENY", "LIVE_DIAGNOSTICS": "ALLOW"}
        mock_set_ctx.assert_awaited_once_with(fake_session, tid, is_superadmin=False)
        rehydrated_raw = await cold_redis.get(f"rg:{tid}:rbac:SUPPORT_L2")
        assert rehydrated_raw is not None
        assert json.loads(rehydrated_raw) == loaded

        # La segunda evaluación de require_action bloquea CRITICAL_NETWORK_ACTIONS por DENY rehidratado
        post_req = MagicMock()
        post_req.method = "POST"
        with pytest.raises(HTTPException) as exc_403:
            await require_action("CRITICAL_NETWORK_ACTIONS")(
                request=post_req,
                claims={"sub": str(uid), "tid": str(tid), "rol": "SUPPORT_L2"},
            )
        assert exc_403.value.status_code == 403


@pytest.mark.asyncio
async def test_telemetry_multiplexer_cve_matcher_and_ssrf_helpers() -> None:
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from src.core.ssrf import is_safe_smtp_target_async, verify_router_host_ssrf
    from src.services.cve_matcher import (
        _download_mikrotik_rss_safe,
        _download_nvd_safe,
        _format_rss_published_date,
        _parse_custom_json,
        _resolve_rss_severity_and_score,
        _sync_custom_feed_url,
        _truncate_desc,
    )
    from src.services.telemetry_multiplexer import normalize_health_payload

    assert normalize_health_payload({"temperature": 41}) == {"temperature": 41}
    assert normalize_health_payload("bad") == {}
    norm_list = normalize_health_payload(
        [
            {"name": "board-temperature", "value": 38},
            {"name": "cpu-temperature", "value": 45},
            {"name": "voltage", "value": 24.2},
            {"voltage": 24.1},
        ]
    )
    assert norm_list["temperature"] == 45
    assert norm_list["voltage"] == 24.2

    assert _resolve_rss_severity_and_score("unauthenticated remote exploit") == ("CRITICAL", 9.8)
    assert _resolve_rss_severity_and_score("minor memory leak") == ("HIGH", 7.5)
    assert _format_rss_published_date("2026-11-01") == "2026-01-01"
    assert _format_rss_published_date("") == "2026-10-20"
    assert _truncate_desc("<p>hello</p> " + "x" * 300, max_len=30).endswith("...")
    assert _parse_custom_json({"bad": True}, []) == []

    fake_http = AsyncMock()
    rss_body = (
        "<rss><channel><item><title>CVE-2026-77777</title>"
        "<description>Buffer overflow fixed in 7.25</description>"
        "<pubDate>2026-05-01</pubDate></item></channel></rss>"
    )
    fake_http.get.return_value = SimpleNamespace(status_code=200, text=rss_body, json=lambda: [])

    with patch("src.services.cve_matcher.is_safe_outbound_url_async", AsyncMock(return_value=False)):
        blocked = await _sync_custom_feed_url(fake_http, "http://127.0.0.1/feed.xml", {}, [])
        assert blocked == []
        _, ok_rss = await _download_mikrotik_rss_safe(fake_http, "http://127.0.0.1/rss.xml", {}, [])
        assert ok_rss is False

    with patch("src.services.cve_matcher.is_safe_outbound_url_async", AsyncMock(return_value=True)):
        parsed_rss = await _sync_custom_feed_url(fake_http, "https://example.com/rss.xml", {}, [])
        assert len(parsed_rss) == 1
        fake_http.get.return_value = SimpleNamespace(status_code=404, text="")
        assert await _sync_custom_feed_url(fake_http, "https://example.com/missing.json", {}, []) == []
        fake_http.get.return_value = SimpleNamespace(
            status_code=200, text='{"vulnerabilities": []}', json=lambda: {"vulnerabilities": []}
        )
        assert await _sync_custom_feed_url(fake_http, "https://example.com/nvd.json", {}, []) == []

    with patch("src.services.cve_matcher.fetch_nvd_cves", AsyncMock(return_value={"vulnerabilities": []})):
        _, ok_nvd, _ = await _download_nvd_safe(fake_http, [])
        assert ok_nvd is True

    verify_router_host_ssrf("198.51.100.10", resolve_dns=False)
    with pytest.raises(ValueError):
        verify_router_host_ssrf("::ffff:127.0.0.1", resolve_dns=False)
    assert await is_safe_smtp_target_async("localhost", 587, allow_localhost_fallback=True) is True
    assert await is_safe_smtp_target_async("127.0.0.1", 587) is False
    assert await is_safe_smtp_target_async("mail.example.com", 6379) is False

    # Coverage for MCP filtered topology, fleet CVE and docs search
    from datetime import UTC, datetime

    from src.api.v1.mcp import (
        _handle_check_fleet_cves,
        _handle_get_l2_topology,
        _handle_search_mikrotik_docs,
        _verify_mcp_router_permission,
        _verify_mcp_tenant_feature,
    )
    from src.schemas.topology_l2 import L2TopologyResponse, TopologyEdge, TopologyNode

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    r_allowed = uuid.uuid4()
    r_denied = uuid.uuid4()
    claims_limited = {"sub": str(uid), "tid": str(tid), "rol": "SUPPORT_L2", "has_all_routers_access": False}

    topo_resp = L2TopologyResponse(
        nodes=[
            TopologyNode(
                id=r_allowed,
                display_name="Core-A",
                ip_address="10.0.0.1",
            ),
            TopologyNode(
                id=r_denied,
                display_name="Edge-B",
                ip_address="10.0.0.2",
            ),
        ],
        edges=[
            TopologyEdge(
                id="e1",
                source_router_id=r_allowed,
                source_interface="ether1",
                target_router_id=r_denied,
                target_interface="ether1",
            )
        ],
        total_nodes=2,
        total_edges=1,
        timestamp=datetime.now(UTC),
    )
    mock_db = MagicMock()
    mock_db.execute = AsyncMock(return_value=_MockResult(items=[r_allowed]))
    with (
        patch("src.api.v1.mcp.get_cached_topology", AsyncMock(return_value=topo_resp)),
        patch("src.api.v1.mcp._load_allowed_mcp_router_ids", AsyncMock(return_value={r_allowed})),
    ):
        filtered_topo = await _handle_get_l2_topology(mock_db, tid, uid, claims_limited, {})
    assert filtered_topo["total_nodes"] == 0
    assert filtered_topo["total_edges"] == 0

    mock_db_empty = MagicMock()
    mock_db_empty.execute = AsyncMock(return_value=_MockResult(item=None, items=[]))
    with pytest.raises(HTTPException) as exc_perm_mcp:
        await _verify_mcp_router_permission(mock_db_empty, tid, uid, claims_limited, r_denied)
    assert exc_perm_mcp.value.status_code == 403

    t_no_bgp = Tenant(id=tid, slug="isp", name="ISP", status=TenantStatusEnum.ACTIVE, bgp_looking_glass_enabled=False)
    mock_db_feat = MagicMock()
    mock_db_feat.execute = AsyncMock(return_value=_MockResult(item=t_no_bgp))
    with pytest.raises(HTTPException) as exc_feat_mcp:
        await _verify_mcp_tenant_feature(mock_db_feat, tid, "rosgrid_query_bgp_looking_glass")
    assert exc_feat_mcp.value.status_code == 403

    router_obj = Router(
        id=r_allowed,
        tenant_id=tid,
        display_name="Core-A",
        api_base_url="https://198.51.100.5",
        api_port=443,
        ros_version="7.16.2",
        network_role=RouterNetworkRoleEnum.CORE,
        admin_state=RouterAdminStateEnum.PRODUCTION,
    )
    mock_db_cve = MagicMock()
    mock_db_cve.execute = AsyncMock(return_value=_MockResult(items=[router_obj]))
    cve_res = await _handle_check_fleet_cves(mock_db_cve, tid, uid, claims_limited, {})
    assert cve_res["total_evaluated_routers"] == 1

    docs_res = await _handle_search_mikrotik_docs(
        mock_db, tid, uid, claims_limited, {"query": "firewall", "max_results": 3}
    )
    assert docs_res["total_matches"] <= 3


@pytest.mark.asyncio
async def test_ws_metrics_users_and_safemode_extra_coverage() -> None:
    from unittest.mock import MagicMock

    from src.api.v1.users import (
        Reset2FARequest,
        _check_tenant_user_quota,
        _load_caller_for_admin_reset,
        _verify_self_2fa_reset,
    )
    from src.api.v1.websockets import _verify_ws_router_permission
    from src.main import _verify_metrics_scrape_token

    # 1. /metrics scrape token enforcement
    with (
        patch("src.main.settings.ROSGRID_PROMETHEUS_SCRAPE_TOKEN", ""),
        patch("src.main.settings.ROSGRID_ENV", "production"),
    ):
        with pytest.raises(HTTPException) as exc_no_cfg:
            _verify_metrics_scrape_token(authorization=None)
        assert exc_no_cfg.value.status_code == 401

    with patch("src.main.settings.ROSGRID_PROMETHEUS_SCRAPE_TOKEN", "secret-prom-token"):
        _verify_metrics_scrape_token(authorization="Bearer secret-prom-token")
        with pytest.raises(HTTPException) as exc_bad_hdr:
            _verify_metrics_scrape_token(authorization="Basic xxx")
        assert exc_bad_hdr.value.status_code == 401
        with pytest.raises(HTTPException) as exc_bad_tok:
            _verify_metrics_scrape_token(authorization="Bearer wrong")
        assert exc_bad_tok.value.status_code == 401

    # 2. WebSocket permission fail-closed ante fallo DB
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    rid = uuid.uuid4()

    class _FailingSessionCtx:
        async def __aenter__(self) -> Any:
            raise RuntimeError("DB down")

        async def __aexit__(self, *args: Any) -> None:
            return None

    with patch("src.api.v1.websockets.async_session_maker", return_value=_FailingSessionCtx()):
        with pytest.raises(PermissionError):
            await _verify_ws_router_permission({"tid": str(tid), "sub": str(uid), "rol": "SUPPORT_L2"}, rid)

    # 3. Reset 2FA self & admin loader branches
    u_self = User(
        id=uid,
        tenant_id=tid,
        username="self_u",
        email="self@example.com",
        full_name="Self User",
        password_hash=hash_password("ValidPassw0rd123!"),
        role=SystemRoleEnum.SUPPORT_L2,
        totp_enabled=True,
        is_active=True,
        is_locked=False,
    )
    db_u = _HardeningMockDb(users=[u_self])
    assert await _load_caller_for_admin_reset(db_u, uid) is u_self  # type: ignore[arg-type]

    with pytest.raises(HTTPException) as exc_missing:
        await _verify_self_2fa_reset(db_u, tid, uid, u_self, None)  # type: ignore[arg-type]
    assert exc_missing.value.status_code == 400

    with pytest.raises(HTTPException) as exc_wrong_pwd:
        await _verify_self_2fa_reset(db_u, tid, uid, u_self, Reset2FARequest(current_password="WrongPassword999"))  # type: ignore[arg-type]  # qa-secret-fixture-ok
    assert exc_wrong_pwd.value.status_code == 401

    await _verify_self_2fa_reset(db_u, tid, uid, u_self, Reset2FARequest(current_password="ValidPassw0rd123!"))  # type: ignore[arg-type]  # qa-secret-fixture-ok

    # 4. Vault client MissingRouterVaultError branch
    from src.mikrotik.vault_client import MissingRouterVaultError, create_client_from_vault

    r_no_vault = MagicMock(vault=None)
    with pytest.raises(MissingRouterVaultError):
        create_client_from_vault(r_no_vault, tid)

    # 5. Cuota max_users_quota en users.py
    t_full = Tenant(id=tid, slug="full", name="Full", status=TenantStatusEnum.ACTIVE, max_users_quota=1)
    db_quota = _HardeningMockDb(tenant=t_full, users=[u_self])
    with pytest.raises(HTTPException) as exc_quota:
        await _check_tenant_user_quota(db_quota, tid, t_full)  # type: ignore[arg-type]
    assert exc_quota.value.status_code == 403

    # 6. Normalización y validación de Safe Mode + core.audit actor fallback
    from src.mikrotik.safemode import execute_rollback_on_router, remove_deadmans_switch, verify_connectivity

    mock_mt = MagicMock()
    mock_mt.get = AsyncMock(side_effect=[None, {"name": "R1"}, []])
    mock_mt.patch = AsyncMock(return_value={})
    mock_mt.delete = AsyncMock(return_value={})
    mock_mt.put = AsyncMock(return_value={})
    mock_mt.post = AsyncMock(return_value={})

    assert await verify_connectivity(mock_mt, max_retries=2, retry_delay=0.0) is True
    assert await execute_rollback_on_router(mock_mt, "job-1", "/ip/address", "set", "*1", {"disabled": False}) is True
    assert await execute_rollback_on_router(mock_mt, "job-2", "/ip/address", "create", "*2", None) is True
    assert (
        await execute_rollback_on_router(mock_mt, "job-3", "/ip/address", "delete", "*3", {"address": "10.0.0.1/24"})
        is True
    )
    assert await remove_deadmans_switch(mock_mt, "job-1") is False


@pytest.mark.asyncio
async def test_cve_matcher_version_parsing_rss_and_nvd_sync(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cubre parseo de versiones RouterOS (alpha/beta/rc), RSS Anti-XXE y merge con NIST NVD v2.0."""
    from unittest.mock import MagicMock

    from src.schemas.cve import CveItem
    from src.services import cve_matcher

    assert cve_matcher.parse_ros_version(None) is None
    assert cve_matcher.parse_ros_version("not-a-version") is None
    assert cve_matcher.parse_ros_version("v7.16.2beta3") == (7, 16, 2, 1, 3)
    assert cve_matcher.parse_ros_version("7.17alpha1") == (7, 17, 0, 0, 1)
    assert cve_matcher.parse_ros_version("7.18rc2") == (7, 18, 0, 2, 2)

    assert cve_matcher.compare_ros_versions((7, 16, 0), "invalid-op", (7, 16, 0)) is False
    assert cve_matcher.is_version_affected(None, ">=7.0.0") is False
    assert cve_matcher.is_version_affected("7.16.2beta3", "invalid-clause") is False
    assert cve_matcher.is_version_affected("7.16.2beta3", ">=7.16.0,<7.16.3") is True
    assert cve_matcher._is_exclusively_legacy_ros("Affects RouterOS v6 only", "CVE-2020-1234") is True
    assert cve_matcher._is_exclusively_legacy_ros("RouterOS v7 fix", "CVE-2018-9999") is True

    with pytest.raises(ValueError, match="Anti-XXE"):
        cve_matcher._parse_mikrotik_rss("<!DOCTYPE foo><rss></rss>", [])

    rss_xml = (
        "<rss><channel><item>"
        "<title>RouterOS 7.16.3 security fix CVE-2025-44444</title>"
        "<description>Fixed in RouterOS 7.16.3 for &lt;b&gt;API&lt;/b&gt;.</description>"
        "<pubDate>Mon, 05 Jan 2026 10:00:00 +0000</pubDate>"
        "</item></channel></rss>"
    )
    existing = CveItem(
        cve_id="CVE-2025-11111",
        title="Aviso de seguridad MikroTik v7",
        cvss_score=9.1,
        severity="CRITICAL",
        affected_versions_expr=">=7.0.0,<7.16.3",
        fixed_in_version="7.16.3",
        description_es="Aviso inicial",
        remediation="Actualizar a 7.16.3",
        published_date="2026-01-01",
        source="MIKROTIK",
    )
    rss_items = cve_matcher._parse_mikrotik_rss(rss_xml, [existing])
    assert any(item.cve_id == "CVE-2025-11111" for item in rss_items)

    nvd_payload = {
        "vulnerabilities": [
            {
                "cve": {
                    "id": "CVE-2025-11111",
                    "published": "2026-01-02T12:00:00.000",
                    "descriptions": [{"lang": "en", "value": "Updated NVD RouterOS 7.16.2 detail"}],
                    "weaknesses": [{"description": [{"value": "CWE-287"}]}],
                    "metrics": {"cvssMetricV31": [{"cvssData": {"baseScore": 9.8, "baseSeverity": "CRITICAL"}}]},
                    "configurations": [
                        {
                            "nodes": [
                                {
                                    "cpeMatch": [
                                        {
                                            "criteria": "cpe:2.3:o:mikrotik:routeros:*:*:*:*:*:*:*:*",
                                            "versionStartIncluding": "7.10.0",
                                            "versionEndExcluding": "7.16.2",
                                        }
                                    ]
                                }
                            ]
                        }
                    ],
                }
            },
            {
                "cve": {
                    "id": "CVE-2025-22222",
                    "published": "invalid-date",
                    "descriptions": [{"lang": "es", "value": "Vulnerabilidad media en RouterOS 7.15"}],
                    "metrics": {"cvssMetricV30": [{"cvssData": {"baseScore": 5.5}}]},
                    "configurations": [
                        {
                            "nodes": [
                                {
                                    "cpeMatch": [
                                        {
                                            "criteria": "cpe:2.3:o:mikrotik:routeros:*:*:*:*:*:*:*:*",
                                            "versionStartExcluding": "7.14.0",
                                            "versionEndIncluding": "7.15.4",
                                        }
                                    ]
                                }
                            ]
                        }
                    ],
                }
            },
        ]
    }
    merged = cve_matcher._parse_nvd_response(nvd_payload, [existing])
    merged_map = {item.cve_id: item for item in merged}
    assert merged_map["CVE-2025-11111"].source == "BOTH"
    assert merged_map["CVE-2025-11111"].fixed_in_version == "7.16.2"
    assert merged_map["CVE-2025-22222"].severity == "MEDIUM"
    assert merged_map["CVE-2025-22222"].published_date == "2026-01-01"

    fleet = cve_matcher.evaluate_fleet_cves(
        [{"id": uuid.uuid4(), "display_name": "R-Core", "ros_version": "7.15.1"}],
        catalog=merged,
    )
    assert fleet.total_evaluated_routers == 1
    assert fleet.critical_routers_count == 1
    assert fleet.vulnerable_routers[0].recommended_target_version == "7.16.2"

    mock_http = MagicMock()
    mock_http.get = AsyncMock(
        return_value=MagicMock(status_code=200, json=MagicMock(return_value={"vulnerabilities": []}))
    )
    assert await cve_matcher.fetch_nvd_cves(mock_http, api_url="http://127.0.0.1/nvd") is None
    monkeypatch.setattr(cve_matcher, "is_safe_outbound_url_async", AsyncMock(return_value=True))
    res_nvd = await cve_matcher.fetch_nvd_cves(
        mock_http, api_url="https://services.nvd.nist.gov/rest/json/cves/2.0", api_key="k-1", results_per_page=10
    )
    assert res_nvd == {"vulnerabilities": []}


@pytest.mark.asyncio
async def test_notification_channels_crud_ssrf_and_summaries(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica cifrado AES-GCM, redacción de resúmenes, Anti-SSRF y ciclo CRUD con auditoría semántica."""
    from datetime import UTC, datetime

    from fastapi import HTTPException

    from src.api.v1 import notification_channels as nc_mod
    from src.models.operations import AlertChannelTypeEnum, NotificationChannel
    from src.schemas.notifications import (
        NotificationChannelCreateRequest,
        NotificationChannelUpdateRequest,
        NotificationTestRequest,
    )

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uid), "preferred_username": "noc_admin", "rol": "TENANT_ADMIN"}

    with pytest.raises(HTTPException) as exc_wh:
        await nc_mod._validate_channel_config_ssrf(
            AlertChannelTypeEnum.GENERIC_WEBHOOK, {"webhook_url": "http://127.0.0.1/hook"}
        )
    assert exc_wh.value.status_code == 400

    with pytest.raises(HTTPException) as exc_smtp:
        await nc_mod._validate_channel_config_ssrf(
            AlertChannelTypeEnum.SMTP_EMAIL, {"smtp_host": "127.0.0.1", "smtp_port": 25}
        )
    assert exc_smtp.value.status_code == 400

    from src.core.config import settings

    with patch.object(settings, "ROSGRID_OUTBOUND_ALLOWED_CIDRS", ""):
        with pytest.raises(HTTPException) as exc_priv_wh:
            await nc_mod._validate_channel_config_ssrf(
                AlertChannelTypeEnum.GENERIC_WEBHOOK, {"webhook_url": "http://172.18.0.5:8095/webhook"}
            )
        assert exc_priv_wh.value.status_code == 400

    with patch.object(settings, "ROSGRID_OUTBOUND_ALLOWED_CIDRS", "172.16.0.0/12"):
        await nc_mod._validate_channel_config_ssrf(
            AlertChannelTypeEnum.GENERIC_WEBHOOK, {"webhook_url": "http://172.18.0.5:8095/webhook"}
        )

    monkeypatch.setattr("src.core.ssrf.is_safe_outbound_url_async", AsyncMock(return_value=True))
    monkeypatch.setattr("src.core.ssrf.is_safe_smtp_target_async", AsyncMock(return_value=True))

    audit_events: list[dict[str, Any]] = []

    async def fake_audit_recorder(**kwargs: Any) -> None:
        audit_events.append(kwargs)

    monkeypatch.setattr(nc_mod, "write_audit_log", fake_audit_recorder)

    stored: dict[uuid.UUID, NotificationChannel] = {}

    class _FakeNcDb:
        def add(self, obj: NotificationChannel) -> None:
            now = datetime.now(UTC)
            obj.created_at = now
            obj.updated_at = now
            stored[obj.id] = obj

        async def get(self, model: type[Any], obj_id: uuid.UUID) -> NotificationChannel | None:
            if model is NotificationChannel:
                return stored.get(obj_id)
            return None

        async def execute(self, _stmt: Any) -> _MockResult:
            return _MockResult(items=list(stored.values()))

        async def delete(self, obj: NotificationChannel) -> None:
            stored.pop(obj.id, None)

        async def commit(self) -> None:
            return None

        async def refresh(self, obj: NotificationChannel) -> None:
            obj.updated_at = datetime.now(UTC)

    fake_db = _FakeNcDb()
    created = await nc_mod.create_channel(
        NotificationChannelCreateRequest(
            name="SMTP NOC",
            channel_type="SMTP_EMAIL",
            is_enabled=True,
            config={
                "smtp_host": "smtp.example.com",
                "smtp_port": 587,
                "smtp_user": "alerts@example.com",
                "smtp_password": "app-secret-password",
                "from_email": "alerts@example.com",
                "to_emails": "ops@example.com, net@example.com",
            },
            subscribed_events=["ROUTER_OFFLINE"],
        ),
        claims=claims,
        db=fake_db,  # type: ignore[arg-type]
    )
    assert created.config_summary["has_password"] is True
    assert created.config_summary["to_emails"] == ["ops@example.com", "net@example.com"]
    assert audit_events[-1]["event_action"] == "NOTIFICATION_CHANNEL_CREATED"
    assert audit_events[-1]["after_state"]["channel_type"] == "SMTP_EMAIL"

    listed = await nc_mod.list_channels(claims=claims, db=fake_db)  # type: ignore[arg-type]
    assert len(listed) == 1

    updated = await nc_mod.update_channel(
        created.id,
        NotificationChannelUpdateRequest(
            name="SMTP NOC Primary",
            is_enabled=False,
            subscribed_events=["LINK_DOWN"],
            config={"smtp_host": "smtp2.example.com", "smtp_port": 587},
        ),
        claims=claims,
        db=fake_db,  # type: ignore[arg-type]
    )
    assert updated.name == "SMTP NOC Primary"
    assert updated.config_summary["has_password"] is True
    assert audit_events[-1]["event_action"] == "NOTIFICATION_CHANNEL_UPDATED"

    tg_ch_id = uuid.uuid4()
    tg_ct, tg_iv, tg_tag = nc_mod._encrypt_channel_config(tid, tg_ch_id, {"chat_id": "-100123", "bot_token": "tok"})
    tg_rec = NotificationChannel(
        id=tg_ch_id,
        tenant_id=tid,
        name="TG NOC",
        channel_type=AlertChannelTypeEnum.TELEGRAM_BOT,
        is_enabled=True,
        config_ciphertext=tg_ct,
        config_iv=tg_iv,
        config_tag=tg_tag,
        subscribed_events=["*"],
    )
    assert nc_mod._build_safe_config_summary(tid, tg_rec) == {"chat_id": "-100123", "has_bot_token": True}
    wh_rec = NotificationChannel(
        id=tg_ch_id,
        tenant_id=tid,
        name="Broken Cipher",
        channel_type=AlertChannelTypeEnum.GENERIC_WEBHOOK,
        is_enabled=True,
        config_ciphertext=b"bad",
        config_iv=b"bad",
        config_tag=b"bad",
        subscribed_events=["*"],
    )
    assert nc_mod._build_safe_config_summary(tid, wh_rec) == {}

    stored[tg_ch_id] = tg_rec
    tg_rec.config_ciphertext, tg_rec.config_iv, tg_rec.config_tag = nc_mod._encrypt_channel_config(
        tid, tg_ch_id, {"chat_id": "-100123"}
    )
    test_res = await nc_mod.test_channel(
        tg_ch_id,
        NotificationTestRequest(),
        claims=claims,
        db=fake_db,  # type: ignore[arg-type]
    )
    assert test_res.status == "FAILED"
    assert "bot_token" in test_res.detail

    await nc_mod.delete_channel(created.id, claims=claims, db=fake_db)  # type: ignore[arg-type]
    assert audit_events[-1]["event_action"] == "NOTIFICATION_CHANNEL_DELETED"
    assert audit_events[-1]["before_state"]["name"] == "SMTP NOC Primary"


@pytest.mark.asyncio
async def test_notification_channels_webhook_ssrf_respects_outbound_allowed_cidrs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifica que notification_channels delega CIDRs privados a ROSGRID_OUTBOUND_ALLOWED_CIDRS."""
    from src.api.v1 import notification_channels as nc_mod
    from src.core.config import settings
    from src.models.operations import AlertChannelTypeEnum, NotificationChannel
    from src.schemas.notifications import NotificationTestRequest

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    ch_id = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uid), "preferred_username": "noc_admin", "rol": "TENANT_ADMIN"}
    ct, iv, tag = nc_mod._encrypt_channel_config(tid, ch_id, {"webhook_url": "http://172.18.0.5:8095/webhook"})
    wh_rec = NotificationChannel(
        id=ch_id,
        tenant_id=tid,
        name="E2E Webhook",
        channel_type=AlertChannelTypeEnum.GENERIC_WEBHOOK,
        is_enabled=True,
        config_ciphertext=ct,
        config_iv=iv,
        config_tag=tag,
        subscribed_events=["ALL"],
    )

    class _SingleChannelDb:
        async def get(self, model: type[Any], obj_id: uuid.UUID) -> NotificationChannel | None:
            if model is NotificationChannel and obj_id == ch_id:
                return wh_rec
            return None

    fake_db = _SingleChannelDb()
    dispatch_mock = AsyncMock()
    monkeypatch.setattr(nc_mod, "_dispatch_webhook", dispatch_mock)

    with patch.object(settings, "ROSGRID_OUTBOUND_ALLOWED_CIDRS", ""):
        res_blocked = await nc_mod.test_channel(
            ch_id,
            NotificationTestRequest(),
            claims=claims,
            db=fake_db,  # type: ignore[arg-type]
        )
        assert res_blocked.status == "FAILED"
        assert "Anti-SSRF" in res_blocked.detail
        dispatch_mock.assert_not_awaited()

    with patch.object(settings, "ROSGRID_OUTBOUND_ALLOWED_CIDRS", "172.16.0.0/12"):
        res_allowed = await nc_mod.test_channel(
            ch_id,
            NotificationTestRequest(),
            claims=claims,
            db=fake_db,  # type: ignore[arg-type]
        )
        assert res_allowed.status == "SUCCESS"
        dispatch_mock.assert_awaited_once()
        with pytest.raises(HTTPException) as exc_loopback:
            await nc_mod._validate_channel_config_ssrf(
                AlertChannelTypeEnum.GENERIC_WEBHOOK, {"webhook_url": "http://127.0.0.1:8095/webhook"}
            )
        assert exc_loopback.value.status_code == 400


@pytest.mark.asyncio
async def test_mcp_doc_topic_errors_and_platform_diagnostics(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cubre rutas de error en _handle_get_mikrotik_doc_topic y _handle_get_platform_diagnostics."""
    from unittest.mock import MagicMock

    from fastapi import HTTPException

    from src.api.v1 import mcp as mcp_mod

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    claims = {"tid": str(tid), "sub": str(uid), "rol": "TENANT_ADMIN", "has_all_routers_access": True}
    mock_db = MagicMock()

    with pytest.raises(HTTPException) as exc_trav:
        await mcp_mod._handle_get_mikrotik_doc_topic(mock_db, tid, uid, claims, {"doc_path_or_url": "../secret"})
    assert exc_trav.value.status_code == 400

    with pytest.raises(HTTPException) as exc_ext:
        await mcp_mod._handle_get_mikrotik_doc_topic(
            mock_db, tid, uid, claims, {"doc_path_or_url": "https://evil.test/docs/x"}
        )
    assert exc_ext.value.status_code == 400

    rest_doc = await mcp_mod._handle_get_mikrotik_doc_topic(
        mock_db, tid, uid, claims, {"doc_path_or_url": "/docs/cli-reference/rest-api.md"}
    )
    assert rest_doc["path"] == "/docs/cli-reference/rest-api.md"

    with pytest.raises(HTTPException) as exc_lvl:
        await mcp_mod._handle_get_platform_diagnostics(mock_db, tid, uid, claims, {"min_level": "DEBUG"})
    assert exc_lvl.value.status_code == 422

    monkeypatch.setattr(
        "src.services.diagnostics_and_siem.get_tenant_platform_diagnostics_summary",
        AsyncMock(return_value={"status": "HEALTHY", "tenant_id": str(tid), "events": []}),
    )
    diag = await mcp_mod._handle_get_platform_diagnostics(
        mock_db, tid, uid, claims, {"max_events": 100, "min_level": "ERROR"}
    )
    assert diag["status"] == "HEALTHY"


@pytest.mark.asyncio
async def test_websockets_cswsh_kill_switch_and_session_liveness(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cubre validación CSWSH en producción, clasificación SESSION_KILLED y revalidación periódica Redis."""
    import json
    from unittest.mock import MagicMock

    from fastapi import WebSocketDisconnect

    from src.api.v1 import websockets as ws_mod
    from src.core.config import settings

    def _make_ws(headers: dict[str, str] | None = None) -> MagicMock:
        ws = MagicMock()
        ws.headers = headers or {}
        ws.close = AsyncMock()
        ws.send_text = AsyncMock()
        return ws

    monkeypatch.setattr(settings, "ROSGRID_ENV", "production")
    monkeypatch.setattr(settings, "ROSGRID_CORS_ORIGINS", "https://noc.example.com")
    with pytest.raises(WebSocketDisconnect):
        await ws_mod._verify_ws_origin(_make_ws())

    with pytest.raises(WebSocketDisconnect):
        await ws_mod._verify_ws_origin(_make_ws({"origin": "https://evil.example.com"}))

    monkeypatch.setattr(settings, "ROSGRID_CORS_ORIGINS", "*")
    with pytest.raises(WebSocketDisconnect):
        await ws_mod._verify_ws_origin(_make_ws({"origin": "https://noc.example.com"}))

    with pytest.raises(WebSocketDisconnect):
        await ws_mod._verify_ws_origin(_make_ws({"origin": "https://evil.example.com", "host": "noc.example.com"}))

    await ws_mod._verify_ws_origin(_make_ws({"origin": "https://noc.example.com", "host": "noc.example.com"}))

    assert ws_mod._classify_session_kill_event({"event": "PING"}, "s1", "u1") == (False, False)
    assert ws_mod._classify_session_kill_event(
        {"event": "SESSION_KILLED", "payload": {"killed_by": "SUPERADMIN_TENANT_SWITCH"}}, "s1", "u1"
    ) == (True, False)
    assert ws_mod._classify_session_kill_event(
        {"event": "SESSION_KILLED", "payload": {"target_session_id": "s1"}}, "s1", "u1"
    ) == (True, True)
    assert ws_mod._classify_session_kill_event(
        {"event": "SESSION_KILLED", "payload": {"target_user_id": "u1"}}, "s1", "u1"
    ) == (True, True)
    assert ws_mod._classify_session_kill_event({"event": "SESSION_KILLED"}, "s1", "u1") == (True, False)

    ws_kill = _make_ws()
    keep = await ws_mod._handle_telemetry_msg(
        ws_kill, "events:1", json.dumps({"event": "SESSION_KILLED", "payload": {"target_session_id": "s1"}}), "s1", "u1"
    )
    assert keep is False
    ws_kill.close.assert_awaited_once()

    assert await ws_mod._handle_telemetry_msg(ws_kill, "events:1", "{bad-json", "s1", "u1") is True
    assert await ws_mod._handle_telemetry_msg(ws_kill, "telemetry:1", '{"rx":1}', "s1", "u1") is True
    ws_kill.send_text.assert_awaited_once_with('{"rx":1}')

    tid = uuid.uuid4()
    redis_dead = MagicMock()
    redis_dead.exists = AsyncMock(return_value=0)
    assert await ws_mod._poll_ws_iteration(ws_kill, redis_dead, tid, "s1", 1) is True
    assert await ws_mod._poll_ws_iteration(ws_kill, redis_dead, tid, "s1", 25) is False

    redis_err = MagicMock()
    redis_err.exists = AsyncMock(side_effect=RuntimeError("redis down"))
    assert await ws_mod._is_ws_session_alive(redis_err, tid, "s1") is False
    assert await ws_mod._is_ws_session_alive(object(), tid, "s1") is True

    class _FakeScalarResult:
        def __init__(self, value: object | None) -> None:
            self._value = value

        def scalar_one_or_none(self) -> object | None:
            return self._value

    class _FakePermSession:
        def __init__(self, shared_results: list[object | None]) -> None:
            self._results = shared_results

        async def __aenter__(self) -> "_FakePermSession":
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def execute(self, _stmt: Any) -> _FakeScalarResult:
            return _FakeScalarResult(self._results.pop(0) if self._results else None)

    uid = uuid.uuid4()
    rid = uuid.uuid4()
    q_missing: list[object | None] = [None]
    monkeypatch.setattr(ws_mod, "async_session_maker", lambda: _FakePermSession(q_missing))
    with pytest.raises(PermissionError):
        await ws_mod._verify_ws_router_permission(
            {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPPORT_L2.value}, rid
        )

    q_denied: list[object | None] = [rid, None]
    monkeypatch.setattr(ws_mod, "async_session_maker", lambda: _FakePermSession(q_denied))
    with pytest.raises(PermissionError):
        await ws_mod._verify_ws_router_permission(
            {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPPORT_L2.value}, rid
        )

    q_allowed: list[object | None] = [rid, object()]
    monkeypatch.setattr(ws_mod, "async_session_maker", lambda: _FakePermSession(q_allowed))
    await ws_mod._verify_ws_router_permission(
        {"tid": str(tid), "sub": str(uid), "rol": SystemRoleEnum.SUPPORT_L2.value}, rid
    )


def test_config_vault_key_validation_and_mikrotik_stream_der() -> None:
    """Cubre validación estricta Base64/32B de ROSGRID_MASTER_VAULT_KEY y pinning DER en streams."""
    import base64
    from unittest.mock import MagicMock

    import httpx

    from src.core.config import Settings
    from src.mikrotik.client import MikrotikApiError, MikrotikAuthFailedError, MikrotikRestClient
    from src.mikrotik.ssl_tofu import MikrotikSSLFingerprintMismatchError, compute_der_sha256_fingerprint

    s = Settings(ROSGRID_ENV="development")
    assert s.is_production is False
    assert s.ENVIRONMENT == "development"

    s.ROSGRID_MASTER_VAULT_KEY = "not!valid!base64!string!with!length!>=32"
    with pytest.raises(ValueError, match="Base64 válido"):
        s._validate_master_vault_key()

    s.ROSGRID_MASTER_VAULT_KEY = base64.b64encode(b"24-bytes-key-12345678901").decode()
    with pytest.raises(ValueError, match="exactamente 32 bytes"):
        s._validate_master_vault_key()

    der_bytes = b"sample-routeros-der-certificate"
    expected_fp = compute_der_sha256_fingerprint(der_bytes)
    mt = MikrotikRestClient(host="10.255.255.1", username="noc", use_ssl=True, ssl_pinned_fingerprint=expected_fp)

    ssl_obj = MagicMock()
    ssl_obj.getpeercert.return_value = der_bytes
    net_stream = MagicMock()
    net_stream.get_extra_info.return_value = ssl_obj
    resp_ok = MagicMock(extensions={"network_stream": net_stream})
    mt._verify_response_stream_der(resp_ok)

    mt_mismatch = MikrotikRestClient(
        host="10.255.255.1", username="noc", use_ssl=True, ssl_pinned_fingerprint="00" * 32
    )
    with pytest.raises(MikrotikSSLFingerprintMismatchError):
        mt_mismatch._verify_response_stream_der(resp_ok)

    resp_204 = httpx.Response(204)
    assert mt._parse_response_body(resp_204) is None
    resp_txt = httpx.Response(502, content=b"bad gateway")
    assert mt._parse_response_body(resp_txt) == "bad gateway"
    with pytest.raises(MikrotikAuthFailedError):
        mt._handle_error_status(httpx.Response(401, json={"detail": "denied"}))
    with pytest.raises(MikrotikApiError):
        mt._handle_error_status(httpx.Response(500, content=b"internal"))
