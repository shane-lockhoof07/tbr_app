"""The digital library: catalogue, finds, downloads, reader accounts, progress,
e-reader links.

New tables only, so the previous release runs on this schema unchanged.

Revision ID: 0008_digital_library
Revises: 0007_reading_shelf
Create Date: 2026-12-29
"""

import sqlalchemy as sa
from alembic import op

revision = "0008_digital_library"
down_revision = "0007_reading_shelf"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gutenberg_books",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("title_key", sa.Text(), nullable=False),
        sa.Column("authors", sa.JSON(), nullable=False),
        sa.Column("language", sa.String(32), nullable=False),
        sa.Column("batch", sa.Integer(), nullable=False),
    )
    op.create_index("idx_gutenberg_title_key", "gutenberg_books", ["title_key"])
    op.create_table(
        "book_library",
        sa.Column("book_id", sa.Uuid(), sa.ForeignKey("books.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("lookup_key", sa.Text(), nullable=False),
        sa.Column("ebooks", sa.JSON(), nullable=False),
        sa.Column("audiobooks", sa.JSON(), nullable=False),
        sa.Column("answers", sa.JSON(), nullable=False),
        sa.Column("catalog_batch", sa.Integer()),
        sa.Column("audio_checked_at", sa.DateTime()),
        sa.Column("ask_keep", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "library_items",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("source_id", sa.String(128), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("authors", sa.JSON(), nullable=False),
        sa.Column("narrator", sa.Text()),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("path", sa.Text()),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("done_bytes", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("error", sa.Text()),
        sa.Column("warning", sa.Text()),
        sa.Column("reader_ref", sa.Text()),
        sa.Column("added_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("ready_at", sa.DateTime()),
    )
    op.create_index("idx_library_items_source", "library_items", ["kind", "source_id"], unique=True)
    op.create_table(
        "reader_connections",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("app", sa.String(32), primary_key=True),
        sa.Column("api_key_ciphertext", sa.Text(), nullable=False),
        sa.Column("key_last4", sa.String(4)),
        sa.Column("checked_at", sa.DateTime()),
        sa.Column("error", sa.Text()),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "reader_progress",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column(
            "item_id", sa.Integer(), sa.ForeignKey("library_items.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("fraction", sa.Float(), nullable=False),
        sa.Column("finished", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "ereader_links",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("secret_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_used_at", sa.DateTime()),
    )


def downgrade() -> None:
    for table in (
        "ereader_links", "reader_progress", "reader_connections", "library_items", "book_library", "gutenberg_books",
    ):
        op.drop_table(table)
