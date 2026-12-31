"""The digital library, without a network: matching, files, downloads, reading.

`web` stands in for every outside server. The answers it gives are cut down
from real ones (Gutenberg, LibriVox, the Internet Archive, Kavita 0.9.2 and
Audiobookshelf 3.0.1).
"""

import asyncio
import hashlib
import io
import json
import tracemalloc
import uuid
import zipfile

import httpx
import pytest
from sqlalchemy import select

from app.models.book import Book
from app.models.library import BookLibrary, GutenbergBook, LibraryItem, ReaderConnection, ReaderProgress
from app.services.library import LibraryError, catalog, fetch, files, librivox, matching, readers, shelf, worker

PROSE = "It is a truth universally acknowledged, that a single man in possession of a good fortune, must be in want of a wife. "


def epub(pages=None, *, extra=None) -> bytes:
    pages = pages or [
        '<section class="pg-boilerplate pgheader"><p>The Project Gutenberg eBook of it</p></section>'
        "<h1>PRIDE AND PREJUDICE</h1><p>By Jane Austen</p><ul><li>Chapter 1</li><li>Chapter 2</li></ul><h2>PREFACE</h2>"
        + f"<p>{'The editor has opinions about this novel. ' * 9}</p>" * 4,
        "<h2>Chapter 1</h2>" + "".join(f"<p>{PROSE * 4}</p>" for _ in range(6)),
    ]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr(
            "META-INF/container.xml",
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
            '<rootfile full-path="OEBPS/content.opf"/></rootfiles></container>',
        )
        items = "".join(f'<item id="p{i}" href="p%20{i}.xhtml"/>' for i in range(len(pages)))
        refs = "".join(f'<itemref idref="p{i}"/>' for i in range(len(pages)))
        z.writestr(
            "OEBPS/content.opf",
            f'<package xmlns="http://www.idpf.org/2007/opf"><manifest>{items}</manifest><spine>{refs}</spine></package>',
        )
        for i, p in enumerate(pages):
            z.writestr(f"OEBPS/p {i}.xhtml", f"<html><head><title>x</title></head><body>{p}</body></html>")
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return out.getvalue()


TRACKS = {"ch_01.mp3": b"one" * 500, "ch_02.mp3": b"two" * 700, "ch_10.mp3": b"ten" * 300}


def ia_metadata(**change):
    listed = [
        {"name": n, "format": "VBR MP3", "size": str(len(d)), "length": "10:40",
         "md5": hashlib.md5(d).hexdigest(), "title": n[:-4]}
        for n, d in TRACKS.items()
    ]
    small = [{"name": "ch_01_64kb.mp3", "format": "64Kbps MP3", "size": "3", "length": "1.5", "track": "1/3"}]
    return {"metadata": {"collection": ["librivoxaudio", "audio"]}, "files": listed[::-1] + small, **change}


LIBRIVOX_BOOK = {
    "title": "Pride and Prejudice (version 4)", "url_text_source": "https://www.gutenberg.org/etext/1342",
    "language": "English", "num_sections": "61", "totaltimesecs": 40200,
    "url_iarchive": "https://www.archive.org/details/pandp_librivox", "description": "<em>Pride</em> &amp; more",
    "authors": [{"first_name": "Jane", "last_name": "Austen"}],
}


class Web:
    def __init__(self):
        self.calls, self.kavita, self.abs_items, self.abs_progress = [], [], [], []
        self.damaged, self.redirect, self.down = set(), None, set()
        self.metadata = ia_metadata()
        self.books = [LIBRIVOX_BOOK]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        self.calls.append((request.method, host, path, dict(request.headers)))
        if host in self.down:
            raise httpx.ConnectError("down", request=request)
        if host == "librivox.org":
            return httpx.Response(200, json={"books": self.books}) if self.books else httpx.Response(404, json={"error": "x"})
        if path == "/advancedsearch.php":
            return httpx.Response(200, json={"response": {"docs": [
                {"identifier": "pandp_librivox", "avg_rating": 4.92, "num_reviews": 14, "downloads": 5500554}]}})
        if path.startswith("/metadata/"):
            return httpx.Response(200, json=self.metadata)
        if host == "archive.org" and path.startswith("/download/"):
            return httpx.Response(302, headers={"Location": self.redirect or f"https://dn1.us.archive.org{path}"})
        if host == "dn1.us.archive.org":
            name = path.rsplit("/", 1)[1]
            data = TRACKS.get(name, b"abc")
            if name in self.damaged:
                data = b"broken"
            if "range" in request.headers:
                return httpx.Response(206, content=data[:10], headers={"Content-Range": f"bytes 0-9/{len(data)}"})
            return httpx.Response(200, content=data)
        if host == "kavita.test":
            if request.headers.get("x-api-key") != "kavita-key-0001":
                return httpx.Response(401)
            return httpx.Response(200, json=self.kavita if path.endswith("all-v2") else [{"id": 1}])
        if host == "abs.test":
            if path == "/api/libraries":
                return httpx.Response(200, json={"libraries": [{"id": "lib", "mediaType": "book"}]})
            if path == "/api/me/progress":
                return httpx.Response(200, json={"mediaProgress": self.abs_progress})
            return httpx.Response(200, json={"results": self.abs_items})
        raise AssertionError(f"unexpected request to {request.url}")


@pytest.fixture
def web(monkeypatch):
    w = Web()

    async def handle(_self, request):
        r = w(request)
        return httpx.Response(r.status_code, headers=r.headers, stream=httpx.ByteStream(r.content))

    # The default transport only: the test client brings its own.
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return w


@pytest.fixture
def lib(monkeypatch, tmp_path, web, session_factory):
    from app.config import settings
    from app.routes import library as routes

    monkeypatch.setattr(settings, "library_dir", str(tmp_path / "library"))
    monkeypatch.setattr(settings, "library_min_free_gb", 0)
    monkeypatch.setattr(settings, "kavita_url", "http://kavita.test")
    monkeypatch.setattr(settings, "kavita_public_url", "https://read.example")
    monkeypatch.setattr(settings, "audiobookshelf_url", "http://abs.test")
    routes._first_track.clear()
    worker._removed.clear()
    files.prepare()

    asked = []

    async def rsync(source, target, max_mb):
        asked.append(source)
        if "/1342/" not in source:
            return False
        target.write_bytes(epub())
        return True

    monkeypatch.setattr(fetch, "_rsync", rsync)
    no_wait(monkeypatch)
    return asked


def no_wait(monkeypatch):
    async def sleep(_s):
        return None

    monkeypatch.setattr(fetch.asyncio, "sleep", sleep)


@pytest.fixture
async def shelfed(lib, users, session_factory):
    """Alice has Pride and Prejudice on her shelf, and the catalogue is in."""
    async with session_factory() as s:
        for n, title, authors, lang in [
            (1342, "Pride and Prejudice", ["Austen, Jane, 1775-1817"], "en"),
            (42671, "Pride and Prejudice", ["Austen, Jane, 1775-1817"], "en"),
            (99999, "Pride and Prejudice", ["Austen, Zelda"], "en"),
        ]:
            s.add(GutenbergBook(id=n, title=title, title_key=matching.title_key(title), authors=authors, language=lang, batch=1))
        book = Book(owner_id=users["alice"].id, title="Pride & Prejudice", authors=["Jane Austen"])
        s.add(book)
        await s.commit()
    return str(book.id)


async def ready(client, book_id, kind, source_id) -> dict:
    await client.get(f"/api/library/books/{book_id}")
    r = await client.post(f"/api/library/books/{book_id}/items", json={"kind": kind, "source_id": source_id})
    assert r.status_code == 202, r.text
    assert await worker.download_one()
    items = (await client.get("/api/library/items")).json()["items"]
    return next(i for i in items if i["source_id"] == source_id)


# ---------------------------------------------------------------- matching --
@pytest.mark.parametrize("title,authors,other,other_authors,verdict", [
    ("Frankenstein", ["Mary Shelley"], "Frankenstein; or, The modern Prometheus", ["Shelley, Mary Wollstonecraft, 1797-1851"], "sure"),
    ("On the shortness of life", ["Seneca the Younger"], "On the Shortness of Life", ["Lucius Annaeus Seneca"], "sure"),
    ("Letters", ["Pliny the Younger"], "Letters", ["Pliny, the Younger, 62?-113?"], "sure"),
    ("The Last Man", ["Mary Shelley"], "Last Man", ["Mary Wollstonecraft Shelley"], "sure"),
    ("Pride and Prejudice", ["Jane Austen"], "Pride and Prejudice (version 4)", ["Jane Austen"], "sure"),
    ("Don Quixote", ["Miguel de Cervantes"], "Don Quixote", ["Cervantes Saavedra, Miguel de, 1547-1616"], "sure"),
    ("Les Misérables", ["Victor Hugo"], "Les Misérables", ["Hugo, Victor, 1802-1885"], "sure"),
    ("Moby-Dick", ["Herman Melville"], "Moby Dick; Or, The Whale", ["Melville, Herman, 1819-1891"], "sure"),
    ("The Odyssey", ["Homer"], "The Odyssey", ["Homer, 751? BCE-652? BCE"], "sure"),
    ("Crime and Punishment", ["Fyodor Dostoevsky"], "Crime and Punishment", ["Dostoyevsky, Fyodor, 1821-1881"], "sure"),
    ("Crime and Punishment", ["F. Dostoevsky"], "Crime and Punishment", ["Dostoyevsky, Fyodor, 1821-1881"], "maybe"),
    ("The Velveteen Rabbit", ["Margery Williams"], "The Velveteen Rabbit", ["Bianco, Margery Williams, 1881-1944"], "sure"),
    ("Middlemarch", ["Mary Smith"], "Middlemarch", ["Eliot, George, 1819-1880"], None),
    ("Frankenstein", [], "Frankenstein", ["Shelley, Mary"], "maybe"),
    ("Emma", ["Alexander McCall Smith"], "Emma", ["Austen, Jane, 1775-1817"], None),
    ("The Road", ["Cormac McCarthy"], "The Road", ["London, Jack, 1876-1916"], None),
    ("Pride and Prejudice and Zombies", ["Jane Austen"], "Pride and Prejudice", ["Jane Austen"], None),
    ("Frankenstein in Baghdad", ["Ahmed Saadawi"], "Frankenstein", ["Shelley, Mary"], None),
    ("Poems: First Series", ["Emily Dickinson"], "Poems: Second Series", ["Dickinson, Emily"], "maybe"),
])
def test_compare(title, authors, other, other_authors, verdict):
    assert matching.compare(title, authors, other, other_authors) == verdict


@pytest.mark.parametrize("url,number", [
    ("https://www.gutenberg.org/etext/84", 84),
    ("https://www.gutenberg.org/ebooks/42324", 42324),
    ("https://www.gutenberg.org/files/42324", 42324),
    ("https://www.gutenberg.org/cache/epub/4800/pg4800-images.html ", 4800),
    ("https://gutenberg.net.au/ebooks06/0606461.txt", None),
    (None, None),
])
def test_gutenberg_id(url, number):
    assert librivox.gutenberg_id(url) == number


@pytest.mark.parametrize("title,query", [
    ("The Strange Case of Dr Jekyll and Mr Hyde", "Strange Case of"),
    ("Alice\u2019s Adventures in Wonderland", "Alice's Adventures in Wonderland"),
    ("Moby-Dick; or, The Whale", "Moby"),
    ("Mrs Dalloway", "Mrs Dalloway"),
    ("A", "A"),
])
def test_librivox_query(title, query):
    assert librivox.query_for(title) == query


# --------------------------------------------------------------- catalogue --
CSV = (
    "Text#,Type,Issued,Title,Language,Authors,Subjects,LoCC,Bookshelves\n"
    '84,Text,1993-10-01,"Frankenstein; or,\nThe modern Prometheus",en,"Shelley, Mary Wollstonecraft, 1797-1851",x,PR,y\n'
    '996,Text,2004-07-27,Don Quixote,en,"Cervantes Saavedra, Miguel de, 1547-1616; Ormsby, John, 1829-1895 [Translator]",x,PQ,y\n'
    "5000,Sound,2004-07-27,Frankenstein,en,Somebody,x,PQ,y\n"
)


async def test_catalogue_import_replaces_the_old_one(lib, session_factory, tmp_path, monkeypatch):
    path = tmp_path / "c.csv"
    path.write_text(CSV, encoding="utf-8")
    async with session_factory() as s:
        s.add(GutenbergBook(id=7, title="Gone", title_key="gone", authors=[], language="en", batch=1))
        await s.commit()

    with pytest.raises(LibraryError):  # far too short to be the real list
        await catalog.load(path)
    async with session_factory() as s:
        assert await s.get(GutenbergBook, 7) is not None

    monkeypatch.setattr(catalog, "MIN_BOOKS", 2)
    assert await catalog.load(path) == 2
    async with session_factory() as s:
        # The same author's longer title is a question, another author's is not.
        s.add(GutenbergBook(id=46, title="A Christmas Carol in Prose", title_key="christmas carol in prose",
                            authors=["Dickens, Charles, 1812-1870"], language="en", batch=2))
        await s.flush()
        assert [(f["id"], f["sure"]) for f in await catalog.find(s, "A Christmas Carol", ["Charles Dickens"])] == [(46, False)]
        assert await catalog.find(s, "A Christmas Carol", ["Someone Else"]) == []
        assert await s.get(GutenbergBook, 7) is None
        assert (await s.get(GutenbergBook, 996)).authors == ["Cervantes Saavedra, Miguel de, 1547-1616"]
        found = await catalog.find(s, "Frankenstein", ["Mary Shelley"])
    assert [(f["id"], f["sure"]) for f in found] == [(84, True)]


# ------------------------------------------------------------------- files --
def test_folder_names():
    assert files.folder_for("ebook", "1342", "Pride and Prejudice", ["Austen, Jane, 1775-1817"]) == (
        "ebooks/Jane Austen/Pride and Prejudice [pg1342]"
    )
    assert files.folder_for("audiobook", "x_1", "../../etc: what?", ["/.."]) == "audiobooks/Unknown/etc what [x_1]"
    assert files.folder_for("ebook", "1", "T", []) == "ebooks/Unknown/T [pg1]"


@pytest.mark.parametrize("path", [
    "", ".", "ebooks", "ebooks/Jane Austen", "../x/y", "ebooks/../../../etc", "ebooks/a/../..", "/etc/a/b", ".staging/a/b",
    "ebooks/a/b/c",
])
def test_only_book_folders_can_be_removed(lib, path):
    (files.root() / "ebooks" / "a" / "b" / "c").mkdir(parents=True)
    with pytest.raises(LibraryError):
        files.remove(path)
    assert (files.root() / "ebooks" / "a" / "b" / "c").is_dir()


def test_epub_checks(tmp_path):
    def check(data):
        p = tmp_path / "b.epub"
        p.write_bytes(data)
        return files.check_epub(p)

    assert check(epub()) is None
    assert check(epub(['<p><a href="https://www.gutenberg.org/x">ok</a></p>'])) is None
    assert check(epub(['<p><a href="https://casino.example/x">win</a></p>'])) == "Links to casino.example"
    assert check(epub(['<p><a href="https://gutenberg.org.evil.example/">x</a></p>'])) == "Links to gutenberg.org.evil.example"
    assert "scripts" in check(epub(["<script>x()</script><p>hi</p>"]))
    for bad in (b"<html>Not found</html>", epub()[:-200], b""):
        with pytest.raises(LibraryError):
            check(bad)
    whole = bytearray(epub())
    with zipfile.ZipFile(io.BytesIO(bytes(whole))) as z:
        spot = z.getinfo("OEBPS/p 1.xhtml").header_offset + 200
    whole[spot] ^= 0xFF
    with pytest.raises(LibraryError):
        check(bytes(whole))


def deflated(pages, **kw) -> bytes:
    """The same e-book, compressed as real ones are."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(epub(pages, **kw))) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in src.namelist():
            z.writestr(name, src.read(name))
    return out.getvalue()


@pytest.mark.parametrize("read", [files.check_epub, files.sample_epub])
def test_reading_an_ebook_takes_little_memory(tmp_path, read):
    p = tmp_path / "b.epub"
    p.write_bytes(deflated(["<h2>Chapter 1</h2>" + "<p>ab" * 100_000]))  # 0.5 MB
    tracemalloc.start()
    try:
        read(p)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 8 * 1024 * 1024, f"{peak / 1024 / 1024:.0f} MB"


OPF = '<package xmlns="http://www.idpf.org/2007/opf">{}</package>'


@pytest.mark.parametrize("pages,extra", [
    (["<p>ab" * (files.MAX_PAGE // 5)], {}),
    (["<p " + "aa " * files.MAX_TAG + ">"], {}),
    ([" " * (files.MAX_PAGE - 1000)] * (files.MAX_PAGES // files.MAX_PAGE + 1), {}),
    (["<p>x</p>"], {"META-INF/container.xml": " " * (files.MAX_INDEX + 1)}),
])
def test_ebooks_that_are_too_much(tmp_path, pages, extra):
    p = tmp_path / "b.epub"
    p.write_bytes(deflated(pages, extra=extra))
    with pytest.raises(LibraryError, match="unreasonably large"):
        files.check_epub(p)


def test_a_zip_with_too_many_files(tmp_path, monkeypatch):
    p = tmp_path / "b.epub"
    p.write_bytes(epub())
    monkeypatch.setattr(files, "MAX_LISTING", 100)
    with pytest.raises(LibraryError, match="too many files"):
        files.check_epub(p)


def test_an_index_that_unfolds(tmp_path):
    p = tmp_path / "b.epub"
    index = '<?xml version="1.0" encoding="utf-16"?><!DOCTYPE x [<!ENTITY a "aaaa">]><container>&a;</container>'
    p.write_bytes(epub(extra={"META-INF/container.xml": index.encode("utf-16")}))
    with pytest.raises(LibraryError, match="unusual index"):
        files.check_epub(p)


def test_large_but_ordinary_ebooks_are_fine(tmp_path):
    p = tmp_path / "b.epub"
    picture = "\n".join(["A" * 76] * 40_000)  # 3 MB, written into the page
    p.write_bytes(deflated([
        f'<p>x</p><img src="data:image/png;base64,{picture}"/><a href="https://casino.example/">x</a>',
        "".join(f"<p>{PROSE * 4}</p>" for _ in range(3000)),
    ]))
    assert files.check_epub(p) == "Links to casino.example"
    assert files.sample_epub(p)[0]["text"].startswith("It is a truth")


def test_sample_starts_with_the_story(tmp_path):
    p = tmp_path / "b.epub"
    p.write_bytes(epub())
    blocks = files.sample_epub(p)
    assert blocks[0] == {"heading": True, "text": "Chapter 1"}
    assert blocks[1]["text"].startswith("It is a truth")
    assert not any("Gutenberg" in b["text"] or "By Jane" in b["text"] for b in blocks)


def test_sample_skips_the_list_of_illustrations(tmp_path):
    p = tmp_path / "b.epub"
    titles = "Christmas Morning The Skin Horse Tells His Story Spring Time Summer Days The Fairy Flower At Last! At Last!"
    story = "".join(f"<p>{'The rabbit sat very still in the bracken and waited. ' * 5}</p>" for _ in range(6))
    p.write_bytes(epub([f"<h2>List of Illustrations</h2><p>{titles}</p>{story}"]))
    assert files.sample_epub(p)[0]["text"].startswith("The rabbit sat")


# --------------------------------------------------------------- finding it --
async def test_find_answer_and_badges(client, shelfed, web):
    d = (await client.get(f"/api/library/books/{shelfed}")).json()
    assert [(e["id"], e["same"]) for e in d["ebooks"]] == [("1342", True), ("42671", True), ("99999", False)]
    audio = d["audiobooks"][0]
    assert (audio["stars"], audio["reviews"], audio["same_text"]) == (4.9, 14, True)
    assert audio["description"] == "Pride & more"
    over = (await client.get("/api/library")).json()
    assert over["books"][shelfed] == {"ebook": "free", "audiobook": "free"}

    r = await client.post(
        f"/api/library/books/{shelfed}/match", json={"kind": "audiobook", "source_id": "pandp_librivox", "same": False}
    )
    assert r.json()["audiobooks"] == []
    assert (await client.get("/api/library")).json()["books"][shelfed]["audiobook"] is None
    r = await client.post(f"/api/library/books/{shelfed}/match", json={"kind": "ebook", "source_id": "5", "same": True})
    assert r.status_code == 404


async def test_librivox_down_still_shows_ebooks(client, shelfed, web):
    web.down.add("librivox.org")
    d = (await client.get(f"/api/library/books/{shelfed}")).json()
    assert d["ebooks"] and not d["audiobooks"] and "librivox.org is not answering" in d["note"]
    web.down.clear()
    assert (await client.get(f"/api/library/books/{shelfed}")).json()["audiobooks"]


async def test_a_corrected_title_is_looked_up_again(client, shelfed, session_factory):
    await client.get(f"/api/library/books/{shelfed}")
    await client.patch(f"/api/books/{shelfed}", json={"title": "Something Else"})
    await worker.match_books()
    async with session_factory() as s:
        row = await s.get(BookLibrary, uuid.UUID(shelfed))
        assert (row.ebooks, row.audiobooks, row.audio_checked_at) == ([], [], None)


async def test_samples(client, shelfed, lib, web):
    base = f"/api/library/books/{shelfed}/sample"
    assert (await client.get(f"{base}/ebook/1342")).status_code == 404  # not looked up yet
    await client.get(f"/api/library/books/{shelfed}")
    r = await client.get(f"{base}/ebook/1342")
    assert r.json()["blocks"][0]["text"] == "Chapter 1"
    assert lib == ["rsync://gutenberg.pglaf.org/gutenberg-epub/1342/pg1342.epub"]  # the small one
    await client.get(f"{base}/ebook/1342")
    assert len(lib) == 1  # kept for a day
    assert (await client.get(f"{base}/ebook/84")).status_code == 404

    r = await client.get(f"{base}/audiobook/pandp_librivox", headers={"Range": "bytes=0-"})
    assert (r.status_code, r.headers["content-range"][:9], r.headers["content-type"]) == (206, "bytes 0-9", "audio/mpeg")
    assert web.calls[-1][2].endswith("ch_01_64kb.mp3")
    assert (await client.get(f"{base}/audiobook/other_id")).status_code == 404


async def test_never_follows_a_redirect_elsewhere(client, shelfed, web):
    await client.get(f"/api/library/books/{shelfed}")
    for bad in ("https://evil.example/x", "http://dn1.us.archive.org/x", "https://archive.org.evil.example/x", "https://10.0.0.1/"):
        web.redirect = bad
        r = await client.get(f"/api/library/books/{shelfed}/sample/audiobook/pandp_librivox")
        assert r.status_code == 502
    assert {c[1] for c in web.calls} <= {"librivox.org", "archive.org"}


# ------------------------------------------------------------- downloading --
async def test_download_an_ebook(client, shelfed, lib):
    item = await ready(client, shelfed, "ebook", "1342")
    assert (item["status"], item["error"], item["warning"]) == ("ready", None, None)
    assert [p.relative_to(files.root()).as_posix() for p in files.root().rglob("*.epub")] == [
        "ebooks/Jane Austen/Pride and Prejudice [pg1342]/Pride and Prejudice.epub"
    ]
    assert lib[-1].endswith("/pg1342-images.epub")
    r = await client.get(f"/api/library/books/{shelfed}/items/{item['id']}/file")
    assert r.status_code == 200 and r.content == epub()[: len(r.content)] and len(r.content) > 500
    assert (await client.get("/api/library")).json()["books"][shelfed]["ebook"] == "have"


async def test_download_a_recording(client, shelfed, web):
    item = await ready(client, shelfed, "audiobook", "pandp_librivox")
    assert item["status"] == "ready", item
    folder = files.root() / "audiobooks/Jane Austen/Pride and Prejudice (version 4) [pandp_librivox]"
    # chapter 2 before chapter 10, though the Archive lists them backwards
    assert sorted(p.name for p in folder.iterdir()) == ["001 ch_01.mp3", "002 ch_02.mp3", "003 ch_10.mp3", "metadata.json"]
    assert json.loads((folder / "metadata.json").read_text("utf-8"))["authors"] == ["Jane Austen"]
    assert not list(files.staging().iterdir())


async def test_a_damaged_track_fails_and_a_retry_continues(client, shelfed, web):
    web.damaged.add("ch_10.mp3")
    item = await ready(client, shelfed, "audiobook", "pandp_librivox")
    assert item["status"] == "failed" and "continues where it stopped" in item["error"]
    assert not list((files.root() / "audiobooks").iterdir())  # nothing half-done in sight
    web.damaged.clear()
    web.calls.clear()
    await client.post(f"/api/library/books/{shelfed}/items", json={"kind": "audiobook", "source_id": "pandp_librivox"})
    assert await worker.download_one()
    fetched = [c[2].rsplit("/", 1)[1] for c in web.calls if c[1] == "dn1.us.archive.org"]
    assert fetched == ["ch_10.mp3"]


async def test_no_room(client, shelfed, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "library_min_free_gb", 10**9)
    item = await ready(client, shelfed, "ebook", "1342")
    assert item["status"] == "failed" and "Not enough room" in item["error"]


async def test_a_missing_disk_is_an_error_not_an_empty_library(client, shelfed, tmp_path, monkeypatch):
    from app.config import settings

    item = await ready(client, shelfed, "ebook", "1342")
    kept = files.root()
    (tmp_path / "a-file").write_text("not a folder")
    monkeypatch.setattr(settings, "library_dir", str(tmp_path / "a-file"))
    r = await client.delete(f"/api/library/items/{item['id']}")
    assert r.status_code == 503 and "disk" in r.json()["detail"]
    await client.post(f"/api/library/books/{shelfed}/items", json={"kind": "ebook", "source_id": "42671"})
    assert await worker.download_one()
    states = {i["source_id"]: i for i in (await client.get(f"/api/library/books/{shelfed}")).json()["items"]}
    assert states["1342"]["status"] == "ready" and "disk" in states["42671"]["error"]
    assert list(kept.rglob("*.epub"))


async def test_only_librivox_recordings(client, shelfed, web):
    web.metadata = ia_metadata(metadata={"collection": "opensource_movies"})
    item = await ready(client, shelfed, "audiobook", "pandp_librivox")
    assert item["status"] == "failed" and "not a LibriVox recording" in item["error"]


async def test_removed_while_downloading(client, shelfed, web, session_factory, monkeypatch):
    await client.get(f"/api/library/books/{shelfed}")
    await client.post(f"/api/library/books/{shelfed}/items", json={"kind": "audiobook", "source_id": "pandp_librivox"})
    real = fetch.audiobook

    async def remove_midway(identifier, work, info, progress):
        assert (await client.delete("/api/library/items/1")).status_code == 204
        return await real(identifier, work, info, progress)

    monkeypatch.setattr(fetch, "audiobook", remove_midway)
    assert await worker.download_one()
    assert not list((files.root() / "audiobooks").iterdir()) and not list(files.staging().iterdir())
    async with session_factory() as s:
        assert await shelf.all_items(s) == []


# SQLite gives the number of a removed item out again. Whatever is left of that
# one must not end up in the item that has its number now.
OTHER = {**LIBRIVOX_BOOK, "title": "Pride and Prejudice (version 5)", "url_iarchive": "https://archive.org/details/pandp_other"}


def other_recording():
    return ia_metadata(files=[{"name": "other_1.mp3", "format": "VBR MP3", "size": "3", "title": "other_1",
                               "md5": hashlib.md5(b"abc").hexdigest()}])


async def ask_for(client, book_id, source_id):
    r = await client.post(f"/api/library/books/{book_id}/items", json={"kind": "audiobook", "source_id": source_id})
    assert r.status_code == 202, r.text


async def only_the_other_one(client):
    [item] = (await client.get("/api/library/items")).json()["items"]
    assert (item["id"], item["source_id"], item["status"]) == (1, "pandp_other", "ready")
    [folder] = (files.root() / "audiobooks/Jane Austen").iterdir()
    assert sorted(p.name for p in folder.iterdir()) == ["001 other_1.mp3", "metadata.json"]


@pytest.mark.parametrize("cut_off", [False, True])
async def test_nothing_of_a_removed_recording_in_the_next_one(client, shelfed, web, session_factory, cut_off):
    web.books = [LIBRIVOX_BOOK, OTHER]
    web.damaged.add("ch_10.mp3")
    failed = await ready(client, shelfed, "audiobook", "pandp_librivox")
    assert (failed["id"], failed["status"]) == (1, "failed")
    if cut_off:  # the app ended before it got to the files
        async with session_factory() as s:
            await s.delete(await s.get(LibraryItem, 1))
            await s.commit()
    else:
        assert (await client.delete("/api/library/items/1")).status_code == 204
        assert not list(files.staging().iterdir())  # gigabytes, perhaps
    web.metadata = other_recording()
    await ask_for(client, shelfed, "pandp_other")
    assert await worker.download_one()
    await only_the_other_one(client)
    await worker._tidy()
    assert not list(files.staging().iterdir())


async def test_replaced_while_downloading(client, shelfed, web, monkeypatch):
    web.books = [LIBRIVOX_BOOK, OTHER]
    await client.get(f"/api/library/books/{shelfed}")
    await ask_for(client, shelfed, "pandp_librivox")
    publish, replaced = files.publish, []

    async def replace():
        assert (await client.delete("/api/library/items/1")).status_code == 204
        await ask_for(client, shelfed, "pandp_other")
        replaced.append(True)

    # At the last moment: all of it is here, and nothing asks again before it is moved.
    loop = asyncio.get_running_loop()

    def replaced_meanwhile(work, folder):
        if not replaced:
            asyncio.run_coroutine_threadsafe(replace(), loop).result(10)
        return publish(work, folder)

    monkeypatch.setattr(files, "publish", replaced_meanwhile)
    assert await worker.download_one()
    [item] = (await client.get("/api/library/items")).json()["items"]
    assert (item["source_id"], item["status"]) == ("pandp_other", "queued")
    web.metadata = other_recording()
    assert await worker.download_one()
    await only_the_other_one(client)


async def test_stopping_a_download_leaves_a_new_upload_alone(client, shelfed, web, monkeypatch):
    await client.get(f"/api/library/books/{shelfed}")
    await ask_for(client, shelfed, "pandp_librivox")
    real = fetch.audiobook
    sent = {"kind": "ebook", "files": [{"name": "a.epub", "size": 5}]}

    async def replace_midway(identifier, work, info, progress):
        assert (await client.delete("/api/library/items/1")).status_code == 204
        r = await client.post(f"/api/library/books/{shelfed}/upload", json=sent)
        assert r.json()["item_id"] == 1
        return await real(identifier, work, info, progress)

    monkeypatch.setattr(fetch, "audiobook", replace_midway)
    assert await worker.download_one()
    r = await client.put("/api/library/uploads/1/0", params={"offset": 0}, content=b"12")
    assert r.status_code == 200 and r.json()["received"] == [2], r.text


async def test_restart_requeues(lib, session_factory, users):
    async with session_factory() as s:
        s.add(LibraryItem(kind="ebook", source_id="1342", title="P", authors=[], status="downloading"))
        await s.commit()
    await worker.recover()
    assert await worker.download_one()
    async with session_factory() as s:
        assert (await shelf.all_items(s))[0].status == "ready"


async def test_given_up_after_two_starts_that_ended_the_app(client, shelfed, lib, session_factory, monkeypatch):
    class Killed(BaseException):
        """The process is gone: nothing after it runs."""

    def killed(*_a, **_k):
        raise Killed

    whole = files.check_epub
    monkeypatch.setattr(files, "check_epub", killed)
    await client.get(f"/api/library/books/{shelfed}")
    add = {"kind": "ebook", "source_id": "1342"}
    await client.post(f"/api/library/books/{shelfed}/items", json=add)
    for _ in range(2):
        await worker.recover()
        with pytest.raises(Killed):
            await worker.download_one()
    await worker.recover()
    assert not await worker.download_one()  # nothing left to try
    [item] = (await client.get("/api/library/items")).json()["items"]
    assert item["status"] == "failed" and "given up" in item["error"]

    # Asking for it again is a new start.
    monkeypatch.setattr(files, "check_epub", whole)
    await client.post(f"/api/library/books/{shelfed}/items", json=add)
    await worker.recover()
    assert await worker.download_one()
    [item] = (await client.get("/api/library/items")).json()["items"]
    assert item["status"] == "ready"


async def test_a_recording_continues_after_any_number_of_restarts(lib, session_factory, users):
    async with session_factory() as s:
        s.add(LibraryItem(kind="audiobook", source_id="pandp_librivox", title="P", authors=[], status="queued"))
        await s.commit()
    for _ in range(4):
        async with session_factory() as s:
            [item] = await shelf.all_items(s)
            assert (item.status, item.attempts) == ("queued", 0)
            item.status = "downloading"
            await s.commit()
        await worker.recover()
    assert await worker.download_one()
    async with session_factory() as s:
        assert (await shelf.all_items(s))[0].status == "ready"


# ----------------------------------------------------------------- reading --
def kavita_series(read, pages=17):
    return [{"id": 2, "libraryId": 1, "name": "x", "pages": pages, "pagesRead": read,
             "folderPath": "/books/Jane Austen", "lowestFolderPath": "/books/Jane Austen/Pride and Prejudice [pg1342]"}]


async def connect(client, app="kavita", key="kavita-key-0001"):  # gitleaks:allow (fake test key)
    return await client.put(f"/api/me/readers/{app}", json={"api_key": key})


async def book_of(client, book_id):
    return (await client.get(f"/api/books/{book_id}")).json()


async def test_reading_in_kavita_moves_the_book(client, shelfed, web, session_factory):
    item = await ready(client, shelfed, "ebook", "1342")
    web.kavita = kavita_series(0)
    r = await connect(client)
    assert r.status_code == 200, r.text
    assert r.json()[0]["connected"] and "kavita-key" not in r.text
    assert (await book_of(client, shelfed))["reading_since"] is None

    web.kavita = kavita_series(3)
    await worker.sync_readers()
    b = await book_of(client, shelfed)
    assert b["reading_since"] and not b["is_read"] and b["locked_at"] is None

    # Put back by hand: not overruled while they keep reading there.
    await client.put(f"/api/books/{shelfed}/place", json={"place": "shelf"})
    web.kavita = kavita_series(5)
    await worker.sync_readers()
    assert (await book_of(client, shelfed))["reading_since"] is None

    web.kavita = kavita_series(17)
    await worker.sync_readers()
    b = await book_of(client, shelfed)
    assert b["is_read"] and b["date_read"] and not b["is_listened"]
    ask = (await client.get("/api/library")).json()["ask_keep"]
    assert [a["book_id"] for a in ask] == [shelfed]
    assert ask[0]["items"][0]["open_url"] == "https://read.example/library/1/series/2"

    # Unmarked to read it again: stays unmarked.
    await client.patch(f"/api/books/{shelfed}", json={"is_read": False})
    await worker.sync_readers()
    assert not (await book_of(client, shelfed))["is_read"]
    assert item["id"] == ask[0]["items"][0]["id"]


async def test_listening_marks_listened(client, shelfed, web):
    await ready(client, shelfed, "audiobook", "pandp_librivox")
    web.abs_items = [{"id": "li_1", "relPath": "Jane Austen/Pride and Prejudice (version 4) [pandp_librivox]"}]
    web.abs_progress = [{"libraryItemId": "li_1", "progress": 1, "isFinished": True, "episodeId": None}]
    assert (await connect(client, "audiobookshelf", "abs-key-12345678")).status_code == 200
    b = await book_of(client, shelfed)
    assert b["is_listened"] and not b["is_read"]


async def test_a_wrong_key_is_not_saved(client, shelfed, session_factory):
    r = await connect(client, key="wrong-key-123")  # gitleaks:allow (fake test key)
    assert r.status_code == 422 and "does not accept" in r.json()["detail"]
    async with session_factory() as s:
        assert (await s.execute(select(ReaderConnection))).first() is None


async def test_an_unreachable_reader_changes_nothing(client, shelfed, web, session_factory):
    await ready(client, shelfed, "ebook", "1342")
    web.kavita = kavita_series(3)
    await connect(client)
    web.down.add("kavita.test")
    await worker.sync_readers()
    me = (await client.get("/api/me/readers")).json()[0]
    assert me["connected"] and "not answering" in me["error"]
    async with session_factory() as s:
        assert (await s.execute(select(ReaderProgress))).scalar_one().fraction > 0


async def test_reader_keys_follow_the_master_key(client, shelfed, session_factory, monkeypatch):
    import os

    from app import cli, crypto

    await connect(client)
    monkeypatch.setattr(cli, "SessionLocal", session_factory)
    monkeypatch.setenv("TBR_MASTER_KEYS", f"{os.environ['TBR_MASTER_KEYS']},2:{crypto.new_key_b64()}")
    crypto.reset_cache()
    try:
        await cli.reencrypt()
        async with session_factory() as s:
            row = (await s.execute(select(ReaderConnection))).scalar_one()
            assert crypto.version_of(row.api_key_ciphertext) == 2
            assert crypto.decrypt(row.api_key_ciphertext, context=row.key_context()) == "kavita-key-0001"
    finally:
        monkeypatch.undo()
        crypto.reset_cache()


# ---------------------------------------------------------- keep or remove --
async def test_finish_then_remove(client, shelfed, web):
    item = await ready(client, shelfed, "ebook", "1342")
    await client.patch(f"/api/books/{shelfed}", json={"is_read": True, "rating": 9, "user_notes": "loved it"})
    assert (await client.get(f"/api/library/books/{shelfed}")).json()["ask_keep"] is True
    assert (await client.delete(f"/api/library/items/{item['id']}")).status_code == 204
    assert not list(files.root().rglob("*.epub"))
    assert not (files.root() / "ebooks/Jane Austen").exists()
    b = await book_of(client, shelfed)
    assert (b["is_read"], b["rating"], b["user_notes"]) == (True, 9, "loved it")
    d = (await client.get(f"/api/library/books/{shelfed}")).json()
    assert d["ask_keep"] is False and d["items"] == [] and d["ebooks"]  # can be fetched again


async def test_keep_stops_the_question(client, shelfed):
    await ready(client, shelfed, "ebook", "1342")
    await client.patch(f"/api/books/{shelfed}", json={"is_read": True})
    assert (await client.post(f"/api/library/books/{shelfed}/keep")).status_code == 204
    assert (await client.get("/api/library")).json()["ask_keep"] == []
    await client.patch(f"/api/books/{shelfed}", json={"is_read": True, "rating": 7})
    assert (await client.get("/api/library")).json()["ask_keep"] == []
    assert list(files.root().rglob("*.epub"))


async def test_finishing_without_a_download_asks_nothing(client, shelfed):
    await client.get(f"/api/library/books/{shelfed}")
    await client.patch(f"/api/books/{shelfed}", json={"is_read": True})
    assert (await client.get("/api/library")).json()["ask_keep"] == []


async def test_removing_warns_when_someone_else_is_reading(client, bob_client, shelfed, users, session_factory):
    item = await ready(client, shelfed, "ebook", "1342")
    async with session_factory() as s:
        s.add(ReaderProgress(user_id=users["bob"].id, item_id=item["id"], fraction=0.4, finished=False))
        await s.commit()
    r = await client.delete(f"/api/library/items/{item['id']}")
    assert r.status_code == 409 and r.json()["detail"]["message"] == "Bob is partway through this"
    assert list(files.root().rglob("*.epub"))
    assert (await client.delete(f"/api/library/items/{item['id']}?anyway=true")).status_code == 204


async def test_off_by_default(client):
    assert (await client.get("/api/library")).json() == {"enabled": False, "books": {}, "ask_keep": []}
    assert (await client.get("/api/library/items")).status_code == 404
    assert (await client.get("/api/me/readers")).json() == []
