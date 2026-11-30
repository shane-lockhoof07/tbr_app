"""Make the audit log append-only in the database itself.

The app never updates or deletes audit rows; these triggers make sure
nothing else using the app's database connection can either (a bug, a bad
migration, an injected statement). An attacker with the file can still
rewrite it, so backups remain the real record; this closes the in-app path.

One update is allowed: `actor_id` may become NULL, which is what the
foreign key's ON DELETE SET NULL does if a user is ever removed.

Revision ID: 0005_audit_append_only
Revises: 0004_jobs_extractions_labels
Create Date: 2026-11-29
"""

from alembic import op

revision = "0005_audit_append_only"
down_revision = "0004_jobs_extractions_labels"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TRIGGER audit_log_no_update
        BEFORE UPDATE OF id, at, action, target_type, target_id, ip, detail, success
        ON audit_log
        BEGIN
            SELECT RAISE(ABORT, 'audit_log is append-only');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER audit_log_actor_only_to_null
        BEFORE UPDATE OF actor_id ON audit_log
        WHEN NEW.actor_id IS NOT NULL
        BEGIN
            SELECT RAISE(ABORT, 'audit_log is append-only');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER audit_log_no_delete
        BEFORE DELETE ON audit_log
        BEGIN
            SELECT RAISE(ABORT, 'audit_log is append-only');
        END
        """
    )


def downgrade() -> None:
    for name in ("audit_log_no_update", "audit_log_actor_only_to_null", "audit_log_no_delete"):
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
