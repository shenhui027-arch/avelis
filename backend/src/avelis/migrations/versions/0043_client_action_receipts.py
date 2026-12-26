"""Keep UI receipts out of the analysis executor's sequence space."""

import sqlalchemy as sa
from alembic import op

revision = "0043_client_action_receipts"
down_revision = "0042_dashboard_presentation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "client_action_receipt",
        sa.Column("run_id", sa.String(32), sa.ForeignKey("analysis_run.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("action_id", sa.String(64), primary_key=True),
        sa.Column("step_seq", sa.Integer(), nullable=False),
        sa.Column("tool", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("recorded_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("client_action_receipt")
