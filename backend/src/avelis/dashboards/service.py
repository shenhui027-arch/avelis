"""看板定义、分享、复制、版本与“固定到看板”（ADR 0025 §1、§3）。

约定：
- 调用方（API 路由）负责提交事务；本模块只 flush。
- 角色：创建人 owner；分享给本人或本人所在业务域的 editor / viewer（取最高）；管理员 admin（可看定义，不能改）。
  看不到看板时一律 NotFound（不暴露存在与否）。
- 卡片定义存在 DashboardVersion.cards（list[dict]，字段同 api.schemas.DashboardCardOut，不含 access）。
- 每次内容变化（保存、固定、恢复）生成新版本 current_version + 1，并同步 Dashboard.title / description / updated_at。
- 审计动作：dashboard.create / dashboard.update / dashboard.pin / dashboard.restore / dashboard.copy /
  dashboard.share / dashboard.delete / dashboard.refresh_settings（object_type = "dashboard"）。
- 复用：access.domain_ids / is_admin / can_see_object、audit.record、ask.service.visible_catalog、
  analysis.service.parse_cron 与下次运行时间的算法、analysis.service 的投递目标校验（见 refresh.validate_delivery）。
- src 里不写任何具体业务词（ADR 0010）。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from avelis.models import Dashboard, User

MAX_CARDS = 30


def role_of(session: Session, user: User, dashboard: Dashboard) -> str | None:
    """owner | editor | viewer | admin | None。已删除的看板返回 None。TODO(codex)"""
    raise NotImplementedError


def get_dashboard(session: Session, user: User, dashboard_id: str, *, need: str = "viewer") -> tuple[Dashboard, str]:
    """取看板与调用者角色；need 为 viewer / editor / owner。
    不可见 → NotFound；可见但角色不够 → Forbidden。TODO(codex)"""
    raise NotImplementedError


def list_dashboards(session: Session, user: User, *, scope: str = "all") -> list[dict[str, Any]]:
    """scope：mine（本人创建）| shared（分享给本人或本人所在业务域）| all（两者合并；管理员另含全部）。
    返回 DashboardSummaryOut 形状，按 updated_at 倒序。TODO(codex)"""
    raise NotImplementedError


def dashboard_view(session: Session, user: User, dashboard: Dashboard, role: str) -> dict[str, Any]:
    """DashboardOut 形状。卡片按读者过滤：数据卡片的任一 metric_codes 读者看不到（不在 visible_catalog 里）时
    只返回 id、kind、title、width、height 与 access = forbidden。shares 与 delivery 只给 owner。TODO(codex)"""
    raise NotImplementedError


def create_dashboard(session: Session, user: User, *, title: str, description: str | None) -> Dashboard:
    """新建空看板（版本 1，cards = []）。TODO(codex)"""
    raise NotImplementedError


def update_dashboard(
    session: Session,
    user: User,
    dashboard_id: str,
    *,
    base_version: int,
    title: str,
    description: str | None,
    cards: list[dict[str, Any]],
) -> Dashboard:
    """editor 及以上。base_version != current_version → Conflict（409）。
    cards 是 DashboardCardIn 列表：按 id 合并已有卡片，只允许改标题、说明、宽高、文字、window_mode、preference；
    已有数据卡片的 source / intent / metric_codes / pinned_versions 保持不变；调用者看不到的卡片若被省略视为删除，
    带上则原样保留（只改位置）。新 id 只能是 kind = text。卡片数不超过 MAX_CARDS。TODO(codex)"""
    raise NotImplementedError


def pin_card(session: Session, user: User, dashboard_id: str, **fields: Any) -> Dashboard:
    """固定到看板（DashboardPinIn 字段）。editor 及以上；只能固定本人的来源：
    - answer：Answer.asked_by == user、origin == "ask"、status == "answered"、intent 带口径；
    - dataset：本人运行里 kind == "governed" 且 meta.intent 存在的数据集（参照 analysis/rerun.py 的校验）。
    记录 intent、metric_codes、pinned_versions（口径代码 → 当时的版本编号）、window（rolling 时按固定当天算
    span_days 与 lag_days）、preference；标题缺省取来源问题或数据集标题。追加到最新版本末尾。TODO(codex)"""
    raise NotImplementedError


def restore_version(session: Session, user: User, dashboard_id: str, version: int, *, base_version: int) -> Dashboard:
    """editor 及以上。以该版本的标题、说明、卡片生成新版本，restored_from = version。TODO(codex)"""
    raise NotImplementedError


def list_versions(session: Session, user: User, dashboard_id: str) -> list[dict[str, Any]]:
    """viewer 及以上。DashboardVersionOut 形状，按版本倒序。TODO(codex)"""
    raise NotImplementedError


def copy_dashboard(session: Session, user: User, dashboard_id: str) -> tuple[Dashboard, int]:
    """viewer 及以上。新看板属调用者，标题加“（副本）”，只复制调用者能看到的卡片，不复制分享、刷新计划与投递。
    返回（新看板，跳过的卡片数）。TODO(codex)"""
    raise NotImplementedError


def replace_shares(
    session: Session, user: User, dashboard_id: str, shares: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """owner。整体替换分享名单；user 必须是启用中的账号且不是创建人本人，domain 必须存在；
    非管理员只能分享给自己所在的业务域。返回 DashboardShareOut 列表。TODO(codex)"""
    raise NotImplementedError


def share_candidates(session: Session, user: User, *, keyword: str) -> list[dict[str, Any]]:
    """分享选择器：启用中的用户（按账号或显示名包含 keyword，最多 20 个，不含本人）与业务域（管理员全部，
    其他人只列本人所在的业务域）。DashboardShareCandidateOut 形状。TODO(codex)"""
    raise NotImplementedError


def delete_dashboard(session: Session, user: User, dashboard_id: str) -> None:
    """owner。软删除：status = deleted，删除分享行，清空刷新计划。TODO(codex)"""
    raise NotImplementedError
