"""历史表只追加与防篡改哈希链（ADR 0008）。

数据库层（迁移 0036 安装，见 install）：
- 只追加：BEFORE UPDATE / DELETE / TRUNCATE 触发器。已封链的行只允许表配置里的“存活标记”前移、“状态列”作为一组
  按规则同时改一次；状态列的每次合法变化追加一条 history_mark（也在链上）。DELETE 只在清理专用路径
  （事务内 avelis.history_purge = on）放行；TRUNCATE 一律拒绝。未封链（本事务刚插入）的行可补全业务字段，但主键冻结，
  “本事务插入”以行里的 inserted_xact（插入触发器写入的顶层事务号 pg_current_xact_id()，之后不可改）为准，
  已提交却未封链的行不能改。
  封链找不到行或链头时拒绝提交。
- 封链：提交时的约束触发器（DEFERRABLE INITIALLY DEFERRED）为本事务插入的每一行锁住链头、取下一个序号，
  row_hash = sha256(prev_hash | chain_seq | 表名 | content_digest)，
  content_digest = sha256((to_jsonb(行) − 链列 − 存活标记)::text)。同一顶层事务只锁一个分片的链头。

核验（verify）：按序号重算内容摘要与行哈希、检查前后相接；序号空洞必须由清理锚点登记且两端哈希相符；
状态列必须与最后一条标记一致；未封链的已提交行、链头不符都如实报告。不修复、不重写。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from avelis.db import utcnow
from avelis.i18n import gettext

GENESIS = "0" * 64
SHARDS = 16
CHAIN_COLUMNS = ("chain_shard", "chain_seq", "prev_hash", "row_hash")
ISSUE_LIMIT = 100


@dataclass(frozen=True)
class ChainedTable:
    name: str
    order_by: str  # 迁移补算哈希时的自然时间顺序（SQL 表达式，别名 x）
    live: dict[str, str] = field(default_factory=dict)  # 存活标记：forward 只能前移；any 可改。不进哈希
    # 状态列（一组，必须同时、按规则只改一次）：{列: {"from": 旧值, "to": 新值（缺省 = 任意非空）}}
    marks: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def digest_excluded(self) -> list[str]:
        return [*CHAIN_COLUMNS, *self.live]

    def guard_config(self) -> str:
        return json.dumps({"live": self.live, "marks": self.marks}, separators=(",", ":"))


_VERSION_TIME = "(SELECT v.observed_at FROM asset_version v WHERE v.id = x.asset_version_id)"

TABLES: tuple[ChainedTable, ...] = (
    ChainedTable(
        "asset_version",
        "x.observed_at",
        live={"last_seen_at": "forward", "last_seen_run_id": "any"},
        marks={"superseded_at": {"from": None}},
    ),
    ChainedTable("column_version", _VERSION_TIME),
    ChainedTable("definition", _VERSION_TIME),
    ChainedTable(
        "lineage_edge",
        "x.created_at",
        marks={"status": {"from": "active", "to": "superseded"}, "superseded_at": {"from": None}},
    ),
    ChainedTable(
        "change_set",
        "x.created_at",
        marks={"status": {"from": "open", "to": "resolved"}, "resolved_at": {"from": None}},
    ),
    ChainedTable("change_event", "x.created_at"),
    ChainedTable("audit_event", "x.at"),
    ChainedTable("metric_version_transition", "x.at"),
    ChainedTable("history_mark", "x.at"),
    ChainedTable("history_anchor", "x.at"),
)
BY_NAME = {t.name: t for t in TABLES}


def chain_hash(prev_hash: str, seq: int, table: str, digest: str) -> str:
    return hashlib.sha256(f"{prev_hash}|{seq}|{table}|{digest}".encode()).hexdigest()


def digest_sql(table: ChainedTable, alias: str = "x", override: str | None = None) -> str:
    """content_digest 的 SQL 表达式。封链、补算与核验用同一个表达式；override 为封链时状态列取值（jsonb）。"""
    excluded = "ARRAY[" + ", ".join(f"'{c}'" for c in table.digest_excluded) + "]::text[]"
    body = f"(to_jsonb({alias}) - {excluded})"
    if override:
        body = f"({body} || coalesce({override}, '{{}}'::jsonb))"
    return f"encode(sha256(convert_to({body}::text, 'UTF8')), 'hex')"


# --- 数据库对象 -------------------------------------------------------------------

FUNCTIONS_SQL = (
    r"""
CREATE OR REPLACE FUNCTION avelis_history_insert() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  -- 链列只由提交时的封链触发器写入；插入它的顶层事务号写在行里（保存点内也是顶层事务号，64 位不回卷），之后不可改
  NEW.chain_shard := 0; NEW.chain_seq := NULL; NEW.prev_hash := NULL; NEW.row_hash := NULL;
  NEW.inserted_xact := pg_current_xact_id();
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION avelis_history_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  cfg jsonb := TG_ARGV[0]::jsonb;
  o jsonb;
  n jsonb;
  k text;
  rule jsonb;
  group_changed int := 0;
  group_size int := 0;
BEGIN
  IF TG_OP = 'TRUNCATE' THEN
    -- 清理只走逐行 DELETE 的专用路径；TRUNCATE 一律拒绝
    RAISE EXCEPTION 'avelis_history_append_only: % 只允许追加，不能 TRUNCATE', TG_TABLE_NAME;
  END IF;
  IF TG_OP = 'DELETE' THEN
    IF current_setting('avelis.history_purge', true) = 'on' THEN
      RETURN OLD;
    END IF;
    RAISE EXCEPTION 'avelis_history_append_only: % 只允许追加，不能 DELETE（超期历史只能由保留期清理删除）',
      TG_TABLE_NAME;
  END IF;
  o := to_jsonb(OLD);
  n := to_jsonb(NEW);
  IF NEW.inserted_xact IS DISTINCT FROM OLD.inserted_xact THEN
    RAISE EXCEPTION 'avelis_history_append_only: %.inserted_xact 不能修改（行 %）', TG_TABLE_NAME, OLD.id;
  END IF;
  IF OLD.chain_seq IS NULL THEN
    -- 尚未封链：只允许插入它的事务补全业务字段，以行里的插入事务号为准（不可伪造、不随 ON CONFLICT 变化）。
    -- 已提交却未封链的行（绕过触发器写入的）事务号对不上，不能借此改写
    IF OLD.inserted_xact IS DISTINCT FROM pg_current_xact_id() THEN
      RAISE EXCEPTION 'avelis_history_append_only: %（行 %）不是本事务插入的未封链行（已提交但未封链），不能修改',
        TG_TABLE_NAME, OLD.id;
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id THEN
      RAISE EXCEPTION 'avelis_history_append_only: %.id 不能修改', TG_TABLE_NAME;
    END IF;
    IF (o->'chain_shard', o->'chain_seq', o->'prev_hash', o->'row_hash')
       IS DISTINCT FROM (n->'chain_shard', n->'chain_seq', n->'prev_hash', n->'row_hash')
       AND coalesce(current_setting('avelis.history_sealing', true), '') <> 'on' THEN
      RAISE EXCEPTION 'avelis_history_append_only: %.chain_* 只能由封链触发器写入', TG_TABLE_NAME;
    END IF;
    RETURN NEW;
  END IF;
  -- 已封链：状态列是一组，必须按规则同时、只改一次（如 active/空 → superseded/非空）
  FOR k IN SELECT jsonb_object_keys(coalesce(cfg->'marks', '{}'::jsonb)) LOOP
    group_size := group_size + 1;
    IF (o->k) IS DISTINCT FROM (n->k) THEN
      group_changed := group_changed + 1;
    END IF;
  END LOOP;
  IF group_changed > 0 THEN
    IF group_changed <> group_size THEN
      RAISE EXCEPTION 'avelis_history_append_only: % 的状态列 % 必须同时改（行 %）', TG_TABLE_NAME,
        (SELECT string_agg(x, '、') FROM jsonb_object_keys(cfg->'marks') x), OLD.id;
    END IF;
    FOR k IN SELECT jsonb_object_keys(cfg->'marks') LOOP
      rule := cfg->'marks'->k;
      IF (o->k) IS DISTINCT FROM (rule->'from') OR jsonb_typeof(n->k) = 'null'
         OR (rule ? 'to' AND (n->k) IS DISTINCT FROM (rule->'to')) THEN
        RAISE EXCEPTION 'avelis_history_append_only: %.% 只能从 % 改为 %，且只改一次（行 %）', TG_TABLE_NAME, k,
          rule->'from', coalesce(rule->'to', '"非空"'::jsonb), OLD.id;
      END IF;
      INSERT INTO history_mark (id, table_name, row_id, column_name, old_value, new_value, at)
      VALUES (replace(gen_random_uuid()::text, '-', ''), TG_TABLE_NAME, OLD.id, k, o->k, n->k,
              now() AT TIME ZONE 'UTC');
    END LOOP;
  END IF;
  FOR k IN SELECT jsonb_object_keys(n) LOOP
    CONTINUE WHEN (o->k) IS NOT DISTINCT FROM (n->k) OR coalesce(cfg->'marks', '{}'::jsonb) ? k;
    IF cfg->'live' ? k THEN
      IF cfg->'live'->>k = 'forward' AND ((n->>k) IS NULL OR (n->>k)::timestamp < (o->>k)::timestamp) THEN
        RAISE EXCEPTION 'avelis_history_append_only: %.% 只能前移', TG_TABLE_NAME, k;
      END IF;
      CONTINUE;
    END IF;
    RAISE EXCEPTION 'avelis_history_append_only: %.% 是历史内容，不能修改（行 %）', TG_TABLE_NAME, k, OLD.id;
  END LOOP;
  RETURN NEW;
END $$;

"""
    + rf"""
CREATE OR REPLACE FUNCTION avelis_history_seal() RETURNS trigger LANGUAGE plpgsql SET timezone = 'UTC' AS $$
DECLARE
  excluded text[] := ARRAY(SELECT jsonb_array_elements_text(TG_ARGV[0]::jsonb));
  r jsonb;
  v_shard smallint := (pg_current_xact_id()::text::bigint % {SHARDS})::smallint;
  v_seq bigint;
  v_hash text;
  v_digest text;
  v_row_hash text;
  v_count int;
BEGIN
  EXECUTE format('SELECT to_jsonb(t) FROM %I t WHERE t.id = $1', TG_TABLE_NAME) INTO r USING NEW.id;
  -- 找不到本事务插入的行（主键被改、被删）或已有链字段：拒绝提交，不能留下未封链的历史
  IF r IS NULL THEN
    RAISE EXCEPTION 'avelis_history_seal: 封链时找不到 %（行 %），拒绝提交', TG_TABLE_NAME, NEW.id;
  END IF;
  IF jsonb_typeof(r->'chain_seq') <> 'null' THEN
    RAISE EXCEPTION 'avelis_history_seal: %（行 %）封链前已有链字段，拒绝提交', TG_TABLE_NAME, NEW.id;
  END IF;
  SELECT h.last_seq, h.last_hash INTO v_seq, v_hash FROM history_chain_head h WHERE h.id = v_shard FOR UPDATE;
  IF v_seq IS NULL OR v_hash IS NULL THEN
    RAISE EXCEPTION 'avelis_history_seal: 链头 history_chain_head 不存在，拒绝提交';
  END IF;
  v_digest := encode(sha256(convert_to((r - excluded)::text, 'UTF8')), 'hex');
  v_row_hash := encode(sha256(convert_to(v_hash || '|' || (v_seq + 1)::text || '|' || TG_TABLE_NAME || '|' || v_digest,
                                         'UTF8')), 'hex');
  PERFORM set_config('avelis.history_sealing', 'on', true);
  EXECUTE format('UPDATE %I SET chain_shard = $1, chain_seq = $2, prev_hash = $3, row_hash = $4 WHERE id = $5',
                 TG_TABLE_NAME)
    USING v_shard, v_seq + 1, v_hash, v_row_hash, NEW.id;
  GET DIAGNOSTICS v_count = ROW_COUNT;
  PERFORM set_config('avelis.history_sealing', 'off', true);
  IF v_count <> 1 THEN
    RAISE EXCEPTION 'avelis_history_seal: 写入 %（行 %）的链字段失败，拒绝提交', TG_TABLE_NAME, NEW.id;
  END IF;
  UPDATE history_chain_head SET last_seq = v_seq + 1, last_hash = v_row_hash WHERE id = v_shard;
  RETURN NULL;
END $$;
"""
)


def trigger_sql(table: ChainedTable) -> str:
    t = table.name
    excluded = json.dumps(table.digest_excluded)
    return f"""
DROP TRIGGER IF EXISTS avelis_chain_insert ON {t};
CREATE TRIGGER avelis_chain_insert BEFORE INSERT ON {t} FOR EACH ROW EXECUTE FUNCTION avelis_history_insert();
DROP TRIGGER IF EXISTS avelis_append_only ON {t};
CREATE TRIGGER avelis_append_only BEFORE UPDATE OR DELETE ON {t}
  FOR EACH ROW EXECUTE FUNCTION avelis_history_guard('{table.guard_config()}');
DROP TRIGGER IF EXISTS avelis_no_truncate ON {t};
CREATE TRIGGER avelis_no_truncate BEFORE TRUNCATE ON {t}
  FOR EACH STATEMENT EXECUTE FUNCTION avelis_history_guard('{{}}');
DROP TRIGGER IF EXISTS avelis_chain_seal ON {t};
CREATE CONSTRAINT TRIGGER avelis_chain_seal AFTER INSERT ON {t} DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION avelis_history_seal('{excluded}');
"""


def drop_sql(table: ChainedTable) -> str:
    return "".join(
        f"DROP TRIGGER IF EXISTS {name} ON {table.name};\n"
        for name in ("avelis_chain_insert", "avelis_append_only", "avelis_no_truncate", "avelis_chain_seal")
    )


def run_raw(conn, sql: str) -> None:
    """按原样执行：函数体里有 %、触发器参数里有 JSON 冒号，不能经过绑定参数解析。"""
    with conn.connection.cursor() as cursor:
        cursor.execute(sql)


def install(conn) -> None:
    run_raw(conn, FUNCTIONS_SQL + "".join(trigger_sql(t) for t in TABLES))


@dataclass
class ChainRow:
    shard: int
    seq: int
    table: str
    row_id: str
    prev_hash: str
    row_hash: str
    digest: str
    marks_issue: str | None = None


class IssueSink:
    def __init__(self) -> None:
        self.count = 0
        self.issues: list[dict[str, Any]] = []

    @property
    def first(self) -> dict[str, Any] | None:
        return self.issues[0] if self.issues else None

    def add(self, kind: str, shard: int | None, seq: int | None, table: str, row_id: str | None, detail: str) -> None:
        self.count += 1
        if len(self.issues) < ISSUE_LIMIT:
            self.issues.append(dict(kind=kind, shard=shard, seq=seq, table=table, row_id=row_id, detail=detail))


def _row_query(table: ChainedTable) -> str:
    return f"""
SELECT x.chain_shard, x.chain_seq, '{table.name}'::text AS tbl, x.id, x.prev_hash, x.row_hash,
       {digest_sql(table, override="m.sealed")} AS digest,
       CASE WHEN m.n <> m.cols THEN 'duplicate_marks'
            WHEN EXISTS (SELECT 1 FROM jsonb_each(m.latest) e
                         WHERE to_jsonb(x) -> e.key IS DISTINCT FROM e.value) THEN 'mark_mismatch' END AS marks_issue
FROM {table.name} x
LEFT JOIN LATERAL (
    SELECT count(*) AS n, count(DISTINCT column_name) AS cols,
           jsonb_object_agg(column_name, old_value) AS sealed, jsonb_object_agg(column_name, new_value) AS latest
    FROM history_mark m WHERE m.table_name = '{table.name}' AND m.row_id = x.id
) m ON true
WHERE x.chain_shard = :shard AND x.chain_seq IS NOT NULL
ORDER BY x.chain_seq
"""


def iter_shard(session: Session, shard: int) -> Iterator[ChainRow]:
    """每次从服务器端游标取 2000 行，十张表按分片内序号归并。"""
    sql = " UNION ALL ".join(f"({_row_query(t)})" for t in TABLES) + " ORDER BY chain_seq"
    result = session.execute(text(sql), {"shard": shard}, execution_options={"yield_per": 2000})
    try:
        for k, seq, table, row_id, prev, h, digest, marks in result:
            yield ChainRow(k, seq, table, row_id, prev or "", h or "", digest, marks)
    finally:
        result.close()


def registered_gaps(session: Session, shard: int) -> dict[tuple[int, int], dict[str, Any]]:
    sql = """SELECT a.id, g FROM history_anchor a, jsonb_array_elements(a.gaps) g
             WHERE coalesce((g->>'shard')::int, 0) = :shard"""
    return {
        (g["from_seq"], g["to_seq"]): {**g, "anchor_id": anchor}
        for anchor, g in session.execute(text(sql), {"shard": shard})
    }


def check_shard(
    shard: int, rows: Iterable[ChainRow], gaps: dict[tuple[int, int], dict], head: dict | None, sink: IssueSink
) -> tuple[int, ChainRow | None]:
    last = None
    count = 0
    prev_seq, prev_hash = 0, GENESIS
    for r in rows:
        count += 1
        where = (shard, r.seq, r.table, r.row_id)
        if last is not None and r.seq == prev_seq:
            sink.add(
                "duplicate_seq",
                *where,
                gettext(
                    "分片 {shard} 的序号 {seq} 与 {table}/{row_id} 重复",
                    shard=shard,
                    seq=r.seq,
                    table=last.table,
                    row_id=last.row_id,
                ),
            )
        elif r.seq == prev_seq + 1:
            if r.prev_hash != prev_hash:
                sink.add(
                    "link_broken",
                    *where,
                    gettext(
                        "分片 {shard} 的 prev_hash 与序号 {seq} 的行哈希不相接",
                        shard=shard,
                        seq=prev_seq,
                    ),
                )
        else:
            start, end = prev_seq + 1, r.seq - 1
            gap = gaps.get((start, end))
            if gap is None:
                sink.add(
                    "gap_unregistered",
                    *where,
                    gettext(
                        "分片 {shard} 的序号 {start}–{end} 缺失，且没有清理锚点登记",
                        shard=shard,
                        start=start,
                        end=end,
                    ),
                )
            elif gap["before_hash"] != prev_hash or gap["last_hash"] != r.prev_hash:
                sink.add(
                    "gap_mismatch",
                    *where,
                    gettext(
                        "分片 {shard} 的序号 {start}–{end} 的清理锚点与两端哈希不符",
                        shard=shard,
                        start=start,
                        end=end,
                    ),
                )
        if r.marks_issue == "duplicate_marks":
            sink.add(r.marks_issue, *where, gettext("分片 {shard} 的同一状态列有多条标记", shard=shard))
        elif r.marks_issue == "mark_mismatch":
            sink.add(r.marks_issue, *where, gettext("分片 {shard} 的状态列与最后一条标记不一致", shard=shard))
        if chain_hash(r.prev_hash, r.seq, r.table, r.digest) != r.row_hash:
            sink.add("content_mismatch", *where, gettext("分片 {shard} 的行内容与封链时不一致", shard=shard))
        last, prev_seq, prev_hash = r, r.seq, r.row_hash

    if head is None:
        sink.add(
            "head_missing", shard, None, "history_chain_head", None, gettext("分片 {shard} 的链头不存在", shard=shard)
        )
    elif (prev_seq, prev_hash) != (head["seq"], head["hash"]):
        where = (shard, head["seq"], "history_chain_head", None)
        tail = gaps.get((prev_seq + 1, head["seq"])) if head["seq"] > prev_seq else None
        if tail is None:
            sink.add(
                "head_mismatch",
                *where,
                gettext(
                    "分片 {shard} 的链头（{seq}）与最后一行（{last}）不一致",
                    shard=shard,
                    seq=head["seq"],
                    last=prev_seq,
                ),
            )
        elif tail["before_hash"] != prev_hash or tail["last_hash"] != head["hash"]:
            sink.add(
                "gap_mismatch",
                *where,
                gettext(
                    "分片 {shard} 的序号 {start}–{end} 的清理锚点与两端哈希不符",
                    shard=shard,
                    start=prev_seq + 1,
                    end=head["seq"],
                ),
            )
    return count, last


def combined_head(heads: list[tuple[int, int, str]]) -> dict[str, Any]:
    data = "|".join(f"{shard}:{seq}:{h}" for shard, seq, h in sorted(heads))
    return {"seq": sum(seq for _, seq, _ in heads), "hash": hashlib.sha256(data.encode()).hexdigest()}


def _heads(session: Session) -> list[tuple[int, int, str]]:
    return [
        (k, seq, h)
        for k, seq, h in session.execute(text("SELECT id, last_seq, last_hash FROM history_chain_head ORDER BY id"))
    ]


def chain_head(session: Session) -> dict[str, Any]:
    heads = _heads(session)
    return {**combined_head(heads), "shards": [dict(shard=k, seq=seq, hash=h) for k, seq, h in heads]}


def verify(session: Session) -> dict[str, Any]:
    """调用方在 REPEATABLE READ 事务中核验。只保留各表计数及当前分片的空洞。"""
    session.execute(text("SET LOCAL TIME ZONE 'UTC'"))
    heads = {k: {"seq": seq, "hash": h} for k, seq, h in _heads(session)}
    tables = {t.name: 0 for t in TABLES}
    sink = IssueSink()
    checked = 0
    summaries = []
    observed = []

    def counted(rows: Iterable[ChainRow]) -> Iterator[ChainRow]:
        for row in rows:
            tables[row.table] += 1
            yield row

    for shard in range(SHARDS):
        head = heads.get(shard)
        gaps = registered_gaps(session, shard)
        n, last = check_shard(shard, counted(iter_shard(session, shard)), gaps, head, sink)
        checked += n
        # 登记过的尾部空洞也延续到持久化链头，导出与核验应得到同一指纹。
        if last:
            tail = gaps.get((last.seq + 1, head["seq"])) if head and head["seq"] > last.seq else None
            if not tail or tail["before_hash"] != last.row_hash or tail["last_hash"] != head["hash"]:
                head = {"seq": last.seq, "hash": last.row_hash}
        del gaps
        if head:
            observed.append((shard, head["seq"], head["hash"]))
            if n or head["seq"] or head["hash"] != GENESIS:
                summaries.append({"shard": shard, "rows": n, **head})

    for t in TABLES:
        predicate = f"FROM {t.name} WHERE chain_seq IS NULL"
        total = session.scalar(text(f"SELECT count(*) {predicate}"))
        tables[t.name] += total
        if total:
            ids = session.scalars(text(f"SELECT id {predicate} ORDER BY id LIMIT :limit"), {"limit": ISSUE_LIMIT})
            sampled = 0
            for row_id in ids:
                sink.add("unsealed", None, None, t.name, row_id, gettext("已提交但未封链，尚未分配分片"))
                sampled += 1
            sink.count += total - sampled
    return {
        "ok": sink.count == 0,
        "verified_at": utcnow().isoformat(),
        "checked_rows": checked,
        "tables": tables,
        "head": combined_head(observed),
        "shards": summaries,
        "first_break": sink.first,
        "issue_count": sink.count,
        "issues": sink.issues,
        "anchors": session.scalar(text("SELECT count(*) FROM history_anchor")),
    }
