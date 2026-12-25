"""看板滚动/固定对比卡片生效窗口与 plan_subqueries 一致性回归（Issue #251）。"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from sqlalchemy.orm.attributes import flag_modified

from avelis.ask import service as ask
from avelis.dashboards import data, service
from avelis.models import Answer
from tests.unit.test_dashboards import (
    METRIC,
    board_api,  # noqa: F401
    board_db,  # noqa: F401
    pin,
    saved_answer,
)
from tests.unit.test_report_delivery import db  # noqa: F401


def _configure_card(db_bundle, *, window: dict[str, Any], intent_patch: dict[str, Any]):
    dashboard = service.create_dashboard(db_bundle.session, db_bundle.owner, title="Window Board", description=None)
    source = saved_answer(db_bundle.session, db_bundle.owner, question="Rolling comparison card")
    pin(db_bundle.session, db_bundle.owner, dashboard, source)
    current = service._current(db_bundle.session, dashboard)
    [card] = current.cards
    current.cards = [
        {
            **card,
            "window": window,
            "intent": {
                **card["intent"],
                "metric_codes": [METRIC],
                **intent_patch,
            },
        }
    ]
    flag_modified(current, "cards")
    db_bundle.session.commit()
    return dashboard, current.cards[0]


def _install_plan_spy(monkeypatch, today: date):
    captured: list[dict[str, Any]] = []

    monkeypatch.setattr(data, "business_today", lambda _tz: today)

    def spy_fulfil(session, user, intent, answer, catalog):
        subs = ask.plan_subqueries(intent)
        captured.append({"intent": intent, "subqueries": subs})
        version = catalog.versions[METRIC][1].id
        answer.status = "answered"
        answer.metric_version_ids = [version]
        answer.sql = "SELECT 1"
        answer.result = {
            "columns": ["period", "value"],
            "rows": [["2027-01", 100]],
            "units": {"value": {"unit": "u"}},
            "polarity": {"value": "up_good"},
            "column_roles": {
                "period": {"role": "time", "label": "期间"},
                "value": {"role": "measure", "label": "值", "additive": True},
            },
        }
        answer.evidence = {"sources": [{"asset_id": "source", "qualified": "sample"}]}
        answer.freshness = {"as_of": today.isoformat()}

    monkeypatch.setattr(ask, "fulfil", spy_fulfil)
    return captured


def _subquery_windows(subqueries: list[ask.Subquery]) -> dict[str, tuple[str, str]]:
    return {
        ("current" if sub.period == "current" else "compare"): (sub.start.isoformat(), sub.end.isoformat())
        for sub in subqueries
        if not sub.share_base
    }


def test_rolling_monthly_previous_period_window_matches_plan_subqueries(board_db, monkeypatch):
    """Issue #251：滚动按月环比在 2027-01-31 时，card_data.window 对比期应为 2026-12-01~12-31。"""
    dashboard, card = _configure_card(
        board_db,
        window={"mode": "rolling", "span_days": 31, "lag_days": 0},
        intent_patch={
            "start_date": "2026-10-01",
            "end_date": "2026-10-31",
            "time_grain": "month",
            "compare": "previous_period",
            "compare_start": "2026-09-01",
            "compare_end": "2026-09-30",
        },
    )
    captured = _install_plan_spy(monkeypatch, date(2027, 1, 31))

    result = data.card_data(board_db.session, board_db.owner, dashboard.id, card["id"])

    assert result["status"] == "ok"
    assert len(captured) == 1
    executed = _subquery_windows(captured[0]["subqueries"])
    assert executed == {
        "current": ("2027-01-01", "2027-01-31"),
        "compare": ("2026-12-01", "2026-12-31"),
    }
    assert result["window"] == {
        "start": "2027-01-01",
        "end": "2027-01-31",
        "compare_start": "2026-12-01",
        "compare_end": "2026-12-31",
    }
    assert captured[0]["intent"].compare == "previous_period"
    saved = board_db.session.get(Answer, result["answer_id"])
    assert saved is not None
    assert (saved.intent["compare_start"], saved.intent["compare_end"]) == ("2026-12-01", "2026-12-31")


def test_rolling_monthly_previous_period_api_returns_effective_window(board_api, monkeypatch):
    """API 层返回与 plan_subqueries 一致的生效 window，供普通与展开卡片直接读取。"""
    dashboard, card = _configure_card(
        board_api.db,
        window={"mode": "rolling", "span_days": 31, "lag_days": 0},
        intent_patch={
            "start_date": "2026-10-01",
            "end_date": "2026-10-31",
            "time_grain": "month",
            "compare": "previous_period",
            "compare_start": "2026-09-01",
            "compare_end": "2026-09-30",
        },
    )
    captured = _install_plan_spy(monkeypatch, date(2027, 1, 31))

    response = board_api.http.get(f"/api/dashboards/{dashboard.id}/cards/{card['id']}/data")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == "ok"
    executed = _subquery_windows(captured[0]["subqueries"])
    assert payload["window"] == {
        "start": executed["current"][0],
        "end": executed["current"][1],
        "compare_start": executed["compare"][0],
        "compare_end": executed["compare"][1],
    }
    assert payload["window"] == {
        "start": "2027-01-01",
        "end": "2027-01-31",
        "compare_start": "2026-12-01",
        "compare_end": "2026-12-31",
    }


@pytest.mark.parametrize(
    ("name", "window", "intent_patch", "today", "expected_compare", "expected_window"),
    [
        (
            "fixed_monthly_previous_period",
            {"mode": "fixed", "span_days": 31, "lag_days": 0},
            {
                "start_date": "2026-10-01",
                "end_date": "2026-10-31",
                "time_grain": "month",
                "compare": "previous_period",
                "compare_start": "2026-09-01",
                "compare_end": "2026-09-30",
            },
            date(2027, 1, 31),
            "previous_period",
            {
                "start": "2026-10-01",
                "end": "2026-10-31",
                "compare_start": "2026-09-01",
                "compare_end": "2026-09-30",
            },
        ),
        (
            "fixed_custom_holiday",
            {"mode": "fixed", "span_days": 7, "lag_days": 0},
            {
                "start_date": "2026-02-10",
                "end_date": "2026-02-16",
                "time_grain": None,
                "compare": "custom",
                "compare_start": "2025-01-28",
                "compare_end": "2025-02-03",
            },
            date(2027, 1, 31),
            "custom",
            {
                "start": "2026-02-10",
                "end": "2026-02-16",
                "compare_start": "2025-01-28",
                "compare_end": "2025-02-03",
            },
        ),
        (
            "rolling_custom_comparison",
            {"mode": "rolling", "span_days": 31, "lag_days": 0},
            {
                "start_date": "2026-10-01",
                "end_date": "2026-10-31",
                "time_grain": None,
                "compare": "custom",
                "compare_start": "2026-08-15",
                "compare_end": "2026-09-14",
            },
            date(2027, 1, 31),
            "custom",
            {
                "start": "2027-01-01",
                "end": "2027-01-31",
                "compare_start": "2026-11-15",
                "compare_end": "2026-12-15",
            },
        ),
        (
            "rolling_ungrained_preserves_shifted_gap",
            {"mode": "rolling", "span_days": 31, "lag_days": 0},
            {
                "start_date": "2026-10-01",
                "end_date": "2026-10-31",
                "time_grain": None,
                "compare": "previous_calendar",
                "compare_start": "2026-09-01",
                "compare_end": "2026-09-30",
            },
            date(2027, 1, 31),
            "custom",
            {
                "start": "2027-01-01",
                "end": "2027-01-31",
                "compare_start": "2026-12-02",
                "compare_end": "2026-12-31",
            },
        ),
        (
            "rolling_ungrained_previous_period",
            {"mode": "rolling", "span_days": 31, "lag_days": 0},
            {
                "start_date": "2026-10-01",
                "end_date": "2026-10-31",
                "time_grain": None,
                "compare": "previous_period",
                "compare_start": "2026-08-31",
                "compare_end": "2026-09-30",
            },
            date(2027, 1, 31),
            "previous_period",
            {
                "start": "2027-01-01",
                "end": "2027-01-31",
                "compare_start": "2026-12-01",
                "compare_end": "2026-12-31",
            },
        ),
        (
            "rolling_weekly_52w_yoy",
            {"mode": "rolling", "span_days": 21, "lag_days": 0},
            {
                "start_date": "2026-01-05",
                "end_date": "2026-01-25",
                "time_grain": "week",
                "compare": "previous_year",
                "compare_start": "2025-01-06",
                "compare_end": "2025-01-26",
            },
            date(2027, 1, 31),
            "previous_year",
            {
                "start": "2027-01-11",
                "end": "2027-01-31",
                "compare_start": "2026-01-12",
                "compare_end": "2026-02-01",
            },
        ),
        (
            "rolling_weekly_52w_yoy_leap_year",
            {"mode": "rolling", "span_days": 21, "lag_days": 0},
            {
                "start_date": "2026-01-05",
                "end_date": "2026-01-25",
                "time_grain": "week",
                "compare": "previous_year",
                "compare_start": "2025-01-06",
                "compare_end": "2025-01-26",
            },
            date(2028, 3, 12),
            "previous_year",
            {
                "start": "2028-02-21",
                "end": "2028-03-12",
                "compare_start": "2027-02-22",
                "compare_end": "2027-03-14",
            },
        ),
    ],
    ids=lambda val: val if isinstance(val, str) else None,
)
def test_comparison_window_controls_match_plan_subqueries(
    board_db, monkeypatch, name, window, intent_patch, today, expected_compare, expected_window
):
    """对照场景：固定按月、custom/节假日对比、无时间分组滚动、滚动按周 52 周同比全部与执行计划一致。"""
    dashboard, card = _configure_card(board_db, window=window, intent_patch=intent_patch)
    captured = _install_plan_spy(monkeypatch, today)

    result = data.card_data(board_db.session, board_db.owner, dashboard.id, card["id"])

    assert result["status"] == "ok", name
    executed = _subquery_windows(captured[0]["subqueries"])
    assert captured[0]["intent"].compare == expected_compare
    assert result["window"] == expected_window
    assert (result["window"]["start"], result["window"]["end"]) == executed["current"]
    assert (result["window"]["compare_start"], result["window"]["compare_end"]) == executed["compare"]
