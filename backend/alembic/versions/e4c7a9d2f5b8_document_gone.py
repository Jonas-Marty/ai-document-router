"""a document whose file was deleted outside the app is marked, and gives up its path

Revision ID: e4c7a9d2f5b8
Revises: d8b3f6a1c4e7
Create Date: 2026-12-29 16:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e4c7a9d2f5b8"
down_revision: str | Sequence[str] | None = "d8b3f6a1c4e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("document") as batch:
        batch.add_column(sa.Column("gone_since", sa.DateTime(), nullable=True))
        batch.drop_constraint("uq_document_user_path", type_="unique")
    op.create_index(
        "uq_document_user_path",
        "document",
        ["user_id", "webdav_path"],
        unique=True,
        sqlite_where=sa.text("gone_since IS NULL"),
    )
    # Undo used to be switched off for good once a file was not found. A reverted document is
    # back in the queue, so on a filed one the latest entry can only be off for that reason.
    op.execute(
        """
        UPDATE history_entry SET revertible = 1
        WHERE revertible = 0
          AND document_id IN (SELECT id FROM document WHERE status IN ('moved', 'trashed'))
          AND processed_at = (
              SELECT MAX(latest.processed_at) FROM history_entry AS latest
              WHERE latest.document_id = history_entry.document_id
          )
        """
    )


def downgrade() -> None:
    op.drop_index("uq_document_user_path", table_name="document")
    # A path may have been taken over since; the old constraint allows it only once.
    op.execute(
        "UPDATE document SET webdav_path = webdav_path || ' (' || id || ')' "
        "WHERE gone_since IS NOT NULL"
    )
    with op.batch_alter_table("document") as batch:
        batch.drop_column("gone_since")
        batch.create_unique_constraint("uq_document_user_path", ["user_id", "webdav_path"])
