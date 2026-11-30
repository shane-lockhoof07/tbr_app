"""Which books a user may see and change. The only place that decides it.

Routes never filter books by owner themselves; they ask here. That keeps the
rule in one place, and the generated access-matrix test exercises it through
every route.

- **Own library:** read and write (admin and member roles only).
- **Shared library:** read only.
- **Anything else:** treated as nonexistent, so 404 rather than 403. A 403
  would confirm that the id exists.
"""

import uuid

from fastapi import HTTPException, status
from sqlalchemy import Select, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.book import Book
from app.models.user import ShelfShare, User


def not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail="Book not found")


def _shared_with(user: User):
    return exists().where(
        ShelfShare.owner_id == Book.owner_id, ShelfShare.viewer_id == user.id
    )


def visible_books(user: User) -> Select:
    """Every book this user may read."""
    return select(Book).where(or_(Book.owner_id == user.id, _shared_with(user)))


async def can_read_library(session: AsyncSession, user: User, owner_id: uuid.UUID) -> bool:
    if owner_id == user.id:
        return True
    share = await session.get(ShelfShare, (owner_id, user.id))
    return share is not None


async def readable_book(session: AsyncSession, user: User, book_id: uuid.UUID) -> Book:
    book = (
        await session.execute(visible_books(user).where(Book.id == book_id))
    ).scalar_one_or_none()
    if book is None:
        raise not_found()
    return book


async def writable_book(session: AsyncSession, user: User, book_id: uuid.UUID) -> Book:
    """A book the user may change: their own, and only if their role owns books."""
    book = await readable_book(session, user, book_id)
    if book.owner_id != user.id or not user.role_enum.can_own_books:
        # They can see it (via a share), so its existence is not a secret.
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="This library is read-only for you")
    return book


async def asset_visible(session: AsyncSession, user: User, asset_id: str) -> bool:
    """May this user see the screenshot behind an Immich asset id?

    Only if a book they can read came from it. Without this check any signed-in
    user could fetch any photo in the Immich library by guessing ids.
    """
    from app.models.book import ImmichAsset

    record = await session.get(ImmichAsset, asset_id)
    if record is not None and record.owner_id == user.id:
        return True  # their own screenshot, even if every book from it was deleted
    stmt = visible_books(user).where(Book.immich_asset_id == asset_id).limit(1)
    return (await session.execute(stmt)).first() is not None
