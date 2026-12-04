"""问数意图与模型适配器。

模型（或演示适配器）只输出结构化意图，不写 SQL；意图在后端逐项校验：
指标必须是用户可见的、维度必须在指标允许的维度里、过滤值只作为字面量绑定。
发给模型的只有元数据（指标名称、别名、维度名称与可选值），不含查询结果与凭据。
数据库注释、问题文本都按数据处理，不改变系统规则。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Literal, Protocol
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, model_validator

from avelis.governance.errors import Invalid
from avelis.i18n import gettext

MAX_METRICS = 4
MAX_LIMIT = 100


class DimensionFilter(BaseModel):
    dimension: str
    values: list[str] = Field(min_length=1, max_length=50)


class Intent(BaseModel):
    """结构化查询意图。v2 在单指标之外支持：多个指标（metric_codes）、按第一个指标排序与取前 N（order / limit）、
    与上一期或去年同期对比（compare）。每一项都在后端校验，模型不写 SQL。"""

    metric_code: str | None = None
    metric_codes: list[str] = Field(default_factory=list, max_length=MAX_METRICS)
    start_date: date | None = None
    end_date: date | None = None
    filters: list[DimensionFilter] = Field(default_factory=list)
    group_by: list[str] = Field(default_factory=list)
    order: Literal["desc", "asc"] | None = None
    limit: int | None = Field(default=None, ge=1, le=MAX_LIMIT)
    compare: Literal["previous_period", "previous_calendar", "previous_year", "custom"] | None = None
    # compare="custom"（M8）：指定对比期，如本期 9 月对比自然月 8 月（上一期是紧邻的同长度区间 8 月 2 日至 31 日）
    compare_start: date | None = None
    compare_end: date | None = None
    # 按时间分组：结果多一列时间段（默认 period，与维度重名时见 period_column），
    # 排在维度之前。不能与对比期同用
    time_grain: Literal["day", "week", "month", "quarter", "year"] | None = Field(
        default=None,
        description="时间分组：day 为 YYYY-MM-DD，week 为周一的 YYYY-MM-DD，month 为 YYYY-MM，"
        "quarter 为季初日期 YYYY-MM-DD，year 为 YYYY；不能比口径 data_grain 更细",
    )
    clarification: str | None = None
    candidates: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _codes(self) -> "Intent":
        if self.metric_codes and not self.metric_code:
            self.metric_code = self.metric_codes[0]
        if self.metric_code and not self.metric_codes:
            self.metric_codes = [self.metric_code]
        if self.time_grain and self.compare:
            raise ValueError(gettext("按时间分组时不能同时与上一期或去年同期对比（两期的日期对不上）"))
        if self.compare == "custom" and not (
            self.compare_start and self.compare_end and self.compare_start <= self.compare_end
        ):
            raise ValueError(gettext("compare=custom 需要有效的 compare_start 与 compare_end"))
        return self

    @property
    def is_simple(self) -> bool:
        """单指标、无对比：可以整体下推为一条 SQL（排序与 LIMIT 也在 SQL 中完成）。"""
        return len(self.metric_codes) <= 1 and self.compare is None


def period_column(group_by: list[str], reserved: list[str] | tuple[str, ...] = ()) -> str:
    """按时间分组时时间段列的名字：默认 period；与业务维度或指标的显示列名（reserved）重名时换一个不冲突的名字
    （不覆盖维度或指标值，也不丢日期）。"""
    taken = {*group_by, *reserved}
    for name in ("period", "时间段", "period_time"):
        if name not in taken:
            return name
    i = 1
    while f"period_{i}" in taken:
        i += 1
    return f"period_{i}"


def comparison_range(start: date, end: date, compare: str) -> tuple[date, date]:
    """对比期：上一期为紧邻的同长度区间；上一自然期要求单个整月/季/年；同比闰日按 28 日。"""
    if compare == "previous_period":
        days = (end - start).days + 1
        return start - timedelta(days=days), start - timedelta(days=1)
    if compare == "previous_calendar":
        # 先识别更大的自然期间，避免整年被误当成连续十二个月。
        if start.month == 1 and start.day == 1 and end == date(start.year, 12, 31):
            return date(start.year - 1, 1, 1), date(start.year - 1, 12, 31)
        following = end + timedelta(days=1)
        months = (following.year - start.year) * 12 + following.month - start.month
        if start.day == 1 and following.day == 1 and (months == 1 or (months == 3 and start.month in (1, 4, 7, 10))):
            previous_month = start.year * 12 + start.month - 1 - months
            return date(previous_month // 12, previous_month % 12 + 1, 1), start - timedelta(days=1)
        raise Invalid("previous_calendar 需要整月、整季或整年窗口，请用 previous_period 或 custom")

    def last_year(d: date) -> date:
        try:
            return d.replace(year=d.year - 1)
        except ValueError:
            return d.replace(year=d.year - 1, day=28)

    return last_year(start), last_year(end)


COMPARE_WORDS = {
    "previous_calendar": ("上一自然期", "上个自然期"),
    "previous_year": ("同比", "去年同期"),
    "previous_period": ("环比", "上一期", "前一天", "上期"),
}
TOP_N = re.compile(r"(?:前|[Tt][Oo][Pp]\s*|最高的?|最多的?)\s*(\d{1,3})")
BOTTOM_N = re.compile(r"(?:后|最低的?|最少的?)\s*(\d{1,3})")


@dataclass
class MetricCard:
    """交给模型的指标元数据。"""

    code: str
    name: str
    aliases: list[str]
    dimensions: list[dict[str, Any]]
    dimension_values: dict[str, list[str]] = field(default_factory=dict)
    description: str = ""
    status: str = "published"
    ai_context: dict[str, Any] = field(default_factory=dict)
    domain: str = ""


class IntentModel(Protocol):
    name: str
    is_demo: bool

    def parse(self, question: str, metrics: list[MetricCard], *, today: date) -> Intent: ...


DATE_PATTERNS = [
    re.compile(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})"),
    re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})[日号]"),
]


def matched_dimension_values(text: str, values: list[str]) -> list[str]:
    """排除被更长成员值完全包含的匹配；短值另有独立出现时仍然保留。"""
    spans: list[tuple[int, int, str]] = []
    for value in values:
        start = text.find(value) if value else -1
        while start >= 0:
            spans.append((start, start + len(value), value))
            start = text.find(value, start + 1)
    return sorted(
        {
            value
            for start, end, value in spans
            if not any(
                other_start <= start and end <= other_end and other_end - other_start > end - start
                for other_start, other_end, _ in spans
            )
        }
    )


class DemoIntentModel:
    """演示适配器：确定性规则，不调用任何外部模型。界面与答案中标记为“演示模型”。"""

    name = "demo-rules"
    is_demo = True

    def parse(self, question: str, metrics: list[MetricCard], *, today: date) -> Intent:
        text = question.strip()
        duplicate_names = {name for name, count in Counter(c.name for c in metrics).items() if count > 1}

        def candidate(card):
            return f"{card.name}（{card.domain}）" if card.name in duplicate_names else card.name

        # 追问原文会与最初问题拼接；明确选择带域名称后，排除该同名口径的其他候选。
        # 同一名称可以明确选了多个业务域（“订单数（甲）和订单数（乙）”），按编码记录，不互相覆盖。
        selected: dict[str, set[str]] = {}
        for c in metrics:
            if c.domain and f"{c.name}（{c.domain}）" in text:
                selected.setdefault(c.name, set()).add(c.code)
        spans: list[tuple[int, int, MetricCard]] = []  # (起点, 终点, 指标)
        for card in metrics:
            if card.name in selected and card.code not in selected[card.name]:
                continue
            qualified = f"{card.name}（{card.domain}）" if card.domain else ""
            # 明确选过的口径只按“名称（业务域）”匹配，裸名称会同时命中同名的其他选择。
            labels = (
                [qualified]
                if card.name in selected
                else [qualified, card.name, *card.aliases, *card.ai_context.get("synonyms", [])]
            )
            for label in labels:
                start = text.find(label) if label else -1
                while start >= 0:
                    spans.append((start, start + len(label), card))
                    start = text.find(label, start + 1)
        # 被更长的匹配完全包含的短匹配不算（如“<指标甲>净额”包含“<指标甲>”）
        spans = [
            s for s in spans if not any(o[0] <= s[0] and s[1] <= o[1] and (o[1] - o[0]) > (s[1] - s[0]) for o in spans)
        ]
        by_position: dict[tuple[int, int], dict[str, MetricCard]] = {}
        for begin, end_, card in spans:
            by_position.setdefault((begin, end_), {})[card.code] = card
        ambiguous = [cards for cards in by_position.values() if len(cards) > 1]
        if ambiguous:  # 同一段文字对应多个指标（同名或同别名）：追问
            return Intent(
                clarification=gettext("问题可能指多个指标，请明确是哪一个"),
                candidates=[candidate(c) for c in ambiguous[0].values()],
            )
        ordered: list[MetricCard] = []
        for _, cards in sorted(by_position.items()):
            card = next(iter(cards.values()))
            if card.code not in {c.code for c in ordered}:
                ordered.append(card)
        if not ordered:
            # 示例只在没有显式命中时回退，不参与片段过滤；问题主体太短（如只剩“多少”）不做反向包含匹配。
            body = text
            for pattern in DATE_PATTERNS:
                body = pattern.sub("", body)
            body = re.sub(r"今天|昨天", "", body).strip(" \t\r\n，。？！,.?!至到-~～")
            candidates = [
                c
                for c in metrics
                if any(
                    example and (example in text or (len(body) >= 3 and body in example))
                    for example in c.ai_context.get("examples", [])
                )
            ]
            if len(candidates) > 1:
                return Intent(
                    clarification=gettext("问题可能指多个指标，请明确是哪一个"),
                    candidates=[candidate(c) for c in sorted(candidates, key=lambda c: c.code)],
                )
            ordered.extend(candidates)
        if not ordered:
            return Intent(
                clarification=gettext("没有找到与问题匹配的已发布指标，请说明要查询的指标"),
                candidates=[candidate(m) for m in metrics],
            )
        if len(ordered) > MAX_METRICS:
            return Intent(
                clarification=gettext("一次最多比较 {n} 个指标，请缩小范围", n=MAX_METRICS),
                candidates=[candidate(c) for c in ordered],
            )
        card = ordered[0]

        days = self._dates(text, today)
        if not days:
            return Intent(metric_code=card.code, clarification=gettext("请指定日期或日期范围（例如 YYYY-MM-DD）"))
        start, end = min(days), max(days)

        filters, group_by = [], []
        # 多个指标时，过滤与分组只能用它们共有的维度
        shared = [d for d in card.dimensions if all(any(x["name"] == d["name"] for x in c.dimensions) for c in ordered)]
        for dim in shared:
            hit = matched_dimension_values(text, card.dimension_values.get(dim["name"], []))
            if hit:
                filters.append(DimensionFilter(dimension=dim["name"], values=sorted(set(hit))))
            label = dim.get("label") or dim["name"]
            if f"按{label}" in text or f"各{label}" in text or f"分{label}" in text:
                group_by.append(dim["name"])
        compare = next((kind for kind, words in COMPARE_WORDS.items() if any(w in text for w in words)), None)
        order, limit = None, None
        if m := TOP_N.search(text):
            order, limit = "desc", int(m.group(1))
        elif m := BOTTOM_N.search(text):
            order, limit = "asc", int(m.group(1))
        elif any(w in text for w in ("排名", "最高", "最多", "排行")):
            order = "desc"
        if order and not group_by:
            return Intent(
                metric_codes=[c.code for c in ordered],
                clarification=gettext("排名需要一个维度，请说明按哪个维度排（候选见下）"),
                candidates=[d.get("label") or d["name"] for d in shared],
            )
        return Intent(
            metric_codes=[c.code for c in ordered],
            start_date=start,
            end_date=end,
            filters=filters,
            group_by=group_by,
            order=order,
            limit=min(limit, MAX_LIMIT) if limit else None,
            compare=compare,
            time_grain=next(
                (
                    grain
                    for grain, words in (
                        ("day", ("按日", "按天", "每日", "每天")),
                        ("week", ("按周", "每周")),
                        ("month", ("按月", "每月")),
                        ("quarter", ("按季", "每季")),
                        ("year", ("按年", "每年")),
                    )
                    if any(word in text for word in words)
                ),
                None,
            ),
        )

    @staticmethod
    def _dates(text: str, today: date) -> list[date]:
        found = []
        for pattern in DATE_PATTERNS:
            for y, m, d in pattern.findall(text):
                try:
                    found.append(date(int(y), int(m), int(d)))
                except ValueError:
                    continue
        if "昨天" in text:
            found.append(today - timedelta(days=1))
        if "今天" in text:
            found.append(today)
        return found


def business_today(timezone: str) -> date:
    return datetime.now(ZoneInfo(timezone)).date()
