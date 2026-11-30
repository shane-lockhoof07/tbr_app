from datetime import datetime, timezone

from sqlalchemy import DateTime
from sqlalchemy.types import TypeDecorator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """A timestamp that is always timezone-aware UTC in Python.

    SQLite has no timestamp type: SQLAlchemy stores text and hands back naive
    datetimes. Serialized without an offset, the browser would read those as
    local time. This stores UTC and re-attaches the zone on the way out, so the
    API keeps emitting `...+00:00` exactly as it did on Postgres.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            # A naive value can only have come from a client that omitted the
            # offset; UTC is the only sane reading.
            return value
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc)
