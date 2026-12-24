"""The reading shelf: which books are being read now, and what is up next.

Both columns are nullable and unindexed on purpose. The previous release runs
on this schema unchanged (it neither reads nor writes them), and only a handful
of books per library ever have a value.

Revision ID: 0007_reading_shelf
Revises: 0006_fallbacks
Create Date: 2026-12-23
"""

import sqlalchemy as sa
from alembic import op

revision = "0007_reading_shelf"
down_revision = "0006_fallbacks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Plain ADD COLUMN rather than a batch rebuild: SQLite adds nullable
    # columns in place, which leaves the expression indexes on books alone.
    op.add_column("books", sa.Column("reading_since", sa.DateTime()))
    op.add_column("books", sa.Column("queue_position", sa.Integer()))


def downgrade() -> None:
    op.drop_column("books", "queue_position")
    op.drop_column("books", "reading_since")
