"""a document can be dismissed: out of the queue, its file left where it is

Revision ID: d9f2b6e4a8c1
Revises: c7e1a9d3f5b2
Create Date: 2026-12-02 09:00:00.000000

SQLite stores the enum as a VARCHAR sized to its longest value, so the column is rebuilt to fit
"dismissed" -- SQLite would not enforce the length, but the model and the schema should agree.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d9f2b6e4a8c1"
down_revision: str | Sequence[str] | None = "c7e1a9d3f5b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BEFORE = ("pending", "skipped", "moved", "trashed", "failed")
AFTER = (*BEFORE, "dismissed")


def upgrade() -> None:
    with op.batch_alter_table("document") as batch:
        batch.alter_column(
            "status",
            existing_type=sa.Enum(*BEFORE, name="documentstatus"),
            type_=sa.Enum(*AFTER, name="documentstatus"),
            existing_nullable=False,
        )


def downgrade() -> None:
    # Back in the queue: the files never moved, so that is where they were before.
    op.execute("UPDATE document SET status = 'pending' WHERE status = 'dismissed'")
    with op.batch_alter_table("document") as batch:
        batch.alter_column(
            "status",
            existing_type=sa.Enum(*AFTER, name="documentstatus"),
            type_=sa.Enum(*BEFORE, name="documentstatus"),
            existing_nullable=False,
        )
