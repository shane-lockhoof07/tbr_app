"""Photos sent straight from the app."""

import asyncio
import io
from datetime import timedelta

import pytest
from PIL import Image
from sqlalchemy import select

from app.models.book import Book, ImmichAsset, utcnow
from app.models.work import Job
from app.services import extract, images, immich_connections, ingest, metadata, refine, uploads


def photo(color=(200, 30, 30), size=(700, 1000), fmt="JPEG", **save):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt, **save)
    return buf.getvalue()


@pytest.fixture
def model(monkeypatch, session_factory):
    """A fake model and catalogue. No Immich: nothing here may need one."""

    class State:
        books = [("Circe", "Madeline Miller", 0.95), ("Smudged Title", None, 0.4)]
        error = None
        seen = []
        gate = None  # an asyncio.Event: reading waits for it

    State.seen = []

    async def extract_books(image, *, user_id, tier=None, job_id=None):
        State.seen.append(image)
        if State.gate:
            await State.gate.wait()
        if isinstance(State.error, Exception):
            raise State.error
        if State.error:
            raise extract.ExtractionUnavailable("nope", State.error)
        return extract.Extraction(
            kind="cover_art", text_content="", theme="", notes="",
            books=[extract.Candidate(title=t, author=a, confidence=c) for t, a, c in State.books],
            model="m", tier="strong" if tier else "fast",
        )

    async def resolve(title, author=None, *, theme=None, client=None):
        return {"title": title, "authors": [author] if author else []}, 0.95

    async def no_immich(session, owner_id):
        raise AssertionError("an upload must not touch Immich")

    monkeypatch.setattr(extract, "extract_books", extract_books)
    monkeypatch.setattr(metadata, "resolve", resolve)
    monkeypatch.setattr(immich_connections, "for_owner", no_immich)
    return State


async def rows(session_factory, model_class):
    async with session_factory() as s:
        return list((await s.execute(select(model_class))).scalars())


def files():
    from pathlib import Path

    from app.config import settings

    root = Path(settings.upload_dir)
    return list(root.iterdir()) if root.exists() else []


async def listed(client):
    r = await client.get("/api/uploads")
    assert r.status_code == 200, r.text
    return r.json()["photos"]


async def send(client, data):
    """Send a photo, wait until it has been read, and return how it went."""
    r = await client.post("/api/uploads", content=data)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "waiting"
    await asyncio.gather(*ingest._upload_tasks)
    return (await listed(client))[0]


async def until(condition):
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)


async def test_books_in_a_photo_are_added(client, model, session_factory, users):
    body = await send(client, photo())
    assert (body["status"], body["already_owned"], body["books_found"]) == ("done", 0, 2)
    assert [(b["title"], b["needs_review"]) for b in body["books"]] == [("Circe", False), ("Smudged Title", True)]

    books = await rows(session_factory, Book)
    assert {(b.source, b.owner_id) for b in books} == {("upload", users["alice"].id)}
    # The strong model gets its turn overnight, like any screenshot.
    assert [j.kind for j in await rows(session_factory, Job)] == [refine.JOB_KIND]


async def test_the_photo_is_shown_in_review_and_only_to_those_who_may_see_it(
    client, bob_client, viewer_client, model, session_factory, users
):
    from app.models.user import ShelfShare

    book = (await send(client, photo()))["books"][0]
    asset = (await client.get(f"/api/books/{book['id']}")).json()["immich_asset_id"]
    url = f"/api/immich/assets/{asset}/thumbnail"
    r = await client.get(url)
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert Image.open(io.BytesIO(r.content)).size == (700, 1000)
    assert (await bob_client.get(url)).status_code == 404
    assert (await viewer_client.get(url)).status_code == 404
    async with session_factory() as s:
        s.add(ShelfShare(owner_id=users["alice"].id, viewer_id=users["vic"].id))
        await s.commit()
    assert (await viewer_client.get(url)).status_code == 200

    files()[0].unlink()  # lost with a restore
    assert (await client.get(url)).status_code == 404


async def test_the_same_photo_twice_is_read_once(client, bob_client, model):
    first = await send(client, photo())
    again = (await client.post("/api/uploads", content=photo())).json()
    assert again["status"] == "duplicate"
    assert [b["id"] for b in again["books"]] == [b["id"] for b in first["books"]]
    assert len(model.seen) == 1
    # Someone else's copy of it is their own.
    assert (await send(bob_client, photo()))["status"] == "done"

    # After removing its books, sending it again puts them back.
    for b in first["books"]:
        await client.delete(f"/api/books/{b['id']}")
    assert len((await send(client, photo()))["books"]) == 2


async def test_books_already_owned_are_counted_not_added(client, model):
    await client.post("/api/books", json={"title": "Circe", "authors": ["Madeline Miller"]})
    body = await send(client, photo())
    assert body["already_owned"] == 1
    assert [b["title"] for b in body["books"]] == ["Smudged Title"]


async def test_a_photo_with_no_books(client, model):
    model.books = []
    body = await send(client, photo())
    assert (body["status"], body["books"], body["books_found"]) == ("done", [], 0)


@pytest.mark.parametrize("error,words", [
    ("spend_limit", "limit"), ("not_configured", "No AI model"), ("refused", "declined"), ("network", "Try again"),
])
async def test_a_failed_reading_says_why_and_can_be_sent_again(client, model, session_factory, error, words):
    model.error = error
    body = await send(client, photo())
    assert body["status"] == "failed" and words in body["error"]
    model.error = None
    body = await send(client, photo())
    assert (body["status"], body["error"]) == ("done", None)
    assert len(await rows(session_factory, ImmichAsset)) == 1


async def test_a_busy_local_model_reads_it_later(client, model, session_factory, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "ingest_enabled", True)
    model.error = "queue_busy"
    assert (await send(client, photo()))["status"] == "waiting"
    await ingest.read_waiting_uploads()  # still busy
    assert [a.status for a in await rows(session_factory, ImmichAsset)] == ["waiting"]
    model.error = None
    await ingest.read_waiting_uploads()
    assert [a.status for a in await rows(session_factory, ImmichAsset)] == ["done"]
    assert len(await rows(session_factory, Book)) == 2


async def test_busy_with_nothing_to_come_back_for_it_is_an_error(client, model):
    model.error = "queue_busy"  # and ingest_enabled is off in tests
    body = await send(client, photo())
    assert body["status"] == "failed" and "busy" in body["error"]


async def test_photos_are_listed_while_they_wait_and_read_one_at_a_time(
    client, bob_client, viewer_client, model
):
    model.gate = asyncio.Event()
    for color in ("red", "green", "blue"):
        r = await client.post("/api/uploads", content=photo(color))
        assert r.json()["status"] == "waiting"
    await until(lambda: model.seen)
    # Newest first, as anyone signed in as Alice sees it from any device.
    photos = await listed(client)
    assert [p["status"] for p in photos] == ["waiting", "waiting", "reading"]
    # Each can be told apart by its picture before it has any books.
    r = await client.get(f"/api/immich/assets/{photos[0]['asset_id']}/thumbnail")
    assert r.status_code == 200
    assert await listed(bob_client) == []
    assert (await viewer_client.get("/api/uploads")).status_code == 403

    # Sending one again while it is in line doesn't read it twice.
    assert (await client.post("/api/uploads", content=photo("red"))).json()["status"] == "waiting"
    assert len(model.seen) == 1
    model.gate.set()
    await asyncio.gather(*ingest._upload_tasks)
    assert [p["status"] for p in await listed(client)] == ["done"] * 3
    assert len(model.seen) == 3


async def test_the_same_photo_sent_twice_at_once_is_read_once(client, model):
    results = await asyncio.gather(*(client.post("/api/uploads", content=photo()) for _ in range(2)))
    assert [r.status_code for r in results] == [200, 200]
    await asyncio.gather(*ingest._upload_tasks)
    assert len(model.seen) == 1


async def test_read_photos_leave_the_list_after_a_while(client, model, session_factory):
    await send(client, photo())
    async with session_factory() as s:
        (await s.execute(select(ImmichAsset))).scalar_one().processed_at = utcnow() - timedelta(hours=2)
        await s.commit()
    assert await listed(client) == []


async def test_a_screenshot_being_read_from_immich_is_listed(client, session_factory, users):
    async with session_factory() as s:
        for n, status in enumerate(["processing", "done", "waiting"]):
            s.add(ImmichAsset(
                asset_id=f"11111111-2222-3333-4444-55555555555{n}", owner_id=users["alice"].id,
                album_id="album", status=status, processed_at=utcnow() if status == "done" else None,
            ))
        await s.commit()
    assert [(p["source"], p["status"]) for p in await listed(client)] == [("immich", "reading")]


async def test_an_unexpected_error_does_not_hold_up_the_rest(client, model):
    model.error = RuntimeError("secret detail")
    body = await send(client, photo("red"))
    assert body["status"] == "failed" and "secret" not in body["error"]
    model.error = None
    assert (await send(client, photo("blue")))["status"] == "done"


async def test_a_photo_cut_off_by_a_restart_is_read_without_the_poller(client, model, session_factory, users):
    asset = uploads.asset_id(users["alice"].id, photo())
    uploads.save(asset, photo())
    async with session_factory() as s:
        s.add(ImmichAsset(asset_id=asset, owner_id=users["alice"].id, album_id=uploads.ALBUM_ID, status="processing"))
        await s.commit()
    await ingest.resume_uploads()
    assert [p["status"] for p in await listed(client)] == ["done"]


@pytest.mark.parametrize("data", [b"", b"<html>not a photo</html>", b"%PDF-1.7 nope"])
async def test_other_files_are_refused(client, model, data):
    assert (await client.post("/api/uploads", content=data)).status_code == 415
    assert model.seen == [] and files() == []


async def test_too_large_is_refused(client, model, monkeypatch):
    monkeypatch.setattr(uploads, "MAX_BYTES", 1000)
    assert (await client.post("/api/uploads", content=photo())).status_code == 413


async def test_overnight_pass_reads_the_stored_photo(client, model, session_factory, users):
    await send(client, photo())
    asset = (await rows(session_factory, ImmichAsset))[0].asset_id
    model.books = [("Circe", "Madeline Miller", 0.95), ("Piranesi", "Susanna Clarke", 0.9)]
    stats = await refine.refine_asset(asset, users["alice"].id)
    assert (stats["agreed"], stats["added"], stats["flagged_missing"]) == (1, 1, 1)
    assert model.seen[0] == model.seen[1]
    assert {b.source for b in await rows(session_factory, Book)} == {"upload"}


async def test_stored_photos_carry_no_metadata(client, model):
    exif = Image.Exif()
    exif[0x010F] = "SecretPhone"
    exif.get_ifd(0x8825)[1] = "N"  # GPS
    data = photo(exif=exif)
    assert b"SecretPhone" in data
    await send(client, data)
    stored = files()[0].read_bytes()
    assert b"SecretPhone" not in stored and not Image.open(io.BytesIO(stored)).getexif()


@pytest.mark.parametrize("size", [(400, 200), (4000, 2000)])
def test_sideways_photos_are_turned_upright(size):
    exif = Image.Exif()
    exif[images.ORIENTATION] = 6
    out, _ = images.prepare(photo(size=size, exif=exif))
    w, h = Image.open(io.BytesIO(out)).size
    assert h == 2 * w


def test_heic_is_read():
    out, media = images.prepare(photo(fmt="HEIF"))
    assert media == "image/jpeg" and Image.open(io.BytesIO(out)).size == (700, 1000)


def test_a_photo_id_cannot_leave_the_upload_directory():
    with pytest.raises(ValueError):
        uploads.load("../tbr.db")
