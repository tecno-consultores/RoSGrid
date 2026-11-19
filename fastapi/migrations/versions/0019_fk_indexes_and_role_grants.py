# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""0019_fk_indexes_and_role_grants

Revision ID: 0019_fk_indexes_and_role_grants
Revises: 0018_harden_rls_and_worm_seq
Create Date: 2026-11-18 10:50:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019_fk_indexes_and_role_grants"
down_revision: str | None = "0018_harden_rls_and_worm_seq"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FK_INDEXES: tuple[tuple[str, str, str], ...] = (
    ("idx_urp_assigned_by", "user_router_permissions", "assigned_by"),
    ("idx_routers_created_by", "routers", "created_by"),
    ("idx_router_tags_router_id", "router_tags", "router_id"),
    ("idx_vault_tenant_id", "router_credentials_vault", "tenant_id"),
    ("idx_vault_updated_by", "router_credentials_vault", "updated_by"),
    ("idx_maint_windows_tenant_id", "maintenance_windows", "tenant_id"),
    ("idx_maint_windows_router_id", "maintenance_windows", "router_id"),
    ("idx_maint_windows_created_by", "maintenance_windows", "created_by"),
    ("idx_ipam_vrfs_tenant_id", "ipam_vrfs", "tenant_id"),
    ("idx_ipam_prefixes_vrf_id", "ipam_prefixes", "vrf_id"),
    ("idx_ipam_ip_router_id", "ipam_ip_addresses", "router_id"),
    ("idx_sub_devices_router_id", "subscriber_devices", "router_id"),
    ("idx_sub_devices_ipv4_id", "subscriber_devices", "ipv4_address_id"),
    ("idx_sub_devices_bw_profile_id", "subscriber_devices", "bandwidth_profile_id"),
    ("idx_sub_devices_optical_box_id", "subscriber_devices", "optical_box_id"),
    ("idx_fiber_cuts_router_id", "fiber_cut_incidents", "router_id"),
    ("idx_approvals_router_id", "approval_requests", "router_id"),
    ("idx_approvals_requested_by", "approval_requests", "requested_by"),
    ("idx_approvals_reviewed_by", "approval_requests", "reviewed_by"),
    ("idx_backups_parent_id", "router_backups", "parent_backup_id"),
    ("idx_backups_triggered_by", "router_backups", "triggered_by"),
    ("idx_config_tpl_tenant_id", "config_templates", "tenant_id"),
    ("idx_config_tpl_created_by", "config_templates", "created_by"),
    ("idx_bulk_jobs_tenant_id", "bulk_jobs", "tenant_id"),
    ("idx_bulk_jobs_template_id", "bulk_jobs", "template_id"),
    ("idx_bulk_jobs_created_by", "bulk_jobs", "created_by"),
    ("idx_bulk_job_items_tenant_id", "bulk_job_items", "tenant_id"),
    ("idx_bulk_job_items_router_id", "bulk_job_items", "router_id"),
    ("idx_notif_channels_tenant_id", "notification_channels", "tenant_id"),
    ("idx_sdwan_hub_router_id", "sdwan_spoke_tunnels", "hub_router_id"),
    ("idx_sdwan_spoke_router_id", "sdwan_spoke_tunnels", "spoke_router_id"),
)


def upgrade() -> None:
    """Crea índices faltantes sobre claves foráneas y endurece permisos de rosgrid_app."""
    for idx_name, table_name, col_name in _FK_INDEXES:
        op.execute(sa.text(f"CREATE INDEX IF NOT EXISTS {idx_name} ON {table_name} ({col_name});"))

    op.execute(
        sa.text(
            """
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rosgrid_app') THEN
                    IF current_user <> 'rosgrid_app' THEN
                        EXECUTE format('GRANT rosgrid_app TO %I', current_user);
                    END IF;
                    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'tenants') THEN
                        -- Preservar INSERT en tenants para bootstrap_initial_admin y create_tenant (SET LOCAL ROLE rosgrid_app)
                        REVOKE DELETE ON TABLE tenants FROM rosgrid_app;
                    END IF;
                END IF;
            END
            $$;
            """
        )
    )


def downgrade() -> None:
    """Revierte índices de claves foráneas y permisos sobre tenants para rosgrid_app."""
    op.execute(
        sa.text(
            """
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rosgrid_app')
                   AND EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'tenants') THEN
                    GRANT DELETE ON TABLE tenants TO rosgrid_app;
                END IF;
            END
            $$;
            """
        )
    )
    for idx_name, _table_name, _col_name in reversed(_FK_INDEXES):
        op.execute(sa.text(f"DROP INDEX IF EXISTS {idx_name};"))
