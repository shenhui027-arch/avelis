"""v1.7（ADR 0027）：分析产出类型、生成看板的选项与双向来源记录。"""

import sqlalchemy as sa
from alembic import op

from avelis.db import IdType, JsonType

revision = "0035_ai_dashboards"
down_revision = "0034_shared_dashboards"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("analysis_run", sa.Column("deliverable", sa.String(16), server_default="report", nullable=False))
    op.add_column("analysis_run", sa.Column("deliverable_options", JsonType, server_default="{}", nullable=False))
    op.add_column("analysis_run", sa.Column("dashboard_id", IdType, nullable=True))
    op.add_column("dashboard", sa.Column("origin_run_id", IdType, nullable=True))
    op.create_check_constraint(
        op.f("ck_analysis_run_deliverable"), "analysis_run", "deliverable IN ('report', 'dashboard')"
    )
    op.create_foreign_key(
        "fk_analysis_run_dashboard_id_dashboard", "analysis_run", "dashboard", ["dashboard_id"], ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_dashboard_origin_run_id_analysis_run", "dashboard", "analysis_run", ["origin_run_id"], ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_dashboard_origin_run_id_analysis_run", "dashboard", type_="foreignkey")
    op.drop_constraint("fk_analysis_run_dashboard_id_dashboard", "analysis_run", type_="foreignkey")
    op.drop_constraint(op.f("ck_analysis_run_deliverable"), "analysis_run", type_="check")
    op.drop_column("dashboard", "origin_run_id")
    op.drop_column("analysis_run", "dashboard_id")
    op.drop_column("analysis_run", "deliverable_options")
    op.drop_column("analysis_run", "deliverable")
