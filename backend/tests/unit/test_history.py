"""变更留底（ADR 0008）的纯逻辑：DDL 词法与列定位、不落库语句原文、归因规则（不猜测）、哈希链核验与清理锚点空洞、
CSV 防公式。
每条复现 PR #9 审计中的一个场景（# 编号对应审计报告）。"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from types import SimpleNamespace

from avelis.collect.attribution import Window, attribute
from avelis.connectors.ddl import (
    AuditUnavailable,
    DdlEvent,
    column_refs,
    is_batch,
    mentions_column,
    objects_in,
    redefines,
)
from avelis.engines import get_engine
from avelis.history import integrity
from avelis.history.records import _cell
from avelis.history.retention import _ranges

T0 = datetime(2026, 10, 30, 8, 0, 0)
# 上次快照 T0−10 分钟读取 2 秒；本次快照 T0+1 分钟读取 2 秒
WINDOW = Window(
    T0 - timedelta(minutes=10),
    T0 - timedelta(minutes=10) + timedelta(seconds=2),
    T0 + timedelta(minutes=1),
    T0 + timedelta(minutes=1, seconds=2),
)


def test_objects_in_ddl_statements():
    assert objects_in("ALTER TABLE store.sales ADD COLUMN channel VARCHAR(16)") == [("store", "sales")]
    assert objects_in("ALTER TABLE `store`.`returns` RENAME refunds") == [("store", "returns"), ("store", "refunds")]
    assert objects_in("CREATE OR REPLACE VIEW store.v AS SELECT 1") == [("store", "v")]
    assert objects_in("DROP TABLE IF EXISTS store.refunds FORCE") == [("store", "refunds")]
    assert objects_in("RENAME TABLE store.a TO store.b") == [("store", "a"), ("store", "b")]
    assert objects_in("ALTER TABLE sales MODIFY COLUMN city COMMENT 'x'", "store") == [("store", "sales")]
    assert objects_in("ALTER TABLE sales ADD COLUMN c INT") == []  # 没有库名也没有当前库：不猜
    assert objects_in("ALTER TABLE store.a ADD COLUMN x INT; ALTER TABLE private.b ADD COLUMN y INT") == []  # 多语句
    assert objects_in("CREATE USER 'u'@'%' IDENTIFIED BY 'p'") == []


def test_lexer_handles_batches_strings_and_postgres_arrays():
    # 词法只服务于列匹配：识别多语句、字符串里的分号、ARRAY[…]（方括号不是引用）
    batch = "ALTER ROLE app PASSWORD $$s3cr3t$$; ALTER TABLE store.visible ADD COLUMN c text;"
    assert is_batch(batch)
    assert not is_batch("COMMENT ON COLUMN store.shops.city IS '城市; 含分号'  ;\n")
    array = (
        "ALTER TABLE store.visible ADD COLUMN c int DEFAULT (ARRAY[1 /* ] ' */])[1];\n"
        "ALTER TABLE private.hidden ADD COLUMN d int; -- '"
    )
    assert is_batch(array)
    assert mentions_column(array, "c", "visible", "lower") and not mentions_column(array, "d", "visible", "lower")


def test_column_mentions_ignore_strings_comments_and_object_names():
    assert mentions_column("ALTER TABLE store.sales ADD COLUMN channel text", "channel", "sales", "lower")
    assert not mentions_column("ALTER TABLE store.sales ADD COLUMN channel_no text", "channel", "sales", "lower")
    # 7：注释值、字符串、注释里的单词不是列引用
    assert not mentions_column("COMMENT ON COLUMN store.sales.notes IS 'amount'", "amount", "sales", "lower")
    assert not mentions_column("ALTER TABLE store.sales ADD COLUMN x int -- amount", "amount", "sales", "lower")
    assert mentions_column("COMMENT ON COLUMN store.sales.amount IS 'x'", "amount", "sales", "lower")
    # 列名与表名相同：对象自身的限定名不算，无法确定时不当作点名
    assert not mentions_column("ALTER TABLE store.sales OWNER TO bob", "sales", "sales", "lower")
    # 标识符大小写：PostgreSQL 不带引号折小写，带引号精确
    assert mentions_column('ALTER TABLE store.t ADD COLUMN "Amount" int', "Amount", "t", "lower")
    assert not mentions_column("ALTER TABLE store.t ADD COLUMN Amount int", "Amount", "t", "lower")
    assert mentions_column("ALTER TABLE store.t ADD COLUMN AMOUNT int", "amount", "t", "lower")
    assert redefines("CREATE OR REPLACE VIEW v AS SELECT *") and redefines("ALTER VIEW v AS SELECT 1")
    assert not redefines("ALTER TABLE t COMMENT COLUMN city 'x'")


class _Session:
    def __init__(self, assets):
        self.assets = assets

    def get(self, _model, key):
        return self.assets.get(key)


class _Connector:
    ddl_audit_source = "test:audit"
    ddl_identifier_fold = "lower"

    def __init__(self, events=None, error=None):
        self.events, self.error, self.calls = events or [], error, []

    def ddl_events(self, since, until, cursors=None):
        self.calls.append((since, until, cursors))
        if self.error:
            raise self.error
        return [e for e in self.events if since <= e.at <= until]


def _asset(db="store", name="sales"):
    return SimpleNamespace(db_name=db, name=name)


def _event(kind, column=None, asset_id="a1", **extra):
    return {"kind": kind, "asset_id": asset_id, "column_name": column, "before": {}, "after": {}, **extra}


def _ddl(user, stmt, at=T0, objects=(("store", "sales"),), certain=None):
    return DdlEvent(at=at, db_user=user, objects=list(objects), statement_type="ALTER", statement=stmt, certain=certain)


def _attribute(events, connector, window=WINDOW, engine="postgres", assets=None):
    session = _Session(assets or {"a1": _asset(), "a2": _asset(name="shops")})
    return attribute(session, get_engine(engine), connector, events, window)


def test_attribution_matched_ambiguous_unmatched():
    conn = _Connector(
        [
            _ddl("alice", "ALTER TABLE store.sales ADD COLUMN channel text"),
            _ddl("bob", "ALTER TABLE store.sales ALTER COLUMN amount TYPE numeric(20,2)"),
            _ddl("carol", "ALTER TABLE store.sales ALTER COLUMN amount SET NOT NULL"),
        ]
    )
    added, typed, other, table = (
        _event("column_added", "channel"),
        _event("column_type_changed", "amount"),
        _event("column_comment_changed", "status"),
        _event("comment_changed"),
    )
    _attribute([added, typed, other, table], conn)
    assert (added["attribution_status"], added["actor_db_user"]) == ("matched", "alice")
    assert added["attribution"]["statements"][0]["certain"] is True
    assert typed["attribution_status"] == "ambiguous" and typed["actor_db_user"] is None
    assert typed["attribution"]["candidates"] == ["bob", "carol"]
    assert other["attribution_status"] == "unmatched" and "status" in other["attribution"]["reason"]
    assert table["attribution_status"] == "ambiguous"


def test_attribution_union_of_column_and_redefinition_candidates():
    # 6：alice 用 SELECT * 重建视图带出新列 x，postgres 随后给 x 写注释 → 两人都是候选，不能只归 postgres
    conn = _Connector(
        [
            _ddl("alice", "CREATE OR REPLACE VIEW store.v AS SELECT * FROM store.base", objects=[("store", "v")]),
            _ddl("postgres", "COMMENT ON COLUMN store.v.x IS 'x'", objects=[("store", "v")]),
        ]
    )
    e = _event("column_added", "x", asset_id="v")
    _attribute([e], conn, assets={"v": _asset(name="v")})
    assert e["attribution_status"] == "ambiguous" and e["attribution"]["candidates"] == ["alice", "postgres"]
    assert e["attribution"]["redefinitions"] == 1


def test_attribution_comment_text_is_not_column_evidence():
    # 7：bob 的注释内容是 'amount'，不算点名 amount 列
    conn = _Connector(
        [
            _ddl("alice", "ALTER TABLE store.sales ALTER COLUMN amount TYPE bigint"),
            _ddl("bob", "COMMENT ON COLUMN store.sales.notes IS 'amount'"),
        ]
    )
    e = _event("column_type_changed", "amount")
    _attribute([e], conn)
    assert (e["attribution_status"], e["actor_db_user"]) == ("matched", "alice")


def test_attribution_matches_object_names_exactly():
    # 8：PostgreSQL 中 store."Orders" 与 store.orders 是两个对象
    conn = _Connector(
        [
            _ddl("alice", 'ALTER TABLE store."Orders" ADD COLUMN x int', objects=[("store", "Orders")]),
            _ddl("bob", "ALTER TABLE store.orders ADD COLUMN x int", objects=[("store", "orders")]),
        ]
    )
    upper, lower = _event("column_added", "x", asset_id="u"), _event("column_added", "x", asset_id="l")
    _attribute([upper, lower], conn, assets={"u": _asset(name="Orders"), "l": _asset(name="orders")})
    assert upper["actor_db_user"] == "alice" and lower["actor_db_user"] == "bob"


def test_attribution_redefinition_counts_for_columns_and_rename_matches_old_name():
    conn = _Connector(
        [
            _ddl("dave", "CREATE OR REPLACE VIEW store.v AS SELECT *", objects=[("store", "v")]),
            _ddl("erin", "ALTER TABLE store.old RENAME TO new", objects=[("store", "old")]),
        ]
    )
    col = _event("column_added", "x", asset_id="v")
    renamed = _event("renamed", asset_id="n", before={"name": "pg.store.old"}, after={"name": "pg.store.new"})
    _attribute([col, renamed], conn, assets={"v": _asset(name="v"), "n": _asset(name="new")})
    assert col["actor_db_user"] == "dave"
    assert renamed["actor_db_user"] == "erin"


def test_attribution_boundary_candidates_are_never_certain():
    # 5：语句时间落在上次快照读取期间或之前（可能跨采集提交），只算边界候选，不能确定归因
    stmt = "COMMENT ON COLUMN store.sales.amount IS 'x'"
    boundary = WINDOW.previous_done - timedelta(seconds=1)
    e = [_event("column_comment_changed", "amount")]
    conn = _Connector([_ddl("bob", stmt, at=boundary)])
    _attribute(e, conn)
    assert e[0]["attribution_status"] == "ambiguous" and "边界" in e[0]["attribution"]["reason"]
    # 查询范围覆盖上次快照开始 − 容差 − 生效延迟，到本次快照结束 + 容差
    since, until, _ = conn.calls[0]
    assert since < WINDOW.previous_start and until > WINDOW.current_done
    # 边界候选与窗口内候选来自不同用户：多人，不确定
    e = [_event("column_comment_changed", "amount")]
    _attribute(e, _Connector([_ddl("bob", stmt, at=boundary), _ddl("alice", stmt)]))
    assert e[0]["attribution_status"] == "ambiguous" and e[0]["attribution"]["candidates"] == ["alice", "bob"]
    # 连接器按事务可见性确定的（PostgreSQL 记了两次快照）以连接器为准
    e = [_event("column_comment_changed", "amount")]
    _attribute(
        e,
        _Connector([_ddl("bob", stmt, at=T0 - timedelta(hours=1), certain=True)]),
        window=Window(
            T0 - timedelta(hours=2), T0 - timedelta(hours=2), T0, T0, {"pg_snapshot": "1:2:"}, {"pg_snapshot": "3:4:"}
        ),
    )
    assert (e[0]["attribution_status"], e[0]["actor_db_user"]) == ("matched", "bob")


def test_async_effect_lag_only_widens_the_boundary_for_lagging_statements():
    # Doris 的 ALTER 可能异步生效：上次快照前 lag 秒内的 ALTER 是边界候选；同期的 CREATE 已在上次快照里，不参与
    before = WINDOW.previous_start - timedelta(seconds=100)
    stmt = "ALTER TABLE store.sales MODIFY COLUMN amount BIGINT"
    conn = _Connector(
        [
            _ddl("root", "CREATE TABLE store.sales (amount INT)", at=before),
            DdlEvent(before, "bob", [("store", "sales")], "ALTER", stmt, may_lag=True),
            _ddl("alice", stmt),
        ]
    )
    conn.ddl_effect_lag_seconds = 300
    e = [_event("column_type_changed", "amount")]
    _attribute(e, conn)
    assert e[0]["attribution_status"] == "ambiguous" and e[0]["attribution"]["candidates"] == ["alice", "bob"]
    conn.events = conn.events[:1] + conn.events[2:]  # 没有可能晚生效的语句：root 的 CREATE 不参与
    e = [_event("column_type_changed", "amount")]
    _attribute(e, conn)
    assert (e[0]["attribution_status"], e[0]["actor_db_user"]) == ("matched", "alice")


def test_attribution_unknown_reasons():
    events = [_event("column_added", "c"), _event("derivation_changed", "c")]
    _attribute(events, _Connector(error=AuditUnavailable("permission denied for table ddl_event", "no_permission")))
    assert events[0]["attribution_status"] == "unavailable"
    assert events[0]["attribution"]["cause"] == "no_permission" and "无权读取" in events[0]["attribution"]["reason"]
    assert "permission denied" in events[0]["attribution"]["reason"]
    assert events[1]["attribution_status"] == "not_applicable"

    for cause, label in (("not_enabled", "未开启"), ("incompatible", "结构"), ("error", "读取 DDL 审计失败")):
        events = [_event("column_added", "c")]
        _attribute(events, _Connector(error=AuditUnavailable("x", cause)))
        assert events[0]["attribution"]["cause"] == cause and label in events[0]["attribution"]["reason"]
    # 18：缺列不是“未开启”；未知原因归为 error
    assert AuditUnavailable('column "statement" does not exist', "incompatible").cause == "incompatible"
    assert AuditUnavailable("x", "whatever").cause == "error"

    events = [_event("column_added", "c")]
    _attribute(events, _Connector(error=ConnectionError("refused")))
    assert events[0]["attribution"]["cause"] == "error" and "ConnectionError" in events[0]["attribution"]["reason"]

    events = [_event("column_added", "c")]
    _attribute(events, _Connector(), engine="fake")
    assert events[0]["attribution_status"] == "unsupported" and events[0]["actor_db_user"] is None

    events = [_event("added")]
    _attribute(events, _Connector([_ddl("x", "CREATE TABLE store.sales (a int)")]), window=None)
    assert events[0]["attribution_status"] == "not_applicable"

    events = [_event("column_added", "channel")]
    _attribute(
        events,
        _Connector([_ddl("alice", "ALTER TABLE store.sales ADD COLUMN channel text", at=T0 - timedelta(hours=1))]),
    )
    assert events[0]["attribution_status"] == "unmatched"


def test_no_statement_text_is_persisted():
    # A：留底只保存结构化信息（用户、时间、命令类型、是否确定、事务号），不保存任何语句原文或摘要
    batch = "ALTER ROLE app PASSWORD $$s3cr3t$$; ALTER TABLE store.sales ADD COLUMN channel text"
    e = [_event("column_added", "channel")]
    _attribute(e, _Connector([DdlEvent(T0, "alice", [("store", "sales")], "ALTER TABLE", batch, xid="9001")]))
    assert e[0]["actor_db_user"] == "alice"
    assert e[0]["attribution"]["statements"] == [
        {"at": T0.isoformat(), "db_user": "alice", "statement_type": "ALTER TABLE", "certain": True, "xid": "9001"}
    ]
    assert "s3cr3t" not in repr(e[0]) and "channel text" not in repr(e[0]["attribution"])


def _chain(n):
    rows = []
    prev = integrity.GENESIS
    for seq in range(1, n + 1):
        digest = f"d{seq}"
        h = integrity.chain_hash(prev, seq, "audit_event", digest)
        rows.append(integrity.ChainRow(3, seq, "audit_event", f"r{seq}", prev, h, digest))
        prev = h
    return rows, {"seq": n, "hash": prev}


def _check(rows, head, gaps=None):
    sink = integrity.IssueSink()
    count, last = integrity.check_shard(3, iter(rows), gaps or {}, head, sink)
    assert count == len(rows)
    if rows:
        assert last.seq == rows[-1].seq
    else:
        assert last is None
    assert all(i["shard"] == 3 for i in sink.issues)
    return sink


def test_check_shard_content_links_duplicates_and_marks():
    rows, head = _chain(3)
    assert _check(rows, head).count == 0
    rows[1].digest = "changed"
    assert [(i["kind"], i["seq"]) for i in _check(rows, head).issues] == [("content_mismatch", 2)]
    rows, head = _chain(3)
    rows[1].prev_hash = "different"
    assert _check(rows, head).first["kind"] == "link_broken"
    rows, head = _chain(3)
    assert [i["kind"] for i in _check([rows[0], *rows], head).issues] == ["duplicate_seq"]
    rows[0].marks_issue, rows[1].marks_issue = "duplicate_marks", "mark_mismatch"
    assert [i["kind"] for i in _check(rows, head).issues] == ["duplicate_marks", "mark_mismatch"]


def test_check_shard_exact_gap_and_both_hashes():
    rows, head = _chain(4)
    remaining = [rows[0], rows[3]]
    assert _check(remaining, head).first["kind"] == "gap_unregistered"
    gap = {"before_hash": rows[0].row_hash, "last_hash": rows[2].row_hash}
    assert _check(remaining, head, {(2, 3): gap}).count == 0
    assert _check(remaining, head, {(2, 2): gap}).first["kind"] == "gap_unregistered"
    for key in gap:
        assert _check(remaining, head, {(2, 3): {**gap, key: "wrong"}}).first["kind"] == "gap_mismatch"


def test_check_shard_empty_and_trailing_gap():
    rows, head = _chain(4)
    assert _check([], {"seq": 0, "hash": integrity.GENESIS}).count == 0
    assert _check([], head).first["kind"] == "head_mismatch"
    assert _check([], None).first["kind"] == "head_missing"
    assert _check(rows[:2], head).first["kind"] == "head_mismatch"
    gap = {"before_hash": rows[1].row_hash, "last_hash": head["hash"]}
    assert _check(rows[:2], head, {(3, 4): gap}).count == 0
    assert _check(rows[:2], head, {(3, 4): {**gap, "last_hash": "wrong"}}).first["kind"] == "gap_mismatch"
    assert _check([], head, {(1, 4): {**gap, "before_hash": integrity.GENESIS}}).count == 0


def test_issue_sink_counts_beyond_sample_and_keeps_first():
    rows, head = _chain(integrity.ISSUE_LIMIT + 13)
    for row in rows:
        row.digest = "wrong"
    sink = _check(rows, head)
    assert sink.count == len(rows)
    assert [i["seq"] for i in sink.issues] == list(range(1, integrity.ISSUE_LIMIT + 1))
    assert sink.first == sink.issues[0]


def test_combined_head_orders_by_shard():
    heads = [(11, 2, "b"), (3, 5, "a")]
    expected = {"seq": 7, "hash": hashlib.sha256(b"3:5:a|11:2:b").hexdigest()}
    assert integrity.combined_head(heads) == integrity.combined_head(heads[::-1]) == expected


def test_ranges_only_merge_adjacent_deleted_sequences():
    assert list(_ranges([9, 2, 5, 3, 8, 4])) == [(2, 5), (8, 9)]


def test_csv_cells_cannot_become_formulas():
    # 13：合法的带引号列名 "=1+1"、以 + - @ 或控制字符开头的文本都按文本输出
    for value in ("=1+1", "+cmd", "-2", "@SUM(A1)", "\tx", "\rx"):
        assert _cell(value) == "'" + value
    assert _cell("amount") == "amount" and _cell(12) == 12 and _cell(None) is None


# --- 复核（13180ea）发现的场景 -------------------------------------------------------


def test_nested_comments_dollar_tags_and_unclosed_text():
    # PostgreSQL 块注释可以嵌套；内层结束后外层里的单引号不能被当成字符串开头吞掉真实分号
    nested = (
        "ALTER TABLE store.visible ADD COLUMN c int /* outer /* inner */ ' */;\n"
        "ALTER TABLE private.hidden ADD COLUMN d int; -- '"
    )
    assert is_batch(nested)
    assert not mentions_column(
        "COMMENT ON TABLE store.t IS $tag1$ ALTER TABLE store.t ADD COLUMN x int $tag1$", "x", "t", "lower"
    )
    # 词法上无法确定（未闭合）：不提供列级证据，按“可能涉及任何一列”处理
    for unclosed in (
        "ALTER TABLE store.t ADD COLUMN c int /* 没有闭合",
        "COMMENT ON TABLE store.t IS 'x",
        'ALTER TABLE store."t ADD COLUMN c int',
    ):
        assert is_batch(unclosed) and column_refs(unclosed, "t", "lower").unknown, unclosed


def test_column_evidence_comes_from_syntax_positions():
    # 复核 #7：约束名不是列；列名等于表名时按语法位置识别
    constraint = "ALTER TABLE store.sales ADD CONSTRAINT amount CHECK (x > 0)"
    assert not mentions_column(constraint, "amount", "sales", "lower")
    assert not mentions_column("ALTER TABLE store.sales DROP CONSTRAINT amount", "amount", "sales", "lower")
    assert not mentions_column("ALTER TABLE store.sales ADD INDEX amount (amount)", "amount", "sales", "insensitive")
    assert not mentions_column("ALTER TABLE store.sales MODIFY COMMENT 'amount'", "comment", "sales", "insensitive")
    assert mentions_column("ALTER TABLE store.sales ALTER COLUMN sales TYPE bigint", "sales", "sales", "lower")
    assert mentions_column("ALTER TABLE store.sales RENAME COLUMN a TO b", "b", "sales", "lower")
    assert mentions_column("ALTER TABLE store.sales RENAME COLUMN a b", "a", "sales", "insensitive")  # Doris
    assert mentions_column("ALTER TABLE store.sales ADD COLUMN (a INT, b INT)", "b", "sales", "insensitive")
    assert mentions_column("ALTER TABLE store.sales CHANGE COLUMN a b INT", "b", "sales", "insensitive")  # MySQL
    assert mentions_column("ALTER TABLE store.sales COMMENT COLUMN city 'x'", "city", "sales", "exact")  # ClickHouse
    assert mentions_column("ALTER TABLE store.sales ALTER amount TYPE int, ADD COLUMN z int", "z", "sales", "lower")
    assert not mentions_column("ALTER TABLE store.other ADD COLUMN amount int", "amount", "sales", "lower")
    assert not mentions_column("UPDATE store.sales SET amount = 1", "amount", "sales", "lower")  # 识别不了的写法

    conn = _Connector(
        [
            _ddl("alice", "ALTER TABLE store.sales ALTER COLUMN sales TYPE bigint"),
            _ddl("bob", "COMMENT ON COLUMN store.sales.sales IS 'x'"),
        ]
    )
    e = _event("column_type_changed", "sales")
    _attribute([e], conn)
    assert e["attribution_status"] == "ambiguous" and e["attribution"]["candidates"] == ["alice", "bob"]
    conn = _Connector(
        [
            _ddl("alice", "ALTER TABLE store.sales ALTER COLUMN amount TYPE bigint"),
            _ddl("bob", "ALTER TABLE store.sales ADD CONSTRAINT amount CHECK (x > 0)"),
        ]
    )
    e = _event("column_type_changed", "amount")
    _attribute([e], conn)
    assert (e["attribution_status"], e["actor_db_user"]) == ("matched", "alice")


def test_unicode_identifiers_are_lexed():
    # 复核新问题：中文标识符不能让词法分析抛异常
    stmt = "ALTER TABLE store.销售 ADD COLUMN 金额 int"
    assert mentions_column(stmt, "金额", "销售", "lower")
    e = _event("column_added", "金额", asset_id="cn")
    _attribute([e], _Connector([_ddl("alice", stmt, objects=[("store", "销售")])]), assets={"cn": _asset(name="销售")})
    assert (e["attribution_status"], e["actor_db_user"]) == ("matched", "alice")


def test_any_boundary_candidate_makes_it_ambiguous():
    # 复核 #5：同一用户既有边界候选又有确定候选，也不能判为 matched
    stmt = "ALTER TABLE store.sales MODIFY COLUMN amount BIGINT"
    conn = _Connector(
        [
            DdlEvent(
                WINDOW.previous_start - timedelta(seconds=60), "bob", [("store", "sales")], "ALTER", stmt, may_lag=True
            ),
            _ddl("bob", stmt),
        ]
    )
    conn.ddl_effect_lag_seconds = 300
    e = [_event("column_type_changed", "amount")]
    _attribute(e, conn)
    assert e[0]["attribution_status"] == "ambiguous" and e[0]["actor_db_user"] is None
    # 连接器标为不确定（PostgreSQL 没有游标、退回按时间取）的候选也一样
    e = [_event("column_type_changed", "amount")]
    _attribute(e, _Connector([_ddl("bob", stmt, certain=False)]))
    assert e[0]["attribution_status"] == "ambiguous"


def test_attribution_errors_never_escape(monkeypatch):
    # 复核新问题：归因阶段的任何异常都隔离，事件记为未知并写明原因
    import avelis.collect.attribution as attribution

    def boom(*args, **kwargs):
        raise AttributeError("lexer exploded")

    monkeypatch.setattr(attribution, "column_refs", boom)
    events = [_event("column_added", "channel"), _event("comment_changed")]
    result = _attribute(events, _Connector([_ddl("alice", "ALTER TABLE store.sales ADD COLUMN channel text")]))
    assert result["status"] == "ok"
    assert events[0]["attribution_status"] == "unavailable" and "lexer exploded" in events[0]["attribution"]["reason"]
    assert events[1]["attribution_status"] == "matched"  # 不走列匹配的事件照常归因

    class Broken:
        def get(self, *_):
            raise RuntimeError("session gone")

    events = [_event("column_added", "c")]
    attribute(
        Broken(),
        get_engine("postgres"),
        _Connector([_ddl("a", "ALTER TABLE store.sales ADD COLUMN c int")]),
        events,
        WINDOW,
    )
    assert events[0]["attribution_status"] == "unavailable" and "session gone" in events[0]["attribution"]["reason"]


def test_instance_switch_resets_the_baseline():
    # 复核新问题：游标与实例身份绑定；实例切换的那一轮不归因
    import dataclasses

    events = [_event("added"), _event("derivation_changed", "c")]
    conn = _Connector([_ddl("alice", "CREATE TABLE store.sales (a int)", certain=True)])
    _attribute(events, conn, window=dataclasses.replace(WINDOW, instance_changed=True))
    assert events[0]["attribution_status"] == "unavailable" and events[0]["attribution"]["cause"] == "instance_changed"
    assert "实例已切换" in events[0]["attribution"]["reason"] and not conn.calls
    assert events[1]["attribution_status"] == "not_applicable"


def test_audit_window_notices_a_cursor_from_another_instance():
    from avelis.collect.service import _audit_window

    t = datetime(2026, 10, 30, 8, 0, 0)
    previous = SimpleNamespace(
        stats={
            "snapshot_window": [t.isoformat(), t.isoformat()],
            "audit_cursor": {"pg_snapshot": "100:100:", "instance": "pg:A/storedb"},
        },
        started_at=t,
        finished_at=t,
    )
    same = SimpleNamespace(
        snapshot_window=(t, t),
        identity_changed=False,
        audit_cursor={"pg_snapshot": "500:500:", "instance": "pg:A/storedb"},
    )
    other = SimpleNamespace(
        snapshot_window=(t, t),
        identity_changed=False,
        audit_cursor={"pg_snapshot": "500:500:", "instance": "pg:B/storedb"},
    )
    assert _audit_window(previous, same).instance_changed is False
    assert _audit_window(previous, other).instance_changed is True
    assert _audit_window(previous, SimpleNamespace(**{**vars(same), "identity_changed": True})).instance_changed
    unknown = SimpleNamespace(
        stats={**previous.stats, "audit_cursor": {"pg_snapshot": "1:1:", "instance": None}}, started_at=t, finished_at=t
    )
    assert _audit_window(unknown, same).instance_changed is True  # 上次无法确认实例：按已切换处理


# --- 第三轮复核（ba8e635） -----------------------------------------------------------


def test_rename_without_column_keyword_and_view_column_rename():
    assert mentions_column("ALTER TABLE store.sales RENAME amount TO revenue", "revenue", "sales", "lower")
    assert mentions_column("ALTER VIEW store.v RENAME COLUMN a TO b", "b", "v", "lower")
    assert mentions_column("ALTER MATERIALIZED VIEW store.mv RENAME a TO b", "a", "mv", "lower")
    assert column_refs("ALTER TABLE store.sales RENAME TO s2", "sales", "lower").columns == []
    # Codex 的例子：alice 省略 COLUMN 改列名，bob 给新列写注释 → 两人都是候选，不能确定归 bob
    conn = _Connector(
        [
            _ddl("alice", "ALTER TABLE store.sales RENAME amount TO revenue"),
            _ddl("bob", "COMMENT ON COLUMN store.sales.revenue IS 'x'"),
        ]
    )
    e = _event("column_added", "revenue")
    _attribute([e], conn)
    assert e["attribution_status"] == "ambiguous" and e["attribution"]["candidates"] == ["alice", "bob"]


def test_unrecognized_statement_on_the_same_object_only_yields_ambiguous():
    # 原则：针对同一对象、识别不出列位置的语句视为可能涉及任何一列——仍是候选，但只能得到 ambiguous
    for unknown in (
        "ALTER TABLE store.sales DROP CONSTRAINT c1",
        "ALTER TABLE store.sales VALIDATE CONSTRAINT c1",
        "DO $$ BEGIN EXECUTE 'ALTER TABLE store.sales ALTER COLUMN amount TYPE bigint'; END $$",
    ):
        conn = _Connector(
            [_ddl("alice", "ALTER TABLE store.sales ALTER COLUMN amount TYPE bigint"), _ddl("bob", unknown)]
        )
        e = _event("column_type_changed", "amount")
        _attribute([e], conn)
        assert e["attribution_status"] == "ambiguous", unknown
        # 只有识别不了的语句：也不能确定归给它
        e = _event("column_type_changed", "amount")
        _attribute([e], _Connector([_ddl("bob", unknown)]))
        assert e["attribution_status"] == "ambiguous" and "识别不出" in e["attribution"]["reason"], unknown
    # 认得出、确定不改列结构的语句（改属主、加 CHECK、表注释）不算候选
    # 第四轮复核 3：存储参数、表空间、触发器、行级安全、聚簇、日志属性、授权等也确定不改采集的字段
    for harmless in (
        "ALTER TABLE store.sales OWNER TO bob",
        "ALTER TABLE store.sales ADD CONSTRAINT amount CHECK (x > 0)",
        "COMMENT ON TABLE store.sales IS 'x'",
        "ALTER TABLE store.sales RENAME CONSTRAINT a TO b",
        "ALTER TABLE store.sales SET (fillfactor = 70)",
        "ALTER TABLE store.sales RESET (fillfactor)",
        "ALTER TABLE store.sales SET TABLESPACE fast",
        "ALTER TABLE store.sales SET UNLOGGED",
        "ALTER TABLE store.sales ENABLE TRIGGER ALL",
        "ALTER TABLE store.sales DISABLE TRIGGER t1",
        "ALTER TABLE store.sales ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE store.sales NO FORCE ROW LEVEL SECURITY",
        "ALTER TABLE store.sales CLUSTER ON i1",
        "ALTER TABLE store.sales REPLICA IDENTITY FULL",
        "GRANT SELECT ON store.sales TO x",
    ):
        conn = _Connector(
            [_ddl("alice", "ALTER TABLE store.sales ALTER COLUMN amount TYPE bigint"), _ddl("bob", harmless)]
        )
        e = _event("column_type_changed", "amount")
        _attribute([e], conn)
        assert (e["attribution_status"], e["actor_db_user"]) == ("matched", "alice"), harmless
    # 主键、NOT NULL 约束会改变列的可空性：点名的列算证据
    assert mentions_column("ALTER TABLE store.sales ADD PRIMARY KEY (sale_id)", "sale_id", "sales", "lower")
    assert mentions_column("ALTER TABLE store.sales ADD CONSTRAINT nn NOT NULL amount", "amount", "sales", "lower")


# --- 第四轮复核（2de5f2a） -----------------------------------------------------------


def test_unknown_parts_are_not_masked_by_recognised_columns():
    # 1：Bob 的请求先加一列 unrelated，再在 DO 块里动态改 amount：已识别的 unrelated 不能掩盖 DO 块
    bob = (
        "ALTER TABLE store.sales ADD COLUMN unrelated int;\n"
        "DO $$ BEGIN\n  EXECUTE 'ALTER TABLE store.sales ALTER COLUMN amount TYPE bigint';\nEND $$;"
    )
    refs = column_refs(bob, "sales", "lower", schema="store")
    assert [t.text for t in refs.columns] == ["unrelated"] and refs.unknown
    conn = _Connector([_ddl("alice", "ALTER TABLE store.sales ALTER COLUMN amount TYPE bigint"), _ddl("bob", bob)])
    e = _event("column_type_changed", "amount")
    _attribute([e], conn)
    assert e["attribution_status"] == "ambiguous" and e["attribution"]["candidates"] == ["alice", "bob"]
    # 同一条记录既点名了该列又有认不出的部分：仍然只能 ambiguous
    mixed = "ALTER TABLE store.sales ALTER COLUMN amount TYPE bigint; CALL refresh_all()"
    e = _event("column_type_changed", "amount")
    _attribute([e], _Connector([_ddl("bob", mixed)]))
    assert e["attribution_status"] == "ambiguous" and e["attribution"]["unrecognized"] == 1


def test_objects_are_located_by_full_qualified_name():
    # 1：只比较名称末段会把 other.sales 当成 store.sales
    assert not column_refs("ALTER TABLE other.sales ADD COLUMN amount int", "sales", "lower", "store").columns
    assert column_refs("ALTER TABLE store.sales ADD COLUMN amount int", "sales", "lower", "store").columns
    assert column_refs("ALTER TABLE sales ADD COLUMN amount int", "sales", "lower", "store").columns  # search_path
    assert column_refs("ALTER TABLE internal.store.sales ADD COLUMN a int", "sales", "insensitive", "store").columns
    assert not column_refs("COMMENT ON COLUMN other.sales.amount IS 'x'", "sales", "lower", "store").columns
    # 同一请求里改了别的模式下的同名表、又改了本表的另一列：本表 amount 没被点名
    batch = "ALTER TABLE other.sales ALTER COLUMN amount TYPE bigint; ALTER TABLE store.sales ADD COLUMN x int"
    refs = column_refs(batch, "sales", "lower", "store")
    assert [t.text for t in refs.columns] == ["x"] and not refs.unknown


class _FakePg:
    """只回答实例键要的两条查询。"""

    def __init__(self, timeline=None, start="1793290000.123456", oid="16384"):
        self.timeline, self.start, self.oid = timeline, start, oid

    def execute(self, sql, *args):
        import psycopg

        if "pg_control_checkpoint" in sql:
            if self.timeline is None:
                raise psycopg.errors.InsufficientPrivilege("permission denied for function pg_control_checkpoint")
            return SimpleNamespace(fetchone=lambda: (self.timeline,))
        assert "extract(epoch" in sql  # 启动时间用 epoch 数值，不受 TimeZone、DateStyle 影响
        return SimpleNamespace(fetchone=lambda: (self.start, self.oid))


def test_instance_key_includes_the_timeline():
    # 第四轮复核 2：PITR / 物理克隆与原库 system_identifier 相同但时间线不同 → 键不同；读不到时间线退回无可信 ID 的规则
    from avelis.connectors.postgres import PostgresConnector

    c = PostgresConnector("db", 5432, "u", "p", {"database": "storedb", "schemas": ["store"]})
    trusted = {"instance_id": "pg:7001/storedb", "endpoint": "db:5432"}
    assert c._instance_key(_FakePg(timeline=1), trusted) == "pg:7001/storedb/tl1/1793290000.123456"
    # 第五轮复核 3：物理克隆独立启动、或备库提升后检查点时间线尚未更新：启动时间不同 → 键不同
    assert c._instance_key(_FakePg(timeline=1, start="1793299999.0"), trusted) != c._instance_key(
        _FakePg(timeline=1), trusted
    )
    assert c._instance_key(_FakePg(timeline=2), trusted) != c._instance_key(_FakePg(timeline=1), trusted)
    assert c._instance_key(_FakePg(timeline=None), trusted) == "db:5432|1793290000.123456|16384"
    untrusted = {"endpoint": "db:5432"}
    assert c._instance_key(_FakePg(), untrusted) == "db:5432|1793290000.123456|16384"
    assert c._instance_key(_FakePg(start="1793299999.0"), untrusted) != c._instance_key(_FakePg(), untrusted)  # 重启


# --- 第五轮复核（3c85ab5） -----------------------------------------------------------


def test_dml_and_function_calls_may_run_ddl_inside():
    # 1：store.jobs 的 INSERT 触发器内部执行 ALTER TABLE store.sales …；外层请求只看得到 INSERT 与表注释
    bob = "INSERT INTO store.jobs(id) VALUES (1);\nCOMMENT ON TABLE store.sales IS 'maintenance';"
    assert column_refs(bob, "sales", "lower", "store").unknown
    conn = _Connector([_ddl("alice", "COMMENT ON COLUMN store.sales.amount IS 'x'"), _ddl("bob", bob)])
    e = _event("column_type_changed", "amount")
    _attribute([e], conn)
    assert e["attribution_status"] == "ambiguous" and e["attribution"]["candidates"] == ["alice", "bob"]
    e = _event("column_type_changed", "amount")
    _attribute([e], _Connector([_ddl("bob", bob)]))
    assert e["attribution_status"] == "ambiguous"  # 只有 bob 时也不是 unmatched
    for stmt in (
        "UPDATE store.jobs SET x = 1",
        "DELETE FROM store.jobs",
        "MERGE INTO store.jobs USING t ON true",
        "COPY store.jobs FROM STDIN",
        "TRUNCATE store.jobs",
        "CALL maintain()",
        "SELECT maintain()",
        "VACUUM ANALYZE store.jobs",
        "REFRESH MATERIALIZED VIEW store.mv",
    ):
        assert column_refs(f"{stmt}; COMMENT ON TABLE store.sales IS 'x'", "sales", "lower", "store").unknown, stmt
    # 事务控制、授权仍是无影响
    for stmt in (
        "BEGIN",
        "COMMIT",
        "GRANT SELECT ON store.jobs TO x",
        "REVOKE ALL ON store.jobs FROM x CASCADE",
        "SET search_path = store",
    ):
        assert not column_refs(f"{stmt}; COMMENT ON TABLE store.sales IS 'x'", "sales", "lower", "store").unknown, stmt


def test_cascading_statements_count_for_every_object():
    # 2：ALTER TYPE … CASCADE 给 typed table store.sales 加了 new_col；显式目标是类型，也不能跳过
    bob = "ALTER TYPE store.sale_row ADD ATTRIBUTE new_col int CASCADE;\nCOMMENT ON TABLE store.sales IS 'maintenance';"
    assert column_refs(bob, "sales", "lower", "store").unknown
    conn = _Connector([_ddl("bob", bob), _ddl("alice", "COMMENT ON COLUMN store.sales.new_col IS 'memo'")])
    e = _event("column_added", "new_col")
    _attribute([e], conn)
    assert e["attribution_status"] == "ambiguous" and e["attribution"]["candidates"] == ["alice", "bob"]
    for stmt in (
        "ALTER DOMAIN store.money_t SET NOT NULL",
        "DROP TABLE store.parent CASCADE",
        "ALTER TABLE store.parent ATTACH PARTITION store.p2026 FOR VALUES IN (2026)",
        "ALTER TABLE store.parent DETACH PARTITION store.p2025",
        "ALTER TABLE store.child INHERIT store.base",
        "ALTER TABLE store.child NO INHERIT store.base",
        "ALTER TABLE store.other ALTER CONSTRAINT c INHERIT",
    ):
        assert column_refs(f"{stmt}; COMMENT ON TABLE store.sales IS 'x'", "sales", "lower", "store").unknown, stmt
    # 不级联的别的对象 DDL 仍不涉及本表
    assert not column_refs(
        "ALTER TABLE store.other ADD COLUMN x int; COMMENT ON TABLE store.sales IS 'x'", "sales", "lower", "store"
    ).unknown
