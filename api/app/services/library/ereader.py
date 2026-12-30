"""A private link for an old e-reader, whose browser can't sign in or use
today's HTTPS: a plain page of the household's e-books, to download from.

The secret in the link is all it takes, so only its hash is stored, and it
opens nothing but that page and the files on it.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import unicodedata
from datetime import timedelta
from html import escape
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.library import EreaderLink, ItemKind, ItemStatus, LibraryItem
from app.models.types import utcnow
from app.models.user import Role, User

# No letters that look alike (l/1, o/0): it is typed on an e-reader's keyboard.
_ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"
_LENGTH = 20  # of 32 letters: 100 random bits
_SHAPE = re.compile(rf"[{_ALPHABET}]{{{_LENGTH}}}")

_STYLE = (
    "body{font-family:serif;font-size:20px;line-height:1.4;margin:16px;color:#000;background:#fff}"
    "h1{font-size:28px;margin:0 0 12px}ul{list-style:none;margin:0;padding:0}"
    "li{border-top:1px solid #999;padding:14px 0}small{color:#333}"
    "a{display:inline-block;border:2px solid #000;padding:8px 16px;margin-top:8px;color:#000;text-decoration:none}"
)


def new_secret() -> str:
    """In groups of four, to type: abcd-efgh-..."""
    raw = "".join(secrets.choice(_ALPHABET) for _ in range(_LENGTH))
    return "-".join(raw[i : i + 4] for i in range(0, _LENGTH, 4))


def hash_secret(secret: str) -> str | None:
    """None if it can't be one. Dashes and capitals don't matter."""
    plain = secret.strip().replace("-", "").lower()
    return hashlib.sha256(plain.encode()).hexdigest() if _SHAPE.fullmatch(plain) else None


async def person(session: AsyncSession, secret: str) -> User | None:
    """Whose link this is, if it still works. Checked on every request, so
    disabling an account closes its link too."""
    hashed = hash_secret(secret)
    if hashed is None:
        return None
    link = (await session.execute(select(EreaderLink).where(EreaderLink.secret_hash == hashed))).scalar_one_or_none()
    user = await session.get(User, link.user_id) if link else None
    if user is None or not user.is_active or user.role not in (Role.admin.value, Role.member.value):
        return None
    now = utcnow()
    if link.last_used_at is None or now - link.last_used_at > timedelta(minutes=10):
        link.last_used_at = now
        await session.commit()
    return user


async def ebooks(session: AsyncSession) -> list[LibraryItem]:
    """Newest first: the one just added is the one being fetched."""
    return list((
        await session.execute(
            select(LibraryItem)
            .where(LibraryItem.kind == ItemKind.ebook.value, LibraryItem.status == ItemStatus.ready.value)
            .order_by(LibraryItem.ready_at.desc(), LibraryItem.id.desc())
        )
    ).scalars())


def file_name(item: LibraryItem) -> str:
    """Plain letters only: old browsers don't understand the way others are sent."""
    title = unicodedata.normalize("NFKD", item.title).encode("ascii", "ignore").decode()
    return (re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-")[:60].strip("-") or f"book-{item.id}") + ".epub"


def _size(size: int) -> str:
    return f"{size / 1_000_000:.1f} MB" if size >= 100_000 else f"{max(1, round(size / 1000))} KB"


def page(items: list[LibraryItem], prefix: str) -> str:
    """Plain HTML with no script, for a browser from 2011."""
    rows = "".join(
        f"<li><b>{escape(i.title)}</b><br><small>{escape(', '.join(i.authors or []) or 'Unknown author')}"
        f" &middot; {_size(i.size_bytes)}</small><br>"
        f'<a href="{escape(prefix)}{i.id}/{quote(file_name(i))}">Download</a></li>'
        for i in items
    )
    return (
        '<!DOCTYPE html><html lang="en"><head><meta http-equiv="Content-Type" content="text/html; charset=utf-8">'
        '<meta name="viewport" content="width=device-width"><meta name="robots" content="noindex">'
        f"<title>E-books</title><style>{_STYLE}</style></head><body><h1>E-books</h1>"
        + (f"<ul>{rows}</ul>" if rows else "<p>No e-books yet. Download one in the app and it shows up here.</p>")
        + "</body></html>"
    )
