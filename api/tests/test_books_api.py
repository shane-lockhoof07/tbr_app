"""Behavior of the books API, through HTTP.

Written before the SQLite move as a regression net: these assert what the API
does, not how the database does it, so they must pass unchanged on either
engine.
"""

import pytest


async def add(client, **fields):
    r = await client.post("/api/books", json=fields)
    assert r.status_code == 201, r.text
    return r.json()


async def titles(client, **params):
    r = await client.get("/api/books", params=params)
    assert r.status_code == 200, r.text
    return [b["title"] for b in r.json()["books"]]


class TestCreate:
    async def test_create_and_get(self, client):
        book = await add(client, title="Circe", authors=["Madeline Miller"])
        r = await client.get(f"/api/books/{book['id']}")
        assert r.status_code == 200
        assert r.json()["authors"] == ["Madeline Miller"]
        assert r.json()["is_read"] is False

    async def test_created_finished_stamps_dates(self, client):
        book = await add(client, title="A", is_read=True, is_listened=True)
        assert book["date_read"] is not None
        assert book["date_listened"] is not None

    async def test_duplicate_isbn_is_409(self, client):
        first = await add(client, title="Circe", isbn13="9780316556347")
        r = await client.post(
            "/api/books", json={"title": "Different", "isbn13": "9780316556347"}
        )
        assert r.status_code == 409
        assert r.json()["detail"]["existing_id"] == first["id"]

    async def test_duplicate_title_ignores_case_and_punctuation(self, client):
        await add(client, title="The Song of Achilles!", authors=["Madeline Miller"])
        r = await client.post(
            "/api/books",
            json={"title": "the  song of achilles", "authors": ["madeline miller"]},
        )
        assert r.status_code == 409

    async def test_same_title_different_author_is_allowed(self, client):
        await add(client, title="Persuasion", authors=["Jane Austen"])
        await add(client, title="Persuasion", authors=["Someone Else"])

    async def test_title_only_match_without_authors_is_duplicate(self, client):
        await add(client, title="Dune", authors=["Frank Herbert"])
        r = await client.post("/api/books", json={"title": "Dune"})
        assert r.status_code == 409

    async def test_rating_out_of_range_rejected(self, client):
        r = await client.post("/api/books", json={"title": "X", "rating": 11})
        assert r.status_code == 422


class TestUpdate:
    async def test_toggle_read_maintains_date(self, client):
        book = await add(client, title="A")
        r = await client.patch(f"/api/books/{book['id']}", json={"is_read": True})
        assert r.json()["date_read"] is not None
        r = await client.patch(f"/api/books/{book['id']}", json={"is_read": False})
        assert r.json()["date_read"] is None

    async def test_patch_missing_is_404(self, client):
        r = await client.patch(
            "/api/books/00000000-0000-0000-0000-000000000000", json={"title": "x"}
        )
        assert r.status_code == 404

    async def test_review_clears_flag(self, client):
        book = await add(client, title="A", needs_review=True)
        r = await client.post(f"/api/books/{book['id']}/review")
        assert r.json()["needs_review"] is False
        assert r.json()["reviewed_at"] is not None

    async def test_delete(self, client):
        book = await add(client, title="A")
        assert (await client.delete(f"/api/books/{book['id']}")).status_code == 204
        assert (await client.get(f"/api/books/{book['id']}")).status_code == 404


class TestList:
    @pytest.fixture
    async def library(self, client):
        await add(client, title="banana", authors=["Zed"], page_count=300, rating=7)
        await add(client, title="Apple", authors=["amy"], page_count=100, is_read=True)
        await add(client, title="cherry", authors=[], rating=9.5, is_listened=True)
        await add(client, title="Date", authors=["Bob"], needs_review=True)

    async def test_filters_and_counts(self, client, library):
        r = (await client.get("/api/books", params={"filter": "all"})).json()
        assert r["counts"] == {
            "unread": 2,
            "read": 2,
            "listened": 1,
            "needs_review": 1,
            "total": 4,
        }
        assert sorted(await titles(client, filter="unread")) == ["Date", "banana"]
        assert sorted(await titles(client, filter="read")) == ["Apple", "cherry"]
        assert await titles(client, filter="all", needs_review="true") == ["Date"]

    async def test_title_sort_is_case_insensitive(self, client, library):
        assert await titles(client, filter="all", sort="title_asc") == [
            "Apple",
            "banana",
            "cherry",
            "Date",
        ]

    async def test_author_sort_puts_authorless_last(self, client, library):
        assert await titles(client, filter="all", sort="author") == [
            "Apple",  # amy
            "Date",  # Bob
            "banana",  # Zed
            "cherry",  # no author
        ]

    async def test_rating_sort_puts_unrated_last(self, client, library):
        result = await titles(client, filter="all", sort="rating_desc")
        assert result[:2] == ["cherry", "banana"]
        assert sorted(result[2:]) == ["Apple", "Date"]

    async def test_length_sort_puts_unknown_last(self, client, library):
        result = await titles(client, filter="all", sort="length_asc")
        assert result[:2] == ["Apple", "banana"]

    async def test_format_sort(self, client, library):
        result = await titles(client, filter="all", sort="format")
        assert result[:2] == ["Apple", "cherry"]

    async def test_search_matches_title_and_author(self, client, library):
        assert await titles(client, filter="all", q="BAN") == ["banana"]
        assert await titles(client, filter="all", q="zed") == ["banana"]

    async def test_group_by_series(self, client):
        await add(client, title="Two", series_name="S", series_position=2)
        await add(client, title="One", series_name="S", series_position=1)
        await add(client, title="Solo")
        r = (
            await client.get(
                "/api/books",
                params={"filter": "all", "group_by_series": "true", "sort": "series"},
            )
        ).json()
        assert [b["title"] for b in r["series"][0]["books"]] == ["One", "Two"]
        assert [b["title"] for b in r["standalone"]] == ["Solo"]
        assert r["total"] == 3


async def test_the_list_reads_only_what_it_shows(client, engine):
    """Descriptions are most of a book: the list of a large library never loads them."""
    from sqlalchemy import event

    await add(client, title="Circe", authors=["Madeline Miller"], description="long " * 500)
    asked = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _on_execute(_conn, _cur, statement, *_):
        asked.append(statement)

    r = await client.get("/api/books", params={"group_by_series": True})
    assert [b["title"] for b in r.json()["standalone"]] == ["Circe"]
    lists = [q for q in asked if "books.title" in q]
    assert lists and not any("description" in q for q in lists)
