"""Importing this package registers every table on Base.metadata."""

from app.models import ai, book, user, work  # noqa: F401
