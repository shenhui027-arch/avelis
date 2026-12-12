"""在独立 PostgreSQL 测试库执行问数同比的真实 SQL，覆盖闰日前后的窗口和结果行。"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.engine import make_url

from avelis.ask import service
from avelis.ask.intent import Intent
from avelis.config import get_settings
from avelis.connectors.postgres import PostgresConnector
from avelis.db import get_engine, session_scope
from avelis.governance.metrics import dependency_fingerprint, validate_spec
from avelis.lineage.fingerprint import GraphState, compute_fingerprints
from avelis.models import (
    Asset,
    AssetColumn,
    AssetVersion,
    CollectionRun,
    ColumnFingerprint,
    ColumnVersion,
    Datasource,
    Metric,
    MetricVersion,
    User,
)

pytestmark = pytest.mark.db


@pytest.fixture
def compare_pg(factory, monkeypatch):
    owner = factory.user(roles=("admin",))
    metric_code = factory.metric(owner)
    schema = f"day_yoy_{uuid.uuid4().hex[:10]}"
    settings = replace(get_settings(), ask_live_check=True, query_max_rows=100)
    database = make_url(settings.database_url)
    options = {"database": database.database, "schemas": [schema]}
    connector = PostgresConnector(database.host, database.port, database.username, database.password, options)
    monkeypatch.setattr(service, "query_connector", lambda *args: connector)
    monkeypatch.setattr(service, "_cache_get", lambda *args: None)
    monkeypatch.setattr(service, "_cache_put", lambda *args: None)

    with session_scope() as session:
        metric = session.scalar(select(Metric).where(Metric.code == metric_code))
        source = Datasource(name=schema, kind="postgres", host=database.host, port=database.port, options=options)
        session.add(source)
        session.flush()
        run = CollectionRun(datasource_id=source.id, trigger="manual", status="succeeded")
        asset = Asset(
            datasource_id=source.id,
            kind="table",
            catalog_name=database.database,
            db_name=schema,
            name="fact",
            domain_id=metric.domain_id,
        )
        session.add_all([run, asset])
        session.flush()
        observed = AssetVersion(
            asset_id=asset.id,
            version_no=1,
            observed_run_id=run.id,
            last_seen_run_id=run.id,
            kind=asset.kind,
            catalog_name=asset.catalog_name,
            db_name=asset.db_name,
            name=asset.name,
            content_hash="a" * 64,
        )
        session.add(observed)
        session.flush()
        asset.current_version_id = observed.id
        for ordinal, (name, data_type) in enumerate([("day", "date"), ("amount", "numeric")], 1):
            column = AssetColumn(asset_id=asset.id, name=name)
            session.add(column)
            session.flush()
            session.add(
                ColumnVersion(
                    asset_version_id=observed.id,
                    column_id=column.id,
                    ordinal=ordinal,
                    name=name,
                    data_type=data_type,
                    nullable=False,
                )
            )
        version = MetricVersion(
            metric_id=metric.id,
            version_no=1,
            status="published",
            description="日期对比测试",
            kind="base",
            base_asset_id=asset.id,
            expression="SUM(b.amount)",
            time_column="b.day",
            timezone="UTC",
            created_by=owner,
        )
        session.add(version)
        session.flush()
        fingerprints = compute_fingerprints(GraphState(session, asset_ids={asset.id}))
        session.add_all(
            ColumnFingerprint(
                asset_id=asset_id,
                column_name=column,
                fingerprint=fingerprint.fingerprint,
                status=fingerprint.status,
                detail=fingerprint.detail,
                run_id=run.id,
            )
            for (asset_id, column), fingerprint in fingerprints.items()
        )
        session.flush()
        version.dependency = validate_spec(session, version)["dependency"]
        version.dependency_fingerprint = dependency_fingerprint(version, version.dependency)
        version.asset_versions = {
            asset.id: {
                "qualified": f"{asset.catalog_name}.{asset.db_name}.{asset.name}",
                "version_id": observed.id,
                "version_no": observed.version_no,
            }
        }
        metric_id, version_id = metric.id, version.id

    def query(facts, start, end=None, *, time_grain="day", compare="previous_year", **comparison):
        with get_engine().begin() as connection:
            connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
            connection.exec_driver_sql(f'CREATE TABLE "{schema}".fact (day date NOT NULL, amount numeric NOT NULL)')
            connection.execute(
                text(f'INSERT INTO "{schema}".fact (day, amount) VALUES (:day, :amount)'),
                [{"day": date.fromisoformat(day), "amount": amount} for day, amount in facts],
            )
        with session_scope() as session:
            user = session.get(User, owner)
            metric = session.get(Metric, metric_id)
            version = session.get(MetricVersion, version_id)
            catalog = service.Catalog([], {metric_code: (metric, version)})
            intent = Intent(
                metric_code=metric_code,
                start_date=start,
                end_date=end or start,
                time_grain=time_grain,
                compare=compare,
                **comparison,
            )
            answer = service.start_answer(session, user, "日期对比", "offline", None)
            service.fulfil(session, user, intent, answer, catalog, settings=settings)
            assert answer.status == "answered", (answer.error_code, answer.message, answer.sql)
            assert answer.executed_at is not None and not answer.cache_hit
            rows = [
                (period, *(Decimal(value) if value is not None else None for value in values))
                for period, *values in answer.result["rows"]
            ]
            comparison_window = next(sub["range"] for sub in answer.plan["subqueries"] if sub["period"] == compare)
            return rows, comparison_window

    return query


def test_day_yoy_uses_same_day_in_previous_leap_year(compare_pg):
    facts = [("2025-02-28", 10), ("2024-02-28", 100), ("2024-02-29", 900)]

    rows, window = compare_pg(facts, "2025-02-28")

    assert window == ["2024-02-28", "2024-02-28"]
    assert rows == [("2025-02-28", 10, 100, -90, Decimal("-0.9"))]


@pytest.mark.parametrize(
    ("current_day", "comparison_day", "neighbor_day"),
    [
        ("2025-02-28", "2024-02-28", "2024-02-29"),
        ("2024-02-29", "2023-02-28", "2023-03-01"),
    ],
)
def test_day_yoy_keeps_comparison_only_row_in_current_window(compare_pg, current_day, comparison_day, neighbor_day):
    rows, window = compare_pg([(comparison_day, 100), (neighbor_day, 900)], current_day)

    assert window == [comparison_day, comparison_day]
    assert rows == [(current_day, None, 100, None, None)]


def test_day_yoy_falls_back_from_february_29_to_28(compare_pg):
    facts = [("2024-02-29", 20), ("2023-02-28", 40), ("2023-03-01", 900)]

    rows, window = compare_pg(facts, "2024-02-29")

    assert window == ["2023-02-28", "2023-02-28"]
    assert rows == [("2024-02-29", 20, 40, -20, Decimal("-0.5"))]


def test_day_yoy_february_28_and_29_share_the_same_previous_day(compare_pg):
    facts = [("2024-02-28", 10), ("2024-02-29", 30), ("2023-02-28", 20)]

    rows, window = compare_pg(facts, "2024-02-28", "2024-02-29")

    assert window == ["2023-02-28", "2023-02-28"]
    assert rows == [
        ("2024-02-28", 10, 20, -10, Decimal("-0.5")),
        ("2024-02-29", 30, 20, 10, Decimal("0.5")),
    ]


def test_day_yoy_across_months_omits_unmatched_previous_leap_day(compare_pg):
    facts = [
        ("2025-02-27", 40),
        ("2025-03-01", 60),
        ("2024-02-27", 20),
        ("2024-02-29", 900),
        ("2024-03-01", 30),
        ("2024-03-02", 40),
    ]

    rows, window = compare_pg(facts, "2025-02-27", "2025-03-02")

    assert window == ["2024-02-27", "2024-03-02"]
    assert rows == [
        ("2025-02-27", 40, 20, 20, 1),
        ("2025-03-01", 60, 30, 30, 1),
        ("2025-03-02", None, 40, None, None),
    ]


def test_month_yoy_uses_full_previous_february(compare_pg):
    facts = [("2025-02-01", 20), ("2024-02-01", 30), ("2024-02-28", 40), ("2024-02-29", 30), ("2024-03-01", 900)]

    rows, window = compare_pg(facts, "2025-02-01", "2025-02-28", time_grain="month")

    assert window == ["2024-02-01", "2024-02-29"]
    assert rows == [("2025-02", 20, 100, -80, Decimal("-0.8"))]


def test_day_custom_comparison_retains_explicit_month_end_alignment(compare_pg):
    facts = [
        ("2025-02-27", 20),
        ("2025-02-28", 40),
        ("2025-03-01", 30),
        ("2024-02-27", 10),
        ("2024-02-28", 100),
        ("2024-02-29", 20),
        ("2024-03-01", 10),
        ("2024-03-02", 60),
    ]

    rows, window = compare_pg(
        facts,
        "2025-02-27",
        "2025-03-02",
        compare="custom",
        compare_start="2024-02-27",
        compare_end="2024-03-02",
    )

    assert window == ["2024-02-27", "2024-03-02"]
    assert rows == [
        ("2025-02-27", 20, 10, 10, 1),
        ("2025-02-28", 40, 20, 20, 1),
        ("2025-03-01", 30, 10, 20, 2),
        ("2025-03-02", None, 60, None, None),
    ]
