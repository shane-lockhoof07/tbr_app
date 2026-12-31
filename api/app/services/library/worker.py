"""The background loops: downloads, and everything that keeps the library fresh.

Separate from services/jobs.py on purpose. That worker runs one job at a time
and a local model can hold it for most of an hour; a download someone just
asked for should not wait behind it.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, or_, select, update

from app import crypto
from app.models.book import Book
from app.models.library import BookLibrary, ItemKind, ItemStatus, LibraryItem, ReaderConnection
from app.services import library
from app.services.library import LibraryError, catalog, fetch, files, own, readers, shelf

log = logging.getLogger("tbr.library")

CATALOG_EVERY = 7 * 24 * 3600
CATALOG_RETRY = 6 * 3600
AUDIO_EVERY = timedelta(days=30)
AUDIO_PER_PASS = 15  # a new library of hundreds of books trickles in politely
READERS_EVERY = 300
UPKEEP_EVERY = 60
SAMPLES_KEPT = 24 * 3600
UPLOADS_KEPT = timedelta(days=7)  # to continue one that was cut off
MAX_ATTEMPTS = 2

_wake = asyncio.Event()
_removed: set[int] = set()  # taken away while downloading


def wake() -> None:
    _wake.set()


def cancel(item_id: int) -> None:
    _removed.add(item_id)


class _Cancelled(Exception):
    pass


# --------------------------------------------------------------- downloads --
async def _set(item_id: int, **values) -> bool:
    """False if it was removed. A new item may have its number by then, but
    that one is still waiting: only one is downloading at a time."""
    async with library.sessionmaker() as s:
        result = await s.execute(
            update(LibraryItem)
            .where(LibraryItem.id == item_id, LibraryItem.status == ItemStatus.downloading.value)
            .values(**values)
        )
        await s.commit()
    return result.rowcount == 1


async def recover() -> None:
    """A download cut off by a restart starts again (audiobooks continue).

    Unless that happened before: then it may be the book that ended the app,
    and trying it at every start would never let the app stay up."""
    async with library.sessionmaker() as s:
        items = (
            await s.execute(select(LibraryItem).where(LibraryItem.status == ItemStatus.downloading.value))
        ).scalars().all()
        given_up = []
        for item in items:
            if item.attempts < MAX_ATTEMPTS:
                item.status = ItemStatus.queued.value
                continue
            log.error("library: giving up on %s %s after %s attempts", item.kind, item.source_id, item.attempts)
            item.status = ItemStatus.failed.value
            item.error = "The app stopped each time it tried this one, so it was given up on"
            if own.is_own(item.source_id):
                given_up.append(item)
        await s.commit()
    for item in given_up:
        try:
            await asyncio.to_thread(own.discard, own.folder(item))
        except LibraryError:
            pass  # no library folder just now


async def download_one() -> bool:
    """Fetch the next book in the queue. False if there is none."""
    async with library.sessionmaker() as s:
        item = (
            await s.execute(
                select(LibraryItem)
                .where(LibraryItem.status == ItemStatus.queued.value)
                # Small things first: an e-book need not wait for a 2 GB recording.
                .order_by(LibraryItem.kind.desc(), LibraryItem.id)
                .limit(1)
            )
        ).scalar_one_or_none()
        if item is None:
            return False
        item.status, item.error, item.done_bytes = ItemStatus.downloading.value, None, 0
        # A recording is only passed to the disk, and continues where it was, so
        # any number of restarts is fine. Files that get opened here are counted.
        if own.is_own(item.source_id) or item.kind == ItemKind.ebook.value:
            item.attempts += 1
        extra = await _found_details(s, item)
        await s.commit()

    work = waiting = own.folder(item)
    mine = own.is_own(item.source_id)
    last = 0.0

    async def progress(done: int, total: int) -> None:
        nonlocal last
        if item.id in _removed:
            raise _Cancelled
        if time.monotonic() - last >= 2 or done == 0:
            last = time.monotonic()
            await _set(item.id, done_bytes=done, size_bytes=total)

    try:
        warning = None
        files.need_folder()
        work.mkdir(exist_ok=True)
        if mine:
            work, warning = await asyncio.to_thread(own.prepare, work, item.kind, item.title)
        elif item.kind == ItemKind.ebook.value:
            files.need_space(fetch.MAX_EBOOK_MB * 1024 * 1024)
            target = work / f"{files.safe_name(item.title)}.epub"
            await fetch.ebook(int(item.source_id), target)
            warning = await asyncio.to_thread(files.check_epub, target)
        else:
            await fetch.audiobook(item.source_id, work, extra, progress)
        if item.id in _removed:
            raise _Cancelled
        folder = files.folder_for(item.kind, item.source_id, item.title, item.authors)
        size = await asyncio.to_thread(files.publish, work, folder)
        if mine:
            await asyncio.to_thread(own.discard, waiting)
        kept = await _set(
            item.id, status=ItemStatus.ready.value, path=folder, size_bytes=size, done_bytes=size,
            warning=warning, ready_at=datetime.now(timezone.utc),
        )
        if not kept or item.id in _removed:  # removed in the last moment
            await asyncio.to_thread(files.remove, folder)
            return True
        log.info("library: %s %s is ready (%.1f MB)", item.kind, item.source_id, size / 1e6)
        await scan(item.kind)
    except _Cancelled:
        await asyncio.to_thread(own.discard, waiting)
    except LibraryError as exc:
        # The folder stays: a recording continues from the tracks it has.
        if mine:
            await asyncio.to_thread(own.discard, waiting)
        await _set(item.id, status=ItemStatus.failed.value, error=str(exc))
    except Exception as exc:  # noqa: BLE001 - one bad book must not stop the rest
        log.exception("library: downloading %s %s", item.kind, item.source_id)
        await _set(item.id, status=ItemStatus.failed.value, error=f"Something went wrong ({type(exc).__name__})")
    finally:
        _removed.discard(item.id)
    return True


async def _found_details(session, item: LibraryItem) -> dict:
    """What LibriVox said about a recording, for its metadata file."""
    info = {"title": item.title, "authors": item.authors, "narrator": item.narrator}
    if item.kind == ItemKind.audiobook.value:
        for row in (await session.execute(select(BookLibrary))).scalars():
            for f in row.audiobooks:
                if f["id"] == item.source_id:
                    return {**info, "description": f.get("description"), "language": f.get("language")}
    return info


async def downloads_forever() -> None:
    await recover()
    while True:
        _wake.clear()
        try:
            while await download_one():
                pass
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("library: download loop, continuing")
        try:
            await asyncio.wait_for(_wake.wait(), timeout=30)
        except TimeoutError:
            pass


# ----------------------------------------------------------------- readers --
async def _keys(app: str) -> list[tuple]:
    """(user id, key) for everyone connected to this reader app."""
    async with library.sessionmaker() as s:
        rows = (await s.execute(select(ReaderConnection).where(ReaderConnection.app == app))).scalars().all()
    out = []
    for row in rows:
        try:
            out.append((row.user_id, crypto.decrypt(row.api_key_ciphertext, context=row.key_context())))
        except (crypto.CryptoUnavailable, crypto.DecryptionFailed):
            log.warning("library: %s's %s key can't be read", row.user_id, app)
    return out


async def scan(kind: str, forget: str | None = None) -> bool:
    """Have the reader app look at its folder now, and drop the book whose
    folder (`forget`) was removed. Any connected admin's key
    will do; without one, the app's own folder watching picks it up."""
    reader = readers.for_kind(kind)
    if reader is None:
        return False
    for _user, key in await _keys(reader.app):
        try:
            if forget:
                await reader.forget(key, forget)
            await reader.scan(key)
            return True
        except LibraryError as exc:
            log.info("library: scan through %s: %s", reader.app, exc)
    return False


async def sync_reader(reader: readers.Reader, user_id, key: str) -> str | None:
    """One person's progress in one app. Returns what went wrong, if anything."""
    error = None
    try:
        seen = await reader.readings(key)
    except LibraryError as exc:
        error, seen = str(exc), {}
    async with library.sessionmaker() as s:
        row = await s.get(ReaderConnection, (user_id, reader.app))
        if row is None:  # disconnected meanwhile
            return error
        row.checked_at, row.error = datetime.now(timezone.utc), error
        await shelf.apply_readings(s, user_id, reader.kind, seen)
        await s.commit()
    return error


async def sync_readers() -> None:
    for reader in readers.available().values():
        for user_id, key in await _keys(reader.app):
            await sync_reader(reader, user_id, key)


# ------------------------------------------------------------------ upkeep --
async def match_books() -> int:
    """Look up every book that is new, was corrected, or was last looked up in
    an older catalogue."""
    async with library.sessionmaker() as s:
        batch = await catalog.current_batch(s)
        # Every minute, over every book, and nearly always for nothing: only what
        # it takes to tell.
        rows = await s.execute(
            select(Book.id, Book.title_norm, Book.authors, BookLibrary.lookup_key, BookLibrary.catalog_batch)
            .outerjoin(BookLibrary, BookLibrary.book_id == Book.id)
        )
        todo = [r.id for r in rows if r.lookup_key != shelf.lookup_key(r) or r.catalog_batch != batch]
    for book_id in todo:
        async with library.sessionmaker() as s:
            book = await s.get(Book, book_id)
            if book is not None:
                await shelf.match_ebooks(s, book, batch)
                await s.commit()
    return len(todo)


async def look_up_recordings(limit: int = AUDIO_PER_PASS) -> int:
    old = datetime.now(timezone.utc) - AUDIO_EVERY
    async with library.sessionmaker() as s:
        ids = (
            await s.execute(
                select(BookLibrary.book_id)
                .where(or_(BookLibrary.audio_checked_at.is_(None), BookLibrary.audio_checked_at < old))
                .order_by(BookLibrary.audio_checked_at)
                .limit(limit)
            )
        ).scalars().all()
    for book_id in ids:
        try:
            await shelf.look_up_audio(book_id)
        except LibraryError:
            raise  # LibriVox is down: no point asking about the next book
        except Exception:  # noqa: BLE001 - an answer we can't read
            log.exception("library: recordings of %s", book_id)
            async with library.sessionmaker() as s:  # not first in line again
                await s.execute(
                    update(BookLibrary).where(BookLibrary.book_id == book_id)
                    .values(audio_checked_at=datetime.now(timezone.utc))
                )
                await s.commit()
        await asyncio.sleep(1)
    return len(ids)


def clean_staging(kept: set[str]) -> None:
    now = time.time()
    for path in files.staging().iterdir():
        if path.name in kept:
            continue
        # "item-" is how these folders were named up to version 1.5.1.
        if path.name.startswith(("book-", "item-")) or now - path.stat().st_mtime > SAMPLES_KEPT:
            shutil.rmtree(path, ignore_errors=True) if path.is_dir() else path.unlink(missing_ok=True)


async def _tidy() -> None:
    async with library.sessionmaker() as s:
        await s.execute(
            delete(LibraryItem).where(
                LibraryItem.status == ItemStatus.uploading.value,
                LibraryItem.created_at < datetime.now(timezone.utc) - UPLOADS_KEPT,
            )
        )
        await s.commit()
        # Everything but the ready ones may still be using its folder.
        kept = {
            own.folder(item).name
            for item in (
                await s.execute(select(LibraryItem).where(LibraryItem.status != ItemStatus.ready.value))
            ).scalars()
        }
    await asyncio.to_thread(clean_staging, kept)


async def upkeep_forever() -> None:
    next_catalog = next_readers = next_tidy = 0.0
    while True:
        now = time.monotonic()

        async def attempt(what: str, step) -> bool:
            try:
                await step()
                return True
            except LibraryError as exc:
                log.warning("library: %s: %s", what, exc)
            except Exception:  # noqa: BLE001 - keep going with the rest
                log.exception("library: %s", what)
            return False

        if now >= next_catalog:
            async with library.sessionmaker() as s:
                age = time.time() - (await catalog.current_batch(s) or 0)
            if age < CATALOG_EVERY:
                next_catalog = now + CATALOG_EVERY - age
            else:
                await attempt("catalogue", catalog.refresh)
                next_catalog = now + CATALOG_RETRY
        await attempt("matching", match_books)
        if now >= next_readers:
            next_readers = now + READERS_EVERY
            await attempt("readers", sync_readers)
        await attempt("recordings", look_up_recordings)
        if now >= next_tidy:
            next_tidy = now + 6 * 3600
            await attempt("tidying", _tidy)
        await asyncio.sleep(UPKEEP_EVERY)
