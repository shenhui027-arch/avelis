"""把模板绑定转换为独立、可按读者权限重放的看板卡片。"""

from datetime import date
from typing import Literal

from sqlalchemy.orm import Session

from avelis import audit
from avelis.analysis import dataset_access, measures
from avelis.ask import service as ask
from avelis.ask.compiler import TIME_GRAINS
from avelis.dashboards import links, service
from avelis.dashboards.widget_layout import flow_layout
from avelis.db import new_id
from avelis.governance.errors import Forbidden, Invalid
from avelis.i18n import gettext
from avelis.models import AnalysisDataset, Dashboard, MetricVersion, User


def _dimensions(version: MetricVersion) -> list[str]:
    return [item["name"] for item in version.dimensions]


def _binding(metric_code: str, version: MetricVersion) -> AnalysisDataset:
    return AnalysisDataset(kind="governed", meta={"versions": {metric_code: version.id}})


def list_metrics(session: Session, user: User) -> list[dict]:
    """只投影已发布且来源可读的目录元数据。提交绑定时重新校验。"""
    return [
        {
            "code": metric.code,
            "name": metric.name,
            "dimensions": _dimensions(version),
            "dimension_labels": {d["name"]: d["label"] for d in version.dimensions if d.get("label")},
            "data_grain": version.data_grain,
        }
        for metric, version, _ in ask.metric_catalog_rows(session, user, published_only=True)
        if dataset_access.can_read_dataset(session, user, _binding(metric.code, version))
    ]


def create_from_template(
    session: Session,
    user: User,
    *,
    title: str,
    layout: Literal["ranking", "trend"],
    metric_code: str,
    dimension: str,
    start_date: date,
    end_date: date,
    secondary_metric_code: str | None = None,
    rolling: bool = False,
) -> Dashboard:
    if end_date < start_date:
        raise Invalid("时间窗口的开始日期晚于结束日期")
    if (end_date - start_date).days >= 3660:
        raise Invalid("时间窗口最多为 3660 天")
    if secondary_metric_code == metric_code:
        raise Invalid("主指标和辅助指标不能相同")
    if not service._can_query(session, user):
        raise Forbidden("你已没有该数据的访问权限")
    versions = service._visible_catalog(session, user).versions
    codes = [metric_code] + ([secondary_metric_code] if secondary_metric_code else [])
    for code in codes:
        if code not in versions or versions[code][1].status != "published":
            raise Forbidden("你已没有该数据的访问权限")
        dataset_access.require_dataset_access(session, user, _binding(code, versions[code][1]))
    metric, version = versions[metric_code]
    if dimension not in _dimensions(version):
        raise Invalid("请选择主指标支持的维度")
    label = next(d.get("label") or dimension for d in version.dimensions if d["name"] == dimension)
    if version.data_grain not in TIME_GRAINS:
        raise Invalid("数据粒度未知，无法执行趋势预检")

    def card(code: str, label: str, component: str, *, chart_kind: str | None = None, **intent) -> dict:
        query = service._governed_query(
            {"metric_code": code, "start_date": start_date, "end_date": end_date, **intent},
            {code: versions[code][1].id},
            "rolling" if rolling else "fixed",
        )
        presentation = {"components": [component]}
        if chart_kind:
            presentation["chart_kind"] = chart_kind
        return {
            "id": new_id(),
            "source": {"type": "template"},
            "date_linked": True,
            "title": label[:200],
            "presentation": presentation,
            **query,
        }

    # 每个关键数字单独按已发布口径求值，不能把分组后的数值再求和。
    width = 12 // len(codes)
    cards = [dict(card(code, versions[code][0].name, "kpi"), width=width, height=4) for code in codes]
    # 只有可加指标才展示构成。分母由受治理查询独立求值，不能用排名前十的值代替总体。
    unit = measures.governed_units([metric.name], {metric.name: version}, None)[metric.name]
    share = [dimension] if layout == "ranking" and unit["additive"] else []
    grouped = {"group_by": [dimension], "order": "desc"}
    breakdown = card(
        metric_code,
        f"{label} · {gettext('占比') if share else gettext('排名')} · {metric.name}",
        "chart",
        chart_kind="donut" if share else "bar",
        limit=None if share else 10,
        share_by=share,
        **grouped,
    )
    trend = card(
        metric_code, f"{metric.name} · {gettext('趋势')}", "chart", chart_kind="line", time_grain=version.data_grain
    )
    targets = links.candidates(session, breakdown, [cards[0], trend], versions).get(dimension)
    if targets:
        breakdown.update(link_dimension=dimension, link_targets=targets)
    first, second = (breakdown, trend) if layout == "ranking" else (trend, breakdown)
    cards.extend([dict(first, width=7, height=7), dict(second, width=5, height=7)])
    detail = card(metric_code, f"{label} · {gettext('明细表')} · {metric.name}", "table", share_by=share, **grouped)
    cards.append(dict(detail, width=12, height=7))
    dashboard = service._create(session, user, title, None, flow_layout(cards))
    audit.record(
        session, user, "dashboard.create", "dashboard", dashboard.id, version=1, layout=layout, card_count=len(cards)
    )
    return dashboard
