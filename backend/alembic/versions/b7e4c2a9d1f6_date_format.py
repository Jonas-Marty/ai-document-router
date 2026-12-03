"""each user chooses how dates are shown and typed

Revision ID: b7e4c2a9d1f6
Revises: e2a7c4f9b3d6
Create Date: 2026-12-03 07:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b7e4c2a9d1f6"
down_revision: str | Sequence[str] | None = "e2a7c4f9b3d6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("app_settings") as batch:
        batch.add_column(
            sa.Column("date_format", sa.String(), nullable=False, server_default="yyyy-MM-dd")
        )


def downgrade() -> None:
    with op.batch_alter_table("app_settings") as batch:
        batch.drop_column("date_format")
