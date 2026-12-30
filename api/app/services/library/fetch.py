"""Downloading one book, into a staging folder; files.publish() moves it.

An e-book comes from Gutenberg's rsync mirror, a recording from the Internet
Archive. Every file is checked before the book counts as downloaded.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path
from urllib.parse import quote

import httpx

from app.config import settings
from app.services.library import LibraryError, files, librivox

log = logging.getLogger("tbr.library")

MAX_EBOOK_MB = 400
SAMPLE_MB = 20
MAX_TRACK_BYTES = 2 * 1024**3
TIMEOUT = httpx.Timeout(60.0, connect=15.0)

# (bytes so far, bytes in all)
Progress = Callable[[int, int], Awaitable[None]]


async def _rsync(source: str, target: Path, max_mb: int) -> bool:
    """Copy one file. False if the mirror does not have it."""
    proc = await asyncio.create_subprocess_exec(
        "rsync", "--no-motd", "--timeout=60", "--contimeout=20", f"--max-size={max_mb}m",
        "--no-links", "--", source, str(target),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, err = await asyncio.wait_for(proc.communicate(), timeout=1800)
    except (TimeoutError, asyncio.CancelledError):
        proc.kill()
        await proc.wait()
        raise
    if proc.returncode == 0:
        return target.is_file()  # absent if it was over --max-size
    if proc.returncode == 23:  # "some files could not be transferred": no such file
        return False
    log.warning("library: rsync %s: exit %s: %s", source, proc.returncode, err.decode(errors="replace")[-300:])
    raise LibraryError("Project Gutenberg's mirror is not answering. Try again later.")


async def ebook(number: int, target: Path, *, sample: bool = False) -> None:
    """With pictures for keeping, without them for a sample. The plain
    "images" file is EPUB 2, which old e-readers can open too."""
    names = [f"pg{number}-images.epub", f"pg{number}-images-3.epub", f"pg{number}.epub"]
    if sample:
        names.reverse()
    for name in names:
        source = f"{settings.gutenberg_mirror}/{number}/{name}"
        if await _rsync(source, target, SAMPLE_MB if sample else MAX_EBOOK_MB):
            return
    raise LibraryError("Project Gutenberg has no EPUB of this book")


def _archive_host(url: httpx.URL) -> bool:
    host = url.host.lower()
    return url.scheme == "https" and (host == "archive.org" or host.endswith(".archive.org"))


async def open_file(client: httpx.AsyncClient, identifier: str, name: str, headers: dict | None = None):
    """A streamed response for one file. The Archive redirects to the machine
    that holds it; only its own machines are followed."""
    url = httpx.URL(f"https://archive.org/download/{identifier}/{quote(name)}")
    for _ in range(5):
        r = await client.send(client.build_request("GET", url, headers=headers), stream=True)
        if not r.is_redirect:
            return r
        url = url.join(r.headers.get("location", ""))
        await r.aclose()
        if not _archive_host(url):
            raise LibraryError(f"The Internet Archive sent us to an unexpected site ({url.host})")
    raise LibraryError("The Internet Archive kept redirecting")


async def _track(client, identifier: str, entry: dict, target: Path, on_bytes) -> None:
    size, digest = 0, hashlib.md5(usedforsecurity=False)
    r = await open_file(client, identifier, entry["name"])
    try:
        r.raise_for_status()
        with open(target, "wb") as f:
            async for chunk in r.aiter_bytes(256 * 1024):
                size += len(chunk)
                if size > MAX_TRACK_BYTES:
                    raise LibraryError("A file in that recording is unreasonably large")
                digest.update(chunk)
                await asyncio.to_thread(f.write, chunk)
                await on_bytes(len(chunk))
    finally:
        await r.aclose()
    # The Archive lists each file's checksum.
    if entry["md5"] and digest.hexdigest() != entry["md5"]:
        target.unlink(missing_ok=True)
        raise LibraryError(f"{entry['name']} arrived damaged")


async def audiobook(identifier: str, work: Path, info: dict, progress: Progress) -> None:
    """All tracks of a recording. Tracks already in `work` from an attempt that
    was cut off are not fetched again."""
    details = await librivox.details(identifier, settings.library_audio_kbps)
    tracks, total = details["tracks"], details["size"]
    files.need_space(total)
    done = 0

    async def on_bytes(n: int) -> None:
        nonlocal done
        done += n
        await progress(done, total)

    await progress(0, total)
    async with httpx.AsyncClient(timeout=TIMEOUT, headers=librivox.HEADERS, follow_redirects=False) as client:
        for i, track in enumerate(tracks, 1):
            title = files.safe_name(track["title"] or Path(track["name"]).stem, 60)
            target = work / f"{i:03d} {title}.mp3"
            if target.is_file() and target.stat().st_size == track["size"]:
                await on_bytes(track["size"])
                continue
            for attempt in range(3):
                before = done
                partial = target.with_suffix(".part")
                try:
                    await _track(client, identifier, track, partial, on_bytes)
                    partial.rename(target)
                    break
                except (httpx.HTTPError, LibraryError) as exc:
                    done = before
                    log.warning("library: %s/%s attempt %s: %s", identifier, track["name"], attempt + 1, exc)
                    if attempt == 2:
                        raise LibraryError(
                            "The Internet Archive stopped answering part-way. Try again; it continues where it stopped."
                        ) from exc
                    await asyncio.sleep(2 * 4**attempt)
        if details["cover"]:
            try:
                await _track(client, identifier, details["cover"], work / "cover.jpg", _ignore)
            except (httpx.HTTPError, LibraryError):
                (work / "cover.jpg").unlink(missing_ok=True)
    # Audiobookshelf reads this file, so it need not guess from folder names.
    (work / "metadata.json").write_text(
        json.dumps({
            "title": info["title"], "authors": info["authors"],
            "narrators": [info["narrator"]] if info.get("narrator") else [],
            "description": info.get("description") or None,
            "publisher": "LibriVox", "language": info.get("language") or None,
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


async def _ignore(_n: int) -> None:
    return None


def clear(work: Path) -> None:
    shutil.rmtree(work, ignore_errors=True)
