"""Exercise the saved 0040 widget groups and their actual references on PostgreSQL."""

from itertools import combinations

import pytest
from alembic import command
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from avelis import audit
from avelis.dashboards import service
from avelis.devtools import alembic_config
from avelis.history import integrity
from avelis.models import AuditEvent, Dashboard, DashboardShare, DashboardVersion, User

pytestmark = pytest.mark.db
PREVIOUS = "0040_dashboard_surfaces"
CURRENT = "0041_dashboard_widgets"


def test_split_saved_widgets_preserves_versions_bindings_and_refresh(history_schema, factory):
    engine, cfg = history_schema, alembic_config()
    command.downgrade(cfg, PREVIOUS)
    owner, viewer = factory.user(), factory.user()
    text_card = {
        "id": "note",
        "title": "备注",
        "text": "## 总览",
        "presentation": {"components": ["text"]},
        "x": 0,
        "y": 9,
        "width": 12,
        "height": 3,
    }
    source = {
        "source": {"type": "dataset", "run_id": "source-run", "dataset_seq": 2},
        "metric_codes": ["sales"],
        "pinned_versions": {"sales": "v1"},
        "window": {"mode": "fixed"},
        "intent": {"metric_code": "sales"},
    }
    group = {
        **source,
        "id": "group",
        "title": "区域销售",
        "note": "销售数量",
        "x": 0,
        "y": 0,
        "width": 12,
        "height": 6,
        "presentation": {
            "components": ["chart", "ranking", "table"],
            "chart_kind": "pie",
            "preference": {"kind": "pie", "x": "region", "y": ["sales"]},
        },
    }
    state = {"status": "ok", "row_count": 17, "refreshed_at": "2026-12-10T14:00:00Z"}
    with Session(engine) as session, session.begin():
        session.add(
            Dashboard(
                id="board",
                owner_id=owner,
                title="销售",
                current_version=3,
                refresh_state={"group": state, "note": {"unrelated": True}},
            )
        )
        session.flush()
        session.add(
            DashboardShare(
                dashboard_id="board", created_by=owner, role="viewer", principal_type="user", principal_id=viewer
            )
        )
        for number, cards in enumerate(([text_card], [text_card, group], [{**group, "y": 999}, text_card]), start=1):
            session.add(
                DashboardVersion(
                    id=f"v{number}",
                    dashboard_id="board",
                    version=number,
                    title=f"历史 {number}",
                    created_by=owner,
                    cards=cards,
                )
            )
        audit.record(
            session, session.get(User, owner), "dashboard.pin", "dashboard", "board", card_id="group", version=2
        )
    with engine.begin() as conn:
        # PostgreSQL JSONB can contain more decimal digits than a Python float.
        conn.execute(
            text("""UPDATE dashboard_version SET cards=jsonb_set(cards, '{0,intent,example}',
                          '0.12345678901234567890123456789') WHERE id='v3'""")
        )
        event_hash = conn.scalar(select(AuditEvent.row_hash))
    command.upgrade(cfg, CURRENT)
    with Session(engine) as session:
        session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        assert session.get(DashboardVersion, "v1").cards == [text_card]
        versions = []
        for version_id in ("v2", "v3"):
            cards = session.get(DashboardVersion, version_id).cards
            assert next(card for card in cards if card["id"] == "note") == text_card
            for a, b in combinations(cards, 2):
                assert (
                    a["x"] + a["width"] <= b["x"]
                    or b["x"] + b["width"] <= a["x"]
                    or a["y"] + a["height"] <= b["y"]
                    or b["y"] + b["height"] <= a["y"]
                )
            siblings = {c["presentation"]["components"][0]: c for c in cards if c["id"] != "note"}
            assert set(siblings) == {"chart", "ranking", "table"}
            assert siblings["chart"]["id"] == "group"
            assert siblings["chart"]["presentation"] == {**group["presentation"], "components": ["chart"]}
            for kind, widget in siblings.items():
                if kind != "chart":
                    assert widget["presentation"] == {"components": [kind]}
                assert 0 <= widget["x"] and widget["x"] + widget["width"] <= 12 and 0 <= widget["y"] <= 999
                for key in ("source", "pinned_versions", "metric_codes", "window", "note"):
                    assert widget[key] == group[key]
            versions.append({kind: c["id"] for kind, c in siblings.items()})
        assert versions[0] == versions[1] and len(set(versions[0].values())) == 3
        assert (
            session.scalar(
                text("""SELECT count(*) FROM dashboard_version v, jsonb_array_elements(cards) c
            WHERE v.id='v3' AND c->'intent'->>'example'='0.12345678901234567890123456789'""")
            )
            == 3
        )
        board, role = service.get_dashboard(session, session.get(User, viewer), "board")
        assert role == "viewer"
        assert board.refresh_state == {"note": {"unrelated": True}, **dict.fromkeys(versions[1].values(), state)}
        protected = service.dashboard_view(session, session.get(User, viewer), board, role)["cards"]
        assert all(c["access"] == "forbidden" and "source" not in c for c in protected if c["id"] != "note")
        assert session.scalar(select(AuditEvent.row_hash)) == event_hash and integrity.verify(session)["ok"]
        service.restore_version(session, session.get(User, owner), "board", 2, base_version=3)
        session.commit()
        restored = session.scalar(select(DashboardVersion).where(DashboardVersion.version == 4))
        assert restored.restored_from == 2 and restored.cards == session.get(DashboardVersion, "v2").cards
        restored_cards = restored.cards
    with pytest.raises(IntegrityError, match="ck_dashboard_version_single_widget"):
        with Session(engine) as session, session.begin():
            session.add(
                DashboardVersion(dashboard_id="board", version=5, title="旧进程写入", cards=[group], created_by=owner)
            )
    command.downgrade(cfg, PREVIOUS)
    command.upgrade(cfg, CURRENT)
    with Session(engine) as session:
        assert session.scalar(select(DashboardVersion.cards).where(DashboardVersion.version == 4)) == restored_cards
