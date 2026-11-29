# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""0022_rbac_overrides_and_schema_hardening

Revision ID: 0022_rbac_overrides_hardening
Revises: 0021_cpu_alert_thresholds
Create Date: 2026-11-28 20:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0022_rbac_overrides_hardening"
down_revision: str | None = "0021_cpu_alert_thresholds"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Crea tabla tenant_rbac_role_overrides bajo FORCE RLS y endurece índices/estado de aprobaciones."""
    op.create_table(
        "tenant_rbac_role_overrides",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("role_name", sa.String(64), nullable=False),
        sa.Column(
            "permissions_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "updated_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("tenant_id", "role_name", name="uq_tenant_rbac_role_override"),
    )

    op.execute(sa.text("ALTER TABLE tenant_rbac_role_overrides ENABLE ROW LEVEL SECURITY;"))
    op.execute(sa.text("ALTER TABLE tenant_rbac_role_overrides FORCE ROW LEVEL SECURITY;"))
    op.execute(
        sa.text(
            """
            CREATE POLICY tenant_isolation_rbac_role_overrides ON tenant_rbac_role_overrides
            USING (
                current_setting('app.is_superadmin_global', true) = 'true'
                OR tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
            )
            WITH CHECK (
                current_setting('app.is_superadmin_global', true) = 'true'
                OR tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
            );
            """
        )
    )
    op.execute(
        sa.text(
            """
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rosgrid_app') THEN
                    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE tenant_rbac_role_overrides TO rosgrid_app;
                END IF;
            END
            $$;
            """
        )
    )

    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS idx_ipam_ip_soft_locked_expiry "
            "ON ipam_ip_addresses (prefix_id, soft_lock_until) "
            "WHERE status = 'SOFT_LOCKED';"
        )
    )

    # Estado atómico intermedio para liberar bloqueos SELECT ... FOR UPDATE antes de I/O MikroTik
    op.execute(sa.text("ALTER TYPE approval_status_enum ADD VALUE IF NOT EXISTS 'EXECUTING';"))
    # Permitir atribución real de reviewed_by en auto-aprobación/rechazo exclusivo de SUPERADMIN_GLOBAL
    op.execute(sa.text("ALTER TABLE approval_requests DROP CONSTRAINT IF EXISTS chk_maker_not_checker;"))


def downgrade() -> None:
    """Revierte overrides RBAC, índice parcial SOFT_LOCKED y cambios sobre approval_requests."""
    op.execute(sa.text("SET LOCAL app.is_superadmin_global = 'true';"))
    op.execute(
        sa.text(
            "UPDATE approval_requests SET reviewed_by = NULL "
            "WHERE reviewed_by IS NOT NULL AND requested_by = reviewed_by;"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE approval_requests ADD CONSTRAINT chk_maker_not_checker "
            "CHECK (reviewed_by IS NULL OR requested_by <> reviewed_by);"
        )
    )
    op.execute(
        sa.text(
            """
            UPDATE approval_requests
            SET status = 'APPROVED_EXECUTION_FAILED'
            WHERE status::text = 'EXECUTING';
            ALTER TABLE approval_requests ALTER COLUMN status DROP DEFAULT;
            ALTER TYPE approval_status_enum RENAME TO approval_status_enum_old;
            CREATE TYPE approval_status_enum AS ENUM (
                'PENDING',
                'APPROVED_AND_EXECUTED',
                'APPROVED_EXECUTION_FAILED',
                'REJECTED',
                'EXPIRED',
                'CANCELLED_BY_REQUESTER'
            );
            ALTER TABLE approval_requests
                ALTER COLUMN status TYPE approval_status_enum
                USING status::text::approval_status_enum;
            ALTER TABLE approval_requests
                ALTER COLUMN status SET DEFAULT 'PENDING'::approval_status_enum;
            DROP TYPE approval_status_enum_old;
            """
        )
    )
    op.execute(sa.text("DROP INDEX IF EXISTS idx_ipam_ip_soft_locked_expiry;"))
    op.execute(sa.text("DROP POLICY IF EXISTS tenant_isolation_rbac_role_overrides ON tenant_rbac_role_overrides;"))
    op.drop_table("tenant_rbac_role_overrides")
