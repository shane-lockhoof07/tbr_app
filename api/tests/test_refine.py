"""The job queue, the overnight refine pass, locking, and training labels."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.book import Book
from app.models.work import Extraction, Job, Label
from app.services import extract, immich, immich_connections, ingest, jobs, metadata, refine

ASSET = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
CONN = immich.Connection(base_url="https://immich.example", api_key="k" * 16)
UTC = timezone.utc


def reading(*books, tier="fast", model="claude-haiku-5-5"):
    return extract.Extraction(
        kind="caption_text", text_content="", theme="", notes="",
        books=[extract.Candidate(title=t, author=a, confidence=c) for t, a, c in books],
        model=model, tier=tier,
    )


@pytest.fixture
def network(monkeypatch):
    """Fake Immich, model and catalogue. Set `state.next` to the next reading."""

    class State:
        next = None
        calls = []

    async def download_asset(conn, asset_id, client=None):
        return b"\x89PNG fake"

    async def extract_books(image, *, user_id, tier=None, job_id=None):
        State.calls.append(tier)
        return State.next

    async def resolve(title, author=None, *, theme=None, client=None):
        # The catalogue knows every title, and finds it confidently.
        return {"title": title, "authors": [author] if author else []}, 0.95

    async def for_owner(session, owner_id):
        return immich_connections.OwnedConnection(owner_id, CONN, trusted=True)

    monkeypatch.setattr(immich, "download_asset", download_asset)
    monkeypatch.setattr(extract, "extract_books", extract_books)
    monkeypatch.setattr(metadata, "resolve", resolve)
    monkeypatch.setattr(immich_connections, "for_owner", for_owner)
    return State


async def ingest_fast(session_factory, owner, state, *books):
    state.next = reading(*books)
    async with session_factory() as s:
        await ingest.process_asset(s, owner.id, immich.Asset(id=ASSET, original_file_name="x"), "album", CONN)


async def shelf(session_factory, owner):
    async with session_factory() as s:
        rows = (await s.execute(select(Book).where(Book.owner_id == owner.id))).scalars().all()
    return {b.title: b for b in rows}


# --------------------------------------------------------------- the queue --
class TestQueue:
    def test_window_crossing_midnight(self):
        assert jobs.in_window(datetime(2026, 1, 1, 23, 30, tzinfo=UTC), "23:00-04:00", "UTC")
        assert jobs.in_window(datetime(2026, 1, 1, 3, 59, tzinfo=UTC), "23:00-04:00", "UTC")
        assert not jobs.in_window(datetime(2026, 1, 1, 12, 0, tzinfo=UTC), "23:00-04:00", "UTC")

    def test_window_is_local_time(self):
        # 07:30 UTC is 01:30 in Chicago (winter): inside 01:00-06:00 there.
        noon_utc = datetime(2026, 1, 15, 7, 30, tzinfo=UTC)
        assert jobs.in_window(noon_utc, "01:00-06:00", "America/Chicago")
        assert not jobs.in_window(noon_utc, "01:00-06:00", "UTC")

    async def test_daytime_jobs_wait_for_window_or_deadline(self, session_factory, users):
        now = jobs.utcnow() + timedelta(seconds=1)
        async with session_factory() as s:
            jobs.enqueue(s, "x", {}, user_id=users["alice"].id)
            await s.commit()
            assert await jobs.claim(s, now, window_open=False) is None
            assert await jobs.claim(s, now, window_open=True) is not None

    async def test_past_deadline_runs_anytime(self, session_factory, users):
        async with session_factory() as s:
            job = jobs.enqueue(s, "x", {}, user_id=users["alice"].id, deadline=timedelta(hours=-1))
            await s.commit()
            claimed = await jobs.claim(s, jobs.utcnow(), window_open=False)
        assert claimed.id == job.id and claimed.status == "running" and claimed.attempts == 1

    async def test_abandoned_lease_is_reclaimed(self, session_factory, users):
        async with session_factory() as s:
            jobs.enqueue(s, "x", {}, user_id=users["alice"].id)
            await s.commit()
            now = jobs.utcnow()
            first = await jobs.claim(s, now, window_open=True)
            assert await jobs.claim(s, now, window_open=True) is None  # leased
            again = await jobs.claim(s, now + jobs.LEASE + timedelta(seconds=1), window_open=True)
        assert again.id == first.id and again.attempts == 2

    async def test_failures_retry_then_stop(self, session_factory, users, monkeypatch):
        async def boom(job):
            raise RuntimeError("model down")

        monkeypatch.setitem(jobs.HANDLERS, "boom", boom)
        monkeypatch.setattr(jobs, "in_window", lambda *a: True)
        async with session_factory() as s:
            job = jobs.enqueue(s, "boom", {}, user_id=users["alice"].id)
            await s.commit()
        t = jobs.utcnow()
        for i in range(jobs.MAX_ATTEMPTS):
            assert await jobs.run_one(t + timedelta(hours=i + 1))
        async with session_factory() as s:
            job = await s.get(Job, job.id)
        assert (job.status, job.attempts) == ("failed", 3)
        assert "model down" in job.last_error

    async def test_retry_later_does_not_spend_an_attempt(self, session_factory, users, monkeypatch):
        async def wait(job):
            raise jobs.RetryLater("limit", timedelta(days=1))

        monkeypatch.setitem(jobs.HANDLERS, "wait", wait)
        monkeypatch.setattr(jobs, "in_window", lambda *a: True)
        async with session_factory() as s:
            job = jobs.enqueue(s, "wait", {}, user_id=users["alice"].id)
            await s.commit()
        await jobs.run_one()
        async with session_factory() as s:
            job = await s.get(Job, job.id)
        assert (job.status, job.attempts) == ("pending", 0)
        assert job.not_before > jobs.utcnow() + timedelta(hours=23)


# ---------------------------------------------------------- ingest + refine --
class TestFastThenRefine:
    async def test_fast_pass_saves_reading_links_books_and_queues_refine(self, session_factory, users, network):
        await ingest_fast(session_factory, users["alice"], network,
                          ("Circe", "Madeline Miller", 0.95), ("Blurry Title", "", 0.4))
        books = await shelf(session_factory, users["alice"])
        assert books["Circe"].candidate_index == 0 and not books["Circe"].needs_review
        assert books["Blurry Title"].review_reason == "low_confidence"
        async with session_factory() as s:
            ext = (await s.execute(select(Extraction))).scalar_one()
            job = (await s.execute(select(Job))).scalar_one()
        assert (ext.version, ext.tier, ext.prompt_version) == (1, "fast", extract.PROMPT_VERSION)
        assert ext.image_sha256 and books["Circe"].extraction_id == ext.id
        assert (job.kind, job.payload, job.user_id) == (refine.JOB_KIND, {"asset_id": ASSET}, users["alice"].id)

    async def test_strong_only_policy_queues_nothing(self, session_factory, users, network, monkeypatch):
        from app.models.ai import Policy
        from app.services.ai import router

        async def strong_only(route):
            return Policy.strong_only

        monkeypatch.setattr(router, "route_policy", strong_only)
        network.next = reading(("Circe", "", 0.9), tier="strong")
        async with session_factory() as s:
            await ingest.process_asset(s, users["alice"].id, immich.Asset(id=ASSET, original_file_name="x"), "a", CONN)
            assert (await s.execute(select(Job))).first() is None

    async def test_reconciliation(self, session_factory, users, network):
        alice = users["alice"]
        await ingest_fast(
            session_factory, alice, network,
            ("Circe", "Madeline Miller", 0.6),     # 0: agree; low confidence gets cleared
            ("Pirenesi", "Susanna Clarke", 0.9),    # 1: misread, unlocked -> updated
            ("The Hobit", "Tolkien", 0.9),          # 2: misread, but the person locked it
            ("Ghost Book", "", 0.8),                # 3: strong model doesn't see it
        )
        async with session_factory() as s:
            hobbit = (await s.execute(select(Book).where(Book.title == "The Hobit"))).scalar_one()
            hobbit.locked_at = datetime.now(UTC)
            await s.commit()

        network.next = reading(
            ("Circe", "Madeline Miller", 0.97),
            ("Piranesi", "Susanna Clarke", 0.95),
            ("The Hobbit", "J.R.R. Tolkien", 0.95),
            tier="strong", model="claude-sonnet-5-5",
        )
        network.next.books.append(extract.Candidate(title="Dune", author="Frank Herbert", confidence=0.9))
        stats = await refine.refine_asset(ASSET, alice.id)
        assert network.calls[-1] is refine.Tier.strong
        assert stats == {"agreed": 1, "updated": 1, "suggested": 1, "added": 1, "flagged_missing": 1}

        books = await shelf(session_factory, alice)
        assert not books["Circe"].needs_review and books["Circe"].extraction_confidence == 0.97
        assert "Pirenesi" not in books and books["Piranesi"].review_reason == "refined"
        hobbit = books["The Hobit"]  # untouched: locked
        assert hobbit.title == "The Hobit" and hobbit.suggestion["title"] == "The Hobbit"
        assert books["Dune"].review_reason == "found_on_refine"
        assert books["Ghost Book"].review_reason == "refine_missed"  # flagged, never deleted
        async with session_factory() as s:
            versions = (await s.execute(select(Extraction.version, Extraction.tier).order_by(Extraction.version))).all()
        assert versions == [(1, "fast"), (2, "strong")]

    async def test_spend_limit_defers_the_job(self, session_factory, users, network, monkeypatch):
        async def over_limit(image, *, user_id, tier=None, job_id=None):
            raise extract.ExtractionUnavailable("limit", "spend_limit")

        await ingest_fast(session_factory, users["alice"], network, ("Circe", "", 0.9))
        monkeypatch.setattr(extract, "extract_books", over_limit)
        monkeypatch.setattr(jobs, "in_window", lambda *a: True)
        assert await jobs.run_one()
        async with session_factory() as s:
            job = (await s.execute(select(Job))).scalar_one()
        assert job.status == "pending" and job.attempts == 0


# ------------------------------------------------------------ locks/labels --
async def labels_of(session_factory):
    async with session_factory() as s:
        return (await s.execute(select(Label).order_by(Label.id))).scalars().all()


class TestLabels:
    @pytest.fixture
    async def fast_books(self, session_factory, users, network):
        await ingest_fast(session_factory, users["alice"], network,
                          ("Circe", "Madeline Miller", 0.9), ("Pirenesi", "S. Clarke", 0.5))
        return await shelf(session_factory, users["alice"])

    async def test_confirming_unchanged_is_confirmed(self, client, fast_books, session_factory):
        r = await client.post(f"/api/books/{fast_books['Circe'].id}/review")
        assert r.json()["locked_at"] is not None
        (label,) = await labels_of(session_factory)
        assert label.kind == "confirmed"
        assert label.model_value == label.user_value == {"title": "Circe", "author": "Madeline Miller"}

    async def test_editing_a_title_is_a_correction_and_locks(self, client, fast_books, session_factory):
        book = fast_books["Pirenesi"]
        r = await client.patch(f"/api/books/{book.id}", json={"title": "Piranesi", "authors": ["Susanna Clarke"]})
        assert r.json()["locked_at"] is not None
        await client.post(f"/api/books/{book.id}/review")  # no second label
        (label,) = await labels_of(session_factory)
        assert label.kind == "corrected"
        assert label.model_value == {"title": "Pirenesi", "author": "S. Clarke"}
        assert label.user_value == {"title": "Piranesi", "author": "Susanna Clarke"}

    async def test_any_edit_locks_even_a_rating(self, client, fast_books):
        r = await client.patch(f"/api/books/{fast_books['Circe'].id}", json={"rating": 8})
        assert r.json()["locked_at"] is not None

    async def test_not_in_image_is_a_false_positive(self, client, fast_books, session_factory):
        await client.delete(f"/api/books/{fast_books['Pirenesi'].id}", params={"reason": "not_in_image"})
        (label,) = await labels_of(session_factory)
        assert (label.kind, label.model_value["title"], label.book_id) == ("false_positive", "Pirenesi", None)

    async def test_plain_delete_records_nothing(self, client, fast_books, session_factory):
        await client.delete(f"/api/books/{fast_books['Pirenesi'].id}")
        assert await labels_of(session_factory) == []

    async def test_missed_book_is_a_false_negative(self, client, fast_books, session_factory):
        r = await client.post(f"/api/immich/assets/{ASSET}/missed", json={"title": "Dune", "author": "Frank Herbert"})
        assert r.status_code == 201 and r.json()["locked_at"] is not None
        (label,) = await labels_of(session_factory)
        assert label.kind == "false_negative" and label.user_value == {"title": "Dune", "author": "Frank Herbert"}

    async def test_suggestion_accept_and_dismiss(self, client, fast_books, session_factory):
        async with session_factory() as s:
            for title in ("Circe", "Pirenesi"):
                b = await s.get(Book, fast_books[title].id)
                b.locked_at = datetime.now(UTC)
                b.suggestion = {"title": title + " (2nd ed.)", "authors": ["X"], "model": "m", "extraction_id": None}
            await s.commit()
        r = await client.post(f"/api/books/{fast_books['Circe'].id}/suggestion", params={"action": "accept"})
        assert r.json()["title"] == "Circe (2nd ed.)" and r.json()["suggestion"] is None
        r = await client.post(f"/api/books/{fast_books['Pirenesi'].id}/suggestion", params={"action": "dismiss"})
        assert r.json()["title"] == "Pirenesi"
        kinds = [label.kind for label in await labels_of(session_factory)]
        assert kinds == ["confirmed", "corrected"]

    async def test_extraction_history_is_exposed(self, client, fast_books):
        r = await client.get(f"/api/immich/assets/{ASSET}/extraction")
        versions = r.json()["versions"]
        assert [(v["version"], v["tier"]) for v in versions] == [(1, "fast")]
        assert versions[0]["books"][1]["title"] == "Pirenesi"


class TestAdminJobs:
    async def test_list_and_run_now(self, admin_client, session_factory, users):
        async with session_factory() as s:
            jobs.enqueue(s, "x", {}, user_id=users["alice"].id)
            await s.commit()
        body = (await admin_client.get("/api/admin/jobs")).json()
        assert body["counts"] == {"pending": 1} and body["recent"][0]["user"] == "alice"
        assert (await admin_client.post("/api/admin/jobs/run-now")).json() == {"queued_now": 1}
        async with session_factory() as s:
            job = (await s.execute(select(Job))).scalar_one()
            assert await jobs.claim(s, jobs.utcnow() + timedelta(seconds=1), window_open=False) is not None
        assert job.deadline <= jobs.utcnow()





class TestExport:
    async def test_export_writes_labels_and_targets(self, client, users, network, session_factory, tmp_path, monkeypatch):
        import json as _json

        from scripts import export_labels

        await ingest_fast(session_factory, users["alice"], network,
                          ("Circe", "Madeline Miller", 0.9), ("Pirenesi", "S. Clarke", 0.5))
        books = await shelf(session_factory, users["alice"])
        await client.post(f"/api/books/{books['Circe'].id}/review")
        await client.patch(f"/api/books/{books['Pirenesi'].id}", json={"title": "Piranesi"})
        await client.post(f"/api/immich/assets/{ASSET}/missed", json={"title": "Dune"})

        monkeypatch.setattr(export_labels, "SessionLocal", session_factory)
        n_labels, n_targets = await export_labels.export("alice", tmp_path)
        assert (n_labels, n_targets) == (3, 1)
        target = _json.loads((tmp_path / "targets.jsonl").read_text(encoding="utf-8"))
        assert sorted(b["title"] for b in target["books"]) == ["Circe", "Dune", "Piranesi"]
        assert target["readings"][0]["tier"] == "fast" and target["image_sha256"]
        kinds = [_json.loads(l)["kind"] for l in (tmp_path / "labels.jsonl").read_text(encoding="utf-8").splitlines()]
        assert kinds == ["confirmed", "corrected", "false_negative"]

    async def test_export_is_per_user(self, users, network, session_factory, tmp_path, monkeypatch):
        from scripts import export_labels

        await ingest_fast(session_factory, users["alice"], network, ("Circe", "", 0.9))
        monkeypatch.setattr(export_labels, "SessionLocal", session_factory)
        assert await export_labels.export("bob", tmp_path) == (0, 0)


async def test_busy_local_queue_defers_the_job(network, users, monkeypatch):
    async def busy(image, **kw):
        raise extract.ExtractionUnavailable("queue busy", "queue_busy")

    monkeypatch.setattr(extract, "extract_books", busy)
    with pytest.raises(jobs.RetryLater) as e:
        await refine.refine_asset(ASSET, users["alice"].id, job_id=1)
    assert e.value.delay == timedelta(minutes=30)
