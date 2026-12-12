"""ADR 0032 契约测试（不连库）：逐期对比的平移规则、占比、派生嵌套、编码日期键按周 / 季 / 年分组。"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
import sqlglot
from pydantic import ValidationError

from avelis.analysis import measures
from avelis.analysis.dataset_projection import system_column_label
from avelis.ask import service
from avelis.ask.compiler import compile_metric_query, validate_sql
from avelis.ask.intent import (
    DemoIntentModel,
    DimensionFilter,
    Intent,
    MetricCard,
    PeriodOffset,
    comparison_window,
    period_offset,
    shift_date,
    shift_period_key,
)
from avelis.engines import get_engine
from avelis.governance import derived as derived_mod
from avelis.governance import metrics as metrics_mod
from avelis.governance.errors import Invalid
from avelis.i18n import locale_context
from avelis.models import Metric, MetricVersion

D = date.fromisoformat
DIMS = [{"name": "region", "column": "region", "label": "区域"}, {"name": "cat", "column": "cat", "label": "品类"}]


def approx(value, expected, places=4):
    assert value is not None, f"期望 {expected}，实际为空"
    assert abs(Decimal(str(value)) - Decimal(str(expected))) < Decimal(1).scaleb(-places), (value, expected)


# --- 平移规则（ADR 0032 第 1 节） -------------------------------------------------------------


@pytest.mark.parametrize(
    "day,offset,forward,expected",
    [
        ("2024-03-31", PeriodOffset(months=1), False, "2024-02-29"),  # 月末对齐月末
        ("2024-03-30", PeriodOffset(months=1), False, "2024-02-29"),  # 超出目标月天数取月末
        ("2023-03-30", PeriodOffset(months=1), False, "2023-02-28"),
        ("2024-01-15", PeriodOffset(months=1), False, "2023-12-15"),
        ("2024-02-29", PeriodOffset(months=12), False, "2023-02-28"),
        ("2023-02-28", PeriodOffset(months=12), True, "2024-02-29"),  # 月末向未来同样落到月末
        ("2024-01-01", PeriodOffset(days=364), False, "2023-01-02"),
        ("2024-01-01", PeriodOffset(days=7), True, "2024-01-08"),
    ],
)
def test_shift_date(day, offset, forward, expected):
    assert shift_date(D(day), offset, forward=forward) == D(expected)


@pytest.mark.parametrize(
    "grain,compare,expected",
    [
        ("day", "previous_period", PeriodOffset(days=1)),
        ("week", "previous_period", PeriodOffset(days=7)),
        ("month", "previous_period", PeriodOffset(months=1)),
        ("quarter", "previous_period", PeriodOffset(months=3)),
        ("year", "previous_period", PeriodOffset(months=12)),
        ("month", "previous_calendar", PeriodOffset(months=1)),
        ("week", "previous_calendar", PeriodOffset(days=7)),
        ("week", "previous_year", PeriodOffset(days=364)),  # 52 周前的同一周
        ("month", "previous_year", PeriodOffset(months=12)),
        ("quarter", "previous_year", PeriodOffset(months=12)),
        ("year", "previous_year", PeriodOffset(months=12)),
    ],
)
def test_period_offset_table(grain, compare, expected):
    assert period_offset(grain, compare, D("2024-01-01"), D("2024-03-31")) == expected


@pytest.mark.parametrize("current,previous", [("2025-02-28", "2024-02-28"), ("2024-02-29", "2023-02-28")])
def test_daily_year_over_year_offset(current, previous):
    day = D(current)
    offset = period_offset("day", "previous_year", day, day)
    assert shift_date(day, offset) == D(previous)


@pytest.mark.parametrize(
    "grain,window,compare_window,expected",
    [
        ("week", ("2024-01-08", "2024-01-21"), ("2024-01-01", "2024-01-14"), PeriodOffset(days=7)),
        ("day", ("2024-03-10", "2024-03-12"), ("2024-03-07", "2024-03-09"), PeriodOffset(days=3)),
        ("day", ("2024-03-01", "2024-03-31"), ("2024-02-01", "2024-02-29"), PeriodOffset(months=1)),
        ("day", ("2025-02-01", "2025-02-28"), ("2024-02-01", "2024-02-29"), PeriodOffset(months=12)),
        ("month", ("2024-01-01", "2024-03-31"), ("2023-01-01", "2023-03-31"), PeriodOffset(months=12)),
        ("quarter", ("2024-07-01", "2024-09-30"), ("2024-01-01", "2024-03-31"), PeriodOffset(months=6)),
    ],
)
def test_custom_comparison_infers_whole_unit_offset(grain, window, compare_window, expected):
    assert period_offset(grain, "custom", D(window[0]), D(window[1]), D(compare_window[0]), D(compare_window[1])) == (
        expected
    )


@pytest.mark.parametrize(
    "grain,window,compare_window",
    [
        ("week", ("2024-01-08", "2024-01-21"), ("2024-01-05", "2024-01-18")),  # 3 天不是整周
        ("month", ("2024-01-01", "2024-01-31"), ("2023-12-15", "2024-01-14")),  # 不是整月平移
        ("month", ("2024-01-01", "2024-01-31"), ("2024-02-01", "2024-02-29")),  # 对比期在本期之后
        ("quarter", ("2024-04-01", "2024-06-30"), ("2024-03-01", "2024-05-31")),  # 1 个月不是整季
    ],
)
def test_custom_comparison_rejects_misaligned_windows(grain, window, compare_window):
    with pytest.raises(Invalid):
        period_offset(grain, "custom", D(window[0]), D(window[1]), D(compare_window[0]), D(compare_window[1]))


def intent(**kwargs) -> Intent:
    kwargs.setdefault("metric_code", "rev")
    kwargs.setdefault("start_date", D("2024-01-01"))
    kwargs.setdefault("end_date", D("2024-01-31"))
    return Intent(**kwargs)


@pytest.mark.parametrize(
    "kwargs,expected",
    [
        (
            {
                "start_date": D("2024-01-15"),
                "end_date": D("2024-03-31"),
                "time_grain": "month",
                "compare": "previous_period",
            },
            ("2023-12-15", "2024-02-29"),
        ),
        (
            {
                "start_date": D("2024-01-01"),
                "end_date": D("2024-03-31"),
                "time_grain": "week",
                "compare": "previous_year",
            },
            ("2023-01-02", "2023-04-02"),
        ),
        (
            {
                "start_date": D("2024-01-01"),
                "end_date": D("2024-02-29"),
                "time_grain": "month",
                "compare": "previous_year",
            },
            ("2023-01-01", "2023-02-28"),
        ),
        # 没有时间分组时沿用 comparison_range（紧邻的同长度区间）
        (
            {"start_date": D("2026-09-01"), "end_date": D("2026-09-30"), "compare": "previous_period"},
            ("2026-08-02", "2026-08-31"),
        ),
        (
            {"compare": "custom", "compare_start": D("2023-06-01"), "compare_end": D("2023-06-30")},
            ("2023-06-01", "2023-06-30"),
        ),
    ],
)
def test_comparison_window(kwargs, expected):
    assert comparison_window(intent(**kwargs)) == (D(expected[0]), D(expected[1]))


@pytest.mark.parametrize(
    "grain,start,end,previous_start,previous_end",
    [
        ("day", "2025-02-28", "2025-02-28", "2024-02-28", "2024-02-28"),
        ("day", "2025-02-27", "2025-02-28", "2024-02-27", "2024-02-28"),
        ("day", "2024-02-29", "2024-02-29", "2023-02-28", "2023-02-28"),
        ("day", "2025-02-28", "2025-03-01", "2024-02-28", "2024-03-01"),
        ("month", "2025-02-01", "2025-02-28", "2024-02-01", "2024-02-29"),
        (None, "2025-02-01", "2025-02-28", "2024-02-01", "2024-02-28"),
    ],
)
def test_year_over_year_window_at_february_boundary(grain, start, end, previous_start, previous_end):
    value = intent(start_date=D(start), end_date=D(end), time_grain=grain, compare="previous_year")
    assert comparison_window(value) == (D(previous_start), D(previous_end))


@pytest.mark.parametrize(
    "key,grain,offset,forward,expected",
    [
        ("2024-01", "month", PeriodOffset(months=1), False, "2023-12"),
        ("2023-12", "month", PeriodOffset(months=1), True, "2024-01"),
        ("2024-01-01", "quarter", PeriodOffset(months=3), False, "2023-10-01"),
        ("2024", "year", PeriodOffset(months=12), False, "2023"),
        ("2024-01-01", "week", PeriodOffset(days=364), False, "2023-01-02"),
        ("2024-02-29", "day", PeriodOffset(months=12), False, "2023-02-28"),
        ("2024-02", "month", PeriodOffset(months=12), False, "2023-02"),
        (None, "month", PeriodOffset(months=1), False, None),
        ("不是期间", "month", PeriodOffset(months=1), False, "不是期间"),
    ],
)
def test_shift_period_key(key, grain, offset, forward, expected):
    assert shift_period_key(key, grain, offset, forward=forward) == expected


# --- 意图校验 --------------------------------------------------------------------------------


def test_time_grain_and_compare_can_be_combined():
    value = intent(time_grain="month", compare="previous_year")
    assert value.time_grain == "month" and value.compare == "previous_year" and not value.is_simple


def test_custom_comparison_with_grain_must_be_whole_unit_shift():
    with pytest.raises(ValidationError):
        intent(time_grain="month", compare="custom", compare_start=D("2023-12-15"), compare_end=D("2024-01-14"))
    ok = intent(
        start_date=D("2024-01-01"),
        end_date=D("2024-03-31"),
        time_grain="month",
        compare="custom",
        compare_start=D("2023-01-01"),
        compare_end=D("2023-03-31"),
    )
    assert ok.compare == "custom"


def test_share_dimensions_must_be_grouped_or_filtered():
    with pytest.raises(ValidationError):
        intent(share_by=["region"])
    with pytest.raises(ValidationError):
        intent(group_by=["region"], share_by=["region", "region"])
    assert intent(group_by=["region"], share_by=["region"]).is_simple is False
    member = intent(filters=[DimensionFilter(dimension="region", values=["A"])], share_by=["region"])
    assert member.share_by == ["region"]


def test_old_intents_without_share_still_validate():
    stored = {"metric_code": "rev", "start_date": "2024-01-01", "end_date": "2024-01-31", "group_by": []}
    assert Intent.model_validate(stored).share_by == []


def test_subqueries_shared_keys_and_comparison_keys():
    value = intent(
        group_by=["region", "cat"],
        filters=[DimensionFilter(dimension="region", values=["A"]), DimensionFilter(dimension="cat", values=["x"])],
        share_by=["cat"],
        compare="previous_year",
    )
    subs = service.plan_subqueries(value)
    assert [(s.period, s.share_base) for s in subs] == [
        ("current", False),
        ("previous_year", False),
        ("current", True),
        ("previous_year", True),
    ]
    assert subs[0].group_by == ("region", "cat") and subs[2].group_by == ("region",)
    assert [f.dimension for f in subs[2].filters] == ["region"]  # 占比维度上的筛选不进入分母
    assert (subs[1].start, subs[1].end) == (D("2023-01-01"), D("2023-01-31"))
    assert (subs[3].start, subs[3].end) == (D("2023-01-01"), D("2023-01-31"))
    assert service.share_parent_key(("A", "x"), value) == ("A",)
    assert service.comparison_key(("A", "x"), value) == ("A", "x")

    grained = intent(
        start_date=D("2024-01-01"),
        end_date=D("2024-02-29"),
        time_grain="month",
        group_by=["region"],
        share_by=["region"],
        compare="previous_year",
    )
    assert service.share_parent_key(("2024-01", "A"), grained) == ("2024-01",)
    assert service.comparison_key(("2024-01", "A"), grained) == ("2023-01", "A")


@pytest.mark.parametrize(
    "start,current,previous,forward",
    [
        ("2025-02-28", "2025-02-28", "2024-02-28", "2025-02-28"),
        ("2024-02-28", "2024-02-28", "2023-02-28", "2024-02-28"),
        ("2024-02-28", "2024-02-29", "2023-02-28", "2024-02-28"),
        ("2024-02-29", "2024-02-29", "2023-02-28", "2024-02-29"),
        ("2025-02-28", "2025-03-01", "2024-03-01", "2025-03-01"),
    ],
)
def test_daily_year_over_year_comparison_keys(start, current, previous, forward):
    value = intent(
        start_date=D(start),
        end_date=D(current),
        time_grain="day",
        group_by=["region"],
        compare="previous_year",
    )
    assert service.comparison_key((current, "A"), value) == (previous, "A")
    assert service.comparison_key((previous, "A"), value, forward=True) == (forward, "A")


# --- 执行计划：用替身执行子查询 ------------------------------------------------------------------

FACTS = [
    # (日期, 区域, 品类, 收入, 成本, 用户)
    ("2024-01-10", "A", "x", 10, 4, "u1"),
    ("2024-01-20", "A", "y", 30, 10, "u2"),
    ("2024-01-15", "B", "x", 60, 30, "u1"),
    ("2024-02-10", "A", "x", 20, 8, "u3"),
    ("2024-02-20", "A", "y", 10, 5, "u3"),
    ("2024-02-15", "B", "x", 70, 20, "u4"),
    ("2023-01-10", "A", "x", 5, 1, "u5"),
    ("2023-01-15", "B", "y", 40, 10, "u6"),
    ("2023-01-05", "C", "x", 7, 2, "u7"),  # 只在对比期出现的成员
    ("2023-02-15", "B", "y", 50, 25, "u6"),
]
FIELD = {"rev": 3, "cost": 4, "users": 5, "conv": 3}


def _period(day: date, grain: str | None) -> str | None:
    if grain == "day":
        return day.isoformat()
    if grain == "week":
        return (day - timedelta(days=day.weekday())).isoformat()
    if grain == "month":
        return f"{day:%Y-%m}"
    if grain == "quarter":
        return date(day.year, (day.month - 1) // 3 * 3 + 1, 1).isoformat()
    if grain == "year":
        return str(day.year)
    return None


@pytest.fixture
def plan(monkeypatch):
    facts = FACTS.copy()
    store: dict[str, object] = {}
    versions: dict[str, tuple[Metric, MetricVersion]] = {}

    def add(code, name, *, kind="base", expression="SUM(x)", components=(), domain="domain", value_kind=None):
        metric = Metric(id=code, code=code, name=name, domain_id=domain)
        version = MetricVersion(
            id=f"{code}-v1",
            metric_id=code,
            version_no=1,
            kind=kind,
            status="published",
            expression=expression,
            dimensions=DIMS,
            dependency=[],
            value_kind=value_kind,
            components=[
                {
                    "metric_id": c,
                    "metric_code": c,
                    "metric_name": versions[c][0].name,
                    "version_id": f"{c}-v1",
                    "version_no": 1,
                    "dependency_fingerprint": "fp",
                }
                for c in components
            ],
        )
        store.update({metric.id: metric, version.id: version})
        versions[code] = (metric, version)
        return metric, version

    add("rev", "收入", expression="SUM(amount)")
    add("cost", "成本", expression="SUM(cost)")
    add("users", "用户数", expression="COUNT(DISTINCT user_id)")
    add("conv", "转化率", expression="SUM(a) / SUM(b)", value_kind="ratio")
    add("gross", "毛利", kind="derived", expression="rev - cost", components=["rev", "cost"])
    add("margin", "毛利率", kind="derived", expression="gross / rev", components=["gross", "rev"])
    allowed = {"domain"}
    session = SimpleNamespace(get=lambda cls, id_: store.get(id_), scalars=lambda stmt: [])
    monkeypatch.setattr(service.access, "domain_ids", lambda *args: allowed)
    monkeypatch.setattr(service, "_version_evidence", lambda s, m, v: {"id": v.id})
    monkeypatch.setattr(service, "_dimension_docs", lambda *args: {})
    monkeypatch.setattr(service, "validate_spec", lambda *args: {"aliases": {}})
    monkeypatch.setattr(service, "_blocked_message", lambda s, m, v, u: f"{v.id} blocked")
    calls = []

    def execute(session, user, sub_intent, answer, scoped, settings, **kwargs):
        metric, version = scoped[sub_intent.metric_code]
        if not service._check_version(session, user, metric, version, answer):
            return
        assert version.kind == "base", "子查询只执行基础版本"
        calls.append(
            (
                metric.code,
                sub_intent.start_date,
                sub_intent.end_date,
                tuple(sub_intent.group_by),
                tuple(f.dimension for f in sub_intent.filters),
                sub_intent.time_grain,
            )
        )
        dims = {"region": 1, "cat": 2}
        groups: dict[tuple, list] = {}
        for fact in facts:
            day = D(fact[0])
            if not sub_intent.start_date <= day <= sub_intent.end_date:
                continue
            if any(fact[dims[f.dimension]] not in f.values for f in sub_intent.filters):
                continue
            key = ((_period(day, sub_intent.time_grain),) if sub_intent.time_grain else ()) + tuple(
                fact[dims[g]] for g in sub_intent.group_by
            )
            groups.setdefault(key, []).append(fact[FIELD[metric.code]])
        rows = []
        for key, values in sorted(groups.items()):
            value = len(set(values)) if metric.code == "users" else sum(values)
            rows.append([*key, value])
        if not rows and not sub_intent.group_by and not sub_intent.time_grain:
            rows = [[None]]
        answer.status = "answered" if kwargs.get("execute", True) else "compiled"
        answer.sql = f"SELECT /* {metric.code} */ 1"
        answer.result = {
            "columns": [*["period"] * bool(sub_intent.time_grain), *sub_intent.group_by, "value"],
            "rows": rows,
        }

    monkeypatch.setattr(service, "_fulfil", execute)

    def run(codes, **kwargs):
        kwargs.setdefault("start_date", D("2024-01-01"))
        kwargs.setdefault("end_date", D("2024-01-31"))
        value = Intent(metric_codes=codes, **kwargs)
        answer = service._scratch(
            SimpleNamespace(question="表达能力", model_adapter="offline"), SimpleNamespace(id="u")
        )
        service.fulfil(session, SimpleNamespace(id="u"), value, answer, service.Catalog([], versions))
        return answer

    return SimpleNamespace(run=run, calls=calls, versions=versions, store=store, allowed=allowed, facts=facts)


def rows_by_key(answer, width=1):
    columns = answer.result["columns"]
    return columns, {tuple(r[:width]): dict(zip(columns, r)) for r in answer.result["rows"]}


def test_share_of_total(plan):
    answer = plan.run(["rev"], group_by=["region"], share_by=["region"])
    assert answer.status == "answered", answer.message
    columns, rows = rows_by_key(answer)
    assert columns == ["region", "收入", "收入·占比"]
    approx(rows[("A",)]["收入·占比"], "0.4")
    approx(rows[("B",)]["收入·占比"], "0.6")
    base = [c for c in plan.calls if c[3] == ()]
    assert len(base) == 1  # 分母是独立查询：去掉占比维度的分组
    assert any(q.get("share_base") for q in answer.plan["subqueries"])
    assert service.SHARE_BASE_LABEL in answer.sql
    assert answer.result["units"]["收入·占比"]["kind"] == "share"
    assert "share_labels" not in answer.result  # 占比维度已是结果列，显示名在列契约里


def test_member_share_drops_filter_on_share_dimension(plan):
    answer = plan.run(["rev"], filters=[DimensionFilter(dimension="region", values=["A"])], share_by=["region"])
    assert answer.status == "answered", answer.message
    columns, rows = rows_by_key(answer, width=0)
    assert columns == ["收入", "收入·占比"]
    approx(rows[()]["收入"], 40)
    approx(rows[()]["收入·占比"], "0.4")
    assert ("rev", D("2024-01-01"), D("2024-01-31"), (), (), None) in plan.calls  # 分母不筛选区域
    assert answer.result["share_labels"] == {"region": "区域"}  # 占比维度不在结果列里，单独给出显示名


def test_share_within_parent_group(plan):
    answer = plan.run(["rev"], group_by=["region", "cat"], share_by=["cat"])
    assert answer.status == "answered", answer.message
    _, rows = rows_by_key(answer, width=2)
    approx(rows[("A", "x")]["收入·占比"], "0.25")
    approx(rows[("A", "y")]["收入·占比"], "0.75")
    approx(rows[("B", "x")]["收入·占比"], "1")
    assert any(c[3] == ("region",) for c in plan.calls)


def test_share_with_comparison_adds_previous_share_and_change(plan):
    answer = plan.run(["rev"], group_by=["region"], share_by=["region"], compare="previous_year")
    assert answer.status == "answered", answer.message
    columns, rows = rows_by_key(answer)
    assert columns == [
        "region",
        "收入",
        "收入·去年同期",
        "收入·变化",
        "收入·变化率",
        "收入·占比",
        "收入·去年同期占比",
        "收入·占比变化",
    ]
    approx(rows[("A",)]["收入·去年同期占比"], Decimal(5) / 52)
    approx(rows[("A",)]["收入·占比变化"], Decimal("0.4") - Decimal(5) / 52)
    approx(rows[("B",)]["收入·占比变化"], Decimal("0.6") - Decimal(40) / 52)
    assert rows[("C",)]["收入"] is None and rows[("C",)]["收入·占比"] is None
    approx(rows[("C",)]["收入·去年同期占比"], Decimal(7) / 52)
    assert rows[("C",)]["收入·占比变化"] is None
    units = answer.result["units"]
    assert units["收入·去年同期占比"]["kind"] == "share"
    assert units["收入·占比变化"]["kind"] == "delta" and units["收入·占比变化"].get("of_ratio") is True


def test_period_by_period_comparison_aligns_shifted_periods(plan):
    answer = plan.run(
        ["rev"], start_date=D("2024-01-01"), end_date=D("2024-02-29"), time_grain="month", compare="previous_year"
    )
    assert answer.status == "answered", answer.message
    columns, rows = rows_by_key(answer)
    assert columns == ["period", "收入", "收入·去年同期", "收入·变化", "收入·变化率"]
    approx(rows[("2024-01",)]["收入·去年同期"], 52)
    approx(rows[("2024-01",)]["收入·变化率"], Decimal(48) / 52)
    approx(rows[("2024-02",)]["收入·去年同期"], 50)
    assert ("rev", D("2023-01-01"), D("2023-02-28"), (), (), "month") in plan.calls
    assert [r[0] for r in answer.result["rows"]] == ["2024-01", "2024-02"]


def test_period_comparison_maps_comparison_only_members_forward(plan):
    answer = plan.run(["rev"], time_grain="month", group_by=["region"], compare="previous_year")
    assert answer.status == "answered", answer.message
    _, rows = rows_by_key(answer, width=2)
    assert set(rows) == {("2024-01", "A"), ("2024-01", "B"), ("2024-01", "C")}
    assert rows[("2024-01", "C")]["收入"] is None
    approx(rows[("2024-01", "C")]["收入·去年同期"], 7)
    approx(rows[("2024-01", "A")]["收入·去年同期"], 5)


def test_daily_year_over_year_comparison_across_february_end(plan):
    plan.facts.extend(
        [
            ("2025-02-28", "A", "x", 30, 0, "u1"),
            ("2024-02-28", "A", "x", 20, 0, "u1"),
            ("2024-02-29", "A", "x", 99, 0, "u1"),
            ("2024-02-29", "B", "x", 90, 0, "u2"),
            ("2024-03-01", "A", "x", 10, 0, "u1"),
        ]
    )
    answer = plan.run(
        ["rev"],
        start_date=D("2025-02-28"),
        end_date=D("2025-03-01"),
        time_grain="day",
        group_by=["region"],
        compare="previous_year",
    )
    assert answer.status == "answered", answer.message
    assert ("rev", D("2024-02-28"), D("2024-03-01"), ("region",), (), "day") in plan.calls
    _, rows = rows_by_key(answer, width=2)
    assert set(rows) == {("2025-02-28", "A"), ("2025-03-01", "A")}
    february = rows[("2025-02-28", "A")]
    approx(february["收入·去年同期"], 20)
    approx(february["收入·变化"], 10)
    approx(february["收入·变化率"], "0.5")
    march = rows[("2025-03-01", "A")]
    assert march["收入"] is None
    approx(march["收入·去年同期"], 10)


def test_daily_year_over_year_comparison_maps_prior_only_row_to_leap_day(plan):
    plan.facts.append(("2023-02-28", "A", "x", 20, 0, "u1"))
    leap_day = D("2024-02-29")
    answer = plan.run(["rev"], start_date=leap_day, end_date=leap_day, time_grain="day", compare="previous_year")
    assert answer.status == "answered", answer.message
    _, rows = rows_by_key(answer)
    assert set(rows) == {("2024-02-29",)}
    assert rows[("2024-02-29",)]["收入"] is None
    approx(rows[("2024-02-29",)]["收入·去年同期"], 20)


def test_previous_period_by_month(plan):
    answer = plan.run(
        ["rev"], start_date=D("2024-02-01"), end_date=D("2024-02-29"), time_grain="month", compare="previous_period"
    )
    assert answer.status == "answered", answer.message
    _, rows = rows_by_key(answer)
    approx(rows[("2024-02",)]["收入·上一期"], 100)
    approx(rows[("2024-02",)]["收入·变化"], 0)


@pytest.mark.parametrize("code", ["conv", "margin"])
def test_ratio_metrics_have_no_share(plan, code):
    answer = plan.run([code], group_by=["region"], share_by=["region"])
    assert (answer.status, answer.error_code) == ("denied", "invalid_intent")
    assert plan.calls == []


def test_non_additive_share_is_annotated(plan):
    answer = plan.run(["users"], group_by=["region"], share_by=["region"])
    assert answer.status == "answered", answer.message
    assert answer.evidence["share_non_additive"] == ["用户数"]


def test_nested_derived_expands_to_base_versions_once(plan):
    answer = plan.run(["margin"])
    assert answer.status == "answered", answer.message
    columns, rows = rows_by_key(answer, width=0)
    approx(rows[()]["毛利率"], Decimal(56) / 100)
    assert sorted(c[0] for c in plan.calls) == ["cost", "rev"]  # 收入在两层里都出现，只查一次
    assert {"margin-v1", "gross-v1", "rev-v1", "cost-v1"} <= set(answer.metric_version_ids)
    formulas = {d["metric_code"]: d["formula"] for d in answer.evidence["derived"]}
    assert formulas == {"margin": "gross / rev", "gross": "rev - cost"}


def test_nested_derived_share_uses_formula_on_parent_values(plan):
    answer = plan.run(["gross"], group_by=["region"], share_by=["region"])
    assert answer.status == "answered", answer.message
    _, rows = rows_by_key(answer)
    approx(rows[("A",)]["毛利·占比"], Decimal(26) / 56)
    approx(rows[("B",)]["毛利·占比"], Decimal(30) / 56)


def test_nested_derived_checks_every_domain_in_the_tree(plan):
    plan.versions["cost"][0].domain_id = "other"
    answer = plan.run(["margin"])
    assert (answer.status, answer.error_code) == ("denied", "permission")
    assert plan.calls == []


def test_nested_derived_with_period_comparison(plan):
    answer = plan.run(["gross"], time_grain="month", compare="previous_year")
    assert answer.status == "answered", answer.message
    _, rows = rows_by_key(answer)
    approx(rows[("2024-01",)]["毛利"], 56)
    approx(rows[("2024-01",)]["毛利·去年同期"], 52 - 13)


# --- 派生树的展开与上限（ADR 0032 第 4 节） --------------------------------------------------------


def tree_store(depth: int = 0, leaves: int = 1, cycle: bool = False):
    """构造派生树：leaves 个基础指标；之上 depth 层派生，每层引用下一层（最底层派生引用全部基础指标）。"""
    store: dict[str, object] = {}

    def version(code, kind, components=(), expression=None):
        metric = Metric(id=code, code=code, name=code, domain_id="domain")
        v = MetricVersion(
            id=f"{code}-v1",
            metric_id=code,
            version_no=1,
            kind=kind,
            status="published",
            expression=expression or " + ".join(components) or "SUM(x)",
            dependency=[],
            components=[
                {"metric_id": c, "metric_code": c, "metric_name": c, "version_id": f"{c}-v1", "version_no": 1}
                for c in components
            ],
        )
        store.update({metric.id: metric, v.id: v})
        return v

    bases = [f"b{i}" for i in range(leaves)]
    for code in bases:
        version(code, "base")
    below = bases
    top = None
    for level in range(depth):
        top = version(f"d{level}", "derived", below[:4] if level == 0 else below)
        below = [top.metric_id]
    if cycle:  # 最底层基础指标 b0 的新版本引用顶层派生：指标层面成环
        store["b0-v2"] = MetricVersion(
            id="b0-v2",
            metric_id="b0",
            version_no=2,
            kind="derived",
            status="published",
            expression=f"{top.metric_id} * 2",
            dependency=[],
            components=[{"metric_id": top.metric_id, "metric_code": top.metric_id, "version_id": top.id}],
        )
        top = store["b0-v2"]
    return SimpleNamespace(get=lambda cls, id_: store.get(id_)), top


def test_expand_dedupes_and_reports_depth(plan):
    session = SimpleNamespace(get=lambda cls, id_: plan.store.get(id_))
    tree = derived_mod.expand(session, plan.versions["margin"][1])
    assert [v.id for _, v in tree.leaves] == ["rev-v1", "cost-v1"]
    assert [v.id for _, v in tree.nodes] == ["margin-v1", "gross-v1"]
    assert tree.depth == 2
    base = derived_mod.expand(session, plan.versions["rev"][1])
    assert (base.depth, [v.id for _, v in base.leaves], base.nodes) == (0, ["rev-v1"], [])
    values = {"rev-v1": Decimal(100), "cost-v1": Decimal(44)}
    approx(derived_mod.evaluate_tree(session, plan.versions["margin"][1], lambda v: values.get(v.id)), "0.56")
    assert derived_mod.evaluate_tree(session, plan.versions["margin"][1], lambda v: None) is None


def test_expand_limits():
    session, top = tree_store(depth=derived_mod.MAX_DEPTH, leaves=2)
    assert derived_mod.expand(session, top).depth == derived_mod.MAX_DEPTH
    session, top = tree_store(depth=derived_mod.MAX_DEPTH + 1, leaves=2)
    with pytest.raises(Invalid):
        derived_mod.expand(session, top)
    session, top = tree_store(depth=1, leaves=4)
    store_get = session.get
    extra = [
        MetricVersion(id=f"e{i}-v1", metric_id=f"e{i}", version_no=1, kind="base", status="published") for i in range(5)
    ]
    wide = MetricVersion(
        id="wide-v1",
        metric_id="wide",
        version_no=1,
        kind="derived",
        status="published",
        expression="d0 + e0 + e1 + e2",
        components=[{"metric_id": "d0", "metric_code": "d0", "version_id": "d0-v1"}]
        + [{"metric_id": f"e{i}", "metric_code": f"e{i}", "version_id": f"e{i}-v1"} for i in range(5)],
    )
    lookup = {v.id: v for v in extra} | {f"e{i}": Metric(id=f"e{i}", code=f"e{i}", name=f"e{i}") for i in range(5)}
    lookup["wide"] = Metric(id="wide", code="wide", name="wide")
    session = SimpleNamespace(get=lambda cls, id_: lookup.get(id_) or store_get(cls, id_))
    with pytest.raises(Invalid):  # 4 + 5 = 9 个基础版本，超过 MAX_LEAVES
        derived_mod.expand(session, wide)
    session, top = tree_store(depth=2, leaves=2, cycle=True)
    with pytest.raises(Invalid):
        derived_mod.expand(session, top)
    session, top = tree_store(depth=1, leaves=2)
    missing = SimpleNamespace(get=lambda cls, id_: None if id_ == "b1-v1" else session.get(cls, id_))
    with pytest.raises(Invalid):
        derived_mod.expand(missing, top)


# --- 发布检查：允许派生嵌套 -----------------------------------------------------------------------


def nested_check(monkeypatch, session, own_metric_id, components):
    draft = MetricVersion(
        id="draft",
        metric_id=own_metric_id,
        version_no=2,
        kind="derived",
        status="draft",
        expression=" + ".join(m.code for m, _ in components),
        time_aggregation="sum",
        data_grain="day",
    )
    monkeypatch.setattr(
        metrics_mod, "derived_components", lambda s, v: [{"metric": m, "version": cv} for m, cv in components]
    )
    return metrics_mod.publish_check(session, draft, SimpleNamespace(id="viewer"))


def test_publish_check_allows_nested_derived_and_records_kind(plan, monkeypatch):
    session = SimpleNamespace(get=lambda cls, id_: plan.store.get(id_))
    check = nested_check(monkeypatch, session, "new_metric", [plan.versions["gross"], plan.versions["rev"]])
    assert check["ok"], check["blockers"]
    assert [c["kind"] for c in check["components"]] == ["derived", "base"]


def test_publish_check_blocks_too_deep_or_wide_or_cyclic(monkeypatch):
    session, top = tree_store(depth=derived_mod.MAX_DEPTH, leaves=2)
    top_metric = session.get(Metric, top.metric_id)
    check = nested_check(monkeypatch, session, "new_metric", [(top_metric, top)])
    assert not check["ok"] and check["blockers"]
    session, top = tree_store(depth=1, leaves=2)
    check = nested_check(monkeypatch, session, "b0", [(session.get(Metric, top.metric_id), top)])
    assert not check["ok"] and check["blockers"]  # 新版本所属指标 b0 出现在组成树里：成环


# --- 编码日期键按周、季、年分组（ADR 0032 第 2 节） -------------------------------------------------

ENGINES = [
    "starrocks",
    "doris",
    "mysql",
    "tidb",
    "postgres",
    "clickhouse",
    "sqlserver",
    "oracle",
    "hive",
    "spark",
    "trino",
]


def compile_encoded(engine, *, grain, time_format, time_type, data_grain="day"):
    dialect = replace(get_engine(engine).sql, default_catalog="catalog_a")
    version = SimpleNamespace(
        dimensions=[{"name": "维度甲", "column": "dimension_a"}],
        expression="SUM(measure_a)",
        time_column="time_a",
        filters=None,
        data_grain=data_grain,
        time_format=time_format,
        timezone="America/New_York",
    )
    asset = SimpleNamespace(catalog_name="catalog_a", db_name="schema_a", name="asset_a")
    value = Intent(metric_code="metric_a", start_date=D("2026-01-01"), end_date=D("2026-12-31"), time_grain=grain)
    compiled = compile_metric_query(
        version=version,
        aliases={"b": asset},
        steps=[],
        intent=value,
        max_rows=100,
        time_type=time_type,
        dialect=dialect,
    )
    return compiled, dialect


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("grain", ["week", "quarter", "year"])
@pytest.mark.parametrize(
    "time_format,time_type", [("yyyymmdd", "int"), ("yyyymmdd", "varchar(8)"), ("yyyy-mm-dd", "varchar(10)")]
)
def test_encoded_day_keys_group_by_week_quarter_year(engine, grain, time_format, time_type):
    compiled, dialect = compile_encoded(engine, grain=grain, time_format=time_format, time_type=time_type)
    assert compiled.columns == ["period", "value"]
    sql = compiled.sql
    sqlglot.parse_one(sql, read=dialect.name)
    upper = sql.upper()
    if engine in ("sqlserver", "clickhouse"):  # 这两种没有 STR_TO_DATE：先拼 ISO 文本再转日期
        assert "STR_TO_DATE" not in upper
    if grain == "year":  # 按年只截取前四位，不经日期转换
        assert "TO_DATE" not in upper and "DATE)" not in upper.replace(" ", "")
    elif engine == "oracle":
        assert "TO_DATE(" in upper and "'YYYY-MM-DD'" in upper
    else:
        assert "DATE)" in upper.replace(" ", "")  # CAST(... AS DATE) 或 ClickHouse 的 Nullable(DATE)
    # 时间过滤仍按编码字面量比较，便于分区裁剪
    assert (
        "BETWEEN 20260101" in sql
        or "BETWEEN '20260101'" in sql
        or "BETWEEN '2026-01-01'" in sql
        or ("BETWEEN N'" in sql)
    )
    validate_sql(
        sql,
        dialect=dialect,
        allowed_tables={"catalog_a.schema_a.asset_a"},
        schema={"catalog_a.schema_a.asset_a": {"measure_a", "time_a"}},
        max_rows=100,
    )


def test_month_encoded_keys_group_by_year_but_not_week():
    compiled, _ = compile_encoded("postgres", grain="year", time_format="yyyymm", time_type="int", data_grain="month")
    assert "TO_DATE" not in compiled.sql and "CAST(b.time_a AS VARCHAR)" in compiled.sql
    with pytest.raises(Invalid):
        compile_encoded("postgres", grain="week", time_format="yyyymm", time_type="int", data_grain="month")


# --- 量纲、列标签与入口 --------------------------------------------------------------------------


def test_governed_units_and_polarity_for_share_columns():
    version = MetricVersion(kind="base", expression="SUM(amount)", polarity="up_good")
    columns = ["收入", "收入·去年同期", "收入·变化", "收入·变化率", "收入·占比", "收入·去年同期占比", "收入·占比变化"]
    units = measures.governed_units(columns, {"收入": version}, "去年同期")
    assert units["收入·占比"] == {"kind": "share", "additive": False}
    assert units["收入·去年同期占比"]["kind"] == "share"
    assert units["收入·占比变化"]["kind"] == "delta" and units["收入·占比变化"]["of_ratio"] is True
    polarity = measures.governed_polarity(columns, {"收入": version}, "去年同期")
    assert "收入" in polarity and not {"收入·占比", "收入·去年同期占比", "收入·占比变化"} & set(polarity)
    only_share = measures.governed_units(["收入", "收入·占比"], {"收入": version}, None)
    assert only_share["收入·占比"]["kind"] == "share"


def test_share_column_labels_translate_only_the_suffix():
    assert system_column_label("收入·占比", "收入", None) == "收入·占比"
    with locale_context("en"):
        for column in ("收入·占比", "收入·去年同期占比", "收入·占比变化"):
            label = system_column_label(column, "收入", "去年同期")
            assert label.startswith("收入 · ") and "占比" not in label  # 与对比列同一模板


def test_entry_points_expose_share_by():
    from avelis.analysis.tools import QueryArgs, Scope
    from avelis.ask.agent import SubmitArgs
    from avelis.mcp.tools import ToolService

    assert "share_by" in SubmitArgs.model_fields
    assert "share_by" in QueryArgs.model_fields
    assert "share_by" in Scope.model_fields
    import inspect

    assert "share_by" in inspect.signature(ToolService.ask_metric).parameters


CARDS = [
    MetricCard(
        code="paid_sales",
        name="实付销售额",
        aliases=[],
        dimensions=[{"name": "region", "column": "region", "label": "区域"}],
        dimension_values={"region": ["华东", "华北"]},
    )
]


def demo(text):
    return DemoIntentModel().parse(text, CARDS, today=D("2026-10-29"))


def test_demo_rules_share_and_period_comparison():
    grouped = demo("2026-09-01 至 2026-09-30 各区域实付销售额占比")
    assert grouped.share_by == ["region"] and grouped.group_by == ["region"]
    member = demo("2026-09-15 华东实付销售额占比")
    assert member.share_by == ["region"] and member.filters[0].values == ["华东"]
    monthly = demo("2026-01-01 至 2026-06-30 实付销售额 按月 同比")
    assert (monthly.time_grain, monthly.compare) == ("month", "previous_year")
    top_month = demo("2026-01-01 至 2026-06-30 实付销售额 按月 最高")
    assert top_month.clarification is None and (top_month.time_grain, top_month.order) == ("month", "desc")


def test_demo_share_words_inside_metric_names_are_not_share_requests():
    """指标名里带“比例”不等于要求占比：只看指标名以外的文字。"""
    cards = [
        MetricCard(
            code="hit_ratio",
            name="命中比例",
            aliases=[],
            dimensions=[{"name": "region", "column": "region", "label": "区域"}],
            dimension_values={"region": ["华东", "华北"]},
        )
    ]
    plain = DemoIntentModel().parse("2026-09-01 至 2026-09-30 各区域命中比例", cards, today=D("2026-10-29"))
    assert plain.metric_codes == ["hit_ratio"] and plain.share_by == []
    share = DemoIntentModel().parse("2026-09-01 至 2026-09-30 各区域命中比例占比", cards, today=D("2026-10-29"))
    assert share.share_by == ["region"]


def test_share_column_labels_follow_reader_language():
    """占比列与对比列一样按查看人的语言给显示名；简体下等于列键，落库结果不改。"""
    from avelis.api import ask as ask_api

    metric = SimpleNamespace(id="m1", code="metric_a", name="指标甲")
    version = SimpleNamespace(
        id="v1",
        metric_id="m1",
        kind="base",
        value_kind="level",
        unit="元",
        unit_scale=1,
        expression="SUM(amount)",
        polarity="up_good",
        dimensions=[{"name": "member", "label": "成员"}],
        time_aggregation="sum",
    )
    intent = Intent(
        metric_codes=["metric_a"],
        group_by=["member"],
        share_by=["member"],
        compare="previous_year",
        start_date=D("2026-09-01"),
        end_date=D("2026-09-30"),
    )
    columns = ["member", "指标甲", "指标甲·去年同期", "指标甲·变化", "指标甲·变化率"]
    shares = ["指标甲·占比", "指标甲·去年同期占比", "指标甲·占比变化"]
    rows = [["甲", 100, 80, 20, 0.25, 0.6, 0.5, 0.1], ["乙", 50, 80, -30, -0.375, 0.4, 0.5, -0.1]]
    with locale_context("zh-CN"):
        result = service._result_contract({"columns": [*columns, *shares], "rows": rows}, intent, [(metric, version)])
    stored = json.loads(json.dumps(result, ensure_ascii=False))
    answer = SimpleNamespace(status="answered", result=stored, intent=intent.model_dump(mode="json"), evidence={})

    def labels(locale):
        with locale_context(locale):
            roles = ask_api.display_column_roles(answer, answer.result)
        return {column: roles[column]["label"] for column in shares}

    assert labels("zh-CN") == {column: column for column in shares}
    assert labels("en") == {
        "指标甲·占比": "指标甲 · Share",
        "指标甲·去年同期占比": "指标甲 · Same period last year share",
        "指标甲·占比变化": "指标甲 · Share change",
    }
    assert labels("zh-TW") == {
        "指标甲·占比": "指标甲·佔比",
        "指标甲·去年同期占比": "指标甲·去年同期佔比",
        "指标甲·占比变化": "指标甲·佔比變化",
    }
    assert answer.result == stored
