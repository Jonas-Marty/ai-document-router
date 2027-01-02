"""tokens for the owner's own agent

Revision ID: a9c3f7e1b5d2
Revises: e4c7a9d2f5b8
Create Date: 2027-01-02 17:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a9c3f7e1b5d2"
down_revision: str | Sequence[str] | None = "e4c7a9d2f5b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_token",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("token_hash", sa.String(), nullable=False),
        sa.Column("access", sa.Enum("read", "upload", "file", name="agentaccess"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_token_user_id", "agent_token", ["user_id"])
    op.create_index("ix_agent_token_token_hash", "agent_token", ["token_hash"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_agent_token_token_hash", table_name="agent_token")
    op.drop_index("ix_agent_token_user_id", table_name="agent_token")
    op.drop_table("agent_token")
