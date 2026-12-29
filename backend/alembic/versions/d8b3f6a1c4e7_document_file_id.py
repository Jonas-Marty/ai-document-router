"""a document keeps Nextcloud's file id, so a rename outside the app can be followed

Revision ID: d8b3f6a1c4e7
Revises: a6d3f9c2e8b4
Create Date: 2026-12-29 14:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d8b3f6a1c4e7"
down_revision: str | Sequence[str] | None = "a6d3f9c2e8b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("document") as batch:
        batch.add_column(sa.Column("file_id", sa.String(), nullable=True))
        batch.create_index("ix_document_file_id", ["file_id"])


def downgrade() -> None:
    with op.batch_alter_table("document") as batch:
        batch.drop_index("ix_document_file_id")
        batch.drop_column("file_id")
