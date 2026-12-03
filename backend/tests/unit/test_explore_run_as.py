"""探索卡片重放使用固定时的列顺序、资产绑定与原始标准 SQL。"""

import json
from unittest.mock import Mock

import pymysql
import pytest

from avelis import engines
from avelis.analysis import exploration
from avelis.connectors.base import QueryError
from tests.unit.test_analysis_explore_tool import GOOD, FakeConnector, audits, explore_box


@pytest.mark.parametrize("columns", [["total", "region"], ["region", "previous_name"]])
def test_replay_rejects_changed_output_before_contacting_connector(monkeypatch, columns):
    box, connector = explore_box(monkeypatch)

    with pytest.raises(exploration.ExploreRejected) as rejected:
        exploration.run_as(
            box.session,
            box.user,
            GOOD,
            purpose="卡片甲",
            origin="dashboard",
            max_rows=20,
            timeout_seconds=10,
            expected_columns=columns,
        )

    assert (rejected.value.stage, rejected.value.code) == ("contract", "columns_changed")
    assert connector.calls == []
    (log,) = audits(box)
    assert log["origin"] == "dashboard"
    assert (log["stage"], log["code"]) == ("contract", "columns_changed")
    assert log["outcome"] == "rejected" and log["sent_to_database"] is False


@pytest.mark.parametrize(
    "binding",
    [
        {"datasource_id": "previous_source", "asset_ids": ["a1"], "upstream_asset_ids": []},
        {"datasource_id": "ds1", "asset_ids": ["previous_asset"], "upstream_asset_ids": []},
        {"datasource_id": "ds1", "asset_ids": ["a1"], "upstream_asset_ids": ["previous_upstream"]},
    ],
)
def test_replay_rejects_changed_binding_even_when_columns_match(monkeypatch, binding):
    box, connector = explore_box(monkeypatch)

    with pytest.raises(exploration.ExploreRejected) as rejected:
        exploration.run_as(
            box.session,
            box.user,
            GOOD,
            purpose="卡片甲",
            origin="dashboard",
            max_rows=20,
            timeout_seconds=10,
            expected_columns=["region", "total"],
            expected_binding=binding,
        )

    assert rejected.value.code == "binding_changed"
    assert connector.calls == []
    (log,) = audits(box)
    assert log["code"] == "binding_changed" and log["sent_to_database"] is False


def test_analysis_dataset_keeps_original_sql_separately_from_executed_sql(monkeypatch):
    box, connector = explore_box(monkeypatch)
    original = GOOD.replace(" FROM ", "\nFROM ")
    out = json.loads(box.dispatch("query_sql", {"sql": original, "purpose": "核对分组"}))

    dataset = box.datasets()[out["dataset"]]
    (executed,) = [call[1] for call in connector.calls if call[0] == "execute"]
    assert dataset.meta["standard_sql"] == original
    assert dataset.meta["sql"] == out["sql"] == executed
    assert executed != original


@pytest.mark.parametrize("failure", ["credential", "describe", "execute"])
def test_dashboard_connector_failure_is_redacted_and_records_whether_query_was_sent(monkeypatch, failure):
    marker = "private-connector-detail"
    driver_error = pymysql.err.OperationalError(2013, marker)
    connector = FakeConnector(error=driver_error if failure == "execute" else None)
    box, _ = explore_box(monkeypatch, connector=connector)
    if failure == "credential":
        monkeypatch.setattr(engines, "query_connector", Mock(side_effect=engines.CredentialMissing(marker)))
    elif failure == "describe":
        connector.on_describe = Mock(side_effect=driver_error)

    with pytest.raises(QueryError) as failed:
        exploration.run_as(
            box.session,
            box.user,
            GOOD,
            purpose="卡片甲",
            origin="dashboard",
            max_rows=20,
            timeout_seconds=10,
        )

    assert failed.value.code == "query_failed"
    assert failed.value.message and marker not in failed.value.message
    (log,) = audits(box)
    assert log["origin"] == "dashboard" and log["code"] == "query_failed"
    sent = failure == "execute"
    assert any(call[0] == "execute" for call in connector.calls) is sent
    assert log["sent_to_database"] is sent
    if sent:
        assert log["outcome"] == "failed"
    else:
        assert log["outcome"] == "rejected" and log["stage"] == "binding"
