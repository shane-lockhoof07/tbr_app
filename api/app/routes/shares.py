"""Sharing a library, read-only, with another user."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.auth.deps import current_user, require_owner_role
from app.db import get_session
from app.models.user import ShelfShare, User
from app.schemas_auth import ShareCreate, ShareOut, Shares

router = APIRouter(prefix="/api/shares", tags=["shares"])


@router.get("", response_model=Shares)
async def list_shares(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    granted = await session.execute(
        select(User, ShelfShare.created_at)
        .join(ShelfShare, ShelfShare.viewer_id == User.id)
        .where(ShelfShare.owner_id == user.id)
        .order_by(User.username)
    )
    received = await session.execute(
        select(User, ShelfShare.created_at)
        .join(ShelfShare, ShelfShare.owner_id == User.id)
        .where(ShelfShare.viewer_id == user.id)
        .order_by(User.username)
    )

    def out(rows):
        return [
            ShareOut(user_id=u.id, username=u.username, display_name=u.display_name, created_at=at)
            for u, at in rows
        ]

    return Shares(granted=out(granted.all()), received=out(received.all()))


@router.post("", response_model=ShareOut, status_code=201)
async def grant(
    body: ShareCreate,
    request: Request,
    user: User = Depends(require_owner_role),
    session: AsyncSession = Depends(get_session),
):
    username = body.username.strip().lower()
    viewer = (
        await session.execute(
            select(User).where(User.username == username, User.is_active.is_(True))
        )
    ).scalar_one_or_none()
    # One message for "no such user" and "that's you": the share dialog should
    # not double as a way to enumerate usernames beyond what it must.
    if viewer is None or viewer.id == user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="No other user with that username")

    share = await session.get(ShelfShare, (user.id, viewer.id))
    if share is None:
        share = ShelfShare(owner_id=user.id, viewer_id=viewer.id)
        session.add(share)
        await session.flush()
        audit.record(
            session, "share.granted", request=request, actor_id=user.id,
            target_type="user", target_id=viewer.id,
        )
        await session.commit()
    return ShareOut(
        user_id=viewer.id,
        username=viewer.username,
        display_name=viewer.display_name,
        created_at=share.created_at,
    )


@router.delete("/{viewer_id}", status_code=204)
async def revoke(
    viewer_id: uuid.UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    share = await session.get(ShelfShare, (user.id, viewer_id))
    if share is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not shared with that user")
    await session.delete(share)
    audit.record(
        session, "share.revoked", request=request, actor_id=user.id,
        target_type="user", target_id=viewer_id,
    )
    await session.commit()


@router.delete("/received/{owner_id}", status_code=204)
async def leave(
    owner_id: uuid.UUID,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """Stop seeing a library someone shared with you."""
    share = await session.get(ShelfShare, (owner_id, user.id))
    if share is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not shared with you")
    await session.delete(share)
    audit.record(
        session, "share.left", request=request, actor_id=user.id,
        target_type="user", target_id=owner_id,
    )
    await session.commit()
