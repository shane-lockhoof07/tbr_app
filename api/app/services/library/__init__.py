"""Free e-books and audiobooks for the books on the shelf.

    matching.py   is this catalogue entry that book?
    catalog.py    Project Gutenberg's catalogue, refreshed weekly
    librivox.py   LibriVox recordings, with ratings from the Internet Archive
    files.py      the library folder: paths, checks, samples, removal
    fetch.py      downloading, into a staging folder first
    own.py        files somebody already owns, sent from the app
    readers.py    Kavita and Audiobookshelf
    shelf.py      what was found for a book, and what it means for the shelf
    worker.py     the background loops

Off unless LIBRARY_DIR is set.
"""

from app.config import settings
from app.db import SessionLocal

# Everything here opens its own sessions through this one name, so tests can
# swap it in one place.
sessionmaker = SessionLocal


class LibraryError(Exception):
    """Something a person should be told, in words meant for them."""


def enabled() -> bool:
    return bool(settings.library_dir) and not settings.demo
