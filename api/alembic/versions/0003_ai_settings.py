"""AI providers and routes, usage accounting, spend limits, per-user Immich.

Revision ID: 0003_ai_settings
Revises: 0002_users_and_roles
Create Date: 2026-11-29
"""

import sqlalchemy as sa
from alembic import op

revision = "0003_ai_settings"
down_revision = "0002_users_and_roles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_providers",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(64), nullable=False, unique=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("base_url", sa.Text()),
        sa.Column("api_key_ciphertext", sa.Text()),
        sa.Column("key_last4", sa.String(4)),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "ai_routes",
        sa.Column("route", sa.String(64), primary_key=True),
        sa.Column("policy", sa.String(32), nullable=False),
        sa.Column("fast_provider_id", sa.Integer(), sa.ForeignKey("ai_providers.id", ondelete="SET NULL")),
        sa.Column("fast_model", sa.String(128)),
        sa.Column("fast_effort", sa.String(16)),
        sa.Column("strong_provider_id", sa.Integer(), sa.ForeignKey("ai_providers.id", ondelete="SET NULL")),
        sa.Column("strong_model", sa.String(128)),
        sa.Column("strong_effort", sa.String(16)),
        sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "ai_calls",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("route", sa.String(64), nullable=False),
        sa.Column("tier", sa.String(16), nullable=False),
        sa.Column("provider_id", sa.Integer(), sa.ForeignKey("ai_providers.id", ondelete="SET NULL")),
        sa.Column("provider_kind", sa.String(32), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("job_id", sa.Integer()),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("error_class", sa.String(64)),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("est_cost_usd", sa.Float(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
    )
    op.create_index("idx_ai_calls_user_at", "ai_calls", ["user_id", "at"])
    op.create_index("idx_ai_calls_at", "ai_calls", ["at"])
    op.create_table(
        "user_limits",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("monthly_usd", sa.Float(), nullable=False),
    )
    op.create_table(
        "app_settings",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", sa.JSON(), nullable=False),
    )
    op.create_table(
        "immich_connections",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("base_url", sa.Text(), nullable=False),
        sa.Column("api_key_ciphertext", sa.Text(), nullable=False),
        sa.Column("key_last4", sa.String(4)),
        sa.Column("album_names", sa.Text(), nullable=False, server_default=sa.text("'TBR Inbox'")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("immich_connections")
    op.drop_table("app_settings")
    op.drop_table("user_limits")
    op.drop_table("ai_calls")
    op.drop_table("ai_routes")
    op.drop_table("ai_providers")
