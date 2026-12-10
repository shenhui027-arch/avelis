"""Exercise an older saved AI dashboard definition on real PostgreSQL."""

import pytest
from alembic import command
from sqlalchemy.orm import Session

from avelis.dashboards import service
from avelis.devtools import alembic_config
from avelis.models import AnalysisRun, DashboardVersion, User

pytestmark = pytest.mark.db


def test_checkpoint_migration_converts_ai_cards_and_preserves_other_state(history_schema, factory):
    cfg = alembic_config()
    command.downgrade(cfg, "0041_dashboard_widgets")
    user_id = factory.user()
    chart = {"dataset": "D1", "title": "Trend", "kind": "chart", "chart_kind": "line", "size": "large"}
    table = {"dataset": "D2", "title": "Details", "kind": "table", "chart_kind": None}
    state = {
        "dashboard_spec": {"title": "Sales", "sections": [{"title": "Trend", "cards": [chart, table]}]},
        "plan": {"kind": "lookup"},
    }
    checkpoint = {"snapshot": {"state": state, "seq": 2}, "request_locale": "en"}
    with Session(history_schema) as session:
        run = AnalysisRun(
            user_id=user_id, question="Sales", trigger="manual", status="succeeded", checkpoint=checkpoint
        )
        session.add(run)
        session.flush()
        run_id = run.id
        session.commit()

    command.upgrade(cfg, "head")
    with Session(history_schema) as session:
        saved = session.get(AnalysisRun, run_id).checkpoint
    cards = saved["snapshot"]["state"]["dashboard_spec"]["sections"][0]["cards"]
    assert cards == [
        {
            "dataset": "D1",
            "title": "Trend",
            "presentation": {"components": ["chart"], "chart_kind": "line"},
            "size": "large",
        },
        {"dataset": "D2", "title": "Details", "presentation": {"components": ["table"], "chart_kind": None}},
    ]
    assert saved["snapshot"]["state"]["plan"] == state["plan"]
    assert saved["snapshot"]["seq"] == 2 and saved["request_locale"] == "en"

    command.downgrade(cfg, "0041_dashboard_widgets")
    with Session(history_schema) as session:
        assert session.get(AnalysisRun, run_id).checkpoint == checkpoint


def test_old_layout_is_written_to_every_version(history_schema, factory):
    cfg = alembic_config()
    command.downgrade(cfg, "0041_dashboard_widgets")
    owner_id = factory.user()
    with Session(history_schema) as session:
        board = service.create_dashboard(session, session.get(User, owner_id), title="Board", description=None)
        version = service._current(session, board)
        note = {"presentation": {"components": ["text"]}, "title": "Note", "height": 3}
        original = [
            {**note, "id": "first", "width": 7},
            {**note, "id": "tall", "width": 5, "height": 8, "x": 3},
            {**note, "id": "next", "width": 4},
            {**note, "id": "placed", "width": 4, "x": 8, "y": 20},
        ]
        version.cards = original
        version_id = version.id
        session.commit()

    command.upgrade(cfg, "head")
    with Session(history_schema) as session:
        assert session.get(DashboardVersion, version_id).cards == [
            {**original[0], "x": 0, "y": 0},
            {**original[1], "x": 7, "y": 0},
            {**original[2], "x": 0, "y": 8},
            original[3],
        ]
