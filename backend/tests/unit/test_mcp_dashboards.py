"""MCP 看板工具的读写语义与 ask_metric 来源。"""

from __future__ import annotations

import pytest

from avelis.dashboards import service
from avelis.governance.errors import Conflict, NotFound
from avelis.mcp.tools import ToolService
from avelis.models import Answer, User
from tests.unit.test_mcp_tools import END, START, toolbox  # noqa: F401


def test_answer_from_ask_metric_can_be_pinned_and_reordered(toolbox):
    tool, session = toolbox.tool, toolbox.session
    first = tool.ask_metric("metric_a", START, END, dimensions=["dim_a"])
    second = tool.ask_metric("metric_a", START, END, dimensions=["dim_a"])
    assert first["status"] == second["status"] == "answered"
    assert session.get(Answer, first["answer_id"]).asked_by == toolbox.user.id
    assert session.get(Answer, second["answer_id"]).origin == "mcp"

    board = tool.create_dashboard("Title", "Description")
    updated = tool.add_dashboard_card(board["id"], first["answer_id"])
    updated = tool.add_dashboard_card(board["id"], second["answer_id"])
    first_card, second_card = (card["id"] for card in updated["cards"])
    assert [(card["x"], card["y"]) for card in updated["cards"]] == [(0, 0), (0, 6)]
    reordered = tool.update_dashboard(board["id"], 3, card_ids=[second_card, first_card])
    assert [card["id"] for card in reordered["cards"]] == [second_card, first_card]
    assert [(card["x"], card["y"], card["width"], card["height"]) for card in reordered["cards"]] == [
        (0, 0, 6, 6),
        (6, 0, 6, 6),
    ]
    assert reordered["title"] == "Title" and reordered["description"] == "Description"
    with pytest.raises(Conflict):
        tool.update_dashboard(board["id"], 3, title="Stale")
    removed = tool.update_dashboard(board["id"], 4, title="New", description="", card_ids=[first_card])
    assert removed["description"] is None and removed["title"] == "New"
    assert [row["id"] for row in tool.list_dashboards("mine")] == [board["id"]]
    assert [card["id"] for card in removed["cards"]] == [first_card]
    assert (removed["cards"][0]["x"], removed["cards"][0]["y"]) == (6, 0)
    assert "rows" not in removed["cards"][0]

    owner_board, _ = service.get_dashboard(session, toolbox.user, board["id"])
    owner_board.refresh_state = {first_card: {"status": "ok", "row_count": 18}}
    session.flush()
    assert tool.get_dashboard(board["id"])["refresh"]["cards"] == {first_card: {"status": "ok"}}
    assert owner_board.refresh_state[first_card]["row_count"] == 18


def test_other_users_answer_cannot_be_used_by_mcp(toolbox):
    response = toolbox.tool.ask_metric("metric_a", START, END)
    guest = User(id="other", username="other", display_name="Other", password_hash="unused")
    toolbox.session.add(guest)
    toolbox.session.flush()
    other_tool = ToolService(toolbox.session, guest, toolbox.settings)
    board = other_tool.create_dashboard("Own board")
    with pytest.raises(NotFound):
        other_tool.add_dashboard_card(board["id"], response["answer_id"])
