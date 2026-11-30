"""Background jobs, versioned model outputs, and the labels people give them.

- `jobs`: work deferred to later (the overnight strong-model pass).
- `extractions`: every model reading of a screenshot, kept side by side. Fast
  and strong readings of the same image are free distillation data.
- `labels`: what a person said about a reading — confirmed, corrected, not
  in the image, or missed. The training set for evaluating or fine-tuning a vision model.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import JSON, ForeignKey, Index, Integer, String, Text, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.types import UTCDateTime, utcnow


class JobStatus(str, enum.Enum):
    pending = "pending"
    running = "running"
    done = "done"
    failed = "failed"


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default=text("'pending'")
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    # Not before this time, whatever the window says (retry backoff).
    not_before: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    # After this, run regardless of the overnight window: nothing waits forever.
    deadline: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    # A running job whose lock has expired was abandoned (crash) and is retried.
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    __table_args__ = (Index("idx_jobs_status_not_before", "status", "not_before"),)


class Extraction(Base):
    __tablename__ = "extractions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asset_id: Mapped[str] = mapped_column(
        Text, ForeignKey("immich_assets.asset_id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    tier: Mapped[str] = mapped_column(String(16), nullable=False)  # fast | strong | legacy
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    image_sha256: Mapped[str | None] = mapped_column(String(64))
    # {"context": {...}, "books": [{"title", "author", "evidence", "confidence"}, ...]}
    parsed: Mapped[dict] = mapped_column(JSON, nullable=False)
    job_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("jobs.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        Index("idx_extractions_asset_version", "asset_id", "version", unique=True),
    )

    def candidate(self, index: int | None) -> dict | None:
        books = (self.parsed or {}).get("books") or []
        if index is None or not (0 <= index < len(books)):
            return None
        return books[index]


class LabelKind(str, enum.Enum):
    confirmed = "confirmed"  # reviewed and left as the model read it
    corrected = "corrected"  # title or author changed by a person
    false_positive = "false_positive"  # "this book is not in the screenshot"
    false_negative = "false_negative"  # "the screenshot has a book it missed"


class Label(Base):
    __tablename__ = "labels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    asset_id: Mapped[str] = mapped_column(
        Text, ForeignKey("immich_assets.asset_id", ondelete="CASCADE"), nullable=False
    )
    extraction_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("extractions.id", ondelete="SET NULL")
    )
    book_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("books.id", ondelete="SET NULL")
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # What the model said and what the person says, as {"title", "author"}.
    model_value: Mapped[dict | None] = mapped_column(JSON)
    user_value: Mapped[dict | None] = mapped_column(JSON)

    __table_args__ = (Index("idx_labels_user", "user_id"), Index("idx_labels_asset", "asset_id"))
