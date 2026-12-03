"""读者按自己的权限取卡片数据（ADR 0025 §2）。

数据流：card_data → 解析时间窗口（resolve_window）→ 复用键（origin_key）→ 命中有效期内的同键回答则直接用它，
否则 ask.service.start_answer（origin = "dashboard"）+ ask.service.fulfil（读者本人、当前已发布口径、
visible_catalog(读者)）+ finish_answer → 组装 DashboardCardDataOut。
- 不能改 ask.fulfil 的治理行为（来源权限、行级策略、脱敏、校验、缓存键）；需要的最小改动只限于让它能接受
  已带 origin / origin_key 的 Answer。
- 问数历史（GET /api/answers）与对话只列 origin = "ask"（在 api/ask.py 里过滤）。
- 图表规格：与问数回答相同的方式算（参照 api/ask.py 的 answer_view 如何得到 units / polarity / column_roles /
  charts），把卡片的 preference 交给 charts.recommend；kind = kpi / table 时同样返回 charts，由前端选择呈现。
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from avelis.models import Dashboard, User


def resolve_window(card: dict[str, Any], *, today: date) -> dict[str, Any]:
    """返回 intent 的副本：fixed 原样；rolling 时 end = today - lag_days，start = end - span_days + 1，
    compare_start / compare_end 按同一位移平移。纯函数。TODO(codex)"""
    raise NotImplementedError


def origin_key(dashboard: Dashboard, card: dict[str, Any], intent: dict[str, Any]) -> str:
    """看板编号、卡片编号、看板内容版本与解析后的时间窗口的 sha256 前 32 位十六进制。纯函数。TODO(codex)"""
    raise NotImplementedError


def card_data(session: Session, user: User, dashboard_id: str, card_id: str, *, force: bool = False) -> dict[str, Any]:
    """viewer 及以上（经 service.get_dashboard）。卡片不存在 → NotFound；文字卡片 → Invalid。
    读者看不到任一口径 → status = forbidden，且不返回 intent、筛选取值或来源。
    复用：force 为假时，查 asked_by = 读者、origin_key 相同、asked_at 在 settings.answer_cache_seconds 内的回答。
    口径当前版本与 pinned_versions 不同 → version_changed = True，metric_versions 列出两边。
    fulfil 失败按问数错误码返回 status = error 与 message（不抛 500）。TODO(codex)"""
    raise NotImplementedError
