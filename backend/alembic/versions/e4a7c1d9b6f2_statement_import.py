"""a proposal says whether the document is a bank or card statement, and its numbers

Revision ID: e4a7c1d9b6f2
Revises: d8b3f6a1c4e7
Create Date: 2026-12-29 18:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e4a7c1d9b6f2"
down_revision: str | Sequence[str] | None = "d8b3f6a1c4e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("proposal") as batch:
        batch.add_column(sa.Column("statement_kind", sa.String(), nullable=True))
        batch.add_column(sa.Column("statement_numbers", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("proposal") as batch:
        batch.drop_column("statement_numbers")
        batch.drop_column("statement_kind")
