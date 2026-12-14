"""User management and the audit log. Admin only.

Admins manage accounts; they do not get to read anyone's books through here.
Nothing on this router returns book data.
"""

import asyncio
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.auth import passwords, sessions
from app.auth.deps import require_admin
from app.config import settings
from app.db import get_session
from app.models.user import AuditEvent, Role, User
from app.schemas_auth import (
    AuditOut,
    AuditPage,
    PasswordReset,
    UserCreate,
    UserOut,
    UserUpdate,
)
from app.updates import UpdateError, Updates

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/jobs")
async def list_jobs(
    admin: User = Depends(require_admin), session: AsyncSession = Depends(get_session)
):
    """Background work: how much is queued, and the latest jobs."""
    from app.models.work import Job
    from app.services import jobs as job_queue

    recent = (
        await session.execute(
            select(Job, User.username)
            .outerjoin(User, User.id == Job.user_id)
            .order_by(Job.id.desc())
            .limit(30)
        )
    ).all()
    window, tz = await job_queue.schedule(session)
    return {
        "counts": await job_queue.counts(session),
        "window": window,
        "timezone": tz,
        "window_open_now": job_queue.in_window(job_queue.utcnow(), window, tz),
        "recent": [
            {
                "id": j.id, "kind": j.kind, "status": j.status, "attempts": j.attempts,
                "user": username, "created_at": j.created_at, "deadline": j.deadline,
                "finished_at": j.finished_at, "last_error": j.last_error,
            }
            for j, username in recent
        ],
    }


class Schedule(BaseModel):
    window: str = Field(max_length=13)  # "HH:MM-HH:MM"
    timezone: str = Field(max_length=64)  # IANA name, e.g. America/Denver


@router.put("/jobs/schedule")
async def set_schedule(
    body: Schedule,
    request: Request,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    """When the overnight pass may run, in a given time zone."""
    from app.models.ai import AppSetting
    from app.services import jobs as job_queue

    window = body.window.replace(" ", "")
    problem = job_queue.validate_schedule(window, body.timezone)
    if problem:
        raise HTTPException(422, detail=problem)
    row = await session.get(AppSetting, job_queue.SCHEDULE_KEY)
    if row is None:
        row = AppSetting(key=job_queue.SCHEDULE_KEY, value={})
        session.add(row)
    row.value = {"window": window, "timezone": body.timezone}
    audit.record(
        session, "jobs.schedule_set", request=request, actor_id=admin.id, detail=dict(row.value)
    )
    await session.commit()
    return {
        "window": window,
        "timezone": body.timezone,
        "window_open_now": job_queue.in_window(job_queue.utcnow(), window, body.timezone),
    }


@router.post("/jobs/run-now")
async def run_jobs_now(
    request: Request,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    """Make every queued job due now instead of waiting for the night."""
    from app.services import jobs as job_queue

    n = await job_queue.run_pending_now(session)
    audit.record(session, "jobs.run_now", request=request, actor_id=admin.id, detail={"jobs": n})
    await session.commit()
    return {"queued_now": n}


async def _get_user(session: AsyncSession, user_id: uuid.UUID) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="User not found")
    return user


async def _active_admin_count(session: AsyncSession) -> int:
    return (
        await session.execute(
            select(func.count()).select_from(User).where(
                User.role == Role.admin.value, User.is_active.is_(True)
            )
        )
    ).scalar_one()


@router.get("/users", response_model=list[UserOut])
async def list_users(
    admin: User = Depends(require_admin), session: AsyncSession = Depends(get_session)
):
    rows = await session.execute(select(User).order_by(User.created_at))
    return list(rows.scalars())


@router.post("/users", response_model=UserOut, status_code=201)
async def create_user(
    body: UserCreate,
    request: Request,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    exists = (
        await session.execute(select(User.id).where(User.username == body.username))
    ).first()
    if exists:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="That username is taken")
    try:
        password_hash = passwords.hash_password(body.password)
    except passwords.WeakPassword as exc:
        raise HTTPException(422, detail=str(exc)) from exc

    user = User(
        username=body.username,
        display_name=body.display_name,
        role=body.role.value,
        password_hash=password_hash,
    )
    session.add(user)
    await session.flush()
    audit.record(
        session, "user.created", request=request, actor_id=admin.id,
        target_type="user", target_id=user.id,
        detail={"username": user.username, "role": user.role},
    )
    await session.commit()
    return user


@router.patch("/users/{user_id}", response_model=UserOut)
async def update_user(
    user_id: uuid.UUID,
    body: UserUpdate,
    request: Request,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    user = await _get_user(session, user_id)
    changes = body.model_dump(exclude_unset=True)

    losing_admin = (
        user.role == Role.admin.value
        and user.is_active
        and (
            ("role" in changes and changes["role"] != Role.admin)
            or changes.get("is_active") is False
        )
    )
    if losing_admin and await _active_admin_count(session) <= 1:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="This is the last active admin. Make someone else an admin first.",
        )
    if user.role_enum.can_own_books and changes.get("role") == Role.viewer:
        # A viewer has no library; their books would become unreachable.
        from app.models.book import Book

        owned = (
            await session.execute(
                select(func.count()).select_from(Book).where(Book.owner_id == user.id)
            )
        ).scalar_one()
        if owned:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail=f"{user.display_name} has {owned} books; a viewer cannot own books.",
            )

    before = {k: getattr(user, k) for k in changes}
    for key, value in changes.items():
        setattr(user, key, value.value if isinstance(value, Role) else value)

    if changes.get("is_active") is False:
        await sessions.revoke_all(session, user.id)

    audit.record(
        session, "user.updated", request=request, actor_id=admin.id,
        target_type="user", target_id=user.id,
        detail={
            "before": {k: (v.value if isinstance(v, Role) else v) for k, v in before.items()},
            "after": {k: (v.value if isinstance(v, Role) else v) for k, v in changes.items()},
        },
    )
    await session.commit()
    return user


@router.post("/users/{user_id}/password", status_code=204)
async def reset_password(
    user_id: uuid.UUID,
    body: PasswordReset,
    request: Request,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    user = await _get_user(session, user_id)
    try:
        user.password_hash = passwords.hash_password(body.new_password)
    except passwords.WeakPassword as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    await sessions.revoke_all(session, user.id)
    audit.record(
        session, "user.password_reset", request=request, actor_id=admin.id,
        target_type="user", target_id=user.id,
    )
    await session.commit()


def updates() -> Updates:
    # The demo never talks to an updater.
    url, token = ("", "") if settings.demo else (settings.tbr_updater_url, settings.tbr_updater_token)
    return Updates(
        settings.app_version, "shane-lockhoof07/tbr_app", url, token, settings.tbr_update_command
    )


@router.get("/update")
async def update_status(admin: User = Depends(require_admin)):
    """This version, the newest one, and how an update is going."""
    return await asyncio.to_thread(updates().view)


class UpdateTo(BaseModel):
    to: str = Field(max_length=32)  # the version the person saw


@router.post("/update", status_code=status.HTTP_202_ACCEPTED)
async def start_update(
    body: UpdateTo,
    request: Request,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    try:
        await asyncio.to_thread(updates().start, body.to)
    except UpdateError as exc:
        raise HTTPException(exc.status, detail=exc.message) from exc
    audit.record(
        session, "app.update_started", request=request, actor_id=admin.id,
        target_type="version", target_id=body.to,
    )
    await session.commit()
    return {"to": body.to}


@router.get("/audit", response_model=AuditPage)
async def audit_log(
    before: int | None = Query(default=None, description="Return events older than this id"),
    limit: int = Query(default=100, ge=1, le=500),
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    stmt = (
        select(AuditEvent, User.username)
        .outerjoin(User, User.id == AuditEvent.actor_id)
        .order_by(AuditEvent.id.desc())
        .limit(limit + 1)
    )
    if before is not None:
        stmt = stmt.where(AuditEvent.id < before)
    rows = (await session.execute(stmt)).all()
    events = []
    for event, username in rows[:limit]:
        out = AuditOut.model_validate(event)
        out.actor_username = username
        events.append(out)
    next_before = events[-1].id if len(rows) > limit else None
    return AuditPage(events=events, next_before=next_before)
