"""首个看板版本一次写入两种可固定的数据，保留跳过的原因。"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from avelis.analysis.service import next_run
from avelis.dashboards import refresh
from avelis.dashboards.generate import create_from_run
from avelis.db import session_scope
from avelis.models import (
    AnalysisDataset,
    AnalysisRun,
    Asset,
    AuditEvent,
    DashboardShare,
    DashboardVersion,
    Datasource,
    Metric,
    MetricVersion,
    User,
)

pytestmark = pytest.mark.db


def test_generate_mixed_sources_in_one_private_version(factory, monkeypatch):
    owner_id = factory.user()
    code = factory.metric(owner_id, owner_id)
    now = datetime(2026, 1, 11, 10, 15, tzinfo=UTC)
    monkeypatch.setattr(refresh, "utcnow", lambda: now)
    cron = "0 8 * * *"
    with session_scope() as session:
        owner = session.get(User, owner_id)
        metric = session.scalar(select(Metric).where(Metric.code == code))
        source = Datasource(name=f"source-{owner_id}", kind="postgres", host="unused", port=1)
        run = AnalysisRun(
            user_id=owner_id,
            question="Overview",
            status="running",
            trigger="manual",
            deliverable="dashboard",
            deliverable_options={"refresh_cron": cron, "max_cards": 12},
        )
        session.add_all([source, run])
        session.flush()
        asset = Asset(
            datasource_id=source.id,
            domain_id=metric.domain_id,
            catalog_name="main",
            db_name="public",
            name="items",
            kind="table",
        )
        session.add(asset)
        session.flush()
        version = MetricVersion(
            metric_id=metric.id,
            version_no=1,
            status="published",
            description="Metric",
            base_asset_id=asset.id,
            expression="SUM(b.value)",
            time_column="b.day",
            timezone="UTC",
            created_by=owner_id,
        )
        session.add(version)
        session.flush()
        sql = "SELECT value FROM public.items"
        first = AnalysisDataset(
            run_id=run.id,
            seq=1,
            kind="governed",
            title="Metric",
            columns=["value"],
            meta={"intent": {"metric_code": code}, "versions": {code: version.id}, "chart": {"kind": "line"}},
        )
        second = AnalysisDataset(
            run_id=run.id,
            seq=2,
            kind="explore",
            title="Items",
            columns=["value"],
            meta={
                "standard_sql": sql,
                "datasource_id": source.id,
                "tables": [{"asset_id": asset.id}],
                "chart": {"kind": "bar", "title": "Values"},
            },
        )
        third = AnalysisDataset(run_id=run.id, seq=3, kind="calc", title="Calculated")
        session.add_all([first, second, third])
        session.flush()
        spec = {
            "title": "Overview",
            "description": "Current values",
            "sections": [
                {
                    "title": "Group A",
                    "note": "See both views",
                    "cards": [
                        {
                            "dataset": "D1",
                            "title": "Trend",
                            "presentation": {"components": ["chart"], "chart_kind": "area"},
                            "size": "large",
                        },
                        {"dataset": "D2", "title": "Value", "presentation": {"components": ["kpi"]}, "note": "Detail"},
                        {"dataset": "D3", "title": "Invalid", "presentation": {"components": ["table"]}},
                    ],
                }
            ],
        }
        dashboard, skipped = create_from_run(session, owner, run, spec, {"D1": first, "D2": second, "D3": third})
        assert dashboard.origin_run_id == run.id and dashboard.owner_id == owner_id
        assert dashboard.refresh_cron == cron and dashboard.next_refresh_at == next_run(cron, now)
        assert (dashboard.title, dashboard.description, dashboard.current_version) == ("Overview", "Current values", 1)
        assert session.scalar(select(DashboardShare.id).where(DashboardShare.dashboard_id == dashboard.id)) is None
        [v1] = session.scalars(select(DashboardVersion).where(DashboardVersion.dashboard_id == dashboard.id))
        assert v1.version == 1
        assert len({card["id"] for card in v1.cards}) == 3
        # 小节标题与说明合成一张占一行的标题卡；关键数字排在本节最前，同一行等高、补满 12 栏
        assert [(c["x"], c["y"], c["width"], c["height"]) for c in v1.cards] == [
            (0, 0, 12, 1),
            (0, 1, 3, 8),
            (3, 1, 9, 8),
        ]
        heading, explored, governed = v1.cards
        assert [c["presentation"]["components"] for c in v1.cards] == [["text"], ["kpi"], ["chart"]]
        assert all("kind" not in c and "preference" not in c for c in v1.cards)
        assert heading["text"] == "## Group A\n\nSee both views"
        assert governed["source"] == {"type": "dataset", "run_id": run.id, "dataset_seq": 1}
        assert governed["pinned_versions"] == {code: version.id}
        assert governed["presentation"] == {"components": ["chart"], "chart_kind": "area"}
        assert explored["source"] == {"type": "explore", "run_id": run.id, "dataset_seq": 2}
        assert explored["query"]["standard_sql"] == sql
        assert explored["note"] == "Detail" and explored["presentation"] == {"components": ["kpi"]}
        assert skipped == [{"dataset": "D3", "title": "Invalid", "reason": "只能固定保存了查询意图的受治理数据集"}]
        [event] = session.scalars(select(AuditEvent).where(AuditEvent.object_id == dashboard.id))
        assert event.action == "dashboard.create"
        assert event.detail["origin_run_id"] == run.id and event.detail["card_count"] == 3
