"""The reading shelf: what is being read now, and what is up next."""

import uuid

from app.models.book import Book


async def add(client, title, **kw):
    r = await client.post("/api/books", json={"title": title, **kw})
    assert r.status_code == 201
    return r.json()["id"]


async def place(client, book_id, where):
    return await client.put(f"/api/books/{book_id}/place", json={"place": where})


async def shelf(client):
    """(titles being read, titles up next in order)"""
    books = (await client.get("/api/books", params={"filter": "all"})).json()["books"]
    queued = sorted(
        (b for b in books if b["queue_position"] is not None), key=lambda b: b["queue_position"]
    )
    return {b["title"] for b in books if b["reading_since"]}, [b["title"] for b in queued]


async def test_books_queue_in_the_order_they_are_added(client):
    for title in ("A", "B", "C"):
        assert (await place(client, await add(client, title), "next")).status_code == 200
    assert await shelf(client) == (set(), ["A", "B", "C"])


async def test_queueing_twice_keeps_its_place(client):
    a = await add(client, "A")
    b = await add(client, "B")
    await place(client, a, "next")
    await place(client, b, "next")
    await place(client, a, "next")
    assert await shelf(client) == (set(), ["A", "B"])


async def test_starting_takes_a_book_out_of_the_queue(client):
    a = await add(client, "A")
    b = await add(client, "B")
    await place(client, a, "next")
    await place(client, b, "next")
    started = (await place(client, a, "reading")).json()["reading_since"]
    assert started
    assert await shelf(client) == ({"A"}, ["B"])
    # Starting again does not restart the clock.
    assert (await place(client, a, "reading")).json()["reading_since"] == started


async def test_several_books_can_be_on_the_go(client):
    for title in ("A", "B", "C"):
        await place(client, await add(client, title), "reading")
    assert (await shelf(client))[0] == {"A", "B", "C"}


async def test_putting_a_book_back(client):
    a = await add(client, "A")
    b = await add(client, "B")
    await place(client, a, "reading")
    await place(client, b, "next")
    await place(client, a, "shelf")
    await place(client, b, "shelf")
    assert await shelf(client) == (set(), [])


async def test_finishing_clears_the_shelf(client):
    a = await add(client, "A")
    b = await add(client, "B")
    await place(client, a, "reading")
    await place(client, b, "next")
    await client.patch(f"/api/books/{a}", json={"is_read": True})
    await client.patch(f"/api/books/{b}", json={"is_listened": True})
    assert await shelf(client) == (set(), [])
    # Unmarking it does not put it back in someone's hands.
    await client.patch(f"/api/books/{a}", json={"is_read": False})
    assert await shelf(client) == (set(), [])


async def test_other_edits_leave_the_shelf_alone(client):
    a = await add(client, "A")
    await place(client, a, "reading")
    await client.patch(f"/api/books/{a}", json={"rating": 8, "is_listened": False})
    assert (await shelf(client))[0] == {"A"}


async def test_a_finished_book_cannot_be_started(client):
    a = await add(client, "A", is_read=True)
    assert (await place(client, a, "reading")).status_code == 409
    assert (await place(client, a, "next")).status_code == 409


async def test_unknown_place_is_refused(client):
    assert (await place(client, await add(client, "A"), "bin")).status_code == 422


async def test_placing_does_not_lock_the_details(client, session_factory):
    """The overnight pass may still correct a book that was only lined up."""
    a = await add(client, "A")
    await place(client, a, "next")
    async with session_factory() as s:
        assert (await s.get(Book, uuid.UUID(a))).locked_at is None


async def test_reordering(client):
    ids = {t: await add(client, t) for t in "ABC"}
    for t in "ABC":
        await place(client, ids[t], "next")
    r = await client.put("/api/books/queue", json={"ids": [ids["C"], ids["A"], ids["B"]]})
    assert r.status_code == 204
    assert await shelf(client) == (set(), ["C", "A", "B"])
    # A book queued afterwards still goes last.
    await place(client, await add(client, "D"), "next")
    assert (await shelf(client))[1] == ["C", "A", "B", "D"]


async def test_reordering_with_an_out_of_date_list(client):
    ids = {t: await add(client, t) for t in "ABCD"}
    for t in "ABCD":
        await place(client, ids[t], "next")
    await place(client, ids["B"], "reading")  # from another device
    r = await client.put("/api/books/queue", json={"ids": [ids["C"], ids["B"], str(uuid.uuid4())]})
    assert r.status_code == 204
    # B stays where it is being read; A and D were not mentioned, so follow in order.
    assert await shelf(client) == ({"B"}, ["C", "A", "D"])


async def test_reordering_only_touches_your_own_queue(client, bob_client):
    a, b = await add(client, "A"), await add(client, "B")
    await place(client, a, "next")
    await place(client, b, "next")
    await place(bob_client, await add(bob_client, "Bob's"), "next")
    assert (await bob_client.put("/api/books/queue", json={"ids": [b, a]})).status_code == 204
    assert await shelf(client) == (set(), ["A", "B"])
