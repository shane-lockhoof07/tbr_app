import asyncio
import time
from typing import Literal

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import access
from app.auth.deps import current_user, require_owner_role
from app.db import get_session
from app.models.book import Book, ImmichAsset
from app.models.user import User
from app.models.work import Extraction, LabelKind
from app.schemas import BookOut
from app.services import immich as immich_client
from app.services import immich_connections, ingest, labels, uploads
from app.services.dedupe import find_duplicate

router = APIRouter(prefix="/api/immich", tags=["immich"])

# Immich asset ids are UUIDs. Validating the shape also stops an id like
# "../albums" being spliced into the upstream URL.
AssetId = Path(pattern=r"^[0-9a-fA-F-]{36}$")

# A manual sync downloads and runs models on every new screenshot: allow one
# per user per this many seconds.
SYNC_COOLDOWN = 30
_last_sync: dict[str, float] = {}


@router.get("/status")
async def status(
    user: User = Depends(require_owner_role),
    session: AsyncSession = Depends(get_session),
):
    """Your Immich connection: reachable, albums found, what ingestion did.

    Deliberately never raises on a bad connection — a status endpoint that
    500s tells you less than one that reports what is wrong.
    """
    owned = await immich_connections.for_owner(session, user.id)
    counts = await session.execute(
        select(ImmichAsset.status, func.count())
        .where(ImmichAsset.owner_id == user.id)
        .group_by(ImmichAsset.status)
    )
    info = {
        "configured": owned is not None,
        "source": None if owned is None else ("environment" if owned.trusted else "account"),
        "assets": {s: n for s, n in counts.all()},
        "reachable": False,
    }
    await session.commit()  # release the database before calling Immich
    if owned is None:
        return info

    info["albums_watched"] = list(owned.conn.album_names)
    try:
        await immich_connections.check_outbound(owned)
        about = await immich_client.ping(owned.conn)
        info["reachable"] = True
        info["immich_version"] = about.get("version")
        albums = await immich_client.find_albums(owned.conn)
        info["albums_found"] = [
            {"name": a.get("albumName"), "assets": a.get("assetCount")} for a in albums
        ]
    except immich_client.ImmichUnavailable as exc:
        info["error"] = str(exc)
    return info


@router.post("/sync")
async def sync(
    retry_failed: bool = Query(
        default=False,
        description="Also re-run assets that previously failed.",
    ),
    user: User = Depends(require_owner_role),
):
    """Run a pass over your own albums now rather than waiting for the timer."""
    now = time.monotonic()
    last = _last_sync.get(str(user.id))
    if last is not None and now - last < SYNC_COOLDOWN:
        raise HTTPException(
            status_code=429,
            detail="A sync just ran. Try again shortly.",
            headers={"Retry-After": str(int(SYNC_COOLDOWN - (now - last)) + 1)},
        )
    _last_sync[str(user.id)] = now
    report = await ingest.sync_once(retry_failed=retry_failed, only_user=user.id)
    return report.as_dict()


@router.get("/assets/{asset_id}/extraction")
async def asset_extraction(
    asset_id: str = AssetId,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """What the model made of this screenshot.

    The review flow needs to answer "why did it think this?", not just "is
    this right?" — the model's reading of the image is the difference between
    a wrong title you can correct and a wrong title you cannot explain.
    """
    if not await access.asset_visible(session, user, asset_id):
        raise HTTPException(status_code=404, detail="No extraction for this asset")
    record = await session.get(ImmichAsset, asset_id)
    if record is None:
        raise HTTPException(status_code=404, detail="No extraction for this asset")

    # Every reading of this screenshot, oldest first: the fast pass, the
    # overnight strong pass, and any earlier ones.
    versions = (
        await session.execute(
            select(Extraction).where(Extraction.asset_id == asset_id).order_by(Extraction.version)
        )
    ).scalars().all()
    return {
        "asset_id": record.asset_id,
        "status": record.status,
        "processed_at": record.processed_at,
        "books_found": record.books_found,
        "error": record.error,
        **(record.raw_response or {}),
        "versions": [
            {
                "id": v.id,
                "version": v.version,
                "tier": v.tier,
                "model": v.model,
                "created_at": v.created_at,
                "books": [
                    {"title": b.get("title"), "author": b.get("author"), "confidence": b.get("confidence")}
                    for b in (v.parsed or {}).get("books") or []
                ],
            }
            for v in versions
        ],
    }


class MissedBook(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    author: str = Field(default="", max_length=300)


@router.post("/assets/{asset_id}/missed", response_model=BookOut, status_code=201)
async def add_missed_book(
    body: MissedBook,
    asset_id: str = AssetId,
    user: User = Depends(require_owner_role),
    session: AsyncSession = Depends(get_session),
):
    """A book is in the screenshot but the model didn't see it.

    Adds it to your library and records a "missed" training label. Only for
    your own screenshots.
    """
    record = await session.get(ImmichAsset, asset_id)
    if record is None or record.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Not found")

    authors = [body.author.strip()] if body.author.strip() else []
    latest = (
        await session.execute(
            select(Extraction.id)
            .where(Extraction.asset_id == asset_id)
            .order_by(Extraction.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    labels.record(
        session, user_id=user.id, asset_id=asset_id, kind=LabelKind.false_negative,
        extraction_id=latest, user=labels.value(body.title.strip(), authors),
    )
    existing = await find_duplicate(session, owner_id=user.id, title=body.title, authors=authors)
    if existing is not None:
        await session.commit()  # the label still counts
        raise HTTPException(
            status_code=409,
            detail={"message": "Book already in library", "existing_id": str(existing.id)},
        )
    now = datetime.now(timezone.utc)
    book = Book(
        owner_id=user.id,
        title=body.title.strip(),
        authors=authors,
        source=uploads.SOURCE if uploads.is_upload(record) else "immich",
        immich_asset_id=asset_id,
        locked_at=now,
        reviewed_at=now,
    )
    session.add(book)
    await session.commit()
    await session.refresh(book)
    return book


@router.get("/assets/{asset_id}/thumbnail")
async def asset_thumbnail(
    asset_id: str = AssetId,
    size: Literal["preview", "thumbnail"] = "preview",
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """The source screenshot, for the review flow.

    Proxied rather than linked directly: the Immich API key must never reach
    the browser. Only served for screenshots a book you can read came from;
    otherwise any signed-in user could page through the whole Immich library.
    Fetched with the *owner's* connection, which is not yours when you are
    looking at a library someone shared with you.
    """
    if not await access.asset_visible(session, user, asset_id):
        raise HTTPException(status_code=404, detail="Not found")
    record = await session.get(ImmichAsset, asset_id)
    # The original never changes, so it can be cached hard.
    cached = {"Cache-Control": "private, max-age=86400"}
    if uploads.is_upload(record):
        await session.commit()
        try:
            data = await asyncio.to_thread(uploads.load, asset_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Not found") from exc
        return Response(content=data, media_type="image/jpeg", headers=cached)
    owner_id = record.owner_id if record else None
    if owner_id is None:
        owner_id = (
            await session.execute(
                select(Book.owner_id).where(Book.immich_asset_id == asset_id).limit(1)
            )
        ).scalar_one_or_none()
    owned = await immich_connections.for_owner(session, owner_id) if owner_id else None
    # Release the database before waiting on Immich (see app/db.py).
    await session.commit()
    if owned is None:
        raise HTTPException(status_code=503, detail="The owner's Immich is not connected")
    try:
        await immich_connections.check_outbound(owned)
        data = await immich_client.thumbnail(owned.conn, asset_id, size=size)
    except immich_client.ImmichUnavailable as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return Response(content=data, media_type="image/jpeg", headers=cached)
