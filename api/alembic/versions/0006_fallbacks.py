"""Per-tier refusal fallback setting on AI routes.

NULL means "default" (Anthropic picks the fallback model by refusal category),
"off" disables fallbacks, anything else names a specific fallback model.

Revision ID: 0006_fallbacks
Revises: 0005_audit_append_only
Create Date: 2026-11-30
"""

import sqlalchemy as sa
from alembic import op

revision = "0006_fallbacks"
down_revision = "0005_audit_append_only"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("ai_routes") as batch:
        batch.add_column(sa.Column("fast_fallback", sa.String(128)))
        batch.add_column(sa.Column("strong_fallback", sa.String(128)))


def downgrade() -> None:
    with op.batch_alter_table("ai_routes") as batch:
        batch.drop_column("strong_fallback")
        batch.drop_column("fast_fallback")
