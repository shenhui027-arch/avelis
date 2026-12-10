"""Pin the actual successful tool call and replay its layout with the board reader's rows."""

import pytest

from avelis.analysis import service as analysis
from avelis.dashboards import data, service
from avelis.governance.errors import Forbidden, Invalid
from avelis.models import AnalysisDataset, AnalysisRun, AnalysisStep, Asset
from tests.unit.test_dashboard_data import governed_query  # noqa: F401
from tests.unit.test_dashboards import METRIC, VERSION, board_db, saved_answer, share  # noqa: F401
from tests.unit.test_report_delivery import db  # noqa: F401


def test_show_ui_pins_the_selected_dataset_and_replays_for_each_reader(board_db, governed_query):
    s, owner, reader = board_db.session, board_db.owner, board_db.reader
    answer = saved_answer(s, owner)
    run = AnalysisRun(user_id=owner.id, question="Groups", trigger="manual", status="succeeded")
    s.add(run)
    s.flush()
    datasets = [
        AnalysisDataset(
            run_id=run.id,
            seq=seq,
            kind="governed",
            title="Groups",
            answer_id=answer.id,
            columns=["group", "value"],
            rows=[["Source row", 9000]],
            meta={"intent": answer.intent, "metric_version_ids": [VERSION]},
        )
        for seq in (1, 2)
    ]
    s.add_all(datasets)
    s.flush()
    args = {"dataset": "D1", "components": ["chart", "table"], "chart_kind": "bar"}
    for seq, status in [(1, "denied"), (2, "ok")]:
        s.add(
            AnalysisStep(
                run_id=run.id, seq=seq, kind="tool", tool="show_ui", args=args, status=status, dataset_id=datasets[0].id
            )
        )
    s.flush()
    step = analysis.run_view(s, run, user=owner)["steps"][1]
    assert step["output"]["pinnable_source"] == "dataset"

    board = service.create_dashboard(s, owner, title="Board", description=None)
    source = {"type": "dataset", "run_id": run.id, "dataset_seq": 1}
    for step_seq, dataset_seq in [(1, 1), (2, 2), (3, 1)]:
        with pytest.raises(Invalid):
            service.pin_card(s, owner, board.id, source={**source, "dataset_seq": dataset_seq}, show_ui_step=step_seq)
    service.pin_card(s, owner, board.id, source=source, show_ui_step=2)
    service.replace_shares(s, owner, board.id, [share("user", reader.id, "viewer")])
    [card] = service._current(s, board).cards
    assert card["presentation"] == {"components": ["chart", "table"], "chart_kind": "bar"}
    assert card["pinned_versions"] == {METRIC: VERSION}
    assert "kind" not in card and "preference" not in card and "rows" not in card
    [public] = service.dashboard_view(s, reader, board, "viewer")["cards"]
    queried = data.card_data(s, reader, board.id, card["id"], force=True)
    assert queried["rows"] == [["Group A", 7]]
    assert queried["a2ui"] == public["a2ui"]
    surface = queried["a2ui"][0]["createSurface"]
    assert surface["surfaceId"] == f"dashboard-{card['id']}"
    assert surface["components"][1:] == [
        {"id": "chart", "component": "DatasetChart", "kind": "bar"},
        {"id": "table", "component": "DatasetTable"},
    ]
    s.get(Asset, "asset").domain_id = "private"
    s.flush()
    assert service.dashboard_view(s, reader, board, "viewer")["cards"][0]["access"] == "forbidden"
    assert data.card_data(s, reader, board.id, card["id"]) == {"card_id": card["id"], "status": "forbidden"}
    with pytest.raises(Forbidden):
        service.pin_card(s, owner, board.id, source={"type": "answer", "answer_id": answer.id})
    with pytest.raises(Forbidden):
        service.pin_card(s, owner, board.id, source=source, show_ui_step=2)


@pytest.mark.parametrize(
    ("kind", "meta"),
    [
        ("calc", {"intent": {"metric_code": METRIC}}),
        ("governed", {"intent": {}}),
        ("explore", {"preview": True, "standard_sql": "SELECT 1", "datasource_id": "s", "tables": [{"asset_id": "a"}]}),
        ("explore", {"datasource_id": "s", "tables": [{"asset_id": "a"}]}),
        ("context", {}),
    ],
)
def test_unreplayable_results_do_not_offer_pinning(kind, meta):
    assert service.pinnable_dataset_source(AnalysisDataset(kind=kind, meta=meta)) is None
