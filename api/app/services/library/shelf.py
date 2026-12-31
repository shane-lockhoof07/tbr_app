"""What was found for a book, which downloads belong to it, and what reading
one of them means for the shelf."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.book import Book
from app.models.library import (
    BookLibrary,
    ItemKind,
    ItemStatus,
    LibraryItem,
    ReaderProgress,
)
from app.models.user import User
from app.services import library
from app.services.library import LibraryError, catalog, librivox, matching, own, readers

log = logging.getLogger("tbr.library")


def lookup_key(book: Book) -> str:
    return "|".join([book.title_norm, *sorted(a.lower() for a in book.authors or [])])


def _found(row: BookLibrary, kind: str) -> list[dict]:
    return row.ebooks if kind == ItemKind.ebook.value else row.audiobooks


def is_same(row: BookLibrary, kind: str, found: dict) -> bool:
    """A person's answer, or else how sure the match was."""
    answer = (row.answers or {}).get(f"{kind}:{found['id']}")
    return bool(found["sure"]) if answer is None else answer


def rejected(row: BookLibrary, kind: str, found: dict) -> bool:
    return (row.answers or {}).get(f"{kind}:{found['id']}") is False


class Downloads:
    """The downloads, kept so that those of one book are found without looking
    at every one: the shelves ask about each book in turn."""

    def __init__(self, items: list[LibraryItem]):
        self._by_id = {(i.kind, i.source_id): i for i in items}
        # Somebody's own files belong to a book by title, not by what was found.
        self._own: dict[str, list[LibraryItem]] = {}
        for i in items:
            if own.is_own(i.source_id):
                self._own.setdefault(matching.title_key(i.title), []).append(i)

    def of(self, book: Book, row: BookLibrary) -> list[LibraryItem]:
        """The downloads of this book. Somebody's own files belong to the book they
        were added to, and to the same book on anybody else's shelf."""
        mine = {
            (kind.value, str(f["id"])) for kind in ItemKind for f in _found(row, kind.value) if is_same(row, kind.value, f)
        }
        if self._own:
            answers = row.answers or {}
            for key, same in answers.items():
                kind, _, source_id = key.partition(":")
                if same and own.is_own(source_id):
                    mine.add((kind, source_id))
            for i in self._own.get(matching.title_key(book.title), ()):
                if f"{i.kind}:{i.source_id}" not in answers and _is_same_book(book, i):
                    mine.add((i.kind, i.source_id))
        return sorted((self._by_id[m] for m in mine if m in self._by_id), key=lambda i: i.id)


def _is_same_book(book: Book, item: LibraryItem) -> bool:
    return matching.compare(book.title, book.authors or [], item.title, item.authors or []) == "sure"


def items_of(book: Book, row: BookLibrary, items: list[LibraryItem]) -> list[LibraryItem]:
    return Downloads(items).of(book, row)


async def all_items(session: AsyncSession) -> list[LibraryItem]:
    return list((await session.execute(select(LibraryItem).order_by(LibraryItem.id))).scalars())


async def rows_of(session: AsyncSession, owner_id: uuid.UUID) -> list[tuple[Book, BookLibrary]]:
    result = await session.execute(
        select(Book, BookLibrary).join(BookLibrary, BookLibrary.book_id == Book.id).where(Book.owner_id == owner_id)
    )
    return [(b, r) for b, r in result.all()]


# ----------------------------------------------------------------- looking --
async def match_ebooks(session: AsyncSession, book: Book, batch: int | None) -> BookLibrary:
    """Look the book up in our copy of the catalogue. No network."""
    key = lookup_key(book)
    row = await session.get(BookLibrary, book.id)
    if row is None:
        row = BookLibrary(book_id=book.id, lookup_key=key, ebooks=[], audiobooks=[], answers={}, ask_keep=False)
        session.add(row)
    elif row.lookup_key != key:
        row.lookup_key, row.ebooks, row.audiobooks, row.audio_checked_at = key, [], [], None
    if row.catalog_batch != batch or not row.ebooks:
        row.ebooks = await catalog.find(session, book.title, book.authors or [])
        row.catalog_batch = batch
    return row


async def look_up_audio(book_id: uuid.UUID) -> None:
    """Ask LibriVox. The database is not held while it answers."""
    async with library.sessionmaker() as s:
        book = await s.get(Book, book_id)
        if book is None:
            return
        key, title, authors = lookup_key(book), book.title, list(book.authors or [])
    found = await librivox.find(title, authors)
    async with library.sessionmaker() as s:
        row = await s.get(BookLibrary, book_id)
        if row is not None and row.lookup_key == key:
            row.audiobooks = found
            row.audio_checked_at = datetime.now(timezone.utc)
            await s.commit()


# --------------------------------------------------------------- reporting --
def item_out(item: LibraryItem, progress: ReaderProgress | None = None) -> dict:
    reader = readers.for_kind(item.kind)
    ready = item.status == ItemStatus.ready.value
    return {
        "id": item.id, "kind": item.kind, "source_id": item.source_id, "title": item.title,
        "authors": item.authors, "status": item.status, "size_bytes": item.size_bytes,
        "done_bytes": item.done_bytes, "error": item.error, "warning": item.warning,
        "open_url": reader.link(item) if ready and reader else None,
        "reader": reader.name if reader else None,
        "in_reader": bool(item.reader_ref),
        # Not to be had again from here once it is removed.
        "own": own.is_own(item.source_id),
        "fraction": progress.fraction if progress else 0.0,
        "finished": progress.finished if progress else False,
    }


async def progress_of(session: AsyncSession, user_id: uuid.UUID) -> dict[int, ReaderProgress]:
    rows = (await session.execute(select(ReaderProgress).where(ReaderProgress.user_id == user_id))).scalars()
    return {p.item_id: p for p in rows}


async def detail(session: AsyncSession, book: Book) -> dict:
    row = await session.get(BookLibrary, book.id)
    if row is None:
        return {"ebooks": [], "audiobooks": [], "items": [], "ask_keep": False, "audio_checked": False}
    items = items_of(book, row, await all_items(session))
    progress = await progress_of(session, book.owner_id)
    # The recordings that read the very text of the e-book at hand.
    texts = {int(i.source_id) for i in items if i.source_id.isdecimal()} or {
        f["id"] for f in row.ebooks[:1]
    }

    def listed(kind: str) -> list[dict]:
        return [
            {**f, "id": str(f["id"]), "same": is_same(row, kind, f)}
            for f in _found(row, kind) if not rejected(row, kind, f)
        ]

    return {
        "ebooks": listed("ebook"),
        "audiobooks": [{**a, "same_text": a.get("gutenberg_id") in texts} for a in listed("audiobook")],
        "items": [item_out(i, progress.get(i.id)) for i in items],
        "ask_keep": row.ask_keep and any(i.status == ItemStatus.ready.value for i in items),
        "audio_checked": row.audio_checked_at is not None,
    }


async def overview(session: AsyncSession, user: User) -> dict:
    """One line per book, for the badges, and the finished books to ask about."""
    downloads = Downloads(await all_items(session))
    # Only these columns: this runs for the whole library, each time it is opened.
    rows = await session.execute(
        select(
            Book.id, Book.title, Book.authors,
            BookLibrary.ebooks, BookLibrary.audiobooks, BookLibrary.answers, BookLibrary.ask_keep,
        ).join(BookLibrary, BookLibrary.book_id == Book.id).where(Book.owner_id == user.id)
    )
    books, ask = {}, []
    for row in rows:
        mine = downloads.of(row, row)
        ready = {i.kind for i in mine if i.status == ItemStatus.ready.value}
        entry = {
            "ebook": _state(row, "ebook", mine, ready),
            "audiobook": _state(row, "audiobook", mine, ready),
        }
        if entry["ebook"] or entry["audiobook"]:
            books[str(row.id)] = entry
        if row.ask_keep and ready:
            ask.append({
                "book_id": str(row.id), "title": row.title,
                "items": [item_out(i) for i in mine if i.status == ItemStatus.ready.value],
            })
    return {"books": books, "ask_keep": ask}


def _state(row: BookLibrary, kind: str, mine: list[LibraryItem], ready: set[str]) -> str | None:
    if kind in ready:
        return "have"
    if any(i.kind == kind and i.status in (ItemStatus.queued.value, ItemStatus.downloading.value) for i in mine):
        return "coming"
    left = [f for f in _found(row, kind) if not rejected(row, kind, f)]
    if any(is_same(row, kind, f) for f in left):
        return "free"
    return "maybe" if left else None


# ----------------------------------------------------------------- reading --
async def on_finished(session: AsyncSession, book: Book) -> None:
    """The book was just marked read or listened: ask about its download."""
    row = await session.get(BookLibrary, book.id)
    if row is not None and any(
        i.status == ItemStatus.ready.value for i in items_of(book, row, await all_items(session))
    ):
        row.ask_keep = True


async def apply_readings(
    session: AsyncSession, user_id: uuid.UUID, kind: str, seen: dict[str, readers.Reading]
) -> None:
    """Record how far this person is, and move books that were started or
    finished since last time.

    Only a *change* moves a book. Someone who then puts it back, or unmarks it
    to read it again, is not overruled by the next look a few minutes later.
    Like the buttons on the shelf, this doesn't lock the book's details.
    """
    items = [i for i in await all_items(session) if i.kind == kind and i.path]
    known = await progress_of(session, user_id)
    rows = None
    now = datetime.now(timezone.utc)
    for item in items:
        reading = seen.get(readers.folder_key(item.path))
        if reading is None:
            continue
        item.reader_ref = reading.ref
        before = known.get(item.id)
        was_started = before is not None and (before.fraction > 0 or before.finished)
        started = (reading.fraction > 0 or reading.finished) and not was_started
        finished = reading.finished and not (before is not None and before.finished)
        if before is None:
            if not started:
                continue
            session.add(ReaderProgress(
                user_id=user_id, item_id=item.id, fraction=reading.fraction, finished=reading.finished, updated_at=now
            ))
        elif (before.fraction, before.finished) != (reading.fraction, reading.finished):
            before.fraction, before.finished, before.updated_at = reading.fraction, reading.finished, now
        if not (started or finished):
            continue
        rows = rows if rows is not None else await rows_of(session, user_id)
        this = Downloads([item])
        for book, row in rows:
            if this.of(book, row):
                _move(book, row, kind, now, finished=reading.finished)


def _move(book: Book, row: BookLibrary, kind: str, now: datetime, *, finished: bool) -> None:
    audio = kind == ItemKind.audiobook.value
    if finished:
        if audio and not book.is_listened:
            book.is_listened, book.date_listened = True, now
        elif not audio and not book.is_read:
            book.is_read, book.date_read = True, now
        else:
            return
        book.reading_since = book.queue_position = None
        row.ask_keep = True
    elif not (book.is_read or book.is_listened) and book.reading_since is None:
        book.reading_since, book.queue_position = now, None


async def others_reading(session: AsyncSession, item: LibraryItem, user: User) -> list[str]:
    """Who else is partway through it."""
    rows = await session.execute(
        select(User.display_name)
        .join(ReaderProgress, ReaderProgress.user_id == User.id)
        .where(
            ReaderProgress.item_id == item.id, ReaderProgress.user_id != user.id,
            ReaderProgress.fraction > 0, ReaderProgress.finished.is_(False),
        )
        .order_by(User.display_name)
    )
    return list(rows.scalars())


# ------------------------------------------------------------------ adding --
def pick(row: BookLibrary | None, kind: str, source_id: str) -> dict:
    """The found edition with this id. Only what was found for the book can be
    sampled or downloaded, never an id somebody made up."""
    for f in _found(row, kind) if row else []:
        if str(f["id"]) == source_id:
            return f
    raise LibraryError("That edition was not found for this book")


async def add(session: AsyncSession, book: Book, kind: str, source_id: str, user: User) -> LibraryItem:
    row = await session.get(BookLibrary, book.id)
    found = pick(row, kind, source_id)
    # Choosing it says it is the right book.
    row.answers = {**(row.answers or {}), f"{kind}:{source_id}": True}
    item = (
        await session.execute(
            select(LibraryItem).where(LibraryItem.kind == kind, LibraryItem.source_id == source_id)
        )
    ).scalar_one_or_none()
    if item is None:
        item = LibraryItem(
            kind=kind, source_id=source_id, title=found["title"], authors=found["authors"],
            status=ItemStatus.queued.value, added_by=user.id, size_bytes=0, done_bytes=0,
        )
        session.add(item)
    elif item.status == ItemStatus.failed.value:
        item.status, item.error, item.done_bytes, item.attempts = ItemStatus.queued.value, None, 0, 0
    return item
