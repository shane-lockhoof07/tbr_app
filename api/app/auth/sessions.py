"""Server-side sessions behind an opaque cookie."""

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import Request, Response
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.user import UserSession

COOKIE_NAME = "tbr_session"
# last_seen_at is refreshed at most this often, so reads stay reads.
TOUCH_INTERVAL = timedelta(hours=1)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def client_ip(request: Request) -> str | None:
    """The client address, trusting exactly `forwarded_hops` proxies."""
    hops = settings.forwarded_hops
    if hops > 0:
        chain = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if len(chain) >= hops:
            return chain[-hops][:64]
    return request.client.host if request.client else None


async def create(session: AsyncSession, user_id: uuid.UUID, request: Request) -> str:
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    session.add(
        UserSession(
            token_hash=hash_token(token),
            user_id=user_id,
            created_at=now,
            last_seen_at=now,
            expires_at=now + timedelta(days=settings.session_ttl_days),
            user_agent=(request.headers.get("user-agent") or "")[:256] or None,
            ip=client_ip(request),
        )
    )
    return token


def is_live(record: UserSession, now: datetime) -> bool:
    return record.expires_at > now and now - record.last_seen_at < timedelta(
        days=settings.session_idle_days
    )


async def revoke_all(session: AsyncSession, user_id: uuid.UUID, *, keep: str | None = None) -> None:
    stmt = delete(UserSession).where(UserSession.user_id == user_id)
    if keep:
        stmt = stmt.where(UserSession.token_hash != keep)
    await session.execute(stmt)


def set_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=settings.session_ttl_days * 86400,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def clear_cookie(response: Response) -> None:
    response.delete_cookie(
        COOKIE_NAME, path="/", httponly=True, secure=settings.cookie_secure, samesite="lax"
    )
