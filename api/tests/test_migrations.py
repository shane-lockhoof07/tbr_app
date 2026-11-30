"""The Alembic chain must build exactly the schema the models describe.

Compares what `alembic upgrade head` creates with what `create_all` creates:
same tables, same columns (name, type, nullability, default), same indexes
(including their SQL, so expression and partial indexes are checked too).
Catches a model change that was never given a migration, and vice versa.
"""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine

API_DIR = Path(__file__).resolve().parents[1]


def schema(path: Path) -> dict:
    con = sqlite3.connect(path)
    out = {}
    tables = [
        r[0]
        for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version'"
        )
    ]
    for t in tables:
        cols = {
            r[1]: (r[2].upper(), bool(r[3]), r[4], bool(r[5]))
            for r in con.execute(f"PRAGMA table_info({t})")
        }
        fks = sorted(tuple(r[2:5]) for r in con.execute(f"PRAGMA foreign_key_list({t})"))
        out[t] = {"columns": cols, "fks": fks}
    out["_triggers"] = sorted(
        name for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='trigger'")
    )
    out["_indexes"] = {
        name: " ".join(sql.replace('"', "").split())
        for name, sql in con.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"
        )
    }
    con.close()
    return out


def test_migrations_match_models(tmp_path):
    from app.db import Base
    import app.models  # noqa: F401

    migrated = tmp_path / "migrated.db"
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=API_DIR,
        env={**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{migrated.as_posix()}"},
        check=True,
        capture_output=True,
    )

    modelled = tmp_path / "modelled.db"
    eng = create_engine(f"sqlite:///{modelled.as_posix()}")
    Base.metadata.create_all(eng)
    eng.dispose()

    assert schema(migrated) == schema(modelled)
