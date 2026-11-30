"""FastAPI dependencies: who is calling, and may they call this at all.

Every route except health and login depends on `current_user`. Which *data*
they may touch is decided separately, in app/auth/access.py.
"""

from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import sessions
from app.db import get_session
from app.models.user import Role, User, UserSession


def _unauthenticated() -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Not signed in")


async def current_user(
    request: Request, session: AsyncSession = Depends(get_session)
) -> User:
    token = request.cookies.get(sessions.COOKIE_NAME)
    if not token:
        raise _unauthenticated()

    token_hash = sessions.hash_token(token)
    record = await session.get(UserSession, token_hash)
    now = datetime.now(timezone.utc)
    if record is None or not sessions.is_live(record, now):
        raise _unauthenticated()

    user = await session.get(User, record.user_id)
    # Checked on every request, so disabling a user takes effect immediately
    # rather than when their session happens to expire.
    if user is None or not user.is_active:
        raise _unauthenticated()

    if now - record.last_seen_at > sessions.TOUCH_INTERVAL:
        record.last_seen_at = now
        await session.commit()

    request.state.user = user
    request.state.session_hash = token_hash
    return user


def require_role(*roles: Role):
    allowed = {r.value for r in roles}

    async def dependency(user: User = Depends(current_user)) -> User:
        if user.role not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Not permitted")
        return user

    return dependency


require_admin = require_role(Role.admin)
# Anyone who can have a library of their own.
require_owner_role = require_role(Role.admin, Role.member)
