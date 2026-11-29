# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

"""0020_password_history_generations

Revision ID: 0020_password_history
Revises: 0019_fk_indexes_and_role_grants
Create Date: 2026-11-20 18:45:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0020_password_history"
down_revision: str | None = "0019_fk_indexes_and_role_grants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Agrega historial de contraseñas (5 generaciones DISA STIG V-222545) a users."""
    op.add_column(
        "users",
        sa.Column(
            "password_history_hashes",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.execute(sa.text("SET LOCAL app.is_superadmin_global = 'true';"))
    op.execute(
        sa.text(
            "UPDATE users SET password_history_hashes = jsonb_build_array(password_hash) "
            "WHERE jsonb_array_length(password_history_hashes) = 0 "
            "AND password_hash IS NOT NULL AND password_hash <> '';"
        )
    )


def downgrade() -> None:
    """Elimina la columna password_history_hashes de users."""
    op.drop_column("users", "password_history_hashes")
