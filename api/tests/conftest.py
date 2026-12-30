"""Shared fixtures.

Each test gets its own SQLite file, so tests never depend on each other's rows.

Users: `admin`, two members (`alice`, `bob`) and a `viewer` (vic). Each has a
matching signed-in HTTP client: `admin_client`, `client` (alice — what the
plain book tests use), `bob_client`, `viewer_client`. `anon` is signed out.
Clients send the CSRF header by default, like the real frontend does.
"""

import asyncio
import os

# Keep the app's import-time engine away from any real database file.
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
# A throwaway master key, generated per test run. Never a real one.
import base64 as _b64

os.environ["TBR_MASTER_KEYS"] = "1:" + _b64.b64encode(os.urandom(32)).decode()
os.environ["INGEST_ENABLED"] = "false"
os.environ["JOBS_ENABLED"] = "false"

import secrets
from datetime import datetime, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

CSRF = {"X-Requested-With": "tbr"}
PASSWORD = "correct-horse-battery"


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    from app.auth import ratelimit

    from app import main

    for window in (ratelimit.attempts_by_ip, ratelimit.failed_by_username, main._demo_all, main._demo_writes):
        window.clear()
    yield


@pytest.fixture
async def engine(tmp_path):
    """A fresh SQLite file per test, built exactly as production builds it."""
    from app.db import Base, make_engine
    import app.models  # noqa: F401  (registers tables)

    eng = make_engine(f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}")
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield eng
    await eng.dispose()


@pytest.fixture
async def session_factory(engine, monkeypatch, tmp_path):
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    # Code that opens its own sessions (background work, the AI router)
    # must use the test database too.
    from app.services import ingest, jobs, refine
    from app.services.ai import router

    monkeypatch.setattr(router, "sessionmaker", factory)
    monkeypatch.setattr(ingest, "SessionLocal", factory)
    monkeypatch.setattr(jobs, "sessionmaker", factory)
    monkeypatch.setattr(refine, "sessionmaker", factory)
    from app.services import library

    monkeypatch.setattr(library, "sessionmaker", factory)
    from app.config import settings

    monkeypatch.setattr(settings, "upload_dir", str(tmp_path / "uploads"))
    # A lock belongs to the event loop that waited on it, and each test has its own.
    monkeypatch.setattr(ingest, "_reading_uploads", asyncio.Lock())
    yield factory
    # Nothing may still be reading a photo when the database goes away.
    await asyncio.gather(*ingest._upload_tasks)


@pytest.fixture
def app(session_factory):
    from app.db import get_session
    from app.main import app as fastapi_app

    async def _session():
        async with session_factory() as s:
            yield s

    fastapi_app.dependency_overrides[get_session] = _session
    yield fastapi_app
    fastapi_app.dependency_overrides.clear()


# One hash, reused: argon2 is deliberately slow, and every test makes users.
_HASH = None


def password_hash():
    global _HASH
    if _HASH is None:
        from app.auth.passwords import hash_password

        _HASH = hash_password(PASSWORD)
    return _HASH


@pytest.fixture
async def users(session_factory):
    from app.models.user import User

    made = {}
    async with session_factory() as s:
        for username, role in [
            ("admin", "admin"),
            ("alice", "member"),
            ("bob", "member"),
            ("vic", "viewer"),
        ]:
            u = User(
                username=username,
                display_name=username.title(),
                role=role,
                password_hash=password_hash(),
            )
            s.add(u)
            made[username] = u
        await s.commit()
    return made


async def sign_in(session_factory, client: AsyncClient, user) -> None:
    """Give a client a valid session for `user`, without the slow login call."""
    from app.auth import sessions
    from app.models.user import UserSession

    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    async with session_factory() as s:
        s.add(
            UserSession(
                token_hash=sessions.hash_token(token),
                user_id=user.id,
                created_at=now,
                last_seen_at=now,
                expires_at=now + timedelta(days=30),
            )
        )
        await s.commit()
    client.cookies.set(sessions.COOKIE_NAME, token)


@pytest.fixture
async def make_client(app, session_factory):
    made = []

    async def factory(user=None, *, csrf=True):
        c = AsyncClient(
            transport=ASGITransport(app=app),
            base_url="https://test",
            headers=CSRF if csrf else {},
        )
        made.append(c)
        if user is not None:
            await sign_in(session_factory, c, user)
        return c

    yield factory
    for c in made:
        await c.aclose()


@pytest.fixture
async def anon(make_client):
    return await make_client()


@pytest.fixture
async def client(make_client, users):
    return await make_client(users["alice"])


@pytest.fixture
async def admin_client(make_client, users):
    return await make_client(users["admin"])


@pytest.fixture
async def bob_client(make_client, users):
    return await make_client(users["bob"])


@pytest.fixture
async def viewer_client(make_client, users):
    return await make_client(users["vic"])
