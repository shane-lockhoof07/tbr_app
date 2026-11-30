"""Database engine and session setup.

The app stores everything in one SQLite file. Three choices here matter:

- **WAL journal**: readers never block the writer and vice versa, so the UI
  stays responsive while the ingestion poller writes.
- **BEGIN IMMEDIATE**: every transaction takes the write lock up front.
  SQLite's default (deferred) transactions start as readers and upgrade on the
  first write. In WAL mode that upgrade fails *immediately* with
  SQLITE_BUSY_SNAPSHOT if another connection committed in between, and
  busy_timeout does not help. Taking the lock at BEGIN turns that into an
  ordinary wait. The cost is that transactions are serialized, which is fine
  at this scale, *provided no transaction stays open across network I/O*.
  Code that calls Immich, Open Library or a model does it outside a
  transaction (see services/ingest.py).
- **foreign_keys=ON**: SQLite ignores FOREIGN KEY constraints unless told not to.
"""

from collections.abc import AsyncGenerator
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA synchronous=NORMAL",
    "PRAGMA foreign_keys=ON",
    "PRAGMA busy_timeout=5000",
)


def make_engine(url: str) -> AsyncEngine:
    parsed = make_url(url)
    if not parsed.drivername.startswith("sqlite"):
        raise ValueError(f"only SQLite is supported, got {parsed.drivername!r}")

    if parsed.database and parsed.database != ":memory:":
        Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)

    engine = create_async_engine(url, echo=False)

    @event.listens_for(engine.sync_engine, "connect")
    def _on_connect(dbapi_conn, _record):
        # Stop the driver issuing its own BEGIN; the "begin" hook below does it.
        dbapi_conn.isolation_level = None
        cur = dbapi_conn.cursor()
        for pragma in PRAGMAS:
            cur.execute(pragma)
        cur.close()

    @event.listens_for(engine.sync_engine, "begin")
    def _on_begin(conn):
        conn.exec_driver_sql("BEGIN IMMEDIATE")

    return engine


engine = make_engine(settings.database_url)

SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with SessionLocal() as session:
        yield session
