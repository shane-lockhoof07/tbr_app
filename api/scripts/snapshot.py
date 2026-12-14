"""Copy the database while the app runs.

    python -m scripts.snapshot DIR

Writes DIR/tbr-<date>.db and keeps the newest 14. With BACKUP_TAG=pre-v1.2.0
(a copy before an update) it is tbr-pre-v1.2.0-<time>.db, and the newest 5 of
those stay: the two kinds never push each other out. It never migrates.
"""

import os
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy.engine import make_url

from app.config import settings

KEEP, KEEP_PRE_UPDATE = 14, 5
DAILY = re.compile(r"tbr-\d{4}-\d{2}-\d{2}\.db")
PRE = re.compile(r"tbr-pre-.+\.db")


def take(source: Path, into: Path, tag: str = "", now: datetime | None = None) -> Path:
    now = now or datetime.now()
    if tag and not re.fullmatch(r"pre-[A-Za-z0-9.-]+", tag):
        raise ValueError(f"bad BACKUP_TAG {tag!r}")
    name = f"tbr-{tag}-{now:%Y%m%dT%H%M%S}.db" if tag else f"tbr-{now:%Y-%m-%d}.db"
    if not source.is_file():  # connecting would make an empty one
        raise FileNotFoundError(f"no database at {source}")
    final, partial = into / name, into / (name + ".partial")
    partial.unlink(missing_ok=True)
    src = sqlite3.connect(source, timeout=30)
    try:
        # Fails on a file that isn't this app's database.
        src.execute("SELECT version_num FROM alembic_version").fetchone()
        os.close(os.open(partial, os.O_CREAT | os.O_WRONLY, 0o600))
        dst = sqlite3.connect(partial)
        try:
            src.backup(dst)
            # One plain file, without WAL companions beside it.
            dst.execute("PRAGMA journal_mode=DELETE")
            result = dst.execute("PRAGMA quick_check").fetchone()[0]
        finally:
            dst.close()
    finally:
        src.close()
    if result != "ok":
        partial.unlink()
        raise RuntimeError(f"the copy is damaged: {result}")
    partial.replace(final)

    kind, keep = (PRE, KEEP_PRE_UPDATE) if tag else (DAILY, KEEP)
    copies = sorted(
        (p for p in into.iterdir() if kind.fullmatch(p.name)),
        key=lambda p: (p.stat().st_mtime if tag else 0, p.name), reverse=True,
    )
    for old in copies[keep:]:
        old.unlink()
    return final


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: snapshot DIR")
    try:
        print("wrote", take(Path(make_url(settings.database_url).database), Path(sys.argv[1]), os.environ.get("BACKUP_TAG", "")))
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        sys.exit(f"snapshot failed: {exc}")
