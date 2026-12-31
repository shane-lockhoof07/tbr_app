"""The library folder.

    <LIBRARY_DIR>/ebooks/Jane Austen/Pride and Prejudice [pg1342]/....epub
    <LIBRARY_DIR>/audiobooks/Jane Austen/Pride and Prejudice [some_id]/001 ....mp3
    <LIBRARY_DIR>/.staging/          downloads in progress, sample copies

Only this app writes here; the reader apps mount it read-only. A book appears
in its final folder whole, by a rename, or not at all.
"""

from __future__ import annotations

import posixpath
import re
import shutil
import threading
import unicodedata
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree
from xml.parsers import expat

from app.config import settings
from app.models.library import ItemKind
from app.services.library import LibraryError

FOLDERS = {ItemKind.ebook.value: "ebooks", ItemKind.audiobook.value: "audiobooks"}
_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
# What an EPUB may unpack to. The largest illustrated ones are about 100 MB.
MAX_UNPACKED = 1024 * 1024 * 1024
# Everything below keeps the memory needed to look at a book small, whatever is
# in it: a parsed page takes many times the room of the page itself.
MAX_PAGE = 5 * 1024 * 1024
MAX_PAGES = 64 * 1024 * 1024  # all of them together; a long novel is 2 MB
MAX_TAG = 256 * 1024
PIECE = 64 * 1024
MAX_INDEX = 2 * 1024 * 1024
MAX_LISTING = 4 * 1024 * 1024  # the ZIP's own list of files, enough for 30,000
MAX_SITES = 1000
# A sample looks no further than this for where the story starts.
SAMPLE_BLOCKS = 20_000
SAMPLE_LETTERS = 4_000_000
# One book at a time, or the limits above would count for each of them.
_reading = threading.Lock()
# Links these books are expected to have.
EXPECTED_SITES = (
    "gutenberg.org", "pglaf.org", "gutenberg.net", "ibiblio.org", "archive.org", "pgdp.net",
    "creativecommons.org", "wikipedia.org", "w3.org", "loc.gov", "hathitrust.org", "google.com", "upenn.edu",
)


def root() -> Path:
    if not settings.library_dir:
        raise LibraryError("The digital library is not set up on this server")
    return Path(settings.library_dir)


def staging() -> Path:
    path = root() / ".staging"
    path.mkdir(parents=True, exist_ok=True)
    return path


def prepare() -> None:
    staging()
    for folder in FOLDERS.values():
        (root() / folder).mkdir(parents=True, exist_ok=True)


def need_folder() -> None:
    """The disk may be missing, which must not look like an empty library."""
    try:
        prepare()
    except OSError as exc:
        raise LibraryError("The library folder can't be used right now. Is its disk connected?") from exc


def free_bytes() -> int:
    return shutil.disk_usage(root()).free


def need_space(size: int) -> None:
    spare = free_bytes() - int(settings.library_min_free_gb * 1024**3)
    if size > spare:
        raise LibraryError(
            f"Not enough room: this needs {size / 1024**3:.1f} GB, and only {max(spare, 0) / 1024**3:.1f} GB can be used"
        )


def safe_name(value: str, limit: int = 80) -> str:
    """A file or folder name that works on every system, FAT memory cards included."""
    value = _UNSAFE.sub(" ", unicodedata.normalize("NFC", value))
    value = " ".join(value.split())[:limit].strip(" .")
    return value or "Unknown"


def _plain_author(author: str) -> str:
    """"Austen, Jane, 1775-1817" -> "Jane Austen"."""
    author = re.sub(r"\([^)]*\)|\[[^\]]*\]", "", author)
    parts = [p.strip() for p in author.split(",") if p.strip() and not re.search(r"\d", p)]
    return f"{parts[1]} {parts[0]}" if len(parts) >= 2 else (parts[0] if parts else author.strip())


def folder_for(kind: str, source_id: str, title: str, authors: list[str]) -> str:
    """Relative to the library. The id in brackets keeps two editions apart."""
    author = safe_name(_plain_author(authors[0])) if authors else "Unknown"
    tag = f"pg{source_id}" if source_id.isdecimal() else source_id
    return posixpath.join(FOLDERS[kind], author, f"{safe_name(title)} [{tag}]")


def resolve(relative: str) -> Path:
    """The real path of a book's folder: always author/book inside one of the
    two folders, whatever the database says. Removal depends on this."""
    base = root().resolve()
    path = (base / relative).resolve()
    parts = path.relative_to(base).parts if path.is_relative_to(base) else ()
    if len(parts) != 3 or parts[0] not in FOLDERS.values():
        raise LibraryError(f"Not a book folder: {relative!r}")
    return path


def publish(work: Path, relative: str) -> int:
    """Move a finished download into place. Returns its size."""
    target = resolve(relative)
    # mkdtemp makes private folders; the reader apps run as other users.
    work.chmod(0o755)
    for f in work.iterdir():
        f.chmod(0o644)
    size = sum(f.stat().st_size for f in work.iterdir())
    target.parent.mkdir(parents=True, exist_ok=True)
    target.parent.chmod(0o755)
    if target.exists():  # left by an attempt that was cut off after the rename
        shutil.rmtree(target)
    work.rename(target)
    return size


def remove(relative: str) -> None:
    path = resolve(relative)
    if path.is_dir():
        # Out of the reader apps' sight in one step, then deleted.
        trash = staging() / f"removed-{path.name}"
        shutil.rmtree(trash, ignore_errors=True)
        path.rename(trash)
        shutil.rmtree(trash)
    try:
        path.parent.rmdir()  # the author, if this was their last book
    except OSError:
        pass


def epub_file(relative: str) -> Path:
    found = sorted(resolve(relative).glob("*.epub"))
    if not found:
        raise LibraryError("The file is missing from the library folder")
    return found[0]


# ------------------------------------------------------------------- EPUBs --
def open_zip(path: Path) -> zipfile.ZipFile:
    """Open a ZIP whose list of files is a reasonable size. ZipFile reads that
    list whole, and keeps far more in memory than it takes in the file."""
    with open(path, "rb") as f:
        # The same function ZipFile finds the list with, so both see the same one.
        end = zipfile._EndRecData(f)
    if end and end[zipfile._ECD_SIZE] > MAX_LISTING:
        raise LibraryError("There are too many files in that ZIP file")
    z = zipfile.ZipFile(path)
    # LZMA reserves as much memory as the file asks for. Nothing makes books with it.
    if any(i.compress_type == zipfile.ZIP_LZMA for i in z.infolist()):
        z.close()
        raise LibraryError("That file is compressed in a way this can't open")
    return z


def _read(z: zipfile.ZipFile, name: str, limit: int) -> bytes:
    if z.getinfo(name).file_size > limit:
        raise LibraryError("A page in that e-book is unreasonably large")
    return z.read(name)


def read_index(z: zipfile.ZipFile, name: str) -> ElementTree.Element:
    data = _read(z, name, MAX_INDEX)

    def refuse(*_):
        raise LibraryError("That e-book has an unusual index and was not opened")

    # Once over without keeping anything: a declared entity can unfold into far
    # more than the file holds.
    look = expat.ParserCreate()
    look.EntityDeclHandler = refuse
    try:
        look.Parse(data, True)
    except expat.ExpatError as exc:
        raise ElementTree.ParseError(str(exc)) from exc
    return ElementTree.fromstring(data)


def _spine(z: zipfile.ZipFile) -> list[str]:
    """The pages, in reading order."""
    ns = {"c": "urn:oasis:names:tc:opendocument:xmlns:container", "o": "http://www.idpf.org/2007/opf"}
    rootfile = read_index(z, "META-INF/container.xml").find(".//c:rootfile", ns)
    if rootfile is None:
        raise LibraryError("That is not a readable e-book")
    opf = rootfile.get("full-path") or ""
    package = read_index(z, opf)
    hrefs = {i.get("id"): i.get("href") or "" for i in package.iterfind(".//o:manifest/o:item", ns)}
    base, names = posixpath.dirname(opf), set(z.namelist())
    pages = []
    for ref in package.iterfind(".//o:spine/o:itemref", ns):
        name = posixpath.normpath(posixpath.join(base, unquote(hrefs.get(ref.get("idref"), ""))))
        if name in names:
            pages.append(name)
    if not pages:
        raise LibraryError("That e-book has no pages")
    return pages


class _Links(HTMLParser):
    """Every site a page links to (added to `sites`), and whether it has scripts."""

    def __init__(self, sites: set[str]):
        super().__init__(convert_charrefs=True)
        self.sites = sites
        self.scripts = False

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if not value or name not in ("href", "src", "action") or (name == "href" and tag == "link"):
                continue
            parts = urlsplit(value)
            if parts.scheme in ("http", "https") and parts.hostname and len(self.sites) < MAX_SITES:
                self.sites.add(parts.hostname.lower())
        if tag == "script":
            self.scripts = True


class _Page(HTMLParser):
    """The text blocks of a page, without Gutenberg's own header and footer."""

    BLOCKS = {"p", "h1", "h2", "h3", "h4", "li", "blockquote"}
    # Tables are nearly always the contents or a list of illustrations.
    NOT_PROSE = {"script", "style", "head", "table", "nav", "figcaption"}
    VOID = {"br", "hr", "img", "meta", "link", "input", "col", "area", "base", "source", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, str]] = []
        self._text: list[str] = []
        self._tag: str | None = None
        self._skip = 0  # how deep inside something that is not the book's text

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in self.VOID:
            if tag == "br":
                self._text.append(" ")
            return
        classes = (attrs.get("class") or "").split()
        if self._skip or tag in self.NOT_PROSE or "pg-boilerplate" in classes or "pagenum" in classes:
            self._skip += 1
        elif tag in self.BLOCKS:
            self._flush()
            self._tag = tag

    def handle_startendtag(self, tag, attrs):
        # <a id="x"/> in XHTML: opens and closes at once.
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if self._skip:
            self._skip -= 1
        elif tag in self.BLOCKS:
            self._flush()

    def handle_data(self, data):
        if not self._skip:
            self._text.append(data)

    def _flush(self):
        text = " ".join("".join(self._text).split())
        if text and len(self.blocks) < SAMPLE_BLOCKS:
            self.blocks.append((self._tag or "p", text))
        self._text, self._tag = [], None

    def close(self):
        super().close()
        self._flush()


# A picture written into the page itself. Of no interest here, and it can be large.
_INLINE = re.compile(r"data:[\w/+.-]+;base64,[^\"'<>]{1000,}")


def _parse(z: zipfile.ZipFile, name: str, page: HTMLParser) -> None:
    text = _read(z, name, MAX_PAGE).decode("utf-8", errors="replace")
    text = _INLINE.sub("data:", text)
    # In pieces: what the parser holds on to is then a tag that hasn't ended yet.
    # (It may wait for twice as much before it looks, so this is not exact.)
    for i in range(0, len(text), PIECE):
        page.feed(text[i : i + PIECE])
        if len(page.rawdata) > MAX_TAG:
            raise LibraryError("A page in that e-book is unreasonably large")
    page.close()


def check_epub(path: Path, *, own: bool = False) -> str | None:
    """Raise if it is broken; return a warning if it has scripts or links
    somewhere odd. A bought book links to its publisher, which isn't odd."""
    try:
        with _reading, open_zip(path) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                raise LibraryError("That e-book is unreasonably large")
            damaged = z.testzip()
            if damaged:
                raise LibraryError(f"That e-book is damaged ({damaged})")
            pages = set(_spine(z))
            if sum(z.getinfo(name).file_size for name in pages) > MAX_PAGES:
                raise LibraryError("That e-book is unreasonably large")
            sites: set[str] = set()
            scripts = False
            for name in pages:
                page = _Links(sites)
                _parse(z, name, page)
                scripts = scripts or page.scripts
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as exc:
        raise LibraryError("That is not a readable e-book") from exc
    odd = sorted(s for s in sites if not any(s == e or s.endswith("." + e) for e in EXPECTED_SITES))
    notes = []
    if odd and not own:
        more = f" and {len(odd) - 5} more" if len(odd) > 5 else ""
        notes.append(f"Links to {', '.join(odd[:5])}{more}")
    if scripts:
        notes.append("Contains scripts")
    return ". ".join(notes) or None


def sample_epub(path: Path, limit: int = 7000) -> list[dict]:
    """The opening pages: where the prose starts, not the title page or the
    table of contents."""
    blocks: list[tuple[str, str]] = []
    letters = 0
    try:
        with _reading, open_zip(path) as z:
            # Far enough to get past a long introduction.
            for name in _spine(z)[:12]:
                page = _Page()
                _parse(z, name, page)
                blocks += page.blocks[: SAMPLE_BLOCKS - len(blocks)]
                letters += sum(len(text) for _, text in page.blocks)
                if len(blocks) >= SAMPLE_BLOCKS or letters >= SAMPLE_LETTERS:
                    break
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as exc:
        raise LibraryError("That e-book could not be opened") from exc
    out, used = [], 0
    for tag, text in blocks[_prose_start(blocks) or 0 :]:
        out.append({"heading": tag.startswith("h"), "text": text[:3000]})
        used += len(text)
        if used > limit:
            break
    if not out:
        raise LibraryError("That e-book has no text to show")
    return out


# "Chapter 1. Loomings", "BOOK THE FIRST", "Letter 1"; a bare number only when
# nothing but punctuation follows it, or "I believe..." would count.
_FIRST = re.compile(
    r"^\W*(?:(?:chapter|letter|book|part|volume|canto|act|stave|scene)\s+(?:the\s+)?(?:1|i|one|first)\b"
    r"|(?:1|i|one)\s*(?:[.:\u2014-]|$))", re.I
)
_SENTENCE = re.compile(r"^\[Illustration|^.{12,}[.?!][\"\u201d\u2019']?$", re.S)
_LISTING = re.compile(r"^\W*(?:table of )?(?:contents|(?:list of )?illustrations)\W*$", re.I)
# Or at the end of a short line, after what an illustrated heading says.
_FIRST_LAST = re.compile(r"\bchapter\s+(?:1|i|one)\W*$", re.I)


def _prose_start(blocks: list[tuple[str, str]]) -> int | None:
    """Where the first chapter starts, or else the first run of real
    paragraphs, which may be a preface."""
    # Contents and lists of illustrations are often one long line of titles.
    blocks = [
        (tag, "" if i and _LISTING.match(blocks[i - 1][1]) and not tag.startswith("h") else text)
        for i, (tag, text) in enumerate(blocks)
    ]
    fallback = None
    for i, (tag, text) in enumerate(blocks):
        heading = tag.startswith("h") or len(text) < 60
        # (a list item is the table of contents)
        opens = (heading and _FIRST.match(text)) or (len(text) < 200 and _FIRST_LAST.search(text))
        if opens and tag != "li" and _is_prose(blocks[i + 1 : i + 9], 2, 250):
            return i
        if fallback is None and len(text) > 80 and not heading and _SENTENCE.search(text) and _is_prose(blocks[i : i + 8]):
            fallback = i
            # A story may open with a few short sentences before that.
            while fallback and i - fallback < 30 and _SENTENCE.search(blocks[fallback - 1][1]):
                fallback -= 1
            if fallback and blocks[fallback - 1][0].startswith("h"):
                fallback -= 1
    return fallback


def _is_prose(blocks: list[tuple[str, str]], paragraphs: int = 3, letters: int = 900) -> bool:
    """Enough running text. Less will do after a chapter heading: novels like
    to open with quick dialogue."""
    long = [len(t) for tag, t in blocks if not tag.startswith("h") and len(t) > 80]
    return len(long) >= paragraphs and sum(long) > letters
