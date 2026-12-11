# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Suite de Integración Real contra PostgreSQL 17 y Alembic (RLS 26 tablas, WORM y concurrencia).

Se ejecuta bajo el marcador `@pytest.mark.integration` contra el contenedor `rosgrid-db`
definido en `fastapi/docker-compose.qa.yml` (`make qa-integration`).
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import subprocess
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.core.audit import write_audit_log
from src.core.crypto import encrypt_aes_gcm, hash_password
from src.db.session import set_tenant_context
from src.models import Base
from src.models.core import SystemRoleEnum, Tenant, User, UserRouterPermission
from src.models.inventory import (
    MaintenanceWindow,
    Router,
    RouterCredentialsVault,
    RouterTag,
    TenantCustomRole,
)
from src.models.ipam import (
    AuthBackendEnum,
    BandwidthProfile,
    CustomerServiceStatusEnum,
    CustomerServiceTypeEnum,
    FiberCutIncident,
    FiberCutStatusEnum,
    FieldInstallationOrder,
    FieldOrderStatusEnum,
    IPAddressStatusEnum,
    IPAMAddress,
    IPAMPrefix,
    IPAMVrf,
    IPFamilyEnum,
    IPPrefixRoleEnum,
    IPPrefixStatusEnum,
    ONUModeEnum,
    OpticalBox,
    SubscriberDevice,
)
from src.models.operations import (
    AlertChannelTypeEnum,
    ApprovalRequest,
    ApprovalStatusEnum,
    BulkJob,
    BulkJobItem,
    BulkJobStatusEnum,
    ConfigTemplate,
    CriticalActionTypeEnum,
    GoldenConfigTemplate,
    NotificationChannel,
    RouterBackup,
    SdwanSpokeTunnel,
    SlaProbeMetric,
)

pytestmark = pytest.mark.integration

EXPECTED_RLS_TABLES: tuple[str, ...] = (
    "tenants",
    "users",
    "user_router_permissions",
    "routers",
    "router_tags",
    "router_credentials_vault",
    "maintenance_windows",
    "tenant_custom_roles",
    "tenant_rbac_role_overrides",
    "approval_requests",
    "router_backups",
    "config_templates",
    "bulk_jobs",
    "bulk_job_items",
    "notification_channels",
    "audit_logs",
    "ipam_vrfs",
    "ipam_prefixes",
    "ipam_ip_addresses",
    "bandwidth_profiles",
    "optical_boxes",
    "subscriber_devices",
    "field_installation_orders",
    "fiber_cut_incidents",
    "golden_config_templates",
    "sdwan_spoke_tunnels",
    "sla_probe_metrics",
)

EXPECTED_SYSTEM_RLS_TABLES: tuple[str, ...] = (
    "system_runtime_settings",
    "system_cve_catalog",
)


def _db_url() -> str:
    return os.environ.get(
        "ROSGRID_DATABASE_URL",
        "postgresql+asyncpg://rosgrid_runtime:cambiar_en_entorno_local@rosgrid_db:5432/rosgrid",
    )


def _admin_db_url() -> str:
    sync_url = os.environ.get(
        "ROSGRID_SYNC_DATABASE_URL",
        "postgresql+psycopg://rosgrid_user:cambiar_en_entorno_local@rosgrid_db:5432/rosgrid",
    )
    return sync_url.replace("postgresql+psycopg://", "postgresql+asyncpg://").replace(
        "postgresql://", "postgresql+asyncpg://"
    )


def _run_alembic(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["alembic", *args], capture_output=True, text=True, check=False)


async def _seed_all_26_tables_for_tenant(session: AsyncSession, tenant_id: uuid.UUID, tag: str) -> dict[str, uuid.UUID]:
    """Siembra 1 fila válida en cada una de las 27 tablas RLS (incluida `tenants`) para un tenant dado."""
    await set_tenant_context(session, tenant_id, is_superadmin=True)
    now = datetime.now(UTC)
    tenant = Tenant(id=tenant_id, slug=f"rls-{tag}", name=f"RLS Tenant {tag}")
    session.add(tenant)
    await session.flush()

    user_id = uuid.uuid4()
    user = User(
        id=user_id,
        tenant_id=tenant_id,
        username=f"u_{tag}",
        email=f"u_{tag}@rls.test",
        full_name=f"User {tag}",
        password_hash=hash_password("RlsTestPass2026!"),
        role=SystemRoleEnum.TENANT_ADMIN,
        is_active=True,
    )
    session.add(user)
    await session.flush()

    r1_id = uuid.uuid4()
    r2_id = uuid.uuid4()
    r1 = Router(
        id=r1_id,
        tenant_id=tenant_id,
        display_name=f"R1-{tag}",
        api_base_url=f"https://r1-{tag}.local:443",
        api_port=443,
        network_role="CORE",
        physical_location="Rack-1",
        online_since_date=date(2026, 1, 1),
        serial_number=f"SN1-{tag}",
        created_by=user_id,
    )
    r2 = Router(
        id=r2_id,
        tenant_id=tenant_id,
        display_name=f"R2-{tag}",
        api_base_url=f"https://r2-{tag}.local:443",
        api_port=443,
        network_role="EDGE_BGP",
        physical_location="Rack-2",
        online_since_date=date(2026, 1, 1),
        serial_number=f"SN2-{tag}",
        created_by=user_id,
    )
    session.add_all([r1, r2])
    await session.flush()

    perm_id = uuid.uuid4()
    session.add(
        UserRouterPermission(
            id=perm_id,
            tenant_id=tenant_id,
            user_id=user_id,
            router_id=r1_id,
            assigned_by=user_id,
        )
    )

    rtag_id = uuid.uuid4()
    session.add(RouterTag(id=rtag_id, tenant_id=tenant_id, router_id=r1_id, tag_name=f"tag-{tag}"))

    ct, iv, auth_tag = encrypt_aes_gcm(b"RouterSecret2026!", f"{tenant_id}:{r1_id}".encode())
    session.add(
        RouterCredentialsVault(
            router_id=r1_id,
            tenant_id=tenant_id,
            api_username="rosgrid-api",
            current_password_ciphertext=ct,
            current_password_iv=iv,
            current_password_tag=auth_tag,
            updated_by=user_id,
        )
    )

    mw_id = uuid.uuid4()
    session.add(
        MaintenanceWindow(
            id=mw_id,
            tenant_id=tenant_id,
            title=f"MW-{tag}",
            reason="Test",
            router_id=r1_id,
            starts_at=now + timedelta(hours=1),
            ends_at=now + timedelta(hours=2),
            created_by=user_id,
        )
    )

    crole_id = uuid.uuid4()
    session.add(TenantCustomRole(id=crole_id, tenant_id=tenant_id, role_name=f"role_{tag}", description="Custom"))

    rbac_ovr_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO tenant_rbac_role_overrides (id, tenant_id, role_name, permissions_json, updated_by) "
            "VALUES (:id, :tid, :role, CAST(:perms AS jsonb), :uid)"
        ),
        {
            "id": rbac_ovr_id,
            "tid": tenant_id,
            "role": "SUPPORT_L1",
            "perms": '{"L1_OPERATIONS":"ALLOW"}',
            "uid": user_id,
        },
    )

    app_id = uuid.uuid4()
    session.add(
        ApprovalRequest(
            id=app_id,
            tenant_id=tenant_id,
            router_id=r1_id,
            action_type=CriticalActionTypeEnum.ROUTER_REBOOT_OR_SHUTDOWN,
            status=ApprovalStatusEnum.PENDING,
            summary=f"App-{tag}",
            requester_justification="Test",
            ros_rest_method="POST",
            ros_rest_path="/system/reboot",
            request_payload={},
            requested_by=user_id,
            expires_at=now + timedelta(hours=1),
        )
    )

    bkp_id = uuid.uuid4()
    b_ct, b_iv, b_tag = encrypt_aes_gcm(b"/system identity set name=test\n", f"{tenant_id}:{r1_id}".encode())
    session.add(
        RouterBackup(
            id=bkp_id,
            tenant_id=tenant_id,
            router_id=r1_id,
            backup_type="MANUAL",
            ros_version_at_backup="7.16.1",
            rsc_sha256_hash=hashlib.sha256(b"test").hexdigest(),
            rsc_size_bytes=16,
            rsc_ciphertext=b_ct,
            rsc_iv=b_iv,
            rsc_tag=b_tag,
            triggered_by=user_id,
        )
    )

    tpl_id = uuid.uuid4()
    session.add(
        ConfigTemplate(
            id=tpl_id,
            tenant_id=tenant_id,
            name=f"Tpl-{tag}",
            category="LOGGING",
            description="Test",
            variables_schema=[],
            rest_steps_template=[{"method": "POST", "path": "/system/logging", "body": {}}],
            created_by=user_id,
        )
    )
    await session.flush()

    bjob_id = uuid.uuid4()
    session.add(
        BulkJob(
            id=bjob_id,
            tenant_id=tenant_id,
            job_type="TEMPLATE",
            title=f"Job-{tag}",
            status=BulkJobStatusEnum.QUEUED,
            template_id=tpl_id,
            execution_parameters={},
            target_router_ids=[str(r1_id)],
            total_routers=1,
            created_by=user_id,
        )
    )
    await session.flush()

    bitem_id = uuid.uuid4()
    session.add(BulkJobItem(id=bitem_id, tenant_id=tenant_id, bulk_job_id=bjob_id, router_id=r1_id))

    nch_id = uuid.uuid4()
    n_ct, n_iv, n_tag = encrypt_aes_gcm(b'{"webhook_url":"https://example.net/h"}', f"{tenant_id}:{nch_id}".encode())
    session.add(
        NotificationChannel(
            id=nch_id,
            tenant_id=tenant_id,
            name=f"Hook-{tag}",
            channel_type=AlertChannelTypeEnum.GENERIC_WEBHOOK,
            config_ciphertext=n_ct,
            config_iv=n_iv,
            config_tag=n_tag,
            subscribed_events=["HIGH_CPU"],
        )
    )

    audit_entry = await write_audit_log(
        session=session,
        tenant_id=tenant_id,
        actor_username=f"u_{tag}",
        actor_role=SystemRoleEnum.TENANT_ADMIN,
        actor_ip="127.0.0.1",
        event_category="SYSTEM",
        event_action="RLS_TEST_SEED",
        actor_user_id=user_id,
        router_id=r1_id,
        status_code=200,
    )

    vrf_id = uuid.uuid4()
    session.add(IPAMVrf(id=vrf_id, tenant_id=tenant_id, name=f"VRF-{tag}"))
    await session.flush()

    pfx_id = uuid.uuid4()
    session.add(
        IPAMPrefix(
            id=pfx_id,
            tenant_id=tenant_id,
            vrf_id=vrf_id,
            prefix="100.64.10.0/24",
            ip_family=IPFamilyEnum.IPv4,
            role=IPPrefixRoleEnum.CGNAT,
            status=IPPrefixStatusEnum.ACTIVE,
        )
    )
    await session.flush()

    ip_id = uuid.uuid4()
    session.add(
        IPAMAddress(
            id=ip_id,
            tenant_id=tenant_id,
            prefix_id=pfx_id,
            address="100.64.10.10",
            ip_family=IPFamilyEnum.IPv4,
            status=IPAddressStatusEnum.ALLOCATED,
            router_id=r1_id,
        )
    )

    bw_id = uuid.uuid4()
    session.add(
        BandwidthProfile(id=bw_id, tenant_id=tenant_id, name=f"BW-{tag}", rate_down_kbps=10000, rate_up_kbps=5000)
    )

    nap_id = uuid.uuid4()
    session.add(
        OpticalBox(
            id=nap_id,
            tenant_id=tenant_id,
            router_id=r1_id,
            box_code=f"NAP-{tag}",
            latitude=Decimal("10.480000"),
            longitude=Decimal("-66.900000"),
        )
    )
    await session.flush()

    sub_id = uuid.uuid4()
    session.add(
        SubscriberDevice(
            id=sub_id,
            tenant_id=tenant_id,
            router_id=r1_id,
            service_type=CustomerServiceTypeEnum.PPPOE,
            auth_backend=AuthBackendEnum.LOCAL_SECRET,
            endpoint_identifier=f"sub_{tag}",
            ipv4_address_id=ip_id,
            bandwidth_profile_id=bw_id,
            onu_mode=ONUModeEnum.ROUTER,
            optical_box_id=nap_id,
            status=CustomerServiceStatusEnum.ACTIVE,
        )
    )
    await session.flush()

    fo_id = uuid.uuid4()
    session.add(
        FieldInstallationOrder(
            id=fo_id,
            tenant_id=tenant_id,
            customer_service_id=sub_id,
            assigned_tech_id=user_id,
            status=FieldOrderStatusEnum.ASSIGNED,
        )
    )

    fcut_id = uuid.uuid4()
    session.add(
        FiberCutIncident(
            id=fcut_id,
            tenant_id=tenant_id,
            router_id=r1_id,
            pon_port="0/1/1",
            status=FiberCutStatusEnum.DETECTED,
            incident_summary="Test cut",
        )
    )

    gold_id = uuid.uuid4()
    session.add(
        GoldenConfigTemplate(
            id=gold_id,
            tenant_id=tenant_id,
            name=f"Gold-{tag}",
            network_role="CORE",
            baseline_rsc_content="/system identity print\n",
        )
    )

    sdwan_id = uuid.uuid4()
    session.add(
        SdwanSpokeTunnel(
            id=sdwan_id,
            tenant_id=tenant_id,
            hub_router_id=r1_id,
            spoke_router_id=r2_id,
            spoke_name=f"Spoke-{tag}",
            allocated_subnet="10.200.1.0/30",
            hub_endpoint="198.51.100.1:51820",
            spoke_public_key="MockPubKey000000000000000000000000000000000=",
        )
    )

    sla_id = uuid.uuid4()
    session.add(SlaProbeMetric(id=sla_id, tenant_id=tenant_id, router_id=r1_id, target_host="1.1.1.1"))
    await session.flush()

    return {
        "tenants": tenant_id,
        "users": user_id,
        "user_router_permissions": perm_id,
        "routers": r1_id,
        "router_tags": rtag_id,
        "router_credentials_vault": r1_id,
        "maintenance_windows": mw_id,
        "tenant_custom_roles": crole_id,
        "tenant_rbac_role_overrides": rbac_ovr_id,
        "approval_requests": app_id,
        "router_backups": bkp_id,
        "config_templates": tpl_id,
        "bulk_jobs": bjob_id,
        "bulk_job_items": bitem_id,
        "notification_channels": nch_id,
        "audit_logs": audit_entry.id,
        "ipam_vrfs": vrf_id,
        "ipam_prefixes": pfx_id,
        "ipam_ip_addresses": ip_id,
        "bandwidth_profiles": bw_id,
        "optical_boxes": nap_id,
        "subscriber_devices": sub_id,
        "field_installation_orders": fo_id,
        "fiber_cut_incidents": fcut_id,
        "golden_config_templates": gold_id,
        "sdwan_spoke_tunnels": sdwan_id,
        "sla_probe_metrics": sla_id,
    }


@pytest.mark.asyncio
async def test_alembic_full_cycle_upgrade_downgrade_upgrade() -> None:
    """Verifica el ciclo completo `alembic upgrade head -> downgrade base -> upgrade head` sobre PG17 real."""
    res_up1 = _run_alembic("upgrade", "head")
    assert res_up1.returncode == 0, f"Fallo en alembic upgrade head inicial: {res_up1.stderr}"

    res_down = _run_alembic("downgrade", "base")
    assert res_down.returncode == 0, f"Fallo en alembic downgrade base: {res_down.stderr}"

    res_up2 = _run_alembic("upgrade", "head")
    assert res_up2.returncode == 0, f"Fallo en alembic upgrade head tras downgrade base: {res_up2.stderr}"

    res_prov = subprocess.run(
        ["python3", "scripts/provision_runtime_role.py"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_prov.returncode == 0, (
        f"Fallo re-aprovisionando rosgrid_runtime tras downgrade/upgrade: {res_prov.stderr}"
    )

    res_cur = _run_alembic("current")
    assert res_cur.returncode == 0
    assert "(head)" in res_cur.stdout, f"Alembic no quedó en head: {res_cur.stdout}"


@pytest.mark.asyncio
async def test_postgres_alembic_head_and_rls_policies_enforced() -> None:
    """REQ-009: Verifica `alembic upgrade head`, rol runtime sin privilegios y 27/27 + 2 tablas sistema con FORCE RLS."""
    res = _run_alembic("upgrade", "head")
    assert res.returncode == 0, f"Fallo en alembic upgrade head: {res.stderr}"

    engine = create_async_engine(_db_url(), echo=False)
    try:
        async with engine.connect() as conn:
            role_row = (
                await conn.execute(
                    text("SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
                )
            ).fetchone()
            assert role_row is not None
            assert role_row[0] == "rosgrid_runtime", f"Runtime debe conectar como rosgrid_runtime, no {role_row[0]}"
            assert role_row[1] is False, "rosgrid_runtime NO puede ser SUPERUSER"
            assert role_row[2] is False, "rosgrid_runtime NO puede tener BYPASSRLS"
            rows = (
                (
                    await conn.execute(
                        text(
                            "SELECT c.relname AS tablename, c.relrowsecurity AS rowsecurity, "
                            "c.relforcerowsecurity AS forcerowsecurity "
                            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                            "WHERE n.nspname = 'public' AND c.relkind = 'r'"
                        )
                    )
                )
                .mappings()
                .all()
            )
            pg_table_map = {r["tablename"]: r for r in rows}

            for orm_table in Base.metadata.tables:
                assert orm_table in pg_table_map, f"Tabla ORM '{orm_table}' no existe en PostgreSQL tras migración"

            col_row = (
                await conn.execute(
                    text(
                        "SELECT data_type FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'users' "
                        "AND column_name = 'password_history_hashes'"
                    )
                )
            ).fetchone()
            assert col_row is not None, "Columna users.password_history_hashes ausente tras migración 0020"
            assert str(col_row[0]).lower() == "jsonb"

            cpu_cols_rows = (
                await conn.execute(
                    text(
                        "SELECT table_name, column_name, is_nullable "
                        "FROM information_schema.columns "
                        "WHERE table_schema = 'public' "
                        "AND ((table_name = 'tenants' AND column_name IN ('cpu_warning_threshold_pct', 'cpu_critical_threshold_pct', 'cpu_sustained_cycles')) "
                        "OR (table_name = 'routers' AND column_name IN ('cpu_warning_threshold_pct', 'cpu_critical_threshold_pct')))"
                    )
                )
            ).fetchall()
            cpu_cols = {(r[0], r[1]): r[2] for r in cpu_cols_rows}
            assert cpu_cols.get(("tenants", "cpu_warning_threshold_pct")) == "NO"
            assert cpu_cols.get(("tenants", "cpu_critical_threshold_pct")) == "NO"
            assert cpu_cols.get(("tenants", "cpu_sustained_cycles")) == "NO"
            assert cpu_cols.get(("routers", "cpu_warning_threshold_pct")) == "YES"
            assert cpu_cols.get(("routers", "cpu_critical_threshold_pct")) == "YES"

            for rls_table in (*EXPECTED_RLS_TABLES, *EXPECTED_SYSTEM_RLS_TABLES):
                assert rls_table in pg_table_map, f"Tabla RLS '{rls_table}' ausente en PostgreSQL"
                assert pg_table_map[rls_table]["rowsecurity"] is True, f"RLS inactivo en {rls_table}"
                assert pg_table_map[rls_table]["forcerowsecurity"] is True, f"FORCE RLS inactivo en {rls_table}"

            pol_rows = (
                (
                    await conn.execute(
                        text("SELECT tablename, policyname, qual FROM pg_policies WHERE schemaname = 'public'")
                    )
                )
                .mappings()
                .all()
            )
            pol_by_table: dict[str, list[dict[str, Any]]] = {}
            for r in pol_rows:
                pol_by_table.setdefault(str(r["tablename"]), []).append(dict(r))

            for rls_table in EXPECTED_RLS_TABLES:
                assert rls_table in pol_by_table, f"Sin política RLS registrada en pg_policies para {rls_table}"
                qual_expr = " ".join(str(p.get("qual") or "") for p in pol_by_table[rls_table])
                assert "app.current_tenant_id" in qual_expr, f"Política en {rls_table} no filtra por tenant_id"
                assert "app.is_superadmin_global" in qual_expr, (
                    f"Política en {rls_table} no incluye cláusula app.is_superadmin_global"
                )
            for sys_table in EXPECTED_SYSTEM_RLS_TABLES:
                assert sys_table in pol_by_table, f"Sin política RLS en tabla de sistema {sys_table}"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_postgres_rls_crud_all_26_tables_under_rosgrid_app_role() -> None:
    """Verifica aislamiento RLS SELECT/INSERT/UPDATE/DELETE en las 26 tablas bajo SET LOCAL ROLE rosgrid_app."""
    engine = create_async_engine(_db_url(), echo=False)
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    tag_a = f"a{tenant_a.hex[:8]}"
    tag_b = f"b{tenant_b.hex[:8]}"

    try:
        async with AsyncSession(engine, expire_on_commit=False) as seed_session:
            async with seed_session.begin():
                ids_a = await _seed_all_26_tables_for_tenant(seed_session, tenant_a, tag_a)
                ids_b = await _seed_all_26_tables_for_tenant(seed_session, tenant_b, tag_b)

        async with engine.begin() as conn_a:
            await conn_a.execute(text("SET LOCAL ROLE rosgrid_app"))
            await conn_a.execute(
                text(
                    "SELECT set_config('app.current_tenant_id', :tid, true), "
                    "set_config('app.is_superadmin_global', 'false', true)"
                ),
                {"tid": str(tenant_a)},
            )

            # 1. SELECT: 27/27 tablas (incluida `tenants`) ven solo Tenant A y 0 filas de Tenant B
            for tbl in EXPECTED_RLS_TABLES:
                tid_col = "id" if tbl == "tenants" else "tenant_id"
                own_cnt = (
                    await conn_a.execute(text(f"SELECT count(*) FROM {tbl} WHERE {tid_col} = :ta"), {"ta": tenant_a})
                ).scalar()
                foreign_cnt = (
                    await conn_a.execute(text(f"SELECT count(*) FROM {tbl} WHERE {tid_col} = :tb"), {"tb": tenant_b})
                ).scalar()
                assert own_cnt >= 1, f"Tenant A no ve su propia fila en {tbl}"
                assert foreign_cnt == 0, f"Fuga RLS SELECT en {tbl}: Tenant A vio {foreign_cnt} filas de Tenant B"

            # 2. INSERT WITH CHECK: insertar fila de Tenant B (o crear tenant sin superadmin) falla por RLS
            insert_probes: dict[str, tuple[str, dict[str, Any]]] = {
                "tenants": (
                    "INSERT INTO tenants (id, slug, name) VALUES (:id, :slug, 'Unauthorized Tenant')",
                    {"id": uuid.uuid4(), "slug": f"bad-tenant-{tag_a}"},
                ),
                "users": (
                    "INSERT INTO users (id, tenant_id, username, email, full_name, password_hash, role) "
                    "VALUES (:id, :tb, :u, :e, 'X', 'hash', 'SUPPORT_L1')",
                    {"id": uuid.uuid4(), "tb": tenant_b, "u": f"bad_{tag_a}", "e": f"bad_{tag_a}@x.test"},
                ),
                "user_router_permissions": (
                    "INSERT INTO user_router_permissions (id, tenant_id, user_id, router_id) "
                    "VALUES (:id, :tb, :uid, :rid)",
                    {"id": uuid.uuid4(), "tb": tenant_b, "uid": ids_b["users"], "rid": ids_b["routers"]},
                ),
                "routers": (
                    "INSERT INTO routers (id, tenant_id, display_name, api_base_url, physical_location, online_since_date, serial_number) "
                    "VALUES (:id, :tb, :dn, :url, 'Loc', '2026-01-01', :sn)",
                    {
                        "id": uuid.uuid4(),
                        "tb": tenant_b,
                        "dn": f"bad-{tag_a}",
                        "url": f"https://bad-{tag_a}.local",
                        "sn": f"BAD-{tag_a}",
                    },
                ),
                "router_tags": (
                    "INSERT INTO router_tags (id, tenant_id, router_id, tag_name) VALUES (:id, :tb, :rid, 'bad')",
                    {"id": uuid.uuid4(), "tb": tenant_b, "rid": ids_b["routers"]},
                ),
                "router_credentials_vault": (
                    "INSERT INTO router_credentials_vault (router_id, tenant_id, api_username, current_password_ciphertext, current_password_iv, current_password_tag) "
                    "VALUES (:rid, :tb, 'bad', :ct, :iv, :tg)",
                    {
                        "rid": uuid.uuid4(),
                        "tb": tenant_b,
                        "ct": b"1234",
                        "iv": b"123456789012",
                        "tg": b"1234567890123456",
                    },
                ),
                "maintenance_windows": (
                    "INSERT INTO maintenance_windows "
                    "(id, tenant_id, title, reason, target_tag, starts_at, ends_at, created_by) "
                    "VALUES (:id, :tb, 'bad', 'bad', 'bad-tag', NOW(), NOW() + INTERVAL '1 hour', :uid)",
                    {"id": uuid.uuid4(), "tb": tenant_b, "uid": ids_b["users"]},
                ),
                "tenant_custom_roles": (
                    "INSERT INTO tenant_custom_roles (id, tenant_id, role_name) VALUES (:id, :tb, 'bad_role')",
                    {"id": uuid.uuid4(), "tb": tenant_b},
                ),
                "tenant_rbac_role_overrides": (
                    "INSERT INTO tenant_rbac_role_overrides (id, tenant_id, role_name, permissions_json) "
                    "VALUES (:id, :tb, 'AUDITOR', '{}'::jsonb)",
                    {"id": uuid.uuid4(), "tb": tenant_b},
                ),
                "approval_requests": (
                    "INSERT INTO approval_requests (id, tenant_id, action_type, summary, requester_justification, ros_rest_method, ros_rest_path, request_payload, requested_by, expires_at) "
                    "VALUES (:id, :tb, 'ROUTER_REBOOT_OR_SHUTDOWN', 's', 'j', 'POST', '/system/reboot', '{}'::jsonb, :uid, NOW() + INTERVAL '1 hour')",
                    {"id": uuid.uuid4(), "tb": tenant_b, "uid": ids_b["users"]},
                ),
                "router_backups": (
                    "INSERT INTO router_backups (id, tenant_id, router_id, backup_type, ros_version_at_backup, rsc_sha256_hash, rsc_size_bytes, rsc_ciphertext, rsc_iv, rsc_tag) "
                    "VALUES (:id, :tb, :rid, 'MANUAL', '7.16.1', repeat('a', 64), 4, :ct, :iv, :tg)",
                    {
                        "id": uuid.uuid4(),
                        "tb": tenant_b,
                        "rid": ids_b["routers"],
                        "ct": b"1234",
                        "iv": b"123456789012",
                        "tg": b"1234567890123456",
                    },
                ),
                "config_templates": (
                    "INSERT INTO config_templates (id, tenant_id, name, category, description, variables_schema, rest_steps_template) "
                    "VALUES (:id, :tb, 'bad_tpl', 'LOGGING', 'd', '[]'::jsonb, '[]'::jsonb)",
                    {"id": uuid.uuid4(), "tb": tenant_b},
                ),
                "bulk_jobs": (
                    "INSERT INTO bulk_jobs (id, tenant_id, job_type, title, execution_parameters, target_router_ids, total_routers, created_by) "
                    "VALUES (:id, :tb, 'T', 'T', '{}'::jsonb, '[]'::jsonb, 0, :uid)",
                    {"id": uuid.uuid4(), "tb": tenant_b, "uid": ids_b["users"]},
                ),
                "bulk_job_items": (
                    "INSERT INTO bulk_job_items (id, tenant_id, bulk_job_id, router_id) VALUES (:id, :tb, :bj, :rid)",
                    {"id": uuid.uuid4(), "tb": tenant_b, "bj": ids_b["bulk_jobs"], "rid": ids_b["routers"]},
                ),
                "notification_channels": (
                    "INSERT INTO notification_channels (id, tenant_id, name, channel_type, config_ciphertext, config_iv, config_tag, subscribed_events) "
                    "VALUES (:id, :tb, 'bad', 'GENERIC_WEBHOOK', :ct, :iv, :tg, '[]'::jsonb)",
                    {
                        "id": uuid.uuid4(),
                        "tb": tenant_b,
                        "ct": b"1234",
                        "iv": b"123456789012",
                        "tg": b"1234567890123456",
                    },
                ),
                "audit_logs": (
                    "INSERT INTO audit_logs (id, tenant_id, actor_username, actor_role, actor_ip, event_category, event_action, status_code, prev_record_hash, record_sha256_hash) "
                    "VALUES (:id, :tb, 'bad', 'TENANT_ADMIN', '127.0.0.1', 'SEC', 'BAD', 200, repeat('0', 64), repeat('1', 64))",
                    {"id": uuid.uuid4(), "tb": tenant_b},
                ),
                "ipam_vrfs": (
                    "INSERT INTO ipam_vrfs (id, tenant_id, name) VALUES (:id, :tb, 'bad-vrf')",
                    {"id": uuid.uuid4(), "tb": tenant_b},
                ),
                "ipam_prefixes": (
                    "INSERT INTO ipam_prefixes (id, tenant_id, vrf_id, prefix, ip_family, role, status) "
                    "VALUES (:id, :tb, :vrf, '10.99.0.0/24', 'IPv4', 'CGNAT', 'ACTIVE')",
                    {"id": uuid.uuid4(), "tb": tenant_b, "vrf": ids_b["ipam_vrfs"]},
                ),
                "ipam_ip_addresses": (
                    "INSERT INTO ipam_ip_addresses (id, tenant_id, prefix_id, address, ip_family, status) "
                    "VALUES (:id, :tb, :pfx, '10.99.0.5', 'IPv4', 'ALLOCATED')",
                    {"id": uuid.uuid4(), "tb": tenant_b, "pfx": ids_b["ipam_prefixes"]},
                ),
                "bandwidth_profiles": (
                    "INSERT INTO bandwidth_profiles (id, tenant_id, name, rate_down_kbps, rate_up_kbps) "
                    "VALUES (:id, :tb, 'bad-bw', 1000, 1000)",
                    {"id": uuid.uuid4(), "tb": tenant_b},
                ),
                "optical_boxes": (
                    "INSERT INTO optical_boxes (id, tenant_id, router_id, box_code, latitude, longitude) "
                    "VALUES (:id, :tb, :rid, 'BAD-NAP', 10.0, -66.0)",
                    {"id": uuid.uuid4(), "tb": tenant_b, "rid": ids_b["routers"]},
                ),
                "subscriber_devices": (
                    "INSERT INTO subscriber_devices (id, tenant_id, router_id, service_type, auth_backend, onu_mode, status) "
                    "VALUES (:id, :tb, :rid, 'DHCP', 'LOCAL_SECRET', 'ROUTER', 'ACTIVE')",
                    {"id": uuid.uuid4(), "tb": tenant_b, "rid": ids_b["routers"]},
                ),
                "field_installation_orders": (
                    "INSERT INTO field_installation_orders (id, tenant_id, customer_service_id, status) "
                    "VALUES (:id, :tb, :sid, 'ASSIGNED')",
                    {"id": uuid.uuid4(), "tb": tenant_b, "sid": ids_b["subscriber_devices"]},
                ),
                "fiber_cut_incidents": (
                    "INSERT INTO fiber_cut_incidents (id, tenant_id, router_id, pon_port, status, incident_summary) "
                    "VALUES (:id, :tb, :rid, '0/1/1', 'DETECTED', 'bad')",
                    {"id": uuid.uuid4(), "tb": tenant_b, "rid": ids_b["routers"]},
                ),
                "golden_config_templates": (
                    "INSERT INTO golden_config_templates (id, tenant_id, name, network_role, baseline_rsc_content) "
                    "VALUES (:id, :tb, 'bad-gold', 'CORE', '/system identity print')",
                    {"id": uuid.uuid4(), "tb": tenant_b},
                ),
                "sdwan_spoke_tunnels": (
                    "INSERT INTO sdwan_spoke_tunnels (id, tenant_id, hub_router_id, spoke_router_id, spoke_name, allocated_subnet, hub_endpoint, spoke_public_key) "
                    "VALUES (:id, :tb, :rid, :rid, 'bad', '10.201.0.0/30', '1.1.1.1:51820', 'key')",
                    {"id": uuid.uuid4(), "tb": tenant_b, "rid": ids_b["routers"]},
                ),
                "sla_probe_metrics": (
                    "INSERT INTO sla_probe_metrics (id, tenant_id, router_id, target_host) VALUES (:id, :tb, :rid, '1.1.1.1')",
                    {"id": uuid.uuid4(), "tb": tenant_b, "rid": ids_b["routers"]},
                ),
            }
            assert set(insert_probes.keys()) == set(EXPECTED_RLS_TABLES)

            for tbl, (sql_stmt, params) in insert_probes.items():
                with pytest.raises((ProgrammingError, DBAPIError)) as exc_info:
                    async with conn_a.begin_nested():
                        await conn_a.execute(text(sql_stmt), params)
                assert "row-level security" in str(exc_info.value).lower() or "42501" in str(exc_info.value), (
                    f"INSERT cross-tenant en {tbl} no fue bloqueado por RLS WITH CHECK: {exc_info.value}"
                )

            # 3. UPDATE y DELETE en las 26 tablas mutables (audit_logs es WORM; tenants prohíbe DELETE)
            mutable_tables = [t for t in EXPECTED_RLS_TABLES if t != "audit_logs"]
            for tbl in mutable_tables:
                pk_col = "router_id" if tbl == "router_credentials_vault" else "id"
                upd_col = "name" if tbl == "tenants" else "tenant_id"
                upd_foreign = await conn_a.execute(
                    text(f"UPDATE {tbl} SET {upd_col} = {upd_col} WHERE {pk_col} = :pk"),
                    {"pk": ids_b[tbl]},
                )
                assert upd_foreign.rowcount == 0, f"Fuga RLS UPDATE en {tbl}: modificó fila de Tenant B"

                async with conn_a.begin_nested():
                    upd_own = await conn_a.execute(
                        text(f"UPDATE {tbl} SET {upd_col} = {upd_col} WHERE {pk_col} = :pk"),
                        {"pk": ids_a[tbl]},
                    )
                    assert upd_own.rowcount == 1, f"Tenant A no pudo actualizar su propia fila en {tbl}"

                if tbl == "tenants":
                    with pytest.raises((ProgrammingError, DBAPIError)):
                        async with conn_a.begin_nested():
                            await conn_a.execute(text("DELETE FROM tenants WHERE id = :pk"), {"pk": ids_b[tbl]})
                else:
                    del_foreign = await conn_a.execute(
                        text(f"DELETE FROM {tbl} WHERE {pk_col} = :pk"),
                        {"pk": ids_b[tbl]},
                    )
                    assert del_foreign.rowcount == 0, f"Fuga RLS DELETE en {tbl}: eliminó fila de Tenant B"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_postgres_audit_logs_worm_trigger_and_seq_num_concurrency() -> None:
    """Verifica bloqueo WORM (rosgrid_app REVOKE + trigger trg_immutable_audit_logs) y unicidad de seq_num."""
    engine = create_async_engine(_db_url(), echo=False)
    tenant_id = uuid.uuid4()
    suffix = tenant_id.hex[:8]
    audit_ids: list[uuid.UUID] = []
    try:
        async with AsyncSession(engine, expire_on_commit=False) as seed_session:
            async with seed_session.begin():
                await set_tenant_context(seed_session, tenant_id, is_superadmin=True)
                seed_session.add(Tenant(id=tenant_id, slug=f"worm-{suffix}", name=f"WORM {suffix}"))

        async def _insert_concurrent_audit(idx: int) -> uuid.UUID:
            async with AsyncSession(engine, expire_on_commit=False) as s:
                await set_tenant_context(s, tenant_id, is_superadmin=False)
                entry = await write_audit_log(
                    session=s,
                    tenant_id=tenant_id,
                    actor_username=f"worm_actor_{idx}",
                    actor_role=SystemRoleEnum.TENANT_ADMIN,
                    actor_ip="10.0.0.10",
                    event_category="SECURITY",
                    event_action=f"CONCURRENT_WORM_{idx}",
                    status_code=200,
                )
                await s.commit()
                return entry.id

        audit_ids = list(await asyncio.gather(*[_insert_concurrent_audit(i) for i in range(10)]))
        assert len(audit_ids) == 10

        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "SELECT set_config('app.current_tenant_id', :tid, true), "
                    "set_config('app.is_superadmin_global', 'false', true)"
                ),
                {"tid": str(tenant_id)},
            )
            seq_rows = (
                await conn.execute(
                    text("SELECT id, seq_num FROM audit_logs WHERE tenant_id = :tid ORDER BY seq_num ASC"),
                    {"tid": tenant_id},
                )
            ).fetchall()
            assert len(seq_rows) == 10
            seq_nums = [int(r[1]) for r in seq_rows]
            assert len(set(seq_nums)) == 10, f"seq_num duplicado en concurrencia: {seq_nums}"
            assert all(n > 0 for n in seq_nums)
            assert seq_nums == sorted(seq_nums)

        target_audit_id = audit_ids[0]

        # 1. Rechazo por REVOKE bajo rosgrid_app
        async with engine.begin() as app_conn:
            await app_conn.execute(text("SET LOCAL ROLE rosgrid_app"))
            await app_conn.execute(
                text("SELECT set_config('app.current_tenant_id', :tid, true)"),
                {"tid": str(tenant_id)},
            )
            with pytest.raises((ProgrammingError, DBAPIError)):
                async with app_conn.begin_nested():
                    await app_conn.execute(
                        text("UPDATE audit_logs SET status_code = 500 WHERE id = :aid"),
                        {"aid": target_audit_id},
                    )
            with pytest.raises((ProgrammingError, DBAPIError)):
                async with app_conn.begin_nested():
                    await app_conn.execute(
                        text("DELETE FROM audit_logs WHERE id = :aid"),
                        {"aid": target_audit_id},
                    )

        # 2. Rechazo real por trigger WORM (trg_immutable_audit_logs) incluso como propietario de la tabla
        owner_engine = create_async_engine(_admin_db_url(), echo=False)
        try:
            async with owner_engine.begin() as owner_conn:
                await owner_conn.execute(
                    text(
                        "SELECT set_config('app.current_tenant_id', :tid, true), "
                        "set_config('app.is_superadmin_global', 'true', true)"
                    ),
                    {"tid": str(tenant_id)},
                )
                with pytest.raises(DBAPIError) as upd_exc:
                    async with owner_conn.begin_nested():
                        await owner_conn.execute(
                            text("UPDATE audit_logs SET status_code = 500 WHERE id = :aid"),
                            {"aid": target_audit_id},
                        )
                assert "inmutable" in str(upd_exc.value).lower() or "worm" in str(upd_exc.value).lower()

                with pytest.raises(DBAPIError) as del_exc:
                    async with owner_conn.begin_nested():
                        await owner_conn.execute(
                            text("DELETE FROM audit_logs WHERE id = :aid"),
                            {"aid": target_audit_id},
                        )
                assert "inmutable" in str(del_exc.value).lower() or "worm" in str(del_exc.value).lower()
        finally:
            await owner_engine.dispose()
    finally:
        await engine.dispose()
