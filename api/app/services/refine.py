"""The overnight pass: re-read a screenshot with the strong model.

Run as a job (app/services/jobs.py). Network first — download, model,
catalogue lookups — then one short write transaction to reconcile.

Reconciling the strong reading with the books the fast reading added:

- **Agrees** (same normalized title): confidence goes up; an unlocked book
  flagged only for low confidence or a weak match is cleared.
- **Disagrees about a book** (same position, similar title — a misread): an unlocked book is
  updated to the better reading and flagged "refined"; a locked one is left
  exactly as it is and gets a *suggestion* the person can accept or dismiss.
- **Strong reading has a book the fast one missed**: added, flagged
  "found_on_refine".
- **Fast reading had a book the strong one doesn't see**: never deleted;
  an unlocked book is flagged "refine_missed".

A book counts as locked once a person has confirmed or edited it.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import timedelta
from difflib import SequenceMatcher

from sqlalchemy import select

from app.db import SessionLocal
from app.models.ai import Tier
from app.models.book import Book, ImmichAsset
from app.models.work import Job
from app.services import extract, extractions, immich, immich_connections, jobs, metadata, uploads
from app.text import normalize

log = logging.getLogger("tbr.refine")

JOB_KIND = "extract_refine"
CLEARABLE = {"low_confidence", "weak_match", None}

# Swappable in tests.
sessionmaker = SessionLocal


# How alike two titles must be to count as one book misread, rather than two
# different books that happen to sit at the same position in the readings.
MISREAD_SIMILARITY = 0.6


def _same(a: str | None, b: str | None) -> bool:
    return bool(a) and normalize(a) == normalize(b or "")


def _misread(a: str | None, b: str | None) -> bool:
    """Character-level likeness: "Pirenesi" vs "Piranesi" is 0.88; "Ghost
    Book" vs "Dune" is near 0. Token overlap would score typos at 0."""
    return SequenceMatcher(None, normalize(a or ""), normalize(b or "")).ratio() >= MISREAD_SIMILARITY


async def _source_image(asset_id: str, owner_id: uuid.UUID) -> tuple[bytes, str]:
    """The image to read again, and the `source` for books found in it."""
    async with sessionmaker() as session:
        uploaded = uploads.is_upload(await session.get(ImmichAsset, asset_id))
        owned = None if uploaded else await immich_connections.for_owner(session, owner_id)
        await session.commit()
    if uploaded:
        return await asyncio.to_thread(uploads.load, asset_id), uploads.SOURCE
    if owned is None:
        raise RuntimeError("the owner's Immich is not connected")
    await immich_connections.check_outbound(owned)
    return await immich.download_asset(owned.conn, asset_id), "immich"


async def refine_asset(asset_id: str, owner_id: uuid.UUID, *, job_id: int | None = None) -> dict:
    # --- network: image, strong model, catalogue ---
    image, source = await _source_image(asset_id, owner_id)

    try:
        result = await extract.extract_books(image, user_id=owner_id, tier=Tier.strong, job_id=job_id)
    except extract.ExtractionUnavailable as exc:
        if exc.error_class == "spend_limit":
            raise jobs.RetryLater("monthly AI limit reached", timedelta(days=1)) from exc
        if exc.error_class == "queue_busy":
            raise jobs.RetryLater("local AI queue busy", timedelta(minutes=30)) from exc
        raise

    resolved = []
    for candidate in result.books:
        match, score = await metadata.resolve(candidate.title, candidate.author, theme=result.theme)
        resolved.append((candidate, match, score))

    # --- one short write transaction ---
    from app.services.ingest import LOW_CONFIDENCE, WEAK_MATCH, add_candidate, book_fields

    stats = {"agreed": 0, "updated": 0, "suggested": 0, "added": 0, "flagged_missing": 0}
    async with sessionmaker() as session:
        saved = await extractions.save(
            session, owner_id=owner_id, asset_id=asset_id, result=result,
            image_sha256=extractions.sha256(image), job_id=job_id,
        )
        books = (
            await session.execute(
                select(Book).where(Book.immich_asset_id == asset_id, Book.owner_id == owner_id)
            )
        ).scalars().all()
        unmatched_books = list(books)
        unmatched_strong: list[tuple[int, extract.Candidate, dict | None, float]] = []

        # 1. Agreement by title (catalogue title, or the raw reading).
        for index, (candidate, match, score) in enumerate(resolved):
            title = (match or {}).get("title") or candidate.title
            hit = next(
                (b for b in unmatched_books if _same(b.title, title) or _same(b.title, candidate.title)),
                None,
            )
            if hit is None:
                unmatched_strong.append((index, candidate, match, score))
                continue
            unmatched_books.remove(hit)
            stats["agreed"] += 1
            if hit.locked_at is None:
                hit.extraction_confidence = round(max(hit.extraction_confidence or 0, candidate.confidence), 3)
                hit.extraction_id, hit.candidate_index = saved.id, index
                sure = candidate.confidence >= LOW_CONFIDENCE and (score or 0) >= WEAK_MATCH
                if sure and hit.needs_review and hit.review_reason in CLEARABLE:
                    hit.needs_review = False
                    hit.review_reason = None

        # 2. The same book read differently: same position, similar title.
        still_strong = []
        for index, candidate, match, score in unmatched_strong:
            title = (match or {}).get("title") or candidate.title
            hit = next(
                (
                    b for b in unmatched_books
                    if b.candidate_index == index
                    and (_misread(b.title, title) or _misread(b.title, candidate.title))
                ),
                None,
            )
            if hit is None:
                still_strong.append((index, candidate, match, score))
                continue
            unmatched_books.remove(hit)
            fields = book_fields(candidate, match)
            if hit.locked_at is not None:
                hit.suggestion = {
                    "title": fields["title"],
                    "authors": fields["authors"],
                    "model": saved.model,
                    "extraction_id": saved.id,
                }
                stats["suggested"] += 1
            else:
                for key, value in fields.items():
                    if value is not None:
                        setattr(hit, key, value)
                hit.extraction_id, hit.candidate_index = saved.id, index
                hit.extraction_confidence = round(min(candidate.confidence, score or 1.0), 3)
                hit.needs_review, hit.review_reason = True, "refined"
                stats["updated"] += 1

        # 3. New in the strong reading.
        for index, candidate, match, score in still_strong:
            book = await add_candidate(
                session, owner_id, candidate, match, score, asset_id,
                extraction_id=saved.id, candidate_index=index,
                reason_override="found_on_refine", source=source,
            )
            if book is not None:
                stats["added"] += 1

        # 4. In the fast reading only. Never deleted.
        for book in unmatched_books:
            if book.locked_at is None and book.source == source:
                book.needs_review, book.review_reason = True, "refine_missed"
                stats["flagged_missing"] += 1

        record = await session.get(ImmichAsset, asset_id)
        if record is not None:
            record.raw_response = {
                "extraction_id": saved.id,
                **extractions.summary(result),
                "refine": stats,
            }
        await session.commit()

    log.info("refined %s with %s: %s", asset_id, saved.model, stats)
    return stats


@jobs.handler(JOB_KIND)
async def run(job: Job) -> None:
    await refine_asset(job.payload["asset_id"], job.user_id, job_id=job.id)
