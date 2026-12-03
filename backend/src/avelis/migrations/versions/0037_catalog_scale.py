"""万表目录的子串检索与回答引用索引。"""

import logging

import sqlalchemy as sa
from alembic import op
from sqlalchemy.exc import DBAPIError

revision = "0037_catalog_scale"
down_revision = "0036_history_shards"
branch_labels = None
depends_on = None

log = logging.getLogger(__name__)
TRIGRAM = {
    "ix_asset_qualified_trgm": ("asset", "lower(catalog_name || '.' || db_name || '.' || name)"),
    "ix_asset_version_comment_trgm": ("asset_version", "lower(coalesce(comment, ''))"),
    "ix_column_version_text_trgm": ("column_version", "lower(name || ' ' || coalesce(comment, ''))"),
    "ix_metric_code_trgm": ("metric", "lower(code)"),
    "ix_metric_name_trgm": ("metric", "lower(name)"),
    "ix_metric_aliases_trgm": ("metric", "lower(aliases::text)"),
}
ANSWER_INDEX = "ix_answer_metric_version_ids_gin"


def upgrade() -> None:
    conn = op.get_bind()
    try:
        with conn.begin_nested():
            conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
    except DBAPIError as exc:
        log.warning("无法启用 pg_trgm，跳过目录三元组索引：%s", exc.orig)
        indexes = {}
    else:
        indexes = {name: (table, expr + " gin_trgm_ops") for name, (table, expr) in TRIGRAM.items()}
    indexes[ANSWER_INDEX] = ("answer", "metric_version_ids jsonb_path_ops")
    with op.get_context().autocommit_block():
        conn = op.get_bind()
        for name, (table, keys) in indexes.items():
            invalid = conn.scalar(
                sa.text("SELECT NOT indisvalid FROM pg_index WHERE indexrelid = to_regclass(:name)"),
                {"name": name},
            )
            if invalid:
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {table} USING gin ({keys})")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name in (ANSWER_INDEX, *TRIGRAM):
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
