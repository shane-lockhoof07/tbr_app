import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import settings
from app import demo, logscrub
from app.auth import ratelimit
from app.auth.sessions import client_ip
from app.routes import admin, ai_admin, auth, books, ereader, immich, library as library_routes, me, search, shares, uploads
from app.services import ingest, jobs, library, refine  # noqa: F401 (refine registers its job)
from app.services.library import files as library_files, worker as library_worker

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("tbr")

# These log every SQL statement *with its parameters* at DEBUG, which would put
# password hashes and session-token hashes in the logs. Pinned to WARNING so
# turning on debug logging elsewhere cannot switch them on by accident.
for noisy in ("aiosqlite", "sqlalchemy.engine"):
    logging.getLogger(noisy).setLevel(logging.WARNING)

# Keys are never logged on purpose; this catches the accidental cases.
logscrub.install()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start the ingestion poller.

    It runs even when nobody has connected Immich yet, so a connection saved
    in the UI starts working on the next pass. INGEST_ENABLED=false turns it
    off entirely (tests, the public demo).
    """
    tasks = []
    if settings.demo:
        log.warning("DEMO MODE: synthetic data, canned AI, nightly reset")
        await demo.reset()
        tasks.append(asyncio.create_task(demo.reset_nightly()))
    if settings.ingest_enabled and not settings.demo:
        tasks.append(asyncio.create_task(ingest.poll_forever()))
    else:
        log.info("ingest: disabled by INGEST_ENABLED=false")
        if not settings.demo:
            tasks.append(asyncio.create_task(ingest.resume_uploads()))
    if settings.jobs_enabled:
        tasks.append(asyncio.create_task(jobs.work_forever()))
    else:
        log.info("jobs: worker disabled by JOBS_ENABLED=false")
    if library.enabled() and settings.jobs_enabled:
        try:
            library_files.prepare()
        except OSError as exc:
            # A missing disk must not take the reading list down with it.
            log.error("library: can't use LIBRARY_DIR (%s); downloads will fail until it is back", exc)
        tasks.append(asyncio.create_task(library_worker.downloads_forever()))
        tasks.append(asyncio.create_task(library_worker.upkeep_forever()))

    yield

    for task in tasks:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="TBR API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- CSRF ---
# Session cookies are SameSite=Lax, which already stops cross-site POSTs from
# carrying them in modern browsers. As a second, browser-independent layer,
# every state-changing request must carry a custom header. A cross-site form
# cannot set one, and a cross-site fetch() that sets one triggers a CORS
# preflight, which only the configured origins pass.
CSRF_HEADER = "x-requested-with"
CSRF_VALUE = "tbr"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


@app.middleware("http")
async def require_csrf_header(request: Request, call_next):
    if request.method not in SAFE_METHODS and request.headers.get(CSRF_HEADER) != CSRF_VALUE:
        return JSONResponse(
            status_code=403, content={"detail": "Missing X-Requested-With header"}
        )
    return await call_next(request)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """Headers for every API response, whatever sits in front of the API.

    API responses carry personal data and are never worth caching in a shared
    cache or the browser's back/forward history; routes that are safe to
    cache (screenshot thumbnails) set their own Cache-Control.
    """
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Cache-Control", "no-store")
    return response


# Per-address request budgets for the public demo.
_demo_all = ratelimit.SlidingWindow(limit=300, window_seconds=60)
_demo_writes = ratelimit.SlidingWindow(limit=40, window_seconds=60)


@app.middleware("http")
async def demo_guard(request: Request, call_next):
    """In the demo, refuse account/system changes and throttle each visitor."""
    if not settings.demo:
        return await call_next(request)
    if demo.blocked_write(request.method, request.url.path):
        return JSONResponse(
            status_code=403,
            content={"detail": "That's switched off in the demo, so the next visitor finds it as you did."},
        )
    ip = client_ip(request) or "unknown"
    windows = [_demo_all] + ([_demo_writes] if request.method not in SAFE_METHODS else [])
    wait = max(w.retry_after(ip) for w in windows)
    if wait:
        return JSONResponse(
            status_code=429, content={"detail": "Slow down a little."},
            headers={"Retry-After": str(wait)},
        )
    for w in windows:
        w.hit(ip)
    return await call_next(request)


@app.get("/api/demo", tags=["demo"])
async def demo_info():
    """Public: whether this is the demo, and its sign-in details if so."""
    if not settings.demo:
        return {"enabled": False}
    return {
        "enabled": True,
        "resets_at_utc": settings.demo_reset_at,
        "accounts": [
            {k: a[k] for k in ("username", "password", "role", "display_name", "about")}
            for a in demo.ACCOUNTS
        ],
    }


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    """No stack traces or internals in responses; the log has the detail."""
    log.exception("unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal error"})


app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(ai_admin.router)
app.include_router(me.router)
app.include_router(shares.router)
app.include_router(books.router)
app.include_router(search.router)
app.include_router(immich.router)
app.include_router(uploads.router)
app.include_router(library_routes.router)
app.include_router(ereader.router)


@app.get("/api/health")
async def health():
    return {"status": "ok"}
