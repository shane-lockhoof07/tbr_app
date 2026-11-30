"""Book metadata lookup via Open Library.

The V1 spec called for Google Books, but its unauthenticated API now answers
every request with HTTP 429 — the default per-project daily quota is zero, so a
key is mandatory. Open Library needs no key and no quota, at the cost of noisier
data: more edition duplicates and free-form subject tags rather than a fixed
category list. Section 3.3 of the spec already required mapping whatever the
source returns onto a normalized genre, so that part is unchanged.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import httpx

SEARCH_URL = "https://openlibrary.org/search.json"
COVER_URL = "https://covers.openlibrary.org/b/id/{cover_id}-{size}.jpg"

# Only the fields we use — the default response is very large.
FIELDS = ",".join(
    [
        "key",
        "title",
        "subtitle",
        "author_name",
        "first_publish_year",
        "number_of_pages_median",
        "isbn",
        "cover_i",
        "publisher",
        "subject",
        "language",
    ]
)

TIMEOUT = httpx.Timeout(10.0, connect=5.0)


class MetadataUnavailable(RuntimeError):
    """The metadata provider could not be reached or returned bad data."""


# Normalized genres (spec 3.3). Open Library subjects are free-form and often
# number in the hundreds per work, so the first match in this ordered list wins.
# Order matters: more specific genres are checked before broader ones.
GENRE_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("Fantasy", ("fantasy", "sword and sorcery", "epic fantasy")),
    ("Science Fiction", ("science fiction", "sci-fi", "scifi", "space opera", "dystopia")),
    ("Horror", ("horror", "ghost stories", "vampires")),
    ("Mystery", ("mystery", "detective", "whodunit")),
    ("Thriller", ("thriller", "suspense", "espionage")),
    ("True Crime", ("true crime",)),
    ("Romance", ("romance", "love stories")),
    ("Historical Fiction", ("historical fiction",)),
    ("Young Adult", ("young adult", "juvenile fiction", "teen")),
    ("Poetry", ("poetry", "poems")),
    ("Essays", ("essays",)),
    ("Memoir", ("memoir", "autobiography", "personal narrative")),
    ("Biography", ("biography", "biographies")),
    ("History", ("history", "historical")),
    # Deliberately excludes a bare "science": it is a substring of "science
    # fiction", so it would claim every sci-fi novel. Popular-science books
    # carry these more specific tags instead.
    (
        "Science",
        (
            "popular science",
            "physics",
            "biology",
            "astronomy",
            "mathematics",
            "chemistry",
            "evolution",
            "natural history",
        ),
    ),
    ("Philosophy", ("philosophy", "ethics")),
    ("Self-Help", ("self-help", "self-improvement", "personal growth")),
    ("Business", ("business", "economics", "management")),
    ("Travel", ("travel", "voyages")),
    ("Cooking", ("cooking", "cookbooks", "recipes")),
    # Broad catch-alls last, so they never shadow a specific match above.
    ("Literary Fiction", ("literary", "fiction",)),
    ("Non-fiction", ("nonfiction", "non-fiction")),
]

# How many trailing entries of GENRE_RULES are the broad catch-alls.
CATCH_ALL_COUNT = 2


def normalize_genre(subjects: list[str] | None) -> str | None:
    """Map Open Library's free-form subjects onto one normalized genre.

    Books routinely carry several overlapping tags — Dune is filed under both
    "fantasy fiction" and "science fiction" — so this counts how many subjects
    support each genre rather than taking the first rule that matches. The
    strongest signal wins, with GENRE_RULES order breaking ties, which keeps
    the specific genres ahead of the broad catch-alls at the end of the list.
    """
    if not subjects:
        return None
    haystack = [s.lower() for s in subjects[:60]]

    def best_of(rules):
        chosen, top = None, 0
        for genre, needles in rules:
            score = sum(
                1 for subject in haystack if any(needle in subject for needle in needles)
            )
            # Strictly greater, so an earlier (more specific) rule wins ties.
            if score > top:
                chosen, top = genre, score
        return chosen

    # Specific genres first. The catch-alls are only consulted when nothing
    # specific matched: "fiction" appears in far more subject strings than
    # "science fiction" does, so counting them together would let the broad
    # bucket swamp every novel.
    return best_of(GENRE_RULES[:-CATCH_ALL_COUNT]) or best_of(
        GENRE_RULES[-CATCH_ALL_COUNT:]
    )


def _isbns(raw: list[str] | None) -> tuple[str | None, str | None]:
    """Pick one ISBN-13 and one ISBN-10 from the edition list."""
    isbn13 = isbn10 = None
    for value in raw or []:
        digits = re.sub(r"[^0-9Xx]", "", value)
        if len(digits) == 13 and isbn13 is None:
            isbn13 = digits
        elif len(digits) == 10 and isbn10 is None:
            isbn10 = digits.upper()
        if isbn13 and isbn10:
            break
    return isbn13, isbn10


# Open Library indexes a lot of unofficial study guides and "summary of X"
# cash-ins alongside the real book, and they often rank near the top. They are
# never what someone searching for a novel wants, so they are filtered out.
_JUNK_TITLE = re.compile(
    r"\b(summary|analysis|study guide|workbook|conversation starters|"
    r"key takeaways|book club questions|quicklet|sparknotes|cliffsnotes)\b",
    re.IGNORECASE,
)
_JUNK_PUBLISHER = re.compile(
    r"(summary|summaries|quicklet|instaread|everest media|irb media|"
    r"sparknotes|bookrags)",
    re.IGNORECASE,
)


def looks_like_study_guide(doc: dict[str, Any]) -> bool:
    """True for unofficial summaries and study guides about a book."""
    title = f"{doc.get('title') or ''} {doc.get('subtitle') or ''}"
    if _JUNK_TITLE.search(title):
        return True
    for pub in (doc.get("publisher") or [])[:3]:
        if _JUNK_PUBLISHER.search(pub or ""):
            return True
    for author in (doc.get("author_name") or [])[:3]:
        if _JUNK_PUBLISHER.search(author or ""):
            return True
    return False


def parse_doc(doc: dict[str, Any]) -> dict[str, Any]:
    """Convert one Open Library search doc into our book shape."""
    isbn13, isbn10 = _isbns(doc.get("isbn"))
    cover_id = doc.get("cover_i")

    title = (doc.get("title") or "").strip()
    subtitle = (doc.get("subtitle") or "").strip()
    # Keep the subtitle in the stored title — the frontend trims it for display
    # (app/src/utils/title.js), so nothing is lost here.
    if subtitle and subtitle.lower() not in title.lower():
        title = f"{title}: {subtitle}"

    return {
        "source_id": doc.get("key"),
        "title": title,
        "authors": doc.get("author_name") or [],
        "isbn13": isbn13,
        "isbn10": isbn10,
        # -M is roughly 180px wide, right for the grid; -L for the dialog.
        "cover_url_thumb": COVER_URL.format(cover_id=cover_id, size="M")
        if cover_id
        else None,
        "cover_url": COVER_URL.format(cover_id=cover_id, size="L") if cover_id else None,
        "page_count": doc.get("number_of_pages_median"),
        "published_year": doc.get("first_publish_year"),
        "publisher": (doc.get("publisher") or [None])[0],
        "genre": normalize_genre(doc.get("subject")),
    }


async def search_books(
    query: str, *, limit: int = 20, client: httpx.AsyncClient | None = None
) -> list[dict[str, Any]]:
    """Free-text search. Returns parsed candidates, best match first."""
    query = query.strip()
    if not query:
        return []

    params = {
        "q": query,
        "limit": limit,
        "fields": FIELDS,
        # Open Library ranks by relevance by default; editions of the same work
        # are collapsed because the search endpoint returns works, not editions.
    }

    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT)
    try:
        response = await client.get(SEARCH_URL, params=params)
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise MetadataUnavailable(str(exc)) from exc
    finally:
        if owns_client:
            await client.aclose()

    docs = data.get("docs") or []
    # A doc with no title is unusable; a doc with no author is still worth
    # showing, since the user can fill it in.
    return [
        parsed
        for doc in docs
        if not looks_like_study_guide(doc) and (parsed := parse_doc(doc))["title"]
    ]


def _tokens(value: str) -> list[str]:
    return re.sub(r"[^\w\s]", " ", value.lower()).split()


def title_similarity(a: str, b: str) -> float:
    """How well a searched title matches a candidate's title.

    Plain Jaccard overlap punishes subtitles badly: searching "Babel" against
    "Babel: Or the Necessity of Violence" scored 0.17, below an unrelated
    "Babel-17" at 0.50 — so the wrong book won. The query is what someone wrote
    down and the candidate is the full catalogue title, so containment matters
    more than symmetry: a candidate whose title starts with the whole query
    scores near the top, with a small penalty per extra word so an exact title
    still wins outright.
    """
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0

    sa, sb = set(ta), set(tb)
    if sa == sb:
        return 1.0

    # The query appears in full at the front of the candidate — "Babel" in
    # "Babel: Or the Necessity of Violence". Almost certainly the right book.
    if len(ta) <= len(tb) and tb[: len(ta)] == ta:
        extra = tb[len(ta) :]
        # ...unless what follows is a bare number. "Babel-17" and "Dune 2" are
        # different books from "Babel" and "Dune", not subtitled editions of
        # them, so they should not outrank a genuine subtitle match.
        if extra and all(word.isdigit() for word in extra):
            return 0.55
        return max(0.75, 0.95 - 0.03 * len(extra))

    # Every query word is present, but not as a leading run.
    if sa <= sb:
        return max(0.6, 0.85 - 0.03 * (len(sb) - len(sa)))

    return len(sa & sb) / len(sa | sb)


# Subject words that a screenshot's theme might echo, mapped to the genre they
# imply. Used only to break ties between editions — never to reject a match.
_THEME_HINTS: list[tuple[tuple[str, ...], str]] = [
    (("fantasy", "dragon", "magic", "fae", "romantasy"), "Fantasy"),
    (("sci-fi", "scifi", "science fiction", "space", "dystopia"), "Science Fiction"),
    (("romance", "romcom", "love story", "spicy"), "Romance"),
    (("thriller", "suspense"), "Thriller"),
    (("mystery", "detective", "whodunit"), "Mystery"),
    (("horror", "scary", "creepy"), "Horror"),
    (("memoir", "biography", "true story"), "Memoir"),
    (("history", "historical"), "History"),
    (("ya", "young adult"), "Young Adult"),
    (("mythology", "greek", "retelling"), "Fantasy"),
]


def genre_from_theme(theme: str | None) -> str | None:
    """Guess the genre a screenshot's theme is pointing at.

    A caption like "greek mythology retellings" or "cozy fantasy recs" says a
    lot about which edition of an ambiguously-titled book is meant.
    """
    if not theme:
        return None
    lowered = theme.lower()
    for needles, genre in _THEME_HINTS:
        if any(needle in lowered for needle in needles):
            return genre
    return None


async def resolve(
    title: str,
    author: str | None = None,
    *,
    theme: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[dict[str, Any] | None, float]:
    from app.config import settings

    if settings.demo:
        from app import demo

        return demo.catalog_lookup(title, author)
    """Best match for a title/author pair, with a confidence score.

    Used by the ingestion path, where there is no user to pick from a list.
    Returns (candidate, score); the caller decides what score is good enough to
    accept without review.

    `theme` is the screenshot's context — "greek mythology retellings", "cozy
    fantasy". Short titles are frequently ambiguous ("Circe", "Home", "Beach
    Read"), and the theme is often the only thing distinguishing the intended
    book from an unrelated one with the same name. It nudges the ranking; it
    never filters, so an unhelpful theme cannot lose a correct match.
    """
    query = f"{title} {author}".strip() if author else title
    try:
        results = await search_books(query, limit=5, client=client)
    except MetadataUnavailable:
        return None, 0.0
    if not results:
        return None, 0.0

    hinted_genre = genre_from_theme(theme)

    best, best_score = None, 0.0
    for candidate in results:
        score = title_similarity(title, candidate["title"])
        if author and candidate["authors"]:
            # An author match is strong evidence; weight it alongside the title.
            author_hit = any(
                title_similarity(author, a) > 0.5 for a in candidate["authors"]
            )
            score = score * 0.7 + (0.3 if author_hit else 0.0)
        if hinted_genre and candidate.get("genre") == hinted_genre:
            # A small thumb on the scale: enough to separate two same-titled
            # books, not enough to promote a poor title match over a good one.
            score += 0.12
        if score > best_score:
            best, best_score = candidate, min(score, 1.0)

    return best, round(best_score, 3)


__all__ = [
    "MetadataUnavailable",
    "genre_from_theme",
    "normalize_genre",
    "parse_doc",
    "resolve",
    "search_books",
    "title_similarity",
]


async def _demo() -> None:  # pragma: no cover - manual smoke check
    for row in await search_books("project hail mary", limit=3):
        print(row["title"], "|", row["authors"], "|", row["genre"])


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(_demo())
