"""v1.3 T4-B：确认卡上每个提议项的依据。

提议项的 refs 只有对象编号。生成提议时标出每个引用是怎么找到的（found_by），返回运行视图时再按当前查看者的
权限解析为名称、数据源与版本；无权查看的对象不泄露名称。
"""

from __future__ import annotations

import json

from avelis.analysis import evidence
from avelis.governance import access
from avelis.models import Asset, Datasource, Metric, MetricVersion, User
from tests.unit.test_experiences import MemorySession

REFS = [
    {"object_type": "asset", "object_id": "a1"},
    {"object_type": "asset", "object_id": "a9"},
    {"object_type": "asset", "object_id": "a5"},
    {"object_type": "asset", "object_id": "a7"},
    {"object_type": "metric", "object_id": "m1", "version": 2},
]


def test_found_by_distinguishes_where_each_reference_came_from():
    out = evidence.annotate_found_by(
        REFS,
        closure_ids={"a1"},
        reference_tables={"a9": ["共享键 item_sk", "上游"]},
        vqr_asset_ids={"a5": "v1"},
        experience_asset_ids={},
    )
    by_id = {r["object_id"]: r for r in out}
    assert by_id["a1"]["found_by"] == "source_closure"
    assert by_id["a9"]["found_by"] == "reference_table" and by_id["a9"]["via"] == ["共享键 item_sk", "上游"]
    assert by_id["a5"]["found_by"] == "vqr" and by_id["a5"]["vqr_id"] == "v1"
    assert by_id["a7"]["found_by"] == "model_inferred"
    assert by_id["m1"]["found_by"] == "published_metric"
    assert REFS[0] == {"object_type": "asset", "object_id": "a1"}  # 不改入参


def test_found_by_prefers_source_closure_over_other_paths():
    out = evidence.annotate_found_by(
        [{"object_type": "asset", "object_id": "a1"}],
        closure_ids={"a1"},
        reference_tables={"a1": ["上游"]},
        vqr_asset_ids={"a1": "v1"},
        experience_asset_ids={"a1": ("e1", 3)},
    )
    assert out[0]["found_by"] == "source_closure"
    exp = evidence.annotate_found_by(
        [{"object_type": "asset", "object_id": "a2"}],
        closure_ids=set(),
        reference_tables={},
        vqr_asset_ids={},
        experience_asset_ids={"a2": ("e1", 3)},
    )
    assert exp[0]["found_by"] == "experience" and exp[0]["experience_id"] == "e1" and exp[0]["experience_version"] == 3


def _session():
    user = User(id="u1", username="analyst", is_active=True)
    ds = Datasource(id="ds1", name="试点数仓", kind="starrocks", host="h", port=9030, options={})
    visible = Asset(
        id="a1",
        datasource_id="ds1",
        domain_id="domain-a",
        catalog_name="def",
        db_name="tpcds_dw",
        name="dwd_sales",
        status="active",
    )
    hidden = Asset(
        id="a9",
        datasource_id="ds1",
        domain_id="domain-b",
        catalog_name="def",
        db_name="tpcds",
        name="secret_tbl",
        status="active",
    )
    metric = Metric(
        id="m1", code="return_rate", name="退货率", domain_id="domain-a", owner_id="u1", aliases=[], ai_context={}
    )
    version = MetricVersion(id="mv2", metric_id="m1", version_no=2, status="published", description="退货率")
    return MemorySession([user, ds, visible, hidden, metric, version]), user


def test_describe_refs_resolves_visible_objects_and_hides_the_rest(monkeypatch):
    session, user = _session()
    monkeypatch.setattr(access, "can_read_asset", lambda s, u, asset, allowed=None: asset.id == "a1")
    monkeypatch.setattr(access, "domain_ids", lambda s, u: {"domain-a"})
    annotated = evidence.annotate_found_by(
        [REFS[0], REFS[1], REFS[4]],
        closure_ids={"a1"},
        reference_tables={"a9": ["共享键 item_sk"]},
        vqr_asset_ids={},
        experience_asset_ids={},
    )
    out = evidence.describe_refs(session, user, annotated)
    a1, a9, m1 = out
    assert a1["visible"] is True and a1["label"] == "tpcds_dw.dwd_sales" and a1["datasource"] == "试点数仓"
    assert a1["found_by"] == "source_closure"
    assert a9 == {
        "object_type": "asset",
        "object_id": "a9",
        "visible": False,
        "label": None,
        "datasource": None,
        "found_by": "reference_table",
        "via": [],
    }  # 无权：不给名称、数据源和命中理由
    assert m1["visible"] is True and m1["label"] == "退货率（return_rate）" and m1["version"] == 2


def test_describe_refs_tolerates_missing_objects(monkeypatch):
    session, user = _session()
    monkeypatch.setattr(access, "can_read_asset", lambda *a, **k: True)
    monkeypatch.setattr(access, "domain_ids", lambda s, u: {"domain-a"})
    out = evidence.describe_refs(
        session, user, [{"object_type": "asset", "object_id": "gone", "found_by": "model_inferred"}]
    )
    assert out == [
        {
            "object_type": "asset",
            "object_id": "gone",
            "visible": False,
            "label": None,
            "datasource": None,
            "found_by": "model_inferred",
            "via": [],
        }
    ]


def test_assets_from_vqr_resolves_tables_in_recalled_sql():
    """召回的标准查询没有资产引用：解析其 SQL 里的表，再用回调对应到资产（#194 评审）。CTE 名不算表。"""
    recalled = [
        {
            "id": "v1",
            "dialect": "starrocks",
            "sql_text": (
                "WITH r AS (SELECT * FROM tpcds_dw.dwd_returns) SELECT * FROM tpcds_dw.dwd_sales s JOIN r ON 1=1"
            ),
        },
        {"id": "v2", "dialect": "postgres", "sql_text": "SELECT * FROM unknown.tbl"},
        {"id": "v3", "dialect": "postgres", "sql_text": "not sql at all ((("},
    ]
    index = {"tpcds_dw.dwd_sales": "a1", "tpcds_dw.dwd_returns": "a2"}
    out = evidence.assets_from_vqr(recalled, lambda name: index.get(name))
    assert out == {"a1": "v1", "a2": "v1"}


def test_structured_via_reasons_pass_through_unchanged(monkeypatch):
    """参考表的命中理由在实际运行中是结构化对象（类型、列配对、是否线索），原样传给前端格式化。"""
    session, user = _session()
    monkeypatch.setattr(access, "can_read_asset", lambda *a, **k: True)
    monkeypatch.setattr(access, "domain_ids", lambda s, u: {"domain-a"})
    via = [{"type": "shared_key", "columns": [{"from": "item_sk", "to": "item_sk"}], "clue": True}]
    annotated = evidence.annotate_found_by(
        [REFS[0]], closure_ids=set(), reference_tables={"a1": via}, vqr_asset_ids={}, experience_asset_ids={}
    )
    (out,) = evidence.describe_refs(session, user, annotated)
    assert out["found_by"] == "reference_table" and out["via"] == via


def test_ref_origins_are_removed_from_every_returned_copy_but_rows_are_kept():
    """命中理由只经 pending.items 的 evidence 按权限给出；提议、步骤输出与报告里的原值都不返回（#194 评审）。"""
    from avelis.analysis import service

    origin = {"found_by": "reference_table", "via": [{"type": "lineage", "columns": [], "clue": False}]}
    item = {"id": "P1", "refs": [{"object_type": "asset", "object_id": "a9"}], "ref_origins": [origin]}
    data = {
        "proposal": {"items": [item]},
        "confirmed_items": [item],
        "steps": [{"output": {"proposal": {"items": [item]}, "rows": [{"ref_origins": "列值"}]}}],
    }
    out = service._without_ref_origins(data)
    assert "ref_origins" not in json.dumps({k: v for k, v in out.items() if k != "steps"}, ensure_ascii=False)
    assert "ref_origins" not in out["steps"][0]["output"]["proposal"]["items"][0]
    assert out["steps"][0]["output"]["rows"] == [{"ref_origins": "列值"}]  # 查询结果行原样保留
    assert data["proposal"]["items"][0]["ref_origins"] == [origin]  # 不改入参（检查点原值仍在）


def test_assets_from_vqr_does_not_fall_back_from_an_explicit_catalog():
    """SQL 写明 Catalog 时只按全名对应；该 Catalog 里没有就跳过，不去匹配别的 Catalog 里同名的表（#194 评审）。"""
    index = {"catalog_b.dw.sales": "a-b", "dw.sales": "a-b", "dw.items": "a-i"}
    recalled = [{"id": "v1", "dialect": "trino", "sql_text": "SELECT * FROM catalog_a.dw.sales JOIN dw.items ON 1=1"}]
    assert evidence.assets_from_vqr(recalled, index.get) == {"a-i": "v1"}


def test_metric_version_evidence_links_to_its_metric(monkeypatch):
    """已发布口径的引用是口径版本：依据带上所属口径编号，前端据此链接到口径页（#194 评审）。"""
    session, user = _session()
    monkeypatch.setattr(access, "domain_ids", lambda s, u: {"domain-a"})
    ref = {"object_type": "metric_version", "object_id": "mv2", "version": 2, "found_by": "published_metric"}
    (out,) = evidence.describe_refs(session, user, [ref])
    assert out["visible"] is True and out["metric_id"] == "m1" and out["version"] == 2
    assert out["label"] == "退货率（return_rate）"
