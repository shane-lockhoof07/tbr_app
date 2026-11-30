"""User administration and library sharing."""
import pytest

from sqlalchemy import select

from app.models.user import AuditEvent
from tests.conftest import PASSWORD


async def actions(session_factory):
    async with session_factory() as s:
        return [e.action for e in (await s.execute(select(AuditEvent).order_by(AuditEvent.id))).scalars()]


class TestUserAdmin:
    async def test_create_user_then_they_can_sign_in(self, admin_client, anon, session_factory):
        r = await admin_client.post(
            "/api/admin/users",
            json={"username": "Carol", "display_name": "Carol", "role": "member",
                  "password": "carols-long-password"},
        )
        assert r.status_code == 201
        assert r.json()["username"] == "carol"
        assert "password" not in r.text and "hash" not in r.text
        login = await anon.post(
            "/api/auth/login", json={"username": "carol", "password": "carols-long-password"}
        )
        assert login.status_code == 204
        assert "user.created" in await actions(session_factory)

    async def test_duplicate_username(self, admin_client, users):
        r = await admin_client.post(
            "/api/admin/users",
            json={"username": "alice", "display_name": "A", "password": "long-enough-pass"},
        )
        assert r.status_code == 409

    async def test_bad_username_and_weak_password(self, admin_client):
        bad = await admin_client.post(
            "/api/admin/users",
            json={"username": "has space", "display_name": "X", "password": "long-enough-pass"},
        )
        weak = await admin_client.post(
            "/api/admin/users",
            json={"username": "carol", "display_name": "X", "password": "short"},
        )
        assert bad.status_code == 422
        assert weak.status_code == 422

    async def test_cannot_remove_the_last_admin(self, admin_client, users):
        me = users["admin"].id
        assert (await admin_client.patch(f"/api/admin/users/{me}", json={"role": "member"})).status_code == 409
        assert (await admin_client.patch(f"/api/admin/users/{me}", json={"is_active": False})).status_code == 409

    async def test_second_admin_allows_demotion(self, admin_client, users):
        await admin_client.patch(f"/api/admin/users/{users['bob'].id}", json={"role": "admin"})
        r = await admin_client.patch(f"/api/admin/users/{users['admin'].id}", json={"role": "member"})
        assert r.status_code == 200

    async def test_member_with_books_cannot_become_viewer(self, admin_client, client, users):
        await client.post("/api/books", json={"title": "Mine"})
        r = await admin_client.patch(f"/api/admin/users/{users['alice'].id}", json={"role": "viewer"})
        assert r.status_code == 409

    async def test_reset_password_signs_the_user_out(self, admin_client, client, anon, users):
        r = await admin_client.post(
            f"/api/admin/users/{users['alice'].id}/password",
            json={"new_password": "reset-by-the-admin"},
        )
        assert r.status_code == 204
        assert (await client.get("/api/auth/me")).status_code == 401
        old = await anon.post("/api/auth/login", json={"username": "alice", "password": PASSWORD})
        assert old.status_code == 401

    async def test_audit_log_pages_and_names_actors(self, admin_client, users):
        for i in range(3):
            await admin_client.post(
                "/api/admin/users",
                json={"username": f"user{i}", "display_name": "U", "password": "long-enough-pass"},
            )
        page = (await admin_client.get("/api/admin/audit", params={"limit": 2})).json()
        assert len(page["events"]) == 2
        assert page["events"][0]["actor_username"] == "admin"
        rest = (await admin_client.get("/api/admin/audit", params={"before": page["next_before"]})).json()
        assert len(rest["events"]) == 1


class TestShares:
    async def test_grant_list_and_revoke(self, client, viewer_client, users, session_factory):
        await client.post("/api/books", json={"title": "Shared Book"})
        r = await client.post("/api/shares", json={"username": "VIC"})
        assert r.status_code == 201

        me = (await viewer_client.get("/api/auth/me")).json()
        assert [(lib["display_name"], lib["can_edit"]) for lib in me["libraries"]] == [("Alice", False)]

        shares = (await client.get("/api/shares")).json()
        assert [s["username"] for s in shares["granted"]] == ["vic"]

        books = await viewer_client.get(
            "/api/books", params={"filter": "all", "owner": str(users["alice"].id)}
        )
        assert [b["title"] for b in books.json()["books"]] == ["Shared Book"]

        assert (await client.delete(f"/api/shares/{users['vic'].id}")).status_code == 204
        again = await viewer_client.get(
            "/api/books", params={"filter": "all", "owner": str(users["alice"].id)}
        )
        assert again.status_code == 404
        assert {"share.granted", "share.revoked"} <= set(await actions(session_factory))

    async def test_member_library_list_puts_own_first(self, client, bob_client, users):
        await bob_client.post("/api/shares", json={"username": "alice"})
        libs = (await client.get("/api/auth/me")).json()["libraries"]
        assert [(lib["display_name"], lib["can_edit"]) for lib in libs] == [
            ("Alice", True),
            ("Bob", False),
        ]

    async def test_viewer_can_leave_a_share(self, client, viewer_client, users):
        await client.post("/api/shares", json={"username": "vic"})
        r = await viewer_client.delete(f"/api/shares/received/{users['alice'].id}")
        assert r.status_code == 204
        assert (await viewer_client.get("/api/auth/me")).json()["libraries"] == []

    async def test_cannot_share_with_self_or_unknown(self, client):
        assert (await client.post("/api/shares", json={"username": "alice"})).status_code == 404
        assert (await client.post("/api/shares", json={"username": "ghost"})).status_code == 404

    async def test_dedupe_is_per_library(self, client, bob_client):
        a = await client.post("/api/books", json={"title": "Dune", "isbn13": "9780441172719"})
        b = await bob_client.post("/api/books", json={"title": "Dune", "isbn13": "9780441172719"})
        assert a.status_code == b.status_code == 201
        again = await bob_client.post("/api/books", json={"title": "Dune", "isbn13": "9780441172719"})
        assert again.status_code == 409


class TestCli:
    async def test_create_admin_claims_placeholder(self, session_factory, monkeypatch, engine):
        from app import cli
        from app.models.book import Book
        from app.models.user import User

        async with session_factory() as s:
            owner = User(username="owner", display_name="Owner", role="admin")
            s.add(owner)
            await s.flush()
            s.add(Book(owner_id=owner.id, title="Migrated"))
            await s.commit()

        monkeypatch.setattr(cli, "SessionLocal", session_factory)
        monkeypatch.setenv("TBR_ADMIN_PASSWORD", "a-good-long-password")
        msg = await cli.create_admin("Alice", "Alice")
        assert "Claimed" in msg

        async with session_factory() as s:
            users = (await s.execute(select(User))).scalars().all()
            book = (await s.execute(select(Book))).scalar_one()
        assert [(u.username, u.role, u.password_hash is not None) for u in users] == [
            ("alice", "admin", True)
        ]
        assert book.owner_id == users[0].id

    async def test_create_admin_on_fresh_install(self, session_factory, monkeypatch):
        from app import cli
        from app.models.user import User

        monkeypatch.setattr(cli, "SessionLocal", session_factory)
        monkeypatch.setenv("TBR_ADMIN_PASSWORD", "a-good-long-password")
        assert "Created" in await cli.create_admin("first", "First")
        async with session_factory() as s:
            assert (await s.execute(select(User.username))).scalars().all() == ["first"]


class TestAuditAppendOnly:
    async def test_database_refuses_edits_and_deletes(self, admin_client, session_factory):
        import sqlalchemy.exc
        from sqlalchemy import delete, update

        await admin_client.post(
            "/api/admin/users",
            json={"username": "carol", "display_name": "C", "password": "long-enough-pass"},
        )
        for stmt in (
            update(AuditEvent).values(action="nothing.happened"),
            delete(AuditEvent),
        ):
            async with session_factory() as s:
                with pytest.raises(sqlalchemy.exc.IntegrityError, match="append-only"):
                    await s.execute(stmt)
        # What a removed user's FK does (SET NULL) is still allowed.
        async with session_factory() as s:
            await s.execute(update(AuditEvent).values(actor_id=None))
            await s.commit()
