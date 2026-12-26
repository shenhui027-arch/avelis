"""AG-UI style whitelisted frontend client tools for the Avelis analysis agent.

Defines 6 strictly validated client tools:
- Read-only (requires_confirmation=False):
  1. navigate_to (whitelisted in-app routes only)
  2. set_dashboard_filter
  3. focus_lineage_node
  4. open_version_diff
- Write / mutating (requires_confirmation=True, always enforced):
  5. draft_dashboard_card
  6. stage_batch_review

Pure tool definitions, validators, prompt helpers, and receipt persistence are exported
so analysis/tools.py and api/analysis.py can mount them without circular coupling.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from avelis import audit
from avelis.db import utcnow
from avelis.governance.errors import Conflict, Forbidden, Invalid, NotFound
from avelis.models import AnalysisRun, AnalysisStep, ClientActionReceipt, User

ClientToolName = Literal[
    "navigate_to",
    "set_dashboard_filter",
    "focus_lineage_node",
    "open_version_diff",
    "draft_dashboard_card",
    "stage_batch_review",
]

CLIENT_TOOL_NAMES: tuple[str, ...] = (
    "navigate_to",
    "set_dashboard_filter",
    "focus_lineage_node",
    "open_version_diff",
    "draft_dashboard_card",
    "stage_batch_review",
)

MAX_CLIENT_ACTION_META_BYTES = 4096

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATASET_REF_RE = re.compile(r"^D[1-9]\d*$")
_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._~:@!$&'()*+,;=-]+$")
_ALLOWED_ROUTE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^/$"),
    re.compile(r"^/analysis(?:/(?:runs/[A-Za-z0-9_-]+|tasks|experiences|archived))?$"),
    re.compile(r"^/chat(?:/[A-Za-z0-9_-]+)?$"),
    re.compile(r"^/dashboards(?:/[A-Za-z0-9_-]+)?$"),
    re.compile(
        r"^/catalog(?:/(?:overview|assets|health|metrics|joins|queries|interchange|domains)(?:/[A-Za-z0-9_-]+)?)?$"
    ),
    re.compile(r"^/lineage$"),
    re.compile(r"^/changes(?:/[A-Za-z0-9_-]+)?$"),
    re.compile(r"^/skills(?:/(?:market|mine|approvals))?$"),
    re.compile(r"^/settings(?:/(?:datasources|models|users|calendar|mcp|webhooks|auth|audit|system))?$"),
)


def is_allowed_app_route(path: str) -> bool:
    """Validate that a navigation target is a safe, whitelisted in-app relative URL."""
    if not isinstance(path, str):
        return False
    raw = path.strip()
    if not raw or len(raw) > 512 or not raw.startswith("/") or raw.startswith("//"):
        return False
    if any(ch in raw for ch in ("\r", "\n", "\t", "\x00", "\\")):
        return False
    parsed = urlsplit(raw)
    if parsed.scheme or parsed.netloc:
        return False
    clean_path = parsed.path
    if ".." in clean_path.split("/"):
        return False
    if not any(pattern.fullmatch(clean_path) for pattern in _ALLOWED_ROUTE_PATTERNS):
        return False
    if parsed.query:
        for pair in parsed.query.split("&"):
            key, _, val = pair.partition("=")
            if not key or not _SAFE_SEGMENT_RE.fullmatch(key):
                return False
            if val and not _SAFE_SEGMENT_RE.fullmatch(val):
                return False
    return True


class NavigateToArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=512)
    reason: str | None = Field(default=None, max_length=300)

    @field_validator("path")
    @classmethod
    def check_path(cls, value: str) -> str:
        cleaned = value.strip()
        if not is_allowed_app_route(cleaned):
            raise ValueError("navigate_to 仅允许站内白名单路由")
        return cleaned


class SetDashboardFilterArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dashboard_id: str = Field(min_length=1, max_length=128)
    start_date: str | None = Field(default=None, pattern=_ISO_DATE_RE.pattern)
    end_date: str | None = Field(default=None, pattern=_ISO_DATE_RE.pattern)
    dimension: str | None = Field(default=None, min_length=1, max_length=128)
    value: str | None = Field(default=None, min_length=1, max_length=200)
    source_card_id: str | None = Field(default=None, min_length=1, max_length=128)
    clear: bool = False
    reason: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def check_filter_fields(self):
        if (self.start_date is None) != (self.end_date is None):
            raise ValueError("start_date 与 end_date 必须同时提供")
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date 不能晚于 end_date")
        if (self.dimension is None) != (self.value is None):
            raise ValueError("dimension 与 value 必须同时提供")
        if not self.clear and not self.start_date and not self.dimension:
            raise ValueError("set_dashboard_filter 需指定日期区间、成员筛选或 clear=true")
        return self


class FocusLineageNodeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_id: str = Field(min_length=1, max_length=128)
    column: str | None = Field(default=None, min_length=1, max_length=256)
    direction: Literal["upstream", "downstream", "both"] | None = None
    depth: int | None = Field(default=None, ge=1, le=10)
    reason: str | None = Field(default=None, max_length=300)


class OpenVersionDiffArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_type: Literal["metric", "asset"]
    entity_id: str = Field(min_length=1, max_length=128)
    from_version: int | str | None = Field(default=None)
    to_version: int | str | None = Field(default=None)
    reason: str | None = Field(default=None, max_length=300)


class DraftDashboardCardArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dashboard_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=120)
    component: Literal["chart", "table", "kpi", "ranking", "compare"] = "chart"
    dataset_ref: str | None = Field(default=None, pattern=_DATASET_REF_RE.pattern)
    answer_id: str | None = Field(default=None, min_length=1, max_length=64)
    chart_kind: str | None = Field(default=None, max_length=64)
    reason: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def check_source_binding(self):
        if not self.dataset_ref and not self.answer_id:
            raise ValueError("draft_dashboard_card 必须绑定受治理 dataset_ref 或 answer_id")
        return self


class StageBatchReviewArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_type: Literal["change_set", "metric"]
    target_ids: list[str] = Field(min_length=1, max_length=50)
    action: Literal["acknowledge", "submit_review", "approve", "reject"]
    note: str | None = Field(default=None, max_length=500)
    reason: str | None = Field(default=None, max_length=300)

    @field_validator("target_ids")
    @classmethod
    def check_target_ids(cls, values: list[str]) -> list[str]:
        cleaned = [item.strip() for item in values if isinstance(item, str) and item.strip()]
        if not cleaned or len(cleaned) != len(values):
            raise ValueError("target_ids 必须是非空标识符列表")
        return list(dict.fromkeys(cleaned))


@dataclass(frozen=True)
class ClientToolSpec:
    name: ClientToolName
    read_only: bool
    requires_confirmation: bool
    summary: str
    args_model: type[BaseModel]


CLIENT_TOOL_SPECS: dict[str, ClientToolSpec] = {
    "navigate_to": ClientToolSpec(
        name="navigate_to",
        read_only=True,
        requires_confirmation=False,
        summary="跳转至站内白名单页面",
        args_model=NavigateToArgs,
    ),
    "set_dashboard_filter": ClientToolSpec(
        name="set_dashboard_filter",
        read_only=True,
        requires_confirmation=False,
        summary="同步当前看板的日期或维度成员筛选",
        args_model=SetDashboardFilterArgs,
    ),
    "focus_lineage_node": ClientToolSpec(
        name="focus_lineage_node",
        read_only=True,
        requires_confirmation=False,
        summary="在血缘画布中定位并聚焦指定资产或字段节点",
        args_model=FocusLineageNodeArgs,
    ),
    "open_version_diff": ClientToolSpec(
        name="open_version_diff",
        read_only=True,
        requires_confirmation=False,
        summary="打开指定指标或资产的版本对比视图",
        args_model=OpenVersionDiffArgs,
    ),
    "draft_dashboard_card": ClientToolSpec(
        name="draft_dashboard_card",
        read_only=False,
        requires_confirmation=True,
        summary="基于已授权数据集或回答起草看板卡片（需用户确认）",
        args_model=DraftDashboardCardArgs,
    ),
    "stage_batch_review": ClientToolSpec(
        name="stage_batch_review",
        read_only=False,
        requires_confirmation=True,
        summary="预选待复核的变更集或指标批量操作（需用户确认）",
        args_model=StageBatchReviewArgs,
    ),
}


class ProposeUiActionIn(BaseModel):
    """Input schema for the agent `propose_ui_action` tool."""

    model_config = ConfigDict(extra="forbid")

    tool: ClientToolName
    args: dict[str, Any] = Field(default_factory=dict)
    title: str | None = Field(default=None, max_length=160)
    reason: str | None = Field(default=None, max_length=300)


class ClientActionEnvelope(BaseModel):
    """Validated client action payload emitted over SSE and stored in run step output."""

    model_config = ConfigDict(extra="forbid")

    action_id: str = Field(min_length=1, max_length=64)
    tool: ClientToolName
    args: dict[str, Any]
    read_only: bool
    requires_confirmation: bool
    title: str
    reason: str | None = None
    step_seq: int | None = None
    status: Literal["pending", "applied", "rejected", "undone", "failed"] = "pending"


class ClientActionResultIn(BaseModel):
    """Receipt sent by the frontend after applying, rejecting, undoing, or failing a client tool."""

    model_config = ConfigDict(extra="forbid")

    action_id: str = Field(min_length=1, max_length=64)
    tool: ClientToolName
    status: Literal["applied", "rejected", "undone", "failed"]
    message: str | None = Field(default=None, max_length=500)
    metadata: dict[str, Any] | None = None

    @field_validator("metadata")
    @classmethod
    def check_metadata_size(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            return None
        encoded = json.dumps(value, ensure_ascii=False, default=str).encode("utf-8")
        if len(encoded) > MAX_CLIENT_ACTION_META_BYTES:
            raise ValueError(f"metadata 大小超过上限 {MAX_CLIENT_ACTION_META_BYTES} 字节")
        return value


class ClientActionResultOut(BaseModel):
    run_id: str
    action_id: str
    tool: ClientToolName
    status: Literal["applied", "rejected", "undone", "failed"]
    step_seq: int
    recorded_at: str


def validate_client_action(
    tool: str,
    args: dict[str, Any] | None,
    *,
    action_id: str | None = None,
    title: str | None = None,
    reason: str | None = None,
    step_seq: int | None = None,
) -> ClientActionEnvelope:
    """Validate a proposed frontend tool call and enforce read-only/HITL flags server-side."""
    spec = CLIENT_TOOL_SPECS.get(tool)
    if spec is None:
        raise Invalid(f"不支持的前端工具：{tool}")
    if not isinstance(args, dict):
        raise Invalid("前端工具参数必须是对象")
    try:
        validated_args = spec.args_model.model_validate(args)
    except ValidationError as exc:
        first_msg = exc.errors()[0].get("msg", "参数校验失败") if exc.errors() else "参数校验失败"
        raise Invalid(f"前端工具 {tool} 参数无效：{first_msg}") from None

    dumped_args = validated_args.model_dump(exclude_none=True)
    effective_reason = reason or dumped_args.get("reason")
    return ClientActionEnvelope(
        action_id=(action_id or f"act_{uuid.uuid4().hex[:12]}"),
        tool=spec.name,
        args=dumped_args,
        read_only=spec.read_only,
        requires_confirmation=spec.requires_confirmation,
        title=(title or spec.summary).strip()[:160],
        reason=str(effective_reason)[:300] if effective_reason else None,
        step_seq=step_seq,
        status="pending",
    )


def propose_ui_action_tool_schema() -> dict[str, Any]:
    """Return JSON Schema for mounting `propose_ui_action` into analysis/tools.py."""
    return {
        "name": "propose_ui_action",
        "description": (
            "向当前宿主界面提议执行一个受治理的白名单前端协同动作。"
            "只读导航/筛选动作默认由用户一键应用；写操作（起草看板卡片、预选批量复核）强制需要人工确认，绝不静默写入。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "tool": {
                    "type": "string",
                    "enum": list(CLIENT_TOOL_NAMES),
                    "description": "白名单前端工具名称",
                },
                "args": {
                    "type": "object",
                    "description": "对应工具的结构化参数对象（严禁传入任意外部 URL 或未授权数值）",
                },
                "title": {"type": "string", "maxLength": 160, "description": "展示给用户的动作标题"},
                "reason": {"type": "string", "maxLength": 300, "description": "向用户说明为何建议该界面动作"},
            },
            "required": ["tool", "args"],
            "additionalProperties": False,
        },
    }


def render_client_tools_prompt() -> str:
    """Concise system prompt guide for `@skill-router-builder` to inject into analysis/agent.py."""
    lines = [
        "当用户通过全局助手抽屉携带当前页面上下文（host_state）提问，且需要协同定位或界面操作时，"
        "可调用 `propose_ui_action`：",
    ]
    for spec in CLIENT_TOOL_SPECS.values():
        mode = "只读协同" if spec.read_only else "需人工确认"
        lines.append(f"- `{spec.name}`（{mode}）：{spec.summary}")
    lines.append("约束：仅使用白名单工具与站内路由；写操作必须交由用户确认，严禁假定已自动生效。")
    return "\n".join(lines)


def extract_client_action_from_step(step: dict[str, Any]) -> dict[str, Any] | None:
    """Extract a validated client_action dict from a completed analysis step, if present."""
    if step.get("tool") != "propose_ui_action" or step.get("status") != "ok":
        return None
    output = step.get("output")
    if not isinstance(output, dict):
        return None
    raw = output.get("client_action")
    if not isinstance(raw, dict) or not isinstance(raw.get("action_id"), str) or not raw["action_id"]:
        return None
    tool = raw.get("tool")
    if not isinstance(tool, str) or tool not in CLIENT_TOOL_SPECS:
        return None
    try:
        envelope = validate_client_action(
            tool,
            raw.get("args") if isinstance(raw.get("args"), dict) else {},
            action_id=raw["action_id"],
            title=str(raw["title"]) if raw.get("title") else None,
            reason=str(raw["reason"]) if raw.get("reason") else None,
            step_seq=step.get("seq") if isinstance(step.get("seq"), int) else None,
        )
    except (Invalid, ValidationError):
        return None
    if raw.get("status") in ("applied", "undone", "rejected", "failed"):
        envelope.status = raw["status"]
    return envelope.model_dump(exclude_none=True)


def action_receipts(session: Session, run_id: str, steps: list[AnalysisStep]) -> dict[str, ClientActionReceipt]:
    """Read pre-0043 step receipts without rewriting historical steps or renumbering them."""
    if not any(step.tool == "propose_ui_action" for step in steps):
        return {}
    receipts: dict[str, ClientActionReceipt] = {}
    for step in steps:
        if step.tool != "client_action_result":
            continue
        result = step.output or {}
        action_id, tool, status = result.get("action_id"), result.get("tool"), result.get("status")
        if (
            isinstance(action_id, str)
            and tool in CLIENT_TOOL_NAMES
            and status in ("applied", "undone", "rejected", "failed")
        ):
            receipts[action_id] = ClientActionReceipt(
                run_id=run_id,
                action_id=action_id,
                tool=tool,
                status=status,
                step_seq=step.seq,
                recorded_at=step.created_at,
            )
    stmt = (
        select(ClientActionReceipt)
        .where(ClientActionReceipt.run_id == run_id)
        .execution_options(populate_existing=True)
    )
    receipts.update((row.action_id, row) for row in session.scalars(stmt))
    return receipts


def record_client_action_result(
    session: Session,
    user: User,
    run_id: str,
    payload: ClientActionResultIn,
) -> dict[str, Any]:
    """Serialize acknowledgements per run. step_seq refers to the original proposal."""
    from avelis.analysis import service as analysis_service

    run = analysis_service.visible_run(session, user, run_id)
    if run.user_id != user.id:
        raise Forbidden("只有分析发起人可以提交界面动作回执")

    # The run lock also covers the first acknowledgement, when there is no receipt row to lock.
    locked = session.scalar(
        select(AnalysisRun.id).where(AnalysisRun.id == run_id, AnalysisRun.user_id == user.id).with_for_update()
    )
    if locked is None:
        raise NotFound("分析不存在或不属于当前用户")
    steps = list(
        session.scalars(
            select(AnalysisStep)
            .where(
                AnalysisStep.run_id == run_id,
                AnalysisStep.tool.in_(("propose_ui_action", "client_action_result")),
            )
            .order_by(AnalysisStep.seq)
        )
    )
    proposal = next(
        (
            step
            for step in steps
            if step.tool == "propose_ui_action"
            and step.status == "ok"
            and isinstance((step.output or {}).get("client_action"), dict)
            and step.output["client_action"].get("action_id") == payload.action_id
            and step.output["client_action"].get("tool") == payload.tool
        ),
        None,
    )
    if proposal is None:
        raise Invalid("没有与回执匹配的界面动作")
    prior = action_receipts(session, run_id, steps).get(payload.action_id)
    if prior is not None and prior.tool != payload.tool:
        raise Conflict("界面动作与已有回执不一致")
    if prior is not None and prior.status == payload.status:
        recorded_at = prior.recorded_at
    else:
        if not (
            prior is None
            and payload.status != "undone"
            or prior is not None
            and prior.status == "applied"
            and payload.status == "undone"
        ):
            raise Conflict("该界面动作已处理或无法撤销")
        recorded_at = utcnow()
        session.merge(
            ClientActionReceipt(
                run_id=run_id,
                action_id=payload.action_id,
                step_seq=proposal.seq,
                tool=payload.tool,
                status=payload.status,
                recorded_at=recorded_at,
            )
        )
        audit.record(
            session,
            user,
            "analysis.client_action",
            "analysis_run",
            run_id,
            action_id=payload.action_id,
            tool=payload.tool,
            status=payload.status,
            requires_confirmation=CLIENT_TOOL_SPECS[payload.tool].requires_confirmation,
            step_seq=proposal.seq,
        )
        session.flush()

    return ClientActionResultOut(
        run_id=run_id,
        action_id=payload.action_id,
        tool=payload.tool,
        status=payload.status,
        step_seq=proposal.seq,
        recorded_at=recorded_at.replace(tzinfo=None).isoformat(),
    ).model_dump()
