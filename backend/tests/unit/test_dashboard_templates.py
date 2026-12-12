"""通过真实 API 验证模板看板的布局、治理权限及卡片重查。"""

from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from avelis.api.app import create_app
from avelis.api.deps import current_user, get_session
from avelis.dashboards import data, service
from avelis.models import AnalysisRun, Answer, Asset, Dashboard, DashboardVersion, Metric, MetricVersion
from tests.unit.test_dashboard_data import governed_query  # noqa: F401
from tests.unit.test_dashboards import METRIC, VERSION, board_db, share  # noqa: F401
from tests.unit.test_report_delivery import db  # noqa: F401

METRICS = "/api/dashboard-templates/metrics"
CREATE = "/api/dashboards/from-template"
DIMENSION = "group"
SECONDARY = "metric-b"
BODY = {
    "title": "Overview",
    "layout": "ranking",
    "metric_code": METRIC,
    "dimension": DIMENSION,
    "start_date": "2026-01-01",
    "end_date": "2026-01-31",
}


@pytest.fixture
def template_api(board_db):
    session = board_db.session
    primary = session.get(MetricVersion, VERSION)
    primary.dimensions = [{"name": DIMENSION, "column": "b.group_name", "label": "Group"}]
    primary.data_grain = "month"
    session.add(
        Asset(
            id="private-asset",
            datasource_id="ds",
            kind="table",
            catalog_name="c",
            db_name="d",
            name="private_table",
            domain_id="private",
        )
    )
    for code, status, asset_id in (
        (SECONDARY, "published", "asset"),
        ("draft", "draft", "asset"),
        ("affected", "affected", "asset"),
        ("restricted-source", "published", "private-asset"),
    ):
        session.add(
            Metric(
                id=code,
                code=code,
                name=code,
                domain_id="team",
                owner_id=board_db.owner.id,
                created_by=board_db.owner.id,
            )
        )
        session.add(
            MetricVersion(
                id=f"{code}-v1",
                metric_id=code,
                version_no=1,
                status=status,
                description=code,
                base_asset_id=asset_id,
                expression="SUM(b.amount)",
                time_column="b.day",
                timezone="UTC",
                created_by=board_db.owner.id,
            )
        )
    session.commit()

    app = create_app(settings=board_db.settings)
    actors = {"user": board_db.owner}

    def request_session():
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise

    app.dependency_overrides[get_session] = request_session
    app.dependency_overrides[current_user] = lambda: actors["user"]
    with TestClient(app) as client:
        yield SimpleNamespace(http=client, app=app, actors=actors, db=board_db)


def test_metric_list_obeys_publication_and_source_permissions(template_api):
    response = template_api.http.get(METRICS)
    assert response.status_code == 200, response.text
    assert {metric["code"]: metric for metric in response.json()} == {
        METRIC: {
            "code": METRIC,
            "name": "Metric",
            "dimensions": [DIMENSION],
            "dimension_labels": {DIMENSION: "Group"},
            "data_grain": "month",
        },
        SECONDARY: {
            "code": SECONDARY,
            "name": SECONDARY,
            "dimensions": [],
            "dimension_labels": {},
            "data_grain": "day",
        },
    }
    template_api.actors["user"] = template_api.db.outsider
    assert template_api.http.get(METRICS).json() == []


def test_template_routes_require_authentication(template_api):
    del template_api.app.dependency_overrides[current_user]
    assert template_api.http.get(METRICS).status_code == 401
    assert template_api.http.post(CREATE, json=BODY).status_code == 401


@pytest.mark.parametrize(
    ("layout", "secondary", "chart_order"),
    [("ranking", None, ["donut", "line"]), ("trend", SECONDARY, ["line", "bar"])],
)
def test_template_creates_a_private_first_version_with_independent_cards(template_api, layout, secondary, chart_order):
    http, db = template_api.http, template_api.db
    response = http.post(CREATE, json={**BODY, "layout": layout, "secondary_metric_code": secondary})
    assert response.status_code == 201, response.text
    board = response.json()
    assert board["title"] == BODY["title"] and board["owner"]["id"] == db.owner.id
    assert board["current_version"] == 1 and board["role"] == "owner" and board["shares"] == []
    path = f"/api/dashboards/{board['id']}"
    reloaded = http.get(path)
    assert reloaded.status_code == 200, reloaded.text
    assert reloaded.json()["cards"] == board["cards"]
    assert db.session.scalars(select(DashboardVersion.version)).all() == [1]
    assert db.session.scalars(select(Answer.id)).all() == []
    assert db.session.scalars(select(AnalysisRun.id)).all() == []

    cards = board["cards"]
    kpi_codes = [METRIC, SECONDARY] if secondary else [METRIC]
    assert len({card["id"] for card in cards}) == len(cards) == len(kpi_codes) + 3
    *kpis, left, right, table = cards
    assert [card["presentation"]["components"] for card in cards] == (
        [["kpi"]] * len(kpis) + [["chart"], ["chart"], ["table"]]
    )
    assert {card["y"] for card in kpis} == {0}
    assert max(card["y"] + card["height"] for card in kpis) <= left["y"] == right["y"]
    assert left["x"] == 0 and left["width"] > right["width"]
    assert right["x"] >= left["width"] and right["x"] + right["width"] <= 12
    assert table["x"] == 0 and table["width"] == 12
    assert table["y"] >= max(card["y"] + card["height"] for card in (left, right))
    assert [card["presentation"]["chart_kind"] for card in (left, right)] == chart_order
    assert [card["a2ui"][0]["createSurface"]["components"][1]["kind"] for card in (left, right)] == chart_order

    for card, code in zip(cards, [*kpi_codes, METRIC, METRIC, METRIC], strict=True):
        assert card["access"] == "ok" and card["source"]["type"] == "template"
        assert card["metric_codes"] == card["intent"]["metric_codes"] == [code]
        assert card["pinned_versions"] == {code: f"{code}-v1"}
        assert card["window"]["mode"] == "fixed"
        assert card["intent"]["start_date"] == BODY["start_date"] and card["intent"]["end_date"] == BODY["end_date"]
        surface = card["a2ui"][0]["createSurface"]
        assert surface["surfaceId"] == f"dashboard-{card['id']}"
        assert [node["id"] for node in surface["components"]] == ["root", *card["presentation"]["components"]]

    breakdown, trend = (left, right) if layout == "ranking" else (right, left)
    assert all(card["date_linked"] for card in cards)
    assert breakdown["title"].startswith("Group · ")
    assert breakdown["link_dimension"] == DIMENSION
    assert breakdown["link_targets"] == [kpis[0]["id"], trend["id"]]
    assert all(card["intent"]["group_by"] == [] for card in kpis)
    assert breakdown["intent"]["group_by"] == [DIMENSION] and breakdown["intent"]["order"] == "desc"
    assert breakdown["intent"]["limit"] == (None if layout == "ranking" else 10)
    assert breakdown["intent"]["share_by"] == table["intent"]["share_by"]
    assert table["intent"]["limit"] is None
    assert trend["intent"]["group_by"] == [] and trend["intent"]["time_grain"] == "month"
    assert table["intent"]["group_by"] == [DIMENSION]
    assert table["intent"]["share_by"] == ([DIMENSION] if layout == "ranking" else [])
    template_api.actors["user"] = db.reader
    assert http.get(path).status_code == 404


@pytest.mark.parametrize(
    ("changes", "status"),
    [
        ({"layout": "other"}, 422),
        ({"start_date": "2026-02-30"}, 422),
        ({"start_date": "2026-02-01"}, 422),
        ({"start_date": "2010-01-01"}, 422),
        ({"dimension": "invalid"}, 422),
        ({"intent": {"group_by": ["invalid"]}}, 422),
        ({"secondary_metric_code": METRIC}, 422),
        ({"metric_code": "unknown"}, 403),
        ({"metric_code": "draft"}, 403),
        ({"metric_code": "affected"}, 403),
        ({"metric_code": "restricted-source"}, 403),
        ({"secondary_metric_code": "restricted-source"}, 403),
    ],
)
def test_invalid_template_leaves_no_dashboard(template_api, changes, status):
    response = template_api.http.post(CREATE, json={**BODY, **changes})
    assert response.status_code == status, response.text
    assert template_api.db.session.scalars(select(Dashboard.id)).all() == []
    assert template_api.db.session.scalars(select(DashboardVersion.id)).all() == []


def test_ranking_template_omits_share_for_nonadditive_measures(template_api):
    session = template_api.db.session
    version = session.get(MetricVersion, VERSION)
    version.expression = "AVG(b.amount)"
    session.commit()

    response = template_api.http.post(CREATE, json=BODY)
    assert response.status_code == 201, response.text
    _, breakdown, _, table = response.json()["cards"]
    assert breakdown["presentation"]["chart_kind"] == "bar"
    assert breakdown["intent"]["share_by"] == []
    assert table["presentation"]["components"] == ["table"]
    assert table["intent"]["group_by"] == [DIMENSION]
    assert table["intent"]["share_by"] == []


def test_shared_template_cards_query_as_reader_and_keep_separate_results(template_api, governed_query, monkeypatch):
    http, db = template_api.http, template_api.db
    today = date(2026, 2, 2)
    shift = timedelta(days=7)
    monkeypatch.setattr(service, "business_today", lambda _zone: today)
    monkeypatch.setattr(data, "business_today", lambda _zone: today + shift)
    response = http.post(CREATE, json={**BODY, "rolling": True})
    assert response.status_code == 201, response.text
    board = response.json()
    path = f"/api/dashboards/{board['id']}"
    shares = [share("user", db.reader.id), share("user", db.outsider.id)]
    response = http.put(f"{path}/shares", json={"shares": shares})
    assert response.status_code == 200, response.text
    _, breakdown, _, table = board["cards"]
    expected_window = {
        "start": (date.fromisoformat(BODY["start_date"]) + shift).isoformat(),
        "end": (date.fromisoformat(BODY["end_date"]) + shift).isoformat(),
    }
    template_api.actors["user"] = db.reader
    answer_ids = set()
    for card in (breakdown, table):
        response = http.get(f"{path}/cards/{card['id']}/data")
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["status"] == "ok" and result["rows"] == [["Group A", 7]]
        assert result["a2ui"] == card["a2ui"]
        assert result["window"] == expected_window
        answer = db.session.get(Answer, result["answer_id"])
        assert answer.asked_by == db.reader.id
        assert answer.intent == {
            **card["intent"],
            "start_date": expected_window["start"],
            "end_date": expected_window["end"],
        }
        answer_ids.add(result["answer_id"])
    assert len(answer_ids) == 2
    assert governed_query == [(db.reader.id, VERSION), (db.reader.id, VERSION)]

    template_api.actors["user"] = db.outsider
    response = http.get(path)
    assert response.status_code == 200
    assert all(
        set(card) == {"id", "title", "x", "y", "width", "height", "access"} and card["access"] == "forbidden"
        for card in response.json()["cards"]
    )
    response = http.get(f"{path}/cards/{table['id']}/data")
    assert response.status_code == 200
    assert response.json() == {"card_id": table["id"], "status": "forbidden"}
    assert len(governed_query) == 2
