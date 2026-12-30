"""Who can reach what: generated from the app's own route table.

Every route must be listed in POLICY below. Adding a route without deciding
who may call it fails `test_every_route_has_a_policy`, so a new endpoint can't
ship with no authorization decision.

Then, for each policy, every route in it is called by every kind of caller:
signed out, the owner, a member with no share, a member with a read share, a
viewer with and without a share, and an admin with no share. Admins get no
special access to anyone's books.
"""

import re
import uuid

import pytest

from app.main import app as fastapi_app

ASSET_ID = "11111111-2222-3333-4444-555555555555"

# (method, path) -> policy
POLICY = {
    ("GET", "/api/health"): "public",
    ("GET", "/api/demo"): "public",
    ("POST", "/api/auth/login"): "public",
    ("POST", "/api/auth/logout"): "signed_in",
    ("POST", "/api/auth/logout-everywhere"): "signed_in",
    ("GET", "/api/auth/me"): "signed_in",
    ("POST", "/api/auth/password"): "signed_in",
    ("GET", "/api/shares"): "signed_in",
    ("POST", "/api/shares"): "owner_role",
    ("DELETE", "/api/shares/{viewer_id}"): "signed_in",
    ("DELETE", "/api/shares/received/{owner_id}"): "signed_in",
    ("GET", "/api/admin/users"): "admin",
    ("POST", "/api/admin/users"): "admin",
    ("PATCH", "/api/admin/users/{user_id}"): "admin",
    ("POST", "/api/admin/users/{user_id}/password"): "admin",
    ("GET", "/api/admin/audit"): "admin",
    ("GET", "/api/admin/update"): "admin",
    ("POST", "/api/admin/update"): "admin",
    ("GET", "/api/admin/ai/providers"): "admin",
    ("POST", "/api/admin/ai/providers"): "admin",
    ("PATCH", "/api/admin/ai/providers/{provider_id}"): "admin",
    ("DELETE", "/api/admin/ai/providers/{provider_id}"): "admin",
    ("POST", "/api/admin/ai/providers/{provider_id}/test"): "admin",
    ("GET", "/api/admin/ai/routes"): "admin",
    ("PUT", "/api/admin/ai/routes/{route}"): "admin",
    ("GET", "/api/admin/ai/usage"): "admin",
    ("PUT", "/api/admin/ai/limits/default"): "admin",
    ("PUT", "/api/admin/ai/limits/{user_id}"): "admin",
    ("GET", "/api/me/immich"): "owner_role",
    ("PUT", "/api/me/immich"): "owner_role",
    ("DELETE", "/api/me/immich"): "owner_role",
    ("POST", "/api/me/immich/test"): "owner_role",
    ("GET", "/api/me/ai-usage"): "signed_in",
    ("GET", "/api/books"): "library",
    ("POST", "/api/books"): "owner_role",
    ("GET", "/api/books/{book_id}"): "book_read",
    ("PATCH", "/api/books/{book_id}"): "book_write",
    ("PUT", "/api/books/queue"): "owner_role",
    ("PUT", "/api/books/{book_id}/place"): "book_write",
    ("POST", "/api/books/{book_id}/review"): "book_write",
    ("DELETE", "/api/books/{book_id}"): "book_write",
    ("POST", "/api/books/{book_id}/suggestion"): "book_write",
    ("POST", "/api/immich/assets/{asset_id}/missed"): "asset_write",
    ("GET", "/api/admin/jobs"): "admin",
    ("POST", "/api/admin/jobs/run-now"): "admin",
    ("PUT", "/api/admin/jobs/schedule"): "admin",
    ("GET", "/api/search"): "owner_role",
    ("GET", "/api/immich/status"): "owner_role",
    ("POST", "/api/immich/sync"): "owner_role",
    ("GET", "/api/uploads"): "owner_role",
    ("POST", "/api/uploads"): "owner_role",
    ("GET", "/api/library"): "owner_role",
    ("GET", "/api/library/items"): "owner_role",
    ("DELETE", "/api/library/items/{item_id}"): "owner_role",
    ("GET", "/api/library/books/{book_id}"): "book_write",
    ("POST", "/api/library/books/{book_id}/match"): "book_write",
    ("POST", "/api/library/books/{book_id}/items"): "book_write",
    ("POST", "/api/library/books/{book_id}/keep"): "book_write",
    ("POST", "/api/library/books/{book_id}/upload"): "book_write",
    # Only the person who started it (test_own_books.py).
    ("PUT", "/api/library/uploads/{item_id}/{number}"): "owner_role",
    ("GET", "/api/library/books/{book_id}/sample/ebook/{source_id}"): "book_write",
    ("GET", "/api/library/books/{book_id}/sample/audiobook/{source_id}"): "book_write",
    ("GET", "/api/library/books/{book_id}/items/{item_id}/file"): "book_write",
    ("GET", "/api/me/ereader-link"): "owner_role",
    ("POST", "/api/me/ereader-link"): "owner_role",
    ("DELETE", "/api/me/ereader-link"): "owner_role",
    # No session: the secret in the address decides (test_ereader.py).
    ("GET", "/api/r/{secret}"): "public",
    ("GET", "/api/r/{secret}/"): "public",
    ("GET", "/api/r/{secret}/{item_id}/{name}"): "public",
    ("GET", "/api/me/readers"): "owner_role",
    ("PUT", "/api/me/readers/{app}"): "owner_role",
    ("DELETE", "/api/me/readers/{app}"): "owner_role",
    ("GET", "/api/immich/assets/{asset_id}/extraction"): "asset",
    ("GET", "/api/immich/assets/{asset_id}/thumbnail"): "asset",
}


def api_routes():
    # From the OpenAPI schema rather than app.routes: it is the public contract,
    # and it flattens included routers the same way on every FastAPI version.
    # (No route here is hidden from the schema; a hidden one would escape this
    # check, so keep it that way.)
    fastapi_app.openapi_schema = None
    for path, ops in fastapi_app.openapi()["paths"].items():
        for method in ops:
            yield method.upper(), path


def routes_with(policy):
    return [k for k, v in POLICY.items() if v == policy]


def fill(path, **ids):
    defaults = {"asset_id": ASSET_ID, "provider_id": 1, "route": "extract_books", "item_id": 1, "number": 0, "source_id": "1342", "app": "kavita"}

    def sub(m):
        name = m.group(1)
        return str(ids.get(name, defaults.get(name, uuid.uuid4())))

    return re.sub(r"\{(\w+)\}", sub, path)


def test_every_route_has_a_policy():
    actual = set(api_routes())
    assert actual == set(POLICY), {
        "routes with no policy": sorted(actual - set(POLICY)),
        "policies for routes that no longer exist": sorted(set(POLICY) - actual),
    }


@pytest.fixture
async def world(users, session_factory, make_client, monkeypatch):
    """Alice owns a book (from an Immich screenshot). Vic and Bob each get a
    client with and without a share on Alice's library."""
    from app import crypto
    from app.models.ai import ImmichConnection
    from app.models.book import Book, ImmichAsset
    from app.models.user import ShelfShare
    from app.services import immich, immich_connections

    async def fake_thumbnail(conn, asset_id, size="preview", client=None):
        assert conn.api_key == "alices-immich-key-123"  # always the owner's key  # gitleaks:allow (fake test key)
        return b"jpeg"

    async def no_network_check(owned):
        return None

    monkeypatch.setattr(immich, "thumbnail", fake_thumbnail)
    monkeypatch.setattr(immich_connections, "check_outbound", no_network_check)

    async with session_factory() as s:
        book = Book(owner_id=users["alice"].id, title="Alice's Book", immich_asset_id=ASSET_ID)
        s.add(book)
        s.add(ImmichAsset(asset_id=ASSET_ID, owner_id=users["alice"].id, album_id="a", status="done"))
        conn = ImmichConnection(user_id=users["alice"].id, base_url="https://immich.example", api_key_ciphertext="")
        conn.api_key_ciphertext = crypto.encrypt("alices-immich-key-123", context=conn.key_context())  # gitleaks:allow (fake test key)
        s.add(conn)
        await s.commit()

    async def share_with(username):
        async with session_factory() as s:
            s.add(ShelfShare(owner_id=users["alice"].id, viewer_id=users[username].id))
            await s.commit()

    return {
        "book_id": book.id,
        "owner": await make_client(users["alice"]),
        "anon": await make_client(),
        "admin": await make_client(users["admin"]),
        "stranger": await make_client(users["bob"]),
        "viewer": await make_client(users["vic"]),
        "share_with": share_with,
    }


async def call(client, method, path, **kw):
    # Satisfies the one required query parameter (suggestion's `action`);
    # other routes ignore it.
    # (httpx replaces a URL's own query string with params, so only then.)
    if "?" not in path:
        kw.setdefault("params", {"action": "dismiss"})
    r = await client.request(method, path, **kw)
    return r.status_code


BODIES = {
    "PATCH": {"json": {"title": "changed"}},
    "POST": {"json": {}},
    "PUT": {"json": {"place": "next"}},
}


class TestSignedOut:
    async def test_everything_but_public_needs_a_session(self, world):
        for method, path in POLICY:
            if POLICY[(method, path)] == "public":
                continue
            status = await call(world["anon"], method, fill(path), **BODIES.get(method, {}))
            assert status == 401, (method, path, status)


class TestBooks:
    async def test_owner_can_read_and_write(self, world):
        bid = world["book_id"]
        for method, path in routes_with("book_read"):
            assert await call(world["owner"], method, fill(path, book_id=bid)) == 200
        r = await world["owner"].patch(f"/api/books/{bid}", json={"rating": 8})
        assert r.status_code == 200

    @pytest.mark.parametrize("who", ["stranger", "viewer", "admin"])
    async def test_without_a_share_the_book_does_not_exist(self, world, who):
        bid = world["book_id"]
        for method, path in routes_with("book_read") + routes_with("book_write"):
            status = await call(world[who], method, fill(path, book_id=bid), **BODIES.get(method, {}))
            assert status == 404, (who, method, path, status)

    @pytest.mark.parametrize("who,username", [("stranger", "bob"), ("viewer", "vic"), ("admin", "admin")])
    async def test_a_share_grants_read_only(self, world, who, username):
        await world["share_with"](username)
        bid = world["book_id"]
        for method, path in routes_with("book_read"):
            assert await call(world[who], method, fill(path, book_id=bid)) == 200
        for method, path in routes_with("book_write"):
            status = await call(world[who], method, fill(path, book_id=bid), **BODIES.get(method, {}))
            assert status == 403, (who, method, path, status)

    @pytest.mark.parametrize("who,username", [("stranger", "bob"), ("viewer", "vic"), ("admin", "admin")])
    async def test_library_listing_follows_shares(self, world, users, who, username):
        url = f"/api/books?filter=all&owner={users['alice'].id}"
        assert await call(world[who], "GET", url) == 404
        await world["share_with"](username)
        r = await world[who].get(url)
        assert r.status_code == 200
        assert [b["title"] for b in r.json()["books"]] == ["Alice's Book"]

    async def test_own_listing_never_includes_others(self, world):
        for who in ("stranger", "viewer", "admin"):
            r = await world[who].get("/api/books", params={"filter": "all"})
            assert r.json()["books"] == [], who
            assert r.json()["counts"]["total"] == 0, who


class TestAssets:
    @pytest.mark.parametrize("who", ["stranger", "viewer", "admin"])
    async def test_screenshots_need_a_visible_book(self, world, who):
        for method, path in routes_with("asset"):
            assert await call(world[who], method, fill(path)) == 404, (who, path)

    async def test_owner_and_shared_viewer_see_screenshots(self, world):
        await world["share_with"]("vic")
        for who in ("owner", "viewer"):
            for method, path in routes_with("asset"):
                assert await call(world[who], method, fill(path)) == 200, (who, path)

    @pytest.mark.parametrize("who,username,shared,status", [
        ("stranger", "bob", False, 404),
        ("stranger", "bob", True, 404),   # a share is read-only: no adding to Alice's screenshots
        ("admin", "admin", True, 404),
        ("viewer", "vic", True, 403),     # viewers can't own books at all
    ])
    async def test_only_the_owner_reports_a_missed_book(self, world, who, username, shared, status):
        if shared:
            await world["share_with"](username)
        for method, path in routes_with("asset_write"):
            r = await world[who].request(method, fill(path), json={"title": "Missed One"})
            assert r.status_code == status, (who, path, r.status_code)
        r = await world["owner"].post(fill("/api/immich/assets/{asset_id}/missed"), json={"title": "Missed One"})
        assert r.status_code == 201

    async def test_asset_id_shape_is_enforced(self, world):
        r = await world["owner"].get("/api/immich/assets/..%2Falbums/thumbnail")
        assert r.status_code in (404, 422)


class TestRoles:
    async def test_admin_routes_refuse_everyone_else(self, world):
        for who in ("owner", "stranger", "viewer"):
            for method, path in routes_with("admin"):
                status = await call(world[who], method, fill(path), **BODIES.get(method, {}))
                assert status == 403, (who, method, path, status)

    async def test_viewers_cannot_own_books_or_share(self, world):
        for method, path in routes_with("owner_role"):
            kw = (
                {"json": {"title": "x", "username": "alice", "base_url": "https://x.example"}}
                if method in ("POST", "PUT")
                else {"params": {"q": "x"}}
            )
            status = await call(world["viewer"], method, fill(path), **kw)
            assert status == 403, (method, path, status)
