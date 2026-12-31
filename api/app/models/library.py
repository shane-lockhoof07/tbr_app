"""The digital library: free e-books and audiobooks, and who is reading them.

- `gutenberg_books`: Project Gutenberg's catalogue, refreshed weekly.
- `book_library`: what was found for one book on somebody's shelf.
- `library_items`: a downloaded e-book or audiobook. One library for the whole
  household, because the reader apps (Kavita, Audiobookshelf) share one too.
- `reader_connections` / `reader_progress`: each person's own reader accounts
  and how far they are.
- `ereader_links`: each person's private link for an old e-reader.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    false,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.types import UTCDateTime, utcnow


class ItemKind(str, enum.Enum):
    ebook = "ebook"
    audiobook = "audiobook"


class ItemStatus(str, enum.Enum):
    uploading = "uploading"  # somebody's own files, still on their way
    queued = "queued"
    downloading = "downloading"
    ready = "ready"
    failed = "failed"


class GutenbergBook(Base):
    __tablename__ = "gutenberg_books"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    # services/library/matching.py: the title without subtitle, article, accents.
    title_key: Mapped[str] = mapped_column(Text, nullable=False)
    authors: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    language: Mapped[str] = mapped_column(String(32), nullable=False)
    # Which import last saw it, so books that left the catalogue can be dropped.
    batch: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        Index("idx_gutenberg_title_key", "title_key"),
        # Which import is the latest is asked every time the shelves open.
        Index("idx_gutenberg_batch", "batch"),
    )


class BookLibrary(Base):
    __tablename__ = "book_library"

    book_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("books.id", ondelete="CASCADE"), primary_key=True
    )
    # The title and authors this was looked up for; a corrected book is looked
    # up again.
    lookup_key: Mapped[str] = mapped_column(Text, nullable=False)
    # [{"id", "title", "authors", "language", "sure"}], best first.
    ebooks: Mapped[list[dict]] = mapped_column(JSON, nullable=False, default=list)
    # [{"id", "title", "seconds", "gutenberg_id", "stars", "reviews", ...}]
    audiobooks: Mapped[list[dict]] = mapped_column(JSON, nullable=False, default=list)
    # A person's answer about uncertain matches: the ids they said are, or are
    # not, this book. {"ebook:84": true, "audiobook:some_id": false}
    answers: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    catalog_batch: Mapped[int | None] = mapped_column(Integer)
    audio_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Finished, and nobody has said yet whether to keep the download.
    ask_keep: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )


class LibraryItem(Base):
    __tablename__ = "library_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    # The Gutenberg number, the Internet Archive identifier, or "own-..." for
    # files somebody sent themselves (services/library/own.py).
    source_id: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    authors: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    narrator: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    # Relative to the library folder, with forward slashes. Set when ready.
    path: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    done_bytes: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    error: Mapped[str | None] = mapped_column(Text)
    # Starts since somebody asked for it. One that keeps ending with the app
    # going down is given up on (services/library/worker.py, recover).
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    # Worth knowing before opening it, e.g. links to unexpected sites.
    warning: Mapped[str | None] = mapped_column(Text)
    # Its id in Kavita (library/series) or Audiobookshelf, once seen there.
    reader_ref: Mapped[str | None] = mapped_column(Text)
    added_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    ready_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    __table_args__ = (Index("idx_library_items_source", "kind", "source_id", unique=True),)


class ReaderConnection(Base):
    """One person's key for a reader app. The address is the server's setting."""

    __tablename__ = "reader_connections"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    app: Mapped[str] = mapped_column(String(32), primary_key=True)
    api_key_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    key_last4: Mapped[str | None] = mapped_column(String(4))
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    error: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    def key_context(self) -> str:
        return f"reader_connection:{self.user_id}:{self.app}:api_key"


class EreaderLink(Base):
    __tablename__ = "ereader_links"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # SHA-256 of the secret, which is random enough not to need a slow hash.
    secret_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class ReaderProgress(Base):
    __tablename__ = "reader_progress"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    item_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("library_items.id", ondelete="CASCADE"), primary_key=True
    )
    fraction: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    finished: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
