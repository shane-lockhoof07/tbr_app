"""A small persistent job queue, run in-process.

Jobs live in the `jobs` table, so they survive restarts. One worker loop runs
inside the API process; that is safe because the API is exactly one replica,
and the claim below is atomic anyway.

When a job may run:
- inside the nightly window (REFINE_WINDOW, default 01:00-06:00 in TIMEZONE),
  when the PC is idle and slow, strong models are acceptable; or
- once its deadline has passed (default 48 h), so nothing waits forever when
  the overnight machine is off — it then runs on whatever the route's strong
  tier is configured to use.

A claimed job holds a lease (`locked_until`). If the process dies mid-job the
lease expires and the job is picked up again. A job may outlast its lease (a
local model can take most of an hour): the one worker claims nothing else
until it is done.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import SessionLocal
from app.models.work import Job, JobStatus

log = logging.getLogger("tbr.jobs")

LEASE = timedelta(minutes=10)
MAX_ATTEMPTS = 3
POLL_SECONDS = 60

# Swappable in tests.
sessionmaker = SessionLocal


class RetryLater(Exception):
    """Not a failure: try again after `delay` without spending an attempt
    (e.g. the user's monthly AI limit is used up)."""

    def __init__(self, reason: str, delay: timedelta):
        super().__init__(reason)
        self.delay = delay


Handler = Callable[[Job], Awaitable[None]]
HANDLERS: dict[str, Handler] = {}


def handler(kind: str):
    def register(fn: Handler) -> Handler:
        HANDLERS[kind] = fn
        return fn

    return register


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


SCHEDULE_KEY = "refine_schedule"


async def schedule(session: AsyncSession) -> tuple[str, str]:
    """(window, timezone): set in the admin UI, else from the environment."""
    from app.models.ai import AppSetting

    row = await session.get(AppSetting, SCHEDULE_KEY)
    if row is not None:
        return row.value["window"], row.value["timezone"]
    return settings.refine_window, settings.timezone


def validate_schedule(window: str, tz: str) -> str | None:
    """Why the schedule is invalid, or None."""
    try:
        start, end = parse_window(window)
    except ValueError:
        return "Window must look like 01:00-06:00"
    if start == end:
        return "Window start and end must differ"
    try:
        ZoneInfo(tz)
    except (ValueError, KeyError, Exception):
        return f"Unknown time zone {tz!r}; use a name like America/Denver"
    return None


def parse_window(spec: str) -> tuple[time, time]:
    start, _, end = spec.partition("-")
    return time.fromisoformat(start.strip()), time.fromisoformat(end.strip())


def in_window(now: datetime, spec: str | None = None, tz: str | None = None) -> bool:
    start, end = parse_window(spec or settings.refine_window)
    local = now.astimezone(ZoneInfo(tz or settings.timezone)).time()
    if start <= end:
        return start <= local < end
    return local >= start or local < end  # window crosses midnight


def enqueue(
    session: AsyncSession,
    kind: str,
    payload: dict,
    *,
    user_id: uuid.UUID | None,
    deadline: timedelta | None = None,
) -> Job:
    now = utcnow()
    job = Job(
        kind=kind,
        payload=payload,
        user_id=user_id,
        not_before=now,
        deadline=now + (deadline or timedelta(hours=settings.refine_deadline_hours)),
    )
    session.add(job)
    return job


async def claim(session: AsyncSession, now: datetime, *, window_open: bool) -> Job | None:
    """Atomically take the next runnable job, or None."""
    runnable = or_(
        Job.status == JobStatus.pending.value,
        # An abandoned lease: the worker died while running it.
        (Job.status == JobStatus.running.value) & (Job.locked_until < now),
    )
    eligible = Job.not_before <= now
    if not window_open:
        eligible = eligible & (Job.deadline <= now)
    candidate = (
        select(Job.id).where(runnable, eligible).order_by(Job.deadline, Job.id).limit(1)
    ).scalar_subquery()
    # One statement: the UPDATE both picks and takes the job, so two workers
    # (which should never exist) still could not take the same one.
    result = await session.execute(
        update(Job)
        .where(Job.id == candidate)
        .values(
            status=JobStatus.running.value,
            locked_until=now + LEASE,
            attempts=Job.attempts + 1,
            started_at=now,
        )
        .returning(Job.id)
    )
    job_id = result.scalar_one_or_none()
    await session.commit()
    if job_id is None:
        return None
    return await session.get(Job, job_id, populate_existing=True)


async def _finish(job_id: int, **values) -> None:
    async with sessionmaker() as session:
        await session.execute(update(Job).where(Job.id == job_id).values(**values))
        await session.commit()


async def run_one(now: datetime | None = None) -> bool:
    """Run at most one job. Returns whether one ran."""
    now = now or utcnow()
    async with sessionmaker() as session:
        window, tz = await schedule(session)
        job = await claim(session, now, window_open=in_window(now, window, tz))
    if job is None:
        return False

    fn = HANDLERS.get(job.kind)
    try:
        if fn is None:
            raise RuntimeError(f"no handler for job kind {job.kind!r}")
        await fn(job)
    except RetryLater as exc:
        await _finish(
            job.id,
            status=JobStatus.pending.value,
            attempts=job.attempts - 1,
            not_before=utcnow() + exc.delay,
            locked_until=None,
            last_error=str(exc)[:500],
        )
        log.info("job %s deferred: %s", job.id, exc)
    except Exception as exc:  # noqa: BLE001 - a job failure must not kill the worker
        final = job.attempts >= MAX_ATTEMPTS
        await _finish(
            job.id,
            status=(JobStatus.failed if final else JobStatus.pending).value,
            # Exponential backoff between attempts: 5, 20 minutes.
            not_before=utcnow() + timedelta(minutes=5 * 4 ** (job.attempts - 1)),
            locked_until=None,
            last_error=f"{type(exc).__name__}: {exc}"[:500],
            finished_at=utcnow() if final else None,
        )
        log.warning("job %s (%s) attempt %s failed: %s", job.id, job.kind, job.attempts, exc)
    else:
        await _finish(
            job.id, status=JobStatus.done.value, finished_at=utcnow(),
            locked_until=None, last_error=None,
        )
    return True


async def work_forever() -> None:
    log.info("jobs: worker started (window %s %s)", settings.refine_window, settings.timezone)
    while True:
        try:
            while await run_one():
                pass
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("jobs: unexpected error, continuing")
        await asyncio.sleep(POLL_SECONDS)


async def counts(session: AsyncSession) -> dict[str, int]:
    rows = await session.execute(select(Job.status, func.count()).group_by(Job.status))
    return {status: n for status, n in rows.all()}


async def run_pending_now(session: AsyncSession) -> int:
    """Make every pending job due immediately (an admin's "run now")."""
    now = utcnow()
    result = await session.execute(
        update(Job)
        .where(Job.status == JobStatus.pending.value)
        .values(deadline=now, not_before=now)
    )
    await session.commit()
    return result.rowcount or 0
