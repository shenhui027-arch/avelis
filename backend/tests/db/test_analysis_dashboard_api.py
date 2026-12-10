"""看板运行的 HTTP 参数、持久化与删除后的结果快照（ADR 0027）。"""

from dataclasses import replace

import pytest
from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from avelis.analysis import service
from avelis.api import analysis, dashboards
from avelis.api.deps import current_user, get_session
from avelis.dashboards import refresh
from avelis.dashboards import service as boards
from avelis.db import session_scope
from avelis.governance.errors import GovernanceError
from avelis.i18n import translate
from avelis.models import AnalysisRun, User

pytestmark = pytest.mark.db
RUNS = "/api/analysis/runs"


@pytest.fixture
def api(factory, monkeypatch):
    uid = factory.user()
    monkeypatch.setattr(analysis.usage, "enforce_llm_preflight", lambda *args, **kwargs: None)
    monkeypatch.setattr(service, "warm_up", lambda: None)
    monkeypatch.setattr(service, "require_analysis_model", lambda *args, **kwargs: None)
    monkeypatch.setattr(analysis.jobs, "_wake", lambda _: None)
    settings = replace(refresh.get_settings(), dashboard_min_refresh_minutes=10)
    monkeypatch.setattr(refresh, "get_settings", lambda: settings)
    app = FastAPI()
    app.include_router(analysis.router)
    app.include_router(dashboards.router)

    @app.exception_handler(GovernanceError)
    async def governance_error(_, exc):
        return JSONResponse(status_code=exc.status_code, content={"detail": translate(exc.message)})

    def actor(session: Session = Depends(get_session)):
        return session.get(User, uid)

    app.dependency_overrides[current_user] = actor
    with TestClient(app) as client:
        yield client, uid


@pytest.mark.parametrize(
    "options",
    [{"refresh_cron": "bad"}, {"refresh_cron": "*/5 * * * *"}, {"max_cards": 3}, {"max_cards": 31}],
)
def test_invalid_dashboard_request_rejected_before_run_is_saved(api, options):
    client, uid = api
    response = client.post(RUNS, json={"question": "测试问题", "deliverable": "dashboard", "dashboard": options})
    assert response.status_code == 422, response.text
    with session_scope() as session:
        assert session.scalar(select(AnalysisRun.id).where(AnalysisRun.user_id == uid)) is None


@pytest.mark.parametrize(
    "options,expected",
    [
        (None, {"max_cards": 12, "refresh_cron": None}),
        ({"refresh_cron": "*/10 * * * *", "max_cards": 4}, {"refresh_cron": "*/10 * * * *", "max_cards": 4}),
    ],
)
def test_dashboard_request_saved_with_validated_options(api, options, expected):
    client, _ = api
    payload = {"question": "测试问题", "deliverable": "dashboard"}
    if options is not None:
        payload["dashboard"] = options
    response = client.post(RUNS, json=payload)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["deliverable"] == "dashboard"
    assert result["dashboard_id"] is None and result["dashboard"] is None
    with session_scope() as session:
        run = session.get(AnalysisRun, result["id"])
        assert run.deliverable == "dashboard" and run.deliverable_options == expected


def test_dashboard_snapshot_survives_dashboard_deletion(api):
    client, uid = api
    with session_scope() as session:
        run = AnalysisRun(
            user_id=uid, question="测试问题", trigger="manual", deliverable="dashboard", status="succeeded"
        )
        session.add(run)
        session.flush()
        card = {
            "id": "t1",
            "presentation": {"components": ["text"]},
            "title": "说明",
            "text": "说明",
            "x": 0,
            "y": 0,
            "width": 12,
            "height": 2,
        }
        board = boards._create(session, session.get(User, uid), "测试看板", None, [card], origin_run_id=run.id)
        run_id, dashboard_id = run.id, board.id
        snapshot = {"id": board.id, "title": board.title, "card_count": 1, "skipped": [], "refresh_cron": None}
        run.report = {"title": board.title, "dashboard": snapshot}
        run.dashboard_id = board.id

    result = client.get(f"{RUNS}/{run_id}").json()
    assert result["dashboard_id"] == dashboard_id and result["dashboard"] == snapshot
    assert client.delete(f"/api/dashboards/{dashboard_id}").status_code == 204
    response = client.get(f"{RUNS}/{run_id}")
    assert response.status_code == 200, response.text
    assert response.json()["dashboard_id"] is None
    assert response.json()["dashboard"] == {**snapshot, "deleted": True}
