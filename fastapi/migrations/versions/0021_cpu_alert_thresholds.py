# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""0021_cpu_alert_thresholds

Revision ID: 0021_cpu_alert_thresholds
Revises: 0020_password_history
Create Date: 2026-11-28 14:15:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021_cpu_alert_thresholds"
down_revision: str | None = "0020_password_history"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Agrega umbrales configurables de alerta CPU en tenants y overrides opcionales en routers."""
    op.add_column(
        "tenants",
        sa.Column("cpu_warning_threshold_pct", sa.SmallInteger(), nullable=False, server_default=sa.text("75")),
    )
    op.add_column(
        "tenants",
        sa.Column("cpu_critical_threshold_pct", sa.SmallInteger(), nullable=False, server_default=sa.text("90")),
    )
    op.add_column(
        "tenants",
        sa.Column("cpu_sustained_cycles", sa.SmallInteger(), nullable=False, server_default=sa.text("4")),
    )
    op.create_check_constraint(
        "ck_tenants_cpu_thresholds",
        "tenants",
        "cpu_warning_threshold_pct >= 30 "
        "AND cpu_warning_threshold_pct < cpu_critical_threshold_pct "
        "AND cpu_critical_threshold_pct <= 99",
    )
    op.create_check_constraint(
        "ck_tenants_cpu_sustained_cycles",
        "tenants",
        "cpu_sustained_cycles >= 1 AND cpu_sustained_cycles <= 20",
    )

    op.add_column(
        "routers",
        sa.Column("cpu_warning_threshold_pct", sa.SmallInteger(), nullable=True),
    )
    op.add_column(
        "routers",
        sa.Column("cpu_critical_threshold_pct", sa.SmallInteger(), nullable=True),
    )
    op.create_check_constraint(
        "ck_routers_cpu_thresholds",
        "routers",
        "(cpu_warning_threshold_pct IS NULL OR (cpu_warning_threshold_pct >= 30 AND cpu_warning_threshold_pct <= 98)) "
        "AND (cpu_critical_threshold_pct IS NULL OR (cpu_critical_threshold_pct >= 31 AND cpu_critical_threshold_pct <= 99)) "
        "AND (cpu_warning_threshold_pct IS NULL OR cpu_critical_threshold_pct IS NULL "
        "OR cpu_warning_threshold_pct < cpu_critical_threshold_pct)",
    )


def downgrade() -> None:
    """Elimina los umbrales configurables de alerta CPU en routers y tenants."""
    op.drop_constraint("ck_routers_cpu_thresholds", "routers", type_="check")
    op.drop_column("routers", "cpu_critical_threshold_pct")
    op.drop_column("routers", "cpu_warning_threshold_pct")

    op.drop_constraint("ck_tenants_cpu_sustained_cycles", "tenants", type_="check")
    op.drop_constraint("ck_tenants_cpu_thresholds", "tenants", type_="check")
    op.drop_column("tenants", "cpu_sustained_cycles")
    op.drop_column("tenants", "cpu_critical_threshold_pct")
    op.drop_column("tenants", "cpu_warning_threshold_pct")
