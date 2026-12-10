"""共享看板的定义、角色与版本契约（ADR 0025）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import select

from avelis.analysis import service as analysis
from avelis.api import analysis as analysis_api
from avelis.api import ask as ask_api
from avelis.api import dashboards as dashboard_api
from avelis.api import events as events_api
from avelis.api.deps import current_user, get_session
from avelis.ask import service as ask
from avelis.ask.intent import Intent
from avelis.config import build_settings
from avelis.dashboards import data, refresh, service
from avelis.governance.errors import Conflict, Forbidden, GovernanceError, Invalid, NotFound
from avelis.models import (
    AnalysisDataset,
    AnalysisRun,
    Answer,
    Asset,
    DashboardShare,
    Datasource,
    Domain,
    DomainMember,
    Metric,
    MetricVersion,
    User,
    UserRole,
)
from tests.unit.test_report_delivery import db  # noqa: F401

METRIC = "metric-a"
VERSION = "metric-a-v1"


def metric_version(number: int = 1) -> MetricVersion:
    return MetricVersion(
        id=f"{METRIC}-v{number}",
        metric_id=METRIC,
        version_no=number,
        status="published",
        base_asset_id="asset",
        description="Metric",
        expression="SUM(b.amount)",
        time_column="b.day",
        timezone="UTC",
        created_by="owner",
    )


def saved_answer(session, owner, *, question="Own answer", version=VERSION, origin="ask") -> Answer:
    intent = Intent(
        metric_code=METRIC,
        start_date="2026-01-01",
        end_date="2026-01-03",
        filters=[{"dimension": "group", "values": ["restricted-filter"]}],
    )
    answer = Answer(
        question=question,
        asked_by=owner.id,
        status="answered",
        model_adapter="test",
        intent=intent.model_dump(mode="json"),
        plan={"metric_version_id": version},
        metric_version_ids=[version],
        result={"columns": ["value"], "rows": [[9000]]},
        origin=origin,
    )
    session.add(answer)
    session.flush()
    return answer


def share(kind: str, principal: str, role: str = "viewer") -> dict:
    return {"principal_type": kind, "principal_id": principal, "role": role}


def pin(session, owner, dashboard, answer, **fields):
    return service.pin_card(session, owner, dashboard.id, source={"type": "answer", "answer_id": answer.id}, **fields)


@pytest.fixture
def board_db(db, monkeypatch):
    session = db.session
    settings = build_settings({"AVELIS_SECRET": "dashboard-test-only", "AVELIS_ANSWER_CACHE_SECONDS": "300"})
    for module in (analysis, ask, data, refresh, service):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    for name in ("editor", "reader", "outsider", "disabled"):
        session.add(User(id=name, username=name, display_name=name.title(), password_hash="unused"))
        session.add(UserRole(user_id=name, role="analyst"))
    session.add_all(
        [
            Domain(id="team", code="team", name="Team", owner_id=db.owner.id),
            Domain(id="private", code="private", name="Private", owner_id=db.admin.id),
            DomainMember(domain_id="team", user_id=db.owner.id, role="owner"),
            DomainMember(domain_id="team", user_id="reader", role="viewer"),
            Datasource(id="ds", name="Offline", kind="postgres", host="offline", port=1),
            Asset(
                id="asset", datasource_id="ds", kind="table", catalog_name="c", db_name="d", name="t", domain_id="team"
            ),
            Metric(id=METRIC, code=METRIC, name="Metric", domain_id="team", owner_id="owner", created_by="owner"),
            metric_version(),
        ]
    )
    session.flush()
    db.editor, db.reader, db.outsider = (session.get(User, name) for name in ("editor", "reader", "outsider"))
    session.get(User, "disabled").is_active = False
    db.settings = settings
    session.commit()
    return db


@pytest.fixture
def board_api(board_db):
    app = FastAPI()
    for module in (dashboard_api, ask_api, analysis_api, events_api):
        app.include_router(module.router)

    @app.exception_handler(GovernanceError)
    async def governance_error(_, exc):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

    def request_session():
        try:
            yield board_db.session
            board_db.session.commit()
        except Exception:
            board_db.session.rollback()
            raise

    actors = {"user": board_db.owner}
    app.dependency_overrides[get_session] = request_session
    app.dependency_overrides[current_user] = lambda: actors["user"]
    with TestClient(app) as client:
        yield SimpleNamespace(http=client, actors=actors, db=board_db)


def test_create_scopes_and_best_role(board_api):
    http, db = board_api.http, board_api.db
    response = http.post("/api/dashboards", json={"title": "Owned", "description": "Description"})
    assert response.status_code == 201, response.text
    board = response.json()
    assert board["role"] == "owner" and board["current_version"] == 1 and board["cards"] == []
    personal = service.create_dashboard(db.session, db.reader, title="Personal", description=None)
    db.session.commit()
    path = f"/api/dashboards/{board['id']}"
    result = http.put(f"{path}/shares", json={"shares": [share("user", "reader"), share("domain", "team", "editor")]})
    assert result.status_code == 200
    board_api.actors["user"] = db.reader
    for scope, ids in (("mine", {personal.id}), ("shared", {board["id"]}), ("all", {personal.id, board["id"]})):
        rows = http.get("/api/dashboards", params={"scope": scope}).json()
        assert {row["id"] for row in rows} == ids
    assert http.get(path).json()["role"] == "editor"
    assert http.get(path).json().get("shares") is None
    board_api.actors["user"] = db.admin
    assert http.get(path).json()["role"] == "admin"  # 管理员可看全部业务域，只有实际成员才获得该域分享。
    assert len(http.get("/api/dashboards", params={"scope": "all"}).json()) == 2
    assert http.get("/api/dashboards", params={"scope": "shared"}).json() == []
    board_api.actors["user"] = db.outsider
    assert http.get(path).status_code == 404


def test_editor_merges_visible_fields_and_keeps_hidden_cards_opaque(board_api):
    db, http = board_api.db, board_api.http
    board = service.create_dashboard(db.session, db.owner, title="Original", description=None)
    answer = saved_answer(db.session, db.owner)
    pin(db.session, db.owner, board, answer, kind="table", width=4, height=3)
    [card] = service._current(db.session, board).cards
    service.replace_shares(db.session, db.owner, board.id, [share("user", "editor", "editor")])
    db.session.commit()

    path = f"/api/dashboards/{board.id}"
    board_api.actors["user"] = db.editor
    view = http.get(path).json()
    placeholder = {
        "id": card["id"],
        "kind": "table",
        "title": "Own answer",
        "x": 0,
        "y": 0,
        "width": 4,
        "height": 3,
        "access": "forbidden",
    }
    assert view["cards"] == [placeholder]
    layout = {"x": 5, "y": 8, "width": 7, "height": 9}
    payload = {
        "base_version": 2,
        "title": "Edited",
        "cards": [
            {"id": "note", "kind": "text", "text": "Note"},
            {"id": card["id"], "title": "Ignored", "kind": "kpi", "note": "Ignored", **layout},
        ],
    }
    edited = http.put(path, json=payload)
    assert edited.status_code == 200, edited.text
    assert edited.json()["title"] == "Edited" and edited.json()["current_version"] == 3
    hidden, note = edited.json()["cards"]
    assert hidden == {**placeholder, **layout}
    assert note["id"] == "note" and note["text"] == "Note"
    assert (note["x"], note["y"], note["width"], note["height"]) == (0, 17, 12, 2)
    assert service._current(db.session, board).cards[0] == {**card, **layout}
    assert http.put(f"{path}/shares", json={"shares": []}).status_code == 403
    assert http.delete(path).status_code == 403
    assert http.put(f"{path}/refresh-settings", json={}).status_code == 403
    assert http.put(path, json=payload).status_code == 409
    dropped = http.put(path, json={**payload, "base_version": 3, "cards": [{"id": "note"}]})
    assert dropped.status_code == 200 and [item["id"] for item in dropped.json()["cards"]] == ["note"]


def test_update_limits_and_immutable_query_definition(board_db):
    db = board_db
    board = service.create_dashboard(db.session, db.owner, title="Title", description=None)
    pin(db.session, db.owner, board, saved_answer(db.session, db.owner))
    [card] = service._current(db.session, board).cards
    patch = {"id": card["id"], "title": "New", "kind": "kpi", "intent": {"metric_code": "injected"}}
    service.update_dashboard(
        db.session, db.owner, board.id, base_version=2, title="Title", description=None, cards=[patch]
    )
    [merged] = service._current(db.session, board).cards
    assert merged == {**card, "title": "New", "presentation": {**card["presentation"], "components": ["kpi"]}}
    with pytest.raises(Invalid, match="卡片类型不能这样修改"):
        service.update_dashboard(
            db.session, db.owner, board.id, base_version=3, title="Title", cards=[{"id": card["id"], "kind": "text"}]
        )
    for invalid_cards in (
        [{"id": "new-data", "kind": "table"}],
        [{"id": str(i), "kind": "text"} for i in range(31)],
        [{"id": "duplicate", "kind": "text"}] * 2,
    ):
        with pytest.raises(Invalid):
            service.update_dashboard(
                db.session, db.owner, board.id, base_version=3, title="Title", description=None, cards=invalid_cards
            )
    assert board.current_version == 3


def test_edit_splits_requested_widgets_and_allows_each_to_move_or_be_removed(board_api):
    db, http = board_api.db, board_api.http
    board = service.create_dashboard(db.session, db.owner, title="Board", description=None)
    pin(db.session, db.owner, board, saved_answer(db.session, db.owner))
    [source] = service._current(db.session, board).cards
    layout = {"components": ["chart", "table"], "chart_kind": "pie"}
    update = {
        "base_version": 2,
        "title": "Board",
        "cards": [
            {"id": source["id"], "presentation": layout},
            {"id": "text", "presentation": {"components": ["text"]}, "text": "Manual note"},
        ],
    }
    result = http.put(f"/api/dashboards/{board.id}", json=update)
    assert result.status_code == 200, result.text
    data, note, table = result.json()["cards"]
    assert data["a2ui"][0]["createSurface"]["surfaceId"] == f"dashboard-{source['id']}"
    leaves = data["a2ui"][0]["createSurface"]["components"][1:]
    assert [(leaf["component"], leaf.get("kind")) for leaf in leaves] == [("DatasetChart", "pie")]
    assert table["a2ui"][0]["createSurface"]["components"][1]["component"] == "DatasetTable"
    assert note["a2ui"][0]["createSurface"]["components"][1]["component"] == "DatasetText"
    stored_data, stored_text, stored_table = service._current(db.session, board).cards
    assert stored_table["id"] != source["id"] == stored_data["id"]
    assert stored_data["source"] == stored_table["source"] == source["source"]
    assert stored_data["presentation"] == {"components": ["chart"], "chart_kind": "pie"}
    assert stored_table["presentation"] == {"components": ["table"]}
    assert (data["x"], data["y"], data["width"], data["height"]) == (0, 0, 6, 6)
    assert table["y"] >= note["y"] + note["height"]
    assert stored_text["text"] == "Manual note" and stored_text["presentation"] == {"components": ["text"]}
    assert all(
        key not in card for card in (stored_data, stored_text, stored_table) for key in ("kind", "preference", "a2ui")
    )
    edit = {
        "base_version": 3,
        "title": "Board",
        "cards": [{"id": table["id"], "x": 1, "y": 22, "width": 7, "height": 5}, {"id": note["id"]}],
    }
    result = http.put(f"/api/dashboards/{board.id}", json=edit)
    assert result.status_code == 200, result.text
    kept_note, moved_table = result.json()["cards"]
    assert kept_note == note
    assert (moved_table["id"], moved_table["x"], moved_table["y"], moved_table["width"], moved_table["height"]) == (
        table["id"],
        1,
        22,
        7,
        5,
    )


def test_migrated_dashboard_above_limit_can_shrink_but_cannot_grow(board_api):
    db, http = board_api.db, board_api.http
    board = service.create_dashboard(db.session, db.owner, title="Board", description=None)
    version = service._current(db.session, board)
    version.cards = [
        {
            "id": f"note-{i}",
            "title": "Note",
            "presentation": {"components": ["text"]},
            "x": 0,
            "y": i,
            "width": 4,
            "height": 1,
        }
        for i in range(service.MAX_CARDS + 2)
    ]
    db.session.commit()
    retained = [{"id": card["id"]} for card in version.cards[:-1]]
    edit = {"base_version": 1, "title": "Updated", "cards": retained}
    url = f"/api/dashboards/{board.id}"
    response = http.put(url, json=edit)
    assert response.status_code == 200 and len(response.json()["cards"]) == service.MAX_CARDS + 1
    assert http.put(url, json={**edit, "base_version": 2}).status_code == 200
    result = http.put(
        url,
        json={**edit, "base_version": 3, "cards": [*retained, {"id": "new", "presentation": {"components": ["text"]}}]},
    )
    assert result.status_code == 422
    assert db.session.get(type(board), board.id).current_version == 3


def test_edit_counts_every_requested_widget_before_appending_a_version(board_db):
    db = board_db
    board = service.create_dashboard(db.session, db.owner, title="Board", description=None)
    pin(db.session, db.owner, board, saved_answer(db.session, db.owner))
    [card] = service._current(db.session, board).cards
    cards = [
        {"id": card["id"], "presentation": {"components": ["chart", "table"]}},
        *[{"id": str(i), "kind": "text"} for i in range(service.MAX_CARDS - 1)],
    ]
    with pytest.raises(Invalid):
        service.update_dashboard(db.session, db.owner, board.id, base_version=2, cards=cards)
    assert board.current_version == 2
    assert service._current(db.session, board).cards == [card]


def test_pin_uses_kind_defaults_and_appends_below_tallest_card(board_api):
    db, http = board_api.db, board_api.http
    board = service.create_dashboard(db.session, db.owner, title="Board", description=None)
    answer = saved_answer(db.session, db.owner)
    db.session.commit()
    path = f"/api/dashboards/{board.id}"
    source = {"type": "answer", "answer_id": answer.id}

    for kind, expected in (("chart", (0, 0, 6, 6)), ("table", (0, 6, 6, 6))):
        result = http.post(f"{path}/cards", json={"source": source, "kind": kind})
        assert result.status_code == 200, result.text
        card = result.json()["cards"][-1]
        assert (card["x"], card["y"], card["width"], card["height"]) == expected

    first, second = result.json()["cards"]
    edited = http.put(
        path,
        json={
            "base_version": 3,
            "title": "Board",
            "cards": [{"id": second["id"]}, {"id": first["id"], "x": 1, "y": 4, "height": 10}],
        },
    )
    assert edited.status_code == 200, edited.text
    for fields, expected in (({"kind": "kpi"}, (0, 14, 4, 4)), ({"width": 5, "height": 8}, (0, 18, 5, 8))):
        result = http.post(f"{path}/cards", json={"source": source, **fields})
        assert result.status_code == 200, result.text
        card = result.json()["cards"][-1]
        assert (card["x"], card["y"], card["width"], card["height"]) == expected


def test_save_sorts_cards_by_row_then_column(board_db):
    db = board_db
    board = service.create_dashboard(db.session, db.owner, title="Board", description=None)
    service.update_dashboard(
        db.session,
        db.owner,
        board.id,
        base_version=1,
        title="Board",
        cards=[
            {"id": "right", "kind": "text", "x": 7, "y": 4, "width": 5},
            {"id": "top", "kind": "text", "x": 8, "y": 0, "width": 4},
            {"id": "left", "kind": "text", "x": 0, "y": 4, "width": 8},
        ],
    )
    assert [card["id"] for card in service._current(db.session, board).cards] == ["top", "left", "right"]


def test_canvas_rejects_width_overflow_and_unplaceable_pins(board_db):
    db = board_db
    board = service.create_dashboard(db.session, db.owner, title="Board", description=None)
    answer = saved_answer(db.session, db.owner)
    with pytest.raises(Invalid, match="卡片超出画布宽度"):
        pin(db.session, db.owner, board, answer, width=13)
    pin(db.session, db.owner, board, answer)
    [card] = service._current(db.session, board).cards
    with pytest.raises(Invalid, match="卡片超出画布宽度"):
        service.update_dashboard(
            db.session, db.owner, board.id, base_version=2, title="Board", cards=[{"id": card["id"], "x": 7}]
        )
    service.update_dashboard(
        db.session, db.owner, board.id, base_version=2, title="Board", cards=[{"id": card["id"], "y": 999}]
    )
    with pytest.raises(Invalid, match="卡片超出画布高度"):
        pin(db.session, db.owner, board, answer)
    assert board.current_version == 3


def test_view_fills_missing_positions_without_saving(board_db):
    db = board_db
    board = service.create_dashboard(db.session, db.owner, title="Board", description=None)
    version = service._current(db.session, board)
    original = [
        {"id": "first", "presentation": {"components": ["text"]}, "title": "First", "width": 7, "height": 3},
        {"id": "tall", "presentation": {"components": ["text"]}, "title": "Tall", "width": 5, "height": 8, "x": 3},
        {"id": "next", "presentation": {"components": ["text"]}, "title": "Next", "width": 4, "height": 2},
        {
            "id": "placed",
            "presentation": {"components": ["text"]},
            "title": "Placed",
            "width": 4,
            "height": 2,
            "x": 8,
            "y": 20,
        },
    ]
    version.cards = original
    db.session.flush()
    cards = service.dashboard_view(db.session, db.owner, board, "owner")["cards"]
    assert [(card["id"], card["x"], card["y"]) for card in cards] == [
        ("first", 0, 0),
        ("tall", 7, 0),
        ("next", 0, 8),
        ("placed", 8, 20),
    ]
    db.session.flush()
    db.session.refresh(version)
    assert version.cards == original and board.current_version == 1


def test_pin_only_owned_governed_sources(board_db):
    db = board_db
    board = service.create_dashboard(db.session, db.owner, title="Title", description=None)
    answer = saved_answer(db.session, db.owner)
    pin(db.session, db.owner, board, answer)
    with pytest.raises(NotFound):
        pin(db.session, db.owner, board, saved_answer(db.session, db.reader))
    with pytest.raises(Invalid):
        pin(db.session, db.owner, board, saved_answer(db.session, db.owner, origin="dashboard"))

    for user in (db.owner, db.reader):
        run = AnalysisRun(user_id=user.id, question="Question", trigger="manual", status="succeeded")
        db.session.add(run)
        db.session.flush()
        for seq, kind in enumerate(("governed", "calc", "ungoverned"), 1):
            db.session.add(
                AnalysisDataset(
                    run_id=run.id,
                    seq=seq,
                    kind=kind,
                    title="Dataset",
                    meta={"intent": answer.intent, "versions": {METRIC: VERSION}},
                )
            )
        db.session.flush()
        if user == db.reader:
            with pytest.raises(NotFound):
                service.pin_card(
                    db.session, db.owner, board.id, source={"type": "dataset", "run_id": run.id, "dataset_seq": 1}
                )
            continue
        for seq in (2, 3):
            with pytest.raises(Invalid):
                service.pin_card(
                    db.session, db.owner, board.id, source={"type": "dataset", "run_id": run.id, "dataset_seq": seq}
                )
        service.pin_card(db.session, db.owner, board.id, source={"type": "dataset", "run_id": run.id, "dataset_seq": 1})
    cards = service._current(db.session, board).cards
    assert [card["source"]["type"] for card in cards] == ["answer", "dataset"]
    assert all(card["pinned_versions"] == {METRIC: VERSION} for card in cards)
    assert "rows" not in cards[0] and "rows" not in cards[1]


def test_restore_creates_version_copy_filters_and_delete_is_final(board_db):
    db = board_db
    board = service.create_dashboard(db.session, db.owner, title="Original", description="Old")
    pin(db.session, db.owner, board, saved_answer(db.session, db.owner))
    [card] = service._current(db.session, board).cards
    service.update_dashboard(
        db.session,
        db.owner,
        board.id,
        base_version=2,
        title="Original",
        description="Old",
        cards=[
            {"id": card["id"], "x": 2, "y": 3, "width": 8, "height": 7},
            {"id": "note", "kind": "text", "x": 4, "y": 13, "width": 5, "height": 4},
        ],
    )
    original = service._current(db.session, board)
    service.update_dashboard(
        db.session,
        db.owner,
        board.id,
        base_version=3,
        title="Edited",
        description=None,
        cards=[{"id": "note", "y": 0}],
    )
    with pytest.raises(Conflict, match="看板已被他人修改，请刷新后再保存"):
        service.restore_version(db.session, db.owner, board.id, 3, base_version=3)
    service.restore_version(db.session, db.owner, board.id, 3, base_version=4)
    new = service._current(db.session, board)
    assert new.cards == original.cards and new.id != original.id
    assert (board.title, board.description, new.restored_from) == ("Original", "Old", 3)
    service.replace_shares(db.session, db.owner, board.id, [share("user", "outsider")])
    history = service.list_versions(db.session, db.outsider, board.id)
    assert [row["version"] for row in history] == [5, 4, 3, 2, 1]
    copied, skipped = service.copy_dashboard(db.session, db.outsider, board.id)
    assert copied.owner_id == db.outsider.id and copied.title == "Original（副本）"
    assert skipped == 1 and service._current(db.session, copied).cards == [original.cards[1]] and copied.delivery == {}
    with pytest.raises(Forbidden):
        service.delete_dashboard(db.session, db.admin, board.id)
    service.delete_dashboard(db.session, db.owner, board.id)
    assert db.session.scalars(select(DashboardShare).where(DashboardShare.dashboard_id == board.id)).all() == []
    for user in (db.owner, db.outsider, db.admin):
        with pytest.raises(NotFound):
            service.get_dashboard(db.session, user, board.id)


def test_share_candidates_scope_and_validation(board_api):
    db, http = board_api.db, board_api.http
    path = "/api/dashboards/share-candidates"
    candidates = http.get(path).json()
    assert {row["principal_id"] for row in candidates if row["principal_type"] == "domain"} == {"team"}
    assert {"disabled", "owner"}.isdisjoint(row["principal_id"] for row in candidates)
    matches = http.get(path, params={"keyword": "DITO"}).json()
    assert [row["principal_id"] for row in matches if row["principal_type"] == "user"] == ["editor"]
    board = service.create_dashboard(db.session, db.owner, title="Owned", description=None)
    db.session.commit()
    for target in (share("domain", "private"), share("user", "disabled"), share("user", "owner")):
        assert http.put(f"/api/dashboards/{board.id}/shares", json={"shares": [target]}).status_code == 422
    board_api.actors["user"] = db.admin
    candidates = http.get(path).json()
    assert {row["principal_id"] for row in candidates if row["principal_type"] == "domain"} == {"team", "private"}
