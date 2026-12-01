# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import hashlib
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import pyotp
import pytest
from httpx import AsyncClient

from src.core.crypto import encrypt_aes_gcm, hash_password
from src.db.session import get_db_session
from src.main import app
from src.models.core import SystemRoleEnum, Tenant, TenantStatusEnum, User
from tests.conftest import FakeAsyncRedis


class MockDbResult:
    def __init__(self, item: Any = None):
        self._item = item

    def scalar_one_or_none(self) -> Any:
        return self._item

    def scalar_one(self) -> Any:
        if self._item is None:
            raise ValueError("No item found")
        return self._item


class MockAsyncSession:
    def __init__(
        self,
        tenant: Tenant | None = None,
        user: User | None = None,
        users_count: int = 1,
        tenants_count: int = 1,
    ):
        self.tenant = tenant
        self.user = user
        self.users_count = users_count
        self.tenants_count = tenants_count
        self.committed = False
        self.added: list[Any] = []

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> MockDbResult:
        stmt_str = str(stmt).lower()
        if "from tenants" in stmt_str:
            return MockDbResult(self.tenant)
        if "from users" in stmt_str:
            return MockDbResult(self.user)
        return MockDbResult(None)

    async def scalar(self, stmt: Any, params: dict[str, Any] | None = None) -> Any:
        stmt_str = str(stmt).lower()
        if "count" in stmt_str:
            if "users" in stmt_str:
                return self.users_count
            if "tenants" in stmt_str:
                return self.tenants_count
        return 0

    def add(self, instance: Any) -> None:
        self.added.append(instance)
        if isinstance(instance, Tenant):
            self.tenant = instance
        elif isinstance(instance, User):
            self.user = instance

    async def flush(self) -> None:
        pass

    async def refresh(self, instance: Any) -> None:
        pass

    async def commit(self) -> None:
        self.committed = True

    async def rollback(self) -> None:
        pass


@pytest.fixture
def sample_tenant() -> Tenant:
    t = Tenant()
    t.id = uuid.uuid4()
    t.slug = "acme-corp"
    t.name = "Acme Corporation"
    t.status = TenantStatusEnum.ACTIVE
    return t


@pytest.fixture
def sample_user(sample_tenant: Tenant) -> User:
    u = User()
    u.id = uuid.uuid4()
    u.tenant_id = sample_tenant.id
    u.username = "netadmin"
    u.email = "admin@acme.com"
    u.full_name = "Network Admin"
    u.password_hash = hash_password("ValidPassword2026!")
    u.role = SystemRoleEnum.TENANT_ADMIN
    u.is_active = True
    u.is_locked = False
    u.failed_login_attempts = 0
    u.locked_until = None
    u.totp_enabled = False
    u.has_all_routers_access = True
    return u


@pytest.mark.asyncio
async def test_health_check_endpoint(async_client: AsyncClient) -> None:
    res = await async_client.get("/health")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "healthy"
    assert data["service"] == "rosgrid-api"


@pytest.mark.asyncio
async def test_health_check_endpoint_degraded(async_client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import AsyncMock

    from src.core.config import settings

    monkeypatch.setattr(settings, "ROSGRID_ENV", "production")
    mock_redis = AsyncMock()
    mock_redis.ping.side_effect = ConnectionError("Redis unreachable")
    monkeypatch.setattr("src.main.get_redis_client", lambda: mock_redis)

    res = await async_client.get("/health")
    assert res.status_code == 503
    data = res.json()
    assert data["status"] == "unhealthy"
    assert data["redis"] == "disconnected"


@pytest.mark.asyncio
async def test_login_unknown_tenant(async_client: AsyncClient) -> None:
    session = MockAsyncSession(tenant=None, user=None)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        res = await async_client.post(
            "/api/v1/auth/login",
            json={"tenant_slug": "unknown-org", "email": "a@a.com", "password": "pass"},
        )
        assert res.status_code == 401
        assert "Credenciales inválidas" in res.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_login_unknown_user(async_client: AsyncClient, sample_tenant: Tenant) -> None:
    session = MockAsyncSession(tenant=sample_tenant, user=None)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        res = await async_client.post(
            "/api/v1/auth/login",
            json={"tenant_slug": sample_tenant.slug, "email": "unknown@acme.com", "password": "pass"},
        )
        assert res.status_code == 401
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_login_account_locked(async_client: AsyncClient, sample_tenant: Tenant, sample_user: User) -> None:
    sample_user.is_locked = True
    sample_user.locked_until = datetime.fromtimestamp(time.time() + 600, UTC)

    session = MockAsyncSession(tenant=sample_tenant, user=sample_user)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        res = await async_client.post(
            "/api/v1/auth/login",
            json={"tenant_slug": sample_tenant.slug, "email": sample_user.email, "password": "pass"},
        )
        assert res.status_code == 423
        assert "Cuenta bloqueada" in res.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_login_failed_attempts_boundary_4_and_5(
    async_client: AsyncClient, sample_tenant: Tenant, sample_user: User
) -> None:
    # DISA STIG V-222432: Límite de 3 intentos fallidos consecutivos en 15 minutos
    sample_user.failed_login_attempts = 1
    session = MockAsyncSession(tenant=sample_tenant, user=sample_user)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        res = await async_client.post(
            "/api/v1/auth/login",
            json={"tenant_slug": sample_tenant.slug, "email": sample_user.email, "password": "BadPassword!"},
        )
        assert res.status_code == 401
        assert sample_user.failed_login_attempts == 2
        assert not sample_user.is_locked

        # Intento 3 (Límite exacto de bloqueo DISA STIG V-222432: >= 3)
        res2 = await async_client.post(
            "/api/v1/auth/login",
            json={"tenant_slug": sample_tenant.slug, "email": sample_user.email, "password": "BadPassword!"},
        )
        assert res2.status_code == 401
        assert sample_user.failed_login_attempts == 3
        assert bool(sample_user.is_locked) is True
        assert sample_user.locked_until is not None
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_login_success_triggers_enroll_2fa(
    async_client: AsyncClient, sample_tenant: Tenant, sample_user: User, fake_redis: FakeAsyncRedis
) -> None:
    sample_user.totp_enabled = False
    session = MockAsyncSession(tenant=sample_tenant, user=sample_user)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        res = await async_client.post(
            "/api/v1/auth/login",
            json={"tenant_slug": sample_tenant.slug, "email": sample_user.email, "password": "ValidPassword2026!"},
        )
        assert res.status_code == 200
        data = res.json()
        assert data["next_step"] == "ENROLL_2FA_REQUIRED"
        assert data["totp_provisioning_uri"] is not None
        assert "otpauth://" in data["totp_provisioning_uri"]

        # Verificar que el pre-auth challenge fue guardado en Redis
        challenge_id = data["challenge_id"]
        preauth = await fake_redis.hgetall(f"rg:{sample_tenant.id}:preauth:{challenge_id}")
        assert preauth["user_id"] == str(sample_user.id)
        assert preauth["status"] == "ENROLL_2FA_REQUIRED"
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_login_success_triggers_verify_2fa(
    async_client: AsyncClient, sample_tenant: Tenant, sample_user: User, fake_redis: FakeAsyncRedis
) -> None:
    sample_user.totp_enabled = True
    sample_user.totp_secret_ciphertext = b"encrypted_secret_data"
    session = MockAsyncSession(tenant=sample_tenant, user=sample_user)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        res = await async_client.post(
            "/api/v1/auth/login",
            json={"tenant_slug": sample_tenant.slug, "email": sample_user.email, "password": "ValidPassword2026!"},
        )
        assert res.status_code == 200
        data = res.json()
        assert data["next_step"] == "VERIFY_2FA_TOTP"
        assert data["totp_provisioning_uri"] is None

        # Verify challenge in Redis
        challenge_id = data["challenge_id"]
        preauth = await fake_redis.hgetall(f"rg:{sample_tenant.id}:preauth:{challenge_id}")
        assert preauth["user_id"] == str(sample_user.id)
        assert preauth["status"] == "VERIFY_2FA_TOTP"
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_verify_2fa_enrollment_lifecycle(
    async_client: AsyncClient, sample_tenant: Tenant, sample_user: User, fake_redis: FakeAsyncRedis
) -> None:
    session = MockAsyncSession(tenant=sample_tenant, user=sample_user)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        # 1. Simular preauth en Redis para enrolamiento
        challenge_id = "test-challenge-1"
        secret = pyotp.random_base32()
        preauth_key = f"rg:{sample_tenant.id}:preauth:{challenge_id}"
        await fake_redis.hset(
            preauth_key,
            mapping={
                "user_id": str(sample_user.id),
                "tenant_id": str(sample_tenant.id),
                "tenant_slug": sample_tenant.slug,
                "status": "ENROLL_2FA_REQUIRED",
                "temp_totp_secret": secret,
            },
        )

        # 2. Código TOTP erróneo -> 401
        bad_res = await async_client.post(
            "/api/v1/auth/2fa/verify",
            json={"challenge_id": challenge_id, "totp_code": "000000"},
        )
        assert bad_res.status_code == 401

        # 3. Código TOTP correcto -> 200, guarda secreto cifrado con AES-GCM
        valid_code = pyotp.TOTP(secret).now()
        good_res = await async_client.post(
            "/api/v1/auth/2fa/verify",
            json={"challenge_id": challenge_id, "totp_code": valid_code},
        )
        assert good_res.status_code == 200
        data = good_res.json()
        assert "session_id" in data
        assert data["user"]["email"] == sample_user.email
        assert sample_user.totp_enabled is True
        assert sample_user.totp_secret_ciphertext is not None
        assert sample_user.totp_secret_iv is not None
        assert sample_user.totp_secret_tag is not None

        # Cookies deben haberse establecido en la respuesta
        cookies = good_res.cookies
        assert "rg_at" in cookies or "__Host-rg_at" in cookies
        assert "rg_csrf" in cookies
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_verify_2fa_verification_lifecycle(
    async_client: AsyncClient, sample_tenant: Tenant, sample_user: User, fake_redis: FakeAsyncRedis
) -> None:
    # Configurar usuario con 2FA ya activo y secreto cifrado en la BD
    raw_secret = pyotp.random_base32()
    aad = f"{sample_tenant.id}:{sample_user.id}".encode()
    ct, iv, tag = encrypt_aes_gcm(raw_secret.encode("utf-8"), aad)
    sample_user.totp_enabled = True
    sample_user.totp_secret_ciphertext = ct
    sample_user.totp_secret_iv = iv
    sample_user.totp_secret_tag = tag

    session = MockAsyncSession(tenant=sample_tenant, user=sample_user)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        challenge_id = "test-challenge-verify"
        preauth_key = f"rg:{sample_tenant.id}:preauth:{challenge_id}"
        await fake_redis.hset(
            preauth_key,
            mapping={
                "user_id": str(sample_user.id),
                "tenant_id": str(sample_tenant.id),
                "tenant_slug": sample_tenant.slug,
                "status": "VERIFY_2FA_TOTP",
            },
        )

        valid_code = pyotp.TOTP(raw_secret).now()
        res = await async_client.post(
            "/api/v1/auth/2fa/verify",
            json={"challenge_id": challenge_id, "totp_code": valid_code},
        )
        assert res.status_code == 200
        assert res.json()["user"]["username"] == sample_user.username
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_verify_2fa_with_recovery_code(
    async_client: AsyncClient, sample_tenant: Tenant, sample_user: User, fake_redis: FakeAsyncRedis
) -> None:
    raw_secret = pyotp.random_base32()
    aad = f"{sample_tenant.id}:{sample_user.id}".encode()
    ct, iv, tag = encrypt_aes_gcm(raw_secret.encode("utf-8"), aad)
    backup_code = "8BB8B5C7"
    backup_hash = hashlib.sha256(backup_code.encode("utf-8")).hexdigest()

    sample_user.totp_enabled = True
    sample_user.totp_secret_ciphertext = ct
    sample_user.totp_secret_iv = iv
    sample_user.totp_secret_tag = tag
    sample_user.totp_recovery_codes_hashes = [backup_hash]

    session = MockAsyncSession(tenant=sample_tenant, user=sample_user)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        challenge_id = "test-challenge-recovery"
        preauth_key = f"rg:{sample_tenant.id}:preauth:{challenge_id}"
        await fake_redis.hset(
            preauth_key,
            mapping={
                "user_id": str(sample_user.id),
                "tenant_id": str(sample_tenant.id),
                "tenant_slug": sample_tenant.slug,
                "status": "VERIFY_2FA_TOTP",
            },
        )

        res = await async_client.post(
            "/api/v1/auth/2fa/verify",
            json={"challenge_id": challenge_id, "totp_code": backup_code.lower()},
        )
        assert res.status_code == 200
        assert res.json()["user"]["username"] == sample_user.username
        # El código de emergencia debe haber sido consumido
        assert backup_hash not in sample_user.totp_recovery_codes_hashes
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_auth_me_and_users_me_alias(
    async_client: AsyncClient, sample_tenant: Tenant, sample_user: User, fake_redis: FakeAsyncRedis
) -> None:
    session_id = "sess-me-123"
    sess_key = f"rg:{sample_tenant.id}:sess:{session_id}"
    await fake_redis.hset(
        sess_key,
        mapping={
            "session_id": session_id,
            "user_id": str(sample_user.id),
            "username": sample_user.username,
            "role": sample_user.role.value,
        },
    )

    from src.api.v1.auth import create_jwt_access_token

    token = create_jwt_access_token(
        str(sample_user.id),
        str(sample_tenant.id),
        sample_tenant.slug,
        session_id,
        sample_user.role.value,
        True,
    )

    headers = {"Authorization": f"Bearer {token}"}

    # Probar /api/v1/auth/me
    res_me = await async_client.get("/api/v1/auth/me", headers=headers)
    assert res_me.status_code == 200
    assert res_me.json()["sub"] == str(sample_user.id)

    # Probar alias /users/me para compatibilidad con Karate Labs
    res_alias = await async_client.get("/users/me", headers=headers)
    assert res_alias.status_code == 200
    assert res_alias.json()["sub"] == str(sample_user.id)


@pytest.mark.asyncio
async def test_auth_logout(
    async_client: AsyncClient, sample_tenant: Tenant, sample_user: User, fake_redis: FakeAsyncRedis
) -> None:
    session_id = "sess-logout-123"
    sess_key = f"rg:{sample_tenant.id}:sess:{session_id}"
    await fake_redis.hset(
        sess_key,
        mapping={
            "session_id": session_id,
            "user_id": str(sample_user.id),
            "username": sample_user.username,
            "role": sample_user.role.value,
        },
    )

    from src.api.v1.auth import create_jwt_access_token

    token = create_jwt_access_token(
        str(sample_user.id),
        str(sample_tenant.id),
        sample_tenant.slug,
        session_id,
        sample_user.role.value,
        True,
    )

    headers = {"Authorization": f"Bearer {token}"}
    res = await async_client.post("/api/v1/auth/logout", headers=headers)
    assert res.status_code == 204
    assert res.headers.get("Clear-Site-Data") == '"cache", "cookies", "storage"'

    # Sesión eliminada de Redis
    assert await fake_redis.hgetall(sess_key) == {}


@pytest.mark.asyncio
async def test_refresh_token_missing_cookies(async_client: AsyncClient) -> None:
    res = await async_client.post("/api/v1/auth/refresh")
    assert res.status_code == 401
    assert "Cookie de Refresh Token ausente" in res.json()["detail"]


@pytest.mark.asyncio
async def test_refresh_token_success_and_reuse(
    async_client: AsyncClient,
    sample_tenant: Tenant,
    sample_user: User,
    fake_redis: FakeAsyncRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.api.v1.auth import create_jwt_access_token
    from src.core.config import settings
    from src.redis_layer.sessions import create_session

    session_id, _family_id, initial_rt = await create_session(
        str(sample_tenant.id),
        str(sample_user.id),
        sample_user.username,
        sample_user.full_name,
        sample_user.role.value,
        "127.0.0.1",
        "TestAgent",
    )
    at = create_jwt_access_token(
        str(sample_user.id),
        str(sample_tenant.id),
        sample_tenant.slug,
        session_id,
        sample_user.role.value,
        True,
    )
    from src.core.csrf import generate_csrf_token

    cookies = {"rg_rt": initial_rt, "rg_at": at}
    async_client.cookies.update(cookies)
    # Sin X-CSRF-Token o desde cross-site debe ser rechazado con 403 (Hardening Spec 117)
    res_no_csrf = await async_client.post("/api/v1/auth/refresh")
    assert res_no_csrf.status_code == 403

    csrf_token = generate_csrf_token(session_id, str(sample_tenant.id))
    csrf_headers = {"X-CSRF-Token": csrf_token}
    res_cross_site = await async_client.post(
        "/api/v1/auth/refresh",
        headers={**csrf_headers, "Sec-Fetch-Site": "cross-site"},
    )
    assert res_cross_site.status_code == 403

    session = MockAsyncSession(tenant=sample_tenant, user=sample_user)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        res = await async_client.post("/api/v1/auth/refresh", headers=csrf_headers)
        assert res.status_code == 200
        assert res.json()["status"] == "refreshed"
        assert "user" in res.json()

        # Concurrent retry within grace period succeeds without killing session
        async_client.cookies.update(cookies)
        res_grace = await async_client.post("/api/v1/auth/refresh", headers=csrf_headers)
        assert res_grace.status_code == 200
        assert res_grace.json()["status"] == "refreshed"

        # Reuse attack: reutilizar el token anterior fuera del período de gracia (grace_period = 0)
        monkeypatch.setattr(settings, "ROSGRID_REFRESH_TOKEN_GRACE_PERIOD_SECONDS", 0)
        async_client.cookies.update(cookies)
        res_reuse = await async_client.post("/api/v1/auth/refresh", headers=csrf_headers)
        assert res_reuse.status_code == 401
        assert "Fallo de rotación" in res_reuse.json()["detail"]
        assert session.committed is True
        audit_events = [x for x in session.added if hasattr(x, "event_action")]
        assert any(e.event_action == "REFRESH_TOKEN_REUSE_DETECTED" and e.status_code == 401 for e in audit_events)
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_verify_2fa_invalid_scenarios(async_client: AsyncClient, fake_redis: FakeAsyncRedis) -> None:
    res = await async_client.post(
        "/api/v1/auth/2fa/verify",
        json={"challenge_id": "non-existent-challenge", "totp_code": "123456"},
    )
    assert res.status_code == 401
    assert "inválido o expirado" in res.json()["detail"]


@pytest.mark.asyncio
async def test_auth_deps_failure_scenarios(async_client: AsyncClient) -> None:
    # 1. Sin token
    res = await async_client.get("/users/me")
    assert res.status_code == 401

    # 2. Token inválido
    res_inv = await async_client.get("/users/me", headers={"Authorization": "Bearer not-a-valid-jwt"})
    assert res_inv.status_code == 401


@pytest.mark.asyncio
async def test_bootstrap_status_and_init(async_client: AsyncClient) -> None:
    session = MockAsyncSession(users_count=1, tenants_count=1)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        # 1. Con usuarios existentes, bootstrap-status reporta is_bootstrapped: True
        res = await async_client.get("/api/v1/auth/bootstrap-status")
        assert res.status_code == 200
        assert res.json()["is_bootstrapped"] is True

        # 2. Si ya hay usuarios, POST /api/v1/auth/bootstrap es rechazado con 403
        payload = {
            "tenant_name": "Nuevo Tenant",
            "tenant_slug": "nuevo-tenant",
            "admin_username": "newadmin",
            "admin_email": "newadmin@test.com",
            "admin_password": "ClaveSegura123!",
            "admin_full_name": "New Admin",
        }
        res_boot = await async_client.post("/api/v1/auth/bootstrap", json=payload)
        assert res_boot.status_code == 403
        assert "ya ha sido inicializado" in res_boot.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_bootstrap_init_success(async_client: AsyncClient) -> None:
    session = MockAsyncSession(users_count=0, tenants_count=0)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        # 1. Estado debe ser false
        res_status = await async_client.get("/api/v1/auth/bootstrap-status")
        assert res_status.status_code == 200
        assert res_status.json()["is_bootstrapped"] is False

        # 2. Ejecutar bootstrap inicial
        payload = {
            "tenant_name": "ISP Principal",
            "tenant_slug": "master",
            "admin_username": "superadmin",
            "admin_email": "superadmin@rosgrid.net",
            "admin_password": "ClaveSegura1234!",
            "admin_full_name": "Super Administrador",
        }
        res_init = await async_client.post("/api/v1/auth/bootstrap", json=payload)
        assert res_init.status_code == 201
        data = res_init.json()
        assert data["status"] == "success"
        assert data["tenant_slug"] == "master"
        assert data["admin_username"] == "superadmin"
        assert len(data["totp_secret"]) > 0
        assert len(data["backup_codes"]) == 8
        assert len(data["challenge_id"]) > 0

        # 2.5. Confirmar enrolamiento 2FA inmediatamente con el challenge_id devuelto por bootstrap
        valid_totp = pyotp.TOTP(data["totp_secret"]).now()
        res_confirm = await async_client.post(
            "/api/v1/auth/2fa/confirm-enrollment",
            json={"challenge_id": data["challenge_id"], "totp_code": valid_totp},
        )
        assert res_confirm.status_code == 200
        confirm_data = res_confirm.json()
        assert confirm_data["user"]["username"] == "superadmin"
        assert confirm_data["user"]["role"] == "SUPERADMIN_GLOBAL"
        assert len(confirm_data["csrf_token"]) > 0
        async_client.cookies.clear()

        # 3. Simular que ahora hay usuarios
        session.users_count = 1
        res_retry = await async_client.post("/api/v1/auth/bootstrap", json=payload)
        assert res_retry.status_code == 403
    finally:
        app.dependency_overrides.pop(get_db_session, None)

    # 4. Esquema no Bearer
    res_bad = await async_client.get("/users/me", headers={"Authorization": "Basic 12345"})
    assert res_bad.status_code == 401


@pytest.mark.asyncio
async def test_register_user_success_with_single_tenant_fallback(
    async_client: AsyncClient,
    sample_tenant: Tenant,
) -> None:
    session = MockAsyncSession(tenant=sample_tenant, user=None, users_count=1, tenants_count=1)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        payload = {
            "tenant_slug": "different-slug",  # Diferente slug, debe resolver a single tenant
            "username": "nuevo_operador",
            "email": "operador@test.com",
            "full_name": "Nuevo Operador",
            "password": "StigPassword123!#",
        }
        headers = {"Idempotency-Key": str(uuid.uuid4())}
        res = await async_client.post("/api/v1/auth/register", json=payload, headers=headers)
        assert res.status_code == 201
        data = res.json()
        assert data["status"] == "PENDING_APPROVAL"
        assert data["username"] == "nuevo_operador"
        assert data["is_active"] is False
        assert len(session.added) == 2
        audit_events = [x for x in session.added if hasattr(x, "event_action")]
        assert len(audit_events) == 1
        assert audit_events[0].event_action == "USER_REGISTERED_PENDING_APPROVAL"
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_register_user_multi_tenant_not_found(async_client: AsyncClient) -> None:
    session = MockAsyncSession(tenant=None, user=None, users_count=5, tenants_count=3)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        payload = {
            "tenant_slug": "inexistente",
            "username": "operador_fail",
            "email": "fail@test.com",
            "full_name": "Operador Fail",
            "password": "StigPassword123!#",
        }
        headers = {"Idempotency-Key": str(uuid.uuid4())}
        res = await async_client.post("/api/v1/auth/register", json=payload, headers=headers)
        assert res.status_code == 404
        assert "no existe en RoSGrid" in res.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_register_user_disabled(
    async_client: AsyncClient,
    sample_tenant: Tenant,
    fake_redis: FakeAsyncRedis,
) -> None:
    session = MockAsyncSession(tenant=sample_tenant, user=None, users_count=1, tenants_count=1)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        await fake_redis.set("rg:config:public_registration_enabled", "0")
        payload = {
            "tenant_slug": sample_tenant.slug,
            "username": "operador_off",
            "email": "off@test.com",
            "full_name": "Operador Off",
            "password": "StigPassword123!#",
        }
        headers = {"Idempotency-Key": str(uuid.uuid4())}
        res = await async_client.post("/api/v1/auth/register", json=payload, headers=headers)
        assert res.status_code == 403
        assert "deshabilitado" in res.json()["detail"]
    finally:
        await fake_redis.delete("rg:config:public_registration_enabled")
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_login_failure_writes_audit_log_user_not_found(async_client: AsyncClient, sample_tenant: Tenant) -> None:
    session = MockAsyncSession(tenant=sample_tenant, user=None)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        res = await async_client.post(
            "/api/v1/auth/login",
            json={"tenant_slug": sample_tenant.slug, "email": "nonexistent@acme.com", "password": "pass"},
        )
        assert res.status_code == 401
        audit_events = [x for x in session.added if hasattr(x, "event_action")]
        assert len(audit_events) >= 1
        assert any(e.event_action == "LOGIN_FAILED_USER_NOT_FOUND" for e in audit_events)
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_login_failure_writes_audit_log_invalid_password(
    async_client: AsyncClient, sample_tenant: Tenant, sample_user: User
) -> None:
    session = MockAsyncSession(tenant=sample_tenant, user=sample_user)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        res = await async_client.post(
            "/api/v1/auth/login",
            json={"tenant_slug": sample_tenant.slug, "email": sample_user.email, "password": "WrongPassword!"},
        )
        assert res.status_code == 401
        audit_events = [x for x in session.added if hasattr(x, "event_action")]
        assert len(audit_events) >= 1
        assert any(e.event_action == "LOGIN_FAILED_INVALID_PASSWORD" for e in audit_events)
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_login_failure_writes_audit_log_account_locked(
    async_client: AsyncClient, sample_tenant: Tenant, sample_user: User
) -> None:
    sample_user.is_locked = True
    sample_user.locked_until = datetime.fromtimestamp(time.time() + 600, UTC)

    session = MockAsyncSession(tenant=sample_tenant, user=sample_user)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        res = await async_client.post(
            "/api/v1/auth/login",
            json={"tenant_slug": sample_tenant.slug, "email": sample_user.email, "password": "AnyPassword!"},
        )
        assert res.status_code == 423
        audit_events = [x for x in session.added if hasattr(x, "event_action")]
        assert any(e.event_action == "LOGIN_FAILED_ACCOUNT_LOCKED" for e in audit_events)
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_verify_2fa_failure_writes_audit_log(
    async_client: AsyncClient, sample_tenant: Tenant, sample_user: User, fake_redis: FakeAsyncRedis
) -> None:
    session = MockAsyncSession(tenant=sample_tenant, user=sample_user)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        challenge_id = "test-challenge-audit-fail"
        secret = pyotp.random_base32()
        preauth_key = f"rg:{sample_tenant.id}:preauth:{challenge_id}"
        await fake_redis.hset(
            preauth_key,
            mapping={
                "user_id": str(sample_user.id),
                "tenant_id": str(sample_tenant.id),
                "tenant_slug": sample_tenant.slug,
                "status": "ENROLL_2FA_REQUIRED",
                "temp_totp_secret": secret,
            },
        )
        res = await async_client.post(
            "/api/v1/auth/2fa/verify",
            json={"challenge_id": challenge_id, "totp_code": "000000"},
        )
        assert res.status_code == 401
        audit_events = [x for x in session.added if hasattr(x, "event_action")]
        assert any(e.event_action == "2FA_VERIFICATION_FAILED" for e in audit_events)
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_register_and_login_reject_mass_assignment(
    async_client: AsyncClient, sample_tenant: Tenant, sample_user: User
) -> None:
    session = MockAsyncSession(tenant=sample_tenant, user=sample_user)
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        # Intento de inyectar role y activar cuenta en /register
        res_reg = await async_client.post(
            "/api/v1/auth/register",
            json={
                "tenant_slug": sample_tenant.slug,
                "username": "attacker",
                "email": "attacker@example.com",
                "full_name": "Attacker Account",
                "password": "Password123!",
                "role": "SUPERADMIN_GLOBAL",
                "is_active": True,
            },
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        assert res_reg.status_code == 422
        assert "extra_forbidden" in str(res_reg.json())

        # Intento de inyectar parámetros no autorizados en /login
        res_login = await async_client.post(
            "/api/v1/auth/login",
            json={
                "tenant_slug": sample_tenant.slug,
                "email": sample_user.email,
                "password": "SecretPassword123!",
                "injected_param": "malicious_payload",
            },
        )
        assert res_login.status_code == 422
        assert "extra_forbidden" in str(res_login.json())
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_log_login_event_executes_rollback_when_commit_fails(sample_tenant: Tenant) -> None:
    """Verifica que _log_login_event ejecuta db.rollback() si falla la escritura/commit de auditoría."""
    from unittest.mock import AsyncMock, MagicMock

    from src.api.v1.auth import _log_login_event

    failing_db = AsyncMock()
    failing_db.add = MagicMock()
    failing_exec = MagicMock()
    failing_exec.scalar_one_or_none.return_value = None
    failing_db.execute.return_value = failing_exec
    failing_db.commit = AsyncMock(side_effect=RuntimeError("simulated DB failure"))
    failing_db.rollback = AsyncMock()

    res = await _log_login_event(
        db=failing_db,
        tenant_id=sample_tenant.id,
        actor_username="netadmin",
        actor_role=SystemRoleEnum.TENANT_ADMIN,
        event_action="LOGIN_SUCCESS",
        status_code=200,
    )
    assert res is None
    assert failing_db.add.call_count == 1
    added_entry = failing_db.add.call_args.args[0]
    assert added_entry.event_action == "LOGIN_SUCCESS"
    assert added_entry.actor_username == "netadmin"
    assert failing_db.rollback.await_count == 1


@pytest.mark.asyncio
async def test_refresh_token_rejects_missing_and_non_uuid_claims_with_401(
    async_client: AsyncClient,
    fake_redis: FakeAsyncRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifica 401 sin 500 en /auth/refresh ante claims faltantes, UUID inválido y REUSE_DETECTED con tid no-UUID."""
    import jwt as pyjwt

    from src.core.audit import _ZERO_TENANT_UUID
    from src.core.config import settings
    from src.core.csrf import generate_csrf_token
    from src.redis_layer.sessions import create_session

    # 1. Missing required claim (sid absent) -> 401
    token_missing_sid = pyjwt.encode(
        {"tid": str(uuid.uuid4()), "sub": str(uuid.uuid4()), "rol": "TENANT_ADMIN", "iat": time.time()},
        settings.ROSGRID_JWT_SECRET_KEY,
        algorithm="HS256",
    )
    async_client.cookies.update({"rg_rt": "rt-missing-sid", "rg_at": token_missing_sid})
    res_missing = await async_client.post("/api/v1/auth/refresh")
    assert res_missing.status_code == 401
    assert "claims requeridos faltantes" in res_missing.json()["detail"]

    # 2. Non-UUID tid/sub with active session -> 401 BEFORE minting cookies
    bad_tid = "not-a-uuid-tenant"
    bad_sub = "not-a-uuid-user"
    bad_sid, _bad_fam, initial_rt = await create_session(
        bad_tid,
        bad_sub,
        "bad_user",
        "Bad User",
        SystemRoleEnum.TENANT_ADMIN.value,
        "127.0.0.1",
        "TestAgent",
    )
    bad_jwt = pyjwt.encode(
        {
            "tid": bad_tid,
            "sid": bad_sid,
            "sub": bad_sub,
            "rol": SystemRoleEnum.TENANT_ADMIN.value,
            "tslug": "acme",
            "iat": time.time(),
        },
        settings.ROSGRID_JWT_SECRET_KEY,
        algorithm="HS256",
    )
    csrf_bad = generate_csrf_token(bad_sid, bad_tid)
    session_bad = MockAsyncSession()
    app.dependency_overrides[get_db_session] = lambda: session_bad
    try:
        async_client.cookies.update({"rg_rt": initial_rt, "rg_at": bad_jwt})
        res_bad_uuid = await async_client.post(
            "/api/v1/auth/refresh",
            headers={"X-CSRF-Token": csrf_bad},
        )
        assert res_bad_uuid.status_code == 401
        assert "identificadores de sesión inválidos" in res_bad_uuid.json()["detail"]
        assert not res_bad_uuid.headers.get_list("set-cookie")

        # 3. REUSE_DETECTED with non-UUID tid -> 401 + logs audit with _ZERO_TENANT_UUID
        monkeypatch.setattr(settings, "ROSGRID_REFRESH_TOKEN_GRACE_PERIOD_SECONDS", 0)
        async_client.cookies.update({"rg_rt": initial_rt, "rg_at": bad_jwt})
        res_reuse = await async_client.post(
            "/api/v1/auth/refresh",
            headers={"X-CSRF-Token": csrf_bad},
        )
        assert res_reuse.status_code == 401
        assert "REUSE_DETECTED" in res_reuse.json()["detail"]
        audit_events = [x for x in session_bad.added if hasattr(x, "event_action")]
        assert any(
            e.event_action == "REFRESH_TOKEN_REUSE_DETECTED" and e.tenant_id == _ZERO_TENANT_UUID for e in audit_events
        )
    finally:
        app.dependency_overrides.pop(get_db_session, None)
