"""Project Gutenberg's catalogue: one CSV file they publish for this purpose
and rebuild weekly, so finding a book never touches their website."""

from __future__ import annotations

import asyncio
import csv
import logging
import tempfile
import time
from pathlib import Path

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.library import GutenbergBook
from app.services import library
from app.services.library.matching import compare, same_author, title_key

log = logging.getLogger("tbr.library")

URL = "https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv"
USER_AGENT = "tbr-reading-list (self-hosted; weekly catalogue download)"
# It has ~79,000 entries and is ~21 MB. Far outside that, it is not the file.
MIN_BOOKS = 20_000
MAX_BYTES = 200 * 1024 * 1024
CHUNK = 1000


def parse(path: Path):
    """Yield (id, title, title_key, authors, language) for every text."""
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        for row in csv.DictReader(f):
            if row.get("Type") != "Text" or not (row.get("Text#") or "").isdigit():
                continue
            title = " ".join((row.get("Title") or "").split("\n")[0].split())
            key = title_key(row.get("Title") or "")
            if not title or not key:
                continue
            people = [a.strip() for a in (row.get("Authors") or "").split(";") if a.strip()]
            # "[Translator]", "[Illustrator]": only of use if nobody wrote it.
            writers = [a for a in people if not a.endswith("]")] or people
            yield int(row["Text#"]), title, key, writers, (row.get("Language") or "")[:32]


async def download(path: Path) -> None:
    size = 0
    async with (
        httpx.AsyncClient(timeout=60, follow_redirects=False, headers={"User-Agent": USER_AGENT}) as client,
        client.stream("GET", URL) as r,
    ):
        r.raise_for_status()
        with open(path, "wb") as f:
            async for chunk in r.aiter_bytes(256 * 1024):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise library.LibraryError("Gutenberg's catalogue is unexpectedly large")
                f.write(chunk)


async def load(path: Path) -> int:
    """Import the file. Short transactions, so the app stays usable, and books
    are only dropped once the whole new list is in."""
    rows = await asyncio.to_thread(lambda: list(parse(path)))
    if len(rows) < MIN_BOOKS:
        raise library.LibraryError(f"Gutenberg's catalogue only had {len(rows)} books in it; keeping the old one")
    batch = int(time.time())
    for i in range(0, len(rows), CHUNK):
        values = [
            {"id": n, "title": t, "title_key": k, "authors": a, "language": lang, "batch": batch}
            for n, t, k, a, lang in rows[i : i + CHUNK]
        ]
        stmt = insert(GutenbergBook)
        stmt = stmt.on_conflict_do_update(
            index_elements=["id"],
            set_={c: stmt.excluded[c] for c in ("title", "title_key", "authors", "language", "batch")},
        )
        async with library.sessionmaker() as s:
            await s.execute(stmt, values)
            await s.commit()
        await asyncio.sleep(0)
    async with library.sessionmaker() as s:
        await s.execute(delete(GutenbergBook).where(GutenbergBook.batch != batch))
        await s.commit()
    return len(rows)


async def refresh() -> int:
    with tempfile.TemporaryDirectory(dir=_scratch()) as d:
        path = Path(d) / "catalog.csv"
        await download(path)
        count = await load(path)
    log.info("library: catalogue has %s books", count)
    return count


def _scratch() -> str:
    from app.services.library import files

    # Not /tmp, which is small where the root filesystem is read-only.
    return str(files.staging())


async def current_batch(session: AsyncSession) -> int | None:
    return (await session.execute(select(func.max(GutenbergBook.batch)))).scalar_one()


async def find(session: AsyncSession, title: str, authors: list[str]) -> list[dict]:
    """The editions of this book, best first."""
    key = title_key(title)
    if not key:
        return []
    rows = (
        await session.execute(
            select(GutenbergBook).where(GutenbergBook.title_key == key).order_by(GutenbergBook.id).limit(200)
        )
    ).scalars()
    found = []
    for row in rows:
        verdict = compare(title, authors, row.title, row.authors)
        if verdict:
            found.append({
                "id": row.id, "title": row.title, "authors": row.authors,
                "language": row.language, "sure": verdict == "sure",
            })
    if not any(f["sure"] for f in found) and " " in key:
        # "A Christmas Carol in Prose": the same author and a longer title is
        # worth asking about.
        longer = await session.execute(
            select(GutenbergBook)
            .where(GutenbergBook.title_key >= key + " ", GutenbergBook.title_key < key + "!")
            .order_by(GutenbergBook.id)
            .limit(50)
        )
        near = [b for b in longer.scalars() if any(same_author(a, w) == "sure" for a in authors for w in b.authors)]
        found += [
            {"id": b.id, "title": b.title, "authors": b.authors, "language": b.language, "sure": False} for b in near[:3]
        ]
    # English first, then the oldest entry, which is usually the one everybody reads.
    found.sort(key=lambda b: (not b["sure"], b["language"].split(";")[0].strip() != "en", b["id"]))
    return found[:12]
