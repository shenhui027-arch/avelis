"""真实 PostgreSQL 下保留各看板的全部版本、权限、刷新配置和审计链。"""

import pytest
from alembic import command
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from avelis import audit
from avelis.dashboards import service
from avelis.devtools import alembic_config
from avelis.governance.errors import NotFound
from avelis.history import integrity
from avelis.models import Dashboard, DashboardShare, DashboardVersion, User

pytestmark = pytest.mark.db
PREVIOUS = "0039_analysis_request_key"
CURRENT = "0040_dashboard_surfaces"


def _snapshots(engine):
    with engine.connect() as conn:
        return dict(conn.execute(select(DashboardVersion.id, DashboardVersion.cards)).all())


def _metadata(engine):
    with engine.connect() as conn:
        return [
            conn.execute(text(sql)).all()
            for sql in (
                "SELECT to_jsonb(v) - 'cards' FROM dashboard_version v ORDER BY id",
                "SELECT to_jsonb(d) FROM dashboard d ORDER BY id",
                "SELECT to_jsonb(s) FROM dashboard_share s ORDER BY id",
                "SELECT to_jsonb(e) FROM audit_event e ORDER BY id",
            )
        ]


def test_dashboard_history_migration_round_trip(history_schema, factory):
    engine, cfg = history_schema, alembic_config()
    command.downgrade(cfg, PREVIOUS)
    owner, viewer, outsider = factory.user(), factory.user(), factory.user()
    geom = {"title": "销售额", "width": 6, "height": 4, "x": 0, "y": 0}
    source = {
        "source": {"type": "dataset", "run_id": "old-run", "dataset_seq": 2},
        "metric_codes": ["sales"],
        "pinned_versions": {"sales": "v2"},
        "window": {"mode": "rolling", "span_days": 3},
        "intent": {"metric_code": "sales"},
    }
    pref = {"kind": "bar", "x": "region", "y": ["sales"], "title": None}
    chart = {**geom, **source, "id": "chart", "kind": "chart", "preference": pref}
    kpi = {**geom, **source, "id": "kpi", "kind": "kpi", "y": 4, "preference": None}
    table = {
        **geom,
        "id": "table",
        "kind": "table",
        "y": 8,
        "preference": None,
        "source": {"type": "explore", "run_id": "other-run", "dataset_seq": 1},
        "window": {"mode": "fixed"},
        "query": {
            "standard_sql": "SELECT revenue FROM sales",
            "asset_ids": ["private"],
            "upstream_asset_ids": ["upstream"],
        },
    }
    heading = {"id": "text", "kind": "text", "title": "说明", "text": "## 销售额", "width": 12, "height": 2}
    originals = {"v1": [heading], "v2": [chart, kpi, heading], "other": [table], "empty": []}
    with Session(engine) as session, session.begin():
        session.add_all(
            [
                Dashboard(
                    id="a",
                    owner_id=owner,
                    title="销售",
                    current_version=2,
                    refresh_cron="0 * * * *",
                    refresh_state={"chart": {"row_count": 4}},
                    delivery={"webhook_ids": ["hook"]},
                ),
                Dashboard(id="b", owner_id=outsider, title="独立看板", current_version=2),
            ]
        )
        session.flush()
        for vid, board, version, actor in [
            ("v1", "a", 1, owner),
            ("v2", "a", 2, owner),
            ("empty", "b", 1, outsider),
            ("other", "b", 2, outsider),
        ]:
            session.add(
                DashboardVersion(
                    id=vid,
                    dashboard_id=board,
                    version=version,
                    created_by=actor,
                    restored_from=1 if vid == "v2" else None,
                    title=vid,
                    cards=originals[vid],
                )
            )
        session.add(
            DashboardShare(
                dashboard_id="a", principal_type="user", principal_id=viewer, role="viewer", created_by=owner
            )
        )
        audit.record(session, session.get(User, owner), "dashboard.update", "dashboard", "a", version=2)
    metadata = _metadata(engine)
    assert metadata[-1][0][0]["row_hash"]

    command.upgrade(cfg, CURRENT)
    migrated = _snapshots(engine)
    assert migrated.keys() == originals.keys()
    for vid, old_cards in originals.items():
        for card, old in zip(migrated[vid], old_cards, strict=True):
            fields = {key: value for key, value in old.items() if key not in {"kind", "preference"}}
            display = {"components": [old["kind"]]}
            if old.get("preference") is not None:
                display["preference"] = old["preference"]
            assert card == {**fields, "presentation": display}
    assert _metadata(engine) == metadata
    with pytest.raises(IntegrityError, match="ck_dashboard_version_component_layout"):
        with engine.begin() as conn:
            conn.execute(text("""UPDATE dashboard_version SET cards = '[{"kind":"chart"}]' WHERE id = 'v1'"""))
    command.downgrade(cfg, PREVIOUS)
    assert _snapshots(engine) == originals
    command.upgrade(cfg, CURRENT)
    command.upgrade(cfg, CURRENT)
    assert _snapshots(engine) == migrated
    assert _metadata(engine) == metadata
    command.upgrade(cfg, "head")

    with Session(engine) as session:
        session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        assert integrity.verify(session)["ok"]
        user = session.get(User, viewer)
        board, role = service.get_dashboard(session, user, "a")
        assert role == "viewer"
        view = service.dashboard_view(session, user, board, role)
        assert {card["id"]: card["access"] for card in view["cards"]} == {
            "chart": "forbidden",
            "kpi": "forbidden",
            "text": "ok",
        }
        assert "shares" not in view and "delivery" not in view
        with pytest.raises(NotFound):
            service.get_dashboard(session, user, "b")
        service.restore_version(session, session.get(User, owner), "a", 1, base_version=2)
        restored = session.scalar(select(DashboardVersion).where(DashboardVersion.version == 3))
        assert restored.restored_from == 1
        assert restored.cards == [{**migrated["v1"][0], "x": 0, "y": 0}]
        session.commit()

    command.downgrade(cfg, CURRENT)
    with Session(engine) as session, session.begin():
        session.add(
            DashboardVersion(
                id="v4",
                dashboard_id="a",
                version=4,
                title="地区销售分析",
                created_by=owner,
                cards=[{**migrated["v2"][0], "presentation": {"components": ["chart", "table"], "chart_kind": "pie"}}],
            )
        )
        session.get(Dashboard, "a").current_version = 4
    with pytest.raises(DBAPIError, match="cannot represent"):
        command.downgrade(cfg, PREVIOUS)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == CURRENT
    assert _snapshots(engine)["v4"][0]["presentation"]["components"] == ["chart", "table"]
