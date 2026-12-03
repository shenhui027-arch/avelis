"""MCP 分析委派按发起人与请求键复用运行。"""

import sqlalchemy as sa
from alembic import op

revision = "0039_analysis_request_key"
down_revision = "0038_job_leases"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("analysis_run", sa.Column("request_key", sa.String(128), nullable=True))
    op.add_column("analysis_run", sa.Column("request_fingerprint", sa.String(64), nullable=True))
    op.create_index(
        "uq_analysis_run_request_key",
        "analysis_run",
        ["user_id", "request_key"],
        unique=True,
        postgresql_where=sa.text("request_key IS NOT NULL"),
        sqlite_where=sa.text("request_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_analysis_run_request_key", table_name="analysis_run")
    op.drop_column("analysis_run", "request_fingerprint")
    op.drop_column("analysis_run", "request_key")
