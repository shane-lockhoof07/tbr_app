"""Immich client — read-only.

The app watches one or more Immich albums and reads the images shared into
them. It never deletes, modifies, or un-albums anything: Immich is a photo
library, not a work queue, and `immich_assets` already guarantees an asset is
processed only once. Every method here is a GET.

Watching several albums is what lets two ingestion routes coexist — one album
fed by the iOS share sheet, another fed from a phone album — with no code
difference between them.

Endpoints are reached through the REST API rather than the filesystem. Immich
stores originals as content-addressed blobs under opaque root-owned paths, with
album membership living in its own Postgres — the API is the stable contract,
the layout is not.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config import settings

TIMEOUT = httpx.Timeout(30.0, connect=10.0)
# Originals can be several megabytes; the default connect timeout is fine but
# the read needs room.
DOWNLOAD_TIMEOUT = httpx.Timeout(120.0, connect=10.0)


class ImmichUnavailable(RuntimeError):
    """Immich could not be reached, or rejected the request."""


class ImmichNotConfigured(ImmichUnavailable):
    """No base URL or API key is set, so ingestion is switched off."""


@dataclass
class Asset:
    """One image in the watched album."""

    id: str
    original_file_name: str
    file_created_at: str | None = None
    type: str = "IMAGE"

    @property
    def is_image(self) -> bool:
        # Videos can be shared into an album too; only stills are extractable.
        return self.type.upper() == "IMAGE"


@dataclass(frozen=True)
class Connection:
    """One Immich server, the key to read it with, and the albums to watch.

    Each user has their own (stored encrypted, see app/models/ai.py); the
    IMMICH_* environment variables describe a legacy one for the first admin.
    """

    base_url: str
    api_key: str = field(repr=False)
    album_names: tuple[str, ...] = ("TBR Inbox",)


def env_connection() -> Connection | None:
    """The legacy configuration from IMMICH_* env vars, if set."""
    if not (settings.immich_base_url and settings.immich_api_key):
        return None
    return Connection(
        base_url=settings.immich_base_url.rstrip("/"),
        api_key=settings.immich_api_key,
        album_names=tuple(settings.immich_album_names),
    )


# The public demo's stand-in Immich: images drawn by app/demo.py.
DEMO_URL = "demo://immich"


def _demo_image(asset_id: str) -> bytes:
    from app import demo

    data = demo.image_for(asset_id)
    if data is None:
        raise ImmichUnavailable(f"not found: {asset_id}")
    return data


def _headers(conn: Connection) -> dict[str, str]:
    return {"x-api-key": conn.api_key, "Accept": "application/json"}


def _url(conn: Connection, path: str) -> str:
    return f"{conn.base_url.rstrip('/')}{path}"


async def _get(
    conn: Connection,
    path: str,
    *,
    client: httpx.AsyncClient,
    expect_json: bool = True,
    timeout: httpx.Timeout | None = None,
) -> Any:
    try:
        response = await client.get(_url(conn, path), headers=_headers(conn), timeout=timeout)
    except httpx.HTTPError as exc:
        raise ImmichUnavailable(f"cannot reach Immich: {exc}") from exc

    if response.status_code == 401:
        raise ImmichUnavailable("Immich rejected the API key (401)")
    if response.status_code == 404:
        raise ImmichUnavailable(f"not found: {path}")
    if response.status_code >= 400:
        raise ImmichUnavailable(f"HTTP {response.status_code} from {path}")

    if not expect_json:
        return response.content
    try:
        return response.json()
    except ValueError as exc:
        raise ImmichUnavailable(f"malformed JSON from {path}") from exc


async def ping(conn: Connection, *, client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """Check connectivity and credentials. Raises if either is wrong."""

    owns = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT)
    try:
        # /server/about needs auth, so it verifies the key as well as reachability.
        return await _get(conn, "/api/server/about", client=client)
    finally:
        if owns:
            await client.aclose()


async def find_albums(
    conn: Connection, *, client: httpx.AsyncClient | None = None
) -> list[dict[str, Any]]:
    """Look up the watched albums by name.

    Several can be watched at once, which is what lets two ingestion routes
    coexist: one album fed by the iOS share sheet, another fed by a phone-album
    sync, with no code difference between them.

    Resolved by name rather than id because a name is what a person can
    configure. Ids are stable and names are not, so the caller caches the
    resolved ids for the life of the process. A configured album
    that does not exist yet is simply absent from the result — it may be
    created later, and the poller re-resolves.
    """
    wanted = {n.strip().lower() for n in conn.album_names if n.strip()}
    if not wanted:
        raise ImmichUnavailable("no album name configured")

    owns = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT)
    try:
        albums = await _get(conn, "/api/albums", client=client)
    finally:
        if owns:
            await client.aclose()

    return [
        album
        for album in albums or []
        if (album.get("albumName") or "").strip().lower() in wanted
    ]


async def list_album_assets(
    conn: Connection, album_id: str, *, client: httpx.AsyncClient | None = None, page_size: int = 200
) -> list[Asset]:
    """Every asset currently in the album.

    Immich v3 dropped the inline `assets` array from GET /api/albums/{id} — it
    now returns metadata and an assetCount only. Reading assets from there
    silently yields nothing, however many the album holds, so membership is
    queried through search instead. Paged, because an album fed by a phone
    backup can get large.
    """
    owns = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT)
    assets: list[Asset] = []
    try:
        page = 1
        while True:
            response = await client.post(
                _url(conn, "/api/search/metadata"),
                headers={**_headers(conn), "Content-Type": "application/json"},
                json={"albumIds": [album_id], "size": page_size, "page": page},
            )
            if response.status_code >= 400:
                raise ImmichUnavailable(
                    f"HTTP {response.status_code} listing album {album_id}"
                )
            block = (response.json().get("assets") or {})
            items = block.get("items") or []
            for item in items:
                asset_id = item.get("id")
                if not asset_id:
                    continue
                assets.append(
                    Asset(
                        id=asset_id,
                        original_file_name=item.get("originalFileName") or "",
                        file_created_at=item.get("fileCreatedAt"),
                        type=item.get("type") or "IMAGE",
                    )
                )
            if not block.get("nextPage"):
                break
            page += 1
    except httpx.HTTPError as exc:
        raise ImmichUnavailable(f"cannot reach Immich: {exc}") from exc
    finally:
        if owns:
            await client.aclose()
    return assets


async def download_asset(
    conn: Connection, asset_id: str, *, client: httpx.AsyncClient | None = None
) -> bytes:
    """The original image bytes.

    Held in memory and passed straight to extraction — never written to the
    app's own storage. Immich already stores the file; duplicating it would
    waste disk and create a second thing to back up.
    """
    if conn.base_url == DEMO_URL:
        return _demo_image(asset_id)
    owns = client is None
    client = client or httpx.AsyncClient(timeout=DOWNLOAD_TIMEOUT)
    try:
        data = await _get(
            conn,
            f"/api/assets/{asset_id}/original",
            client=client,
            expect_json=False,
            timeout=DOWNLOAD_TIMEOUT,
        )
    finally:
        if owns:
            await client.aclose()

    if not data:
        raise ImmichUnavailable(f"empty download for asset {asset_id}")
    return data


async def thumbnail(
    conn: Connection, asset_id: str, *, size: str = "preview", client: httpx.AsyncClient | None = None
) -> bytes:
    """A smaller rendition, for showing the source image in the review flow.

    Proxied through this app rather than fetched by the browser, because the
    Immich API key must not reach the client.
    """
    if conn.base_url == DEMO_URL:
        return _demo_image(asset_id)
    owns = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT)
    try:
        return await _get(
            conn,
            f"/api/assets/{asset_id}/thumbnail?size={size}",
            client=client,
            expect_json=False,
        )
    finally:
        if owns:
            await client.aclose()


__all__ = [
    "Asset",
    "Connection",
    "ImmichNotConfigured",
    "ImmichUnavailable",
    "download_asset",
    "env_connection",
    "find_albums",
    "list_album_assets",
    "ping",
    "thumbnail",
]
