"""Persist signed-out and rotated session identifiers across cache outages."""

import sqlalchemy as sa
from alembic import op

revision = "0044_session_revocations"
down_revision = "0043_client_action_receipts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "session_revocation",
        sa.Column("jti", sa.String(32), primary_key=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_session_revocation_expires_at", "session_revocation", ["expires_at"])


def downgrade() -> None:
    # A rollback must not make a signed-out session valid again if Redis is unavailable.
    op.execute("LOCK TABLE session_revocation IN EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM session_revocation WHERE expires_at > now() AT TIME ZONE 'UTC') THEN
                RAISE EXCEPTION 'Cannot downgrade while revoked sessions are unexpired';
            END IF;
        END
        $$;
    """)
    op.drop_table("session_revocation")
