"""定时刷新与投递（ADR 0025 §4、§5）。

- 调度：schedule_due() 由 worker 的调度循环调用（与 analysis.service.schedule_due 并列，接入 jobs.py 的同一处），
  到期的看板入队 job kind = "dashboard_refresh"，payload {"dashboard_id", "trigger": "schedule"}；手动刷新入队
  trigger = "manual"。同一看板已有排队或运行中的刷新时不重复入队。下次时间按 analysis.service 的 cron 算法。
- 执行：以创建人身份；创建人不存在或被停用 → 清空 next_refresh_at、写 paused_reason，不刷新。
  逐张数据卡片：先 cache.invalidate_tag(f"metric_version:{当前版本编号}")，再 data.card_data(..., force=True)；
  记录 refresh_state[card_id] = {status, error_code, row_count, refreshed_at}；整体 succeeded / partial / failed。
- 事件：audit.record(..., "dashboard.refreshed", "dashboard", id, status=, trigger=, cards_total=, cards_failed=,
  link=, delivery_targets=dashboard.delivery.webhook_ids)；在 events/__init__.py 里登记 DASHBOARD_REFRESHED，
  outcome 与 error（DASHBOARD_REFRESH_PARTIAL / DASHBOARD_REFRESH_FAILED）照 analysis.report_ready 的做法，
  外部 detail 只放 dashboard_id、status、trigger、cards_total、cards_failed、link、job_id。
- 站内通知：partial / failed 时给创建人发一条（analysis.service._notify 的同一机制），成功不发。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from avelis.models import User


def schedule_due() -> list[str]:
    """入队到期看板的刷新，返回 job id 列表。TODO(codex)"""
    raise NotImplementedError


def request_refresh(session: Session, user: User, dashboard_id: str) -> str:
    """手动刷新：editor 及以上，入队并返回 job id；已有排队或运行中的刷新时返回那一个。TODO(codex)"""
    raise NotImplementedError


def run_refresh(session: Session, dashboard_id: str, *, trigger: str, job_id: str | None) -> dict[str, Any]:
    """worker 执行一次刷新，返回 {"status", "cards_total", "cards_failed"}。TODO(codex)"""
    raise NotImplementedError


def update_settings(
    session: Session, user: User, dashboard_id: str, *, refresh_cron: str | None, delivery: dict[str, Any] | None
) -> None:
    """owner。校验 cron（analysis.service.parse_cron）并算 next_refresh_at；delivery 只能选启用中、
    可供选择且订阅了 dashboard.refreshed 的订阅（与 analysis.service._validate_delivery 同一套，按事件过滤）。
    审计 dashboard.refresh_settings。TODO(codex)"""
    raise NotImplementedError
