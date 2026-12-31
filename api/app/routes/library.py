"""The digital library: find, sample, download and remove e-books and
audiobooks, and connect the apps they are read in."""

from __future__ import annotations

import asyncio
import re
import uuid
from datetime import datetime, timezone
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from app import audit, crypto
from app.auth import access
from app.auth.deps import current_user, require_owner_role
from app.config import settings
from app.db import get_session
from app.models.book import Book
from app.models.library import BookLibrary, ItemKind, ItemStatus, LibraryItem, ReaderConnection, ReaderProgress
from app.models.user import User
from app.services import library
from app.services.library import LibraryError, catalog, fetch, files, librivox, own, readers, shelf, worker

router = APIRouter(prefix="/api", tags=["library"])

Kind = Literal["ebook", "audiobook"]
SourceId = Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,100}$")
AppName = Path(pattern=r"^[a-z]{1,32}$")


def _on() -> None:
    if not library.enabled():
        raise HTTPException(404, detail="The digital library is not set up on this server")


def _http(exc: LibraryError, status: int = 502) -> HTTPException:
    return HTTPException(status, detail=str(exc))


async def own_book(
    book_id: uuid.UUID, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> Book:
    """Sampling and downloading are for your own shelf, not one shared with you."""
    book = await access.writable_book(session, user, book_id)
    _on()
    return book


# ---------------------------------------------------------------- overview --
@router.get("/library")
async def get_overview(user: User = Depends(require_owner_role), session: AsyncSession = Depends(get_session)):
    if not library.enabled():
        return {"enabled": False, "books": {}, "ask_keep": []}
    return {
        "enabled": True,
        "kbps": 64 if settings.library_audio_kbps <= 64 else 128,
        "catalog_ready": await catalog.current_batch(session) is not None,
        **await shelf.overview(session, user),
    }


@router.get("/library/items")
async def list_items(user: User = Depends(require_owner_role), session: AsyncSession = Depends(get_session)):
    """Everything downloaded, whoever added it: the library is the household's."""
    _on()
    progress = await shelf.progress_of(session, user.id)
    items = await shelf.all_items(session)
    return {
        "items": [shelf.item_out(i, progress.get(i.id)) for i in items],
        "used_bytes": sum(i.size_bytes for i in items if i.status == ItemStatus.ready.value),
        "free_bytes": files.free_bytes(),
    }


@router.delete("/library/items/{item_id}", status_code=204)
async def remove_item(
    item_id: int,
    request: Request,
    anyway: bool = Query(default=False, description="Even if somebody else is partway through it."),
    user: User = Depends(require_owner_role),
    session: AsyncSession = Depends(get_session),
):
    """Delete the files. The book stays on everyone's shelf."""
    _on()
    item = await session.get(LibraryItem, item_id)
    if item is None:
        raise HTTPException(404, detail="Not in the library")
    others = await shelf.others_reading(session, item, user)
    if others and not anyway:
        raise HTTPException(
            409, detail={"message": f"{' and '.join(others)} is partway through this", "readers": others}
        )
    kind, path = item.kind, item.path
    # One that is downloading is cleared away by the worker, once it has stopped.
    waiting = item.status not in (ItemStatus.downloading.value, ItemStatus.ready.value)
    work = own.folder(item)
    if path:
        try:
            files.need_folder()
        except LibraryError as exc:
            raise _http(exc, 503) from exc
    if item.status == ItemStatus.downloading.value:
        worker.cancel(item.id)
    audit.record(
        session, "library.removed", request=request, actor_id=user.id, target_type="library_item",
        target_id=str(item.id), detail={"kind": kind, "source_id": item.source_id, "title": item.title},
    )
    await session.delete(item)
    await session.commit()
    if waiting:
        await asyncio.to_thread(own.discard, work)
    if path:
        try:
            await asyncio.to_thread(files.remove, path)
        except OSError as exc:
            raise HTTPException(500, detail="It is off the list, but its files could not be deleted") from exc
        await worker.scan(kind, forget=path)


# ---------------------------------------------------------------- one book --
@router.get("/library/books/{book_id}")
async def get_book_library(
    book: Book = Depends(own_book), session: AsyncSession = Depends(get_session)
):
    """What there is for this book. The first look may take a few seconds,
    while LibriVox answers."""
    row = await shelf.match_ebooks(session, book, await catalog.current_batch(session))
    fresh = row.audio_checked_at is not None
    await session.commit()
    note = None
    if not fresh:
        try:
            await shelf.look_up_audio(book.id)
        except LibraryError as exc:
            note = str(exc)
        session.expire_all()
        await session.refresh(book)
    return {**await shelf.detail(session, book), "note": note}


class Answer(BaseModel):
    kind: Kind
    source_id: str = Field(max_length=128)
    same: bool


@router.post("/library/books/{book_id}/match")
async def answer_match(
    body: Answer, book: Book = Depends(own_book), session: AsyncSession = Depends(get_session)
):
    """Say whether an uncertain find is this book."""
    row = await session.get(BookLibrary, book.id)
    try:
        shelf.pick(row, body.kind, body.source_id)
    except LibraryError as exc:
        raise _http(exc, 404) from exc
    row.answers = {**(row.answers or {}), f"{body.kind}:{body.source_id}": body.same}
    await session.commit()
    return await shelf.detail(session, book)


class Add(BaseModel):
    kind: Kind
    source_id: str = Field(max_length=128)


@router.post("/library/books/{book_id}/items", status_code=202)
async def add_item(
    body: Add, book: Book = Depends(own_book), user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    try:
        await shelf.add(session, book, body.kind, body.source_id, user)
    except LibraryError as exc:
        raise _http(exc, 404) from exc
    await session.commit()
    worker.wake()
    return await shelf.detail(session, book)


@router.post("/library/books/{book_id}/keep", status_code=204)
async def keep(book: Book = Depends(own_book), session: AsyncSession = Depends(get_session)):
    """Finished, and the download stays: stop asking."""
    row = await session.get(BookLibrary, book.id)
    if row is not None:
        row.ask_keep = False
    await session.commit()


class OwnFile(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    size: int = Field(gt=0)


class OwnFiles(BaseModel):
    kind: Kind
    files: list[OwnFile] = Field(min_length=1, max_length=own.MAX_FILES)


async def _upload_state(item: LibraryItem) -> dict:
    work = own.folder(item)
    listed = await asyncio.to_thread(own.announced, work)
    return {
        "item_id": item.id, "chunk": own.CHUNK,
        "received": await asyncio.to_thread(own.received, work, len(listed)),
    }


@router.post("/library/books/{book_id}/upload", status_code=201)
async def start_upload(
    body: OwnFiles, book: Book = Depends(own_book), user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """Announce files you own for this book. Send them with the call below.

    Announcing the same files again continues an upload that was cut off."""
    listed = [f.model_dump() for f in body.files]
    try:
        own.check_names(body.kind, listed)
    except LibraryError as exc:
        raise _http(exc, 422) from exc
    row = await shelf.match_ebooks(session, book, await catalog.current_batch(session))
    for item in shelf.items_of(book, row, await shelf.all_items(session)):
        if item.kind != body.kind:
            continue
        if item.status == ItemStatus.uploading.value and item.added_by == user.id:
            try:
                if await asyncio.to_thread(own.announced, own.folder(item)) == listed:
                    await session.commit()
                    return await _upload_state(item)
            except LibraryError:
                pass  # its files are gone: start over
            await session.delete(item)
            await asyncio.to_thread(own.discard, own.folder(item))
        elif item.status == ItemStatus.failed.value:
            await session.delete(item)
        else:
            raise HTTPException(409, detail="There is one in the library already. Remove that first")
    item = LibraryItem(
        kind=body.kind, source_id=own.new_id(), title=book.title, authors=list(book.authors or []),
        status=ItemStatus.uploading.value, added_by=user.id, size_bytes=sum(f["size"] for f in listed), done_bytes=0,
    )
    session.add(item)
    row.answers = {**(row.answers or {}), f"{body.kind}:{item.source_id}": True}
    await session.flush()
    try:
        await asyncio.to_thread(own.begin, own.folder(item), listed)
    except LibraryError as exc:
        raise _http(exc, 507) from exc
    except OSError as exc:
        raise HTTPException(503, detail="The library folder can't be written to right now") from exc
    await session.commit()
    return await _upload_state(item)


# One piece at a time is written, so two copies of the same one can't both be.
_writing = asyncio.Lock()


@router.put("/library/uploads/{item_id}/{number}")
async def send_piece(
    item_id: int, request: Request, number: int = Path(ge=0, lt=own.MAX_FILES), offset: int = Query(ge=0),
    user: User = Depends(require_owner_role), session: AsyncSession = Depends(get_session),
):
    """The next piece of one of the files, as the request body. Answers with
    how much of each file is here; after the last piece the book is checked and
    put in the library. 409 if it isn't the next piece."""
    _on()

    async def mine() -> LibraryItem:
        item = await session.get(LibraryItem, item_id, populate_existing=True)
        if item is None or item.added_by != user.id or not own.is_own(item.source_id):
            raise HTTPException(404, detail="That upload was stopped")
        return item

    # Everything is here, but the answer to the last piece got lost.
    over = {"item_id": item_id, "chunk": own.CHUNK, "received": [], "done": True}
    if (await mine()).status != ItemStatus.uploading.value:
        return over
    await session.commit()  # release the database while the piece arrives
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > own.CHUNK:
            raise HTTPException(413, detail="That piece is too large")
    async with _writing:
        item = await mine()  # it may have been removed meanwhile
        if item.status != ItemStatus.uploading.value:
            return over
        try:
            have = await asyncio.to_thread(own.write, own.folder(item), number, offset, bytes(data))
            state = await _upload_state(item)
            done = await asyncio.to_thread(own.complete, own.folder(item))
        except LibraryError as exc:
            raise _http(exc, 507) from exc
        if have is None and not done:
            raise HTTPException(409, detail={"message": "Not the next piece", **state})
        item.done_bytes = sum(state["received"])
        if done:
            item.status, item.done_bytes = ItemStatus.queued.value, 0
        await session.commit()
    if done:
        worker.wake()
    return {**state, "done": done}


async def _picked(session: AsyncSession, book: Book, kind: str, source_id: str) -> None:
    try:
        shelf.pick(await session.get(BookLibrary, book.id), kind, source_id)
    except LibraryError as exc:
        raise _http(exc, 404) from exc
    await session.commit()  # release the database before the network


_samples = asyncio.Lock()


@router.get("/library/books/{book_id}/sample/ebook/{source_id}")
async def sample_ebook(
    source_id: str = SourceId, book: Book = Depends(own_book), session: AsyncSession = Depends(get_session)
):
    """The opening pages, as plain text."""
    await _picked(session, book, ItemKind.ebook.value, source_id)
    number = int(source_id)
    path = files.staging() / f"sample-{number}.epub"
    try:
        async with _samples:  # one at a time: it is their mirror
            if not path.is_file():
                partial = path.with_suffix(".part")
                await fetch.ebook(number, partial, sample=True)
                partial.replace(path)
        return {"blocks": await asyncio.to_thread(files.sample_epub, path)}
    except LibraryError as exc:
        raise _http(exc) from exc


# The first track of a recording, so that the several requests a player makes
# don't each ask the Archive for its list of files.
_first_track: dict[str, str] = {}
_RANGE = re.compile(r"^bytes=\d*-\d*$")


@router.get("/library/books/{book_id}/sample/audiobook/{source_id}")
async def sample_audiobook(
    request: Request, source_id: str = SourceId, book: Book = Depends(own_book),
    session: AsyncSession = Depends(get_session),
):
    """The first chapter, passed through: the browser may only talk to us."""
    await _picked(session, book, ItemKind.audiobook.value, source_id)
    wanted = request.headers.get("range") or ""
    headers = {"Range": wanted} if _RANGE.match(wanted) else {}
    client = httpx.AsyncClient(timeout=fetch.TIMEOUT, headers=librivox.HEADERS, follow_redirects=False)
    try:
        if source_id not in _first_track:
            tracks = (await librivox.details(source_id, 64))["tracks"]
            if len(_first_track) > 200:
                _first_track.clear()
            _first_track[source_id] = tracks[0]["name"]
        r = await fetch.open_file(client, source_id, _first_track[source_id], headers)
    except (LibraryError, httpx.HTTPError) as exc:
        await client.aclose()
        raise HTTPException(502, detail="The Internet Archive is not answering") from exc

    async def done():
        await r.aclose()
        await client.aclose()

    if r.status_code not in (200, 206):
        await done()
        raise HTTPException(416 if r.status_code == 416 else 502, detail="That sample can't be played right now")
    passed = {k: r.headers[k] for k in ("content-length", "content-range") if k in r.headers}
    return StreamingResponse(
        r.aiter_raw(), status_code=r.status_code, media_type="audio/mpeg", background=BackgroundTask(done),
        headers={**passed, "Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600"},
    )


@router.get("/library/books/{book_id}/items/{item_id}/file")
async def get_file(
    item_id: int, book: Book = Depends(own_book), session: AsyncSession = Depends(get_session)
):
    """The EPUB itself, to copy onto an e-reader."""
    row = await session.get(BookLibrary, book.id)
    item = await session.get(LibraryItem, item_id)
    if (
        row is None or item is None or item.kind != ItemKind.ebook.value
        or item.status != ItemStatus.ready.value or item not in shelf.items_of(book, row, [item])
    ):
        raise HTTPException(404, detail="Not in the library")
    try:
        path = files.epub_file(item.path)
    except LibraryError as exc:
        raise _http(exc, 404) from exc
    return FileResponse(path, media_type="application/epub+zip", filename=path.name)


# ----------------------------------------------------------------- readers --
class ReaderKey(BaseModel):
    api_key: str = Field(min_length=8, max_length=2048)


def _reader(app: str) -> readers.Reader:
    _on()
    reader = readers.available().get(app)
    if reader is None:
        raise HTTPException(404, detail="That app is not set up on this server")
    return reader


@router.get("/me/readers")
async def my_readers(user: User = Depends(require_owner_role), session: AsyncSession = Depends(get_session)):
    if not library.enabled():
        return []
    out = []
    for reader in readers.available().values():
        row = await session.get(ReaderConnection, (user.id, reader.app))
        out.append({
            "app": reader.app, "name": reader.name, "kind": reader.kind, "url": reader.public_url,
            "connected": row is not None, "key_last4": row.key_last4 if row else None,
            "checked_at": row.checked_at if row else None, "error": row.error if row else None,
        })
    return out


@router.put("/me/readers/{app}")
async def save_reader(
    body: ReaderKey, request: Request, app: str = AppName,
    user: User = Depends(require_owner_role), session: AsyncSession = Depends(get_session),
):
    """Save your key, once it has been seen to work."""
    reader = _reader(app)
    key = body.api_key.strip()
    if not key.isascii() or not key.isprintable() or " " in key:
        raise HTTPException(422, detail="That doesn't look like a key")
    await session.commit()
    try:
        await reader.readings(key)
    except LibraryError as exc:
        raise _http(exc, 422) from exc
    row = await session.get(ReaderConnection, (user.id, app))
    if row is None:
        row = ReaderConnection(user_id=user.id, app=app, api_key_ciphertext="")
        session.add(row)
    try:
        row.api_key_ciphertext = crypto.encrypt(key, context=row.key_context())
    except crypto.CryptoUnavailable as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    row.key_last4, row.error = crypto.last4(key), None
    row.checked_at = datetime.now(timezone.utc)
    audit.record(
        session, "reader.connected", request=request, actor_id=user.id, target_type="user",
        target_id=user.id, detail={"app": app},
    )
    await session.commit()
    await worker.sync_reader(reader, user.id, key)
    session.expire_all()
    await session.refresh(user)
    return await my_readers(user, session)


@router.delete("/me/readers/{app}", status_code=204)
async def remove_reader(
    request: Request, app: str = AppName,
    user: User = Depends(require_owner_role), session: AsyncSession = Depends(get_session),
):
    reader = _reader(app)
    row = await session.get(ReaderConnection, (user.id, app))
    if row is not None:
        await session.delete(row)
        # Also what it told us, or a new account would look like no change.
        await session.execute(
            delete(ReaderProgress).where(
                ReaderProgress.user_id == user.id,
                ReaderProgress.item_id.in_(select(LibraryItem.id).where(LibraryItem.kind == reader.kind)),
            )
        )
        audit.record(
            session, "reader.disconnected", request=request, actor_id=user.id, target_type="user",
            target_id=user.id, detail={"app": app},
        )
    await session.commit()
    return Response(status_code=204)
