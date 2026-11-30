"""Duplicate detection.

Ported from the frontend's `db.findDuplicate()`, which had the right shape:
Always within one library: the same book on two people's shelves is not a
duplicate. ISBN-13 is authoritative when present, otherwise fall back to a normalized
title match with at least one shared author.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.book import Book
from app.text import normalize

__all__ = ["find_duplicate", "normalize"]


async def find_duplicate(
    session: AsyncSession,
    *,
    owner_id,
    title: str,
    authors: list[str] | None = None,
    isbn13: str | None = None,
) -> Book | None:
    if isbn13:
        match = (
            await session.execute(select(Book).where(Book.owner_id == owner_id, Book.isbn13 == isbn13))
        ).scalar_one_or_none()
        if match is not None:
            return match

    # Narrow by the stored normalized title (indexed), then confirm author
    # overlap in Python. Titles alone are not unique enough — reissues and
    # unrelated books share titles.
    candidates = (
        (
            await session.execute(
                select(Book).where(
                    Book.owner_id == owner_id, Book.title_norm == normalize(title)
                )
            )
        )
        .scalars()
        .all()
    )
    if not candidates:
        return None

    incoming_authors = {normalize(a) for a in (authors or []) if a.strip()}
    if not incoming_authors:
        # No author to disambiguate with — a title match is the best signal available.
        return candidates[0]

    for candidate in candidates:
        candidate_authors = {normalize(a) for a in (candidate.authors or [])}
        if candidate_authors & incoming_authors:
            return candidate

    return None
