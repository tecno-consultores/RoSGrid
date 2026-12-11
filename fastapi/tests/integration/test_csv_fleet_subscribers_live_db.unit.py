# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Suite de Integración Real (PostgreSQL 17 FORCE RLS + KeyDB) para el flujo encadenado de 2 CSV:
``routers.csv`` (7 routers multi-rol + tags + Vault AES-GCM) -> ``clientes.csv`` (2 ONUs + auto-creación NAP)
con verificación Anti-Silo entre módulos, cadena WORM real y aislamiento multi-tenant."""

from __future__ import annotations

import os
import uuid
from unittest.mock import AsyncMock, patch

import pytest
import redis.asyncio as aioredis
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.api.v1.auth import create_jwt_access_token
from src.core.crypto import hash_password
from src.core.csrf import generate_csrf_token
from src.db.session import set_tenant_context
from src.main import app
from src.models.core import SystemRoleEnum, Tenant, TenantStatusEnum, User
from src.redis_layer.sessions import create_session

pytestmark = pytest.mark.integration

_ROUTERS_CSV_INT = (
    "display_name,ip_address,api_port,ros_username,ros_password,network_role,serial_number,latitude,longitude,tags\r\n"
    "r1,198.51.100.41,443,rosgrid_agent,fake-int-csv-pass-01!,EDGE_BGP,INTCSV4011001,10.232347,-67.879893,core;zona-norte\r\n"
    "r2,198.51.100.42,443,rosgrid_agent,fake-int-csv-pass-02!,core,INTCSV4011002,10.231808,-67.878387,Zona-sur\r\n"
    "r3,198.51.100.43,443,rosgrid_agent,fake-int-csv-pass-03!,L1,INTCSV4011003,10.230144,-67.878108,anexo\r\n"
    "r4,198.51.100.44,443,rosgrid_agent,fake-int-csv-pass-04!,L2,INTCSV4011004,10.228970,-67.879516,l2\r\n"
    "r5,198.51.100.45,443,rosgrid_agent,fake-int-csv-pass-05!,L3,INTCSV4011005,10.227993,-67.881118,l3\r\n"
    "r6,198.51.100.46,443,rosgrid_agent,fake-int-csv-pass-06!,L4,INTCSV4011006,10.227732,-67.882969,l4\r\n"
    "caps1,198.51.100.40,443,rosgrid_agent,fake-int-csv-pass-07!,caps,INTCSV4011007,10.230878,-67.883650,caps1\r\n"
)

_CLIENTES_CSV_INT = (
    "endpoint_identifier,onu_serial_number,onu_mac_address,assigned_ipv4,"
    "router_name,optical_box_name,box_port_number,latitude,longitude,service_status\r\n"
    "CLI-FTTH-001,INTONU123456,02:00:5E:20:00:01,100.64.10.15,r1,NAP-NORTE-01,1,10.232085,-67.879866,ACTIVE\r\n"
    "CLI-FTTH-002,INTONU654321,02:00:5E:20:00:02,100.64.10.16,r1,NAP-NORTE-01,2,10.232170,-67.879372,ACTIVE\r\n"
)


def _db_url() -> str:
    return os.environ.get(
        "ROSGRID_DATABASE_URL",
        "postgresql+asyncpg://rosgrid_runtime:cambiar_en_entorno_local@rosgrid_db:5432/rosgrid",
    )


async def _seed_tenant_admin() -> tuple[uuid.UUID, uuid.UUID, str, str]:
    engine = create_async_engine(_db_url(), echo=False)
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    tag = tid.hex[:8]
    slug = f"csv-int-{tag}"
    username = f"adm_csv_{tag}"
    try:
        async with AsyncSession(engine, expire_on_commit=False) as s:
            async with s.begin():
                await set_tenant_context(s, tid, is_superadmin=True)
                s.add(
                    Tenant(
                        id=tid,
                        slug=slug,
                        name=f"CSV Int Tenant {tag}",
                        status=TenantStatusEnum.ACTIVE,
                        max_routers_quota=50,
                        max_users_quota=25,
                        config_drift_monitoring_enabled=True,
                    )
                )
                s.add(
                    User(
                        id=uid,
                        tenant_id=tid,
                        username=username,
                        email=f"{username}@csvint.test",
                        full_name="Admin CSV Integracion",
                        password_hash=hash_password("fake-int-admin-pass-2026!"),
                        role=SystemRoleEnum.TENANT_ADMIN,
                        is_active=True,
                        has_all_routers_access=True,
                    )
                )
    finally:
        await engine.dispose()
    return tid, uid, slug, username


async def _auth_headers(tid: uuid.UUID, uid: uuid.UUID, slug: str, username: str) -> dict[str, str]:
    sid, _, _ = await create_session(
        tenant_id=str(tid),
        user_id=str(uid),
        username=username,
        full_name="Admin CSV Integracion",
        role=SystemRoleEnum.TENANT_ADMIN.value,
        ip_address="127.0.0.1",
        user_agent="pytest-csv-integration/1.0",
    )
    token = create_jwt_access_token(
        user_id=str(uid),
        tenant_id=str(tid),
        tenant_slug=slug,
        session_id=sid,
        role=SystemRoleEnum.TENANT_ADMIN.value,
        all_routers=True,
        preferred_username=username,
    )
    csrf = generate_csrf_token(session_id=sid, tenant_id=str(tid))
    return {
        "Authorization": f"Bearer {token}",
        "X-CSRF-Token": csrf,
        "Cookie": f"rg_csrf={csrf}",
    }


@pytest.mark.asyncio
async def test_two_csv_import_end_to_end_persists_rls_cross_module_and_worm_chain(
    fake_redis: aioredis.Redis,
) -> None:
    """Importa 7 routers y 2 clientes en PG17 real, verifica propagación entre módulos, WORM y aislamiento RLS."""
    assert await fake_redis.ping() is True
    tid_a, uid_a, slug_a, user_a = await _seed_tenant_admin()
    tid_b, uid_b, slug_b, user_b = await _seed_tenant_admin()
    hdrs_a = await _auth_headers(tid_a, uid_a, slug_a, user_a)
    hdrs_b = await _auth_headers(tid_b, uid_b, slug_b, user_b)

    # Hacer únicos los seriales en esta ejecución para permitir re-ejecuciones limpias sobre la misma BD
    run_suffix = tid_a.hex[:4].upper()
    routers_csv = _ROUTERS_CSV_INT.replace("INTCSV4011", f"IC{run_suffix}")
    clientes_csv = _CLIENTES_CSV_INT.replace("INTONU", f"IO{run_suffix}")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        with patch("src.api.v1.inventory.perform_discovery", new=AsyncMock(return_value=True)):
            # 1. Dry-run + Commit de routers.csv en Tenant A
            r_dry = await client.post(
                "/api/v1/inventory/import-csv/dry-run",
                files={"file": ("routers.csv", routers_csv.encode("utf-8"), "text/csv")},
                headers={**hdrs_a, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert r_dry.status_code == 200, r_dry.text
            assert r_dry.json()["can_proceed"] is True
            assert r_dry.json()["valid_rows_count"] == 7

            r_commit = await client.post(
                "/api/v1/inventory/import-csv/commit",
                files={"file": ("routers.csv", routers_csv.encode("utf-8"), "text/csv")},
                headers={**hdrs_a, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert r_commit.status_code == 200, r_commit.text
            assert r_commit.json()["imported_count"] == 7

        # 2. Propagación real en GET /api/v1/inventory/routers (sin mocks)
        inv_a = await client.get("/api/v1/inventory/routers", headers=hdrs_a)
        assert inv_a.status_code == 200, inv_a.text
        routers_a = inv_a.json()
        assert len(routers_a) == 7
        r1 = next(r for r in routers_a if r["display_name"] == "r1")
        assert set(r1["tags"]) == {"core", "zona-norte"}

        # 3. Dry-run + Commit de clientes.csv en Tenant A (enlaza r1 y auto-crea NAP-NORTE-01)
        c_dry = await client.post(
            "/api/v1/subscriber-devices/import-csv/dry-run",
            files={"file": ("clientes.csv", clientes_csv.encode("utf-8"), "text/csv")},
            headers={**hdrs_a, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert c_dry.status_code == 200, c_dry.text
        assert c_dry.json()["can_proceed"] is True
        assert c_dry.json()["valid_rows_count"] == 2

        c_commit = await client.post(
            "/api/v1/subscriber-devices/import-csv/commit",
            files={"file": ("clientes.csv", clientes_csv.encode("utf-8"), "text/csv")},
            headers={**hdrs_a, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert c_commit.status_code == 200, c_commit.text
        assert c_commit.json()["imported_count"] == 2

        # 4. Propagación real en módulos consumidores: Optical Boxes + Subscriber Devices + Audit WORM
        boxes_a = await client.get("/api/v1/optical-boxes", headers=hdrs_a)
        assert boxes_a.status_code == 200, boxes_a.text
        boxes_list = boxes_a.json()
        assert len(boxes_list) == 1
        assert boxes_list[0]["box_code"] == "NAP-NORTE-01"
        assert boxes_list[0]["router_id"] == r1["id"]

        subs_a = await client.get("/api/v1/subscriber-devices", headers=hdrs_a)
        assert subs_a.status_code == 200, subs_a.text
        subs_list = subs_a.json()
        assert len(subs_list) == 2
        assert {s["endpoint_identifier"] for s in subs_list} == {"CLI-FTTH-001", "CLI-FTTH-002"}
        assert all(s["optical_box_id"] == boxes_list[0]["id"] for s in subs_list)

        # Verificar cadena criptográfica WORM en PostgreSQL 17 real
        worm_res = await client.post(
            "/api/v1/audit/logs/verify-integrity",
            headers={**hdrs_a, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert worm_res.status_code == 200, worm_res.text
        worm_body = worm_res.json()
        assert worm_body.get("integrity_status") == "VERIFIED_INTACT"
        assert worm_body.get("verified_records_count", 0) >= 2

        # Regresión real PG17 INET: exportar auditoría JSON y CSV sin TypeError por IPv4Address
        exp_json = await client.get("/api/v1/audit/logs/export?format=json", headers=hdrs_a)
        assert exp_json.status_code == 200, exp_json.text
        assert "x-audit-digest" in exp_json.headers
        exp_payload = exp_json.json()
        assert exp_payload["total_records"] >= 2
        assert all(isinstance(rec["actor_ip"], str) for rec in exp_payload["records"])

        exp_csv = await client.get("/api/v1/audit/logs/export?format=csv", headers=hdrs_a)
        assert exp_csv.status_code == 200, exp_csv.text
        assert "ROUTER_IMPORT_CSV_COMMITTED" in exp_csv.text

        # Regresión real PG17: 2 Golden Templates con el mismo network_role no deben provocar MultipleResultsFound (500)
        gt1 = await client.post(
            "/api/v1/compliance/golden-templates",
            headers={**hdrs_a, "Idempotency-Key": str(uuid.uuid4())},
            json={
                "name": "Golden EDGE_BGP v1",
                "network_role": "EDGE_BGP",
                "baseline_rsc_content": "/ip service set telnet disabled=yes",
                "enforce_strict_firewall": False,
            },
        )
        gt2 = await client.post(
            "/api/v1/compliance/golden-templates",
            headers={**hdrs_a, "Idempotency-Key": str(uuid.uuid4())},
            json={
                "name": "Golden EDGE_BGP v2",
                "network_role": "EDGE_BGP",
                "baseline_rsc_content": "/ip service set ftp disabled=yes",
                "enforce_strict_firewall": False,
            },
        )
        assert gt1.status_code == 201, gt1.text
        assert gt2.status_code == 201, gt2.text
        with patch(
            "src.api.v1.compliance._fetch_live_router_export",
            AsyncMock(return_value="/ip service set ftp disabled=yes"),
        ):
            drift_res = await client.get(f"/api/v1/compliance/config-drift/{r1['id']}", headers=hdrs_a)
        assert drift_res.status_code == 200, drift_res.text
        assert drift_res.json()["baseline_template_name"] == "Golden EDGE_BGP v2"
        assert drift_res.json()["drift_detected"] is False

        # 5. Aislamiento estricto FORCE RLS: Tenant B no ve routers, cajas NAP ni clientes de Tenant A
        inv_b = await client.get("/api/v1/inventory/routers", headers=hdrs_b)
        boxes_b = await client.get("/api/v1/optical-boxes", headers=hdrs_b)
        subs_b = await client.get("/api/v1/subscriber-devices", headers=hdrs_b)
        assert inv_b.status_code == 200 and inv_b.json() == []
        assert boxes_b.status_code == 200 and boxes_b.json() == []
        assert subs_b.status_code == 200 and subs_b.json() == []
