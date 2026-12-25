"""SurfaceV2 → 多平台 IM 交互卡片编译器单元测试（Phase 4）。"""

from __future__ import annotations

import json

import pytest

from avelis.delivery import (
    SUPPORTED_PLATFORMS,
    build_safe_callback_url,
    compile_surface_card,
)


def _sample_surface_and_datasets():
    messages = [
        {
            "version": "1.0",
            "createSurface": {
                "surfaceId": "surface-demo-1",
                "catalogId": "avelis:ui:v2",
                "components": [
                    {
                        "id": "root",
                        "component": "Grid",
                        "columns": 1,
                        "children": ["sum", "warn", "kpi", "bars", "tbl"],
                    },
                    {"id": "sum", "component": "Summary", "text": "核心指标较上周期保持稳健增长，区域分布集中。"},
                    {
                        "id": "warn",
                        "component": "Callout",
                        "tone": "warn",
                        "title": "波动提示",
                        "text": "分组 C 出现短期回落。",
                    },
                    {
                        "id": "kpi",
                        "component": "KpiStrip",
                        "dataset": "D1",
                        "title": "关键指标",
                        # 恶意/幻觉内联数字：编译器必须完全忽略
                        "value": 999999999,
                        "kpis": [{"label": "伪造指标", "value": "888888"}],
                    },
                    {
                        "id": "bars",
                        "component": "BarList",
                        "dataset": "D2",
                        "title": "分组排行",
                        "dimension": "segment",
                        "measure": "metric_total",
                        "limit": 3,
                        "items": [{"label": "伪造分组", "value": 777777}],
                    },
                    {
                        "id": "tbl",
                        "component": "DataTable",
                        "dataset": "D2",
                        "title": "明细快照",
                        "rows": [["伪造行", 666666]],
                    },
                ],
            },
        },
        {
            "version": "1.0",
            "updateDataModel": {
                "surfaceId": "surface-demo-1",
                "value": {
                    "provenance": {
                        "kpi": {
                            "dataset_ref": "D1",
                            "metric_version_ids": ["mv-core-v3"],
                            "kind": "governed",
                            "truncated": False,
                            "row_count": 1,
                        },
                        "bars": {
                            "dataset_ref": "D2",
                            "metric_version_ids": ["mv-seg-v2"],
                            "kind": "governed",
                            "truncated": True,
                            "row_count": 500,
                        },
                    }
                },
            },
        },
    ]
    datasets = {
        "D1": {
            "ref": "D1",
            "title": "核心概览",
            "kind": "governed",
            "columns": ["active_entities", "completion_rate"],
            "column_labels": {"active_entities": "活跃实体数", "completion_rate": "完成率"},
            "column_roles": {"active_entities": {"role": "measure"}, "completion_rate": {"role": "measure"}},
            "rows": [[48210, 0.942]],
            "metric_version_ids": ["mv-core-v3"],
        },
        "D2": {
            "ref": "D2",
            "title": "分组分布",
            "kind": "governed",
            "truncated": True,
            "columns": ["segment", "metric_total"],
            "column_labels": {"segment": "分组", "metric_total": "指标合计"},
            "column_roles": {"segment": {"role": "dimension"}, "metric_total": {"role": "measure"}},
            "rows": [
                ["分组 A", 12400],
                ["分组 B", 9850],
                ["分组 C", 4320],
                ["分组 D", 1200],
            ],
            "metric_version_ids": ["mv-seg-v2"],
        },
    }
    return messages, datasets


@pytest.mark.parametrize("platform", SUPPORTED_PLATFORMS)
def test_compile_all_five_platforms_structure_and_zero_hallucination(platform):
    messages, datasets = _sample_surface_and_datasets()
    compiled = compile_surface_card(
        platform,
        messages,
        datasets,
        title="周度治理简报",
        public_url="https://avelis.example.com",
        callback_path="/chat/run-42?tab=evidence",
    )

    assert compiled.platform == platform
    assert compiled.title == "周度治理简报"
    assert compiled.callback_url == "https://avelis.example.com/chat/run-42?tab=evidence"
    assert compiled.truncated is True
    assert compiled.dataset_refs == ["D1", "D2"]
    assert "mv-core-v3" in compiled.metric_version_ids
    assert "mv-seg-v2" in compiled.metric_version_ids

    serialized = json.dumps(compiled.payload, ensure_ascii=False)
    # 真实数据集数字必须存在（受治理取值一致）
    assert "48,210" in serialized
    assert "12,400" in serialized
    # 节点上恶意/幻觉内联数字严禁出现
    for fabricated in ("999999999", "999,999,999", "888888", "777777", "666666", "伪造指标", "伪造分组", "伪造行"):
        assert fabricated not in serialized
    # 治理水印与站内回跳 URL 必须存在
    assert "mv-core-v3" in compiled.watermark
    assert "已截断" in compiled.watermark
    assert "https://avelis.example.com/chat/run-42?tab=evidence" in serialized

    if platform == "feishu":
        assert compiled.payload["schema"] == "2.0"
        assert compiled.payload["header"]["template"] == "orange"
        tags = [el["tag"] for el in compiled.payload["body"]["elements"]]
        assert {"markdown", "column_set", "table", "hr", "button"}.issubset(set(tags))
    elif platform == "dingtalk":
        assert compiled.payload["msgtype"] == "actionCard"
        assert compiled.payload["actionCard"]["btns"][0]["actionURL"] == compiled.callback_url
    elif platform == "wecom":
        assert compiled.payload["msgtype"] == "template_card"
        tc = compiled.payload["template_card"]
        assert tc["card_type"] == "text_notice"
        assert tc["emphasis_content"]["title"] == "48,210"
        assert tc["card_action"]["url"] == compiled.callback_url
    elif platform == "slack":
        block_types = [b["type"] for b in compiled.payload["blocks"]]
        assert {"header", "section", "divider", "context", "actions"}.issubset(set(block_types))
    elif platform == "teams":
        assert compiled.payload["type"] == "AdaptiveCard"
        assert compiled.payload["version"] == "1.5"
        assert compiled.payload["actions"][0]["type"] == "Action.OpenUrl"


@pytest.mark.parametrize("platform", SUPPORTED_PLATFORMS)
def test_restricted_and_empty_datasets_degrade_safely(platform):
    messages = [
        {
            "version": "1.0",
            "createSurface": {
                "surfaceId": "surface-sec",
                "catalogId": "avelis:ui:v2",
                "components": [
                    {"id": "root", "component": "Grid", "children": ["k1", "t1"]},
                    {"id": "k1", "component": "KpiStrip", "dataset": "D1", "title": "受限指标"},
                    {"id": "t1", "component": "DataTable", "dataset": "D2", "title": "空明细"},
                ],
            },
        }
    ]
    datasets = {
        "D1": {
            "ref": "D1",
            "restricted": True,
            "columns": ["secret_metric"],
            "rows": [[12345678]],
        },
        "D2": {
            "ref": "D2",
            "kind": "explore",
            "columns": ["item", "val"],
            "rows": [],
        },
    }
    compiled = compile_surface_card(platform, messages, datasets)
    serialized = json.dumps(compiled.payload, ensure_ascii=False)
    # 受限数据集数值绝不泄露
    assert "12345678" not in serialized
    assert "12,345,678" not in serialized
    assert "探索查询" in compiled.watermark


@pytest.mark.parametrize(
    "public_url,callback_path",
    [
        ("https://avelis.example.com", "javascript:alert(1)"),
        ("https://avelis.example.com", "data:text/html,<script>alert(1)</script>"),
        ("https://avelis.example.com", "https://evil.example.org/phish"),
        ("https://avelis.example.com", "//evil.example.org/phish"),
        ("https://avelis.example.com", "/chat/../../etc/passwd"),
        ("https://avelis.example.com", "/admin/secret-debug"),
        ("https://avelis.example.com", "/chat/run-1\r\nX-Inject: 1"),
        ("https://user:pass@avelis.example.com", "/chat/run-1"),
        ("ftp://avelis.example.com", "/chat/run-1"),
    ],
)
def test_build_safe_callback_url_rejects_injection(public_url, callback_path):
    with pytest.raises(ValueError):
        build_safe_callback_url(public_url, callback_path)


def test_build_safe_callback_url_accepts_valid_in_app_routes():
    assert (
        build_safe_callback_url("https://avelis.example.com/app/", "/dashboards/board-1?card=c2")
        == "https://avelis.example.com/app/dashboards/board-1?card=c2"
    )
    assert (
        build_safe_callback_url("https://avelis.example.com", "/lineage?asset=a1")
        == "https://avelis.example.com/lineage?asset=a1"
    )
    assert build_safe_callback_url(None, "/chat/run-1") is None


def test_compile_surface_card_supports_locales_and_rejects_unknown_platform():
    messages, datasets = _sample_surface_and_datasets()
    en_card = compile_surface_card("slack", messages, datasets, locale="en")
    tw_card = compile_surface_card("feishu", messages, datasets, locale="zh-TW")
    assert "governed metrics" in en_card.watermark
    assert "受治理口徑" in tw_card.watermark
    with pytest.raises(ValueError):
        compile_surface_card("unknown_im", messages, datasets)  # type: ignore[arg-type]
