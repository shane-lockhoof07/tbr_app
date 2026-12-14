"""Copies of the database, and running on one that a newer version changed."""

import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from scripts.snapshot import KEEP, KEEP_PRE_UPDATE, take

API_DIR = Path(__file__).resolve().parents[1]


def migrate(db: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "app.migrate"], cwd=API_DIR, capture_output=True, text=True,
        env={**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db.as_posix()}"},
    )


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "tbr.db"
    done = migrate(path)
    assert done.returncode == 0, done.stderr
    return path


def revision(db: Path, new: str | None = None) -> str:
    con = sqlite3.connect(db)
    if new:
        con.execute("UPDATE alembic_version SET version_num = ?", (new,))
        con.commit()
    out = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    con.close()
    return out


def test_a_newer_database_is_left_alone(db):
    before = revision(db)
    assert migrate(db).returncode == 0 and revision(db) == before
    revision(db, "9999_from_the_future")
    done = migrate(db)
    assert done.returncode == 0, done.stderr
    assert "newer version" in done.stderr and revision(db) == "9999_from_the_future"
    # Anything else unknown is a mistake, not a newer version.
    revision(db, "0003_something_else")
    assert migrate(db).returncode != 0


def test_copies_and_what_stays(db, tmp_path):
    out = tmp_path / "copies"
    out.mkdir()
    now = datetime(2026, 1, 1, 3)
    for day in range(KEEP + 3):
        take(db, out, now=now + timedelta(days=day))
    for n in range(KEEP_PRE_UPDATE + 2):
        p = take(db, out, f"pre-v1.{n + 8}.0", now + timedelta(minutes=n))
        os.utime(p, (1_000_000 + n, 1_000_000 + n))
    take(db, out, now=now + timedelta(days=KEEP + 3))
    names = sorted(p.name for p in out.iterdir())
    pre = [n for n in names if n.startswith("tbr-pre-")]
    assert len(pre) == KEEP_PRE_UPDATE and len(names) == KEEP + KEEP_PRE_UPDATE
    assert not any(n.startswith(("tbr-pre-v1.8.0-", "tbr-pre-v1.9.0-")) for n in pre)
    assert "tbr-2026-01-01.db" not in names
    assert revision(out / pre[0]) == revision(db)


def test_refuses_what_it_should_not_copy(db, tmp_path):
    for tag in ("v1", "pre-../x", "pre-"):
        with pytest.raises(ValueError):
            take(db, tmp_path, tag)
    with pytest.raises(FileNotFoundError):
        take(tmp_path / "missing.db", tmp_path)
    (tmp_path / "other.db").touch()
    with pytest.raises(sqlite3.OperationalError):
        take(tmp_path / "other.db", tmp_path)
    assert not (tmp_path / "missing.db").exists()
