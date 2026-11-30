"""Generate realistic dummy data for API and UI development.

The point is volume and variety, not realism of any individual row: enough books
to make virtualized scrolling and index behavior observable, with the awkward
shapes the UI has to survive — very long titles, missing covers, missing genres,
partially-filled series, books flagged for review.

Usage:  python -m seed.seed [--count N] [--reset]
"""

import argparse
import asyncio
import random
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select

from app.db import SessionLocal
from app.models.book import Book
from app.models.user import User

SEED = 20260904
GENRES = [
    "Fantasy", "Science Fiction", "Mystery", "Thriller", "Romance",
    "Historical Fiction", "Literary Fiction", "Horror", "Young Adult",
    "Biography", "Memoir", "History", "Science", "Philosophy",
    "Self-Help", "True Crime", "Poetry", "Essays",
]

# Real-ish series so grouping has something meaningful to cluster.
SERIES = [
    ("The Kingkiller Chronicle", 3), ("Mistborn", 4), ("The Expanse", 9),
    ("Discworld", 8), ("The Broken Earth", 3), ("Wayfarers", 4),
    ("The First Law", 3), ("Red Rising", 5), ("Murderbot Diaries", 6),
    ("The Locked Tomb", 4),
]

TITLE_WORDS_A = [
    "The", "A", "Last", "First", "Silent", "Broken", "Hidden", "Burning",
    "Distant", "Golden", "Crimson", "Hollow", "Endless", "Frozen", "Bitter",
]
TITLE_WORDS_B = [
    "Empire", "Garden", "River", "Machine", "Season", "Library", "Winter",
    "Compass", "Cathedral", "Orchard", "Harbor", "Lantern", "Archive",
    "Kingdom", "Mirror", "Threshold", "Wilderness", "Signal",
]
TITLE_WORDS_C = [
    "of Ash", "of Salt", "of Glass", "of Thorns", "in Autumn", "at Dusk",
    "of the North", "and Bone", "of Small Mercies", "Between Worlds", "",
    "", "",
]

FIRST = [
    "Ava", "Marcus", "Yuki", "Priya", "Tomas", "Ines", "Rafael", "Nora",
    "Kwame", "Sofia", "Dmitri", "Leila", "Owen", "Mei", "Aleksander",
    "Chidi", "Hana", "Bjorn", "Camila", "Idris",
]
LAST = [
    "Okafor", "Lindqvist", "Barnes", "Nakamura", "Delacroix", "Moreau",
    "Vasquez", "Halloway", "Osei", "Petrova", "Whitfield", "Amari",
    "Castellanos", "Brennan", "Sato", "Ferreira", "Kowalski", "Ndiaye",
]

PUBLISHERS = [
    "Tor Books", "Orbit", "Penguin Random House", "HarperCollins",
    "Del Rey", "Gollancz", "Riverhead Books", "Farrar, Straus and Giroux",
    "Vintage", "Bloomsbury",
]

LONG_TITLE = (
    "An Exhaustively Annotated Account of the Several Improbable Voyages "
    "Undertaken by the Cartographer's Youngest Daughter, Volume One"
)


def covers(rng: random.Random) -> tuple[str | None, str | None]:
    """No cover images: the UI draws a cover from the title.

    Seed data used to hotlink a placeholder-image service. That needs a CSP
    exception and sends every demo visitor's address to a third party, for
    pictures of nothing. The generated covers look better anyway.
    """
    return None, None


def make_title(rng: random.Random) -> str:
    parts = [rng.choice(TITLE_WORDS_A), rng.choice(TITLE_WORDS_B)]
    tail = rng.choice(TITLE_WORDS_C)
    if tail:
        parts.append(tail)
    return " ".join(parts)


def make_author(rng: random.Random) -> str:
    return f"{rng.choice(FIRST)} {rng.choice(LAST)}"


def build_books(count: int, owner_id, *, seed: int = SEED) -> list[Book]:
    rng = random.Random(seed)
    now = datetime.now(timezone.utc)
    books: list[Book] = []
    used_titles: set[str] = set()

    # Series books first, so grouping has full and partial series to render.
    for series_name, length in SERIES:
        author = make_author(rng)
        genre = rng.choice(GENRES[:8])
        # Some series are deliberately incomplete — the user owns books 1, 2, 5.
        positions = sorted(
            rng.sample(range(1, length + 1), k=max(1, int(length * rng.uniform(0.5, 1.0))))
        )
        for pos in positions:
            title = f"{series_name} Book {pos}: {make_title(rng)}"
            series_thumb, series_full = covers(rng)
            added = now - timedelta(days=rng.randint(0, 700), hours=rng.randint(0, 23))
            is_read = rng.random() < 0.3
            is_listened = rng.random() < 0.12
            books.append(
                Book(
                    owner_id=owner_id,
                    title=title,
                    authors=[author],
                    genre=genre,
                    series_name=series_name,
                    # Occasional fractional position (novellas), per the spec.
                    series_position=float(pos) + (0.5 if rng.random() < 0.12 else 0.0),
                    page_count=rng.randint(280, 900),
                    published_year=rng.randint(1998, 2025),
                    publisher=rng.choice(PUBLISHERS),
                    isbn13=f"978{rng.randint(1000000000, 9999999999)}",
                    cover_url_thumb=series_thumb,
                    cover_url=series_full,
                    description=" ".join(make_title(rng) for _ in range(12)),
                    is_read=is_read,
                    is_listened=is_listened,
                    rating=(
                        round(rng.uniform(4, 10) * 2) / 2
                        if (is_read or is_listened) and rng.random() < 0.8
                        else None
                    ),
                    date_added=added,
                    date_read=(
                        added + timedelta(days=rng.randint(1, 120)) if is_read else None
                    ),
                    date_listened=(
                        added + timedelta(days=rng.randint(1, 120))
                        if is_listened
                        else None
                    ),
                    source=rng.choice(["manual", "search", "immich"]),
                )
            )
            used_titles.add(title)

    while len(books) < count:
        title = LONG_TITLE if len(books) == count - 1 else make_title(rng)
        if title in used_titles and title != LONG_TITLE:
            title = f"{title} {rng.randint(2, 99)}"
        used_titles.add(title)

        added = now - timedelta(days=rng.randint(0, 900), hours=rng.randint(0, 23))
        # Finished books split across formats: mostly read, some audiobooks, a
        # few both — enough of each to exercise the format sort and the badges.
        roll = rng.random()
        is_read = roll < 0.22
        is_listened = 0.22 <= roll < 0.33 or (is_read and rng.random() < 0.15)
        # ~8% arrived via the AI path and still want a look; a few have no genre.
        needs_review = rng.random() < 0.08
        source = "immich" if needs_review or rng.random() < 0.4 else rng.choice(
            ["manual", "search"]
        )
        thumb, full = covers(rng)

        books.append(
            Book(
                owner_id=owner_id,
                title=title,
                authors=[make_author(rng)]
                + ([make_author(rng)] if rng.random() < 0.12 else []),
                genre=None if rng.random() < 0.09 else rng.choice(GENRES),
                page_count=None if rng.random() < 0.07 else rng.randint(120, 1100),
                published_year=rng.randint(1955, 2025),
                publisher=rng.choice(PUBLISHERS),
                isbn13=None if rng.random() < 0.15 else f"978{rng.randint(1000000000, 9999999999)}",
                cover_url_thumb=thumb,
                cover_url=full,
                description=(
                    None if rng.random() < 0.1
                    else " ".join(make_title(rng) for _ in range(rng.randint(8, 25)))
                ),
                is_read=is_read,
                is_listened=is_listened,
                rating=(
                    round(rng.uniform(4, 10) * 2) / 2
                    if (is_read or is_listened) and rng.random() < 0.8
                    else None
                ),
                date_added=added,
                date_read=(
                    added + timedelta(days=rng.randint(1, 200)) if is_read else None
                ),
                date_listened=(
                    added + timedelta(days=rng.randint(1, 200)) if is_listened else None
                ),
                source=source,
                user_notes=(
                    None if rng.random() < 0.85
                    else "Recommended by a friend. Start after the current one."
                ),
                needs_review=needs_review,
                immich_asset_id=(
                    f"seed-asset-{len(books):05d}" if source == "immich" else None
                ),
                extraction_confidence=(
                    round(rng.uniform(0.35, 0.72), 2) if needs_review
                    else (round(rng.uniform(0.85, 0.99), 2) if source == "immich" else None)
                ),
            )
        )

    return books


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--username", required=True, help="whose library to fill")
    parser.add_argument("--count", type=int, default=400)
    parser.add_argument(
        "--reset", action="store_true", help="delete that user's existing books first"
    )
    args = parser.parse_args()

    async with SessionLocal() as session:
        user = (
            await session.execute(select(User).where(User.username == args.username.lower()))
        ).scalar_one_or_none()
        if user is None:
            raise SystemExit(f"No user {args.username!r}")
        if args.reset:
            await session.execute(delete(Book).where(Book.owner_id == user.id))
            await session.commit()

        existing = (
            await session.execute(
                select(func.count()).select_from(Book).where(Book.owner_id == user.id)
            )
        ).scalar_one()
        if existing and not args.reset:
            print(f"{existing} books already present; use --reset to replace. Skipping.")
            return

        books = build_books(args.count, user.id)
        session.add_all(books)
        await session.commit()

    read = sum(1 for b in books if b.is_read)
    listened = sum(1 for b in books if b.is_listened)
    both = sum(1 for b in books if b.is_read and b.is_listened)
    rated = sum(1 for b in books if b.rating is not None)
    review = sum(1 for b in books if b.needs_review)
    series = len({b.series_name for b in books if b.series_name})
    print(
        f"Seeded {len(books)} books for {user.username} "
        f"({read} read, {listened} listened, {both} both, {rated} rated, "
        f"{review} need review, "
        f"{series} series)."
    )


if __name__ == "__main__":
    asyncio.run(main())
