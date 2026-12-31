"""Book extraction from screenshots, via Claude vision.

A screenshot can carry book information in two quite different ways, and often
both at once:

- **Cover art** — a shelf photo, a carousel of covers, a book held to camera.
  The title is read off the jacket, and the author is often smaller or absent.
- **Text** — a TikTok caption, on-screen captions, a "5 books that..." list,
  a Goodreads screenshot. The title is written out, sometimes without any cover
  in frame at all.

These need different reading strategies, so the model is asked to establish
what it is looking at *before* it names any books. The response is ordered
context-then-books deliberately: the model writes its reading of the image
first, and the titles that follow are conditioned on it. That ordering is the
whole point of the schema — reversing it would let the model commit to titles
before considering what the image actually is.

The context is also stored on the asset record, so a bad extraction can be
understood after the fact rather than guessed at.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any


from app.models.ai import Tier
from app.services.ai import router
from app.services import images
from app.services.ai.base import ProviderError, VisionRequest


# Screenshots are small and the reply is a short JSON object; this is generous.
MAX_TOKENS = 2048


class ExtractionUnavailable(RuntimeError):
    """The vision model could not be used, or returned something unusable."""

    def __init__(self, message: str, error_class: str = "unexpected"):
        super().__init__(message)
        self.error_class = error_class


SYSTEM = """You identify books in screenshots so they can be added to a personal reading list.

A screenshot carries book information in one of two ways, sometimes both:

- COVER ART — a shelf, a carousel of covers, a book held to camera. Read the
  title off the jacket. The author is usually in smaller type and may be absent
  or cut off. Do not invent one.
- TEXT — a TikTok or Reels caption, on-screen text, a "books that..." list, a
  Goodreads or StoryGraph screenshot. Titles are written out, often numbered or
  bulleted, and often with no cover visible at all.

Work in this order:

1. Read the whole image first and establish the context: what kind of image is
   it, what does any caption or on-screen text actually say, and what is the
   theme tying the books together (a genre, a mood, "books that made me cry").
2. Only then identify the books, using that context to disambiguate. A bare
   title like "Circe" or "Home" is far easier to place correctly once you know
   the caption said "greek mythology retellings".

Rules:

- Report every distinct book you are reasonably confident about. A carousel or
  a list may hold several; a single cover holds one.
- The same book shown as a cover AND named in the caption is ONE book, not two.
- Transcribe titles as written. Do not translate, expand, or tidy them.
- Omit the author rather than guessing. A wrong author is worse than none,
  because it sends the metadata lookup to the wrong book.
- Ignore books that are only incidentally present — a shelf blurred in the
  background of a selfie is not a recommendation.
- If there are no books at all, return an empty list. That is a normal outcome,
  not a failure.

For each book, `evidence` says where you saw it ("cover, second from left",
"caption line 3"), and `confidence` is your certainty that the title is correct
and that the book was genuinely being recommended."""

TOOL = {
    "name": "record_books",
    "description": "Record the screenshot's context and the books found in it.",
    "input_schema": {
        "type": "object",
        "properties": {
            "context": {
                "type": "object",
                "description": "Your reading of the image, established before identifying books.",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": [
                            "cover_art",
                            "caption_text",
                            "cover_and_text",
                            "reading_app",
                            "other",
                            "no_books",
                        ],
                        "description": "Where the book information lives in this image.",
                    },
                    "text_content": {
                        "type": "string",
                        "description": "Any caption or on-screen text, transcribed. Empty if none.",
                    },
                    "theme": {
                        "type": "string",
                        "description": "What ties the books together, if anything: a genre, a mood, a list premise.",
                    },
                    "notes": {
                        "type": "string",
                        "description": "Anything that affected how you read the image — occlusion, unusual layout, ambiguity.",
                    },
                },
                "required": ["kind", "text_content", "theme", "notes"],
                "additionalProperties": False,
            },
            "books": {
                "type": "array",
                "description": "Books being recommended or shown. Empty is a valid answer.",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "As written."},
                        "author": {
                            "type": "string",
                            "description": "Empty string if not visible. Never guess.",
                        },
                        "evidence": {
                            "type": "string",
                            "description": "Where in the image you saw it.",
                        },
                        "confidence": {
                            "type": "number",
                            "description": "0-1: certainty the title is right and the book was genuinely featured.",
                        },
                    },
                    "required": ["title", "author", "evidence", "confidence"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["context", "books"],
        "additionalProperties": False,
    },
}


@dataclass
class Candidate:
    title: str
    author: str | None
    evidence: str = ""
    confidence: float = 0.0


@dataclass
class Extraction:
    """What the model made of one screenshot."""

    kind: str
    text_content: str
    theme: str
    notes: str
    books: list[Candidate] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)
    # Which model produced this, and on which tier: kept with every stored
    # extraction so fast and strong readings of one image can be compared.
    model: str = ""
    tier: str = ""

    @property
    def found_books(self) -> bool:
        return bool(self.books)


def _media_type(image: bytes) -> str:
    """Sniff the format from magic bytes; Immich serves JPEG, PNG, HEIC and WebP."""
    if image.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if image.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if image.startswith(b"GIF8"):
        return "image/gif"
    if image[:4] == b"RIFF" and image[8:12] == b"WEBP":
        return "image/webp"
    # HEIC and anything else: the API rejects unsupported types, and the poller
    # records that as a failed asset rather than crashing the loop.
    return "image/jpeg"


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def parse_tool_input(payload: dict[str, Any]) -> Extraction:
    """Turn the model's tool input into an Extraction, defensively.

    A schema does not guarantee well-formed content, so every field is coerced
    and out-of-range confidences are clamped rather than trusted.
    """
    ctx = payload.get("context") or {}
    books: list[Candidate] = []

    for item in payload.get("books") or []:
        title = _clean(item.get("title"))
        if not title:
            # Without a title there is nothing to look up.
            continue
        author = _clean(item.get("author")) or None
        try:
            confidence = float(item.get("confidence", 0))
        except (TypeError, ValueError):
            confidence = 0.0
        books.append(
            Candidate(
                title=title,
                author=author,
                evidence=_clean(item.get("evidence")),
                confidence=min(max(confidence, 0.0), 1.0),
            )
        )

    return Extraction(
        kind=_clean(ctx.get("kind")) or "other",
        text_content=_clean(ctx.get("text_content")),
        theme=_clean(ctx.get("theme")),
        notes=_clean(ctx.get("notes")),
        books=books,
        raw=payload,
    )


PROMPT = (
    "Identify the books in this screenshot. Establish the context first, then "
    "the books, and record both with the record_books tool."
)
ROUTE = "extract_books"
# Bump when SYSTEM, PROMPT or the tool schema change, so stored readings and
# training labels record which instructions produced them.
PROMPT_VERSION = "2026-11-29.1"


async def extract_books(
    image: bytes,
    *,
    user_id: uuid.UUID,
    tier: Tier | None = None,
    job_id: int | None = None,
) -> Extraction:
    """Read one screenshot and return its context and the books in it.

    Which model runs, and whether this user may spend on it, is the router's
    call (app/services/ai/router.py). `tier=None` means "whatever the route's
    policy runs first".
    """
    try:
        image, media_type = await asyncio.to_thread(images.prepare, image)
    except images.BadImage as exc:
        raise ExtractionUnavailable(str(exc), "bad_image") from exc

    if tier is None:
        tier = await router.first_tier(ROUTE)

    request = VisionRequest(
        system=SYSTEM,
        image=image,
        media_type=media_type,
        prompt=PROMPT,
        tool_name=TOOL["name"],
        tool_description=TOOL["description"],
        schema=TOOL["input_schema"],
        max_tokens=MAX_TOKENS,
    )
    try:
        result = await router.run_vision(ROUTE, tier, request, user_id=user_id, job_id=job_id)
    except ProviderError as exc:
        raise ExtractionUnavailable(str(exc), exc.error_class) from exc

    if result.data is not None:
        extraction = parse_tool_input(result.data)
    else:
        # No tool call: usually means the model saw no books and said so in prose.
        extraction = Extraction(
            kind="no_books",
            text_content="",
            theme="",
            notes=_clean(result.text)[:300],
            books=[],
            raw={"no_tool_use": True, "text": result.text},
        )
    extraction.model = result.model
    extraction.tier = tier.value
    return extraction


__all__ = [
    "Candidate",
    "Extraction",
    "ExtractionUnavailable",
    "extract_books",
    "parse_tool_input",
]
