"""定时报告高保真 Surface HTML 渲染器单元测试（Phase 4）。"""

from __future__ import annotations

import re
from html import escape
from html.parser import HTMLParser

from avelis.analysis import export
from avelis.delivery import GRAPHITE_COBALT_TOKENS, render_surface_fragment, render_surface_html


class _HtmlInspector(HTMLParser):
    def __init__(self, markup: str):
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.text: list[str] = []
        self._in_style = False
        self.feed(markup)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, dict(attrs)))
        if tag == "style":
            self._in_style = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "style":
            self._in_style = False

    def handle_data(self, data: str) -> None:
        if not self._in_style:
            self.text.append(data)

    @property
    def visible(self) -> str:
        return "\n".join(self.text)


def _full_surface_payload():
    messages = [
        {
            "version": "1.0",
            "createSurface": {
                "surfaceId": "sched-report-1",
                "catalogId": "avelis:ui:v2",
                "components": [
                    {
                        "id": "root",
                        "component": "Section",
                        "title": "定时治理巡检报告",
                        "children": [
                            "sum",
                            "cal",
                            "grid_top",
                            "tabs_mid",
                            "ops",
                            "whatif",
                            "steps",
                        ],
                    },
                    {"id": "sum", "component": "Summary", "text": "周期内核心指标保持稳定，全部发布口径通过核验。"},
                    {
                        "id": "cal",
                        "component": "Callout",
                        "tone": "good",
                        "title": "校验状态",
                        "text": "受治理口径全部通过。",
                    },
                    {"id": "grid_top", "component": "Grid", "columns": 2, "children": ["kpi", "kv"]},
                    {
                        "id": "kpi",
                        "component": "KpiStrip",
                        "dataset": "D1",
                        "title": "核心读数",
                        "kpis": [{"label": "伪造", "value": 999999}],
                    },
                    {"id": "kv", "component": "KeyValue", "dataset": "D1", "title": "关键属性"},
                    {
                        "id": "tabs_mid",
                        "component": "Tabs",
                        "tabs": [
                            {"title": "分布与进度", "child": "tab_a"},
                            {"title": "对比与时间线", "child": "tab_b"},
                        ],
                    },
                    {"id": "tab_a", "component": "Grid", "columns": 2, "children": ["bar", "prog", "chart", "stat"]},
                    {
                        "id": "bar",
                        "component": "BarList",
                        "dataset": "D2",
                        "title": "分组排行",
                        "dimension": "group_name",
                        "measure": "metric_val",
                    },
                    {
                        "id": "prog",
                        "component": "ProgressList",
                        "dataset": "D2",
                        "title": "达成进度",
                        "dimension": "group_name",
                        "measure": "metric_val",
                        "target_column": "target_val",
                    },
                    {"id": "chart", "component": "Chart", "dataset": "D2", "title": "分布图示", "kind": "bar"},
                    {"id": "stat", "component": "StatGrid", "dataset": "D1", "title": "统计概览"},
                    {"id": "tab_b", "component": "Grid", "columns": 1, "children": ["cmp", "tl"]},
                    {"id": "cmp", "component": "CompareMatrix", "dataset": "D2", "title": "组间对比"},
                    {
                        "id": "tl",
                        "component": "Timeline",
                        "dataset": "D3",
                        "title": "变更时间线",
                        "time_column": "event_day",
                    },
                    {
                        "id": "ops",
                        "component": "OperationView",
                        "dataset": "D2",
                        "title": "派生筛选明细",
                        "operation": {"sort_by": "metric_val", "order": "desc", "limit": 2},
                    },
                    {"id": "whatif", "component": "WhatIfSimulator", "dataset": "D1", "title": "敏感性基准"},
                    {
                        "id": "steps",
                        "component": "Steps",
                        "title": "执行步骤",
                        "steps": [{"title": "核验口径", "detail": "完成", "state": "done"}],
                    },
                ],
            },
        },
        {
            "version": "1.0",
            "updateDataModel": {
                "surfaceId": "sched-report-1",
                "value": {
                    "provenance": {
                        "kpi": {
                            "dataset_ref": "D1",
                            "metric_version_ids": ["mv-101"],
                            "kind": "governed",
                            "row_count": 1,
                        },
                        "bar": {
                            "dataset_ref": "D2",
                            "metric_version_ids": ["mv-102"],
                            "kind": "governed",
                            "row_count": 3,
                        },
                    },
                    "whatif": {
                        "whatif": {
                            "controls": [{"key": "rate", "label": "基准比率", "baseline": 0.92, "unit": "%"}],
                        }
                    },
                },
            },
        },
    ]
    datasets = {
        "D1": {
            "ref": "D1",
            "title": "概览指标",
            "kind": "governed",
            "columns": ["total_units", "pass_rate"],
            "column_labels": {"total_units": "总记录数", "pass_rate": "通过率"},
            "column_roles": {"total_units": {"role": "measure"}, "pass_rate": {"role": "measure"}},
            "rows": [[32500, 98.4]],
        },
        "D2": {
            "ref": "D2",
            "title": "分组统计",
            "kind": "governed",
            "columns": ["group_name", "metric_val", "target_val"],
            "column_labels": {"group_name": "分组", "metric_val": "实际值", "target_val": "目标值"},
            "column_roles": {
                "group_name": {"role": "dimension"},
                "metric_val": {"role": "measure"},
                "target_val": {"role": "measure"},
            },
            "rows": [
                ["组别甲", 1800, 2000],
                ["组别乙", 1200, 1500],
                ["组别丙", 600, 1000],
            ],
            "charts": [
                {
                    "kind": "bar",
                    "x": "group_name",
                    "y": ["metric_val"],
                    "data": [
                        {"group_name": "组别甲", "metric_val": 1800},
                        {"group_name": "组别乙", "metric_val": 1200},
                        {"group_name": "组别丙", "metric_val": 600},
                    ],
                }
            ],
        },
        "D3": {
            "ref": "D3",
            "title": "时间序列",
            "kind": "governed",
            "columns": ["event_day", "event_note"],
            "rows": [["P1", "版本发布"], ["P2", "复核通过"]],
        },
    }
    return messages, datasets


def test_render_surface_html_covers_all_components_and_graphite_cobalt_tokens():
    messages, datasets = _full_surface_payload()
    markup = render_surface_html(
        messages,
        datasets,
        title="定时巡检报告",
        subtitle="每日自动生成",
        public_url="https://avelis.example.com",
        callback_path="/analysis/runs/run-99",
    )

    assert markup.startswith("<!doctype html>")
    assert GRAPHITE_COBALT_TOKENS["accent"] in markup
    assert GRAPHITE_COBALT_TOKENS["bg_canvas"] in markup
    assert GRAPHITE_COBALT_TOKENS["ink_primary"] in markup
    assert "@media print" in markup
    assert "tabular-nums" in markup

    inspector = _HtmlInspector(markup)
    visible = inspector.visible
    assert "定时巡检报告" in visible
    assert "32,500" in visible
    assert "1,800" in visible
    assert "90.0%" in visible
    assert "mv-101" in visible
    assert "基准比率" in visible
    assert "999999" not in visible and "伪造" not in visible

    # 自包含：禁止 script / iframe / link / 外部资源 URL
    tag_names = {tag for tag, _ in inspector.tags}
    assert not ({"script", "iframe", "link", "object", "embed"} & tag_names)
    assert not re.search(r"@import|url\(\s*['\"]?(?:https?:)?//", markup, flags=re.I)

    # SVG 唯一 ID 检查
    ids = [attrs["id"] for _, attrs in inspector.tags if attrs.get("id")]
    assert len(ids) == len(set(ids))


def test_render_surface_html_escapes_xss_in_all_fields():
    attack = '<script>alert("xss")</script>'
    attr_attack = '" onmouseover="alert(1)'
    messages = [
        {
            "version": "1.0",
            "createSurface": {
                "surfaceId": "xss-test",
                "catalogId": "avelis:ui:v2",
                "components": [
                    {"id": "root", "component": "Grid", "children": ["s", "c", "t"]},
                    {"id": "s", "component": "Summary", "text": attack},
                    {"id": "c", "component": "Callout", "tone": "bad", "title": attr_attack, "text": attack},
                    {"id": "t", "component": "DataTable", "dataset": "D1", "title": attack},
                ],
            },
        }
    ]
    datasets = {
        "D1": {
            "ref": "D1",
            "columns": ["col_a", "col_b"],
            "column_labels": {"col_a": attack, "col_b": attr_attack},
            "rows": [[attack, attr_attack]],
        }
    }
    markup = render_surface_html(messages, datasets, title=attack)
    inspector = _HtmlInspector(markup)
    assert "script" not in {tag for tag, _ in inspector.tags}
    assert attack not in markup
    assert escape(attack, quote=True) in markup
    assert 'onmouseover="' not in markup


def test_export_surface_to_html_delegates_cleanly_and_handles_restricted():
    messages = [
        {
            "version": "1.0",
            "createSurface": {
                "surfaceId": "s-restricted",
                "catalogId": "avelis:ui:v2",
                "components": [
                    {"id": "root", "component": "Grid", "children": ["t"]},
                    {"id": "t", "component": "DataTable", "dataset": "D1", "title": "受限表"},
                ],
            },
        }
    ]
    datasets = {"D1": {"ref": "D1", "restricted": True, "columns": ["secret"], "rows": [[777888]]}}
    html_doc = export.surface_to_html(messages, datasets, title="权限隔离验证")
    fragment = render_surface_fragment(messages, datasets)
    assert "777888" not in html_doc and "777,888" not in html_doc
    assert "权限限制" in fragment
