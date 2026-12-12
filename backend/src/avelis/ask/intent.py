"""问数意图与模型适配器。

模型（或演示适配器）只输出结构化意图，不写 SQL；意图在后端逐项校验：
指标必须是用户可见的、维度必须在指标允许的维度里、过滤值只作为字面量绑定。
发给模型的只有元数据（指标名称、别名、维度名称与可选值），不含查询结果与凭据。
数据库注释、问题文本都按数据处理，不改变系统规则。
"""

from __future__ import annotations

import re
from calendar import monthrange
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
MAX_SHARE_DIMENSIONS = 3
# 结果列名后缀（稳定列键；界面与导出按 dataset_projection.system_column_label 翻译）
SHARE_SUFFIX = "占比"
SHARE_CHANGE_SUFFIX = "占比变化"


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
    # 按时间分组：结果多一列时间段（默认 period，与维度重名时见 period_column），排在维度之前。
    # 与对比期同用时逐期对比：每个期间与平移同样距离后的期间对齐（ADR 0032 第 1 节，见 period_offset）
    time_grain: Literal["day", "week", "month", "quarter", "year"] | None = Field(
        default=None,
        description="时间分组：day 为 YYYY-MM-DD，week 为周一的 YYYY-MM-DD，month 为 YYYY-MM，"
        "quarter 为季初日期 YYYY-MM-DD，year 为 YYYY；不能比口径 data_grain 更细",
    )
    # 占比（ADR 0032 第 3 节）：每行在这些维度上的成员，占去掉这些维度后的整体或上级分组的比例。
    # 分母是独立的受治理查询：分组与筛选都去掉这些维度；其余分组维度与时间段构成上级分组
    share_by: list[str] = Field(default_factory=list, max_length=MAX_SHARE_DIMENSIONS)
    clarification: str | None = None
    candidates: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _codes(self) -> "Intent":
        if self.metric_codes and not self.metric_code:
            self.metric_code = self.metric_codes[0]
        if self.metric_code and not self.metric_codes:
            self.metric_codes = [self.metric_code]
        if self.compare == "custom" and not (
            self.compare_start and self.compare_end and self.compare_start <= self.compare_end
        ):
            raise ValueError(gettext("compare=custom 需要有效的 compare_start 与 compare_end"))
        if len(set(self.share_by)) != len(self.share_by):
            raise ValueError(gettext("占比维度不能重复"))
        dimensions = {*self.group_by, *(f.dimension for f in self.filters)}
        for d in self.share_by:
            if d not in dimensions:
                raise ValueError(gettext("占比维度 {dimension} 必须出现在分组或筛选中", dimension=d))
        if self.time_grain and self.compare and self.start_date and self.end_date:
            try:
                period_offset(
                    self.time_grain, self.compare, self.start_date, self.end_date, self.compare_start, self.compare_end
                )
            except Invalid as exc:
                raise ValueError(str(exc)) from exc
        return self

    @property
    def is_simple(self) -> bool:
        """单指标、无对比、无占比：可以整体下推为一条 SQL（排序与 LIMIT 也在 SQL 中完成）。"""
        return len(self.metric_codes) <= 1 and self.compare is None and not self.share_by


@dataclass(frozen=True)
class PeriodOffset:
    """对比窗口相对本期窗口向过去平移的距离（ADR 0032 第 1 节）：days 与 months 恰有一个为正，另一个为 0。"""

    days: int = 0
    months: int = 0
    align_month_end: bool = True


_DAY_YOY = PeriodOffset(months=12, align_month_end=False)
_PERIOD_STEPS = {
    "day": PeriodOffset(days=1),
    "week": PeriodOffset(days=7),
    "month": PeriodOffset(months=1),
    "quarter": PeriodOffset(months=3),
    "year": PeriodOffset(months=12),
}


def shift_date(day: date, offset: PeriodOffset, *, forward: bool = False) -> date:
    """把日期向过去（默认）或向未来平移 offset。
    日同比保留同月同日，仅在目标年没有 2 月 29 日时回退到 28 日。
    其余按月平移：原日期是月末时落到目标月的月末；否则保留同日，超出目标月天数时取目标月月末
    （例：3 月 31 日向过去 1 个月为 2 月末，3 月 30 日在闰年为 2 月 29 日，1 月 15 日为上年 12 月 15 日）。"""
    sign = 1 if forward else -1
    if not offset.months:
        return day + timedelta(days=sign * offset.days)
    year, month_index = divmod(day.year * 12 + day.month - 1 + sign * offset.months, 12)
    last = monthrange(year, month_index + 1)[1]
    align_end = offset.align_month_end and day.day == monthrange(day.year, day.month)[1]
    target_day = last if align_end else min(day.day, last)
    return date(year, month_index + 1, target_day)


def period_offset(
    time_grain: str,
    compare: str,
    start: date,
    end: date,
    compare_start: date | None = None,
    compare_end: date | None = None,
) -> PeriodOffset:
    """时间分组与对比同用时，对比窗口的整体平移量（ADR 0032 第 1 节的表）：
    - previous_period / previous_calendar：day 1 天，week 7 天，month 1 个月，quarter 3 个月，year 12 个月；
    - previous_year：day 去年同日，week 364 天（52 周前的同一周，保持周一对齐），其余 12 个月；
    - custom：推断平移量——day、week 按天（week 须是 7 的倍数），month、quarter、year 按月（须是 1、3、12 的倍数），
      day 也接受整月平移；平移后的 start、end 必须恰好等于 compare_start、compare_end（按 shift_date 的月末规则），
      且平移量为正（对比期在本期之前）。不满足时抛 Invalid（说明对比窗口须是本期窗口整体平移整数个时间单位）。"""
    unit = _PERIOD_STEPS.get(time_grain)
    if unit is None:
        raise Invalid(gettext("未知时间分组粒度 {grain}", grain=time_grain))
    if compare == "previous_year":
        if time_grain == "day":
            return _DAY_YOY
        return PeriodOffset(days=364) if time_grain == "week" else PeriodOffset(months=12)
    if compare in ("previous_period", "previous_calendar"):
        return unit
    if compare == "custom" and compare_start and compare_end and compare_start < start:
        days = (start - compare_start).days
        if unit.days and days % unit.days == 0 and (end - compare_end).days == days:
            return PeriodOffset(days=days)
        months = (start.year - compare_start.year) * 12 + start.month - compare_start.month
        if time_grain != "week" and months > 0 and months % (unit.months or 1) == 0:
            offset = PeriodOffset(months=months)
            if shift_date(start, offset) == compare_start and shift_date(end, offset) == compare_end:
                return offset
    raise Invalid(gettext("对比窗口须是本期窗口向过去整体平移整数个时间单位"))


def comparison_window(intent: Intent) -> tuple[date, date]:
    """对比窗口：custom 用 compare_start、compare_end；有时间分组时把本期窗口按 period_offset 整体平移；
    否则沿用 comparison_range（不改变没有时间分组时的既有行为）。"""
    if intent.compare == "custom":
        return intent.compare_start, intent.compare_end
    if intent.time_grain:
        offset = period_offset(intent.time_grain, intent.compare, intent.start_date, intent.end_date)
        return shift_date(intent.start_date, offset), shift_date(intent.end_date, offset)
    return comparison_range(intent.start_date, intent.end_date, intent.compare)


def shift_period_key(key: Any, grain: str, offset: PeriodOffset, *, forward: bool = False) -> Any:
    """把结果里的期间键平移 offset（向过去默认，forward=True 向未来）：day、week、quarter 的键是 YYYY-MM-DD，
    month 是 YYYY-MM，year 是 YYYY；平移后按同样格式输出。键为空或不是这些格式时原样返回（不猜）。
    逐期对比用它把本期的期间键映射到对比期的期间键（向过去），以及把只在对比期出现的期间键映射回本期（向未来）。"""
    suffix = {"month": "-01", "year": "-01-01"}.get(grain, "")
    if not isinstance(key, str):
        return key
    try:
        full = key + suffix
        day = date.fromisoformat(full)
        if day.isoformat() == full:
            return shift_date(day, offset, forward=forward).isoformat()[: len(key)]
    except (ValueError, OverflowError):
        pass
    return key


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

    return shift_date(start, _DAY_YOY), shift_date(end, _DAY_YOY)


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
        time_grain = next(
            (
                grain
                for grain, words in (
                    ("day", ("按日", "按天", "每日", "每天", "哪天")),
                    ("week", ("按周", "每周", "哪一周", "哪周")),
                    ("month", ("按月", "每月", "哪个月")),
                    ("quarter", ("按季", "每季", "哪个季度")),
                    ("year", ("按年", "每年", "哪年")),
                )
                if any(word in text for word in words)
            ),
            None,
        )
        share_by = []
        # 只看指标名以外的文字：名称里带“比例”“占比”的指标不等于要求占比
        rest = list(text)
        for begin, end_, _ in spans:
            rest[begin:end_] = " " * (end_ - begin)
        if any(word in "".join(rest) for word in ("占比", "比例", "份额")):
            share_by = group_by or [f.dimension for f in filters]
            if len(share_by) > MAX_SHARE_DIMENSIONS:
                return Intent(
                    clarification=gettext("占比最多支持 {limit} 个维度，请缩小范围", limit=MAX_SHARE_DIMENSIONS)
                )
        if order and not group_by and not time_grain:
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
            time_grain=time_grain,
            share_by=share_by,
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
