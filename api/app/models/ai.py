"""AI providers, per-route model policy, usage accounting, and per-user Immich.

Secrets (API keys) are stored only encrypted (app/crypto.py), and only their
last four characters are ever shown back.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Float,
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


class ProviderKind(str, enum.Enum):
    anthropic = "anthropic"
    # Anything speaking the OpenAI chat-completions dialect: Ollama, vLLM,
    # llama.cpp server, LM Studio. Used for local models.
    openai_compatible = "openai_compatible"
    # Local models behind model-hub, the home's GPU queue. The key is the
    # app token from `model-hub client-add tbr --role app`.
    model_hub = "model_hub"


class Policy(str, enum.Enum):
    # Fast model now; the strong model re-runs it overnight.
    fast_then_refine = "fast_then_refine"
    strong_only = "strong_only"
    fast_only = "fast_only"


class Tier(str, enum.Enum):
    fast = "fast"
    strong = "strong"


class AIProvider(Base):
    __tablename__ = "ai_providers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # Null means the provider's own default (api.anthropic.com).
    base_url: Mapped[str | None] = mapped_column(Text)
    # Null for keyless endpoints (a local Ollama).
    api_key_ciphertext: Mapped[str | None] = mapped_column(Text)
    key_last4: Mapped[str | None] = mapped_column(String(4))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    def key_context(self) -> str:
        return f"ai_provider:{self.id}:api_key"


class AIRoute(Base):
    """How one AI task is run. Absent row = env/defaults (app/services/ai/config.py)."""

    __tablename__ = "ai_routes"

    route: Mapped[str] = mapped_column(String(64), primary_key=True)
    policy: Mapped[str] = mapped_column(String(32), nullable=False)
    fast_provider_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("ai_providers.id", ondelete="SET NULL")
    )
    fast_model: Mapped[str | None] = mapped_column(String(128))
    fast_effort: Mapped[str | None] = mapped_column(String(16))
    # Refusal fallback: None/"default" = let Anthropic choose by refusal
    # category, "off" = none, anything else = that specific model.
    fast_fallback: Mapped[str | None] = mapped_column(String(128))
    strong_provider_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("ai_providers.id", ondelete="SET NULL")
    )
    strong_model: Mapped[str | None] = mapped_column(String(128))
    strong_effort: Mapped[str | None] = mapped_column(String(16))
    strong_fallback: Mapped[str | None] = mapped_column(String(128))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class AICall(Base):
    """One model call: what it cost, how long it took, whether it worked."""

    __tablename__ = "ai_calls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    route: Mapped[str] = mapped_column(String(64), nullable=False)
    tier: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("ai_providers.id", ondelete="SET NULL")
    )
    provider_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    job_id: Mapped[int | None] = mapped_column(Integer)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    error_class: Mapped[str | None] = mapped_column(String(64))
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    est_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        Index("idx_ai_calls_user_at", "user_id", "at"),
        Index("idx_ai_calls_at", "at"),
    )


class UserLimit(Base):
    """A per-user monthly spend cap that overrides the default."""

    __tablename__ = "user_limits"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    monthly_usd: Mapped[float] = mapped_column(Float, nullable=False)


class AppSetting(Base):
    """Small key/value settings an admin changes at runtime."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, nullable=False)


class ImmichConnection(Base):
    """A user's own Immich server, key and watched albums."""

    __tablename__ = "immich_connections"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    base_url: Mapped[str] = mapped_column(Text, nullable=False)
    api_key_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    key_last4: Mapped[str | None] = mapped_column(String(4))
    # Comma-separated album names.
    album_names: Mapped[str] = mapped_column(
        Text, nullable=False, default="TBR Inbox", server_default=text("'TBR Inbox'")
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    def key_context(self) -> str:
        return f"immich_connection:{self.user_id}:api_key"

    @property
    def album_list(self) -> list[str]:
        return [n.strip() for n in self.album_names.split(",") if n.strip()]
