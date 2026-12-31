"""Is this catalogue entry that book on the shelf?

Titles differ in ways that don't matter (accents, a leading article, a
subtitle), so they are compared by a key. The author has to agree too: plenty
of modern books share a title with an old one.
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache

from app.text import normalize

_ARTICLE = re.compile(r"^(the|a|an|le|la|les|der|die|das|el|los|las) (?=\S)")
# Where a subtitle starts. " or, " as in "Frankenstein; or, The Modern Prometheus".
_SUBTITLE = re.compile(r"\s*(?:[:;(\[\n\r]|,?\s+or,\s|\s[-\u2013\u2014]\s)")
_VERSION = re.compile(r"[,(\s]*\bversion\s+\d+\b.*$", re.I)
_DATES = re.compile(r",?\s*(?:active |approximately )?\d{3,4}\??(?: BCE?)?\s*-.*$|,\s*-?\d{3,4}\??$")
_EPITHET = re.compile(r"[,\s]+the\s+(?:younger|elder)\s*$", re.I)  # Seneca, Pliny
_SUFFIX = {"jr", "sr", "ii", "iii", "iv", "phd", "md", "esq", "pere", "fils"}


def fold(value: str) -> str:
    """Lower case, no accents or punctuation, single spaces."""
    plain = unicodedata.normalize("NFKD", value.replace("&", " and "))
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return normalize(plain.replace("-", " ").replace("_", " "))


def short_title(title: str) -> str:
    """The title without its subtitle, as written."""
    title = _VERSION.sub("", title.strip())
    head = _SUBTITLE.split(title, maxsplit=1)[0].strip(" ,.")
    return head or title


@lru_cache(maxsize=4096)  # the same shelf of titles, over and over
def title_key(title: str) -> str:
    key = fold(short_title(title)) or fold(title)
    return _ARTICLE.sub("", key)


def full_key(title: str) -> str:
    return _ARTICLE.sub("", fold(_VERSION.sub("", title)))


def name_parts(author: str) -> tuple[list[str], str]:
    """(surname words, first name), folded, from "Mary Shelley" or
    "Shelley, Mary Wollstonecraft, 1797-1851"."""
    author = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", author)
    author = _EPITHET.sub("", _DATES.sub("", author).strip(" ,")).strip(" ,")
    if "," in author:
        last, _, first = author.partition(",")
        return fold(last).split(), (fold(first).split() or [""])[0]
    words = [w for w in fold(author).split() if w not in _SUFFIX]
    return words[-1:], (words[0] if len(words) > 1 else "")


def same_author(a: str, b: str) -> str | None:
    """"sure", "maybe" (first names disagree, or the surname is spelled a
    little differently) or None."""
    (last_a, first_a), (last_b, first_b) = name_parts(a), name_parts(b)
    if not last_a or not last_b:
        return None
    initials_agree = not first_a or not first_b or first_a[0] == first_b[0]
    # Any shared word: "Cervantes Saavedra, Miguel de" is Miguel de Cervantes.
    if set(last_a) & set(last_b):
        return "sure" if initials_agree else "maybe"
    # Filed under another surname: "Bianco, Margery Williams" is Margery Williams.
    words_a, words_b = {first_a, *last_a} - {""}, {first_b, *last_b} - {""}
    all_a, all_b = (set(fold(_DATES.sub("", x)).split()) for x in (a, b))
    if (len(words_a) > 1 and words_a <= all_b) or (len(words_b) > 1 and words_b <= all_a):
        return "sure"
    # Dostoevsky, Dostoyevsky.
    close = SequenceMatcher(None, last_a[-1], last_b[-1]).ratio() >= 0.85
    if not close or not initials_agree:
        return None
    return "sure" if first_a and first_a == first_b else "maybe"


def compare(title: str, authors: list[str], other_title: str, other_authors: list[str]) -> str | None:
    """"sure", "maybe" or None (a different book)."""
    if title_key(title) != title_key(other_title):
        return None
    authors = [a for a in authors if a.strip()]
    if not authors or not other_authors:
        return "maybe"
    verdicts = {same_author(a, b) for a in authors for b in other_authors}
    if "sure" in verdicts:
        # Same author and short title, but two different subtitles can be two
        # different books ("Poems: First Series", "Poems: Second Series").
        mine, theirs = full_key(title), full_key(other_title)
        short = title_key(title)
        if mine != theirs and mine != short and theirs != short:
            return "sure" if mine.startswith(theirs) or theirs.startswith(mine) else "maybe"
        return "sure"
    return "maybe" if "maybe" in verdicts else None
