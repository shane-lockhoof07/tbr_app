"""Whose Immich is which.

Each user may save their own Immich connection (encrypted key). The IMMICH_*
environment variables, if set, are the legacy setup and belong to the first
admin unless that admin has saved their own connection.

User-entered base URLs pass the outbound check (app/netguard.py) when saved
and before each use. The env connection is operator configuration and is
trusted as-is.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import crypto, netguard
from app.config import settings
from app.models.ai import ImmichConnection
from app.models.user import Role, User
from app.services import immich

log = logging.getLogger("tbr.immich")


@dataclass
class OwnedConnection:
    owner_id: uuid.UUID
    conn: immich.Connection
    trusted: bool  # from the environment, not typed in by a user


async def env_owner(session: AsyncSession) -> User | None:
    """The first active admin: the owner of the env-configured connection."""
    return (
        await session.execute(
            select(User)
            .where(User.role == Role.admin.value, User.is_active.is_(True))
            .order_by(User.created_at)
            .limit(1)
        )
    ).scalar_one_or_none()


def _from_row(row: ImmichConnection) -> immich.Connection:
    return immich.Connection(
        base_url=row.base_url,
        api_key=crypto.decrypt(row.api_key_ciphertext, context=row.key_context()),
        album_names=tuple(row.album_list),
    )


def _demo(owner_id: uuid.UUID) -> OwnedConnection:
    return OwnedConnection(
        owner_id, immich.Connection(base_url=immich.DEMO_URL, api_key="demo-no-key-0000"), trusted=True
    )


async def all_enabled(session: AsyncSession) -> list[OwnedConnection]:
    if settings.demo:
        return []  # nothing to poll: the demo's screenshots are seeded
    out: list[OwnedConnection] = []
    rows = (
        await session.execute(
            select(ImmichConnection)
            .join(User, User.id == ImmichConnection.user_id)
            .where(ImmichConnection.enabled.is_(True), User.is_active.is_(True))
        )
    ).scalars().all()
    have_own = {r.user_id for r in rows}
    for row in rows:
        try:
            out.append(OwnedConnection(row.user_id, _from_row(row), trusted=False))
        except crypto.CryptoUnavailable:
            log.warning("immich: cannot decrypt %s's key (no master key)", row.user_id)
        except crypto.DecryptionFailed:
            log.warning("immich: %s's stored key does not decrypt", row.user_id)

    env = immich.env_connection()
    if env is not None:
        owner = await env_owner(session)
        if owner is not None and owner.id not in have_own:
            out.append(OwnedConnection(owner.id, env, trusted=True))
    return out


async def for_owner(session: AsyncSession, owner_id: uuid.UUID) -> OwnedConnection | None:
    """The connection that serves this user's screenshots (enabled or not)."""
    if settings.demo:
        return _demo(owner_id)
    row = await session.get(ImmichConnection, owner_id)
    if row is not None:
        return OwnedConnection(owner_id, _from_row(row), trusted=False)
    env = immich.env_connection()
    if env is not None:
        owner = await env_owner(session)
        if owner is not None and owner.id == owner_id:
            return OwnedConnection(owner_id, env, trusted=True)
    return None


async def check_outbound(owned: OwnedConnection) -> None:
    """Re-check a user-entered URL right before using it."""
    if owned.trusted:
        return
    try:
        await asyncio.to_thread(netguard.check, owned.conn.base_url)
    except netguard.BlockedURL as exc:
        raise immich.ImmichUnavailable(f"blocked: {exc}") from exc
