"""万表目录回归。只在 db 测试夹具建立的 PostgreSQL 库中运行，每例回滚。"""

from contextlib import contextmanager

import pytest
from sqlalchemy import event, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from avelis import retrieval_hybrid
from avelis.analysis import retrieval
from avelis.ask import service as ask
from avelis.collect import service as collect
from avelis.connectors.fake import FakeConnector
from avelis.db import get_engine, new_id, utcnow
from avelis.engines import dialect_of
from avelis.governance.changes import _update_referencing_answers
from avelis.lineage.fingerprint import GraphState, compute_fingerprints
from avelis.models import (
    Answer,
    Asset,
    AssetVersion,
    ChangeEvent,
    ChangeSet,
    CollectionRun,
    Datasource,
    Domain,
    DomainMember,
    EndpointAlias,
    IdentityLink,
    LineageEdge,
    Metric,
    MetricVersion,
    User,
    UserRole,
)

pytestmark = pytest.mark.db


@pytest.fixture
def session(meta_db):
    with Session(get_engine(), expire_on_commit=False) as session:
        yield session


def source(session):
    ds = Datasource(name=new_id(), kind="fake", host="unused", port=1)
    session.add(ds)
    session.flush()
    return ds


def table(name, *, kind="table", data_type="INT", **extra):
    return dict(
        catalog="default_catalog",
        db="scope_db",
        name=name,
        kind=kind,
        columns=[{"name": "n", "data_type": data_type}],
        **extra,
    )


def apply(session, ds, specs):
    connector = FakeConnector({"assets": specs})
    run = CollectionRun(datasource_id=ds.id, trigger="manual", status="running")
    session.add(run)
    session.flush()
    ctx = collect.RunContext(run, dialect_of(ds), connector=connector)
    collect._apply_snapshot(session, ds, connector.snapshot(), ctx)
    run.status = "succeeded"
    session.flush()
    return ctx


def assets(session, ds):
    return {a.name: a for a in session.scalars(select(Asset).where(Asset.datasource_id == ds.id))}


def view(name, sql):
    return table(name, kind="view", definition=sql)


def external(name, host, target, *, kind="external_table"):
    return table(
        name, kind=kind, properties={"external": {"host": host, "port": 3306, "database": "scope_db", "table": target}}
    )


@contextmanager
def statements(connection):
    calls = []

    def record(conn, cursor, statement, parameters, context, executemany):
        calls.append(statement)

    event.listen(connection, "before_cursor_execute", record)
    try:
        yield calls
    finally:
        event.remove(connection, "before_cursor_execute", record)


def test_second_collection_changes_three_of_one_thousand(meta_db, monkeypatch):
    # 每阶段使用独立 ORM 会话，防止 identity map 掩盖逐表读取。
    with get_engine().connect() as conn, conn.begin() as transaction:
        sessions = sessionmaker(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
        monkeypatch.setattr(collect, "session_scope", sessions.begin)
        with sessions.begin() as s:
            ds = source(s)
            specs = [table(f"t{i:04}") for i in range(1000)]
            ds.options = {"assets": specs}
            ds_id = ds.id
        first = collect.run_collection(ds_id, trigger="manual")
        # 外层事务用于隔离测试。在第二次采集前执行延迟触发器，使其确实更新已封链的旧版本。
        conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        conn.execute(text("SET CONSTRAINTS ALL DEFERRED"))
        with sessions.begin() as s:
            assert (
                s.scalar(
                    select(func.count())
                    .select_from(AssetVersion)
                    .where(AssetVersion.observed_run_id == first, AssetVersion.chain_seq.is_not(None))
                )
                == 1000
            )
            changed = {"t0000", "t0501", "t0999"}
            s.get(Datasource, ds_id).options = {
                "assets": [{**spec, "comment": "second"} if spec["name"] in changed else spec for spec in specs]
            }
        with statements(conn) as calls:
            second = collect.run_collection(ds_id, trigger="manual")
        assert len(calls) < 200
        for model in ("asset", "asset_version"):
            assert sum(f"UPDATE {model} SET last_seen" in q and "ANY" in q for q in calls) == 1
        with sessions.begin() as s:
            stats = s.get(CollectionRun, second).stats
            assert (stats["assets_observed"], stats["unchanged"], stats["new_versions"]) == (1000, 997, 3)
            rows = s.execute(
                select(AssetVersion.name, AssetVersion.version_no).where(AssetVersion.observed_run_id == second)
            ).all()
            assert sorted(rows) == [(name, 2) for name in sorted(changed)]
            events = s.execute(
                select(Asset.name, ChangeEvent.kind)
                .join(ChangeEvent, ChangeEvent.asset_id == Asset.id)
                .join(ChangeSet, ChangeSet.id == ChangeEvent.change_set_id)
                .where(ChangeSet.run_id == second)
            ).all()
            assert sorted(events) == [(name, "comment_changed") for name in sorted(changed)]
            assert (
                s.scalar(
                    select(func.count())
                    .select_from(AssetVersion)
                    .where(AssetVersion.last_seen_run_id == second, AssetVersion.superseded_at.is_(None))
                )
                == 1000
            )
        transaction.rollback()


def test_scoped_fingerprints_match_full_with_external_cycle_and_missing_source(session):
    left, right = source(session), source(session)
    session.add(EndpointAlias(datasource_id=left.id, host=left.name, port=3306))
    upstream = [table("origin"), view("upstream", "SELECT n FROM scope_db.origin")]
    apply(session, left, upstream)
    apply(
        session,
        right,
        [
            external("proxy", left.name, "upstream"),
            view("layer", "SELECT n FROM scope_db.proxy"),
            view("ring_a", "SELECT n FROM scope_db.layer"),
            view("ring_b", "SELECT n FROM scope_db.ring_a"),
            table("independent"),
        ],
    )
    right_assets = assets(session, right)
    a, b = right_assets["ring_a"], right_assets["ring_b"]
    session.add_all(
        [
            LineageEdge(
                origin="manual",
                target_asset_id=a.id,
                target_asset_version_id=a.current_version_id,
                target_column="n",
                relation="value_direct",
                source_asset_id=b.id,
                source_ref="ring_b",
                source_column="n",
            ),
            LineageEdge(
                origin="manual",
                target_asset_id=b.id,
                target_asset_version_id=b.current_version_id,
                target_column="n",
                relation="value_direct",
                source_ref="missing",
                source_column="n",
            ),
        ]
    )
    collect.refresh_fingerprints(session, None)
    assert (
        session.scalar(
            select(IdentityLink.status).where(
                IdentityLink.source_asset_id == right_assets["proxy"].id, IdentityLink.superseded_at.is_(None)
            )
        )
        == "candidate"
    )
    before = collect.current_fingerprints(session)
    assert "环" in before[a.id, "n"].reason and "missing" in before[b.id, "n"].reason
    ctx = apply(session, left, [table("origin", data_type="BIGINT"), upstream[1]])
    derived = {e["asset_id"] for e in ctx.events if e["kind"] == "derivation_changed"}
    assert {right_assets[n].id for n in ("proxy", "layer", "ring_a")} <= derived
    key = (right_assets["independent"].id, "n")
    after = collect.current_fingerprints(session)
    assert after[key].id == before[key].id
    assert collect.refresh_fingerprints(session, None) == []
    assert {k: v.id for k, v in collect.current_fingerprints(session).items()} == {k: v.id for k, v in after.items()}


def test_manual_edge_is_seeded_on_collection_of_other_datasource(session):
    left, right = source(session), source(session)
    apply(session, left, [table("other")])
    apply(session, right, [table("input"), view("consumer", "SELECT 1 AS n")])
    rows = assets(session, right)
    src, target = rows["input"], rows["consumer"]
    before = collect.current_fingerprints(session)
    edge = LineageEdge(
        origin="manual",
        source_asset_id=src.id,
        source_column="n",
        source_ref="input",
        target_asset_id=target.id,
        target_asset_version_id=target.current_version_id,
        target_column="n",
        relation="value_direct",
    )
    session.add(edge)
    session.flush()
    savepoint = session.begin_nested()
    full = collect.refresh_fingerprints(session, None)
    savepoint.rollback()
    expected = [change for change in full if change["asset_id"] == target.id]
    ctx = apply(session, left, [table("other")])
    assert [(e["kind"], e["asset_id"]) for e in ctx.events] == [("derivation_changed", target.id)]
    assert expected == [
        {"asset_id": e["asset_id"], "column": e["column_name"], "before": e["before"], "after": e["after"]}
        for e in ctx.events
    ]
    assert collect.current_fingerprints(session)[src.id, "n"].id == before[src.id, "n"].id
    assert collect.refresh_fingerprints(session, None) == []
    edge.status, edge.superseded_at = "superseded", utcnow()
    ctx = apply(session, left, [table("other")])
    assert [e["asset_id"] for e in ctx.events] == [target.id]
    assert collect.current_fingerprints(session)[target.id, "n"].fingerprint == before[target.id, "n"].fingerprint
    assert collect.refresh_fingerprints(session, None) == []


def test_graph_boundary_uses_cached_fp_then_loads_only_missing_upstream(session):
    ds = source(session)
    apply(session, ds, [table("src"), view("v", "SELECT n FROM scope_db.src"), table("other")])
    rows = assets(session, ds)
    src, v = rows["src"], rows["v"]
    key = v.id, "n"
    state = GraphState(session, asset_ids={v.id})
    expected = compute_fingerprints(state)
    assert set(expected) == {key} and set(state.assets) == {v.id}
    old = collect.current_fingerprints(session)[src.id, "n"]
    old.superseded_at = utcnow()
    session.flush()
    state = GraphState(session, asset_ids={v.id})
    assert compute_fingerprints(state) == expected
    assert set(state.assets) == {src.id, v.id}
    assert (src.id, "n") not in collect.current_fingerprints(session)


def test_relink_scope_and_all_produce_same_changes(session):
    target, sources = source(session), source(session)
    apply(session, target, [table("origin")])
    apply(
        session,
        sources,
        [external("ext", target.name, "origin"), external("catalog", target.name, "origin", kind="catalog_table")],
    )
    session.add(EndpointAlias(datasource_id=target.id, host=target.name, port=3306))
    session.flush()
    for status in ("candidate", "confirmed"):
        if status == "confirmed":
            target.server_identity = {"instance_id": "known"}
        savepoint = session.begin_nested()
        scoped = collect.relink_scope(session, target.id)
        session.flush()
        savepoint.rollback()
        full = collect.relink_all(session)
        assert sorted(scoped, key=lambda c: c["asset_id"]) == sorted(full, key=lambda c: c["asset_id"])
        assert len(full) == 2 and all(c["after"]["status"] == status for c in full)
        session.flush()
        assert collect.relink_scope(session, target.id) == []


def reader_domain(session):
    user = User(username=new_id(), display_name="reader", password_hash="unused")
    session.add(user)
    session.flush()
    domain = Domain(code=new_id(), name="readable", owner_id=user.id)
    session.add(domain)
    session.flush()
    session.add_all(
        [UserRole(user_id=user.id, role="analyst"), DomainMember(domain_id=domain.id, user_id=user.id, role="viewer")]
    )
    return user, domain


@pytest.mark.parametrize("without_similarity", [True, False])
def test_large_catalog_ranks_current_readable_assets_and_metrics(session, monkeypatch, without_similarity):
    monkeypatch.setattr(retrieval, "FULL_SCAN_LIMIT", 1)
    monkeypatch.setattr(ask, "FULL_SCAN_LIMIT", 1)
    monkeypatch.setattr(retrieval, "CANDIDATE_LIMIT", 1)
    monkeypatch.setattr(ask, "CANDIDATE_LIMIT", 1)
    monkeypatch.setattr(retrieval_hybrid, "embed_texts", lambda *args, **kwargs: None)
    if without_similarity:
        monkeypatch.setattr(ask, "_has_similarity", lambda _: False)
    user, domain = reader_domain(session)
    hidden = Domain(code=new_id(), name="hidden", owner_id=user.id)
    session.add(hidden)
    session.flush()
    ds = source(session)
    specs = [
        table("needle"),
        table("with_comment", comment="tabledoc"),
        table("with_column"),
        table("invisible", comment="needle tabledoc columndoc"),
        table("history", comment="obsolete"),
    ]
    specs[2]["columns"][0]["comment"] = "columndoc"
    apply(session, ds, specs)
    apply(session, ds, [*specs[:-1], table("history")])
    rows = assets(session, ds)
    for name, asset in rows.items():
        asset.domain_id = hidden.id if name == "invisible" else domain.id
    for query, expected in [("needle", "needle"), ("tabledoc", "with_comment"), ("columndoc", "with_column")]:
        with statements(session.connection()) as sql:
            found, fallback = retrieval.search_readable_assets(session, user, query, domain_id=domain.id, limit=10)
        assert [hit["id"] for hit in found] == [rows[expected].id] and not fallback
        if query == "columndoc":
            assert found[0]["matched_columns"] == ["n"]
        candidate_sql = [q for q in sql if "UNION ALL" in q]
        assert len(candidate_sql) == 1
        if without_similarity:
            assert "similarity(" not in candidate_sql[0].lower()
    assert retrieval.search_readable_assets(session, user, "obsolete", domain_id=domain.id, limit=3) == ([], False)

    def metric(code, name, aliases, domain_id):
        row = Metric(
            code=code + new_id()[:6],
            name=name,
            aliases=aliases,
            domain_id=domain_id,
            owner_id=user.id,
            created_by=user.id,
        )
        session.add(row)
        session.flush()
        session.add(
            MetricVersion(
                metric_id=row.id,
                version_no=1,
                status="published",
                description="definition",
                expression="SUM(n)",
                time_column="n",
                timezone="UTC",
                created_by=user.id,
            )
        )
        return row

    first = metric("metricneedle_", "one", [], domain.id)
    second = metric("other_", "nameneedle", ["aliasneedle"], domain.id)
    metric("hidden_", "nameneedle", ["aliasneedle", "metricneedle"], hidden.id)
    for query, expected in [("metricneedle", first), ("nameneedle", second), ("aliasneedle", second)]:
        ranked = ask.metric_catalog_rows(session, user, keyword=query, hybrid=True)
        assert [m.id for m, _, _ in ranked] == [expected.id]


def test_answer_reference_update_equals_python_membership(session):
    user, _ = reader_domain(session)
    ids = [f"v{i:04}" for i in range(501)]
    answers = []
    for refs in ([], [ids[0]], [ids[-1]], [ids[0], ids[-1]], ["v00000"], [ids[0], ids[0]]):
        for status, recheck in (
            ("answered", None),
            ("denied", None),
            ("denied", "needs_recheck"),
            ("answered", "reconfirmed"),
        ):
            answer = Answer(
                question="q",
                asked_by=user.id,
                model_adapter="fake",
                status=status,
                metric_version_ids=refs,
                recheck_status=recheck,
            )
            session.add(answer)
            answers.append(answer)
    session.flush()
    for restored in (False, True):
        expected = {}
        for answer in answers:
            status = answer.recheck_status
            if any(ref in ids for ref in answer.metric_version_ids):
                if restored and status == "needs_recheck":
                    status = "reconfirmed"
                elif not restored and status is None and answer.status == "answered":
                    status = "needs_recheck"
            expected[answer.id] = status
        with statements(session.connection()) as sql:
            _update_referencing_answers(session, ids, restored=restored)
        assert sum(q.startswith("UPDATE answer") and "@>" in q for q in sql) == 2
        session.expire_all()
        assert (
            dict(session.execute(select(Answer.id, Answer.recheck_status).where(Answer.id.in_(expected))).all())
            == expected
        )


def test_migration_indexes_exist_and_are_valid(session):
    expected = {"ix_answer_metric_version_ids_gin": ("answer", "jsonb_path_ops")}
    if session.scalar(text("SELECT EXISTS (SELECT FROM pg_extension WHERE extname = 'pg_trgm')")):
        expected.update(
            {
                name: (table_name, "gin_trgm_ops")
                for name, table_name in [
                    ("ix_asset_qualified_trgm", "asset"),
                    ("ix_asset_version_comment_trgm", "asset_version"),
                    ("ix_column_version_text_trgm", "column_version"),
                    ("ix_metric_code_trgm", "metric"),
                    ("ix_metric_name_trgm", "metric"),
                    ("ix_metric_aliases_trgm", "metric"),
                ]
            }
        )
    rows = session.execute(
        text("""
        SELECT p.indexname, p.tablename, p.indexdef, i.indisvalid
        FROM pg_indexes p JOIN pg_index i
          ON i.indexrelid = to_regclass(format('%I.%I', p.schemaname, p.indexname))
        WHERE p.schemaname = current_schema()
    """)
    )
    found = {name: (table_name, definition, valid) for name, table_name, definition, valid in rows}
    for name, (table_name, operator_class) in expected.items():
        actual_table, definition, valid = found[name]
        assert valid and actual_table == table_name and "USING gin" in definition and operator_class in definition
