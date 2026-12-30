"""Ingestion: watch the Immich albums, extract books, add them.

Photos uploaded in the app (services/uploads.py) go through the same steps,
minus the download.

The loop, per asset:

    download -> extract (context, then books) -> resolve metadata -> add

Every asset id is recorded in `immich_assets` before work begins, so an asset is
never processed twice — that is what makes the album safe to leave untouched. A crash mid-asset leaves it `processing`; the next start retries
it, which is the right call for a transient network failure and harmless for a
genuine one, since the duplicate check runs on every add.

Books are added automatically. Low-confidence extractions and weak metadata
matches are flagged `needs_review` rather than withheld, so nothing is silently
dropped and the review queue stays proportional to actual uncertainty.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import SessionLocal
from app.models.book import Book, ImmichAsset
from app.models.ai import Policy, Tier
from app.services import extract, extractions, immich, immich_connections, jobs, metadata, refine, uploads
from app.services.ai import router as ai_router
from app.services.dedupe import find_duplicate

log = logging.getLogger("tbr.ingest")

# Below this, the extraction is a guess rather than a reading — flag it.
LOW_CONFIDENCE = 0.75
# Below this, the metadata lookup did not really find the book.
WEAK_MATCH = 0.6
# Status of a screenshot the local AI queue had no time for. Not a failure:
# the next pass takes it again.
WAITING = "waiting"


@dataclass
class SyncReport:
    """What one pass over the albums did."""

    albums: list[str] = field(default_factory=list)
    seen: int = 0
    processed: int = 0
    books_added: int = 0
    duplicates: int = 0
    no_books: int = 0
    failed: int = 0
    waiting: int = 0
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "albums": self.albums,
            "seen": self.seen,
            "processed": self.processed,
            "books_added": self.books_added,
            "duplicates": self.duplicates,
            "no_books": self.no_books,
            "failed": self.failed,
            "waiting": self.waiting,
            "errors": self.errors[:10],
        }


async def _known_asset_ids(session: AsyncSession, ids: list[str]) -> set[str]:
    """Which of these have been seen before, in any state but waiting."""
    if not ids:
        return set()
    rows = await session.execute(
        select(ImmichAsset.asset_id).where(
            ImmichAsset.asset_id.in_(ids), ImmichAsset.status != WAITING
        )
    )
    return set(rows.scalars().all())


def review_reason(candidate: extract.Candidate, score: float | None) -> str | None:
    """Why a freshly read book needs a person to look at it, if it does."""
    if candidate.confidence < LOW_CONFIDENCE:
        return "low_confidence"
    if (score or 0) < WEAK_MATCH:
        return "weak_match"
    return None


def book_fields(candidate: extract.Candidate, match: dict | None) -> dict:
    """Prefer the catalogue's title and author over the model's reading of the
    image, but fall back to what was extracted when nothing was found."""
    m = match or {}
    return {
        "title": m.get("title") or candidate.title,
        "authors": m.get("authors") or ([candidate.author] if candidate.author else []),
        "isbn13": m.get("isbn13"),
        "isbn10": m.get("isbn10"),
        "cover_url": m.get("cover_url"),
        "cover_url_thumb": m.get("cover_url_thumb"),
        "page_count": m.get("page_count"),
        "published_year": m.get("published_year"),
        "publisher": m.get("publisher"),
        "genre": m.get("genre"),
    }


async def add_candidate(
    session: AsyncSession,
    owner_id,
    candidate: extract.Candidate,
    match: dict | None,
    score: float | None,
    asset_id: str,
    *,
    extraction_id: int | None = None,
    candidate_index: int | None = None,
    reason_override: str | None = None,
    source: str = "immich",
) -> Book | None:
    """Add one already-resolved candidate. None if it is already on the shelf.

    Pure database work: the metadata lookup has happened before this is
    called, so the write transaction it runs in never waits on the network.
    """
    fields = book_fields(candidate, match)

    existing = await find_duplicate(
        session,
        owner_id=owner_id,
        title=fields["title"],
        authors=fields["authors"],
        isbn13=fields["isbn13"],
    )
    if existing is not None:
        # Already on a shelf. Skip quietly and leave the existing book alone —
        # a fresh lookup must not overwrite metadata corrected by hand.
        return None

    # Flag anything the pipeline was unsure about, at either stage.
    reason = reason_override or review_reason(candidate, score)
    book = Book(
        owner_id=owner_id,
        **fields,
        source=source,
        needs_review=reason is not None,
        review_reason=reason,
        immich_asset_id=asset_id,
        # Both stages contribute; the weaker one is what a reviewer cares about.
        extraction_confidence=round(min(candidate.confidence, score or 1.0), 3),
        extraction_id=extraction_id,
        candidate_index=candidate_index,
    )
    session.add(book)
    return book


async def process_asset(
    session: AsyncSession,
    owner_id,
    asset: immich.Asset,
    album_id: str,
    conn: immich.Connection,
    *,
    client: httpx.AsyncClient | None = None,
) -> tuple[str, int, int]:
    """Run one asset end to end.

    Returns (status, books_added, duplicates).
    """
    record = await _start(session, owner_id, asset.id, album_id)
    if not asset.is_image:
        record.status = "done"
        record.error = "not an image"
        record.processed_at = datetime.now(timezone.utc)
        await session.commit()
        return "skipped", 0, 0

    try:
        return await _read(
            session, record, lambda: immich.download_asset(conn, asset.id, client=client)
        )
    except (immich.ImmichUnavailable, extract.ExtractionUnavailable) as exc:
        return await _not_read(session, asset.id, exc), 0, 0


# Uploaded photos are read one at a time, in the order they came: each is a
# model call, and a spending limit should stop the next one rather than race it.
# In memory: the API is one process.
_reading_uploads = asyncio.Lock()
_uploads_arrived = False
# asyncio keeps only weak references to tasks, so hold them until they finish.
_upload_tasks: set[asyncio.Task] = set()


def wake_upload_reader() -> None:
    """Read waiting uploads now, in the background, rather than at the next poll.

    Call it after the photo's row is committed.
    """
    global _uploads_arrived
    _uploads_arrived = True
    task = asyncio.create_task(_read_arrived_uploads())
    _upload_tasks.add(task)
    task.add_done_callback(_upload_tasks.discard)


async def _read_arrived_uploads() -> None:
    global _uploads_arrived
    try:
        async with _reading_uploads:
            # A pass that began after this photo arrived has already had it.
            if not _uploads_arrived:
                return
            _uploads_arrived = False
            await _read_waiting_uploads()
    except Exception:
        log.exception("ingest: could not read waiting uploads")


async def process_upload(session: AsyncSession, owner_id, asset_id: str) -> str:
    """Read a saved upload. Returns its new status.

    Nobody is holding a request open for the answer, so every failure is
    recorded, in words for the person who sent the photo. A busy queue is not
    a failure: the poller comes back for it, if there is one.
    """
    try:
        record = await _start(session, owner_id, asset_id, uploads.ALBUM_ID)
        status, _, _ = await _read(
            session, record, lambda: asyncio.to_thread(uploads.load, asset_id), source=uploads.SOURCE
        )
        return status
    except Exception as exc:  # noqa: BLE001 - one bad photo must not hold up the rest
        if not isinstance(exc, extract.ExtractionUnavailable):
            log.exception("upload %s: unexpected error", asset_id)
        return await _not_read(
            session, asset_id, exc,
            message=uploads.failure_message(getattr(exc, "error_class", None)),
            may_wait=settings.ingest_enabled,
        )


async def read_waiting_uploads() -> None:
    """Uploads the local AI queue had no time for, or a restart cut off."""
    async with _reading_uploads:
        await _read_waiting_uploads()


async def _read_waiting_uploads() -> None:
    async with SessionLocal() as session:
        rows = await session.execute(
            select(ImmichAsset.asset_id, ImmichAsset.owner_id)
            .where(ImmichAsset.album_id == uploads.ALBUM_ID, ImmichAsset.status == WAITING)
            .order_by(ImmichAsset.created_at)
        )
        waiting = rows.all()
        await session.commit()
        for asset_id, owner_id in waiting:
            if await process_upload(session, owner_id, asset_id) == WAITING:
                return  # the rest would wait on the same queue


async def _start(session: AsyncSession, owner_id, asset_id: str, album_id: str) -> ImmichAsset:
    record = await session.get(ImmichAsset, asset_id)
    if record is None:
        record = ImmichAsset(
            asset_id=asset_id, owner_id=owner_id, album_id=album_id, status="processing"
        )
        session.add(record)
    else:
        record.status = "processing"
        record.album_id = album_id
    await session.commit()
    return record


async def _not_read(
    session: AsyncSession,
    asset_id: str,
    exc: Exception,
    *,
    message: str | None = None,
    may_wait: bool = True,
) -> str:
    """Record why an image was not read. Returns its new status."""
    busy = getattr(exc, "error_class", None) == "queue_busy"
    status = WAITING if busy and may_wait else "failed"
    await session.rollback()
    record = await session.get(ImmichAsset, asset_id)
    if record is not None:
        record.status = status
        record.error = (message or str(exc))[:500]
        if status == "failed":
            record.processed_at = datetime.now(timezone.utc)
    await session.commit()
    log.warning("asset %s %s: %s", asset_id, status, exc)
    return status


async def _read(
    session: AsyncSession,
    record: ImmichAsset,
    load: Callable[[], Awaitable[bytes]],
    *,
    source: str = "immich",
) -> tuple[str, int, int]:
    """Read one image and add its books. Returns (status, added, duplicates)."""
    owner_id, asset_id = record.owner_id, record.asset_id
    image = await load()
    result = await extract.extract_books(image, user_id=owner_id)
    policy = await ai_router.route_policy(extract.ROUTE)

    # Network first, then one short write transaction. Holding a
    # transaction across these lookups would hold SQLite's write lock for
    # seconds at a time (see app/db.py).
    resolved = []
    for candidate in result.books:
        match, score = await metadata.resolve(
            candidate.title, candidate.author, theme=result.theme
        )
        resolved.append((candidate, match, score))

    saved = await extractions.save(
        session,
        owner_id=owner_id,
        asset_id=asset_id,
        result=result,
        image_sha256=extractions.sha256(image),
    )
    added = duplicates = 0
    for index, (candidate, match, score) in enumerate(resolved):
        book = await add_candidate(
            session, owner_id, candidate, match, score, asset_id,
            extraction_id=saved.id, candidate_index=index, source=source,
        )
        if book is not None:
            added += 1
        else:
            duplicates += 1

    # The cheap reading is in; the strong model re-reads it overnight.
    if policy is Policy.fast_then_refine and result.tier == Tier.fast.value:
        jobs.enqueue(
            session,
            refine.JOB_KIND,
            {"asset_id": asset_id},
            user_id=owner_id,
        )

    record.books_found = added
    record.processed_at = datetime.now(timezone.utc)
    record.error = None
    # The context is kept for debugging a bad extraction later — without it
    # a wrong title is just a wrong title, with no way to see why.
    record.raw_response = {
        "extraction_id": saved.id,
        "context": {
            "kind": result.kind,
            "text_content": result.text_content[:1000],
            "theme": result.theme,
            "notes": result.notes,
        },
        "books": [
            {
                "title": c.title,
                "author": c.author,
                "evidence": c.evidence,
                "confidence": c.confidence,
            }
            for c in result.books
        ],
        "duplicates": duplicates,
    }
    record.status = "done" if result.found_books else "no_books_found"
    await session.commit()
    return record.status, added, duplicates


async def _sync_connection(
    owned: immich_connections.OwnedConnection,
    report: SyncReport,
    *,
    retry_failed: bool,
) -> None:
    conn = owned.conn
    try:
        await immich_connections.check_outbound(owned)
    except immich.ImmichUnavailable as exc:
        report.errors.append(str(exc))
        return

    async with httpx.AsyncClient(timeout=immich.TIMEOUT) as client:
        try:
            albums = await immich.find_albums(conn, client=client)
        except immich.ImmichUnavailable as exc:
            report.errors.append(str(exc))
            return
        if not albums:
            report.errors.append(f"no album named any of {list(conn.album_names)} exists yet")
            return

        for album in albums:
            album_id = album["id"]
            report.albums.append(album.get("albumName") or album_id)
            try:
                assets = await immich.list_album_assets(conn, album_id, client=client)
            except immich.ImmichUnavailable as exc:
                report.errors.append(f"{album.get('albumName')}: {exc}")
                continue

            report.seen += len(assets)

            async with SessionLocal() as session:
                known = await _known_asset_ids(session, [a.id for a in assets])
                if retry_failed:
                    # Re-run assets that previously errored, leaving successes
                    # alone. Used by an explicit sync, not the timer.
                    rows = await session.execute(
                        select(ImmichAsset.asset_id).where(
                            ImmichAsset.asset_id.in_(list(known)),
                            ImmichAsset.owner_id == owned.owner_id,
                            ImmichAsset.status == "failed",
                        )
                    )
                    known -= set(rows.scalars().all())
                await session.commit()

                for asset in assets:
                    if asset.id in known:
                        continue
                    status, added, dupes = await process_asset(
                        session, owned.owner_id, asset, album_id, conn, client=client
                    )
                    if status == WAITING:
                        # The rest would wait on the same queue. Next pass.
                        report.waiting += 1
                        return
                    report.processed += 1
                    report.books_added += added
                    report.duplicates += dupes
                    if status == "failed":
                        report.failed += 1
                    elif status == "no_books_found":
                        report.no_books += 1


async def sync_once(
    *, retry_failed: bool = False, only_user: uuid.UUID | None = None
) -> SyncReport:
    """One pass over every watched album of every enabled connection.

    `only_user` limits the pass to one person's connection (a manual sync).
    """
    report = SyncReport()
    async with SessionLocal() as session:
        connections = await immich_connections.all_enabled(session)
        await session.commit()
    if only_user is not None:
        connections = [c for c in connections if c.owner_id == only_user]
    if not connections:
        report.errors.append("no Immich connection is configured")
        return report

    for owned in connections:
        await _sync_connection(owned, report, retry_failed=retry_failed)
    return report


async def recover_interrupted() -> int:
    """Put screenshots a restart cut off mid-read back in line.

    Only at startup, before the first pass: nothing can be reading them then.
    """
    async with SessionLocal() as session:
        result = await session.execute(
            update(ImmichAsset).where(ImmichAsset.status == "processing").values(status=WAITING)
        )
        await session.commit()
    return result.rowcount or 0


async def resume_uploads() -> None:
    """At startup without the poller: read the uploads a restart cut off."""
    try:
        await recover_interrupted()
        await read_waiting_uploads()
    except Exception:
        log.exception("ingest: could not resume interrupted uploads")


async def poll_forever() -> None:
    """Background loop, started with the app.

    Runs whether or not anyone has connected Immich yet: a connection saved
    in the UI is picked up on the next pass without a restart.
    """
    interval = max(15, settings.immich_poll_interval)
    log.info("ingest: polling every %ss", interval)
    try:
        if recovered := await recover_interrupted():
            log.info("ingest: retrying %s interrupted screenshot(s)", recovered)
    except Exception:
        log.exception("ingest: could not recover interrupted screenshots, continuing")
    while True:
        try:
            report = await sync_once()
            if report.processed or (report.errors and report.errors != ["no Immich connection is configured"]):
                log.info("ingest: %s", report.as_dict())
            await read_waiting_uploads()
        except asyncio.CancelledError:
            raise
        except Exception:
            # A poller that dies on an unexpected error stops ingesting
            # silently, which is worse than logging and trying again.
            log.exception("ingest: unexpected error, continuing")
        await asyncio.sleep(interval)


__all__ = ["SyncReport", "poll_forever", "process_asset", "process_upload", "sync_once", "wake_upload_reader"]
