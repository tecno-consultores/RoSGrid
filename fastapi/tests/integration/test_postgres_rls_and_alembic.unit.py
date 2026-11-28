# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""Suite de Integración Real contra PostgreSQL 17 y Alembic (RLS Multi-Tenant y Paridad de Esquema).

Se ejecuta bajo el marcador `@pytest.mark.integration` contra el contenedor `rosgrid-db`
definido en `fastapi/docker-compose.qa.yml` (`make qa-integration`).
"""

import os
import subprocess
import uuid
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.models import Base
from src.models.core import Tenant
from src.models.inventory import Router

pytestmark = pytest.mark.integration

EXPECTED_RLS_TABLES: tuple[str, ...] = (
    "users",
    "user_router_permissions",
    "routers",
    "router_tags",
    "router_credentials_vault",
    "maintenance_windows",
    "tenant_custom_roles",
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


@pytest.mark.asyncio
async def test_postgres_alembic_head_and_rls_policies_enforced() -> None:
    """Verifica que `alembic upgrade head` aplique limpiamente y las 25 tablas tengan RLS FORCE activo."""
    db_url = os.environ.get(
        "ROSGRID_DATABASE_URL",
        "postgresql+asyncpg://rosgrid_user:cambiar_en_entorno_local@rosgrid_db:5432/rosgrid",
    )
    res = subprocess.run(["alembic", "upgrade", "head"], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"Fallo en alembic upgrade head: {res.stderr}"

    engine = create_async_engine(db_url, echo=False)
    try:
        async with engine.connect() as conn:
            # 1. Verificar que todas las tablas del ORM existen físicamente en PostgreSQL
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

            # 1b. Verificar columna STIG password_history_hashes (migración 0020)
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

            # 1c. Verificar columnas de umbrales CPU configurables (migración 0021_cpu_alert_thresholds)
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

            # 2. Verificar que las 25 tablas multi-tenant tienen ENABLE y FORCE ROW LEVEL SECURITY
            for rls_table in EXPECTED_RLS_TABLES:
                assert rls_table in pg_table_map, f"Tabla RLS '{rls_table}' ausente en PostgreSQL"
                assert pg_table_map[rls_table]["rowsecurity"] is True, f"RLS inactivo en {rls_table}"
                assert pg_table_map[rls_table]["forcerowsecurity"] is True, f"FORCE RLS inactivo en {rls_table}"

            # 3. Verificar que todas las políticas RLS admiten bypass explícito de superadmin_global
            pol_rows = (
                (
                    await conn.execute(
                        text("SELECT tablename, policyname, qual FROM pg_policies WHERE schemaname = 'public'")
                    )
                )
                .mappings()
                .all()
            )
            pol_by_table = {r["tablename"]: r for r in pol_rows}

            for rls_table in EXPECTED_RLS_TABLES:
                assert rls_table in pol_by_table, f"Sin política RLS registrada en pg_policies para {rls_table}"
                qual_expr = str(pol_by_table[rls_table]["qual"] or "")
                assert "app.current_tenant_id" in qual_expr, f"Política en {rls_table} no filtra por tenant_id"
                assert "app.is_superadmin_global" in qual_expr, (
                    f"Política en {rls_table} no incluye cláusula app.is_superadmin_global"
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_postgres_rls_tenant_isolation_under_rosgrid_app_role() -> None:
    """Verifica aislamiento estricto (1 propio / 0 ajeno) entre Tenant A y Tenant B bajo SET LOCAL ROLE rosgrid_app."""
    db_url = os.environ.get(
        "ROSGRID_DATABASE_URL",
        "postgresql+asyncpg://rosgrid_user:cambiar_en_entorno_local@rosgrid_db:5432/rosgrid",
    )
    engine = create_async_engine(db_url, echo=False)
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    router_a = uuid.uuid4()
    router_b = uuid.uuid4()
    suffix = tenant_a.hex[:8]
    try:
        async with AsyncSession(engine, expire_on_commit=False) as seed_session:
            async with seed_session.begin():
                seed_session.add_all(
                    [
                        Tenant(id=tenant_a, slug=f"rls-a-{suffix}", name=f"Tenant A {suffix}"),
                        Tenant(id=tenant_b, slug=f"rls-b-{suffix}", name=f"Tenant B {suffix}"),
                        Router(
                            id=router_a,
                            tenant_id=tenant_a,
                            display_name=f"RLS-R1-A-{suffix}",
                            api_base_url=f"https://rls-a-{suffix}.local:443",
                            api_port=443,
                            network_role="CORE",
                            physical_location="Rack-A",
                            online_since_date=date(2026, 1, 1),
                            serial_number=f"SN-RLSA-{suffix}",
                        ),
                        Router(
                            id=router_b,
                            tenant_id=tenant_b,
                            display_name=f"RLS-R2-B-{suffix}",
                            api_base_url=f"https://rls-b-{suffix}.local:443",
                            api_port=443,
                            network_role="CORE",
                            physical_location="Rack-B",
                            online_since_date=date(2026, 1, 1),
                            serial_number=f"SN-RLSB-{suffix}",
                        ),
                    ]
                )

        # Contexto Tenant A: ve su router (1) y NO ve el de Tenant B (0)
        async with engine.begin() as conn_a:
            await conn_a.execute(text("SET LOCAL ROLE rosgrid_app"))
            await conn_a.execute(
                text(
                    "SELECT set_config('app.current_tenant_id', :tid, true), set_config('app.is_superadmin_global', 'false', true)"
                ),
                {"tid": str(tenant_a)},
            )
            own_a = await conn_a.execute(
                text("SELECT count(*) FROM routers WHERE id = :rid"),
                {"rid": router_a},
            )
            assert own_a.scalar() == 1
            foreign_a = await conn_a.execute(
                text("SELECT count(*) FROM routers WHERE id = :rid"),
                {"rid": router_b},
            )
            assert foreign_a.scalar() == 0

        # Contexto Tenant B: ve su router (1) y NO ve el de Tenant A (0)
        async with engine.begin() as conn_b:
            await conn_b.execute(text("SET LOCAL ROLE rosgrid_app"))
            await conn_b.execute(
                text(
                    "SELECT set_config('app.current_tenant_id', :tid, true), set_config('app.is_superadmin_global', 'false', true)"
                ),
                {"tid": str(tenant_b)},
            )
            own_b = await conn_b.execute(
                text("SELECT count(*) FROM routers WHERE id = :rid"),
                {"rid": router_b},
            )
            assert own_b.scalar() == 1
            foreign_b = await conn_b.execute(
                text("SELECT count(*) FROM routers WHERE id = :rid"),
                {"rid": router_a},
            )
            assert foreign_b.scalar() == 0
    finally:
        async with engine.begin() as cleanup_conn:
            await cleanup_conn.execute(text("SELECT set_config('app.is_superadmin_global', 'true', true)"))
            await cleanup_conn.execute(
                text("DELETE FROM routers WHERE id = :ra OR id = :rb"),
                {"ra": router_a, "rb": router_b},
            )
            await cleanup_conn.execute(
                text("DELETE FROM tenants WHERE id = :ta OR id = :tb"),
                {"ta": tenant_a, "tb": tenant_b},
            )
        await engine.dispose()
