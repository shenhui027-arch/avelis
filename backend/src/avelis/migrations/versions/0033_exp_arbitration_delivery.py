"""v1.5（ADR 0024）：经验适用条件与裁决记录、待批准时替代的原经验、定时任务投递目标、可供任务选择的订阅。"""

import sqlalchemy as sa
from alembic import op

from avelis.db import IdType, JsonType, UTCDateTime

revision = "0033_exp_arbitration_delivery"
down_revision = "0032_username_ci_unique"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("experience_version", sa.Column("applies_when", sa.Text(), nullable=True))
    op.add_column("experience", sa.Column("replaces", JsonType, server_default="[]", nullable=False))
    op.create_table(
        "experience_arbitration",
        sa.Column("id", IdType, primary_key=True),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("domain_id", IdType, sa.ForeignKey("domain.id"), nullable=True),
        sa.Column("category", sa.String(16), nullable=False),
        sa.Column("experience_a_id", IdType, sa.ForeignKey("experience.id"), nullable=False),
        sa.Column("version_a", sa.Integer(), nullable=False),
        sa.Column("experience_b_id", IdType, sa.ForeignKey("experience.id"), nullable=False),
        sa.Column("version_b", sa.Integer(), nullable=False),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("results", JsonType, server_default="[]", nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("decided_by", IdType, sa.ForeignKey("app_user.id"), nullable=False),
        sa.Column("decided_at", UTCDateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
    )
    op.create_index(
        "ix_experience_arbitration_pair",
        "experience_arbitration",
        ["experience_a_id", "version_a", "experience_b_id", "version_b"],
    )
    op.add_column("analysis_task", sa.Column("delivery", JsonType, server_default="{}", nullable=False))
    op.add_column(
        "webhook_subscription",
        sa.Column("task_selectable", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("webhook_subscription", "task_selectable")
    op.drop_column("analysis_task", "delivery")
    op.drop_index("ix_experience_arbitration_pair", table_name="experience_arbitration")
    op.drop_table("experience_arbitration")
    op.drop_column("experience", "replaces")
    op.drop_column("experience_version", "applies_when")
