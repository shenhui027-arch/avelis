"""字段变更、复核任务和当前看板卡片的双向追溯。"""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import Depends, FastAPI, Header
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from avelis import cache, db
from avelis.api import dashboards, deps, governance
from avelis.api.deps import current_user, get_session
from avelis.dashboards import data, service
from avelis.db import session_scope, utcnow
from avelis.governance import changes
from avelis.governance.errors import GovernanceError
from avelis.i18n import translate
from avelis.models import (
    Answer,
    Asset,
    ChangeEvent,
    ChangeSet,
    CollectionRun,
    ColumnFingerprint,
    Dashboard,
    Datasource,
    DomainMember,
    LineageEdge,
    Metric,
    MetricVersion,
    ReviewTask,
    User,
)

pytestmark = pytest.mark.db

OLD_FP = "a" * 64
NEW_FP = "b" * 64
OWNER_NAME = "生产口径负责人"


@pytest.fixture(autouse=True)
def isolated_sessions(meta_db, monkeypatch):
    """工厂、夹具和 API 请求各自提交保存点，每例结束统一回滚，避免留下合成指纹。"""
    with db.get_engine().connect() as connection:
        transaction = connection.begin()
        sessions = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
        monkeypatch.setattr(db, "session_factory", lambda: sessions)
        monkeypatch.setattr(deps, "session_factory", lambda: sessions)
        try:
            yield
        finally:
            transaction.rollback()


@pytest.fixture
def world(factory, monkeypatch):
    monkeypatch.setattr(cache, "invalidate_tag", lambda _tag: 0)
    owner_id, reader_id, outsider_id = (factory.user() for _ in range(3))
    code = factory.metric(owner_id, owner_id)
    with session_scope() as session:
        owner = session.get(User, owner_id)
        owner.display_name = OWNER_NAME
        metric = session.scalar(select(Metric).where(Metric.code == code))
        metric.name = "合格品产量"
        source = Datasource(name=f"production-{owner_id}", kind="postgres", host="unused", port=1)
        session.add_all([source, DomainMember(domain_id=metric.domain_id, user_id=reader_id, role="viewer")])
        session.flush()
        asset = Asset(
            datasource_id=source.id,
            domain_id=metric.domain_id,
            catalog_name="factory",
            db_name="production",
            name="shift_output",
            kind="table",
        )
        session.add(asset)
        session.flush()
        version = _base_version(session, metric, asset)
        session.add_all(
            ColumnFingerprint(asset_id=asset.id, column_name=dep["column"], fingerprint=OLD_FP, status="ok")
            for dep in version.dependency
        )
        return SimpleNamespace(
            owner=owner_id,
            reader=reader_id,
            outsider=outsider_id,
            asset=asset.id,
            metric=metric.id,
            code=metric.code,
            version=version.id,
        )


@pytest.fixture
def api(world):
    app = FastAPI()
    app.include_router(dashboards.router)
    app.include_router(governance.router)

    @app.exception_handler(GovernanceError)
    async def governance_error(_, exc):
        return JSONResponse(status_code=exc.status_code, content={"detail": translate(exc.message)})

    def actor(session: Session = Depends(get_session), x_test_user: str | None = Header(default=None)):
        return session.get(User, x_test_user or world.owner)

    app.dependency_overrides[current_user] = actor
    with TestClient(app) as client:
        yield client


def _base_version(session, metric, asset, *, number=1, fingerprint=OLD_FP):
    version = MetricVersion(
        metric_id=metric.id,
        version_no=number,
        status="published",
        base_asset_id=asset.id,
        description=metric.name,
        expression="SUM(b.accepted_qty)",
        filters="b.shift_status = 'completed'",
        time_column="b.production_day",
        timezone="UTC",
        created_by=metric.owner_id,
        dependency=[
            {
                "asset_id": asset.id,
                "column": column,
                "qualified": f"{asset.catalog_name}.{asset.db_name}.{asset.name}",
                "role": role,
                "fingerprint": fingerprint,
                "status": "ok",
            }
            for column, role in (("accepted_qty", "measure"), ("shift_status", "filter"))
        ],
        dependency_fingerprint=fingerprint,
    )
    session.add(version)
    session.flush()
    return version


def _board(session, world, title, *card_titles, version_id=None, viewers=()):
    owner = session.get(User, world.owner)
    version = session.get(MetricVersion, version_id or world.version)
    metric = session.get(Metric, version.metric_id)
    answer = Answer(
        asked_by=owner.id,
        question=metric.name,
        status="answered",
        model_adapter="test",
        metric_version_ids=[version.id],
        intent={"metric_code": metric.code, "start_date": "2026-01-01", "end_date": "2026-01-07"},
    )
    session.add(answer)
    session.flush()
    dashboard = service.create_dashboard(session, owner, title=title, description=None)
    for card_title in card_titles:
        service.pin_card(
            session, owner, dashboard.id, source={"type": "answer", "answer_id": answer.id}, title=card_title
        )
    if viewers:
        service.replace_shares(
            session,
            owner,
            dashboard.id,
            [{"principal_type": "user", "principal_id": user_id, "role": "viewer"} for user_id in viewers],
        )
    return dashboard.id, [card["id"] for card in service._current(session, dashboard).cards]


def _set_fingerprint(session, asset, column, fingerprint, status="ok"):
    previous = session.scalar(
        select(ColumnFingerprint).where(
            ColumnFingerprint.asset_id == asset,
            ColumnFingerprint.column_name == column,
            ColumnFingerprint.superseded_at.is_(None),
        )
    )
    previous.superseded_at = utcnow()
    session.add(ColumnFingerprint(asset_id=asset, column_name=column, fingerprint=fingerprint, status=status))
    return {"asset_id": asset, "column": column, "after": {"status": status, "fingerprint": fingerprint}}


def _change(session, world, *columns, status="ok", fingerprint=NEW_FP, upstream=(), record_derivation_events=True):
    asset = session.get(Asset, world.asset)
    run = CollectionRun(datasource_id=asset.datasource_id, trigger="manual", status="succeeded")
    session.add(run)
    session.flush()
    change = ChangeSet(run_id=run.id, datasource_id=run.datasource_id, status="open", window_end=utcnow())
    session.add(change)
    session.flush()
    changed_fields = [*upstream, *((asset.id, column) for column in columns)]
    fingerprints = []
    for asset_id, column in changed_fields:
        fingerprints.append(_set_fingerprint(session, asset_id, column, fingerprint, status))
        derived = upstream and asset_id == asset.id
        if record_derivation_events or not derived:
            kind = "derivation_changed" if derived else "column_type_changed"
            session.add(ChangeEvent(change_set_id=change.id, asset_id=asset_id, column_name=column, kind=kind))
    session.flush()
    changes.analyze_change_set(session, change, fingerprints)
    return change.id


def _json(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def _detail(api, change_id, user):
    return _json(api.get(f"/api/change-sets/{change_id}", headers={"X-Test-User": user}))


def _card_path(board_id, card_id):
    return f"/api/dashboards/{board_id}/cards/{card_id}"


def _links(api, board_id, card_id, user):
    return _json(api.get(f"{_card_path(board_id, card_id)}/changes", headers={"X-Test-User": user}))


def test_current_cards_share_one_task_and_return_when_a_dashboard_version_is_restored(api, world):
    with session_scope() as session:
        first, [daily, weekly] = _board(session, world, "班次看板", "班次合格品", "周合格品", viewers=[world.reader])
        second, [monthly] = _board(session, world, "月度看板", "月合格品", viewers=[world.reader])
        change_id = _change(session, world, "accepted_qty")

    result = _detail(api, change_id, world.reader)
    [task] = result["tasks"]
    assert task["target"]["id"] == world.version and task["assignee_id"] == world.owner
    assert len(result["cards"]) == 3
    assert {(card["dashboard_id"], card["card_id"]) for card in result["cards"]} == {
        (first, daily),
        (first, weekly),
        (second, monthly),
    }
    for card in result["cards"]:
        assert (card["version_no"], card["pinned_no"], card["metric_version_id"]) == (1, 1, world.version)
        assert (card["task_id"], card["state"], card["level"]) == (task["id"], "blocked", "affected")
        assert (card["metric_code"], card["metric_name"], card["owner_name"]) == (world.code, "合格品产量", OWNER_NAME)
    assert _links(api, first, weekly, world.reader) == [{"change_set_id": change_id, "state": "blocked"}]

    board_path = f"/api/dashboards/{first}"
    board = _json(api.get(board_path))
    original = board["current_version"]
    edited = _json(
        api.put(board_path, json={"base_version": original, "title": board["title"], "cards": [{"id": daily}]})
    )
    assert {card["card_id"] for card in _detail(api, change_id, world.reader)["cards"]} == {daily, monthly}

    _json(api.post(f"{board_path}/versions/{original}/restore", json={"base_version": edited["current_version"]}))
    assert {card["card_id"] for card in _detail(api, change_id, world.reader)["cards"]} == {daily, weekly, monthly}
    assert api.delete(f"/api/dashboards/{second}").status_code == 204
    assert {card["card_id"] for card in _detail(api, change_id, world.reader)["cards"]} == {daily, weekly}
    assert api.get(f"{_card_path(second, monthly)}/changes").status_code == 404


def test_private_boards_and_cards_are_filtered_before_returning_impact_and_links(api, world, factory):
    secret_code = factory.metric(world.owner, world.owner)
    with session_scope() as session:
        metric = session.scalar(select(Metric).where(Metric.code == secret_code))
        asset = session.get(Asset, world.asset)
        restricted_source = Asset(
            datasource_id=asset.datasource_id,
            domain_id=metric.domain_id,
            catalog_name=asset.catalog_name,
            db_name=asset.db_name,
            name="internal_station_output",
            kind="table",
        )
        session.add(restricted_source)
        session.flush()
        session.add(
            ColumnFingerprint(asset_id=restricted_source.id, column_name="input_qty", fingerprint=OLD_FP, status="ok")
        )
        restricted = _base_version(session, metric, asset)
        shared, [visible] = _board(session, world, "共享产线", "合格品", viewers=[world.reader, world.outsider])
        private, [hidden] = _board(session, world, "私有产线", "内部合格品")
        restricted_board, [restricted_card] = _board(
            session, world, "共享但口径受限", "受限口径", version_id=restricted.id, viewers=[world.reader]
        )
        change_id = _change(session, world, "accepted_qty")
        hidden_change = _change(
            session,
            world,
            "accepted_qty",
            fingerprint="c" * 64,
            upstream=[(restricted_source.id, "input_qty")],
            record_derivation_events=False,
        )

    assert {card["card_id"] for card in _detail(api, change_id, world.owner)["cards"]} == {
        visible,
        hidden,
        restricted_card,
    }
    reader_detail = _detail(api, change_id, world.reader)
    assert reader_detail["summary"]["impacts"] == 1
    rows = _json(api.get("/api/change-sets", headers={"X-Test-User": world.reader}))
    assert [row["id"] for row in rows] == [change_id]
    assert rows[0]["summary"] == reader_detail["summary"]
    [card] = reader_detail["cards"]
    assert (card["dashboard_title"], card["card_title"], card["card_id"]) == ("共享产线", "合格品", visible)
    assert [task["target"]["metric_code"] for task in reader_detail["tasks"]] == [world.code]
    assert {link["change_set_id"] for link in _links(api, shared, visible, world.owner)} == {change_id, hidden_change}
    assert _links(api, shared, visible, world.reader) == [{"change_set_id": change_id, "state": "blocked"}]
    assert _links(api, restricted_board, restricted_card, world.reader) == []
    assert _links(api, shared, visible, world.outsider) == []
    assert api.get(f"/api/change-sets/{change_id}", headers={"X-Test-User": world.outsider}).status_code == 404
    headers = {"X-Test-User": world.reader}
    assert api.get(f"/api/change-sets/{hidden_change}", headers=headers).status_code == 404
    board_response = api.get(f"/api/dashboards/{private}", headers=headers)
    response = api.get(f"{_card_path(private, hidden)}/changes", headers=headers)
    assert response.status_code == board_response.status_code == 404
    assert response.json() == board_response.json()


def test_recollection_reuses_review_and_rechecks_dashboard_access(api, world):
    with session_scope() as session:
        board, [card_id] = _board(session, world, "班次看板", "本班次合格品", viewers=[world.reader])
        first = _change(session, world, "accepted_qty")
        second = _change(session, world, "accepted_qty", fingerprint=OLD_FP)

    [task] = _detail(api, first, world.owner)["tasks"]
    result = _detail(api, second, world.reader)
    assert [item["id"] for item in result["tasks"]] == [task["id"]]
    assert result["cards"][0]["task_id"] == task["id"]
    assert result["cards"][0]["state"] == "blocked"
    path = f"/api/review-tasks/{task['id']}/resolve"
    body = {"resolution": "restored", "note": "已重新采集并核对口径"}
    assert api.post(path, json=body, headers={"X-Test-User": world.reader}).status_code == 403
    assert _json(api.post(path, json=body))["status"] == "resolved"
    for change_id in (first, second):
        detail = _detail(api, change_id, world.reader)
        assert detail["status"] == "resolved"
        assert detail["cards"][0]["state"] == "pending_refresh"
    with session_scope() as session:
        service.replace_shares(session, session.get(User, world.owner), board, [])
    assert _detail(api, second, world.reader)["cards"] == []
    assert api.get(f"{_card_path(board, card_id)}/changes", headers={"X-Test-User": world.reader}).status_code == 404


def test_derived_card_keeps_distinct_value_filter_and_join_paths_from_collection(api, world, factory):
    derived_code = factory.metric(world.owner, world.owner)
    with session_scope() as session:
        base = session.get(MetricVersion, world.version)
        downstream = session.get(Asset, world.asset)
        upstream = Asset(
            datasource_id=downstream.datasource_id,
            domain_id=downstream.domain_id,
            catalog_name=downstream.catalog_name,
            db_name=downstream.db_name,
            name="station_records",
            kind="table",
        )
        session.add(upstream)
        session.flush()
        edges = {
            "units_passed": "value_direct",
            "units_reworked": "value_computed",
            "station_state": "filter",
            "line_code": "join_key",
        }
        for column, relation in edges.items():
            session.add_all(
                [
                    ColumnFingerprint(asset_id=upstream.id, column_name=column, fingerprint=OLD_FP, status="ok"),
                    LineageEdge(
                        source_asset_id=upstream.id,
                        source_ref="factory.production.station_records",
                        source_column=column,
                        target_asset_id=downstream.id,
                        target_column="accepted_qty",
                        origin="manual",
                        relation=relation,
                    ),
                ]
            )
        metric = session.scalar(select(Metric).where(Metric.code == derived_code))
        metric.name = "折算合格品产量"
        session.add(DomainMember(domain_id=metric.domain_id, user_id=world.reader, role="viewer"))
        derived = MetricVersion(
            metric_id=metric.id,
            version_no=1,
            status="published",
            kind="derived",
            description=metric.name,
            expression=f"{world.code} * 2",
            time_column="production_day",
            timezone="UTC",
            created_by=world.owner,
            components=[
                {
                    "metric_code": world.code,
                    "metric_name": "合格品产量",
                    "version_id": base.id,
                    "version_no": 1,
                    "dependency_fingerprint": base.dependency_fingerprint,
                }
            ],
        )
        session.add(derived)
        session.flush()
        derived_id = derived.id
        board, [card_id] = _board(session, world, "折算产量", "折算产量", version_id=derived_id, viewers=[world.reader])
        change_id = _change(session, world, "accepted_qty", upstream=[(upstream.id, column) for column in edges])

    detail = _detail(api, change_id, world.reader)
    [card] = detail["cards"]
    assert (card["metric_code"], card["metric_version_id"], card["state"]) == (derived_code, derived_id, "blocked")
    assert card["task_id"] == next(task["id"] for task in detail["tasks"] if task["target"]["id"] == derived_id)
    assert {
        (path["role"], column) for path in card["paths"] for column in edges if column in " ".join(path["steps"])
    } == {("value", "units_passed"), ("value", "units_reworked"), ("filter", "station_state"), ("join", "line_code")}
    assert _links(api, board, card_id, world.reader) == [{"change_set_id": change_id, "state": "blocked"}]


def test_incomplete_evidence_keeps_a_governed_card_blocked(api, world):
    with session_scope() as session:
        board, [card_id] = _board(session, world, "班次看板", "班次合格品")
        change_id = _change(session, world, "accepted_qty", status="unknown")

    detail = _detail(api, change_id, world.owner)
    [card] = detail["cards"]
    assert (card["level"], card["state"]) == ("possibly_affected", "blocked")
    assert _links(api, board, card_id, world.owner) == [{"change_set_id": change_id, "state": "blocked"}]
    result = _json(api.get(f"{_card_path(board, card_id)}/data"))
    assert (result["status"], result["error_code"]) == ("error", "metric_affected")
    assert "rows" not in result


def test_review_restoration_uses_each_readers_latest_answer_from_the_current_card(api, world):
    with session_scope() as session:
        board, [card_id] = _board(session, world, "班次看板", "班次合格品", viewers=[world.reader])
        change_id = _change(session, world, "accepted_qty")
        task = session.scalar(select(ReviewTask).where(ReviewTask.change_set_id == change_id))
        _set_fingerprint(session, world.asset, "accepted_qty", OLD_FP)
        session.flush()
        changes.resolve_task(session, session.get(User, world.owner), task, "restored", "确认旧定义恢复")
        resolved_at = task.resolved_at
        dashboard = session.get(Dashboard, board)
        [card] = service._current(session, dashboard).cards
        key = data.origin_key(dashboard, card, card["intent"])

    def add_answer(user, status, seconds):
        with session_scope() as session:
            session.add(
                Answer(
                    asked_by=user,
                    asked_at=resolved_at + timedelta(seconds=seconds),
                    question=card["title"],
                    status=status,
                    model_adapter="dashboard",
                    origin="dashboard",
                    origin_key=key,
                    metric_version_ids=[world.version],
                )
            )

    def assert_state(user, state):
        [card] = _detail(api, change_id, user)["cards"]
        assert card["state"] == state
        assert _links(api, board, card_id, user) == [{"change_set_id": change_id, "state": state}]

    add_answer(world.reader, "answered", -1)
    assert_state(world.reader, "pending_refresh")
    add_answer(world.owner, "answered", 1)
    add_answer(world.reader, "error", 1)
    assert_state(world.owner, "refreshed")
    assert_state(world.reader, "error")
    add_answer(world.reader, "answered", 2)
    assert_state(world.reader, "refreshed")


def test_retired_card_matches_published_replacement_only_when_it_has_an_impact(api, world):
    with session_scope() as session:
        board, [card_id] = _board(session, world, "班次看板", "班次合格品")
        first = _change(session, world, "accepted_qty")
        task = session.scalar(select(ReviewTask).where(ReviewTask.change_set_id == first))
        changes.resolve_task(session, session.get(User, world.owner), task, "retired", "停用受影响的旧版本")

    assert _links(api, board, card_id, world.owner) == [{"change_set_id": first, "state": "retired"}]
    with session_scope() as session:
        _set_fingerprint(session, world.asset, "shift_status", NEW_FP)
        v2 = _base_version(
            session, session.get(Metric, world.metric), session.get(Asset, world.asset), number=2, fingerprint=NEW_FP
        )
        v2_id = v2.id

    assert _detail(api, first, world.owner)["cards"] == []
    assert _links(api, board, card_id, world.owner) == []
    with session_scope() as session:
        second = _change(session, world, "shift_status", fingerprint="c" * 64)

    [card] = _detail(api, second, world.owner)["cards"]
    assert (card["metric_version_id"], card["version_no"], card["pinned_no"]) == (v2_id, 2, 1)
    assert _links(api, board, card_id, world.owner) == [{"change_set_id": second, "state": "blocked"}]
