"""Ingestion against the real database, with the network faked out.

The thing worth pinning down beyond "books get added": SQLite takes its write
lock at BEGIN, so no network call may happen while a transaction is open.
"""

import pytest

from app.models.book import Book, ImmichAsset
from app.services import extract, immich, immich_connections, ingest, metadata

CONN = immich.Connection(base_url="https://immich.example", api_key="k" * 16)
from sqlalchemy import select


@pytest.fixture
def fake_network(monkeypatch, session_factory):
    open_during_network: list[str] = []
    sessions = []

    def check(name):
        if any(s.in_transaction() for s in sessions):
            open_during_network.append(name)

    async def download_asset(conn, asset_id, client=None):
        check("download")
        return b"\x89PNG fake"

    async def extract_books(image, *, user_id, tier=None, job_id=None):
        check("extract")
        return extract.Extraction(
            kind="caption_text",
            text_content="two books",
            theme="fantasy",
            notes="",
            books=[
                extract.Candidate(title="Circe", author="Madeline Miller", confidence=0.95),
                extract.Candidate(title="Mystery Book", author=None, confidence=0.4),
            ],
        )

    async def resolve(title, author=None, *, theme=None, client=None):
        check("resolve")
        if title == "Circe":
            return {"title": "Circe", "authors": ["Madeline Miller"], "isbn13": "9780316556347"}, 0.95
        return None, 0.0

    monkeypatch.setattr(immich, "download_asset", download_asset)
    monkeypatch.setattr(extract, "extract_books", extract_books)
    monkeypatch.setattr(metadata, "resolve", resolve)
    return sessions, open_during_network


async def test_process_asset_adds_books_without_holding_locks(fake_network, session_factory, users):
    sessions, open_during_network = fake_network
    async with session_factory() as session:
        sessions.append(session)
        asset = immich.Asset(id="a1", original_file_name="x.png")
        status, added, dupes = await ingest.process_asset(session, users["alice"].id, asset, "album1", CONN)

    assert (status, added, dupes) == ("done", 2, 0)
    assert open_during_network == []

    async with session_factory() as session:
        books = {b.title: b for b in (await session.execute(select(Book))).scalars()}
        record = await session.get(ImmichAsset, "a1")
    assert books["Circe"].needs_review is False
    assert books["Mystery Book"].needs_review is True
    assert books["Mystery Book"].source == "immich"
    assert {b.owner_id for b in books.values()} == {users["alice"].id}
    assert record.owner_id == users["alice"].id
    assert record.raw_response["context"]["theme"] == "fantasy"


async def test_reprocessing_is_deduplicated(fake_network, session_factory, users):
    sessions, _ = fake_network
    async with session_factory() as session:
        sessions.append(session)
        asset = immich.Asset(id="a1", original_file_name="x.png")
        await ingest.process_asset(session, users["alice"].id, asset, "album1", CONN)
        status, added, dupes = await ingest.process_asset(session, users["alice"].id, asset, "album1", CONN)
    assert (added, dupes) == (0, 2)


async def test_env_connection_belongs_to_first_admin(session_factory, users, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "immich_base_url", "http://immich.lan:2283")
    monkeypatch.setattr(settings, "immich_api_key", "env-key-0123456789")
    async with session_factory() as session:
        conns = await immich_connections.all_enabled(session)
    assert [(c.owner_id, c.trusted) for c in conns] == [(users["admin"].id, True)]
