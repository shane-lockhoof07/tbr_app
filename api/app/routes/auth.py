"""Sign in, sign out, and the signed-in user's own account."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.auth import passwords, ratelimit, sessions
from app.auth.deps import current_user
from app.config import settings
from app.db import get_session
from app.models.user import Role, ShelfShare, User, UserSession
from app.schemas_auth import Library, LoginRequest, Me, PasswordChange

router = APIRouter(prefix="/api/auth", tags=["auth"])

INVALID = "Invalid username or password"


def _too_many(retry_after: int) -> HTTPException:
    return HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS,
        detail="Too many sign-in attempts. Try again later.",
        headers={"Retry-After": str(retry_after)},
    )


@router.post("/login", status_code=204)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
):
    username = body.username.strip().lower()
    ip = sessions.client_ip(request) or "unknown"

    # In the public demo everyone shares three accounts: a per-username lock
    # would let one visitor lock the rest out. The per-address limit stays.
    wait = max(
        ratelimit.attempts_by_ip.retry_after(ip),
        0 if settings.demo else ratelimit.failed_by_username.retry_after(username),
    )
    if wait:
        audit.record(
            session, "login.throttled", request=request,
            detail={"username": username}, success=False,
        )
        await session.commit()
        raise _too_many(wait)
    ratelimit.attempts_by_ip.hit(ip)

    user = (
        await session.execute(select(User).where(User.username == username))
    ).scalar_one_or_none()

    # Always verify, even for an unknown user, so timing reveals nothing.
    ok = passwords.verify_password(user.password_hash if user else None, body.password)
    if not ok or user is None or not user.is_active:
        ratelimit.failed_by_username.hit(username)
        audit.record(
            session, "login.failed", request=request,
            actor_id=user.id if user else None,
            detail={"username": username}, success=False,
        )
        await session.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail=INVALID)

    ratelimit.failed_by_username.reset(username)
    if passwords.needs_rehash(user.password_hash):
        user.password_hash = passwords.hash_password(body.password)
    user.last_login_at = datetime.now(timezone.utc)
    token = await sessions.create(session, user.id, request)
    audit.record(session, "login.succeeded", request=request, actor_id=user.id)
    await session.commit()
    sessions.set_cookie(response, token)
    response.status_code = 204
    return response


@router.post("/logout", status_code=204)
async def logout(
    request: Request,
    response: Response,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    record = await session.get(UserSession, request.state.session_hash)
    if record is not None:
        await session.delete(record)
    await session.commit()
    sessions.clear_cookie(response)
    response.status_code = 204
    return response


@router.post("/logout-everywhere", status_code=204)
async def logout_everywhere(
    request: Request,
    response: Response,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    await sessions.revoke_all(session, user.id)
    audit.record(
        session, "sessions.revoked_all", request=request, actor_id=user.id,
        target_type="user", target_id=user.id,
    )
    await session.commit()
    sessions.clear_cookie(response)
    response.status_code = 204
    return response


@router.get("/me", response_model=Me)
async def me(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    libraries: list[Library] = []
    if user.role_enum.can_own_books:
        libraries.append(
            Library(owner_id=user.id, display_name=user.display_name, can_edit=True)
        )
    shared = await session.execute(
        select(User)
        .join(ShelfShare, ShelfShare.owner_id == User.id)
        .where(ShelfShare.viewer_id == user.id, User.is_active.is_(True))
        .order_by(func.lower(User.display_name))
    )
    for owner in shared.scalars():
        libraries.append(
            Library(owner_id=owner.id, display_name=owner.display_name, can_edit=False)
        )
    return Me(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        role=Role(user.role),
        libraries=libraries,
    )


@router.post("/password", status_code=204)
async def change_password(
    body: PasswordChange,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    if not passwords.verify_password(user.password_hash, body.current_password):
        audit.record(
            session, "password.change_failed", request=request,
            actor_id=user.id, success=False,
        )
        await session.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect")
    try:
        user.password_hash = passwords.hash_password(body.new_password)
    except passwords.WeakPassword as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    # Other devices are signed out; this one stays signed in.
    await sessions.revoke_all(session, user.id, keep=request.state.session_hash)
    audit.record(
        session, "password.changed", request=request, actor_id=user.id,
        target_type="user", target_id=user.id,
    )
    await session.commit()
