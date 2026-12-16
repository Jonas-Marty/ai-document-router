"""proposals carry the amount to pay; settings hold a Cash-Flow connection; filed documents
remember the Cash-Flow transaction they were linked to

Revision ID: a6d3f9c2e8b4
Revises: c5a9e2d7f4b1
Create Date: 2026-12-15 21:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a6d3f9c2e8b4"
down_revision: str | Sequence[str] | None = "c5a9e2d7f4b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("proposal") as batch:
        batch.add_column(sa.Column("amount", sa.String(), nullable=True))
        batch.add_column(sa.Column("currency", sa.String(), nullable=True))
        batch.add_column(sa.Column("due_date", sa.Date(), nullable=True))

    with op.batch_alter_table("app_settings") as batch:
        batch.add_column(
            sa.Column("cashflow_base_url", sa.String(), nullable=False, server_default="")
        )
        batch.add_column(sa.Column("cashflow_token_encrypted", sa.LargeBinary(), nullable=True))
        batch.add_column(
            sa.Column("cashflow_days_before", sa.Integer(), nullable=False, server_default="3")
        )
        batch.add_column(
            sa.Column("cashflow_days_after", sa.Integer(), nullable=False, server_default="45")
        )
        batch.add_column(
            sa.Column("cashflow_preselect", sa.Boolean(), nullable=False, server_default="1")
        )
        batch.add_column(
            sa.Column("cashflow_close_amounts", sa.Boolean(), nullable=False, server_default="1")
        )
        batch.add_column(
            sa.Column("cashflow_account_ids", sa.JSON(), nullable=False, server_default="[]")
        )

    op.create_table(
        "cashflow_link",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("document_id", sa.String(), nullable=False),
        sa.Column("transaction_id", sa.String(), nullable=False),
        sa.Column("attachment_id", sa.String(), nullable=True),
        sa.Column("sender", sa.String(), nullable=True),
        sa.Column("description", sa.String(), nullable=True),
        sa.Column("linked_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"]),
        sa.ForeignKeyConstraint(["document_id"], ["document.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_cashflow_link_user_id", "cashflow_link", ["user_id"])
    op.create_index("ix_cashflow_link_document_id", "cashflow_link", ["document_id"])


def downgrade() -> None:
    op.drop_index("ix_cashflow_link_document_id", table_name="cashflow_link")
    op.drop_index("ix_cashflow_link_user_id", table_name="cashflow_link")
    op.drop_table("cashflow_link")
    with op.batch_alter_table("app_settings") as batch:
        for column in (
            "cashflow_account_ids",
            "cashflow_close_amounts",
            "cashflow_preselect",
            "cashflow_days_after",
            "cashflow_days_before",
            "cashflow_token_encrypted",
            "cashflow_base_url",
        ):
            batch.drop_column(column)
    with op.batch_alter_table("proposal") as batch:
        batch.drop_column("due_date")
        batch.drop_column("currency")
        batch.drop_column("amount")
