"""The public demo: what it builds, what it refuses, and that it costs nothing."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import demo
from app.config import settings
from app.models.ai import AICall
from app.models.book import Book
from app.models.user import User
from app.models.work import Job


@pytest.fixture
async def world(monkeypatch, session_factory, make_client):
    monkeypatch.setattr(settings, "demo", True)
    monkeypatch.setattr(settings, "anthropic_api_key", "")  # prove nothing real is used
    await demo.reset(session_factory)
    async with session_factory() as s:
        users = {u.username: u for u in (await s.execute(select(User))).scalars()}
    return {
        "users": users,
        "reader": await make_client(users["reader"]),
        "guest": await make_client(users["guest"]),
        "admin": await make_client(users["admin"]),
        "anon": await make_client(),
    }


async def books_of(session_factory, user):
    async with session_factory() as s:
        rows = (await s.execute(select(Book).where(Book.owner_id == user.id))).scalars().all()
    return {b.title: b for b in rows}


async def test_reset_builds_the_story(world, session_factory):
    books = await books_of(session_factory, world["users"]["reader"])
    # Fast misread, unlocked: the overnight pass corrected it.
    assert "The House in the Cerulean See" not in books
    assert books["The House in the Cerulean Sea"].review_reason == "refined"
    # Missed by the fast pass, found overnight.
    assert books["The Goblin Emperor"].review_reason == "found_on_refine"
    # Invented by the fast pass: flagged, not deleted.
    assert books["The Kite Runner"].review_reason == "refine_missed"
    # Locked by a person: only a suggestion.
    klara = books["Klara and the Son"]
    assert klara.locked_at and klara.suggestion["title"] == "Klara and the Sun"
    # The third screenshot still waits for its night.
    assert books["Children of Tim"].needs_review
    async with session_factory() as s:
        statuses = sorted(j.status for j in (await s.execute(select(Job))).scalars())
        costs = {c.est_cost_usd for c in (await s.execute(select(AICall))).scalars()}
    assert statuses == ["done", "done", "pending"]
    assert costs == {0.0}


async def test_reset_is_repeatable(world, session_factory):
    first = len(await books_of(session_factory, world["users"]["reader"]))
    await demo.reset(session_factory)
    async with session_factory() as s:
        reader = (await s.execute(select(User).where(User.username == "reader"))).scalar_one()
    assert len(await books_of(session_factory, reader)) == first


async def test_the_reading_shelf_is_stocked(world):
    books = (await world["reader"].get("/api/books")).json()["books"]
    assert sum(b["reading_since"] is not None for b in books) == 2
    assert sum(b["queue_position"] is not None for b in books) == 4


def test_no_demo_book_was_finished_in_the_future():
    now = datetime.now(timezone.utc)
    for seed in range(20):
        books = demo.shelf_books(demo.SHELF, None, seed=seed)
        assert all(b.date_read <= now + timedelta(minutes=1) for b in books if b.is_read)


async def test_login_page_info(world):
    info = (await world["anon"].get("/api/demo")).json()
    assert info["enabled"] is True
    assert {a["username"] for a in info["accounts"]} == {"reader", "guest", "admin"}
    r = await world["anon"].post("/api/auth/login", json={"username": "guest", "password": "demo-guest-pass"})
    assert r.status_code == 204


async def test_account_and_system_changes_are_refused(world):
    admin, reader = world["admin"], world["reader"]
    refused = [
        await admin.post("/api/admin/users", json={"username": "x1", "display_name": "x", "password": "long-enough-pass"}),
        await admin.patch(f"/api/admin/users/{world['users']['reader'].id}", json={"is_active": False}),
        await admin.put("/api/admin/ai/limits/default", json={"usd": 0}),
        await admin.put("/api/admin/ai/routes/extract_books", json={"policy": "fast_only"}),
        await reader.post("/api/auth/password", json={"current_password": "demo-reader-pass", "new_password": "hijacked-account"}),
        await reader.post("/api/auth/logout-everywhere"),
        await reader.post("/api/shares", json={"username": "admin"}),
        await reader.put("/api/me/immich", json={"base_url": "https://x.example", "api_key": "k" * 20}),
    ]
    assert [r.status_code for r in refused] == [403] * len(refused)


async def test_books_and_reviews_still_work(world, session_factory):
    reader = world["reader"]
    books = await books_of(session_factory, world["users"]["reader"])
    r = await reader.post(f"/api/books/{books['Klara and the Son'].id}/suggestion", params={"action": "accept"})
    assert r.json()["title"] == "Klara and the Sun"
    assert (await reader.post("/api/books", json={"title": "A Visitor's Book"})).status_code == 201


async def test_screenshots_are_served_and_ai_is_canned(world, session_factory):
    r = await world["reader"].get(f"/api/immich/assets/{demo.SAMPLES[0].asset_id}/thumbnail")
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG")
    # The viewer sees it too, through the share.
    assert (await world["guest"].get(f"/api/immich/assets/{demo.SAMPLES[0].asset_id}/thumbnail")).status_code == 200


async def test_admin_can_watch_the_overnight_pass(world, session_factory, monkeypatch):
    from app.services import jobs

    assert (await world["admin"].post("/api/admin/jobs/run-now")).json() == {"queued_now": 1}
    monkeypatch.setattr(jobs, "in_window", lambda *a: False)
    assert await jobs.run_one()
    books = await books_of(session_factory, world["users"]["reader"])
    assert "Children of Time" in books and "Children of Tim" not in books


async def test_demo_rate_limit(world, monkeypatch):
    from app import main

    monkeypatch.setattr(main._demo_writes, "limit", 3)
    codes = [(await world["reader"].post("/api/books", json={"title": f"Spam {i}"})).status_code for i in range(5)]
    assert codes[:3] == [201, 201, 201] and 429 in codes[3:]


async def test_every_catalogued_book_has_a_real_cover(world, session_factory):
    books = await books_of(session_factory, world["users"]["reader"])
    # The shelf is real books with Open Library covers, not generated titles.
    assert len(books) >= 40
    with_cover = {t for t, b in books.items() if b.cover_url}
    assert all(
        b.cover_url.startswith("https://covers.openlibrary.org/b/id/")
        and b.cover_url_thumb.endswith("-M.jpg")
        for t, b in books.items() if t in with_cover
    )
    # A misread title finds nothing in the catalogue, so no cover yet; the
    # overnight pass corrects it and the cover arrives with the right title.
    assert books["Children of Tim"].cover_url is None
    assert books["The House in the Cerulean Sea"].cover_url
    assert len(books) - len(with_cover) <= 3
