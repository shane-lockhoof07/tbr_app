"""Text normalization shared by models and services."""

import re

_PUNCT = re.compile(r"[^\w\s]")
_SPACE = re.compile(r"\s+")


def normalize(value: str) -> str:
    """Lower-case, strip punctuation, collapse whitespace.

    Used for duplicate detection: "The Song of Achilles!" and
    "the  song of achilles" normalize to the same string.
    """
    return _SPACE.sub(" ", _PUNCT.sub("", value.lower())).strip()
