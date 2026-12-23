"""Add books from a photo sent straight from the app."""

import asyncio
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import require_owner_role
from app.config import settings
from app.db import get_session
from app.models.book import Book, ImmichAsset
from app.models.user import User
from app.schemas import BookSummary
from app.services import extract, images, ingest, uploads

log = logging.getLogger("tbr.uploads")

router = APIRouter(prefix="/api/uploads", tags=["uploads"])

# Decoding a large photo takes a lot of memory: one at a time.
_decoding = asyncio.Lock()

# What went wrong, as something the person can act on.
FAILURES = {
    "not_configured": (503, "No AI model is set up to read photos yet. An admin can add one under Administration › AI."),
    "spend_limit": (429, "Your AI limit for this month is used up. An admin can raise it."),
    "refused": (422, "The model declined to read that photo."),
    "queue_busy": (503, "The local AI is busy or still waking up. Try again in a few minutes."),
}


class UploadResult(BaseModel):
    # added: read, with whatever it found. duplicate: this photo was added
    # before, and its books are still here. waiting: saved, to be read when
    # the local AI has time.
    status: Literal["added", "duplicate", "waiting"]
    books: list[BookSummary] = []
    # Books in the photo that were in the library already.
    already_owned: int = 0


async def _body(request: Request) -> bytes:
    """The request body, never holding more than the limit."""
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > uploads.MAX_BYTES:
            raise HTTPException(413, f"That photo is too large ({uploads.MAX_BYTES >> 20} MB at most)")
    return bytes(data)


@router.post("", response_model=UploadResult)
async def upload(
    request: Request,
    user: User = Depends(require_owner_role),
    session: AsyncSession = Depends(get_session),
):
    """Read one photo and add the books in it to your library.

    The request body is the image file itself. Answers once it has been read,
    which is a model call: seconds, or minutes if a local model has to wake up.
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
    with ingest.claim_upload(asset_id) as mine:
        if not mine:
            raise HTTPException(409, "That photo is being read right now")
        return await _add(session, user, asset_id, image)


async def _add(session: AsyncSession, user: User, asset_id: str, image: bytes) -> UploadResult:
    async def books_from_it():
        rows = await session.execute(
            select(Book)
            .where(Book.owner_id == user.id, Book.immich_asset_id == asset_id)
            .order_by(Book.candidate_index)
        )
        return list(rows.scalars())

    # Once its books are gone, sending a photo again is a deliberate re-add.
    before = await books_from_it()
    known = await session.get(ImmichAsset, asset_id) is not None
    await session.commit()
    if before:
        return UploadResult(status="duplicate", books=before)

    await asyncio.to_thread(uploads.save, asset_id, image)
    try:
        status, _, already_owned = await ingest.process_upload(session, user.id, asset_id)
        if status == ingest.WAITING and not settings.ingest_enabled:
            # Nothing would ever come back for it.
            raise extract.ExtractionUnavailable("queue busy", "queue_busy")
    except Exception as exc:
        await session.rollback()
        if not known:
            # Leave nothing behind; the person will send it again.
            record = await session.get(ImmichAsset, asset_id)
            if record is not None:
                await session.delete(record)
            await session.commit()
            await asyncio.to_thread(uploads.remove, asset_id)
        if not isinstance(exc, extract.ExtractionUnavailable):
            raise
        log.warning("upload could not be read (%s): %s", exc.error_class, exc)
        code, message = FAILURES.get(
            exc.error_class, (502, "The photo couldn't be read. Try again, or check the AI settings.")
        )
        raise HTTPException(code, message) from exc

    if status == ingest.WAITING:
        return UploadResult(status="waiting")
    books = await books_from_it()
    await session.commit()
    return UploadResult(status="added", books=books, already_owned=already_owned)
