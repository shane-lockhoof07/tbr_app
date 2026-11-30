"""Users, sessions, sharing, audit log; every book gets an owner.

Existing books and assets are assigned to a placeholder admin, `owner`, which
has no password and so cannot sign in. `python -m app.cli create-admin` then
claims it (renames it and sets a password), so the books land in the real
admin's library without being copied. On a fresh install there are no books
and no placeholder is created.

Batch mode rebuilds the books and immich_assets tables. Alembic cannot carry
expression or partial indexes across that rebuild, so every index on those
tables is dropped first and recreated afterwards.

Revision ID: 0002_users_and_roles
Revises: 0001_baseline
Create Date: 2026-11-29
"""

import uuid
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "0002_users_and_roles"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None

OLD_BOOK_INDEXES = [
    "idx_books_finished_added",
    "idx_books_title",
    "idx_books_title_norm",
    "idx_books_genre",
    "idx_books_series",
    "idx_books_rating",
    "idx_books_needs_review",
    "idx_books_isbn13",
]


def _create_book_indexes() -> None:
    op.create_index(
        "idx_books_owner_finished_added",
        "books",
        ["owner_id", sa.text("(is_read OR is_listened)"), sa.text("date_added DESC")],
    )
    op.create_index("idx_books_owner_title", "books", ["owner_id", sa.text("lower(title)")])
    op.create_index("idx_books_owner_title_norm", "books", ["owner_id", "title_norm"])
    op.create_index("idx_books_genre", "books", ["owner_id", "genre", sa.text("lower(title)")])
    op.create_index("idx_books_series", "books", ["owner_id", "series_name", "series_position"])
    op.create_index(
        "idx_books_rating", "books", ["owner_id", sa.text("rating DESC")],
        sqlite_where=sa.text("rating IS NOT NULL"),
    )
    op.create_index(
        "idx_books_needs_review", "books", ["owner_id"],
        sqlite_where=sa.text("needs_review"),
    )
    op.create_index(
        "idx_books_owner_isbn13", "books", ["owner_id", "isbn13"], unique=True,
        sqlite_where=sa.text("isbn13 IS NOT NULL"),
    )
    op.create_index("idx_books_immich_asset", "books", ["immich_asset_id"])


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("username", sa.String(64), nullable=False, unique=True),
        sa.Column("display_name", sa.String(128), nullable=False),
        sa.Column("password_hash", sa.Text()),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("oidc_sub", sa.Text(), unique=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_login_at", sa.DateTime()),
    )
    op.create_table(
        "sessions",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False),
        sa.Column("user_agent", sa.String(256)),
        sa.Column("ip", sa.String(64)),
    )
    op.create_index("idx_sessions_user", "sessions", ["user_id"])
    op.create_table(
        "shelf_shares",
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("viewer_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("idx_shelf_shares_viewer", "shelf_shares", ["viewer_id"])
    op.create_table(
        "audit_log",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("target_type", sa.String(32)),
        sa.Column("target_id", sa.String(64)),
        sa.Column("ip", sa.String(64)),
        sa.Column("detail", sa.JSON()),
        sa.Column("success", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.create_index("idx_audit_at", "audit_log", [sa.text("at DESC")])
    op.create_index("idx_audit_actor", "audit_log", ["actor_id"])

    # --- give existing rows an owner ---
    conn = op.get_bind()
    has_rows = conn.execute(
        sa.text("SELECT EXISTS(SELECT 1 FROM books) OR EXISTS(SELECT 1 FROM immich_assets)")
    ).scalar()
    owner_id = None
    if has_rows:
        owner_id = uuid.uuid4()
        users = sa.table(
            "users",
            sa.column("id", sa.Uuid()),
            sa.column("username", sa.String()),
            sa.column("display_name", sa.String()),
            sa.column("role", sa.String()),
            sa.column("is_active", sa.Boolean()),
            sa.column("created_at", sa.DateTime()),
        )
        op.bulk_insert(users, [{
            "id": owner_id,
            "username": "owner",
            "display_name": "Owner",
            "role": "admin",
            "is_active": True,
            "created_at": datetime.now(timezone.utc).replace(tzinfo=None),
        }])

    for name in OLD_BOOK_INDEXES:
        op.drop_index(name, table_name="books")
    op.drop_index("idx_immich_assets_status", table_name="immich_assets")

    for table in ("books", "immich_assets"):
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("owner_id", sa.Uuid(), nullable=True))
        if owner_id is not None:
            conn.execute(
                sa.text(f"UPDATE {table} SET owner_id = :owner").bindparams(
                    sa.bindparam("owner", owner_id, type_=sa.Uuid())
                )
            )
        with op.batch_alter_table(table) as batch:
            batch.alter_column("owner_id", existing_type=sa.Uuid(), nullable=False)
            batch.create_foreign_key(f"fk_{table}_owner_id_users", "users", ["owner_id"], ["id"])

    _create_book_indexes()
    op.create_index("idx_immich_assets_status", "immich_assets", ["status"])


def downgrade() -> None:
    for name in (
        "idx_books_owner_finished_added", "idx_books_owner_title", "idx_books_owner_title_norm",
        "idx_books_genre", "idx_books_series", "idx_books_rating", "idx_books_needs_review",
        "idx_books_owner_isbn13", "idx_books_immich_asset",
    ):
        op.drop_index(name, table_name="books")
    op.drop_index("idx_immich_assets_status", table_name="immich_assets")
    for table in ("books", "immich_assets"):
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(f"fk_{table}_owner_id_users", type_="foreignkey")
            batch.drop_column("owner_id")
    op.drop_table("audit_log")
    op.drop_table("shelf_shares")
    op.drop_table("sessions")
    op.drop_table("users")
    op.create_index(
        "idx_books_finished_added", "books",
        [sa.text("(is_read OR is_listened)"), sa.text("date_added DESC")],
    )
    op.create_index("idx_books_title", "books", [sa.text("lower(title)")])
    op.create_index("idx_books_title_norm", "books", ["title_norm"])
    op.create_index("idx_books_genre", "books", ["genre", sa.text("lower(title)")])
    op.create_index("idx_books_series", "books", ["series_name", "series_position"])
    op.create_index("idx_books_rating", "books", [sa.text("rating DESC")],
                    sqlite_where=sa.text("rating IS NOT NULL"))
    op.create_index("idx_books_needs_review", "books", ["needs_review"],
                    sqlite_where=sa.text("needs_review"))
    op.create_index("idx_books_isbn13", "books", ["isbn13"], unique=True,
                    sqlite_where=sa.text("isbn13 IS NOT NULL"))
    op.create_index("idx_immich_assets_status", "immich_assets", ["status"])
