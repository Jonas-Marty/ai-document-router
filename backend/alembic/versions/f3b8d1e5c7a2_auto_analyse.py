"""automatic analysis can be switched off; a document remembers that it was asked for

Revision ID: f3b8d1e5c7a2
Revises: d9f2b6e4a8c1
Create Date: 2026-12-02 11:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f3b8d1e5c7a2"
down_revision: str | Sequence[str] | None = "d9f2b6e4a8c1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("app_settings") as batch:
        batch.add_column(
            sa.Column("auto_analyse", sa.Boolean(), nullable=False, server_default="1")
        )
    with op.batch_alter_table("document") as batch:
        batch.add_column(
            sa.Column("analysis_requested", sa.Boolean(), nullable=False, server_default="0")
        )


def downgrade() -> None:
    with op.batch_alter_table("document") as batch:
        batch.drop_column("analysis_requested")
    with op.batch_alter_table("app_settings") as batch:
        batch.drop_column("auto_analyse")
