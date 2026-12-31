"""Find the latest catalogue import by index, not by reading all 79,000 rows.

It is asked every time the shelves open. The previous release runs on this
schema unchanged: SQLite keeps the index up to date for it.

Revision ID: 0010_catalogue_batch
Revises: 0009_library_attempts
Create Date: 2026-12-30
"""

from alembic import op

revision = "0010_catalogue_batch"
down_revision = "0009_library_attempts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("idx_gutenberg_batch", "gutenberg_books", ["batch"])


def downgrade() -> None:
    op.drop_index("idx_gutenberg_batch", "gutenberg_books")
