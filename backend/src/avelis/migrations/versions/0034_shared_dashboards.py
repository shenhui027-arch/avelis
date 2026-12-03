"""v1.6（ADR 0025）：共享看板、看板版本与分享；问数回答记录来源（问数或看板取数）。"""

import sqlalchemy as sa
from alembic import op

from avelis.db import IdType, JsonType, UTCDateTime

revision = "0034_shared_dashboards"
down_revision = "0033_exp_arbitration_delivery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dashboard",
        sa.Column("id", IdType, primary_key=True),
        sa.Column("owner_id", IdType, sa.ForeignKey("app_user.id"), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("current_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("status", sa.String(16), server_default="active", nullable=False),
        sa.Column("refresh_cron", sa.String(64), nullable=True),
        sa.Column("next_refresh_at", UTCDateTime(), nullable=True),
        sa.Column("paused_reason", sa.Text(), nullable=True),
        sa.Column("refresh_status", sa.String(16), nullable=True),
        sa.Column("refresh_state", JsonType, server_default="{}", nullable=False),
        sa.Column("last_refreshed_at", UTCDateTime(), nullable=True),
        sa.Column("delivery", JsonType, server_default="{}", nullable=False),
        sa.Column("created_at", UTCDateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", UTCDateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
    )
    op.create_index("ix_dashboard_owner", "dashboard", ["owner_id"])
    op.create_index("ix_dashboard_next_refresh_at", "dashboard", ["next_refresh_at"])
    op.create_table(
        "dashboard_version",
        sa.Column("id", IdType, primary_key=True),
        sa.Column("dashboard_id", IdType, sa.ForeignKey("dashboard.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("cards", JsonType, server_default="[]", nullable=False),
        sa.Column("restored_from", sa.Integer(), nullable=True),
        sa.Column("created_by", IdType, sa.ForeignKey("app_user.id"), nullable=False),
        sa.Column("created_at", UTCDateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.UniqueConstraint("dashboard_id", "version", name="uq_dashboard_version"),
    )
    op.create_table(
        "dashboard_share",
        sa.Column("id", IdType, primary_key=True),
        sa.Column("dashboard_id", IdType, sa.ForeignKey("dashboard.id"), nullable=False),
        sa.Column("principal_type", sa.String(16), nullable=False),
        sa.Column("principal_id", IdType, nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("created_by", IdType, sa.ForeignKey("app_user.id"), nullable=False),
        sa.Column("created_at", UTCDateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.UniqueConstraint("dashboard_id", "principal_type", "principal_id", name="uq_dashboard_share"),
    )
    op.create_index("ix_dashboard_share_principal", "dashboard_share", ["principal_type", "principal_id"])
    op.add_column("answer", sa.Column("origin", sa.String(16), server_default="ask", nullable=False))
    op.add_column("answer", sa.Column("origin_key", sa.String(64), nullable=True))
    op.create_index("ix_answer_origin_key", "answer", ["asked_by", "origin_key"])


def downgrade() -> None:
    op.drop_index("ix_answer_origin_key", table_name="answer")
    op.drop_column("answer", "origin_key")
    op.drop_column("answer", "origin")
    op.drop_index("ix_dashboard_share_principal", table_name="dashboard_share")
    op.drop_table("dashboard_share")
    op.drop_table("dashboard_version")
    op.drop_index("ix_dashboard_next_refresh_at", table_name="dashboard")
    op.drop_index("ix_dashboard_owner", table_name="dashboard")
    op.drop_table("dashboard")
