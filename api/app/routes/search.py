from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import require_owner_role
from app.db import get_session
from app.models.user import User
from app.schemas import SearchResult, SearchResults
from app.services import metadata
from app.services.dedupe import find_duplicate

router = APIRouter(prefix="/api/search", tags=["search"])


@router.get("", response_model=SearchResults)
async def search(
    q: str = Query(min_length=1),
    limit: int = Query(default=20, ge=1, le=40),
    user: User = Depends(require_owner_role),
    session: AsyncSession = Depends(get_session),
):
    """Search the metadata provider.

    Proxied rather than called from the browser so the provider can be swapped
    (or given an API key) without touching the frontend, and so results can be
    checked against the library in one round trip.
    """
    try:
        results = await metadata.search_books(q, limit=limit)
    except metadata.MetadataUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Book search is unavailable right now ({exc})",
        ) from exc

    # Flag what is already on a shelf, so the UI can say "in your library"
    # rather than letting the user add it and get a 409 back.
    #
    # Sequential, not gathered: an AsyncSession wraps a single connection and
    # does not support concurrent statements on it.
    existing = [
        await find_duplicate(
            session,
            owner_id=user.id,
            title=r["title"],
            authors=r["authors"],
            isbn13=r["isbn13"],
        )
        for r in results
    ]

    return SearchResults(
        query=q,
        results=[
            SearchResult(
                **r,
                existing_id=match.id if match else None,
            )
            for r, match in zip(results, existing)
        ],
    )
