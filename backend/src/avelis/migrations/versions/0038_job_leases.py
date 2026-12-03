"""后台作业按尝试认领和续租。"""

import sqlalchemy as sa
from alembic import op

from avelis.db import UTCDateTime

revision = "0038_job_leases"
down_revision = "0037_catalog_scale"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("job", sa.Column("worker_id", sa.String(128), nullable=True))
    op.add_column("job", sa.Column("lease_until", UTCDateTime(), nullable=True))
    op.create_index("ix_job_running_lease", "job", ["lease_until"], postgresql_where=sa.text("status = 'running'"))


def downgrade() -> None:
    op.drop_index("ix_job_running_lease", table_name="job")
    op.drop_column("job", "lease_until")
    op.drop_column("job", "worker_id")
