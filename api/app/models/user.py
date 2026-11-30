"""Users, sessions, sharing and the audit log.

Roles are global and describe what someone may *do*, not whose data they may
*see*. Seeing someone else's books always takes an explicit share, even for an
admin: managing the system and reading people's data are separate powers.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.types import UTCDateTime, utcnow


class Role(str, enum.Enum):
    admin = "admin"  # manages users, AI settings; has a library of their own
    member = "member"  # has a library; can share it
    viewer = "viewer"  # no library; reads libraries shared with them

    @property
    def can_own_books(self) -> bool:
        return self in (Role.admin, Role.member)


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # Stored lower-cased; login is case-insensitive.
    username: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    # argon2id. Null means "cannot log in with a password": the placeholder
    # owner created by migration 0002, or (later) an SSO-only account.
    password_hash: Mapped[str | None] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    # Reserved for single sign-on via an OIDC identity provider (the subject).
    oidc_sub: Mapped[str | None] = mapped_column(Text, unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    @property
    def role_enum(self) -> Role:
        return Role(self.role)


class UserSession(Base):
    """A signed-in browser.

    The cookie holds a random token; only its SHA-256 is stored, so a copy of
    the database is not a set of working sessions.
    """

    __tablename__ = "sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    user_agent: Mapped[str | None] = mapped_column(String(256))
    ip: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (Index("idx_sessions_user", "user_id"),)


class ShelfShare(Base):
    """Read-only access to one user's whole library."""

    __tablename__ = "shelf_shares"

    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    viewer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (Index("idx_shelf_shares_viewer", "viewer_id"),)


class AuditEvent(Base):
    """Security-relevant events. Written by the app, never updated or deleted by it."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    # Null for events with no signed-in actor (e.g. a failed login).
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str | None] = mapped_column(String(32))
    target_id: Mapped[str | None] = mapped_column(String(64))
    ip: Mapped[str | None] = mapped_column(String(64))
    detail: Mapped[dict | None] = mapped_column(JSON)
    success: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )

    __table_args__ = (
        Index("idx_audit_at", text("at DESC")),
        Index("idx_audit_actor", "actor_id"),
    )


# Append-only, enforced by the database (see migration 0005). Attached to the
# table so `create_all` (tests) builds the same triggers as the migrations.
from sqlalchemy import DDL, event  # noqa: E402

for _ddl in (
    """CREATE TRIGGER audit_log_no_update
        BEFORE UPDATE OF id, at, action, target_type, target_id, ip, detail, success
        ON audit_log
        BEGIN
            SELECT RAISE(ABORT, 'audit_log is append-only');
        END""",
    """CREATE TRIGGER audit_log_actor_only_to_null
        BEFORE UPDATE OF actor_id ON audit_log
        WHEN NEW.actor_id IS NOT NULL
        BEGIN
            SELECT RAISE(ABORT, 'audit_log is append-only');
        END""",
    """CREATE TRIGGER audit_log_no_delete
        BEFORE DELETE ON audit_log
        BEGIN
            SELECT RAISE(ABORT, 'audit_log is append-only');
        END""",
):
    event.listen(AuditEvent.__table__, "after_create", DDL(_ddl))

__all__ = ["AuditEvent", "Role", "ShelfShare", "User", "UserSession"]
