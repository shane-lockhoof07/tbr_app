"""LibriVox recordings of a book, and what listeners thought of them.

LibriVox lists the recordings. The files, stars and reviews are on the
Internet Archive, which hosts them.
"""

from __future__ import annotations

import html
import re
from typing import Any

import httpx

from app.services.library import LibraryError
from app.services.library.matching import compare, short_title

API = "https://librivox.org/api/feed/audiobooks/"
SEARCH = "https://archive.org/advancedsearch.php"
METADATA = "https://archive.org/metadata/"
TIMEOUT = httpx.Timeout(30.0, connect=10.0)
HEADERS = {"User-Agent": "tbr-reading-list (self-hosted)"}

IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,100}$")
_IA_URL = re.compile(r"archive\.org/(?:details|compress|download)/([A-Za-z0-9._-]+)")
# etext/84, ebooks/84, files/84, cache/epub/84
_PG_URL = re.compile(r"gutenberg\.org/(?:etext|ebooks|files|cache/epub)/(\d+)")
_TAG = re.compile(r"<[^>]+>")


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=TIMEOUT, headers=HEADERS, follow_redirects=False)


async def _json(c: httpx.AsyncClient, url: str, **params: Any) -> dict:
    try:
        r = await c.get(url, params=params)
        if r.status_code == 404:  # LibriVox's way of saying "none"
            return {}
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise LibraryError(f"{httpx.URL(url).host} is not answering ({type(exc).__name__})") from exc
    return data if isinstance(data, dict) else {}


def gutenberg_id(url: str | None) -> int | None:
    m = _PG_URL.search(url or "")
    return int(m.group(1)) if m else None


def _identifier(book: dict) -> str | None:
    for field in ("url_iarchive", "url_zip_file"):
        m = _IA_URL.search(book.get(field) or "")
        if m and IDENTIFIER.match(m.group(1)):
            return m.group(1)
    return None


def plain(text: str | None, limit: int = 600) -> str:
    text = " ".join(html.unescape(_TAG.sub(" ", text or "")).split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def query_for(title: str) -> str:
    """What to search for: LibriVox compares letter by letter from the start of
    the title, without its leading article. Stopping before the first "Dr" or
    punctuation mark gets past "Dr." against "Dr"; compare() does the rest."""
    title = short_title(title).replace("\u2019", "'")
    words = re.sub(r"^(the|a|an)\s+(?=\S)", "", title, flags=re.I).split()
    for i, word in enumerate(words):
        if re.search(r"[^\w']", word) or word.lower() in ("dr", "mr", "mrs", "st"):
            if i >= 2:
                return " ".join(words[:i])
            start = re.match(r"[\w']{4,}", word)  # "Moby-Dick" is "Moby Dick" there
            return " ".join([*words[:i], start.group()]) if start else " ".join(words)
    return " ".join(words)


async def find(title: str, authors: list[str]) -> list[dict]:
    """Every recording of this book, best first."""
    async with client() as c:
        data = await _json(c, API, title=f"^{query_for(title)}", format="json", limit=100)
        found = []
        for b in data.get("books") or []:
            ident = _identifier(b)
            seconds = int(b.get("totaltimesecs") or 0)
            if not ident or not seconds:  # still being recorded
                continue
            people = [
                f"{a.get('first_name') or ''} {a.get('last_name') or ''}".strip()
                for a in b.get("authors") or []
            ]
            name = html.unescape(b.get("title") or "")
            verdict = compare(title, authors, name, people)
            if verdict is None:
                continue
            found.append({
                "id": ident,
                "title": name,
                "authors": people,
                "language": b.get("language") or "",
                "seconds": seconds,
                "sections": int(b.get("num_sections") or 0),
                "gutenberg_id": gutenberg_id(b.get("url_text_source")),
                "dramatic": "dramatic" in name.lower(),
                "description": plain(b.get("description")),
                "sure": verdict == "sure",
                "stars": None,
                "reviews": 0,
                "downloads": 0,
            })
        await _add_ratings(c, found)
    found.sort(key=_rank)
    return found[:20]


async def _add_ratings(c: httpx.AsyncClient, found: list[dict]) -> None:
    """Best effort: a list without stars is still useful."""
    if not found:
        return
    ids = " OR ".join(f'"{b["id"]}"' for b in found)
    try:
        data = await _json(c, SEARCH, **{
            "q": f"identifier:({ids})", "fl[]": ["identifier", "avg_rating", "num_reviews", "downloads"],
            "rows": len(found), "output": "json",
        })
    except LibraryError:
        return
    ratings = {d.get("identifier"): d for d in (data.get("response") or {}).get("docs") or []}
    for b in found:
        d = ratings.get(b["id"]) or {}
        b["reviews"] = int(d.get("num_reviews") or 0)
        b["stars"] = round(float(d["avg_rating"]), 1) if d.get("avg_rating") and b["reviews"] else None
        b["downloads"] = int(d.get("downloads") or 0)


def _rank(b: dict):
    # One five-star review says less than twenty at 4.5: pull small counts
    # towards an ordinary 4 before comparing.
    score = ((b["stars"] or 4.0) * b["reviews"] + 4.0 * 5) / (b["reviews"] + 5)
    return (not b["sure"], b["language"] != "English", b["dramatic"], -score, -b["downloads"])


def _seconds(value: Any) -> float:
    """The Archive writes lengths as 640.61, 10:40 or 1:02:03."""
    total = 0.0
    try:
        for part in str(value or "0").split(":"):
            total = total * 60 + float(part)
    except ValueError:
        return 0.0
    return total


async def details(identifier: str, kbps: int) -> dict:
    """The files of one recording: tracks in order, a cover, who reads it."""
    if not IDENTIFIER.match(identifier):
        raise LibraryError("Not an Internet Archive identifier")
    async with client() as c:
        data = await _json(c, METADATA + identifier)
    collections = (data.get("metadata") or {}).get("collection") or []
    if "librivoxaudio" not in ([collections] if isinstance(collections, str) else collections):
        raise LibraryError("That is not a LibriVox recording")
    small, large, covers = [], [], []
    for f in data.get("files") or []:
        name, size = f.get("name") or "", int(f.get("size") or 0)
        if not size or "/" in name or "\\" in name or name.startswith("."):
            continue
        entry = {
            "name": name, "size": size, "md5": f.get("md5"), "seconds": _seconds(f.get("length")),
            "title": f.get("title") or "", "track": f.get("track"),
        }
        kind = f.get("format") or ""
        if name.lower().endswith(".mp3"):
            (small if kind.startswith("64Kbps") else large).append(entry)
        elif kind == "JPEG" and size < 5_000_000:
            covers.append(entry)
    tracks = (small or large) if kbps <= 64 else (large or small)
    if not tracks:
        raise LibraryError("That recording has no MP3 files")
    return {
        "tracks": sorted(tracks, key=_track_order),
        "cover": max(covers, key=lambda e: e["size"], default=None),
        "size": sum(t["size"] for t in tracks),
    }


def _track_order(t: dict):
    m = re.match(r"\d+", str(t["track"] or ""))
    # Without track numbers, chapter_2 must still come before chapter_10.
    natural = [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", t["name"].lower())]
    return (int(m.group()) if m else 0, natural)
