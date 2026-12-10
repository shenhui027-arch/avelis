"""探索卡片只保存查询契约，用真实元数据库检查固定、读者权限与缓存。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from avelis import cache, engines
from avelis.analysis import exploration
from avelis.connectors.base import QueryError, QueryResult
from avelis.dashboards import data, refresh, service
from avelis.db import session_scope
from avelis.governance.errors import Forbidden, Invalid
from avelis.models import (
    AnalysisDataset,
    AnalysisRun,
    Asset,
    AssetColumn,
    AssetColumnPolicy,
    AssetRlsPolicy,
    AssetVersion,
    AuditEvent,
    CollectionRun,
    ColumnVersion,
    Datasource,
    Domain,
    DomainMember,
    User,
    UserRole,
)

pytestmark = pytest.mark.db


@pytest.fixture
def world(factory, monkeypatch):
    tag = uuid4().hex[:10]
    owner_id, reader_id = factory.user(), factory.user()
    stored = {}
    tagged: dict[str, set[str]] = {}
    reads = []

    def cache_get(key):
        reads.append(key)
        return stored.get(key)

    def cache_put(key, value, ttl_seconds, tags):
        assert ttl_seconds > 0
        stored[key] = value
        for tag in tags:
            tagged.setdefault(tag, set()).add(key)

    def invalidate_tag(tag):
        keys = tagged.pop(tag, set())
        for key in keys:
            stored.pop(key, None)
        return len(keys)

    monkeypatch.setattr(cache, "cache_get", cache_get)
    monkeypatch.setattr(cache, "cache_put", cache_put)
    monkeypatch.setattr(cache, "invalidate_tag", invalidate_tag)
    with session_scope() as s:
        owner, reader = s.get(User, owner_id), s.get(User, reader_id)
        domain = Domain(code=f"dv{tag}", name="Visible", owner_id=owner.id)
        private = Domain(code=f"dp{tag}", name="Private", owner_id=owner.id)
        ds = Datasource(name=f"Source {tag}", kind="postgres", host="unused", port=1, options={"database": "sample"})
        s.add_all([domain, private, ds])
        s.flush()
        membership = DomainMember(domain_id=domain.id, user_id=reader.id, role="viewer")
        s.add_all(
            [
                membership,
                DomainMember(domain_id=domain.id, user_id=owner.id, role="owner"),
                DomainMember(domain_id=private.id, user_id=owner.id, role="owner"),
            ]
        )
        schema = f"d{tag}"
        names = dict(catalog_name="sample", db_name=schema, name="sample_a", kind="table")
        asset = Asset(datasource_id=ds.id, domain_id=domain.id, **names)
        upstream = Asset(
            datasource_id=ds.id,
            domain_id=private.id,
            catalog_name="sample",
            db_name=schema,
            name="sample_b",
            kind="table",
        )
        collection = CollectionRun(datasource_id=ds.id, trigger="manual", status="succeeded")
        run = AnalysisRun(user_id=owner.id, question="Example", trigger="manual", status="succeeded")
        s.add_all([asset, upstream, collection, run])
        s.flush()
        version = AssetVersion(
            asset_id=asset.id,
            version_no=1,
            observed_run_id=collection.id,
            last_seen_run_id=collection.id,
            content_hash="a" * 64,
            properties={"relkind": "r"},
            **names,
        )
        column = AssetColumn(asset_id=asset.id, name="n")
        s.add_all([version, column])
        s.flush()
        asset.current_version_id = version.id
        s.add(ColumnVersion(asset_version_id=version.id, column_id=column.id, ordinal=1, name="n", data_type="BIGINT"))
        sql = f"SELECT n AS value FROM {schema}.sample_a"
        dataset = AnalysisDataset(
            run_id=run.id,
            seq=1,
            kind="explore",
            title="Example card",
            columns=["value"],
            rows=[[999]],
            meta={
                "standard_sql": sql,
                "sql": "original execution",
                "datasource_id": ds.id,
                "tables": [
                    {"asset_id": asset.id, "asset_version_id": version.id, "qualified": f"sample.{schema}.sample_a"}
                ],
                "units": {"value": {"kind": "level"}},
                "chart": {"kind": "kpi"},
            },
        )
        s.add(dataset)
        board = service.create_dashboard(s, owner, title="Examples", description=None)
        service.replace_shares(
            s, owner, board.id, [{"principal_type": "user", "principal_id": reader.id, "role": "editor"}]
        )
        source = {"type": "explore", "run_id": run.id, "dataset_seq": 1}
        s.flush()
        yield SimpleNamespace(
            s=s,
            owner=owner,
            reader=reader,
            board=board,
            dataset=dataset,
            datasource=ds,
            source=source,
            sql=sql,
            asset=asset,
            upstream=upstream,
            schema=schema,
            membership=membership,
            cache_reads=reads,
        )


def _pin(w, **kwargs):
    service.pin_card(w.s, w.owner, w.board.id, source=w.source, **kwargs)
    return service._current(w.s, w.board).cards[-1]


def test_only_executed_owned_results_can_be_pinned(world):
    w = world
    with pytest.raises(Invalid):
        service.pin_card(w.s, w.reader, w.board.id, source=w.source)
    with pytest.raises(Invalid, match="固定区间"):
        _pin(w, window_mode="rolling")
    original = w.dataset.meta
    w.dataset.meta = {**original, "preview": True}
    w.s.flush()
    with pytest.raises(Invalid, match="通过校验"):
        _pin(w)
    w.dataset.meta = {k: v for k, v in original.items() if k != "standard_sql"}
    w.s.flush()
    with pytest.raises(Invalid, match="旧版本"):
        _pin(w)

    w.dataset.meta = original
    card = _pin(w)
    assert card["source"] == w.source and card["window"] == {"mode": "fixed"}
    assert card["presentation"]["preference"] == original["chart"]
    query = card["query"]
    assert query["asset_ids"] == [w.asset.id] and query["upstream_asset_ids"] == []
    assert query["standard_sql"] == w.sql and query["columns"] == ["value"]
    assert query["column_roles"]["value"]["role"] == "measure" and query["units"] == original["units"]
    assert "sql" not in query and "rows" not in card
    with pytest.raises(Invalid, match="固定区间"):
        service.update_dashboard(
            w.s,
            w.owner,
            w.board.id,
            base_version=w.board.current_version,
            cards=[{"id": card["id"], "window_mode": "rolling"}],
        )
    [visible] = service.dashboard_view(w.s, w.reader, w.board, "editor")["cards"]
    assert visible["query"] == {
        "datasource_id": w.datasource.id,
        "datasource": w.datasource.name,
        "engine": "postgres",
        "sql": w.sql,
    }


def test_an_unreadable_upstream_hides_sql_and_denies_pinning_after_revocation(world, monkeypatch):
    w = world
    w.dataset.meta = {**w.dataset.meta, "upstream_asset_ids": [w.upstream.id]}
    card = _pin(w)
    [hidden] = service.dashboard_view(w.s, w.reader, w.board, "editor")["cards"]
    assert hidden["access"] == "forbidden"
    assert set(hidden) == {"id", "kind", "title", "access", "x", "y", "width", "height"}
    monkeypatch.setattr(exploration, "run_as", lambda *a, **kw: pytest.fail("An invisible card must not execute"))
    assert data.card_data(w.s, w.reader, w.board.id, card["id"]) == {"card_id": card["id"], "status": "forbidden"}
    assert w.cache_reads == []
    membership = w.s.scalar(
        select(DomainMember).where(DomainMember.user_id == w.owner.id, DomainMember.domain_id == w.upstream.domain_id)
    )
    w.s.delete(membership)
    w.s.flush()
    with pytest.raises(Forbidden):
        _pin(w)


def test_reader_replays_with_own_policies_and_force_refreshes_own_cache(world, monkeypatch):
    w = world
    card = _pin(w)
    rls = AssetRlsPolicy(
        asset_id=w.asset.id, name="Limit", scope_type="user", scope_value=w.reader.id, predicate_sql="n > 10"
    )
    w.s.add(rls)
    w.s.flush()
    calls = []

    class Connector:
        def describe_objects(self, objects, **kwargs):
            return {(w.schema, "sample_a"): {"columns": [("n", "BIGINT")]}}

        def execute_explore(self, sql, **kwargs):
            calls.append(sql)
            return QueryResult(["value"], [[20 + len(calls)]], False)

    monkeypatch.setattr(engines, "query_connector", lambda session, datasource: Connector())
    owner = data.card_data(w.s, w.owner, w.board.id, card["id"])
    first = data.card_data(w.s, w.reader, w.board.id, card["id"])
    second = data.card_data(w.s, w.reader, w.board.id, card["id"])
    before_force = len(w.cache_reads)
    forced = data.card_data(w.s, w.reader, w.board.id, card["id"], force=True)
    assert len(w.cache_reads) == before_force
    assert len(calls) == 3
    key = f"dashboard-explore:{w.board.id}:{w.board.current_version}:0:{card['id']}:{w.reader.id}"
    assert w.cache_reads[-2:] == [key, key]
    assert owner["rows"] == [[21]] and owner["explore"]["rls_applied"] is False
    assert first["rows"] == second["rows"] == [[22]] and second["cache_hit"]
    assert first["answer_id"] is first["window"] is None
    assert first["metric_versions"] == {} and first["version_changed"] is False
    assert first["explore"]["standard_sql"] == w.sql and first["explore"]["rls_applied"]
    assert first["explore"]["sql"] == calls[1] and "WHERE" in calls[1] and "10" in calls[1]
    assert first["explore"]["masked_columns"] == [] and first["explore"]["tables"] == [f"sample.{w.schema}.sample_a"]
    assert datetime.fromisoformat(first["explore"]["executed_at"]).tzinfo is not None
    assert not forced["cache_hit"] and forced["rows"] == [[23]]
    assert data.card_data(w.s, w.reader, w.board.id, card["id"])["rows"] == [[23]]
    audits = w.s.scalars(
        select(AuditEvent).where(AuditEvent.action == "analysis.explore", AuditEvent.actor_id == w.reader.id)
    ).all()
    assert len(audits) == 2 and all(event.detail["origin"] == "dashboard" for event in audits)

    rls.predicate_sql = "n > 15"
    w.s.add(AssetColumnPolicy(asset_id=w.asset.id, column_name="n", masking_strategy="redact"))
    w.s.flush()
    changed = data.card_data(w.s, w.reader, w.board.id, card["id"])
    assert "15" in calls[-1] and not changed["cache_hit"]
    assert changed["rows"] == [["[REDACTED]"]] and changed["explore"]["masked_columns"] == ["value"]
    w.datasource.allow_exploration = False
    w.s.flush()
    disabled = data.card_data(w.s, w.reader, w.board.id, card["id"])
    assert disabled["error_code"] == "exploration_disabled" and "rows" not in disabled
    w.s.delete(w.membership)
    w.s.flush()
    assert data.card_data(w.s, w.reader, w.board.id, card["id"]) == {"card_id": card["id"], "status": "forbidden"}
    assert len(calls) == 4


@pytest.mark.parametrize(
    "error",
    [
        QueryError("timeout", None, "internal connection details"),
        exploration.ExploreRejected("contract", "columns_changed", "internal connection details"),
    ],
)
def test_card_errors_have_safe_messages_and_no_query_rows(world, monkeypatch, error):
    w = world
    card = _pin(w)

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(exploration, "run_as", fail)
    result = data.card_data(w.s, w.reader, w.board.id, card["id"])
    assert result["status"] == "error" and result["error_code"] == error.code
    assert result["message"] and "internal connection details" not in result["message"]
    assert "rows" not in result and "explore" not in result


def test_revoke_query_role_during_execution_withholds_rows_and_hides_definition(world, monkeypatch):
    w = world
    card = _pin(w)
    calls = []

    class RevokingConnector:
        def describe_objects(self, objects, **kwargs):
            return {(w.schema, "sample_a"): {"columns": [("n", "BIGINT")]}}

        def execute_explore(self, sql, **kwargs):
            calls.append(sql)
            w.s.execute(delete(UserRole).where(UserRole.user_id == w.reader.id))
            return QueryResult(["value"], [[123]], False)

    monkeypatch.setattr(engines, "query_connector", lambda *args: RevokingConnector())
    denied = {"card_id": card["id"], "status": "forbidden"}
    assert data.card_data(w.s, w.reader, w.board.id, card["id"]) == denied
    assert data.card_data(w.s, w.reader, w.board.id, card["id"]) == denied
    [hidden] = service.dashboard_view(w.s, w.reader, w.board, "editor")["cards"]
    assert hidden["access"] == "forbidden" and "query" not in hidden
    assert len(calls) == 1


def test_force_discards_cached_rows_if_physical_columns_have_changed(world, monkeypatch):
    w = world
    card = _pin(w)
    columns = [("n", "BIGINT")]
    calls = []

    class Connector:
        def describe_objects(self, objects, **kwargs):
            return {(w.schema, "sample_a"): {"columns": columns}}

        def execute_explore(self, sql, **kwargs):
            calls.append(sql)
            return QueryResult(["value"], [[42]], False)

    monkeypatch.setattr(engines, "query_connector", lambda *args: Connector())
    assert data.card_data(w.s, w.reader, w.board.id, card["id"])["rows"] == [[42]]
    columns.append(("another_column", "BIGINT"))
    for force in (True, False):
        result = data.card_data(w.s, w.reader, w.board.id, card["id"], force=force)
        assert result["status"] == "error" and result["error_code"] == "asset_changed" and "rows" not in result
    assert len(calls) == 1


def test_scheduled_refresh_replays_explore_as_owner_and_updates_card_state(world, monkeypatch):
    w = world
    card = _pin(w)
    users = []

    class Connector:
        def describe_objects(self, objects, **kwargs):
            return {(w.schema, "sample_a"): {"columns": [("n", "BIGINT")]}}

        def execute_explore(self, sql, **kwargs):
            return QueryResult(["value"], [[len(users)]], False)

    run_as = exploration.run_as

    def record_user(session, user, sql, **kwargs):
        users.append(user.id)
        return run_as(session, user, sql, **kwargs)

    monkeypatch.setattr(engines, "query_connector", lambda *args: Connector())
    monkeypatch.setattr(exploration, "run_as", record_user)
    assert data.card_data(w.s, w.owner, w.board.id, card["id"])["rows"] == [[1]]
    reads_before = len(w.cache_reads)
    result = refresh.run_refresh(w.s, w.board.id, trigger="schedule", job_id=None)
    assert result == {"status": "succeeded", "cards_total": 1, "cards_failed": 0}
    assert users == [w.owner.id, w.owner.id]
    assert len(w.cache_reads) == reads_before
    assert w.board.refresh_state[card["id"]]["row_count"] == 1
    first = data.card_data(w.s, w.owner, w.board.id, card["id"])
    assert not first["cache_hit"] and first["rows"] == [[3]]
    assert data.card_data(w.s, w.owner, w.board.id, card["id"])["cache_hit"]


def test_refresh_discards_every_readers_cached_explore_rows(world, monkeypatch):
    w = world
    card = _pin(w)
    executed = []

    class Connector:
        def describe_objects(self, objects, **kwargs):
            return {(w.schema, "sample_a"): {"columns": [("n", "BIGINT")]}}

        def execute_explore(self, sql, **kwargs):
            executed.append(sql)
            return QueryResult(["value"], [[len(executed)]], False)

    monkeypatch.setattr(engines, "query_connector", lambda *args: Connector())
    before = data.card_data(w.s, w.reader, w.board.id, card["id"])
    assert data.card_data(w.s, w.reader, w.board.id, card["id"])["cache_hit"]
    reader_key = w.cache_reads[-1]
    assert refresh.run_refresh(w.s, w.board.id, trigger="manual", job_id=None)["status"] == "succeeded"
    assert cache.cache_get(reader_key) is None
    # 刷新以创建人身份执行；读者之前缓存的行随刷新作废，重新打开时按本人身份重查到新结果
    after = data.card_data(w.s, w.reader, w.board.id, card["id"])
    assert before["rows"] == [[1]] and not after["cache_hit"] and after["rows"] == [[3]]
    owner = data.card_data(w.s, w.owner, w.board.id, card["id"])
    assert not owner["cache_hit"] and owner["rows"] == [[4]]


def test_late_reader_cache_write_is_isolated_by_refresh_generation(world, monkeypatch):
    w = world
    card_id = _pin(w)["id"]
    board_id, reader_id, schema = w.board.id, w.reader.id, w.schema
    previous = datetime(2026, 1, 1, 0, 0, 0, 123456)
    w.board.last_refreshed_at = previous
    w.s.commit()
    monkeypatch.setattr(refresh, "utcnow", lambda: previous + timedelta(microseconds=1))

    source_value = 10
    block_reader = False
    old_value_read, release = Event(), Event()
    queries = []

    class Connector:
        def describe_objects(self, objects, **kwargs):
            return {(schema, "sample_a"): {"columns": [("n", "BIGINT")]}}

        def execute_explore(self, sql, **kwargs):
            value = source_value
            queries.append(value)
            if block_reader and value == 10:
                old_value_read.set()
                assert release.wait(10)
            return QueryResult(["value"], [[value]], False)

    def read():
        with session_scope() as session:
            return data.card_data(session, session.get(User, reader_id), board_id, card_id)

    monkeypatch.setattr(engines, "query_connector", lambda *args: Connector())
    assert read()["rows"] == [[10]]
    assert read()["cache_hit"] and queries == [10]
    old_key = w.cache_reads[-1]
    assert cache.invalidate_tag(f"asset:{w.asset.id}") == 1
    block_reader = True
    with ThreadPoolExecutor(max_workers=1) as pool:
        late = pool.submit(read)
        try:
            assert old_value_read.wait(5)
            source_value = 20
            with session_scope() as session:
                assert refresh.run_refresh(session, board_id, trigger="manual", job_id=None)["status"] == "succeeded"
        finally:
            release.set()
        old = late.result(timeout=10)

    assert not old["cache_hit"] and old["rows"] == [[10]]
    assert cache.cache_get(old_key)["data"]["rows"] == [[10]]
    fresh = read()
    assert w.cache_reads[-1] != old_key
    assert not fresh["cache_hit"] and fresh["rows"] == [[20]]
    assert read()["cache_hit"] and queries == [10, 10, 20, 20]
