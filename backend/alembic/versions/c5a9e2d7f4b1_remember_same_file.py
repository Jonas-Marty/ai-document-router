"""a document keeps the hash it was found with, and which earlier document had the same bytes

Revision ID: c5a9e2d7f4b1
Revises: b7e4c2a9d1f6
Create Date: 2026-12-07 14:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c5a9e2d7f4b1"
down_revision: str | Sequence[str] | None = "b7e4c2a9d1f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("document") as batch:
        batch.add_column(sa.Column("original_hash", sa.String(), nullable=True))
        batch.add_column(sa.Column("same_file_as_id", sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("document") as batch:
        batch.drop_column("same_file_as_id")
        batch.drop_column("original_hash")
