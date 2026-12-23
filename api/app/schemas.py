import uuid
from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class Filter(str, Enum):
    unread = "unread"
    read = "read"
    all = "all"


class Sort(str, Enum):
    date_added_desc = "date_added_desc"
    date_added_asc = "date_added_asc"
    title_asc = "title_asc"
    title_desc = "title_desc"
    genre = "genre"
    author = "author"
    series = "series"
    length_asc = "length_asc"
    length_desc = "length_desc"
    format = "format"
    rating_desc = "rating_desc"
    rating_asc = "rating_asc"


class Place(str, Enum):
    """Where an unfinished book stands: being read, up next, or on its shelf."""

    reading = "reading"
    next = "next"
    shelf = "shelf"


class BookBase(BaseModel):
    title: str = Field(min_length=1)
    authors: list[str] = Field(default_factory=list)
    isbn13: str | None = None
    isbn10: str | None = None
    cover_url: str | None = None
    cover_url_thumb: str | None = None
    page_count: int | None = None
    genre: str | None = None
    dewey_decimal: str | None = None
    series_name: str | None = None
    series_position: float | None = None
    published_year: int | None = None
    publisher: str | None = None
    description: str | None = None
    user_notes: str | None = None
    rating: float | None = Field(default=None, ge=0, le=10)


class BookCreate(BookBase):
    is_read: bool = False
    is_listened: bool = False
    source: str = "manual"
    date_added: datetime | None = None
    date_read: datetime | None = None
    date_listened: datetime | None = None
    needs_review: bool = False
    immich_asset_id: str | None = None
    extraction_confidence: float | None = None


class BookUpdate(BaseModel):
    """All fields optional — PATCH semantics.

    `is_read` is handled specially by the route: toggling it maintains `date_read`
    unless the caller sets that explicitly.
    """

    title: str | None = Field(default=None, min_length=1)
    authors: list[str] | None = None
    isbn13: str | None = None
    isbn10: str | None = None
    cover_url: str | None = None
    cover_url_thumb: str | None = None
    page_count: int | None = None
    genre: str | None = None
    dewey_decimal: str | None = None
    series_name: str | None = None
    series_position: float | None = None
    published_year: int | None = None
    publisher: str | None = None
    description: str | None = None
    user_notes: str | None = None
    rating: float | None = Field(default=None, ge=0, le=10)
    is_read: bool | None = None
    is_listened: bool | None = None
    date_read: datetime | None = None
    date_listened: datetime | None = None
    needs_review: bool | None = None


class BookOut(BookBase):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    is_read: bool
    is_listened: bool
    date_added: datetime
    date_read: datetime | None
    date_listened: datetime | None
    reading_since: datetime | None = None
    queue_position: int | None = None
    source: str
    needs_review: bool
    reviewed_at: datetime | None
    immich_asset_id: str | None
    extraction_confidence: float | None
    review_reason: str | None = None
    locked_at: datetime | None = None
    suggestion: dict | None = None
    extraction_id: int | None = None
    candidate_index: int | None = None


class BookSummary(BaseModel):
    """List-view projection.

    Omits `description` and `dewey_decimal`, which the grid and list views never
    render. Descriptions are most of a book's payload — dropping them cuts the
    unpaginated list response by roughly two thirds, which is what keeps
    returning the whole library in one request reasonable (spec 4.1).
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    authors: list[str]
    cover_url_thumb: str | None
    page_count: int | None
    genre: str | None
    series_name: str | None
    series_position: float | None
    published_year: int | None
    rating: float | None
    is_read: bool
    is_listened: bool
    date_added: datetime
    date_read: datetime | None
    date_listened: datetime | None
    reading_since: datetime | None
    queue_position: int | None
    source: str
    needs_review: bool


class PlaceUpdate(BaseModel):
    place: Place


class QueueOrder(BaseModel):
    ids: list[uuid.UUID] = Field(max_length=1000)


class Counts(BaseModel):
    # `unread` and `read` name the two shelves: unfinished, and finished by any
    # means. `read` and `listened` below count formats, which overlap when a
    # book is both.
    unread: int
    read: int
    listened: int
    needs_review: int
    total: int


class BookList(BaseModel):
    books: list[BookSummary]
    total: int
    counts: Counts


class SeriesGroup(BaseModel):
    name: str
    books: list[BookSummary]


class GroupedBookList(BaseModel):
    series: list[SeriesGroup]
    standalone: list[BookSummary]
    total: int
    counts: Counts


class SearchResult(BaseModel):
    """One candidate from the metadata provider, ready to POST to /api/books."""

    title: str
    authors: list[str] = Field(default_factory=list)
    isbn13: str | None = None
    isbn10: str | None = None
    cover_url: str | None = None
    cover_url_thumb: str | None = None
    page_count: int | None = None
    published_year: int | None = None
    publisher: str | None = None
    genre: str | None = None
    # Provider identifier, kept for debugging rather than stored.
    source_id: str | None = None
    # Set when this book is already on a shelf, so the UI can say so instead of
    # offering an add that would come back 409.
    existing_id: uuid.UUID | None = None


class SearchResults(BaseModel):
    query: str
    results: list[SearchResult]
