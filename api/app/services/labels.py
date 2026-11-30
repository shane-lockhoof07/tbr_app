"""Turning what people do in the review flow into training labels.

A label pairs what the model read with what the person says is true, for
one screenshot. Only books that came from a screenshot produce labels;
books typed in by hand have no model reading to grade.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.book import Book
from app.models.work import Extraction, Label, LabelKind
from app.text import normalize

__all__ = ["LabelKind", "matches", "model_value", "on_edit", "on_review", "record", "value"]


def value(title: str | None, authors: list[str] | str | None) -> dict:
    if isinstance(authors, list):
        author = authors[0] if authors else ""
    else:
        author = authors or ""
    return {"title": title or "", "author": author}


async def model_value(session: AsyncSession, book: Book) -> tuple[int | None, dict | None]:
    if book.extraction_id is None:
        return None, None
    extraction = await session.get(Extraction, book.extraction_id)
    candidate = extraction.candidate(book.candidate_index) if extraction else None
    if candidate is None:
        return book.extraction_id, None
    return book.extraction_id, value(candidate.get("title"), candidate.get("author"))


def matches(a: dict | None, b: dict | None) -> bool:
    if not a or not b:
        return False
    same_title = normalize(a["title"]) == normalize(b["title"])
    # An author the model could not see is not a disagreement.
    same_author = not a["author"] or normalize(a["author"]) == normalize(b["author"])
    return same_title and same_author


def record(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    asset_id: str,
    kind: LabelKind,
    book_id: uuid.UUID | None = None,
    extraction_id: int | None = None,
    model: dict | None = None,
    user: dict | None = None,
) -> None:
    session.add(
        Label(
            user_id=user_id,
            asset_id=asset_id,
            book_id=book_id,
            extraction_id=extraction_id,
            kind=kind.value,
            model_value=model,
            user_value=user,
        )
    )


async def on_review(session: AsyncSession, book: Book, user_id: uuid.UUID) -> None:
    """A person marked the book right as it stands."""
    if not book.immich_asset_id:
        return
    already = (
        await session.execute(select(Label.id).where(Label.book_id == book.id).limit(1))
    ).first()
    if already:
        return  # its correction was recorded when it was edited
    extraction_id, said = await model_value(session, book)
    now = value(book.title, book.authors)
    kind = LabelKind.confirmed if (said is None or matches(said, now)) else LabelKind.corrected
    record(session, user_id=user_id, asset_id=book.immich_asset_id, kind=kind,
           book_id=book.id, extraction_id=extraction_id, model=said, user=now)


async def on_edit(
    session: AsyncSession, book: Book, user_id: uuid.UUID, before: dict
) -> None:
    """Title or author changed by hand on a book read from a screenshot."""
    if not book.immich_asset_id:
        return
    now = value(book.title, book.authors)
    if matches(before, now):
        return
    extraction_id, said = await model_value(session, book)
    record(session, user_id=user_id, asset_id=book.immich_asset_id, kind=LabelKind.corrected,
           book_id=book.id, extraction_id=extraction_id, model=said or before, user=now)
