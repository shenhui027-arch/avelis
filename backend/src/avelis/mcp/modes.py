"""MCP 两种模式的开关（ADR 0023）：存 app_setting，缺省都开启；管理员修改写审计。"""

from __future__ import annotations

from typing import Literal

from sqlalchemy.orm import Session

from avelis import audit
from avelis.governance import access
from avelis.governance.errors import Invalid
from avelis.models import AppSetting, User

MODES_KEY = "mcp_modes"
Mode = Literal["context", "delegation"]
MODES: tuple[Mode, ...] = ("context", "delegation")
DEFAULTS: dict[str, bool] = {"context": True, "delegation": True}

# 工具 → 所属模式。新增工具必须登记在这里，server 据此过滤 tools/list 并拦截调用。
TOOL_MODES: dict[str, Mode] = {
    "search_metrics": "context",
    "get_metric": "context",
    "ask_metric": "context",
    "lineage_neighbors": "context",
    "list_changes": "context",
    "search_assets": "context",
    "get_asset": "context",
    "search_verified_queries": "context",
    "search_experiences": "context",
    "query_data": "context",
    "list_dashboards": "context",
    "get_dashboard": "context",
    "create_dashboard": "context",
    "add_dashboard_card": "context",
    "update_dashboard": "context",
    "start_analysis": "delegation",
    "get_analysis": "delegation",
    "answer_analysis": "delegation",
    "cancel_analysis": "delegation",
}

# 显式标记写工具（MCP 工具注解 readOnlyHint）。
WRITE_TOOLS = frozenset(
    {
        "start_analysis",
        "answer_analysis",
        "cancel_analysis",
        "create_dashboard",
        "add_dashboard_card",
        "update_dashboard",
    }
)


def load(session: Session) -> dict[str, bool]:
    """当前开关；缺键或值不是布尔时取缺省值，库里多余的键忽略。"""
    row = session.get(AppSetting, MODES_KEY)
    stored = row.value if row is not None and isinstance(row.value, dict) else {}
    return {mode: stored[mode] if isinstance(stored.get(mode), bool) else DEFAULTS[mode] for mode in MODES}


def enabled_tools(session: Session) -> set[str]:
    modes = load(session)
    return {name for name, mode in TOOL_MODES.items() if modes[mode]}


def tool_enabled(session: Session, name: str) -> bool:
    mode = TOOL_MODES.get(name)
    return mode is not None and load(session)[mode]


def update(session: Session, actor: User, changes: dict[str, bool]) -> dict[str, bool]:
    """只改传入的模式；仅管理员。未知模式或非布尔值拒绝。调用方提交事务。"""
    access.require_role(session, actor, "admin")
    unknown = set(changes) - set(MODES)
    if unknown:
        raise Invalid("未知的 MCP 模式")
    if any(not isinstance(value, bool) for value in changes.values()):
        raise Invalid("MCP 模式开关必须是布尔值")
    before = load(session)
    after = {**before, **changes}
    row = session.get(AppSetting, MODES_KEY)
    if row is None:
        session.add(AppSetting(key=MODES_KEY, value=after, updated_by=actor.id))
    else:
        row.value, row.updated_by = after, actor.id
    session.flush()
    audit.record(session, actor, "mcp.settings.update", "app_setting", MODES_KEY, before=before, after=after)
    return after
