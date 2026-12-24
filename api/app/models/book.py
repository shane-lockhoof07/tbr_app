import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    event,
    false,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.types import UTCDateTime, utcnow
from app.text import normalize


class Book(Base):
    __tablename__ = "books"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # Every book belongs to exactly one user's library. Every query that reads
    # or writes books goes through app/auth/access.py, which scopes by this.
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    # Lower-cased, punctuation-stripped title, maintained on every write (see
    # the listener at the bottom). Duplicate detection matches on it, so the
    # comparison is an indexed equality rather than a per-row regex.
    title_norm: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # A JSON list of names. Small, always read whole, and never joined on, so
    # a separate authors table would add a join for nothing.
    authors: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list, server_default=text("'[]'")
    )
    isbn13: Mapped[str | None] = mapped_column(Text)
    isbn10: Mapped[str | None] = mapped_column(Text)
    cover_url: Mapped[str | None] = mapped_column(Text)
    cover_url_thumb: Mapped[str | None] = mapped_column(Text)
    page_count: Mapped[int | None] = mapped_column(Integer)
    genre: Mapped[str | None] = mapped_column(Text)
    dewey_decimal: Mapped[str | None] = mapped_column(Text)
    series_name: Mapped[str | None] = mapped_column(Text)
    series_position: Mapped[float | None] = mapped_column(Float)
    published_year: Mapped[int | None] = mapped_column(Integer)
    publisher: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)

    # Read and listened are independent: a book can be either, both, or neither.
    # "Finished" — which is what puts a book on the library shelf — means either
    # flag is set.
    is_read: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    is_listened: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    date_added: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow
    )
    date_read: Mapped[datetime | None] = mapped_column(UTCDateTime)
    date_listened: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # The reading shelf. A book is on at most one of: being read (reading_since
    # set), up next (queue_position set), or neither. Finishing a book clears
    # both. Positions only order the queue; gaps are fine.
    reading_since: Mapped[datetime | None] = mapped_column(UTCDateTime)
    queue_position: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(
        String(32), nullable=False, default="manual", server_default=text("'manual'")
    )
    user_notes: Mapped[str | None] = mapped_column(Text)
    # Out of 10, in half steps. Float rather than int so 7.5 is expressible;
    # null means unrated, which is distinct from a rating of zero.
    rating: Mapped[float | None] = mapped_column(Float)

    # Review workflow (spec section 7).
    needs_review: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    immich_asset_id: Mapped[str | None] = mapped_column(Text)
    extraction_confidence: Mapped[float | None] = mapped_column(Float)
    # The model reading this book came from: extractions.id plus the book's
    # position in that reading. Lets a correction be paired with exactly
    # what the model said (labels), and the overnight pass find its book.
    extraction_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("extractions.id", ondelete="SET NULL")
    )
    candidate_index: Mapped[int | None] = mapped_column(Integer)
    # Set the moment a person confirms or edits the book. Automated passes
    # never change a locked book; at most they leave a `suggestion`.
    locked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Why it is flagged for review: low_confidence, weak_match, refined,
    # found_on_refine, refine_missed.
    review_reason: Mapped[str | None] = mapped_column(String(32))
    # An overnight reading that disagrees with a locked book:
    # {"title", "authors", "model", "extraction_id"}. Shown, never applied
    # unless the person accepts it.
    suggestion: Mapped[dict | None] = mapped_column(JSON)

    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    # Case-insensitive ordering relies on the lower(title) expression index, so
    # queries must ORDER BY lower(title) to use it.
    # Every hot index leads with owner_id: each query is scoped to one library.
    __table_args__ = (
        # The shelves split on "finished" — read OR listened — so the hot
        # queries index that expression rather than is_read alone.
        Index(
            "idx_books_owner_finished_added",
            "owner_id",
            text("(is_read OR is_listened)"),
            text("date_added DESC"),
        ),
        Index("idx_books_owner_title", "owner_id", func.lower(text("title"))),
        Index("idx_books_owner_title_norm", "owner_id", "title_norm"),
        Index("idx_books_genre", "owner_id", "genre", func.lower(text("title"))),
        Index("idx_books_series", "owner_id", "series_name", "series_position"),
        Index(
            "idx_books_rating",
            "owner_id",
            text("rating DESC"),
            sqlite_where=text("rating IS NOT NULL"),
        ),
        Index(
            "idx_books_needs_review",
            "owner_id",
            sqlite_where=text("needs_review"),
        ),
        # The same ISBN may be on two people's shelves, but not twice on one.
        Index(
            "idx_books_owner_isbn13",
            "owner_id",
            "isbn13",
            unique=True,
            sqlite_where=text("isbn13 IS NOT NULL"),
        ),
        Index("idx_books_immich_asset", "immich_asset_id"),
    )


@event.listens_for(Book.title, "set", retval=False)
def _sync_title_norm(target: Book, value: str | None, _old, _initiator) -> None:
    target.title_norm = normalize(value or "")


class ImmichAsset(Base):
    """Tracks processed Immich assets so polling is idempotent (spec 3.2)."""

    __tablename__ = "immich_assets"

    asset_id: Mapped[str] = mapped_column(Text, primary_key=True)
    # Whose album the screenshot came from; books extracted from it go to
    # this user's library.
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False
    )
    album_id: Mapped[str] = mapped_column(Text, nullable=False)
    processed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", server_default=text("'pending'")
    )
    error: Mapped[str | None] = mapped_column(Text)
    books_found: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    raw_response: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow
    )

    __table_args__ = (Index("idx_immich_assets_status", "status"),)
