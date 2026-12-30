"""Add books from a photo sent straight from the app."""

import asyncio
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import access
from app.auth.deps import require_owner_role
from app.db import get_session
from app.models.book import Book, ImmichAsset, utcnow
from app.models.user import User
from app.schemas import BookSummary
from app.services import images, ingest, uploads

router = APIRouter(prefix="/api/uploads", tags=["uploads"])

# Decoding a large photo takes a lot of memory: one at a time.
_decoding = asyncio.Lock()

# How long a photo stays in the list after it has been read, so someone who
# comes back to it, or looks on another device, sees how it went.
SHOW_FINISHED = timedelta(hours=1)

UNFINISHED = {ingest.WAITING: "waiting", "processing": "reading"}


class UploadResult(BaseModel):
    # waiting: saved, and in line to be read (GET /api/uploads says how it is
    # going). duplicate: this photo was added before, and its books are still
    # here.
    status: Literal["duplicate", "waiting"]
    books: list[BookSummary] = []


class Photo(BaseModel):
    asset_id: str
    source: Literal["upload", "immich"]
    status: Literal["waiting", "reading", "done", "failed"]
    added_at: datetime
    # Why it failed, in words for the person who sent it.
    error: str | None = None
    # What it put in the library, less anything deleted since.
    books: list[BookSummary] = []
    books_found: int = 0
    # Books in the photo that were in the library already.
    already_owned: int = 0


class PhotoList(BaseModel):
    photos: list[Photo]


async def _body(request: Request) -> bytes:
    """The request body, never holding more than the limit."""
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > uploads.MAX_BYTES:
            raise HTTPException(413, f"That photo is too large ({uploads.MAX_BYTES >> 20} MB at most)")
    return bytes(data)


@router.get("", response_model=PhotoList)
async def list_photos(
    user: User = Depends(require_owner_role),
    session: AsyncSession = Depends(get_session),
):
    """Your photos still to be read, and those read in the last hour.

    Newest first. From an Immich album, only the screenshot being read now:
    the rest of the album isn't known here until its turn comes.
    """
    uploaded = ImmichAsset.album_id == uploads.ALBUM_ID
    records = (
        await session.execute(
            select(ImmichAsset)
            .where(
                ImmichAsset.owner_id == user.id,
                or_(
                    ImmichAsset.status == "processing",
                    uploaded & (ImmichAsset.status == ingest.WAITING),
                    uploaded & (ImmichAsset.processed_at >= utcnow() - SHOW_FINISHED),
                ),
            )
            .order_by(ImmichAsset.created_at.desc())
        )
    ).scalars().all()

    books: dict[str, list[Book]] = {}
    if records:
        rows = await session.execute(
            access.visible_books(user)
            .where(Book.immich_asset_id.in_([r.asset_id for r in records]))
            .order_by(Book.candidate_index)
        )
        for book in rows.scalars():
            books.setdefault(book.immich_asset_id, []).append(book)

    def describe(record: ImmichAsset) -> Photo:
        status = UNFINISHED.get(record.status) or ("failed" if record.status == "failed" else "done")
        photo = Photo(
            asset_id=record.asset_id,
            source="upload" if uploads.is_upload(record) else "immich",
            status=status,
            added_at=record.created_at,
        )
        if status == "failed":
            photo.error = record.error
        elif status == "done":
            photo.books = [BookSummary.model_validate(b) for b in books.get(record.asset_id, [])]
            photo.books_found = record.books_found
            photo.already_owned = (record.raw_response or {}).get("duplicates", 0)
        return photo

    return PhotoList(photos=[describe(r) for r in records])


@router.post("", response_model=UploadResult)
async def upload(
    request: Request,
    user: User = Depends(require_owner_role),
    session: AsyncSession = Depends(get_session),
):
    """Save one photo, to have the books in it added to your library.

    The request body is the image file itself. Answers once the photo is
    saved; it is read in the background, so whoever sent it can leave.
    """
    await session.commit()  # release the database while the photo arrives
    original = await _body(request)
    try:
        async with _decoding:
            image, _ = await asyncio.to_thread(images.prepare, original, reencode=True)
    except images.BadImage as exc:
        raise HTTPException(415, "That file isn't a photo this app can read (JPEG, PNG, WebP or HEIC)") from exc

    asset_id = uploads.asset_id(user.id, original)
    del original

    # Once its books are gone, sending a photo again is a deliberate re-add.
    before = (
        await session.execute(
            select(Book)
            .where(Book.owner_id == user.id, Book.immich_asset_id == asset_id)
            .order_by(Book.candidate_index)
        )
    ).scalars().all()
    record = await session.get(ImmichAsset, asset_id)
    await session.commit()
    if before:
        return UploadResult(status="duplicate", books=before)
    if record is not None and record.status in UNFINISHED:
        return UploadResult(status="waiting")  # already in line

    # The file first: the reader may look for it as soon as the row is there.
    await asyncio.to_thread(uploads.save, asset_id, image)
    if record is None:
        record = ImmichAsset(asset_id=asset_id, owner_id=user.id, album_id=uploads.ALBUM_ID)
        session.add(record)
    record.status = ingest.WAITING
    record.error = None
    record.processed_at = None
    record.created_at = utcnow()  # back of the line
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()  # the same photo, sent twice at once: it is in line
    ingest.wake_upload_reader()
    return UploadResult(status="waiting")
