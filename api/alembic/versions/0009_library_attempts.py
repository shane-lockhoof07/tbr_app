"""Count how often a download was started, to stop trying one that never ends well.

The previous release runs on this schema unchanged: it doesn't know the
column, which has a default.

Revision ID: 0009_library_attempts
Revises: 0008_digital_library
Create Date: 2026-12-30
"""

import sqlalchemy as sa
from alembic import op

revision = "0009_library_attempts"
down_revision = "0008_digital_library"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # In place, no batch rebuild: SQLite adds a column with a default directly.
    op.add_column("library_items", sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")))


def downgrade() -> None:
    op.drop_column("library_items", "attempts")
