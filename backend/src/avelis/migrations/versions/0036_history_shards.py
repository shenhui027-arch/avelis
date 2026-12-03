"""历史哈希链分片。原有行和链头保留在分片 0。"""

import sqlalchemy as sa
from alembic import op

from avelis.history import integrity, legacy_v1
from avelis.i18n import gettext

revision = "0036_history_shards"
down_revision = "0035_ai_dashboards"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    for table in legacy_v1.TABLES:
        name = table.name
        op.add_column(name, sa.Column("chain_shard", sa.SmallInteger(), nullable=False, server_default="0"))
        op.drop_constraint(f"uq_{name}_chain_seq", name, type_="unique")
        op.create_unique_constraint(f"uq_{name}_chain_shard_seq", name, ["chain_shard", "chain_seq"])
    if conn.execute(sa.text("UPDATE history_chain_head SET id = 0 WHERE id = 1")).rowcount != 1:
        raise RuntimeError(gettext("迁移 0036 时找不到旧链头"))
    conn.execute(
        sa.text("INSERT INTO history_chain_head (id, last_seq, last_hash) VALUES (:id, 0, :genesis)"),
        [{"id": shard, "genesis": legacy_v1.GENESIS} for shard in range(1, integrity.SHARDS)],
    )
    integrity.install(conn)


def downgrade() -> None:
    conn = op.get_bind()
    names = [t.name for t in legacy_v1.TABLES]
    # 在同一事务中冻结写入，避免检查后有新事务在其他分片封链。
    conn.execute(sa.text(f"LOCK TABLE {', '.join(names)}, history_chain_head IN ACCESS EXCLUSIVE MODE"))
    for name in names:
        if conn.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {name} WHERE chain_shard <> 0)")):
            raise RuntimeError(gettext("无法降级 0036，{table} 有分片 0 以外的历史行", table=name))
    heads = conn.execute(sa.text("SELECT id, last_seq, last_hash FROM history_chain_head ORDER BY id")).all()
    if [h.id for h in heads] != list(range(integrity.SHARDS)):
        raise RuntimeError(gettext("无法降级 0036，分片链头不完整"))
    if any(h.last_seq != 0 or h.last_hash != legacy_v1.GENESIS for h in heads[1:]):
        raise RuntimeError(gettext("无法降级 0036，分片 0 以外的链头已离开起点"))
    for name in names:
        op.drop_constraint(f"uq_{name}_chain_shard_seq", name, type_="unique")
        op.create_unique_constraint(f"uq_{name}_chain_seq", name, ["chain_seq"])
        op.drop_column(name, "chain_shard")
    conn.execute(sa.text("DELETE FROM history_chain_head WHERE id <> 0"))
    conn.execute(sa.text("UPDATE history_chain_head SET id = 1 WHERE id = 0"))
    legacy_v1.install(conn)
