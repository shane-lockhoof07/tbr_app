"""The signed-in user's own settings: their Immich connection and AI usage."""

from __future__ import annotations

import asyncio
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit, crypto, netguard
from app.auth.deps import current_user, require_owner_role
from app.db import get_session
from app.models.ai import AICall, ImmichConnection
from app.models.user import User
from app.services import immich, immich_connections
from app.services.ai import router as ai_router

router = APIRouter(prefix="/api/me", tags=["me"])


class ImmichOut(BaseModel):
    configured: bool
    source: str | None = None  # "account" | "environment"
    base_url: str | None = None
    key_last4: str | None = None
    album_names: list[str] = []
    enabled: bool = False
    updated_at: datetime | None = None


class ImmichSave(BaseModel):
    base_url: str = Field(min_length=1, max_length=512)
    # Required the first time; omit afterwards to keep the stored key.
    api_key: str | None = Field(default=None, max_length=512)
    album_names: list[str] = Field(default_factory=lambda: ["TBR Inbox"], max_length=10)
    enabled: bool = True


@router.get("/immich", response_model=ImmichOut)
async def get_immich(
    user: User = Depends(require_owner_role), session: AsyncSession = Depends(get_session)
):
    row = await session.get(ImmichConnection, user.id)
    if row is not None:
        return ImmichOut(
            configured=True,
            source="account",
            base_url=row.base_url,
            key_last4=row.key_last4,
            album_names=row.album_list,
            enabled=row.enabled,
            updated_at=row.updated_at,
        )
    owned = await immich_connections.for_owner(session, user.id)
    if owned is not None:  # the operator's env connection
        return ImmichOut(
            configured=True,
            source="environment",
            base_url=owned.conn.base_url,
            album_names=list(owned.conn.album_names),
            enabled=True,
        )
    return ImmichOut(configured=False)


@router.put("/immich", response_model=ImmichOut)
async def save_immich(
    body: ImmichSave,
    request: Request,
    user: User = Depends(require_owner_role),
    session: AsyncSession = Depends(get_session),
):
    try:
        base_url = await asyncio.to_thread(netguard.check, body.base_url)
    except netguard.BlockedURL as exc:
        raise HTTPException(422, detail=f"Immich URL not allowed: {exc}") from exc
    albums = [a.strip() for a in body.album_names if a.strip()]
    if not albums or any(len(a) > 128 or "," in a for a in albums):
        raise HTTPException(422, detail="Give 1-10 album names, without commas")

    row = await session.get(ImmichConnection, user.id)
    if row is None:
        if not body.api_key:
            raise HTTPException(422, detail="An Immich API key is required")
        row = ImmichConnection(user_id=user.id, base_url=base_url, api_key_ciphertext="")
        session.add(row)
    row.base_url = base_url
    row.album_names = ",".join(albums)
    row.enabled = body.enabled
    if body.api_key:
        try:
            row.api_key_ciphertext = crypto.encrypt(body.api_key.strip(), context=row.key_context())
        except crypto.CryptoUnavailable as exc:
            raise HTTPException(503, detail=str(exc)) from exc
        row.key_last4 = crypto.last4(body.api_key.strip())
    audit.record(
        session, "immich.connection_saved", request=request, actor_id=user.id,
        target_type="user", target_id=user.id,
        detail={"base_url": base_url, "albums": albums, "enabled": body.enabled,
                "key_changed": bool(body.api_key)},
    )
    await session.commit()
    return await get_immich(user, session)


@router.delete("/immich", status_code=204)
async def delete_immich(
    request: Request,
    user: User = Depends(require_owner_role),
    session: AsyncSession = Depends(get_session),
):
    row = await session.get(ImmichConnection, user.id)
    if row is not None:
        await session.delete(row)
        audit.record(session, "immich.connection_deleted", request=request,
                     actor_id=user.id, target_type="user", target_id=user.id)
    await session.commit()


@router.post("/immich/test")
async def test_immich(
    user: User = Depends(require_owner_role), session: AsyncSession = Depends(get_session)
):
    try:
        owned = await immich_connections.for_owner(session, user.id)
    except (crypto.CryptoUnavailable, crypto.DecryptionFailed):
        return {"ok": False, "error": "The stored key can't be read; save it again."}
    await session.commit()
    if owned is None:
        return {"ok": False, "error": "Not connected"}
    try:
        await immich_connections.check_outbound(owned)
        about = await immich.ping(owned.conn)
        albums = await immich.find_albums(owned.conn)
    except immich.ImmichUnavailable as exc:
        return {"ok": False, "error": str(exc)}
    found = {(a.get("albumName") or "").strip().lower() for a in albums}
    return {
        "ok": True,
        "immich_version": about.get("version"),
        "albums": [
            {"name": n, "found": n.strip().lower() in found} for n in owned.conn.album_names
        ],
    }


@router.get("/ai-usage")
async def my_ai_usage(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    """This month's estimated AI spend against your limit, and recent calls."""
    recent = (
        await session.execute(
            select(AICall)
            .where(AICall.user_id == user.id)
            .order_by(AICall.id.desc())
            .limit(20)
        )
    ).scalars().all()
    return {
        "since": ai_router.month_start(),
        "spent_usd": round(await ai_router.month_spend(session, user.id), 4),
        "limit_usd": await ai_router.limit_for(session, user.id),
        "recent": [
            {
                "at": c.at, "route": c.route, "tier": c.tier, "model": c.model, "ok": c.ok,
                "error_class": c.error_class, "cost_usd": round(c.est_cost_usd, 5),
                "latency_ms": c.latency_ms,
            }
            for c in recent
        ],
    }
