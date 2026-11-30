"""Storing model readings of screenshots, one version per pass."""

from __future__ import annotations

import hashlib
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.work import Extraction
from app.services import extract


def summary(result: extract.Extraction) -> dict:
    """The stored form of one reading: its context and every candidate."""
    return {
        "context": {
            "kind": result.kind,
            "text_content": result.text_content[:1000],
            "theme": result.theme,
            "notes": result.notes,
        },
        "books": [
            {
                "title": c.title,
                "author": c.author,
                "evidence": c.evidence,
                "confidence": c.confidence,
            }
            for c in result.books
        ],
    }


def sha256(image: bytes) -> str:
    return hashlib.sha256(image).hexdigest()


async def save(
    session: AsyncSession,
    *,
    owner_id: uuid.UUID,
    asset_id: str,
    result: extract.Extraction,
    image_sha256: str | None,
    job_id: int | None = None,
) -> Extraction:
    latest = (
        await session.execute(
            select(func.max(Extraction.version)).where(Extraction.asset_id == asset_id)
        )
    ).scalar()
    row = Extraction(
        asset_id=asset_id,
        owner_id=owner_id,
        version=(latest + 1) if latest is not None else 1,
        tier=result.tier or "unknown",
        model=result.model or "unknown",
        prompt_version=extract.PROMPT_VERSION,
        image_sha256=image_sha256,
        parsed=summary(result),
        job_id=job_id,
    )
    session.add(row)
    await session.flush()
    return row
