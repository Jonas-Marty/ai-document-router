"""a text-layer reading can keep the page's layout

Revision ID: e2a7c4f9b3d6
Revises: f3b8d1e5c7a2
Create Date: 2026-12-02 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e2a7c4f9b3d6"
down_revision: str | Sequence[str] | None = "f3b8d1e5c7a2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("ai_configuration") as batch:
        batch.add_column(
            sa.Column("reading_layout", sa.Boolean(), nullable=False, server_default="0")
        )


def downgrade() -> None:
    with op.batch_alter_table("ai_configuration") as batch:
        batch.drop_column("reading_layout")
