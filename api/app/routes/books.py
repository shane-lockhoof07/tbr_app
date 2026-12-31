import uuid
from datetime import datetime, timezone

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import Integer, Select, and_, case, func, literal_column, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.auth import access
from app.auth.deps import current_user, require_owner_role
from app.db import get_session
from app.models.book import Book
from app.models.user import User
from app.schemas import (
    BookCreate,
    BookList,
    BookOut,
    BookSummary,
    BookUpdate,
    Counts,
    GroupedBookList,
    Filter,
    Place,
    PlaceUpdate,
    QueueOrder,
    SeriesGroup,
    Sort,
)
from app.services import labels
from app.services.dedupe import find_duplicate
from app.services.library import shelf

router = APIRouter(prefix="/api/books", tags=["books"])

# "Finished" — read or listened — written exactly as idx_books_owner_finished_added
# indexes it. SQLite matches index expressions textually, and SQLAlchemy's own
# rendering of two boolean columns ("is_read = 1 OR ...") would not match.
FINISHED = literal_column("(books.is_read OR books.is_listened)", Integer)

# Just what the list shows. Loading whole books, descriptions included, and
# then copying these out of them took most of the time of a large library.
SUMMARY = tuple(BookSummary.model_fields)
SUMMARY_COLUMNS = [getattr(Book, name) for name in SUMMARY]


def _apply_sort(stmt: Select, sort: Sort) -> Select:
    """Order the query.

    Title ordering uses lower(title) to match the expression indexes in the Book
    model — ordering by the bare column would silently miss them.
    """
    if sort is Sort.date_added_desc:
        return stmt.order_by(Book.date_added.desc(), func.lower(Book.title).asc())
    if sort is Sort.date_added_asc:
        return stmt.order_by(Book.date_added.asc(), func.lower(Book.title).asc())
    if sort is Sort.title_asc:
        return stmt.order_by(func.lower(Book.title).asc())
    if sort is Sort.title_desc:
        return stmt.order_by(func.lower(Book.title).desc())
    if sort is Sort.genre:
        # Unclassified books sort last, then by title within each genre.
        return stmt.order_by(
            Book.genre.is_(None), Book.genre.asc(), func.lower(Book.title).asc()
        )
    if sort is Sort.author:
        # Sort on the first listed author — the one shown in the UI. Books with
        # no author fall to the end rather than sorting as an empty string.
        first_author = func.lower(func.json_extract(Book.authors, "$[0]"))
        return stmt.order_by(
            func.coalesce(func.json_array_length(Book.authors), 0) == 0,
            first_author.asc(),
            func.lower(Book.title).asc(),
        )
    if sort is Sort.series:
        # Series together in reading order; standalones last.
        return stmt.order_by(
            Book.series_name.is_(None),
            Book.series_name.asc(),
            Book.series_position.asc().nullslast(),
            func.lower(Book.title).asc(),
        )
    if sort is Sort.length_asc:
        return stmt.order_by(
            Book.page_count.asc().nullslast(), func.lower(Book.title).asc()
        )
    if sort is Sort.length_desc:
        return stmt.order_by(
            Book.page_count.desc().nullslast(), func.lower(Book.title).asc()
        )
    if sort is Sort.rating_desc:
        # Unrated books last in both directions — they are not "worse than
        # everything" nor "better than everything", they are simply unjudged.
        return stmt.order_by(
            Book.rating.desc().nullslast(), func.lower(Book.title).asc()
        )
    if sort is Sort.rating_asc:
        return stmt.order_by(
            Book.rating.asc().nullslast(), func.lower(Book.title).asc()
        )
    if sort is Sort.format:
        # Groups by how the book was consumed: both, then read, listened, and
        # unfinished last. A CASE keeps the ordering explicit rather than
        # relying on how the database sorts two booleans.
        rank = case(
            (and_(Book.is_read.is_(True), Book.is_listened.is_(True)), 0),
            (Book.is_read.is_(True), 1),
            (Book.is_listened.is_(True), 2),
            else_=3,
        )
        return stmt.order_by(rank.asc(), func.lower(Book.title).asc())
    return stmt


def _apply_filters(
    stmt: Select,
    filter_: Filter,
    needs_review: bool | None,
    q: str | None,
) -> Select:
    # The shelves split on "finished" rather than is_read alone: a book that was
    # listened to is finished too, and belongs in the library.
    if filter_ is Filter.unread:
        stmt = stmt.where(FINISHED == 0)
    elif filter_ is Filter.read:
        stmt = stmt.where(FINISHED == 1)

    if needs_review is not None:
        stmt = stmt.where(Book.needs_review.is_(needs_review))

    if q:
        pattern = f"%{q.strip()}%"
        # Match any one author, not the JSON text: a search for "," must not
        # match every multi-author book.
        author = func.json_each(Book.authors).table_valued("value")
        author_match = select(1).select_from(author).where(author.c.value.ilike(pattern))
        stmt = stmt.where(
            or_(
                Book.title.ilike(pattern),
                author_match.exists(),
                Book.series_name.ilike(pattern),
            )
        )
    return stmt


async def _counts(session: AsyncSession, owner_id: uuid.UUID) -> Counts:
    """Filter-chip badge counts, computed in one pass rather than four queries."""
    stmt = select(
        func.count().filter(FINISHED == 0),
        func.count().filter(FINISHED == 1),
        func.count().filter(Book.is_listened.is_(True)),
        func.count().filter(Book.needs_review.is_(True)),
        func.count(),
    ).select_from(Book).where(Book.owner_id == owner_id)
    unread, read, listened, needs_review, total = (await session.execute(stmt)).one()
    return Counts(
        unread=unread,
        read=read,
        listened=listened,
        needs_review=needs_review,
        total=total,
    )


@router.get("", response_model=BookList | GroupedBookList)
async def list_books(
    filter: Filter = Filter.unread,
    sort: Sort = Sort.date_added_desc,
    needs_review: bool | None = None,
    group_by_series: bool = False,
    q: str | None = Query(default=None),
    owner: uuid.UUID | None = Query(
        default=None, description="Whose library; defaults to your own"
    ),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    owner_id = owner or user.id
    if not await access.can_read_library(session, user, owner_id):
        raise HTTPException(status_code=404, detail="Library not found")

    # id last: books imported together share a date_added (and can share a
    # title), and without a total order the list shuffles between requests.
    stmt = _apply_sort(
        _apply_filters(
            select(*SUMMARY_COLUMNS).where(Book.owner_id == owner_id), filter, needs_review, q
        ),
        sort,
    ).order_by(Book.id)
    books = [BookSummary.model_validate(dict(zip(SUMMARY, row))) for row in await session.execute(stmt)]
    counts = await _counts(session, owner_id)

    if not group_by_series:
        return BookList(
            books=books,
            total=len(books),
            counts=counts,
        )

    # Group in Python rather than SQL: the result set is already fully materialized,
    # and this preserves the sort order the query established for series ordering.
    series: dict[str, list[BookSummary]] = {}
    standalone: list[BookSummary] = []
    for book in books:
        if book.series_name:
            series.setdefault(book.series_name, []).append(book)
        else:
            standalone.append(book)

    groups = [
        SeriesGroup(
            name=name,
            books=sorted(items, key=lambda b: (b.series_position or 0)),
        )
        for name, items in series.items()
    ]

    return GroupedBookList(
        series=groups,
        standalone=standalone,
        total=len(books),
        counts=counts,
    )


@router.get("/{book_id}", response_model=BookOut)
async def get_book(
    book_id: uuid.UUID,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    return await access.readable_book(session, user, book_id)


@router.post("", response_model=BookOut, status_code=201)
async def create_book(
    payload: BookCreate,
    user: User = Depends(require_owner_role),
    session: AsyncSession = Depends(get_session),
):
    existing = await find_duplicate(
        session,
        owner_id=user.id,
        title=payload.title,
        authors=payload.authors,
        isbn13=payload.isbn13,
    )
    if existing is not None:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Book already in library",
                "existing_id": str(existing.id),
            },
        )

    fields = payload.model_dump(exclude_none=True)

    # A book can be created already finished — adding straight from search as
    # read or listened. Stamp the matching completion date, the same way PATCH
    # does, so it is not left null on a book that is marked done.
    now = datetime.now(timezone.utc)
    if fields.get("is_read") and "date_read" not in fields:
        fields["date_read"] = now
    if fields.get("is_listened") and "date_listened" not in fields:
        fields["date_listened"] = now

    book = Book(**fields, owner_id=user.id)
    session.add(book)
    await session.commit()
    await session.refresh(book)
    return book


@router.patch("/{book_id}", response_model=BookOut)
async def update_book(
    book_id: uuid.UUID,
    payload: BookUpdate,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    book = await access.writable_book(session, user, book_id)

    updates = payload.model_dump(exclude_unset=True)

    # Keep each completion date consistent with its flag unless the caller sets
    # it explicitly.
    now = datetime.now(timezone.utc)
    if "is_read" in updates and "date_read" not in updates:
        if updates["is_read"] and not book.is_read:
            updates["date_read"] = now
        elif not updates["is_read"]:
            updates["date_read"] = None
    if "is_listened" in updates and "date_listened" not in updates:
        if updates["is_listened"] and not book.is_listened:
            updates["date_listened"] = now
        elif not updates["is_listened"]:
            updates["date_listened"] = None

    # A finished book leaves the reading shelf.
    if updates.get("is_read") or updates.get("is_listened"):
        updates["reading_since"] = None
        updates["queue_position"] = None

    just_finished = any(updates.get(f) and not getattr(book, f) for f in ("is_read", "is_listened"))
    before = labels.value(book.title, book.authors)
    for key, value in updates.items():
        setattr(book, key, value)

    # A person has touched it: automated passes may no longer change it.
    book.locked_at = book.locked_at or now
    if "title" in updates or "authors" in updates:
        await labels.on_edit(session, book, user.id, before)
    if just_finished:
        await shelf.on_finished(session, book)

    await session.commit()
    await session.refresh(book)
    return book


async def _queue(session: AsyncSession, owner_id: uuid.UUID) -> list[Book]:
    """The owner's Up next books, in order."""
    stmt = (
        select(Book)
        .where(Book.owner_id == owner_id, Book.queue_position.is_not(None), FINISHED == 0)
        .order_by(Book.queue_position, Book.id)
    )
    return list((await session.execute(stmt)).scalars())


@router.put("/queue", status_code=204)
async def reorder_queue(
    payload: QueueOrder,
    user: User = Depends(require_owner_role),
    session: AsyncSession = Depends(get_session),
):
    """Put Up next in the given order.

    Forgiving about a list that is slightly out of date, since another device
    may have started or queued a book meanwhile: ids no longer in the queue are
    ignored, and queued books the list leaves out keep their order at the end.
    """
    rank = {book_id: i for i, book_id in enumerate(payload.ids)}
    queue = await _queue(session, user.id)
    queue.sort(key=lambda b: rank.get(b.id, len(rank)))  # stable
    for position, book in enumerate(queue):
        book.queue_position = position
    await session.commit()


@router.put("/{book_id}/place", response_model=BookOut)
async def place_book(
    book_id: uuid.UUID,
    payload: PlaceUpdate,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """Start reading a book, line it up next, or put it back on its shelf.

    Separate from PATCH because this says nothing about the book's details, so
    it must not lock them against the overnight pass.
    """
    book = await access.writable_book(session, user, book_id)
    if payload.place is not Place.shelf and (book.is_read or book.is_listened):
        raise HTTPException(status_code=409, detail="You have already finished this book")

    if payload.place is Place.reading:
        book.reading_since = book.reading_since or datetime.now(timezone.utc)
        book.queue_position = None
    elif payload.place is Place.next:
        if book.queue_position is None:
            queue = await _queue(session, user.id)
            book.queue_position = queue[-1].queue_position + 1 if queue else 0
        book.reading_since = None
    else:
        book.reading_since = None
        book.queue_position = None
    await session.commit()
    await session.refresh(book)
    return book


@router.post("/{book_id}/review", response_model=BookOut)
async def mark_reviewed(
    book_id: uuid.UUID,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    book = await access.writable_book(session, user, book_id)

    now = datetime.now(timezone.utc)
    book.needs_review = False
    book.review_reason = None
    book.reviewed_at = now
    book.locked_at = book.locked_at or now
    await labels.on_review(session, book, user.id)
    await session.commit()
    await session.refresh(book)
    return book


@router.delete("/{book_id}", status_code=204)
async def delete_book(
    book_id: uuid.UUID,
    request: Request,
    reason: Literal["not_in_image"] | None = Query(
        default=None,
        description="not_in_image: the model invented it; recorded as a training label.",
    ),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    book = await access.writable_book(session, user, book_id)
    if reason == "not_in_image" and book.immich_asset_id:
        extraction_id, said = await labels.model_value(session, book)
        labels.record(
            session, user_id=user.id, asset_id=book.immich_asset_id,
            kind=labels.LabelKind.false_positive, extraction_id=extraction_id,
            model=said or labels.value(book.title, book.authors),
        )
    audit.record(
        session, "book.deleted", request=request, actor_id=user.id,
        target_type="book", target_id=book.id,
        detail={"title": book.title, "source": book.source},
    )
    await session.delete(book)
    await session.commit()


@router.post("/{book_id}/suggestion", response_model=BookOut)
async def resolve_suggestion(
    book_id: uuid.UUID,
    action: Literal["accept", "dismiss"] = Query(),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """Accept or dismiss what the overnight model suggested for a locked book.

    Either way it becomes a label on the strong reading: accepted means the
    model was right, dismissed means the person's version stands.
    """
    book = await access.writable_book(session, user, book_id)
    suggestion = book.suggestion
    if not suggestion:
        raise HTTPException(status_code=404, detail="No suggestion for this book")
    said = labels.value(suggestion.get("title"), suggestion.get("authors"))
    if action == "accept":
        book.title = suggestion.get("title") or book.title
        book.authors = suggestion.get("authors") or book.authors
    if book.immich_asset_id:
        labels.record(
            session, user_id=user.id, asset_id=book.immich_asset_id, book_id=book.id,
            kind=labels.LabelKind.confirmed if action == "accept" else labels.LabelKind.corrected,
            extraction_id=suggestion.get("extraction_id"),
            model=said, user=labels.value(book.title, book.authors),
        )
    book.suggestion = None
    await session.commit()
    await session.refresh(book)
    return book
