"""Photos added in the app itself, rather than through an Immich album.

An uploaded photo becomes a row in `immich_assets` like any screenshot, with
`album_id` set to ALBUM_ID, so reading it, the overnight pass, the review flow
and the training labels all work on it unchanged. The one difference is where
the image lives: here, in a directory beside the database, instead of in
Immich.

What is kept is the re-encoded copy a model reads (images.prepare), not the
original: it is a fraction of the size, and it carries no location or other
metadata out of the photo. The nightly database copy does not include it; a
lost photo costs the "show the screenshot" button, never a book.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import uuid
from pathlib import Path

from sqlalchemy.engine import make_url

from app.config import settings
from app.models.book import ImmichAsset

ALBUM_ID = "upload"
SOURCE = "upload"  # books.source
MAX_BYTES = 20 * 1024 * 1024

# What went wrong, as something the person can act on.
FAILURES = {
    "not_configured": "No AI model is set up to read photos yet. An admin can add one under Administration › AI.",
    "spend_limit": "Your AI limit for this month is used up. An admin can raise it.",
    "refused": "The model declined to read that photo.",
    "queue_busy": "The local AI is busy or still waking up. Try again in a few minutes.",
}


def failure_message(error_class: str | None) -> str:
    return FAILURES.get(error_class, "The photo couldn't be read. Try again, or check the AI settings.")


def is_upload(record: ImmichAsset | None) -> bool:
    return record is not None and record.album_id == ALBUM_ID


def asset_id(owner_id: uuid.UUID, original: bytes) -> str:
    """The same photo from the same person always gets the same id, so sending
    it twice finds the first one instead of adding another."""
    return str(uuid.uuid5(owner_id, hashlib.sha256(original).hexdigest()))


def _path(asset: str) -> Path:
    # Parsing it also means nothing but a UUID can ever reach the file system.
    name = f"{uuid.UUID(asset)}.jpg"
    root = settings.upload_dir or Path(make_url(settings.database_url).database).parent / "uploads"
    return Path(root) / name


def save(asset: str, image: bytes) -> None:
    """Write it whole or not at all."""
    path = _path(asset)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, partial = tempfile.mkstemp(dir=path.parent, prefix=".upload-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(image)
        os.replace(partial, path)
    except BaseException:
        Path(partial).unlink(missing_ok=True)
        raise


def load(asset: str) -> bytes:
    """Raises FileNotFoundError if it is gone."""
    return _path(asset).read_bytes()


def remove(asset: str) -> None:
    _path(asset).unlink(missing_ok=True)
