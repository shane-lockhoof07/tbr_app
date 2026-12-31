"""Books somebody already owns: their own files, sent from the app.

A file arrives in pieces, so a phone that loses its connection continues where
it stopped, and no proxy on the way sees a large request. Everything for one
book waits in its staging folder:

    .staging/book-12-.../upload.json    the names and sizes that were announced
    .staging/book-12-.../in-0           the first file, as far as it has arrived
    .staging/book-12-.../out/           what goes into the library

Nothing here removes copy protection. Protected files are recognised and
refused, because the reading apps couldn't open them.
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
import zipfile
from pathlib import Path, PurePosixPath

from app.models.library import ItemKind, LibraryItem
from app.services.library import LibraryError, files

PREFIX = "own-"
CHUNK = 8 * 1024 * 1024
MAX_FILES = 500
MAX_BYTES = {
    ItemKind.ebook.value: 500 * 1024 * 1024,
    ItemKind.audiobook.value: 8 * 1024**3,
}
AUDIO = {".mp3", ".m4b", ".m4a"}
COVERS = {".jpg", ".jpeg", ".png"}
MAX_COVER = 20 * 1024 * 1024
ACCEPTED = {ItemKind.ebook.value: {".epub", ".zip"}, ItemKind.audiobook.value: AUDIO | {".zip"}}
_PROTECTED = {
    ".aax": "Audible", ".aaxc": "Audible", ".aa": "Audible", ".acsm": "Adobe",
    ".azw": "Amazon", ".azw3": "Amazon", ".azw8": "Amazon", ".kfx": "Amazon", ".m4p": "Apple",
}
# The one thing in encryption.xml that is not copy protection: scrambled fonts.
_FONTS = {"http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC"}


def is_own(source_id: str) -> bool:
    return source_id.startswith(PREFIX)


def new_id() -> str:
    return PREFIX + secrets.token_hex(6)


def _suffix(name: str) -> str:
    return PurePosixPath(name.replace("\\", "/")).suffix.lower()


def protected(maker: str) -> LibraryError:
    return LibraryError(f"That file is copy-protected by {maker}, so only their own app can open it")


def check_names(kind: str, listed: list[dict]) -> None:
    """What can be told before anything is sent."""
    if len(listed) > MAX_FILES:
        raise LibraryError(f"That is more than {MAX_FILES} files")
    for f in listed:
        suffix = _suffix(f["name"])
        if suffix in _PROTECTED:
            raise protected(_PROTECTED[suffix])
        if suffix not in ACCEPTED[kind]:
            wanted = "an EPUB" if kind == ItemKind.ebook.value else "MP3, M4B or M4A files"
            raise LibraryError(f"{f['name']} can't be used. This needs {wanted}, or a ZIP of them")
    if kind == ItemKind.ebook.value and len(listed) != 1:
        raise LibraryError("Choose one e-book file")
    if sum(f["size"] for f in listed) > MAX_BYTES[kind]:
        raise LibraryError(f"That is more than {MAX_BYTES[kind] / 1024**3:.1f} GB")


# --------------------------------------------------------------- arriving --
def folder(item: LibraryItem) -> Path:
    """Where one book waits, the same on every try. SQLite gives the number of a
    removed item out again, so when it was added is part of the name: otherwise
    a new book could start among the files of a removed one."""
    return files.root() / ".staging" / f"book-{item.id}-{item.created_at:%Y%m%d%H%M%S%f}"


def begin(work: Path, listed: list[dict]) -> None:
    files.need_folder()
    # A ZIP is unpacked beside itself before it goes.
    size = sum(f["size"] * (2 if _suffix(f["name"]) == ".zip" else 1) for f in listed)
    files.need_space(size)
    work.mkdir()
    (work / "upload.json").write_text(json.dumps(listed), "utf-8")


def announced(work: Path) -> list[dict]:
    try:
        return json.loads((work / "upload.json").read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise LibraryError("That upload is gone. Please send it again") from exc


def received(work: Path, count: int) -> list[int]:
    """How much of each file is here."""
    paths = [work / f"in-{n}" for n in range(count)]
    return [p.stat().st_size if p.is_file() else 0 for p in paths]


def write(work: Path, number: int, offset: int, data: bytes) -> list[int] | None:
    """Add a piece. None if it isn't the next one: the sender should look at
    received() and go on from there."""
    listed = announced(work)
    if number >= len(listed):
        raise LibraryError("There is no such file in that upload")
    have = received(work, len(listed))
    if offset != have[number]:
        return None
    if offset + len(data) > listed[number]["size"]:
        raise LibraryError("That file is larger than announced")
    files.need_space(len(data))
    try:
        with open(work / f"in-{number}", "ab") as f:
            f.write(data)
    except OSError as exc:
        raise LibraryError("The library folder can't be written to right now") from exc
    have[number] += len(data)
    return have


def complete(work: Path) -> bool:
    listed = announced(work)
    return received(work, len(listed)) == [f["size"] for f in listed]


# --------------------------------------------------------------- checking --
def _natural(name: str) -> list:
    """"CD2/9.mp3" before "CD10/1.mp3"."""
    return [(0, int(p), "") if p.isdecimal() else (1, 0, p) for p in re.split(r"(\d+)", name.lower()) if p]


def _check_audio(path: Path, suffix: str) -> None:
    with open(path, "rb") as f:
        head = f.read(64)
    if head[4:8] == b"ftyp":
        if b"aax" in head[8:]:
            raise protected("Audible")
        if b"M4P " in head[8:]:
            raise protected("Apple")
        good = suffix != ".mp3"
    else:
        mp3 = head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0)
        good = suffix == ".mp3" and mp3
    if not good:
        raise LibraryError(f"{path.name} is not a readable audio file")


def _check_epub_protection(path: Path) -> None:
    with files.open_zip(path) as z:
        names = set(z.namelist())
        if "META-INF/encryption.xml" not in names:
            return
        root = files.read_index(z, "META-INF/encryption.xml")
        methods = {
            e.get("Algorithm") for e in root.iter() if e.tag.rsplit("}", 1)[-1] == "EncryptionMethod"
        }
    if methods - _FONTS:
        raise protected("the shop it came from")


def _unpack(z: zipfile.ZipFile, info: zipfile.ZipInfo, target: Path) -> None:
    """No more than the ZIP's own list says, whatever is really in there."""
    left = info.file_size
    with z.open(info) as src, open(target, "wb") as dst:
        while piece := src.read(1024 * 1024):
            left -= len(piece)
            if left < 0:
                raise LibraryError("That ZIP file is damaged")
            dst.write(piece)


def _wanted(z: zipfile.ZipFile, suffixes: set[str]) -> list[zipfile.ZipInfo]:
    """Real files of these kinds, not a Mac's hidden "._" twins."""
    out = [
        i for i in z.infolist()
        if not i.is_dir() and _suffix(i.filename) in suffixes
        and "__MACOSX" not in i.filename and not PurePosixPath(i.filename).name.startswith("._")
    ]
    if any(i.flag_bits & 1 for i in out):
        raise LibraryError("That ZIP file has a password")
    return out


def _room(kind: str, infos: list[zipfile.ZipInfo]) -> None:
    size = sum(i.file_size for i in infos)
    if len(infos) > MAX_FILES or size > MAX_BYTES[kind]:
        raise LibraryError("There is too much in that ZIP file")
    files.need_space(size)


def _prepare_ebook(work: Path, out: Path, listed: list[dict], title: str) -> str | None:
    source, target = work / "in-0", out / f"{files.safe_name(title)}.epub"
    if _suffix(listed[0]["name"]) == ".zip":
        with files.open_zip(source) as z:
            found = _wanted(z, {".epub"})
            if len(found) != 1:
                raise LibraryError(
                    "There is no EPUB in that ZIP file" if not found
                    else "There are several EPUBs in that ZIP file. Send just the one for this book"
                )
            _room(ItemKind.ebook.value, found)
            _unpack(z, found[0], target)
        source = target
    _check_epub_protection(source)
    warning = files.check_epub(source, own=True)
    if source != target:
        source.rename(target)
    return warning


def _prepare_audiobook(work: Path, out: Path, listed: list[dict]) -> None:
    # (its name, with the folder inside a ZIP; where it is)
    tracks: list[tuple[str, Path]] = []
    unpacked = work / "unpacked"
    shutil.rmtree(unpacked, ignore_errors=True)
    unpacked.mkdir()
    cover = None
    for n, f in enumerate(listed):
        source = work / f"in-{n}"
        if _suffix(f["name"]) != ".zip":
            tracks.append((f["name"], source))
            continue
        with files.open_zip(source) as z:
            infos = _wanted(z, AUDIO)
            covers = _wanted(z, COVERS)
            covers = sorted(covers, key=lambda i: ("cover" not in i.filename.lower(), i.filename))[:1]
            covers = [i for i in covers if i.file_size < MAX_COVER]
            if not infos:
                raise LibraryError("There are no MP3, M4B or M4A files in that ZIP file")
            _room(ItemKind.audiobook.value, infos + covers)
            for i, info in enumerate(infos):
                target = unpacked / f"{n}-{i}"
                _unpack(z, info, target)
                tracks.append((f"{f['name']}/{info.filename}" if len(listed) > 1 else info.filename, target))
            for info in covers:
                cover = out / f"cover{_suffix(info.filename)}"
                _unpack(z, info, cover)
    tracks.sort(key=lambda t: _natural(t[0]))
    for i, (name, source) in enumerate(tracks, 1):
        try:
            _check_audio(source, _suffix(name))
        except LibraryError as exc:
            raise LibraryError(str(exc).replace(source.name, PurePosixPath(name).name)) from exc
        stem = files.safe_name(PurePosixPath(name.replace("\\", "/")).stem, 60)
        number = f"{i:03d} " if len(tracks) > 1 else ""
        source.rename(out / f"{number}{stem}{_suffix(name)}")


def prepare(work: Path, kind: str, title: str) -> tuple[Path, str | None]:
    """Check what was sent and lay it out as it will be in the library.
    Returns that folder, and a warning if there is one."""
    listed = announced(work)
    if not complete(work):
        raise LibraryError("Not all of it arrived. Please send it again")
    out = work / "out"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir()
    try:
        if kind == ItemKind.ebook.value:
            return out, _prepare_ebook(work, out, listed, title)
        _prepare_audiobook(work, out, listed)
        return out, None
    except (zipfile.BadZipFile, NotImplementedError, EOFError) as exc:
        raise LibraryError("That file is damaged, or not what its name says") from exc


def discard(work: Path) -> None:
    shutil.rmtree(work, ignore_errors=True)
