# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Pruebas unitarias de contrato para controles de Ola 0B (`REQ-009` y `REQ-011`)."""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from starlette.requests import Request

from src.api.deps import _read_db_feature, get_client_ip
from src.api.v1.webfig_common import _resolve_tenant_governance_flag
from src.core.config import settings


def _make_request(peer_ip: str, xff: str | None = None) -> Request:
    headers: list[tuple[bytes, bytes]] = []
    if xff is not None:
        headers.append((b"x-forwarded-for", xff.encode("latin-1")))
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/auth/me",
        "headers": headers,
        "client": (peer_ip, 51234),
        "scheme": "http",
        "server": ("testserver", 80),
        "query_string": b"",
    }
    return Request(scope)


def test_req011_default_trusted_proxies_reject_rfc1918_spoofing_and_trust_docker_bridge() -> None:
    """REQ-011: Por defecto `get_client_ip` rechaza X-Forwarded-For desde 10.0.0.0/8 y 192.168.0.0/16."""
    assert "10.0.0.0/8" not in settings.ROSGRID_TRUSTED_PROXIES
    assert "192.168.0.0/16" not in settings.ROSGRID_TRUSTED_PROXIES
    assert "10.0.0.0/8" not in settings.ROSGRID_FORWARDED_ALLOW_IPS
    assert "192.168.0.0/16" not in settings.ROSGRID_FORWARDED_ALLOW_IPS

    # Peers RFC 1918 no autorizados (10.x / 192.168.x): ignorar X-Forwarded-For forjado
    assert get_client_ip(_make_request("10.0.0.5", "198.51.100.77")) == "10.0.0.5"
    assert get_client_ip(_make_request("192.168.1.50", "203.0.113.9")) == "192.168.1.50"

    # Peers locales/bridge de Docker (127.0.0.1 y 172.16.0.0/12): aceptar X-Forwarded-For confiable
    assert get_client_ip(_make_request("127.0.0.1", "198.51.100.77")) == "198.51.100.77"
    assert get_client_ip(_make_request("172.18.0.5", "198.51.100.77")) == "198.51.100.77"


@pytest.mark.asyncio
async def test_req009_read_db_feature_and_governance_flag_enforce_rls_context() -> None:
    """REQ-009: `_read_db_feature` y `_resolve_tenant_governance_flag` ejecutan `set_tenant_context` previo."""
    tid = uuid.uuid4()
    exec_result = MagicMock()
    exec_result.fetchone.return_value = (True,)
    exec_result.scalar_one_or_none.return_value = True

    mock_session = AsyncMock()
    mock_session.execute = AsyncMock(return_value=exec_result)

    class _SessionCtx:
        async def __aenter__(self) -> AsyncMock:
            return mock_session

        async def __aexit__(self, *_args: Any) -> None:
            return None

    with (
        patch("src.db.session.async_session_maker", return_value=_SessionCtx()),
        patch("src.db.session.set_tenant_context", new_callable=AsyncMock) as mock_set_rls,
    ):
        val = await _read_db_feature(tid, "isp_module_enabled")
    assert val is True
    mock_set_rls.assert_awaited_once_with(mock_session, tid, is_superadmin=False)

    with (
        patch("src.db.session.async_session_maker", return_value=_SessionCtx()),
        patch("src.db.session.set_tenant_context", new_callable=AsyncMock) as mock_set_rls_gov,
    ):
        gov = await _resolve_tenant_governance_flag(tid, "enforce_maker_checker")
    assert gov is True
    mock_set_rls_gov.assert_awaited_once_with(mock_session, tid, is_superadmin=False)


def test_req009_provision_runtime_role_credential_derivation_and_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    """REQ-009: Valida extracción segura de credenciales y sanitización de identificadores en provision_runtime_role."""
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "provision_runtime_role.py"
    spec = importlib.util.spec_from_file_location("provision_runtime_role", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    monkeypatch.setenv(
        "ROSGRID_DATABASE_URL", "postgresql+asyncpg://rosgrid_runtime:placeholder%21Pass@rosgrid-db:5432/rosgrid"
    )
    role_name, role_pass = mod._resolve_runtime_credentials()
    assert role_name == "rosgrid_runtime"
    assert role_pass == "placeholder!Pass"

    monkeypatch.setenv(
        "ROSGRID_DATABASE_URL", "postgresql+asyncpg://bad-role%3BDROP:placeholder_pass@rosgrid-db:5432/rosgrid"
    )
    with pytest.raises(ValueError, match="inválido"):
        mod._resolve_runtime_credentials()
