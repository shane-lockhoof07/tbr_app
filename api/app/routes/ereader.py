"""The e-reader link: making one, and what it opens (services/library/ereader.py)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.auth.deps import require_owner_role
from app.config import settings
from app.db import get_session
from app.models.library import EreaderLink, ItemKind, ItemStatus, LibraryItem
from app.models.user import User
from app.services import library
from app.services.library import LibraryError, ereader, files

router = APIRouter(prefix="/api", tags=["library"])

# The secret is in the address, so it must not travel on in a Referer.
HEADERS = {
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
}


def _out(link: EreaderLink | None) -> dict:
    return {
        "on": link is not None,
        "created_at": link.created_at if link else None,
        "last_used_at": link.last_used_at if link else None,
    }


def _on() -> None:
    if not library.enabled():
        raise HTTPException(404, detail="The digital library is not set up on this server")


@router.get("/me/ereader-link")
async def my_link(user: User = Depends(require_owner_role), session: AsyncSession = Depends(get_session)):
    _on()
    return _out(await session.get(EreaderLink, user.id))


@router.post("/me/ereader-link")
async def make_link(
    request: Request, user: User = Depends(require_owner_role), session: AsyncSession = Depends(get_session)
):
    """A new link, in place of any old one. The secret is only ever in this answer."""
    _on()
    old = await session.get(EreaderLink, user.id)
    if old is not None:
        await session.delete(old)
        await session.flush()
    secret = ereader.new_secret()
    link = EreaderLink(user_id=user.id, secret_hash=ereader.hash_secret(secret))
    session.add(link)
    audit.record(
        session, "ereader_link.made", request=request, actor_id=user.id, target_type="user", target_id=user.id
    )
    await session.commit()
    # Without a base address the page fills in its own.
    return {**_out(link), "base": settings.ereader_url.rstrip("/") or None, "path": f"/r/{secret}/"}


@router.delete("/me/ereader-link", status_code=204)
async def remove_link(
    request: Request, user: User = Depends(require_owner_role), session: AsyncSession = Depends(get_session)
):
    _on()
    link = await session.get(EreaderLink, user.id)
    if link is not None:
        await session.delete(link)
        audit.record(
            session, "ereader_link.removed", request=request, actor_id=user.id, target_type="user", target_id=user.id
        )
    await session.commit()
    return Response(status_code=204)


def _closed() -> PlainTextResponse:
    return PlainTextResponse(
        "This link doesn't work. Check it for typing mistakes, or make a new one in the app under Account.\n",
        status_code=404, headers=HEADERS,
    )


# ------------------------------------------------------ what the link opens --
@router.get("/r/{secret}/", response_class=HTMLResponse)
@router.get("/r/{secret}", response_class=HTMLResponse)
async def ereader_page(secret: str, request: Request, session: AsyncSession = Depends(get_session)):
    if not library.enabled() or await ereader.person(session, secret) is None:
        return _closed()
    # Relative, as the address this is served under is the proxy's business.
    prefix = "" if request.url.path.endswith("/") else f"{secret}/"
    return HTMLResponse(ereader.page(await ereader.ebooks(session), prefix), headers=HEADERS)


@router.get("/r/{secret}/{item_id}/{name}", response_class=FileResponse)
async def ereader_file(secret: str, item_id: int, name: str, session: AsyncSession = Depends(get_session)):
    """`name` is only there for browsers that name the file after its address."""
    if not library.enabled() or await ereader.person(session, secret) is None:
        return _closed()
    item = await session.get(LibraryItem, item_id)
    if item is None or item.kind != ItemKind.ebook.value or item.status != ItemStatus.ready.value:
        return PlainTextResponse("That book is no longer in the library.\n", status_code=404, headers=HEADERS)
    try:
        path = files.epub_file(item.path)
    except LibraryError as exc:
        return PlainTextResponse(f"{exc}\n", status_code=404, headers=HEADERS)
    return FileResponse(
        path, media_type="application/epub+zip", filename=ereader.file_name(item),
        # Old browsers hand the download to another program, which may need it kept.
        headers={**HEADERS, "Cache-Control": "private"},
    )
