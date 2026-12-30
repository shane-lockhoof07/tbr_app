"""The private link an old e-reader downloads books from."""

import logging
import re

import pytest
from sqlalchemy import select

from app import logscrub
from app.models.library import EreaderLink, LibraryItem
from app.models.types import utcnow
from app.models.user import User
from app.services.library import ereader, files


@pytest.fixture
async def stocked(monkeypatch, tmp_path, session_factory):
    from app.config import settings

    monkeypatch.setattr(settings, "library_dir", str(tmp_path / "library"))
    monkeypatch.setattr(settings, "ereader_url", "http://192.0.2.7:8090/tbr/")
    files.prepare()
    async with session_factory() as s:
        for n, (kind, title, status) in enumerate([
            ("ebook", "Émile & <b>Friends</b>", "ready"), ("audiobook", "A Recording", "ready"),
            ("ebook", "Half There", "downloading"), ("ebook", "罪と罰", "ready"),
        ], 1):
            path = f"{kind}s/Someone/Book {n} [x{n}]"
            folder = files.root() / path
            folder.mkdir(parents=True)
            (folder / f"b{n}.epub").write_bytes(b"epub %d" % n)
            s.add(LibraryItem(
                id=n, kind=kind, source_id=f"x{n}", title=title, authors=["Some One"], status=status,
                path=path, size_bytes=450_000, ready_at=utcnow(),
            ))
        await s.commit()


async def make(client):
    r = await client.post("/api/me/ereader-link")
    assert r.status_code == 200, r.text
    return r.json()


async def test_link_opens_the_ebooks_and_nothing_else(client, anon, stocked):
    assert (await client.get("/api/me/ereader-link")).json()["on"] is False
    made = await make(client)
    assert made["base"] == "http://192.0.2.7:8090/tbr"
    assert re.fullmatch(r"/r/([a-km-np-z2-9]{4}-){4}[a-km-np-z2-9]{4}/", made["path"])

    url = "/api" + made["path"]
    r = await anon.get(url)
    assert r.status_code == 200 and "A Recording" not in r.text and "Half There" not in r.text
    assert "&lt;b&gt;Friends" in r.text and "<b>Friends" not in r.text and "<script" not in r.text
    assert r.headers["referrer-policy"] == "no-referrer" and "default-src 'none'" in r.headers["content-security-policy"]

    links = re.findall(r'href="([^"]+)"', r.text)
    assert links == ["4/book-4.epub", "1/Emile-b-Friends-b.epub"]  # newest first
    r = await anon.get(url + links[1])
    assert r.status_code == 200 and r.content == b"epub 1"
    assert r.headers["content-type"] == "application/epub+zip"
    assert r.headers["content-disposition"] == 'attachment; filename="Emile-b-Friends-b.epub"'

    for item in (2, 3, 99):  # an audiobook, half a book, no book
        assert (await anon.get(f"{url}{item}/x.epub")).status_code == 404
    assert (await anon.get("/api/library/items")).status_code == 401


async def test_typed_by_hand(client, anon, stocked):
    secret = (await make(client))["path"].split("/")[2]
    typed = secret.replace("-", "").upper()
    r = await anon.get(f"/api/r/{typed}")  # no dashes, capitals, no last slash
    assert r.status_code == 200
    link = re.search(r'href="([^"]+)"', r.text)[1]
    assert (await anon.get(f"/api/r/{link}")).status_code == 200
    for wrong in (secret[:-1], secret + "a", "x" * 20, "abc", "%2e%2e"):
        r = await anon.get(f"/api/r/{wrong}/")
        assert r.status_code == 404 and "doesn't work" in r.text


async def test_a_new_link_closes_the_old_one_and_off_is_off(client, bob_client, anon, stocked, session_factory):
    first, bobs = await make(client), await make(bob_client)
    second = await make(client)
    assert (await anon.get("/api" + first["path"])).status_code == 404
    assert (await anon.get("/api" + second["path"])).status_code == 200
    state = (await client.get("/api/me/ereader-link")).json()
    assert state["on"] and state["last_used_at"] and "path" not in state
    async with session_factory() as s:
        stored = (await s.execute(select(EreaderLink.secret_hash))).scalars().all()
    assert not any(second["path"].split("/")[2].replace("-", "") in h for h in stored)

    assert (await client.delete("/api/me/ereader-link")).status_code == 204
    assert (await anon.get("/api" + second["path"])).status_code == 404
    assert (await anon.get("/api" + bobs["path"])).status_code == 200  # somebody else's


@pytest.mark.parametrize("change", [{"is_active": False}, {"role": "viewer"}])
async def test_link_ends_with_the_account(client, anon, stocked, users, session_factory, change):
    url = "/api" + (await make(client))["path"]
    async with session_factory() as s:
        user = await s.get(User, users["alice"].id)
        for k, v in change.items():
            setattr(user, k, v)
        await s.commit()
    assert (await anon.get(url)).status_code == 404
    assert (await anon.get(url + "1/x.epub")).status_code == 404


async def test_missing_files_and_library_off(client, anon, stocked, monkeypatch):
    from app.config import settings

    url = "/api" + (await make(client))["path"]
    next((files.root() / "ebooks/Someone/Book 1 [x1]").glob("*.epub")).unlink()
    r = await anon.get(url + "1/x.epub")
    assert r.status_code == 404 and "missing" in r.text
    monkeypatch.setattr(settings, "library_dir", "")
    assert (await anon.get(url)).status_code == 404
    assert (await client.post("/api/me/ereader-link")).status_code == 404


def test_the_secret_stays_out_of_the_access_log():
    from uvicorn.logging import AccessFormatter

    secret = ereader.new_secret()
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
        ("192.0.2.1:5", "GET", f"/api/r/{secret}/4/Book.epub", "1.1", 200), None,
    )
    assert logscrub.SecretScrubber().filter(record)
    line = AccessFormatter("%(client_addr)s %(request_line)s %(status_code)s", use_colors=False).format(record)
    assert secret not in line and "/r/[redacted]/4/Book.epub" in line and "200" in line
