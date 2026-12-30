"""Kavita (e-books) and Audiobookshelf (audiobooks), as one person sees them.

Both report the folder a book sits in, and this app chose that folder's name,
so books are recognised by folder: titles inside the files often differ from
the ones on the shelf.

The addresses are the operator's settings; people only supply a key, so a key
is never sent anywhere else.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import httpx

from app.config import settings
from app.models.library import ItemKind, LibraryItem
from app.services.library import LibraryError

log = logging.getLogger("tbr.library")
TIMEOUT = httpx.Timeout(20.0, connect=5.0)
PAGE = 200


@dataclass(frozen=True)
class Reading:
    ref: str  # the book's id in the reader app
    fraction: float
    finished: bool


def folder_key(path: str) -> str:
    """The last two folders: author/book."""
    return "/".join(path.replace("\\", "/").strip("/").split("/")[-2:])


class Reader:
    app = name = kind = ""

    def __init__(self, url: str, public_url: str):
        self.url = url.rstrip("/")
        self.public_url = (public_url or url).rstrip("/")

    def headers(self, key: str) -> dict:
        raise NotImplementedError

    async def _call(self, c: httpx.AsyncClient, method: str, path: str, **kw):
        try:
            r = await c.request(method, self.url + path, **kw)
        except httpx.HTTPError as exc:
            raise LibraryError(f"{self.name} is not answering") from exc
        if r.status_code == 401:
            raise LibraryError(f"{self.name} does not accept this key")
        if r.status_code == 403:
            raise LibraryError(f"Your {self.name} account may not do this")
        if r.status_code >= 300:
            raise LibraryError(f"{self.name} answered with an error ({r.status_code})")
        try:
            return r.json() if r.content else None
        except ValueError:
            return None

    def client(self, key: str) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=TIMEOUT, headers=self.headers(key), follow_redirects=False)

    async def readings(self, key: str) -> dict[str, Reading]:
        """Every book this person can see, by folder_key."""
        raise NotImplementedError

    async def scan(self, key: str) -> None:
        """Look for new and removed books now (needs an admin's key)."""
        raise NotImplementedError

    async def forget(self, key: str, path: str) -> None:
        """A removed book. Kavita notices by itself when it scans."""

    def link(self, item: LibraryItem) -> str:
        raise NotImplementedError


class Kavita(Reader):
    app, name, kind = "kavita", "Kavita", ItemKind.ebook.value
    FILTER = {"id": 0, "name": "", "statements": [], "combination": 1, "sortOptions": None, "limitTo": 0}

    def headers(self, key):
        return {"x-api-key": key}

    async def readings(self, key):
        out: dict[str, Reading] = {}
        async with self.client(key) as c:
            for page in range(1, 200):
                rows = await self._call(
                    c, "POST", "/api/Series/all-v2", params={"PageNumber": page, "PageSize": PAGE}, json=self.FILTER
                ) or []
                for s in rows:
                    pages, read = s.get("pages") or 0, s.get("pagesRead") or 0
                    folder = s.get("lowestFolderPath") or s.get("folderPath") or ""
                    out[folder_key(folder)] = Reading(
                        ref=f"{s['libraryId']}/{s['id']}",
                        fraction=min(read / pages, 1.0) if pages else 0.0,
                        finished=bool(pages) and read >= pages,
                    )
                if len(rows) < PAGE:
                    break
        return out

    async def scan(self, key):
        async with self.client(key) as c:
            for lib in await self._call(c, "GET", "/api/Library/libraries") or []:
                await self._call(c, "POST", "/api/Library/scan", params={"libraryId": lib["id"], "force": "false"})

    def link(self, item):
        library, _, series = (item.reader_ref or "").partition("/")
        return f"{self.public_url}/library/{library}/series/{series}" if series else self.public_url


class Audiobookshelf(Reader):
    app, name, kind = "audiobookshelf", "Audiobookshelf", ItemKind.audiobook.value

    def headers(self, key):
        return {"Authorization": f"Bearer {key}"}

    async def _libraries(self, c) -> list[str]:
        data = await self._call(c, "GET", "/api/libraries") or {}
        return [lib["id"] for lib in data.get("libraries") or [] if lib.get("mediaType") == "book"]

    async def readings(self, key):
        out: dict[str, Reading] = {}
        async with self.client(key) as c:
            mine = await self._call(c, "GET", "/api/me/progress") or {}
            progress = {p["libraryItemId"]: p for p in mine.get("mediaProgress") or [] if not p.get("episodeId")}
            for lib in await self._libraries(c):
                data = await self._call(c, "GET", f"/api/libraries/{lib}/items", params={"limit": 0, "minified": 1})
                for item in (data or {}).get("results") or []:
                    if item.get("isMissing"):
                        continue
                    p = progress.get(item["id"]) or {}
                    out[folder_key(item.get("relPath") or item.get("path") or "")] = Reading(
                        ref=item["id"],
                        fraction=min(max(float(p.get("progress") or 0), 0.0), 1.0),
                        finished=bool(p.get("isFinished")),
                    )
        return out

    async def scan(self, key):
        async with self.client(key) as c:
            for lib in await self._libraries(c):
                await self._call(c, "POST", f"/api/libraries/{lib}/scan")

    async def forget(self, key, path):
        # Found by its folder: we may not have seen it there yet, and it would
        # stay in the list as a missing book. Only from the list: without
        # ?hard=1 it touches no files, and it mounts them read-only anyway.
        async with self.client(key) as c:
            for lib in await self._libraries(c):
                data = await self._call(c, "GET", f"/api/libraries/{lib}/items", params={"limit": 0, "minified": 1})
                for item in (data or {}).get("results") or []:
                    if folder_key(item.get("relPath") or item.get("path") or "") == folder_key(path):
                        await self._call(c, "DELETE", f"/api/items/{item['id']}")

    def link(self, item):
        return f"{self.public_url}/item/{item.reader_ref}" if item.reader_ref else self.public_url


def available() -> dict[str, Reader]:
    """The reader apps this server is set up with."""
    out: dict[str, Reader] = {}
    if settings.kavita_url:
        out["kavita"] = Kavita(settings.kavita_url, settings.kavita_public_url)
    if settings.audiobookshelf_url:
        out["audiobookshelf"] = Audiobookshelf(settings.audiobookshelf_url, settings.audiobookshelf_public_url)
    return out


def for_kind(kind: str) -> Reader | None:
    return next((r for r in available().values() if r.kind == kind), None)
