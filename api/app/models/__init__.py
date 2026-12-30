"""Importing this package registers every table on Base.metadata."""

from app.models import ai, book, library, user, work  # noqa: F401
