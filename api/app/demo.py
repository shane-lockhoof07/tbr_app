"""Public demo mode (TBR_DEMO=true).

Everything a visitor sees is synthetic and resets every night:

- Three demo accounts, one per role, with their passwords shown on the login
  page. Nothing they do can reach a real model, a real Immich, or another
  real user: the deployment has no secrets mounted at all.
- "Screenshots" are drawn here, in code, so there are no copyrighted images.
  A canned "model" reads them, with deliberate mistakes in the fast reading
  that the overnight reading fixes, so the review flow and fast-then-refine
  can be explored for $0.
- Account and system settings are visible but refuse changes
  (`blocked_write`), so one visitor cannot lock out the next.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import DDL, select, text, update

from app.config import settings
from app.db import Base, SessionLocal
from app.services.ai.base import Usage, VisionRequest, VisionResult
from app.services.immich import DEMO_URL
from app.text import normalize

log = logging.getLogger("tbr.demo")

DEMO_FAST_MODEL = "demo-fast-reader"
DEMO_STRONG_MODEL = "demo-strong-reader"

# Shown on the login page. They protect nothing: the data is synthetic and
# resets nightly, and every account-level change is refused.
ACCOUNTS = [
    {"username": "reader", "password": "demo-reader-pass", "role": "member",
     "display_name": "Riley Reader",
     "about": "Owns a library, with screenshots waiting for review."},
    {"username": "guest", "password": "demo-guest-pass", "role": "viewer",
     "display_name": "Gale Guest",
     "about": "A viewer: can browse Riley's shared library, change nothing."},
    {"username": "admin", "password": "demo-admin-pass", "role": "admin",
     "display_name": "Ada Admin",
     "about": "Manages users and AI settings, but can't read Riley's books."},
]

# Requests refused in the demo, as (method, path prefix).
BLOCKED = [
    ("POST", "/api/admin/update"),
    ("POST", "/api/admin/users"),
    ("PATCH", "/api/admin/users"),
    ("POST", "/api/admin/ai/providers"),
    ("PATCH", "/api/admin/ai/providers"),
    ("DELETE", "/api/admin/ai/providers"),
    ("PUT", "/api/admin/ai/"),
    ("POST", "/api/auth/password"),
    ("POST", "/api/auth/logout-everywhere"),
    ("PUT", "/api/me/immich"),
    ("DELETE", "/api/me/immich"),
    ("POST", "/api/me/immich/test"),
    ("POST", "/api/shares"),
    ("DELETE", "/api/shares"),
    ("POST", "/api/immich/sync"),
    # Visitors share one account: a photo would be shown to the next one.
    ("POST", "/api/uploads"),
    ("PUT", "/api/admin/jobs/schedule"),
    ("POST", "/api/library"),
    ("DELETE", "/api/library"),
    ("PUT", "/api/me/readers"),
    ("DELETE", "/api/me/readers"),
]


def blocked_write(method: str, path: str) -> bool:
    return any(method == m and path.startswith(p) for m, p in BLOCKED)


# ------------------------------------------------------------- screenshots --
@dataclass(frozen=True)
class Sample:
    asset_id: str
    background: tuple[int, int, int]
    lines: tuple[str, ...]
    theme: str
    # (title, author, confidence) as each pass reads it.
    fast: tuple[tuple[str, str, float], ...]
    strong: tuple[tuple[str, str, float], ...]


SAMPLES = [
    Sample(
        asset_id="00000000-de00-4000-8000-000000000001",
        background=(46, 64, 89),
        lines=(
            "5 cozy fantasy books", "to read this winter",
            "1. Legends & Lattes - Travis Baldree",
            "2. The House in the Cerulean Sea - TJ Klune",
            "3. A Psalm for the Wild-Built - Becky Chambers",
            "4. Howl's Moving Castle - Diana Wynne Jones",
            "5. The Goblin Emperor - Katherine Addison",
        ),
        theme="cozy fantasy",
        fast=(
            ("Legends & Lattes", "Travis Baldree", 0.95),
            ("The House in the Cerulean See", "TJ Klune", 0.7),
            ("A Psalm for the Wild-Built", "Becky Chambers", 0.9),
            ("Howl's Moving Castle", "Diana Wynne Jones", 0.95),
        ),
        strong=(
            ("Legends & Lattes", "Travis Baldree", 0.98),
            ("The House in the Cerulean Sea", "TJ Klune", 0.97),
            ("A Psalm for the Wild-Built", "Becky Chambers", 0.96),
            ("Howl's Moving Castle", "Diana Wynne Jones", 0.98),
            ("The Goblin Emperor", "Katherine Addison", 0.95),
        ),
    ),
    Sample(
        asset_id="00000000-de00-4000-8000-000000000002",
        background=(92, 46, 60),
        lines=(
            "books that destroyed me",
            "The Book Thief", "A Little Life",
            "Klara and the Sun", "Never Let Me Go",
        ),
        theme="books that made the poster cry",
        fast=(
            ("The Book Thief", "", 0.95),
            ("A Little Life", "", 0.9),
            ("Klara and the Son", "", 0.8),
            ("Never Let Me Go", "", 0.9),
            ("The Kite Runner", "", 0.55),
        ),
        strong=(
            ("The Book Thief", "Markus Zusak", 0.97),
            ("A Little Life", "Hanya Yanagihara", 0.95),
            ("Klara and the Sun", "Kazuo Ishiguro", 0.96),
            ("Never Let Me Go", "Kazuo Ishiguro", 0.96),
        ),
    ),
    Sample(
        asset_id="00000000-de00-4000-8000-000000000003",
        background=(30, 70, 60),
        lines=(
            "sci-fi starter pack",
            "Project Hail Mary  /  Andy Weir",
            "The Left Hand of Darkness  /  Ursula K. Le Guin",
            "Children of Time  /  Adrian Tchaikovsky",
        ),
        theme="science fiction for beginners",
        fast=(
            ("Project Hail Mary", "Andy Weir", 0.96),
            ("The Left Hand of Darkness", "Ursula K. Le Guin", 0.93),
            ("Children of Tim", "Adrian Tchaikovsky", 0.6),
        ),
        strong=(
            ("Project Hail Mary", "Andy Weir", 0.98),
            ("The Left Hand of Darkness", "Ursula K. Le Guin", 0.97),
            ("Children of Time", "Adrian Tchaikovsky", 0.97),
        ),
    ),
]

# Covers are Open Library cover ids. Only the id is stored; the browser loads
# the image from covers.openlibrary.org, exactly as for a real library.
COVER_URL = "https://covers.openlibrary.org/b/id/{}-{}.jpg"


def cover_urls(cover_id: int) -> dict:
    return {"cover_url": COVER_URL.format(cover_id, "L"),
            "cover_url_thumb": COVER_URL.format(cover_id, "M")}


# The offline "catalogue": what a metadata lookup finds, by exact title.
# A misread title finds nothing, exactly as it would in the real catalogue.
CATALOG = {
    "Legends & Lattes": (["Travis Baldree"], "Fantasy", 2022, 296, 13028635),
    "The House in the Cerulean Sea": (["TJ Klune"], "Fantasy", 2020, 394, 9312772),
    "A Psalm for the Wild-Built": (["Becky Chambers"], "Science Fiction", 2021, 147, 10476616),
    "Howl's Moving Castle": (["Diana Wynne Jones"], "Fantasy", 1986, 329, 8783945),
    "The Goblin Emperor": (["Katherine Addison"], "Fantasy", 2014, 446, 9319294),
    "The Book Thief": (["Markus Zusak"], "Historical Fiction", 2005, 552, 15267110),
    "A Little Life": (["Hanya Yanagihara"], "Literary Fiction", 2015, 720, 12065783),
    "Klara and the Sun": (["Kazuo Ishiguro"], "Literary Fiction", 2021, 303, 10648686),
    "Never Let Me Go": (["Kazuo Ishiguro"], "Literary Fiction", 2005, 288, 11685000),
    "The Kite Runner": (["Khaled Hosseini"], "Literary Fiction", 2003, 371, 14846827),
    "Project Hail Mary": (["Andy Weir"], "Science Fiction", 2021, 476, 11200092),
    "The Left Hand of Darkness": (["Ursula K. Le Guin"], "Science Fiction", 1969, 304, 10618463),
    "Children of Time": (["Adrian Tchaikovsky"], "Science Fiction", 2015, 600, 8264706),
}

# Books already on the demo shelves: (title, author, genre, year, pages,
# cover id, series, position). Riley gets the first 30; the admin the rest.
SHELF = [
    ("Piranesi", "Susanna Clarke", "Fantasy", 2020, 272, 10226290, None, None),
    ("The Name of the Wind", "Patrick Rothfuss", "Fantasy", 2007, 662, 11480483, "The Kingkiller Chronicle", 1),
    ("Mistborn", "Brandon Sanderson", "Fantasy", 2006, 541, 11329782, "Mistborn", 1),
    ("The Way of Kings", "Brandon Sanderson", "Fantasy", 2010, 1007, 14658316, "The Stormlight Archive", 1),
    ("Circe", "Madeline Miller", "Fantasy", 2018, 393, 8739376, None, None),
    ("The Song of Achilles", "Madeline Miller", "Historical Fiction", 2011, 378, 7098465, None, None),
    ("The Fifth Season", "N. K. Jemisin", "Fantasy", 2015, 468, 8133598, "The Broken Earth", 1),
    ("Gideon the Ninth", "Tamsyn Muir", "Science Fiction", 2019, 448, 10139515, "The Locked Tomb", 1),
    ("All Systems Red", "Martha Wells", "Science Fiction", 2017, 144, 9157148, "Murderbot Diaries", 1),
    ("Dune", "Frank Herbert", "Science Fiction", 1965, 604, 11481354, None, None),
    ("The Martian", "Andy Weir", "Science Fiction", 2011, 369, 11447888, None, None),
    ("Leviathan Wakes", "James S. A. Corey", "Science Fiction", 2011, 561, 7314237, "The Expanse", 1),
    ("Red Rising", "Pierce Brown", "Science Fiction", 2014, 382, 8185003, "Red Rising", 1),
    ("Station Eleven", "Emily St. John Mandel", "Literary Fiction", 2014, 333, 7369961, None, None),
    ("The Night Circus", "Erin Morgenstern", "Fantasy", 2011, 387, 8773134, None, None),
    ("Educated", "Tara Westover", "Memoir", 2018, 334, 8314077, None, None),
    ("Sapiens", "Yuval Noah Harari", "History", 2011, 443, 8634250, None, None),
    ("The Midnight Library", "Matt Haig", "Literary Fiction", 2020, 288, 10313767, None, None),
    ("Where the Crawdads Sing", "Delia Owens", "Mystery", 2018, 368, 8362947, None, None),
    ("Tomorrow, and Tomorrow, and Tomorrow", "Gabrielle Zevin", "Literary Fiction", 2022, 401, 12859975, None, None),
    ("Pachinko", "Min Jin Lee", "Historical Fiction", 2017, 490, 8044605, None, None),
    ("The Seven Husbands of Evelyn Hugo", "Taylor Jenkins Reid", "Historical Fiction", 2017, 389, 8354226, None, None),
    ("Gone Girl", "Gillian Flynn", "Thriller", 2012, 415, 8368314, None, None),
    ("The Silent Patient", "Alex Michaelides", "Thriller", 2019, 325, 9407338, None, None),
    ("Rebecca", "Daphne du Maurier", "Mystery", 1938, 410, 8767961, None, None),
    ("The Hobbit", "J. R. R. Tolkien", "Fantasy", 1937, 310, 14627509, None, None),
    ("The Remains of the Day", "Kazuo Ishiguro", "Literary Fiction", 1989, 245, 95742, None, None),
    ("Anxious People", "Fredrik Backman", "Literary Fiction", 2020, 341, 10087939, None, None),
    ("Mexican Gothic", "Silvia Moreno-Garcia", "Horror", 2020, 301, 10239163, None, None),
    ("Babel", "R. F. Kuang", "Fantasy", 2022, 545, 14619878, None, None),
    # The admin's own (small) library.
    ("Jane Eyre", "Charlotte Bronte", "Literary Fiction", 1847, 532, 8235363, None, None),
    ("Frankenstein", "Mary Shelley", "Horror", 1818, 280, 12356249, None, None),
    ("The Thursday Murder Club", "Richard Osman", "Mystery", 2020, 382, 10201431, None, None),
    ("The Priory of the Orange Tree", "Samantha Shannon", "Fantasy", 2019, 827, 8802446, None, None),
    ("Lessons in Chemistry", "Bonnie Garmus", "Historical Fiction", 2022, 386, 12725772, None, None),
    ("Hyperion", "Dan Simmons", "Science Fiction", 1989, 482, 380332, "Hyperion Cantos", 1),
]
READER_SHELF = 30


def shelf_books(rows, owner_id, *, seed: int) -> list:
    """Real books with real covers, some read and rated, added over the past
    two years (so the screenshot books just ingested sort first)."""
    import random

    from app.models.book import Book

    rng = random.Random(seed)
    now = datetime.now(timezone.utc)
    books = []
    for title, author, genre, year, pages, cover, series, pos in rows:
        added = now - timedelta(days=rng.randint(3, 700), hours=rng.randint(0, 23))
        is_read = rng.random() < 0.35
        books.append(Book(
            owner_id=owner_id, title=title, authors=[author], genre=genre,
            published_year=year, page_count=pages, **cover_urls(cover),
            series_name=series, series_position=float(pos) if pos else None,
            is_read=is_read,
            rating=round(rng.uniform(6, 10) * 2) / 2 if is_read and rng.random() < 0.8 else None,
            date_added=added,
            # Never in the future, or Reading wrapped shows a year yet to come.
            date_read=min(now, added + timedelta(days=rng.randint(5, 90))) if is_read else None,
            source=rng.choice(["manual", "search", "immich"]),
        ))
    # A lived-in reading shelf: two on the go, a few lined up.
    unread = [b for b in books if not b.is_read]
    for i, book in enumerate(unread[:2]):
        book.reading_since = now - timedelta(days=4 + 9 * i)
    for i, book in enumerate(unread[2:6]):
        book.queue_position = i
    return books


def render(sample: Sample) -> bytes:
    """Draw a caption-style 'screenshot'. Deterministic, so its hash is stable."""
    img = Image.new("RGB", (720, 1280), sample.background)
    draw = ImageDraw.Draw(img)
    big = ImageFont.load_default(size=44)
    small = ImageFont.load_default(size=30)
    y = 160
    for i, line in enumerate(sample.lines):
        font = big if i == 0 else small
        draw.text((48, y), line, fill=(250, 245, 235), font=font)
        y += 90 if i == 0 else 64
    draw.text((48, 1180), "@demo.bookposter", fill=(220, 210, 200), font=small)
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=False)
    return out.getvalue()


@lru_cache
def _by_hash() -> dict[str, Sample]:
    return {hashlib.sha256(render(s)).hexdigest(): s for s in SAMPLES}


def image_for(asset_id: str) -> bytes | None:
    sample = next((s for s in SAMPLES if s.asset_id == asset_id), None)
    return render(sample) if sample else None


# ----------------------------------------------------------- canned model --
class DemoProvider:
    """Answers from the scripts above. No network, no cost."""

    kind = "demo"

    async def extract(self, model: str, request: VisionRequest) -> VisionResult:
        sample = _by_hash().get(hashlib.sha256(request.image).hexdigest())
        if sample is None:
            return VisionResult(data=None, text="This demo only knows its sample screenshots.",
                                model=model)
        books = sample.strong if model == DEMO_STRONG_MODEL else sample.fast
        await asyncio.sleep(0.3)  # a model takes a moment
        return VisionResult(
            data={
                "context": {"kind": "caption_text", "text_content": " / ".join(sample.lines),
                            "theme": sample.theme, "notes": "Synthetic demo screenshot."},
                "books": [
                    {"title": t, "author": a, "evidence": "caption", "confidence": c}
                    for t, a, c in books
                ],
            },
            usage=Usage(input_tokens=1600, output_tokens=220),
            model=model,
        )

    async def test(self, model: str) -> None:
        return None


def catalog_lookup(title: str, author: str | None) -> tuple[dict | None, float]:
    for name, (authors, genre, year, pages, cover) in CATALOG.items():
        if normalize(name) == normalize(title):
            return {
                "title": name, "authors": authors, "genre": genre,
                "published_year": year, "page_count": pages, **cover_urls(cover),
            }, 0.95
    return None, 0.0


# ------------------------------------------------------------------ reset --
async def reset(sessionmaker=SessionLocal) -> dict:
    """Wipe everything and build the demo world again."""
    import app.models  # noqa: F401
    from app.auth.passwords import hash_password
    from app.models.book import Book
    from app.models.user import AuditEvent, Role, ShelfShare, User
    from app.models.work import Job
    from app.services import immich, ingest, refine

    async with sessionmaker() as s:
        triggers = (
            await s.execute(text("SELECT name, sql FROM sqlite_master WHERE type='trigger'"))
        ).all()
        for name, _ in triggers:
            await s.execute(text(f'DROP TRIGGER "{name}"'))
        for table in reversed(Base.metadata.sorted_tables):
            await s.execute(table.delete())
        for _, sql in triggers:
            await s.execute(DDL(sql))
        await s.commit()

    users: dict[str, User] = {}
    async with sessionmaker() as s:
        for acct in ACCOUNTS:
            u = User(username=acct["username"], display_name=acct["display_name"],
                     role=Role(acct["role"]).value, password_hash=hash_password(acct["password"]))
            s.add(u)
            users[acct["username"]] = u
        await s.flush()
        s.add(ShelfShare(owner_id=users["reader"].id, viewer_id=users["guest"].id))
        s.add_all(shelf_books(SHELF[:READER_SHELF], users["reader"].id, seed=11))
        s.add_all(shelf_books(SHELF[READER_SHELF:], users["admin"].id, seed=22))
        s.add(AuditEvent(action="demo.reset", detail={"at": datetime.now(timezone.utc).isoformat()}))
        await s.commit()

    reader = users["reader"].id
    conn = immich.Connection(base_url=DEMO_URL, api_key="demo-no-key-0000")
    async with sessionmaker() as s:
        for sample in SAMPLES:
            asset = immich.Asset(id=sample.asset_id, original_file_name="screenshot.png")
            await ingest.process_asset(s, reader, asset, "Demo inbox", conn)

    # Riley rated "Klara and the Son" before noticing the typo: it is locked,
    # so the overnight pass may only *suggest* the fix.
    async with sessionmaker() as s:
        await s.execute(
            update(Book)
            .where(Book.owner_id == reader, Book.title == "Klara and the Son")
            .values(locked_at=datetime.now(timezone.utc), rating=8.0)
        )
        await s.commit()

    # The first two screenshots have had their night; the third is still
    # queued so an admin can watch it run ("Run queued jobs now").
    for sample in SAMPLES[:2]:
        await refine.refine_asset(sample.asset_id, reader)
    async with sessionmaker() as s:
        await s.execute(
            update(Job)
            .where(Job.payload["asset_id"].as_string().in_([x.asset_id for x in SAMPLES[:2]]))
            .values(status="done", finished_at=datetime.now(timezone.utc))
        )
        await s.commit()
        n_books = len((await s.execute(select(Book.id))).all())
    log.info("demo: reset complete (%s books)", n_books)
    return {"books": n_books, "users": len(users)}


async def reset_nightly() -> None:
    """Reset once a day at DEMO_RESET_AT (UTC)."""
    at = time.fromisoformat(settings.demo_reset_at)
    while True:
        now = datetime.now(timezone.utc)
        target = datetime.combine(now.date(), at, tzinfo=timezone.utc)
        if target <= now:
            target += timedelta(days=1)
        await asyncio.sleep((target - now).total_seconds())
        try:
            await reset()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("demo: nightly reset failed")


__all__ = ["ACCOUNTS", "DemoProvider", "blocked_write", "catalog_lookup", "image_for", "reset"]
