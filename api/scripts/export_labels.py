"""Export one person's review labels as training data (Phase 4 vision fine-tune).

    python -m scripts.export_labels --username alice --out /tmp/tbr-export

Writes two JSON Lines files into --out:

- labels.jsonl — one line per thing a person said about a model reading:
  confirmed, corrected, false_positive (not in the image), false_negative
  (missed). Each carries what the model said, what the person said, and
  which model, tier and prompt version produced the reading.
- targets.jsonl — one line per screenshot a person has judged: the books
  that are really in it (locked books from that screenshot, plus reported
  misses), next to every model reading of it. This is the supervised target.

Images are not copied. Each line names the Immich asset id and the image's
SHA-256, so the trainer fetches the pixels itself and can verify them.

Deliberately a command, not an endpoint: this is the user's own data leaving
the app, so it happens only when someone with shell access runs it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from sqlalchemy import select

from app.db import SessionLocal
from app.models.book import Book
from app.models.user import User
from app.models.work import Extraction, Label


def _line(obj) -> str:
    return json.dumps(obj, default=str, ensure_ascii=False)


async def export(username: str, out: Path) -> tuple[int, int]:
    out.mkdir(parents=True, exist_ok=True)
    async with SessionLocal() as session:
        user = (
            await session.execute(select(User).where(User.username == username.lower()))
        ).scalar_one_or_none()
        if user is None:
            sys.exit(f"No user {username!r}")

        extractions = {
            e.id: e
            for e in (
                await session.execute(select(Extraction).where(Extraction.owner_id == user.id))
            ).scalars()
        }
        labels = (
            await session.execute(
                select(Label).where(Label.user_id == user.id).order_by(Label.id)
            )
        ).scalars().all()

        with (out / "labels.jsonl").open("w", encoding="utf-8") as f:
            for label in labels:
                e = extractions.get(label.extraction_id)
                f.write(_line({
                    "asset_id": label.asset_id,
                    "image_sha256": e.image_sha256 if e else None,
                    "kind": label.kind,
                    "model_value": label.model_value,
                    "user_value": label.user_value,
                    "model": e.model if e else None,
                    "tier": e.tier if e else None,
                    "prompt_version": e.prompt_version if e else None,
                    "at": label.at,
                }) + "\n")

        # Ground truth per screenshot: the person's books from it, where the
        # person has judged them (locked), plus what they said was missed.
        books = (
            await session.execute(
                select(Book).where(
                    Book.owner_id == user.id,
                    Book.immich_asset_id.is_not(None),
                    Book.locked_at.is_not(None),
                )
            )
        ).scalars().all()
        truth: dict[str, list[dict]] = {}
        for b in books:
            truth.setdefault(b.immich_asset_id, []).append(
                {"title": b.title, "author": (b.authors or [""])[0]}
            )
        for label in labels:
            if label.kind == "false_negative" and label.user_value:
                bucket = truth.setdefault(label.asset_id, [])
                if label.user_value not in bucket:
                    bucket.append(label.user_value)

        by_asset: dict[str, list[Extraction]] = {}
        for e in extractions.values():
            by_asset.setdefault(e.asset_id, []).append(e)

        with (out / "targets.jsonl").open("w", encoding="utf-8") as f:
            for asset_id, target in sorted(truth.items()):
                readings = sorted(by_asset.get(asset_id, []), key=lambda e: e.version)
                f.write(_line({
                    "asset_id": asset_id,
                    "image_sha256": next((e.image_sha256 for e in readings if e.image_sha256), None),
                    "books": target,
                    "readings": [
                        {"version": e.version, "tier": e.tier, "model": e.model,
                         "prompt_version": e.prompt_version, "parsed": e.parsed}
                        for e in readings
                    ],
                }) + "\n")
        await session.commit()
    return len(labels), len(truth)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--username", required=True)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    n_labels, n_targets = asyncio.run(export(args.username, args.out))
    print(f"Wrote {n_labels} labels and {n_targets} screenshot targets to {args.out}")


if __name__ == "__main__":
    main()
