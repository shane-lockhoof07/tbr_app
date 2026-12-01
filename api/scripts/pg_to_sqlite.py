"""One-off move of the TBR data from Postgres to a new SQLite file.

    python -m scripts.pg_to_sqlite --pg-url postgresql://user:pass@host/tbr_app \
        --sqlite /data/tbr.db

What it does, in order:

1. Refuses to run if the Postgres schema is not the last Postgres-era revision
   (9d310b15ce32), or if the SQLite file already exists. Pass --force to
   overwrite a previous *trial* run.
2. Builds the SQLite schema at `0001_baseline` (the SQLite twin of that last
   Postgres revision), so the result is a normal, migratable database. The
   later migrations (accounts, AI settings, ...) run when the new API starts,
   exactly as they would on any older database.
3. Copies every row of `books` and `immich_assets` through the app's own table
   definitions, so types are converted exactly as the app converts them.
4. Reads every row back out of SQLite and compares it, field by field, with
   the Postgres original. Any difference fails the run (exit 1).

Postgres is only read. Nothing there is changed, which is what makes the
rollback "point the old deployment back at it".
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1]
EXPECTED_PG_REVISION = "9d310b15ce32"
TABLES = ("books", "immich_assets")


def canonical(value):
    """A comparable form that ignores representation, not content."""
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return [canonical(v) for v in value]
    if isinstance(value, dict):
        return {k: canonical(v) for k, v in sorted(value.items())}
    return value


async def connect_with_retry(pg_url: str, *, attempts: int = 20, delay: float = 3.0):
    """Connect, retrying for about a minute.

    In Kubernetes a brand-new pod can be refused (or unable to resolve DNS) for
    the first few seconds, until the NetworkPolicy controller has added its
    address to the allow rules. A one-shot job connects immediately, so without
    this it fails every time.
    """
    import asyncpg

    for attempt in range(1, attempts + 1):
        try:
            return await asyncpg.connect(pg_url)
        except (OSError, asyncio.TimeoutError) as exc:
            if attempt == attempts:
                raise
            print(f"Postgres not reachable yet ({type(exc).__name__}); retry {attempt}/{attempts - 1}")
            await asyncio.sleep(delay)


async def read_postgres(pg_url: str) -> tuple[str, dict[str, list[dict]]]:
    conn = await connect_with_retry(pg_url)
    try:
        revision = await conn.fetchval("SELECT version_num FROM alembic_version")
        data = {}
        for table in TABLES:
            rows = await conn.fetch(f"SELECT * FROM {table}")  # noqa: S608 (fixed names)
            out = []
            for r in rows:
                row = dict(r)
                # asyncpg hands JSONB back as text.
                if isinstance(row.get("raw_response"), str):
                    row["raw_response"] = json.loads(row["raw_response"])
                out.append(row)
            data[table] = out
        return revision, data
    finally:
        await conn.close()


BASELINE = "0001_baseline"


async def baseline_tables(engine) -> dict:
    """The app's own table definitions (so values convert exactly as the app
    converts them), trimmed to the columns the baseline schema has. The full
    current models have columns that only later migrations add."""
    from sqlalchemy import MetaData, Table, text

    from app.models.book import Book, ImmichAsset

    out, meta = {}, MetaData()
    async with engine.connect() as conn:
        for name, model in (("books", Book.__table__), ("immich_assets", ImmichAsset.__table__)):
            present = {r[1] for r in await conn.execute(text(f"PRAGMA table_info({name})"))}
            out[name] = Table(name, meta, *[c._copy() for c in model.c if c.name in present])
    return out


async def write_sqlite(sqlite_path: Path, data: dict[str, list[dict]]) -> None:
    from sqlalchemy import insert

    from app.db import make_engine
    from app.text import normalize

    engine = make_engine(f"sqlite+aiosqlite:///{sqlite_path.as_posix()}")
    try:
        tables = await baseline_tables(engine)
        async with engine.begin() as conn:
            for name in TABLES:
                table = tables[name]
                rows = []
                for row in data[name]:
                    row = {k: v for k, v in row.items() if k in table.c}
                    if name == "books" and "title_norm" in table.c:
                        row["title_norm"] = normalize(row["title"])
                    rows.append(row)
                if rows:
                    await conn.execute(insert(table), rows)
    finally:
        await engine.dispose()


async def verify(sqlite_path: Path, data: dict[str, list[dict]]) -> list[str]:
    from sqlalchemy import select

    from app.db import make_engine

    keys = {"books": "id", "immich_assets": "asset_id"}
    problems: list[str] = []
    engine = make_engine(f"sqlite+aiosqlite:///{sqlite_path.as_posix()}")
    try:
        tables = await baseline_tables(engine)
        async with engine.connect() as conn:
            for name in TABLES:
                table, key = tables[name], keys[name]
                got = {
                    canonical(r[key]): dict(r)
                    for r in (await conn.execute(select(table))).mappings()
                }
                want = {canonical(r[key]): r for r in data[name]}
                if len(got) != len(want):
                    problems.append(f"{name}: {len(want)} rows in Postgres, {len(got)} in SQLite")
                for k, original in want.items():
                    copy = got.get(k)
                    if copy is None:
                        problems.append(f"{name} {k}: missing")
                        continue
                    for col, value in original.items():
                        if canonical(value) != canonical(copy.get(col)):
                            problems.append(
                                f"{name} {k}.{col}: {canonical(value)!r} != {canonical(copy.get(col))!r}"
                            )
    finally:
        await engine.dispose()
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--pg-url", required=True, help="postgresql://... (read only)")
    parser.add_argument("--sqlite", required=True, type=Path, help="new SQLite file")
    parser.add_argument("--force", action="store_true", help="replace an existing file")
    args = parser.parse_args()

    sqlite_path: Path = args.sqlite.resolve()
    pg_url = args.pg_url.replace("postgresql+asyncpg://", "postgresql://").split("?")[0]

    revision, data = asyncio.run(read_postgres(pg_url))
    if revision != EXPECTED_PG_REVISION:
        print(f"Postgres schema is at {revision}, expected {EXPECTED_PG_REVISION}. Stopping.")
        return 1

    if sqlite_path.exists():
        if not args.force:
            print(f"{sqlite_path} already exists. Stopping (use --force for a trial re-run).")
            return 1
        for suffix in ("", "-wal", "-shm"):
            Path(f"{sqlite_path}{suffix}").unlink(missing_ok=True)

    sqlite_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", BASELINE],
        cwd=API_DIR,
        env={**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{sqlite_path.as_posix()}"},
        check=True,
        capture_output=True,
    )

    asyncio.run(write_sqlite(sqlite_path, data))
    problems = asyncio.run(verify(sqlite_path, data))

    for name in TABLES:
        print(f"{name}: {len(data[name])} rows copied")
    if problems:
        print(f"\nFAILED: {len(problems)} differences")
        for p in problems[:50]:
            print("  " + p)
        return 1
    print("\nVerified: every row and every field matches Postgres.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
