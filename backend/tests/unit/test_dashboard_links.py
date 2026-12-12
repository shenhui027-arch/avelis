"""看板联动从编辑到读取，保留真实版本、鉴权与审计，替换仓库执行。"""

from types import SimpleNamespace

import pytest

from avelis.ask import service as ask
from avelis.dashboards import links, service
from avelis.models import Answer, Asset, MetricVersion
from tests.unit.test_dashboards import (
    VERSION,
    board_api,  # noqa: F401
    board_db,  # noqa: F401
    metric_version,
    pin,
    saved_answer,
    share,
)
from tests.unit.test_report_delivery import db  # noqa: F401


@pytest.fixture
def linked(board_api, monkeypatch):
    db, http = board_api.db, board_api.http
    board = service.create_dashboard(db.session, db.owner, title="Board", description=None)
    version = db.session.get(MetricVersion, VERSION)
    version.dimensions = [{"name": "chamber", "column": "b.chamber"}]
    answer = saved_answer(db.session, db.owner)
    answer.intent = {**answer.intent, "group_by": ["chamber"], "filters": []}
    pin(db.session, db.owner, board, answer, presentation={"components": ["chart", "ranking"]})
    total = saved_answer(db.session, db.owner)
    total.intent = {**total.intent, "filters": [{"dimension": "chamber", "values": ["A", "B"]}]}
    pin(db.session, db.owner, board, total, presentation={"components": ["kpi"]})
    service.replace_shares(db.session, db.owner, board.id, [share("user", "reader")])
    db.session.commit()
    path = f"/api/dashboards/{board.id}"
    source, untouched, target = http.get(path).json()["cards"]
    assert source["link_candidates"] == {"chamber": [untouched["id"], target["id"]]}
    assert not source.get("link_targets")
    config = {
        "base_version": 3,
        "title": "Board",
        "cards": [
            {"id": source["id"], "link_dimension": "chamber", "link_targets": [target["id"]], "date_linked": True},
            {"id": untouched["id"]},
            {"id": target["id"], "date_linked": True},
        ],
    }
    assert http.put(path, json=config).status_code == 200
    state = SimpleNamespace(
        path=path,
        source=f"{path}/cards/{source['id']}/data",
        target=f"{path}/cards/{target['id']}/data",
        untouched=f"{path}/cards/{untouched['id']}/data",
        config=config,
        selection={"source_card_id": source["id"], "dimension": "chamber", "value": "A"},
        masked=False,
        queries=[],
    )

    def fulfil(session, user, intent, answer, catalog):
        state.queries.append((user.id, intent))
        answer.status, answer.sql, answer.metric_version_ids = "answered", "SELECT 1", [VERSION]
        values = {"A": 12, "B": 17, "C": 26} if user == db.owner else {"A": 5}
        if intent.group_by:
            answer.result = {"columns": ["chamber", "value"], "rows": [[k, v] for k, v in values.items()]}
            if state.masked:
                answer.evidence = {"pii_column_specs": {"chamber": {"masked": True}}}
        else:
            amount = sum(values.get(k, 0) for k in intent.filters[0].values)
            answer.result = {"columns": ["value"], "rows": [[amount]]}

    monkeypatch.setattr(ask, "fulfil", fulfil)
    return state


def test_selection_is_replayed_for_current_reader_before_reuse(board_api, linked):
    api, p = board_api, linked
    original = api.http.get(p.path).json()
    assert api.http.get(p.target).json()["rows"] == [[29]]
    first = api.http.post(p.target, json=p.selection).json()
    assert first["rows"] == [[12]]
    assert api.http.post(p.target, json={**p.selection, "value": "B"}).json()["rows"] == [[17]]
    assert api.http.post(p.target, json=p.selection).json()["answer_id"] == first["answer_id"]
    api.db.session.get(Answer, first["answer_id"]).recheck_status = "reconfirmed"
    api.db.session.commit()
    assert api.http.post(p.target, json=p.selection).json()["answer_id"] != first["answer_id"]
    after = api.http.get(p.path).json()
    assert after["cards"] == original["cards"] and after["current_version"] == original["current_version"]
    api.actors["user"] = api.db.reader
    reader = api.http.post(p.target, json=p.selection).json()
    assert reader["rows"] == [[5]] and reader["answer_id"] != first["answer_id"]
    assert api.http.post(p.target, json={**p.selection, "value": "B"}).status_code == 422
    assert p.queries[-1][0] == "reader" and p.queries[-1][1].group_by == ["chamber"]
    p.masked = True
    assert api.http.post(p.target, json=p.selection).json() == {
        "card_id": p.config["cards"][2]["id"],
        "status": "forbidden",
    }
    assert "selectable_dimension" not in api.http.get(p.source).json()


def test_rejects_unlinked_source_dimension_and_date_and_honors_conflicts(board_api, linked):
    http, p = board_api.http, linked
    dates = {"start_date": "2026-01-02", "end_date": "2026-01-03"}
    for path, payload in (
        (p.untouched, dates),
        (p.untouched, p.selection),
        (p.source, p.selection),
        (p.target, {**p.selection, "dimension": "label"}),
        (p.target, {**p.selection, "source_card_id": "different"}),
        (p.target, {**dates, "sql": "SELECT 1"}),
        (p.target, {"end_date": "2026-01-01"}),
    ):
        assert http.post(path, json=payload).status_code == 422
    assert not p.queries
    assert http.post(p.target, json={**p.selection, "value": "C"}).json()["rows"] == []
    assert len(p.queries) == 1 and p.queries[0][1].group_by == ["chamber"]
    assert http.post(p.target, json={**p.selection, **dates}).json()["rows"] == [[12]]
    assert [str(intent.start_date) for _, intent in p.queries[-2:]] == ["2026-01-02"] * 2
    assert http.get(p.target).json()["window"] == {"start": "2026-01-01", "end": "2026-01-03"}


def test_invalid_edits_and_removal_cannot_retain_a_target(board_api, linked):
    http, p = board_api.http, linked
    config = {**p.config, "base_version": 4}
    source, other, target = config["cards"]
    for patch in (
        {"link_targets": [source["id"]]},
        {"link_targets": ["missing"]},
        {"link_dimension": "label"},
        {"link_targets": [target["id"], target["id"]]},
    ):
        edited = {**config, "cards": [{**source, **patch}, other, target]}
        assert http.put(p.path, json=edited).status_code == 422
    removed = http.put(p.path, json={**config, "cards": [{"id": source["id"]}, other]}).json()
    assert "link_targets" not in removed["cards"][0]
    restored = http.post(f"{p.path}/versions/4/restore", json={"base_version": 5}).json()
    assert restored["cards"][0]["link_targets"] == [target["id"]]
    assert http.post(p.target, json=p.selection).json()["rows"] == [[12]]


def test_reader_loses_access_when_new_metric_source_is_private(board_api, linked):
    db, http, p = board_api.db, board_api.http, linked
    board_api.actors["user"] = db.reader
    assert http.post(p.target, json=p.selection).json()["rows"] == [[5]]
    db.session.add(
        Asset(
            id="private-asset",
            datasource_id="ds",
            kind="table",
            catalog_name="c",
            db_name="d",
            name="p",
            domain_id="private",
        )
    )
    db.session.flush()
    current = metric_version(2)
    current.base_asset_id = "private-asset"
    current.dimensions = [{"name": "chamber", "column": "b.chamber"}]
    db.session.add(current)
    db.session.commit()
    assert all(card["access"] == "forbidden" and "intent" not in card for card in http.get(p.path).json()["cards"])
    assert http.post(p.target, json=p.selection).json() == {
        "card_id": p.config["cards"][2]["id"],
        "status": "forbidden",
    }
    assert len(p.queries) == 2


def test_template_candidates_use_the_current_metric_and_grouped_dimension(board_api, linked):
    cards = board_api.http.get(linked.path).json()["cards"]
    source = {**cards[0], "source": {"type": "template"}}
    total = {**cards[-1], "source": {"type": "template"}}
    other = {**total, "id": "other", "metric_codes": ["other"]}
    multiple = {**total, "id": "many", "metric_codes": [*total["metric_codes"], "other"]}
    session = board_api.db.session
    versions = service._visible_catalog(session, board_api.db.owner).versions
    assert links.candidates(session, source, [source, total, other, multiple], versions) == {"chamber": [total["id"]]}
    assert links.candidates(session, total, [source], versions) == {}


def test_derived_link_checks_each_locked_leaf_before_offering_a_dimension():
    metric = SimpleNamespace(id="ratio")
    root = SimpleNamespace(
        id="ratio-v1",
        kind="derived",
        status="published",
        dimensions=[{"name": "machine"}],
        components=[{"version_id": name} for name in ("a", "b")],
    )
    objects = {}
    for key in ("a", "b"):
        objects[key] = SimpleNamespace(
            id=key,
            kind="base",
            metric_id=f"metric-{key}",
            dimensions=[{"name": "machine"}],
            base_asset_id=f"asset-{key}",
            status="published",
        )
        objects[f"metric-{key}"] = SimpleNamespace(id=f"metric-{key}")
        objects[f"asset-{key}"] = SimpleNamespace(datasource_id="shared")
    session = SimpleNamespace(get=lambda model, key: objects.get(key))
    source = {
        "id": "chart",
        "source": {"type": "template"},
        "metric_codes": [metric.id],
        "intent": {"group_by": ["machine"]},
        "presentation": {"components": ["chart"]},
    }
    target = {**source, "id": "total"}
    versions = {metric.id: (metric, root)}
    assert links.candidates(session, source, [target], versions) == {"machine": ["total"]}
    objects["asset-b"].datasource_id = "other"
    assert links.candidates(session, source, [target], versions) == {}
    objects["asset-b"].datasource_id = "shared"
    objects["b"].dimensions[0]["filterable"] = False
    assert links.candidates(session, source, [target], versions) == {}
