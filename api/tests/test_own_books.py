"""Books somebody already owns: sending the files, and what is made of them."""

import io
import json
import zipfile
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.models.book import Book, utcnow
from app.models.library import BookLibrary, LibraryItem
from app.services.library import LibraryError, files, matching, own, worker
from tests.test_library import epub, lib, shelfed, web  # noqa: F401 (fixtures)

MP3 = b"ID3\x04\x00" + b"\0" * 300
M4B = b"\0\0\0\x20ftypM4B \0\0\0\0M4B isom" + b"\0" * 300
AAX = b"\0\0\0\x24ftypaax \0\0\0\1aax M4B " + b"\0" * 300


def zipped(entries: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return out.getvalue()


async def start(client, book_id, kind, sent: dict[str, bytes]):
    return await client.post(
        f"/api/library/books/{book_id}/upload",
        json={"kind": kind, "files": [{"name": n, "size": len(d)} for n, d in sent.items()]},
    )


def piece(client, item_id, number, offset, data):
    return client.put(f"/api/library/uploads/{item_id}/{number}", params={"offset": offset}, content=data)


async def send(client, book_id, kind, sent: dict[str, bytes]) -> dict:
    """Send it all, have it checked, and give back the item."""
    r = await start(client, book_id, kind, sent)
    assert r.status_code == 201, r.text
    item_id = r.json()["item_id"]
    for n, data in enumerate(sent.values()):
        r = await piece(client, item_id, n, 0, data)
        assert r.status_code == 200, r.text
    assert r.json()["done"]
    assert await worker.download_one()
    items = (await client.get("/api/library/items")).json()["items"]
    return next(i for i in items if i["id"] == item_id)


def in_library(tmp_path) -> list[str]:
    root = tmp_path / "library"
    return sorted(str(p.relative_to(root)).replace("\\", "/") for p in root.rglob("*") if p.is_file())


async def test_own_ebook(client, shelfed, tmp_path):
    item = await send(client, shelfed, "ebook", {"bought.epub": epub(["<h1>One</h1><p><a href='https://shop.example/'>x</a></p>"])})
    assert (item["status"], item["own"], item["warning"]) == ("ready", True, None)
    [path] = in_library(tmp_path)  # and nothing left in .staging
    assert path == f"ebooks/Jane Austen/Pride & Prejudice [{item['source_id']}]/Pride & Prejudice.epub"
    book = (await client.get(f"/api/library/books/{shelfed}")).json()
    assert [i["id"] for i in book["items"]] == [item["id"]]
    assert (await client.get("/api/library")).json()["books"][shelfed]["ebook"] == "have"
    r = await client.get(f"/api/library/books/{shelfed}/items/{item['id']}/file")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert (await client.delete(f"/api/library/items/{item['id']}")).status_code == 204
    assert in_library(tmp_path) == []


async def test_own_audiobook_from_a_zip(client, shelfed, tmp_path):
    item = await send(client, shelfed, "audiobook", {"book.zip": zipped({
        "Book/CD10/01.mp3": MP3, "Book/CD2/02.mp3": MP3 + b"b", "Book/CD2/01 Start.mp3": MP3,
        "Book/art.png": b"png", "Book/Cover.jpg": b"jpg", "Book/read me.txt": b"x",
        "__MACOSX/Book/CD2/._02.mp3": b"junk", "../../evil.mp3": MP3,
    })})
    assert item["status"] == "ready", item["error"]
    names = [p.rsplit("/", 1)[1] for p in in_library(tmp_path)]
    assert names == ["001 evil.mp3", "002 01 Start.mp3", "003 02.mp3", "004 01.mp3", "cover.jpg"]
    assert all(p.startswith("audiobooks/Jane Austen/") for p in in_library(tmp_path))


async def test_a_single_m4b_keeps_its_name(client, shelfed, tmp_path):
    item = await send(client, shelfed, "audiobook", {"Tress.m4b": M4B})
    assert item["status"] == "ready"
    assert in_library(tmp_path)[0].endswith("/Tress.m4b")


@pytest.mark.parametrize("kind,sent,says", [
    ("audiobook", {"a.m4b": AAX}, "copy-protected by Audible"),
    ("audiobook", {"a.mp3": b"<html>"}, "a.mp3 is not a readable audio file"),
    ("audiobook", {"a.zip": b"not a zip"}, "damaged, or not what its name says"),
    ("audiobook", {"a.zip": zipped({"x.epub": b"1"})}, "no MP3"),
    ("ebook", {"a.zip": zipped({"x.mp3": MP3})}, "no EPUB"),
    ("ebook", {"a.zip": zipped({"1.epub": b"1", "2.epub": b"2"})}, "several EPUBs"),
    ("ebook", {"a.epub": b"nonsense"}, "damaged, or not what its name says"),
    ("ebook", {"a.epub": epub(extra={"META-INF/encryption.xml":
        "<encryption xmlns:e='urn:e'><e:EncryptionMethod Algorithm='http://www.w3.org/2001/04/xmlenc#aes128-cbc'/></encryption>"})},
     "copy-protected"),
])
async def test_files_that_cannot_be_used(client, shelfed, tmp_path, kind, sent, says):
    item = await send(client, shelfed, kind, sent)
    assert item["status"] == "failed" and says in item["error"]
    assert in_library(tmp_path) == []
    # It can be tried again straight away.
    assert (await start(client, shelfed, kind, {"b.zip": b"12"})).status_code == 201


async def test_scrambled_fonts_are_not_protection(client, shelfed):
    item = await send(client, shelfed, "ebook", {"a.epub": epub(extra={"META-INF/encryption.xml":
        "<encryption xmlns:e='urn:e'><e:EncryptionMethod Algorithm='http://www.idpf.org/2008/embedding'/></encryption>"})})
    assert item["status"] == "ready"


@pytest.mark.parametrize("kind,sent,says", [
    ("audiobook", {"a.aax": b"1"}, "copy-protected by Audible"),
    ("ebook", {"a.acsm": b"1"}, "copy-protected by Adobe"),
    ("ebook", {"a.pdf": b"1"}, "This needs an EPUB"),
    ("ebook", {"a.epub": b"1", "b.epub": b"1"}, "Choose one"),
])
async def test_refused_before_sending(client, shelfed, kind, sent, says):
    r = await start(client, shelfed, kind, sent)
    assert r.status_code == 422 and says in r.json()["detail"]


async def test_a_cut_off_upload_continues(client, shelfed):
    data = epub()
    first = (await start(client, shelfed, "ebook", {"a.epub": data})).json()
    n = first["item_id"]
    assert (await piece(client, n, 0, 0, data[:100])).json() == {**first, "received": [100], "done": False}
    # The same piece again, or one too far on: told where to go on from.
    for offset in (0, 200):
        r = await piece(client, n, 0, offset, data[:50])
        assert r.status_code == 409 and r.json()["detail"]["received"] == [100]
    # A badge would say it is coming, and it may not be.
    assert (await client.get("/api/library")).json()["books"][shelfed]["ebook"] == "free"
    again = await start(client, shelfed, "ebook", {"a.epub": data})
    assert again.json() == {**first, "received": [100]}
    assert (await piece(client, n, 0, 100, data[100:])).json()["done"]
    # The answer to the last piece got lost, so it comes twice.
    assert (await piece(client, n, 0, 100, data[100:])).json()["done"]
    assert await worker.download_one()
    # Other files start over; one that is there has to be removed first.
    assert (await start(client, shelfed, "ebook", {"b.epub": data})).status_code == 409


async def test_other_files_replace_a_cut_off_upload(client, shelfed, session_factory):
    old = (await start(client, shelfed, "ebook", {"a.epub": b"12345"})).json()["item_id"]
    assert (await start(client, shelfed, "ebook", {"b.epub": b"123"})).json()["received"] == [0]
    async with session_factory() as s:
        [item] = (await s.execute(select(LibraryItem))).scalars()
    assert item.size_bytes == 3
    assert json.loads((own.folder(item.id) / "upload.json").read_text()) == [{"name": "b.epub", "size": 3}]
    assert item.id == old or not own.folder(old).exists()


async def test_limits(client, shelfed, monkeypatch):
    n = (await start(client, shelfed, "ebook", {"a.epub": b"12345"})).json()["item_id"]
    assert "larger than announced" in (await piece(client, n, 0, 0, b"123456")).json()["detail"]
    assert (await piece(client, n, 1, 0, b"1")).status_code == 507
    monkeypatch.setattr(own, "CHUNK", 3)
    assert (await piece(client, n, 0, 0, b"1234")).status_code == 413
    monkeypatch.setattr(files, "free_bytes", lambda: 10)
    r = await start(client, shelfed, "audiobook", {"a.mp3": b"1" * 20})
    assert r.status_code == 507 and "Not enough room" in r.json()["detail"]
    items = (await client.get("/api/library/items")).json()["items"]
    assert [i["kind"] for i in items] == ["ebook"]


async def test_nobody_else_can_send_or_see_it_sent(client, bob_client, shelfed):
    n = (await start(client, shelfed, "ebook", {"a.epub": b"12345"})).json()["item_id"]
    assert (await piece(bob_client, n, 0, 0, b"1")).status_code == 404
    assert (await start(bob_client, shelfed, "ebook", {"a.epub": b"12345"})).status_code == 404


async def test_removed_while_sending(client, shelfed):
    n = (await start(client, shelfed, "ebook", {"a.epub": b"12345"})).json()["item_id"]
    assert (await client.delete(f"/api/library/items/{n}")).status_code == 204
    assert not own.folder(n).exists()
    assert (await piece(client, n, 0, 0, b"1")).status_code == 404


async def test_it_is_on_the_same_book_of_somebody_else(client, bob_client, shelfed, users, session_factory):
    async with session_factory() as s:
        same = Book(owner_id=users["bob"].id, title="Pride and Prejudice", authors=["Jane Austen"])
        other = Book(owner_id=users["bob"].id, title="Emma", authors=["Jane Austen"])
        s.add_all([same, other])
        await s.commit()
    item = await send(client, shelfed, "ebook", {"a.epub": epub()})
    assert [i["id"] for i in (await bob_client.get(f"/api/library/books/{same.id}")).json()["items"]] == [item["id"]]
    assert (await bob_client.get(f"/api/library/books/{other.id}")).json()["items"] == []
    # A corrected title doesn't lose it.
    async with session_factory() as s:
        await s.execute(update(Book).where(Book.title == "Pride & Prejudice").values(title="P&P", title_norm="p and p"))
        await s.commit()
    await worker.match_books()
    assert [i["id"] for i in (await client.get(f"/api/library/books/{shelfed}")).json()["items"]] == [item["id"]]


async def test_the_overview_compares_only_the_same_title(client, shelfed, users, session_factory, monkeypatch):
    """Its cost was books times downloads: 9 s for 2,000 books and 100 own files."""
    async with session_factory() as s:
        for n in range(30):
            book = Book(owner_id=users["alice"].id, title=f"Volume {n}", authors=["Jane Austen"])
            s.add(book)
            await s.flush()
            s.add(BookLibrary(book_id=book.id, lookup_key="", ebooks=[], audiobooks=[], answers={}))
            s.add(LibraryItem(kind="ebook", source_id=f"own-{n}", title=f"Volume {n}", authors=["Jane Austen"], status="ready"))
            s.add(LibraryItem(kind="audiobook", source_id=f"own-a{n}", title=f"volume {n}", authors=["Someone Else"], status="ready"))
        await s.commit()
    calls = []
    compare = matching.compare
    monkeypatch.setattr(matching, "compare", lambda *a: calls.append(a) or compare(*a))
    books = (await client.get("/api/library")).json()["books"]
    assert len(books) == 30 and all(b == {"ebook": "have", "audiobook": None} for b in books.values())
    assert len(calls) == 60


async def test_an_answer_about_own_files_wins(client, shelfed, users, session_factory):
    ids = {}
    async with session_factory() as s:
        for title, answers in [("One", {"ebook:own-1": False}), ("Another", {"ebook:own-1": True}), ("Third", {})]:
            book = Book(owner_id=users["alice"].id, title=title, authors=["Jane Austen"])
            s.add(book)
            await s.flush()
            ids[title] = str(book.id)
            s.add(BookLibrary(book_id=book.id, lookup_key="", ebooks=[], audiobooks=[], answers=answers))
        s.add(LibraryItem(kind="ebook", source_id="own-1", title="One", authors=["Jane Austen"], status="ready"))
        await s.commit()
    assert list((await client.get("/api/library")).json()["books"]) == [ids["Another"]]


async def test_forgotten_uploads_are_tidied(client, shelfed, session_factory):
    n = (await start(client, shelfed, "ebook", {"a.epub": b"12345"})).json()["item_id"]
    await worker._tidy()
    assert own.folder(n).exists()
    async with session_factory() as s:
        await s.execute(update(LibraryItem).values(created_at=utcnow() - timedelta(days=8)))
        await s.commit()
    await worker._tidy()
    assert not own.folder(n).exists()
    assert (await client.get("/api/library/items")).json()["items"] == []


async def test_given_up_files_are_deleted(client, shelfed, session_factory):
    r = await start(client, shelfed, "ebook", {"a.epub": epub()})
    item_id = r.json()["item_id"]
    async with session_factory() as s:
        await s.execute(update(LibraryItem).values(status="downloading", attempts=worker.MAX_ATTEMPTS))
        await s.commit()
    await worker.recover()
    assert not own.folder(item_id).exists()
    [item] = (await client.get("/api/library/items")).json()["items"]
    assert item["status"] == "failed"


def test_lzma_is_refused(tmp_path):
    p = tmp_path / "a.zip"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_LZMA) as z:
        z.writestr("a.mp3", MP3)
    with pytest.raises(LibraryError, match="compressed in a way"):
        files.open_zip(p)


def test_a_zip_that_lies_about_its_size(tmp_path):
    data = zipped({"a.mp3": MP3 * 50})
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        info = z.getinfo("a.mp3")
        info.file_size = 10
        with pytest.raises((LibraryError, zipfile.BadZipFile)):
            own._unpack(z, info, tmp_path / "a")


async def test_removed_before_audiobookshelf_was_asked(client, shelfed, web):
    """It would keep a missing book in its list."""
    assert (await client.put("/api/me/readers/audiobookshelf", json={"api_key": "abs-key-0001"})).status_code == 200
    item = await send(client, shelfed, "audiobook", {"a.mp3": MP3})
    web.abs_items = [
        {"id": "gone", "relPath": f"Jane Austen/Pride & Prejudice [{item['source_id']}]", "isMissing": True},
        {"id": "other", "relPath": "Jane Austen/Emma [own-1]"},
    ]
    assert not item["in_reader"]
    assert (await client.delete(f"/api/library/items/{item['id']}")).status_code == 204
    assert [path for method, _host, path, _h in web.calls if method == "DELETE"] == ["/api/items/gone"]
