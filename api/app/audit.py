"""Write audit events in the caller's transaction."""

import uuid

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.sessions import client_ip
from app.models.user import AuditEvent


def record(
    session: AsyncSession,
    action: str,
    *,
    request: Request | None = None,
    actor_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: object | None = None,
    detail: dict | None = None,
    success: bool = True,
) -> None:
    """Add an event. It commits with the change it describes, or not at all."""
    session.add(
        AuditEvent(
            action=action,
            actor_id=actor_id,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            ip=client_ip(request) if request else None,
            detail=detail,
            success=success,
        )
    )
