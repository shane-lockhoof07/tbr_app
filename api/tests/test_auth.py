"""Signing in and out, sessions, CSRF, rate limits, and what never leaks."""

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.auth import sessions
from app.models.user import AuditEvent, UserSession
from tests.conftest import PASSWORD


async def login(c, username, password=PASSWORD):
    return await c.post("/api/auth/login", json={"username": username, "password": password})


class TestLogin:
    async def test_login_sets_hardened_cookie(self, anon, users):
        r = await login(anon, "alice")
        assert r.status_code == 204
        cookie = r.headers["set-cookie"].lower()
        assert "httponly" in cookie
        assert "secure" in cookie
        assert "samesite=lax" in cookie
        me = await anon.get("/api/auth/me")
        assert me.json()["username"] == "alice"

    async def test_username_is_case_insensitive(self, anon, users):
        assert (await login(anon, "  ALICE ")).status_code == 204

    async def test_wrong_password_and_unknown_user_look_identical(self, anon, users):
        wrong = await login(anon, "alice", "not-the-password")
        unknown = await login(anon, "nobody", "not-the-password")
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json() == unknown.json()

    async def test_disabled_user_cannot_log_in(self, anon, users, session_factory):
        async with session_factory() as s:
            u = await s.get(type(users["bob"]), users["bob"].id)
            u.is_active = False
            await s.commit()
        assert (await login(anon, "bob")).status_code == 401

    async def test_passwordless_account_cannot_log_in(self, anon, session_factory):
        from app.models.user import User

        async with session_factory() as s:
            s.add(User(username="owner", display_name="Owner", role="admin"))
            await s.commit()
        assert (await login(anon, "owner", "")).status_code == 422
        assert (await login(anon, "owner", "anything-at-all")).status_code == 401

    async def test_token_is_stored_hashed(self, anon, users, session_factory):
        r = await login(anon, "alice")
        token = anon.cookies.get(sessions.COOKIE_NAME)
        async with session_factory() as s:
            stored = (await s.execute(select(UserSession.token_hash))).scalars().all()
        assert token not in stored
        assert sessions.hash_token(token) in stored

    async def test_logins_are_audited(self, anon, users, session_factory):
        await login(anon, "alice", "wrong-password-x")
        await login(anon, "alice")
        async with session_factory() as s:
            actions = [
                (e.action, e.success)
                for e in (await s.execute(select(AuditEvent).order_by(AuditEvent.id))).scalars()
            ]
        assert actions == [("login.failed", False), ("login.succeeded", True)]


class TestRateLimits:
    async def test_five_failures_lock_the_username(self, anon, users):
        for _ in range(5):
            assert (await login(anon, "alice", "wrong-password-x")).status_code == 401
        r = await login(anon, "alice")  # even the right password
        assert r.status_code == 429
        assert int(r.headers["retry-after"]) > 0

    async def test_other_usernames_are_unaffected(self, anon, users):
        for _ in range(5):
            await login(anon, "alice", "wrong-password-x")
        assert (await login(anon, "bob")).status_code == 204

    async def test_one_address_is_capped_across_usernames(self, anon, users):
        for i in range(20):
            await login(anon, f"nobody{i}", "wrong-password-x")
        assert (await login(anon, "bob")).status_code == 429


class TestSessions:
    async def test_signed_out_requests_are_rejected(self, anon):
        assert (await anon.get("/api/books")).status_code == 401
        assert (await anon.get("/api/auth/me")).status_code == 401

    async def test_garbage_cookie_is_rejected(self, anon):
        anon.cookies.set(sessions.COOKIE_NAME, "not-a-real-token")
        assert (await anon.get("/api/books")).status_code == 401

    async def test_logout_kills_the_session_server_side(self, anon, users):
        await login(anon, "alice")
        token = anon.cookies.get(sessions.COOKIE_NAME)
        assert (await anon.post("/api/auth/logout")).status_code == 204
        anon.cookies.set(sessions.COOKIE_NAME, token)  # replay the old cookie
        assert (await anon.get("/api/auth/me")).status_code == 401

    async def test_expired_and_idle_sessions_are_rejected(self, client, session_factory):
        async with session_factory() as s:
            record = (await s.execute(select(UserSession))).scalar_one()
            record.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            await s.commit()
        assert (await client.get("/api/auth/me")).status_code == 401

        async with session_factory() as s:
            record = (await s.execute(select(UserSession))).scalar_one()
            record.expires_at = datetime.now(timezone.utc) + timedelta(days=10)
            record.last_seen_at = datetime.now(timezone.utc) - timedelta(days=15)
            await s.commit()
        assert (await client.get("/api/auth/me")).status_code == 401

    async def test_disabling_a_user_ends_their_session_immediately(
        self, client, admin_client, users
    ):
        assert (await client.get("/api/auth/me")).status_code == 200
        r = await admin_client.patch(f"/api/admin/users/{users['alice'].id}", json={"is_active": False})
        assert r.status_code == 200
        assert (await client.get("/api/auth/me")).status_code == 401

    async def test_inactive_user_is_rejected_even_with_a_live_session(
        self, client, users, session_factory
    ):
        # Belt and braces: disabling via the API also deletes sessions, so this
        # flips the flag directly to prove the per-request check stands alone.
        from app.models.user import User

        async with session_factory() as s:
            (await s.get(User, users["alice"].id)).is_active = False
            await s.commit()
        assert (await client.get("/api/auth/me")).status_code == 401

    async def test_logout_everywhere(self, make_client, users):
        a = await make_client(users["alice"])
        b = await make_client(users["alice"])
        assert (await a.post("/api/auth/logout-everywhere")).status_code == 204
        assert (await b.get("/api/auth/me")).status_code == 401


class TestCsrf:
    async def test_writes_without_header_are_refused(self, make_client, users):
        c = await make_client(users["alice"], csrf=False)
        assert (await c.post("/api/books", json={"title": "X"})).status_code == 403
        assert (await c.get("/api/books")).status_code == 200  # reads are fine

    async def test_login_needs_the_header_too(self, make_client, users):
        c = await make_client(csrf=False)
        assert (await login(c, "alice")).status_code == 403


class TestPasswordChange:
    async def test_change_keeps_this_session_and_ends_others(self, make_client, users):
        here = await make_client(users["alice"])
        elsewhere = await make_client(users["alice"])
        r = await here.post(
            "/api/auth/password",
            json={"current_password": PASSWORD, "new_password": "a-brand-new-password"},
        )
        assert r.status_code == 204
        assert (await here.get("/api/auth/me")).status_code == 200
        assert (await elsewhere.get("/api/auth/me")).status_code == 401

    async def test_wrong_current_password(self, client):
        r = await client.post(
            "/api/auth/password",
            json={"current_password": "nope-nope-nope", "new_password": "a-brand-new-password"},
        )
        assert r.status_code == 400

    async def test_weak_new_password(self, client):
        r = await client.post(
            "/api/auth/password", json={"current_password": PASSWORD, "new_password": "short"}
        )
        assert r.status_code == 422


class TestNothingLeaks:
    async def test_no_response_contains_hashes_or_tokens(
        self, anon, admin_client, users, caplog
    ):
        caplog.set_level(logging.DEBUG)
        await login(anon, "alice")
        token = anon.cookies.get(sessions.COOKIE_NAME)
        bodies = [
            (await anon.get("/api/auth/me")).text,
            (await admin_client.get("/api/admin/users")).text,
            (await admin_client.get("/api/admin/audit")).text,
        ]
        secrets_ = [token, sessions.hash_token(token), users["alice"].password_hash, PASSWORD]
        for body in bodies:
            for secret in secrets_:
                assert secret not in body
        for secret in secrets_:
            assert secret not in caplog.text


class TestHeaders:
    async def test_api_responses_are_hardened(self, client):
        r = await client.get("/api/books")
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["cache-control"] == "no-store"
        assert r.headers["x-frame-options"] == "DENY"

    async def test_unexpected_errors_reveal_nothing(self, client, monkeypatch):
        from app.routes import books

        async def boom(*a, **k):
            raise RuntimeError("secret internal detail /data/tbr.db")

        monkeypatch.setattr(books, "_counts", boom)
        from httpx import ASGITransport, AsyncClient

        from app.main import app

        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="https://test",
                               headers=client.headers, cookies=client.cookies) as c:
            r = await c.get("/api/books")
        assert r.status_code == 500
        assert r.json() == {"detail": "Internal error"}
        assert "secret" not in r.text
