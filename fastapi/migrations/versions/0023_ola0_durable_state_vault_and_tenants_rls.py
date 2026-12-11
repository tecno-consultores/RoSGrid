# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""0023_ola0_durable_state_vault_and_tenants_rls

Revision ID: 0023_ola0_durable_rls_vault
Revises: 0022_rbac_overrides_hardening
Create Date: 2026-12-11 21:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0023_ola0_durable_rls_vault"
down_revision: str | None = "0022_rbac_overrides_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Persiste estados de negocio en PG17, añade pending_password al Vault y activa FORCE RLS en tenants (27/27)."""
    # 1. Columnas duraderas en tenants (REQ-005 / CONS-02)
    op.add_column(
        "tenants",
        sa.Column("siem_config_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "tenants",
        sa.Column("cis_policies_config_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "tenants",
        sa.Column("public_registration_enabled", sa.Boolean(), nullable=True),
    )

    # 2. Historial CIS aplicado por router en PG17 (REQ-005 / CONS-02)
    op.add_column(
        "routers",
        sa.Column("cis_applied_state_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )

    # 3. Columnas de rotación atómica en router_credentials_vault (REQ-006 / CONS-05)
    op.add_column("router_credentials_vault", sa.Column("pending_password_ciphertext", sa.LargeBinary(), nullable=True))
    op.add_column("router_credentials_vault", sa.Column("pending_password_iv", sa.LargeBinary(), nullable=True))
    op.add_column("router_credentials_vault", sa.Column("pending_password_tag", sa.LargeBinary(), nullable=True))
    op.add_column(
        "router_credentials_vault",
        sa.Column("pending_rotation_started_at", sa.DateTime(timezone=True), nullable=True),
    )

    # 4. Tablas de sistema globales duraderas (REQ-005 / CONS-02) con FORCE RLS
    op.create_table(
        "system_runtime_settings",
        sa.Column("key", sa.String(128), primary_key=True),
        sa.Column(
            "value_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_table(
        "system_cve_catalog",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column(
            "catalog_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "unanalyzed_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("source_url", sa.String(512), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )

    # 5. FORCE ROW LEVEL SECURITY en tabla raíz tenants (27/27 tablas tenant-scoped, REQ-009 / CONS-04)
    op.execute(sa.text("ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;"))
    op.execute(sa.text("ALTER TABLE tenants FORCE ROW LEVEL SECURITY;"))
    op.execute(
        sa.text(
            """
            CREATE POLICY tenant_isolation_tenants ON tenants
            USING (
                current_setting('app.is_superadmin_global', true) = 'true'
                OR id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
            )
            WITH CHECK (
                current_setting('app.is_superadmin_global', true) = 'true'
                OR id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
            );
            """
        )
    )

    # 6. FORCE RLS en tablas de sistema globales
    op.execute(sa.text("ALTER TABLE system_runtime_settings ENABLE ROW LEVEL SECURITY;"))
    op.execute(sa.text("ALTER TABLE system_runtime_settings FORCE ROW LEVEL SECURITY;"))
    op.execute(
        sa.text(
            """
            CREATE POLICY system_runtime_settings_select ON system_runtime_settings
            FOR SELECT
            USING (true);
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE POLICY system_runtime_settings_write ON system_runtime_settings
            FOR ALL
            USING (current_setting('app.is_superadmin_global', true) = 'true')
            WITH CHECK (current_setting('app.is_superadmin_global', true) = 'true');
            """
        )
    )

    op.execute(sa.text("ALTER TABLE system_cve_catalog ENABLE ROW LEVEL SECURITY;"))
    op.execute(sa.text("ALTER TABLE system_cve_catalog FORCE ROW LEVEL SECURITY;"))
    op.execute(
        sa.text(
            """
            CREATE POLICY system_cve_catalog_select ON system_cve_catalog
            FOR SELECT
            USING (true);
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE POLICY system_cve_catalog_write ON system_cve_catalog
            FOR ALL
            USING (
                current_setting('app.is_superadmin_global', true) = 'true'
                OR NULLIF(current_setting('app.current_tenant_id', true), '') IS NOT NULL
            )
            WITH CHECK (
                current_setting('app.is_superadmin_global', true) = 'true'
                OR NULLIF(current_setting('app.current_tenant_id', true), '') IS NOT NULL
            );
            """
        )
    )

    # 7. Privilegios mínimos explícitos para rol de aplicación rosgrid_app
    op.execute(
        sa.text(
            """
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rosgrid_app') THEN
                    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE system_runtime_settings TO rosgrid_app;
                    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE system_cve_catalog TO rosgrid_app;
                END IF;
            END
            $$;
            """
        )
    )


def downgrade() -> None:
    """Revierte RLS en tenants, tablas globales duraderas y columnas añadidas en Ola 0."""
    op.execute(sa.text("DROP POLICY IF EXISTS system_cve_catalog_write ON system_cve_catalog;"))
    op.execute(sa.text("DROP POLICY IF EXISTS system_cve_catalog_select ON system_cve_catalog;"))
    op.execute(sa.text("ALTER TABLE system_cve_catalog NO FORCE ROW LEVEL SECURITY;"))
    op.execute(sa.text("ALTER TABLE system_cve_catalog DISABLE ROW LEVEL SECURITY;"))
    op.drop_table("system_cve_catalog")

    op.execute(sa.text("DROP POLICY IF EXISTS system_runtime_settings_write ON system_runtime_settings;"))
    op.execute(sa.text("DROP POLICY IF EXISTS system_runtime_settings_select ON system_runtime_settings;"))
    op.execute(sa.text("ALTER TABLE system_runtime_settings NO FORCE ROW LEVEL SECURITY;"))
    op.execute(sa.text("ALTER TABLE system_runtime_settings DISABLE ROW LEVEL SECURITY;"))
    op.drop_table("system_runtime_settings")

    op.execute(sa.text("DROP POLICY IF EXISTS tenant_isolation_tenants ON tenants;"))
    op.execute(sa.text("ALTER TABLE tenants NO FORCE ROW LEVEL SECURITY;"))
    op.execute(sa.text("ALTER TABLE tenants DISABLE ROW LEVEL SECURITY;"))

    op.drop_column("router_credentials_vault", "pending_rotation_started_at")
    op.drop_column("router_credentials_vault", "pending_password_tag")
    op.drop_column("router_credentials_vault", "pending_password_iv")
    op.drop_column("router_credentials_vault", "pending_password_ciphertext")

    op.drop_column("routers", "cis_applied_state_json")

    op.drop_column("tenants", "public_registration_enabled")
    op.drop_column("tenants", "cis_policies_config_json")
    op.drop_column("tenants", "siem_config_json")
