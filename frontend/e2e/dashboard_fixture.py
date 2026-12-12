"""Dashboard history and a deterministic stand-in for the E2E sales warehouse."""

import sqlite3
from contextlib import closing
from datetime import date

from sqlalchemy import select


def seed_dashboards(session, owner):
    from avelis.dashboards import generate, service
    from avelis.models import AnalysisDataset, AnalysisRun, Answer, DashboardVersion

    # Exercise the production AI-dashboard writer with a recorded tool result.
    run = session.get(AnalysisRun, "e2e-a2ui-report")
    dataset = session.scalar(select(AnalysisDataset).where(AnalysisDataset.run_id == run.id))
    spec = {
        "title": "生成的销售看板",
        "sections": [
            {
                "title": "销售分布",
                "cards": [
                    {
                        "dataset": "D1",
                        "presentation": {"components": ["chart"], "chart_kind": "pie"},
                        "title": "地区构成",
                    }
                ],
            }
        ],
    }
    _, skipped = generate.create_from_run(session, owner, run, spec, {"D1": dataset})
    assert not skipped, skipped

    # This SQLite harness starts after upgrade. The PostgreSQL migration tests
    # exercise the conversion of the historic kind / preference JSON itself.
    answer = session.get(Answer, dataset.answer_id)
    board = service.create_dashboard(session, owner, title="历史销售看板", description=None)
    version = session.scalar(select(DashboardVersion).where(DashboardVersion.dashboard_id == board.id))
    version.cards = [
        {
            "id": "e2e-old-sales-table",
            "presentation": {"components": ["table"]},
            "title": "旧版地区明细",
            "x": 0,
            "y": 0,
            "width": 12,
            "height": 7,
            "source": {"type": "answer", "answer_id": answer.id},
            "intent": answer.intent,
            "metric_codes": ["a2ui_sales"],
            "pinned_versions": {"a2ui_sales": "e2e-a2ui-sales-v1"},
            "window": {"mode": "fixed"},
        },
        {
            "id": "e2e-old-sales-note",
            "presentation": {"components": ["text"]},
            "title": "历史说明",
            "text": "上期统计备注",
            "x": 0,
            "y": 7,
            "width": 12,
            "height": 2,
        },
    ]
    _seed_warehouse_metadata(session)


def _seed_warehouse_metadata(session):
    from avelis.models import (
        Asset,
        AssetColumn,
        AssetRlsPolicy,
        AssetVersion,
        CollectionRun,
        ColumnVersion,
        MetricVersion,
    )

    asset = session.get(Asset, "e2e-asset-1")
    collection = CollectionRun(datasource_id=asset.datasource_id, status="succeeded", trigger="manual")
    session.add(collection)
    session.flush()
    snapshot = AssetVersion(
        asset_id=asset.id,
        version_no=1,
        observed_run_id=collection.id,
        last_seen_run_id=collection.id,
        catalog_name=asset.catalog_name,
        db_name=asset.db_name,
        name=asset.name,
        kind=asset.kind,
        content_hash="e2e",
    )
    session.add(snapshot)
    session.flush()
    asset.current_version_id = snapshot.id
    for ordinal, (name, datatype) in enumerate([("region", "text"), ("amount", "integer"), ("day", "date")], 1):
        column = AssetColumn(asset_id=asset.id, name=name)
        session.add(column)
        session.flush()
        session.add(
            ColumnVersion(
                asset_version_id=snapshot.id, column_id=column.id, ordinal=ordinal, name=name, data_type=datatype
            )
        )
    metric = session.get(MetricVersion, "e2e-a2ui-sales-v1")
    metric.expression, metric.time_column = "SUM(b.amount)", "b.day"
    metric.dimensions, metric.unit, metric.value_kind = [{"name": "region", "column": "b.region"}], "元", "level"
    session.add(
        AssetRlsPolicy(
            asset_id=asset.id,
            name="南区和东区销售",
            scope_type="user",
            scope_value="analyst_user",
            predicate_sql="region <> '华北'",
        )
    )


def _date_label(value: str, pattern: str) -> str:
    """The Postgres compiler labels periods with TO_CHAR, absent from SQLite."""
    return date.fromisoformat(value).strftime({"YYYY-MM-DD": "%Y-%m-%d", "YYYY-MM": "%Y-%m", "YYYY": "%Y"}[pattern])


def install_sales_replay():
    from avelis.ask import service as ask
    from avelis.connectors.base import QueryResult

    original = ask.query_connector

    class Warehouse:
        def freshness(self, tables):
            return {}

        def describe_objects(self, objects):
            return {}

        def execute_select(self, sql, **options):
            # Run the app's compiled SQL, including any reader-specific WHERE clause.
            # The current warehouse has a newer southern sale than the saved report.
            with closing(sqlite3.connect(":memory:")) as conn:
                conn.create_function("TO_CHAR", 2, _date_label)
                conn.execute("ATTACH ':memory:' AS public")
                conn.execute("CREATE TABLE public.sales (region text, amount integer, day text)")
                conn.executemany(
                    "INSERT INTO public.sales VALUES (?, ?, ?)",
                    [
                        ("华南", 160, "2026-12-02"),
                        ("华东", 120, "2026-12-01"),
                        ("华北", 95, "2026-12-03"),
                    ],
                )
                # SQLite uses schema.table; Postgres compiler emits catalog.schema.table.
                result = conn.execute(sql.replace("demo.public.sales", "public.sales"))
                return QueryResult([column[0] for column in result.description], [list(row) for row in result], False)

    ask.query_connector = lambda session, source: Warehouse() if source.id == "e2e-ds-pg" else original(session, source)
