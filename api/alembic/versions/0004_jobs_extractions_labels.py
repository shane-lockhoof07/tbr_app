"""Jobs, versioned extractions, labels; review state on books.

Backfill, so existing data fits the new model:
- each screenshot's stored reading (immich_assets.raw_response) becomes
  extraction version 0, tier "legacy";
- books from a screenshot are linked to it, at the position whose title
  matches, when one does;
- books a person reviewed, added by hand, rated, finished or annotated are
  locked (a person has judged them, so no automated pass may change them);
- books awaiting review get the reason the old pipeline would have had:
  "weak_match" when the stored score is high, else "low_confidence".

Batch mode rebuilds `books`, so its expression and partial indexes are
dropped first and recreated after (see 0002).

Revision ID: 0004_jobs_extractions_labels
Revises: 0003_ai_settings
Create Date: 2026-11-29
"""

import json
import re

import sqlalchemy as sa
from alembic import op

revision = "0004_jobs_extractions_labels"
down_revision = "0003_ai_settings"
branch_labels = None
depends_on = None

BOOK_INDEXES = [
    "idx_books_owner_finished_added", "idx_books_owner_title", "idx_books_owner_title_norm",
    "idx_books_genre", "idx_books_series", "idx_books_rating", "idx_books_needs_review",
    "idx_books_owner_isbn13", "idx_books_immich_asset",
]


def _norm(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", (value or "").lower())).strip()


def _create_book_indexes() -> None:
    op.create_index(
        "idx_books_owner_finished_added", "books",
        ["owner_id", sa.text("(is_read OR is_listened)"), sa.text("date_added DESC")],
    )
    op.create_index("idx_books_owner_title", "books", ["owner_id", sa.text("lower(title)")])
    op.create_index("idx_books_owner_title_norm", "books", ["owner_id", "title_norm"])
    op.create_index("idx_books_genre", "books", ["owner_id", "genre", sa.text("lower(title)")])
    op.create_index("idx_books_series", "books", ["owner_id", "series_name", "series_position"])
    op.create_index("idx_books_rating", "books", ["owner_id", sa.text("rating DESC")],
                    sqlite_where=sa.text("rating IS NOT NULL"))
    op.create_index("idx_books_needs_review", "books", ["owner_id"],
                    sqlite_where=sa.text("needs_review"))
    op.create_index("idx_books_owner_isbn13", "books", ["owner_id", "isbn13"], unique=True,
                    sqlite_where=sa.text("isbn13 IS NOT NULL"))
    op.create_index("idx_books_immich_asset", "books", ["immich_asset_id"])


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE")),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("not_before", sa.DateTime(), nullable=False),
        sa.Column("deadline", sa.DateTime(), nullable=False),
        sa.Column("locked_until", sa.DateTime()),
        sa.Column("last_error", sa.Text()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime()),
        sa.Column("finished_at", sa.DateTime()),
    )
    op.create_index("idx_jobs_status_not_before", "jobs", ["status", "not_before"])
    op.create_table(
        "extractions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("asset_id", sa.Text(), sa.ForeignKey("immich_assets.asset_id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("tier", sa.String(16), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("prompt_version", sa.String(32), nullable=False),
        sa.Column("image_sha256", sa.String(64)),
        sa.Column("parsed", sa.JSON(), nullable=False),
        sa.Column("job_id", sa.Integer(), sa.ForeignKey("jobs.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("idx_extractions_asset_version", "extractions", ["asset_id", "version"], unique=True)
    op.create_table(
        "labels",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("asset_id", sa.Text(), sa.ForeignKey("immich_assets.asset_id", ondelete="CASCADE"), nullable=False),
        sa.Column("extraction_id", sa.Integer(), sa.ForeignKey("extractions.id", ondelete="SET NULL")),
        sa.Column("book_id", sa.Uuid(), sa.ForeignKey("books.id", ondelete="SET NULL")),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("model_value", sa.JSON()),
        sa.Column("user_value", sa.JSON()),
    )
    op.create_index("idx_labels_user", "labels", ["user_id"])
    op.create_index("idx_labels_asset", "labels", ["asset_id"])

    for name in BOOK_INDEXES:
        op.drop_index(name, table_name="books")
    with op.batch_alter_table("books") as batch:
        batch.add_column(sa.Column("extraction_id", sa.Integer()))
        batch.add_column(sa.Column("candidate_index", sa.Integer()))
        batch.add_column(sa.Column("locked_at", sa.DateTime()))
        batch.add_column(sa.Column("review_reason", sa.String(32)))
        batch.add_column(sa.Column("suggestion", sa.JSON()))
        batch.create_foreign_key(
            "fk_books_extraction_id_extractions", "extractions", ["extraction_id"], ["id"],
            ondelete="SET NULL",
        )
    _create_book_indexes()

    # --- backfill ---
    conn = op.get_bind()
    assets = conn.execute(sa.text(
        "SELECT asset_id, owner_id, raw_response, COALESCE(processed_at, created_at) "
        "FROM immich_assets WHERE raw_response IS NOT NULL"
    )).all()
    for asset_id, owner_id, raw, at in assets:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
        conn.execute(sa.text(
            "INSERT INTO extractions (asset_id, owner_id, version, tier, model, prompt_version, "
            "parsed, created_at) VALUES (:a, :o, 0, 'legacy', 'unrecorded', 'legacy', :p, :t)"
        ), {"a": asset_id, "o": owner_id, "p": json.dumps(parsed), "t": at})
        ext_id = conn.execute(sa.text(
            "SELECT id FROM extractions WHERE asset_id = :a AND version = 0"), {"a": asset_id}).scalar()
        candidates = [_norm(b.get("title", "")) for b in (parsed or {}).get("books") or []]
        for book_id, title in conn.execute(sa.text(
            "SELECT id, title FROM books WHERE immich_asset_id = :a"), {"a": asset_id}).all():
            index = candidates.index(_norm(title)) if _norm(title) in candidates else None
            conn.execute(sa.text(
                "UPDATE books SET extraction_id = :e, candidate_index = :i WHERE id = :b"),
                {"e": ext_id, "i": index, "b": book_id})

    conn.execute(sa.text(
        "UPDATE books SET locked_at = COALESCE(reviewed_at, updated_at) "
        "WHERE reviewed_at IS NOT NULL OR source IN ('manual', 'search') "
        "OR rating IS NOT NULL OR is_read OR is_listened OR user_notes IS NOT NULL"
    ))
    # The old pipeline flagged a book for one of two reasons and stored the
    # weaker of the two scores; a high stored score means the catalogue
    # match was the weak part.
    conn.execute(sa.text(
        "UPDATE books SET review_reason = CASE "
        "WHEN extraction_confidence IS NOT NULL AND extraction_confidence >= 0.75 "
        "THEN 'weak_match' ELSE 'low_confidence' END WHERE needs_review"
    ))


def downgrade() -> None:
    for name in BOOK_INDEXES:
        op.drop_index(name, table_name="books")
    with op.batch_alter_table("books") as batch:
        batch.drop_constraint("fk_books_extraction_id_extractions", type_="foreignkey")
        for col in ("suggestion", "review_reason", "locked_at", "candidate_index", "extraction_id"):
            batch.drop_column(col)
    _create_book_indexes()
    op.drop_table("labels")
    op.drop_table("extractions")
    op.drop_table("jobs")
