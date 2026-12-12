"""卡片取数沿用读者治理、问数记录与图表契约。"""

from __future__ import annotations

from copy import deepcopy
from datetime import date

import pytest
from sqlalchemy import select

from avelis.ask import service as ask
from avelis.dashboards import data, links, service
from avelis.governance.errors import Invalid
from avelis.models import Answer, AuditEvent, Dashboard
from tests.unit.test_dashboards import (
    METRIC,
    VERSION,
    board_api,  # noqa: F401
    board_db,  # noqa: F401
    metric_version,
    pin,
    saved_answer,
    share,
)
from tests.unit.test_report_delivery import db  # noqa: F401


def test_fixed_and_rolling_windows_keep_inputs_and_shift_comparisons():
    card = {
        "intent": {
            "start_date": "2026-01-01",
            "end_date": "2026-01-03",
            "compare_start": "2025-12-29",
            "compare_end": "2025-12-31",
            "filters": [{"dimension": "a", "values": ["original"]}],
        },
        "window": {"mode": "fixed", "span_days": 3, "lag_days": 2},
    }
    original = deepcopy(card)
    fixed = data.resolve_window(card, today=date(2026, 2, 10))
    assert fixed == card["intent"]
    fixed["filters"][0]["values"].append("changed")
    assert card == original
    card["window"]["mode"] = "rolling"
    rolling = data.resolve_window(card, today=date(2026, 2, 10))
    assert rolling == {
        **original["intent"],
        "start_date": "2026-02-06",
        "end_date": "2026-02-08",
        "compare_start": "2026-02-03",
        "compare_end": "2026-02-05",
    }


def test_origin_key_changes_with_card_version_and_resolved_dates():
    dashboard = Dashboard(id="board", current_version=1)
    card = {"id": "card"}
    intent = {"start_date": "2026-01-01", "end_date": "2026-01-03"}
    key = data.origin_key(dashboard, card, intent)
    assert len(key) == 32 and int(key, 16) >= 0
    assert data.origin_key(dashboard, card, dict(reversed(list(intent.items())))) == key
    assert data.origin_key(dashboard, {"id": "other"}, intent) != key
    assert data.origin_key(dashboard, card, {**intent, "compare_start": "2025-12-31"}) != key
    dashboard.current_version += 1
    assert data.origin_key(dashboard, card, intent) != key


def test_linked_selection_intersects_all_existing_filters_without_mutating_intent():
    intent = {
        "filters": [
            {"dimension": "region", "values": ["South", "East"]},
            {"dimension": "product", "values": ["Hardware"]},
            {"dimension": "region", "values": ["East", "North"]},
        ]
    }
    original = deepcopy(intent)

    selected = links.apply_filters(intent, dimension="region", value="East")

    assert selected is not None
    assert {(item["dimension"], tuple(item["values"])) for item in selected["filters"]} == {
        ("region", ("East",)),
        ("product", ("Hardware",)),
    }
    for disallowed in ("North", "South", "West"):
        assert links.apply_filters(intent, dimension="region", value=disallowed) is None
    assert intent == original


def test_linked_selection_adds_a_predicate_for_an_unfiltered_dimension():
    intent = {"filters": [{"dimension": "product", "values": ["Hardware"]}]}

    selected = links.apply_filters(intent, dimension="region", value="East")

    assert selected is not None
    assert {item["dimension"]: item["values"] for item in selected["filters"]} == {
        "product": ["Hardware"],
        "region": ["East"],
    }
    assert intent == {"filters": [{"dimension": "product", "values": ["Hardware"]}]}


def test_linked_date_range_rejects_reversed_endpoints():
    with pytest.raises(Invalid):
        links.apply_filters({}, start_date=date(2026, 1, 31), end_date=date(2026, 1, 1))


def test_linked_date_range_intersects_existing_window_inclusively():
    intent = {"start_date": "2028-02-27", "end_date": "2028-02-29"}

    selected = links.apply_filters(intent, start_date=date(2028, 2, 29), end_date=date(2028, 3, 2))

    assert selected is not None
    assert (selected["start_date"], selected["end_date"]) == ("2028-02-29", "2028-02-29")
    assert links.apply_filters(intent, start_date=date(2028, 3, 1), end_date=date(2028, 3, 2)) is None
    assert intent == {"start_date": "2028-02-27", "end_date": "2028-02-29"}


def test_origin_key_normalizes_filters_and_isolates_linked_selections():
    dashboard, card = Dashboard(id="board", current_version=1), {"id": "card"}
    region = {"dimension": "region", "values": ["South", "East"]}
    product = {"dimension": "product", "values": ["Hardware"]}
    intent = {"start_date": "2026-01-01", "end_date": "2026-01-31", "filters": [region, product]}
    reordered = {**intent, "filters": [product, {**region, "values": ["East", "South"]}]}
    key = data.origin_key(dashboard, card, intent)

    assert data.origin_key(dashboard, card, reordered) == key
    east = links.apply_filters(intent, dimension="region", value="East")
    south = links.apply_filters(intent, dimension="region", value="South")
    assert east is not None and south is not None
    east_key = data.origin_key(dashboard, card, east)
    assert len({key, east_key, data.origin_key(dashboard, card, south)}) == 3
    assert data.origin_key(dashboard, card, {**east, "start_date": "2026-01-02"}) != east_key


@pytest.mark.parametrize(
    ("source", "component"),
    [("explore", "chart"), ("answer", "text")],
)
def test_explore_and_text_cards_stay_out_of_linkage(source, component):
    card = {
        "source": {"type": source},
        "presentation": {"components": [component]},
        "metric_codes": [METRIC],
        "intent": {"metric_codes": [METRIC]},
    }

    assert not links.governed(card)
    assert not links.date_linkable(card)


def test_custom_comparison_disables_date_linkage_for_a_governed_card():
    card = {
        "source": {"type": "answer"},
        "presentation": {"components": ["chart"]},
        "metric_codes": [METRIC],
        "intent": {"metric_codes": [METRIC], "start_date": "2026-01-01", "end_date": "2026-01-31"},
    }
    custom = {
        **card,
        "intent": {
            **card["intent"],
            "compare": "custom",
            "compare_start": "2025-12-07",
            "compare_end": "2025-12-18",
        },
    }

    assert links.date_linkable(card)
    assert links.governed(custom)
    assert not links.date_linkable(custom)


@pytest.fixture
def pinned(board_db):
    db = board_db
    dashboard = service.create_dashboard(db.session, db.owner, title="Board", description=None)
    source = saved_answer(db.session, db.owner, question="Card title")
    pin(
        db.session,
        db.owner,
        dashboard,
        source,
        presentation={"components": ["chart"], "preference": {"kind": "bar", "title": "Preferred title"}},
    )
    service.replace_shares(db.session, db.owner, dashboard.id, [share("user", "reader"), share("user", "outsider")])
    [card] = service._current(db.session, dashboard).cards
    db.session.commit()
    return dashboard, card, source


@pytest.fixture
def governed_query(monkeypatch):
    calls = []

    def fulfil(session, user, intent, answer, catalog):
        assert answer.asked_by == user.id and answer.origin == "dashboard" and answer.thread_id is None
        assert intent.metric_codes == [METRIC]
        version = catalog.versions[METRIC][1].id
        calls.append((user.id, version))
        answer.status = "answered"
        answer.metric_version_ids = [version]
        answer.sql = "SELECT 1"
        answer.result = {
            "columns": ["group", "value"],
            "rows": [["Group A", 11 if user.id == "owner" else 7]],
            "units": {"value": {"unit": "u"}},
            "polarity": {"value": "up_good"},
            "column_roles": {
                "value": {"role": "measure", "label": "Value", "additive": True},
                "group": {"role": "dimension", "label": "Group"},
            },
        }
        answer.evidence = {"sources": [{"asset_id": "source", "qualified": "sample"}]}
        answer.freshness = {"as_of": "2026-01-01"}

    monkeypatch.setattr(ask, "fulfil", fulfil)
    return calls


def test_each_reader_queries_as_themself_and_reuses_own_answer(board_db, pinned, governed_query):
    db = board_db
    dashboard, card, _ = pinned
    first = data.card_data(db.session, db.owner, dashboard.id, card["id"])
    second = data.card_data(db.session, db.reader, dashboard.id, card["id"])
    cached = data.card_data(db.session, db.reader, dashboard.id, card["id"])
    forced = data.card_data(db.session, db.reader, dashboard.id, card["id"], force=True)

    assert first["status"] == second["status"] == cached["status"] == forced["status"] == "ok"
    assert first["rows"] == [["Group A", 11]]
    assert second["rows"] == cached["rows"] == forced["rows"] == [["Group A", 7]]
    assert second["answer_id"] == cached["answer_id"] and cached["cache_hit"]
    assert len({first["answer_id"], second["answer_id"], forced["answer_id"]}) == 3
    assert governed_query == [("owner", VERSION), ("reader", VERSION), ("reader", VERSION), ("reader", VERSION)]
    assert second["window"] == {"start": "2026-01-01", "end": "2026-01-03"}
    assert second["column_roles"]["value"]["role"] == "measure" and second["polarity"] == {"value": "up_good"}
    assert second["charts"][0]["title"] == "Preferred title" and second["sources"][0]["asset_id"] == "source"

    answers = db.session.scalars(select(Answer).where(Answer.origin == "dashboard")).all()
    assert len(answers) == 3
    assert {(answer.question, answer.thread_id) for answer in answers} == {("Card title", None)}
    audits = db.session.scalars(select(AuditEvent).where(AuditEvent.action == "ask")).all()
    assert {event.object_id for event in audits} == {answer.id for answer in answers}


def test_version_change_requeries_and_forbidden_reader_has_no_data(board_db, pinned, governed_query):
    db = board_db
    dashboard, card, _ = pinned
    before = data.card_data(db.session, db.reader, dashboard.id, card["id"])
    assert not before["version_changed"]
    db.session.add(metric_version(2))
    db.session.flush()
    after = data.card_data(db.session, db.reader, dashboard.id, card["id"])
    assert after["version_changed"] and after["answer_id"] != before["answer_id"]
    assert after["metric_versions"] == {
        METRIC: {"pinned": VERSION, "current": f"{METRIC}-v2", "pinned_no": 1, "current_no": 2}
    }
    hidden = data.card_data(db.session, db.outsider, dashboard.id, card["id"])
    assert hidden == {"card_id": card["id"], "status": "forbidden"}
    assert [user for user, _ in governed_query] == ["reader", "reader"]


def test_linked_request_cannot_read_a_forbidden_target(board_db, pinned, governed_query):
    db = board_db
    dashboard, card, _ = pinned
    assert data.card_data(db.session, db.owner, dashboard.id, card["id"])["status"] == "ok"

    hidden = data.card_data(
        db.session,
        db.outsider,
        dashboard.id,
        card["id"],
        start_date=date(2026, 1, 2),
        end_date=date(2026, 1, 3),
        source_card_id="hidden-source",
        dimension="group",
        value="restricted-filter",
    )

    assert hidden == {"card_id": card["id"], "status": "forbidden"}
    assert governed_query == [("owner", VERSION)]


def test_revocation_at_fulfil_does_not_serve_previous_rows(board_db, pinned, governed_query, monkeypatch):
    db = board_db
    dashboard, card, _ = pinned
    before = data.card_data(db.session, db.reader, dashboard.id, card["id"])

    def denied(session, user, intent, answer, catalog):
        assert user.id == "reader"
        answer.status, answer.error_code, answer.message = "denied", "permission", "Blocked"

    monkeypatch.setattr(ask, "fulfil", denied)
    view = data.card_data(db.session, db.reader, dashboard.id, card["id"])
    assert view["status"] == "error" and view["error_code"] == "permission"
    assert view["answer_id"] != before["answer_id"] and "rows" not in view


def test_fulfil_exception_is_a_card_error(board_db, pinned, monkeypatch):
    dashboard, card, _ = pinned

    def fail(*args, **kwargs):
        raise RuntimeError("internal connector error")

    monkeypatch.setattr(ask, "fulfil", fail)
    view = data.card_data(board_db.session, board_db.reader, dashboard.id, card["id"])
    assert view["status"] == "error" and view["error_code"] == "ask_error"
    assert "rows" not in view and "internal connector error" not in view["message"]


def test_answer_history_hides_dashboard_answers_but_owner_can_open_them(board_api, pinned, governed_query):
    dashboard, card, source = pinned
    http = board_api.http
    response = http.get(f"/api/dashboards/{dashboard.id}/cards/{card['id']}/data")
    assert response.status_code == 200, response.text
    answer_id = response.json()["answer_id"]
    assert [item["id"] for item in http.get("/api/answers").json()] == [source.id]
    assert http.get(f"/api/answers/{answer_id}").json()["id"] == answer_id
    board_api.actors["user"] = board_api.db.reader
    assert http.get(f"/api/answers/{answer_id}").status_code == 404
    board_api.actors["user"] = board_api.db.admin
    assert [item["id"] for item in http.get("/api/answers", params={"all_users": True}).json()] == [source.id]


def test_fulfil_exception_after_changes_is_still_a_card_error(board_db, pinned, monkeypatch):
    # 保存点回滚会让回答在保存点内改过的属性全部过期；收尾时仍要得到卡片错误，而不是属性未加载的异常
    dashboard, card, _ = pinned

    def fail_after_changes(session, user, intent, answer, catalog):
        answer.steps = [{"step": "plan"}]
        answer.plan = {"partial": True}
        session.flush()
        raise RuntimeError("internal connector error")

    monkeypatch.setattr(ask, "fulfil", fail_after_changes)
    view = data.card_data(board_db.session, board_db.reader, dashboard.id, card["id"])
    assert view["status"] == "error" and view["error_code"] == "ask_error"
    assert "rows" not in view


def test_rolling_grained_comparison_stays_period_by_period(board_db, pinned, governed_query, monkeypatch):
    """按月逐期对比的滚动卡片（ADR 0032）：每次按新窗口整体平移，不因按天平移的旧对比日期改成 custom。"""
    from sqlalchemy.orm.attributes import flag_modified

    db = board_db
    dashboard, card, _ = pinned
    current = service._current(db.session, dashboard)
    current.cards = [
        {
            **c,
            "window": {"mode": "rolling", "span_days": 90, "lag_days": 0},
            "intent": {
                **c["intent"],
                "start_date": "2026-01-01",
                "end_date": "2026-03-31",
                "time_grain": "month",
                "compare": "previous_period",
                "compare_start": "2025-12-01",
                "compare_end": "2026-02-28",
            },
        }
        if c["id"] == card["id"]
        else c
        for c in current.cards
    ]
    flag_modified(current, "cards")
    db.session.commit()
    seen = []
    inner = ask.fulfil

    def spy(session, user, intent, answer, catalog):
        seen.append((intent.compare, intent.time_grain))
        inner(session, user, intent, answer, catalog)

    monkeypatch.setattr(ask, "fulfil", spy)
    assert data.card_data(db.session, db.owner, dashboard.id, card["id"])["status"] == "ok"
    assert seen == [("previous_period", "month")]


def test_pinned_grained_comparison_records_shifted_window():
    """固定为卡片时记录的对比窗口与问数执行一致：按月环比是整体平移一个月（ADR 0032）。"""
    query = service._governed_query(
        {
            "metric_codes": [METRIC],
            "start_date": "2026-01-01",
            "end_date": "2026-03-31",
            "time_grain": "month",
            "compare": "previous_period",
        },
        {METRIC: VERSION},
        "fixed",
    )
    assert (query["intent"]["compare_start"], query["intent"]["compare_end"]) == ("2025-12-01", "2026-02-28")
