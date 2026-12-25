"""指标口径、关联路径、变更集、影响与复核。所有状态转换都在后端检查权限并记录真实操作者。"""

from __future__ import annotations

from collections import Counter
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import Text, and_, cast, func, or_, select
from sqlalchemy.orm import Session, aliased

from avelis import events
from avelis.api import schemas as S
from avelis.api.catalog import qualified
from avelis.api.deps import current_user, get_session
from avelis.governance import access, card_impacts, changes, joins, metrics, vqr
from avelis.history.records import attribution_view
from avelis.i18n import gettext
from avelis.models import (
    Asset,
    ChangeEvent,
    ChangeSet,
    Impact,
    JoinPath,
    JoinPathApproval,
    Metric,
    MetricVersion,
    MetricVersionTransition,
    ReviewTask,
    User,
)

router = APIRouter(prefix="/api", tags=["口径与变更"])


# --- 指标 -------------------------------------------------------------------------


class MetricCreate(BaseModel):
    code: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_]+$")
    name: str = Field(min_length=1, max_length=128)
    domain_id: str
    owner_id: str | None = None
    aliases: list[str] = Field(default_factory=list)
    ai_context: metrics.MetricAIContext | None = None


class Dimension(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    column: str = Field(min_length=1, max_length=255)
    label: str | None = None


class JoinStep(BaseModel):
    alias: str = Field(min_length=1, max_length=32)
    join_path_id: str
    from_: str = Field(default="b", alias="from")
    pre_aggregate: bool = False

    def as_spec(self) -> dict[str, Any]:
        return {
            "alias": self.alias,
            "join_path_id": self.join_path_id,
            "from": self.from_,
            "pre_aggregate": self.pre_aggregate,
        }


class VersionSpec(BaseModel):
    """基础指标：base_asset_id、expression（聚合表达式）、time_column 必填。
    派生指标：kind="derived"，expression 为引用其他指标编码的公式（如 metric_a / metric_b），其余不填。"""

    kind: str = Field(default="base", pattern=r"^(base|derived)$")
    description: str = Field(min_length=1)
    base_asset_id: str | None = None
    expression: str = Field(min_length=1)
    time_column: str = ""
    timezone: str | None = None
    time_format: Literal["yyyymmdd", "yyyy-mm-dd", "yyyymm"] | None = None
    data_grain: Literal["day", "week", "month", "quarter", "year"] = "day"
    time_aggregation: Literal["sum", "last", "avg"] = "sum"
    value_kind: Literal["level", "ratio", "count"] | None = None
    polarity: Literal["up_good", "down_good"] | None = None
    filters: str | None = None
    dimensions: list[Dimension] = Field(default_factory=list)
    joins: list[JoinStep] = Field(default_factory=list)
    grain: list[str] = Field(default_factory=list)
    dedupe_basis: str | None = None
    unit: str | None = Field(default=None, max_length=16, description="单位，如 元、单、人；比率类可不填")
    unit_scale: int = Field(default=1, ge=1, description="列本身的倍数：列已是“万元”时为 10000")
    material_change_ratio: float | None = Field(
        default=None, gt=0, lt=1, description="变化显著性阈值（相对对比期）：为空时用系统默认 1%"
    )

    @model_validator(mode="after")
    def _base_fields(self) -> "VersionSpec":
        if self.kind == "base" and (not self.base_asset_id or not self.time_column):
            raise ValueError(gettext("基础指标需要 base_asset_id 与 time_column"))
        return self

    def as_spec(self) -> dict[str, Any]:
        data = self.model_dump(exclude={"dimensions", "joins"})
        data["dimensions"] = [d.model_dump() for d in self.dimensions]
        data["joins"] = [j.as_spec() for j in self.joins]
        return data


class Note(BaseModel):
    note: str | None = None


def metric_view(session: Session, metric: Metric) -> dict:
    versions = session.scalars(
        select(MetricVersion).where(MetricVersion.metric_id == metric.id).order_by(MetricVersion.version_no.desc())
    )
    owner = session.get(User, metric.owner_id)
    return {
        "id": metric.id,
        "code": metric.code,
        "name": metric.name,
        "aliases": metric.aliases,
        "ai_context": metrics.metric_ai_context(metric),
        "domain_id": metric.domain_id,
        "owner": {"id": owner.id, "display_name": owner.display_name},
        "versions": [
            {
                "id": v.id,
                "version_no": v.version_no,
                "status": v.status,
                "status_reason": v.status_reason,
                "unit": v.unit,
                "published_at": v.published_at.isoformat() if v.published_at else None,
            }
            for v in versions
        ],
    }


def version_view(session: Session, version: MetricVersion) -> dict:
    data = metrics.describe_version(session, version)
    data["transitions"] = [
        {"from": t.from_status, "to": t.to_status, "actor_id": t.actor_id, "reason": t.reason, "at": t.at.isoformat()}
        for t in session.scalars(
            select(MetricVersionTransition)
            .where(MetricVersionTransition.metric_version_id == version.id)
            .order_by(MetricVersionTransition.at)
        )
    ]
    data["impacts"] = [
        impact_view(i)
        for i in session.scalars(
            select(Impact).where(Impact.object_type == "metric_version", Impact.object_id == version.id)
        )
    ]
    data["drift"] = metrics.dependency_drift(session, version) if version.dependency_fingerprint else []
    return data


def _visible_metric(session: Session, user: User, metric_id: str) -> Metric:
    metric = metrics.metric_or_404(session, metric_id)
    if metric.domain_id not in access.domain_ids(session, user):
        raise HTTPException(404, "指标不存在或无权访问")
    return metric


def _metric_list_keyword_clause(session: Session, q: str):
    """别名按解码后的 JSON 元素匹配，避免转义和 JSON 结构成为搜索词。"""
    postgres = session.get_bind().dialect.name == "postgresql"
    aliases = (
        func.jsonb_array_elements_text(Metric.aliases).table_valued("value").render_derived()
        if postgres
        else func.json_each(Metric.aliases).table_valued("value")
    )
    needle = q.lower()
    alias_match = (
        select(1).select_from(aliases).where(func.lower(aliases.c.value).contains(needle, autoescape=True)).exists()
    )
    # JSON 序列化会转义引号、反斜线和控制字符。其余词可先用三元组索引缩小范围，再核实数组元素。
    if postgres and needle.isprintable() and not any(ch in needle for ch in ('"', "\\")):
        alias_match = and_(func.lower(cast(Metric.aliases, Text)).contains(needle, autoescape=True), alias_match)
    return or_(
        *(func.lower(c).contains(needle, autoescape=True) for c in (Metric.code, Metric.name)),
        alias_match,
    )


@router.get("/metrics", response_model=list[S.MetricOut])
def list_metrics(
    q: str | None = None,
    domain_id: str | None = None,
    limit: int | None = Query(None, ge=1, le=500),
    offset: int = Query(0, ge=0),
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> list[dict]:
    stmt = (
        select(Metric, User)
        .join(User, User.id == Metric.owner_id)
        .where(access.domain_visibility_clause(session, user, Metric.domain_id))
        .order_by(Metric.code, Metric.id)
        .offset(offset)
    )
    if domain_id:
        stmt = stmt.where(Metric.domain_id == domain_id)
    if q:
        stmt = stmt.where(_metric_list_keyword_clause(session, q))
    if limit is not None:
        stmt = stmt.limit(limit)
    rows = list(session.execute(stmt))
    versions: dict[str, list[dict]] = {m.id: [] for m, _ in rows}
    if versions:
        for metric_id, version_id, number, status, reason, unit, published_at in session.execute(
            select(
                MetricVersion.metric_id,
                MetricVersion.id,
                MetricVersion.version_no,
                MetricVersion.status,
                MetricVersion.status_reason,
                MetricVersion.unit,
                MetricVersion.published_at,
            )
            .where(MetricVersion.metric_id.in_(versions))
            .order_by(MetricVersion.metric_id, MetricVersion.version_no.desc(), MetricVersion.id)
        ):
            versions[metric_id].append(
                {
                    "id": version_id,
                    "version_no": number,
                    "status": status,
                    "status_reason": reason,
                    "unit": unit,
                    "published_at": published_at.isoformat() if published_at else None,
                }
            )
    return [
        {
            "id": metric.id,
            "code": metric.code,
            "name": metric.name,
            "aliases": metric.aliases,
            "ai_context": metrics.metric_ai_context(metric),
            "domain_id": metric.domain_id,
            "owner": {"id": owner.id, "display_name": owner.display_name},
            "versions": versions[metric.id],
        }
        for metric, owner in rows
    ]


@router.post("/metrics", status_code=201, response_model=S.MetricOut)
def create_metric(body: MetricCreate, user: User = Depends(current_user), session: Session = Depends(get_session)):
    m = metrics.create_metric(
        session,
        user,
        code=body.code,
        name=body.name,
        domain_id=body.domain_id,
        owner_id=body.owner_id,
        aliases=body.aliases,
        ai_context=body.ai_context.model_dump() if body.ai_context is not None else None,
    )
    return metric_view(session, m)


@router.get("/metrics/{metric_id}", response_model=S.MetricOut)
def get_metric(metric_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    return metric_view(session, _visible_metric(session, user, metric_id))


@router.put("/metrics/{metric_id}/ai-context", response_model=S.MetricOut)
def update_metric_ai_context(
    metric_id: str,
    body: metrics.MetricAIContext,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    metric = _visible_metric(session, user, metric_id)
    return metric_view(session, metrics.update_ai_context(session, user, metric, body.model_dump()))


@router.post("/metrics/{metric_id}/versions", status_code=201, response_model=S.MetricVersionOut)
def create_version(
    metric_id: str, body: VersionSpec, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    metric = _visible_metric(session, user, metric_id)
    return version_view(session, metrics.create_version(session, user, metric, body.as_spec()))


def _visible_version(session: Session, user: User, version_id: str) -> MetricVersion:
    version = metrics.version_or_404(session, version_id)
    _visible_metric(session, user, version.metric_id)
    return version


@router.get("/metric-versions/{version_id}", response_model=S.MetricVersionOut)
def get_version(version_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)):
    return version_view(session, _visible_version(session, user, version_id))


@router.put("/metric-versions/{version_id}", response_model=S.MetricVersionOut)
def update_version(
    version_id: str, body: VersionSpec, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    version = _visible_version(session, user, version_id)
    return version_view(session, metrics.update_draft(session, user, version, body.as_spec()))


@router.post("/metric-versions/{version_id}/check", response_model=S.PublishCheckOut)
def check_version(version_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)):
    """发布前检查（不改变状态）。"""
    return metrics.public_publish_check(
        metrics.publish_check(session, _visible_version(session, user, version_id), user)
    )


@router.post("/metric-versions/{version_id}/submit", response_model=S.MetricVersionOut)
def submit_version(version_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)):
    with events.failure_guard("metric_version.submitted", user, "metric_version", version_id, session=session):
        version = _visible_version(session, user, version_id)
        try:
            metrics.submit(session, user, version)
        except metrics.Conflict:
            session.commit()  # 保留现有的检查结果与 submit_blocked 审计；失败事件另行提交
            raise
        result = version_view(session, version)
        session.commit()
        return result


@router.post("/metric-versions/{version_id}/approve", response_model=S.MetricVersionOut)
def approve_version(
    version_id: str, body: Note, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    with events.failure_guard("metric_version.published", user, "metric_version", version_id, session=session):
        version = _visible_version(session, user, version_id)
        result = version_view(session, metrics.approve(session, user, version, body.note))
        session.commit()
        return result


@router.post("/metric-versions/{version_id}/reject", response_model=S.MetricVersionOut)
def reject_version(
    version_id: str, body: Note, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    with events.failure_guard("metric_version.rejected", user, "metric_version", version_id, session=session):
        if not body.note:
            raise HTTPException(422, "驳回必须填写理由")
        version = _visible_version(session, user, version_id)
        result = version_view(session, metrics.reject(session, user, version, body.note))
        session.commit()
        return result


@router.post("/metric-versions/{version_id}/archive", response_model=S.MetricVersionOut)
def archive_version(
    version_id: str, body: Note, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    version = _visible_version(session, user, version_id)
    return version_view(session, metrics.archive(session, user, version, body.note or "归档"))


# --- 关联路径 ---------------------------------------------------------------------


class JoinPathCreate(BaseModel):
    code: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_]+$")
    name: str = Field(min_length=1, max_length=128)
    left_asset_id: str
    left_columns: list[str] = Field(min_length=1)
    right_asset_id: str
    right_columns: list[str] = Field(min_length=1)


class Decision(BaseModel):
    domain_id: str
    decision: str = Field(pattern=r"^(approved|rejected)$")
    note: str | None = None


def join_path_view(session: Session, path: JoinPath) -> dict:
    left, right = session.get(Asset, path.left_asset_id), session.get(Asset, path.right_asset_id)
    creator = session.get(User, path.created_by)
    approvals = session.scalars(select(JoinPathApproval).where(JoinPathApproval.join_path_id == path.id))
    try:
        required = joins.required_domains(session, path)
    except metrics.Conflict as exc:
        required = [exc.message]
    return {
        "id": path.id,
        "code": path.code,
        "name": path.name,
        "status": path.status,
        "source": path.source,
        "created_by": creator.display_name if creator else None,
        "left": {"asset_id": left.id, "qualified": qualified(left), "columns": path.left_columns},
        "right": {"asset_id": right.id, "qualified": qualified(right), "columns": path.right_columns},
        "cardinality": path.cardinality,
        "cardinality_basis": path.cardinality_basis,
        "required_domains": required,
        "approvals": [
            {
                "domain_id": a.domain_id,
                "user_id": a.user_id,
                "decision": a.decision,
                "note": a.note,
                "at": a.at.isoformat(),
            }
            for a in approvals
        ],
    }


@router.get("/join-paths", response_model=list[S.JoinPathOut])
def list_join_paths(
    q: str | None = None,
    domain_id: str | None = None,
    limit: int | None = Query(None, ge=1, le=500),
    offset: int = Query(0, ge=0),
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> list[dict]:
    left, right, creator = aliased(Asset), aliased(Asset), aliased(User)
    stmt = (
        select(JoinPath, left, right, creator)
        .join(left, left.id == JoinPath.left_asset_id)
        .join(right, right.id == JoinPath.right_asset_id)
        .outerjoin(creator, creator.id == JoinPath.created_by)
        .where(
            access.asset_visibility_clause(session, user, left), access.asset_visibility_clause(session, user, right)
        )
        .order_by(JoinPath.code, JoinPath.id)
        .offset(offset)
    )
    if domain_id:
        stmt = stmt.where(or_(left.domain_id == domain_id, right.domain_id == domain_id))
    if q:
        stmt = stmt.where(
            or_(*(func.lower(c).contains(q.lower(), autoescape=True) for c in (JoinPath.code, JoinPath.name)))
        )
    if limit is not None:
        stmt = stmt.limit(limit)
    rows = list(session.execute(stmt))
    approvals: dict[str, list[dict]] = {p.id: [] for p, *_ in rows}
    if approvals:
        for approval in session.scalars(
            select(JoinPathApproval)
            .where(JoinPathApproval.join_path_id.in_(approvals))
            .order_by(JoinPathApproval.domain_id, JoinPathApproval.id)
        ):
            approvals[approval.join_path_id].append(
                {
                    "domain_id": approval.domain_id,
                    "user_id": approval.user_id,
                    "decision": approval.decision,
                    "note": approval.note,
                    "at": approval.at.isoformat(),
                }
            )
    result = []
    for path, left_asset, right_asset, actor in rows:
        try:
            required = joins.required_domains(session, path)
        except metrics.Conflict as exc:
            required = [exc.message]
        result.append(
            {
                "id": path.id,
                "code": path.code,
                "name": path.name,
                "status": path.status,
                "source": path.source,
                "created_by": actor.display_name if actor else None,
                "left": {"asset_id": left_asset.id, "qualified": qualified(left_asset), "columns": path.left_columns},
                "right": {
                    "asset_id": right_asset.id,
                    "qualified": qualified(right_asset),
                    "columns": path.right_columns,
                },
                "cardinality": path.cardinality,
                "cardinality_basis": path.cardinality_basis,
                "required_domains": required,
                "approvals": approvals[path.id],
            }
        )
    return result


@router.post("/join-paths", status_code=201, response_model=S.JoinPathOut)
def create_join_path(
    body: JoinPathCreate, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    path = joins.create(session, user, **body.model_dump())
    return join_path_view(session, path)


@router.post("/join-paths/{path_id}/decisions", response_model=S.JoinPathOut)
def decide_join_path(
    path_id: str, body: Decision, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    if body.decision != "approved":
        path = joins.path_or_404(session, path_id)
        return join_path_view(session, joins.decide(session, user, path, body.domain_id, body.decision, body.note))
    with events.failure_guard("join_path.approved", user, "join_path", path_id, session=session):
        path = joins.path_or_404(session, path_id)
        result = join_path_view(session, joins.decide(session, user, path, body.domain_id, body.decision, body.note))
        session.commit()
        return result


# --- 变更、影响、复核 ---------------------------------------------------------------


def impact_view(i: Impact) -> dict:
    return {
        "id": i.id,
        "change_set_id": i.change_set_id,
        "object_type": i.object_type,
        "object_id": i.object_id,
        "level": i.level,
        "reason": i.reason,
        # 采集时的传播边与跨批次复核引用只供服务端按当前权限投影。
        "path": [{k: v for k, v in step.items() if k not in ("sources", "task_id")} for step in i.path],
        "created_at": i.created_at.isoformat(),
    }


def task_view(session: Session, t: ReviewTask) -> dict:
    target: dict[str, Any] = {"type": t.object_type, "id": t.object_id}
    if t.object_type == "metric_version":
        v = session.get(MetricVersion, t.object_id)
        m = session.get(Metric, v.metric_id)
        target.update({"metric_code": m.code, "metric_name": m.name, "version_no": v.version_no, "status": v.status})
    return {
        "id": t.id,
        "change_set_id": t.change_set_id,
        "target": target,
        "assignee_id": t.assignee_id,
        "status": t.status,
        "resolution": t.resolution,
        "note": t.note,
        "resolved_by": t.resolved_by,
        "linked_metric_version_id": t.linked_metric_version_id,
        "created_at": t.created_at.isoformat(),
        "resolved_at": t.resolved_at.isoformat() if t.resolved_at else None,
    }


def change_set_view(session: Session, cs: ChangeSet, full: bool, user: User | None = None) -> dict:
    data = {
        "id": cs.id,
        "run_id": cs.run_id,
        "datasource_id": cs.datasource_id,
        "status": cs.status,
        "summary": cs.summary,
        "created_at": cs.created_at.isoformat(),
        "effective_window": {
            "after": cs.window_start.isoformat() if cs.window_start else None,
            "before": cs.window_end.isoformat(),
            "note": gettext("变化发生在上次成功采集之后、本次采集之前；更精确的时间无法确认"),
        },
    }
    if cs.summary and "ddl_audit" in cs.summary:
        data["summary"] = {**cs.summary, "ddl_audit": attribution_view(cs.summary["ddl_audit"])}
    if full:
        names = {}
        events = list(session.scalars(select(ChangeEvent).where(ChangeEvent.change_set_id == cs.id)))
        if user is not None:  # 只展示当前用户可见对象的事件、影响与任务
            allowed = access.domain_ids(session, user)
            events = [
                e
                for e in events
                if e.asset_id
                and access.can_see_object(session, user, "asset", e.asset_id, allowed)
                or (e.asset_id is None and access.is_admin(session, user))
            ]
        for e in events:
            if e.asset_id and e.asset_id not in names:
                a = session.get(Asset, e.asset_id)
                names[e.asset_id] = qualified(a) if a else None
        data["events"] = [
            {
                "id": e.id,
                "kind": e.kind,
                "asset_id": e.asset_id,
                "asset": names.get(e.asset_id),
                "column": e.column_name,
                "before": e.before,
                "after": e.after,
                "actor_db_user": e.actor_db_user,
                "attribution_status": e.attribution_status,
                "attribution": attribution_view(e.attribution),
            }
            for e in events
        ]
        data["impacts"] = []
        referenced = set()
        redacted = set()
        for impact in session.scalars(select(Impact).where(Impact.change_set_id == cs.id)):
            if user and not access.can_see_object(session, user, impact.object_type, impact.object_id, allowed):
                continue
            view = impact_view(impact)
            if user and any(
                (step.get("asset_id") and not access.can_see_object(session, user, "asset", step["asset_id"], allowed))
                or (
                    step.get("version_id")
                    and not access.can_see_object(session, user, "metric_version", step["version_id"], allowed)
                )
                for step in impact.path
            ):
                view.update(path=[], reason=gettext("你已没有该数据的访问权限"))
                redacted.add((impact.object_type, impact.object_id))
            data["impacts"].append(view)
            referenced.update(h["task_id"] for h in impact.path if h.get("task_id"))
        data["tasks"] = []
        # 连续采集共用的复核可能来自另一批次。该批次不可见时不附带原始说明或编号。
        if referenced and user and not access.is_admin(session, user):
            referenced = set(
                session.scalars(
                    select(ReviewTask.id)
                    .join(ChangeSet, ChangeSet.id == ReviewTask.change_set_id)
                    .where(ReviewTask.id.in_(referenced), card_impacts.visible_events(session, user))
                )
            )
        for task in session.scalars(
            select(ReviewTask).where(or_(ReviewTask.change_set_id == cs.id, ReviewTask.id.in_(referenced)))
        ):
            if (
                user
                and task.assignee_id != user.id
                and not access.can_see_object(session, user, task.object_type, task.object_id, allowed)
            ):
                continue
            row = task_view(session, task)
            if (task.object_type, task.object_id) in redacted:
                row["note"] = None
            data["tasks"].append(row)
        if user and not access.is_admin(session, user):
            data["summary"] = {**Counter(f"event:{e.kind}" for e in events), "impacts": len(data["impacts"])}
    return data


@router.get("/change-sets", response_model=list[S.ChangeSetOut])
def list_change_sets(
    status: str | None = None, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> list[dict]:
    stmt = select(ChangeSet).order_by(ChangeSet.created_at.desc()).limit(100)
    admin = access.is_admin(session, user)
    if not admin:
        stmt = stmt.where(card_impacts.visible_events(session, user))
    if status:
        stmt = stmt.where(ChangeSet.status == status)
    out = []
    for cs in session.scalars(stmt):
        row = change_set_view(session, cs, full=not admin, user=user)
        out.append({k: v for k, v in row.items() if k not in ("events", "impacts", "tasks")})
    return out


class AffectedVqrOut(BaseModel):
    id: str
    title: str
    question: str
    domain_id: str
    status: str
    metric_codes: list[str]
    match_reason: Literal["metric_code", "asset_reference"]
    matched_values: list[str]


class ChangeSetDetailOut(S.ChangeSetOut):
    verified_queries: list[AffectedVqrOut] = Field(default_factory=list)


class MetricVersionDiffOut(BaseModel):
    metric_id: str
    metric_code: str
    metric_name: str
    has_previous: bool
    from_version: dict[str, Any] | None = None
    to_version: dict[str, Any]
    changed_fields: list[str]
    fields: list[dict[str, Any]]
    dimensions: dict[str, Any]
    joins: dict[str, Any]
    components: dict[str, Any]


class GovernanceOverviewOut(BaseModel):
    scope_domain_id: str | None = None
    health_score: dict[str, float | None]
    domains: list[dict[str, Any]]
    metadata: dict[str, Any]
    lineage: dict[str, Any]
    semantic: dict[str, Any]
    changes: dict[str, Any]
    security: dict[str, Any]
    top_issues: list[dict[str, Any]]


class MetricsBatchIn(BaseModel):
    action: Literal["submit", "archive", "assign_domain"]
    metric_ids: list[str] = Field(default_factory=list)
    version_ids: list[str] = Field(default_factory=list)
    domain_id: str | None = None
    reason: str | None = None


class BatchResultItem(BaseModel):
    id: str
    ok: bool
    status: str | None = None
    error: str | None = None


class MetricsBatchOut(BaseModel):
    action: str
    total: int
    succeeded: int
    failed: int
    results: list[BatchResultItem]


class ChangeSetAckBatchIn(BaseModel):
    change_set_ids: list[str] = Field(default_factory=list)
    note: str | None = None


class ChangeSetAckBatchOut(BaseModel):
    total: int
    succeeded: int
    failed: int
    results: list[BatchResultItem]


@router.get("/governance/overview", response_model=GovernanceOverviewOut)
def governance_overview(
    domain_id: str | None = None,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    """全局治理总览与健康度评分（按当前用户可见范围汇总元数据/血缘/语义/变更/安全）。"""
    from avelis.governance.overview import build_overview

    return build_overview(session, user, domain_id=domain_id)


@router.get("/metrics/{metric_id}/versions/diff", response_model=MetricVersionDiffOut)
def metric_versions_diff(
    metric_id: str,
    from_version_id: str | None = None,
    to_version_id: str | None = None,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    """结构化对比指标的两个版本（默认最新与上一版本）。"""
    from avelis.governance.diffs import diff_metric_versions

    metric = _visible_metric(session, user, metric_id)
    return diff_metric_versions(session, metric, from_version_id, to_version_id)


@router.post("/metrics/batch", response_model=MetricsBatchOut)
def batch_metrics(
    body: MetricsBatchIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    """批量提交复核、批量归档或批量调整业务域（每条独立 savepoint，严格校验权限与防自审规则）。"""
    from avelis.governance.batch import batch_metrics_action

    result = batch_metrics_action(
        session,
        user,
        action=body.action,
        metric_ids=body.metric_ids,
        version_ids=body.version_ids,
        domain_id=body.domain_id,
        reason=body.reason,
    )
    session.commit()
    return result


@router.post("/changesets/acknowledge-batch", response_model=ChangeSetAckBatchOut)
def acknowledge_changesets_batch(
    body: ChangeSetAckBatchIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    """批量知悉关闭无未决任务且无受影响拦截口径的变更集。"""
    from avelis.governance.batch import acknowledge_change_sets_batch

    result = acknowledge_change_sets_batch(session, user, change_set_ids=body.change_set_ids, note=body.note)
    session.commit()
    return result


@router.get("/change-sets/{change_set_id}", response_model=ChangeSetDetailOut)
def get_change_set(change_set_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)):
    from avelis.governance.batch import affected_verified_queries

    cs = session.get(ChangeSet, change_set_id)
    if cs is None:
        raise HTTPException(404, "变更集不存在")
    data = change_set_view(session, cs, full=True, user=user)
    if not data["events"] and not access.is_admin(session, user):
        raise HTTPException(404, "变更集不存在")
    data["cards"] = card_impacts.affected_cards(session, user, cs.id)
    task_ids = {t["id"] for t in data["tasks"]}
    for card in data["cards"]:
        if card["task_id"] not in task_ids:
            card["task_id"] = None
    data["verified_queries"] = affected_verified_queries(session, user, cs.id)
    return data


@router.get("/dashboards/{dashboard_id}/cards/{card_id}/changes", response_model=list[S.CardChangeOut])
def card_changes(
    dashboard_id: str, card_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)
):
    return card_impacts.changes_for_card(session, user, dashboard_id, card_id)


@router.get("/review-tasks", response_model=list[S.TaskOut])
def list_tasks(
    mine: bool = True,
    status: str | None = "open",
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> list[dict]:
    stmt = select(ReviewTask).order_by(ReviewTask.created_at.desc())
    if mine:
        stmt = stmt.where(ReviewTask.assignee_id == user.id)
    if status:
        stmt = stmt.where(ReviewTask.status == status)
    return [
        task_view(session, t)
        for t in session.scalars(stmt)
        if t.assignee_id == user.id or access.can_see_object(session, user, t.object_type, t.object_id)
    ]


class Resolve(BaseModel):
    resolution: str = Field(pattern=r"^(restored|new_version|retired)$")
    note: str = Field(min_length=1)
    linked_metric_version_id: str | None = None


@router.post("/review-tasks/{task_id}/resolve", response_model=S.TaskOut)
def resolve_task(
    task_id: str, body: Resolve, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    task = changes.task_or_404(session, task_id)
    if task.object_type == "metric_version" and body.resolution in ("new_version", "retired"):
        with events.failure_guard(
            "metric_version.invalidated", user, "metric_version", task.object_id, session=session
        ):
            changes.resolve_task(session, user, task, body.resolution, body.note, body.linked_metric_version_id)
            result = task_view(session, task)
            session.commit()
            return result
    changes.resolve_task(session, user, task, body.resolution, body.note, body.linked_metric_version_id)
    return task_view(session, task)


# --- 验证查询库（VQR / Golden SQL） --------------------------------------------------


@router.get("/verified-queries", response_model=list[S.VerifiedQueryOut])
def list_verified_queries(
    domain_id: str | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> list[dict]:
    return vqr.list_vqr(session, user, domain_id=domain_id, status=status, q=q, limit=limit, offset=offset)


@router.post("/verified-queries", status_code=201, response_model=S.VerifiedQueryOut)
def create_verified_query(
    body: S.VerifiedQueryCreateIn, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    result = vqr.create_vqr(session, user, **body.model_dump())
    session.commit()
    return result


@router.post("/verified-queries/import", response_model=S.VerifiedQueryImportOut)
def import_verified_queries(
    body: S.VerifiedQueryImportIn, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    """CSV 批量导入为草稿；dry_run 只预览逐行结果，不写库。"""
    result = vqr.import_vqr(session, user, **body.model_dump())
    if body.dry_run:
        if hasattr(session, "rollback"):
            session.rollback()
    else:
        session.commit()
    return result


@router.get("/verified-queries/{vqr_id}", response_model=S.VerifiedQueryOut)
def get_verified_query(
    vqr_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    return vqr.get_vqr(session, user, vqr_id)


@router.put("/verified-queries/{vqr_id}", response_model=S.VerifiedQueryOut)
def update_verified_query(
    vqr_id: str,
    body: S.VerifiedQueryUpdateIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    result = vqr.update_vqr(session, user, vqr_id, **body.model_dump(exclude_unset=True))
    session.commit()
    return result


@router.post("/verified-queries/{vqr_id}/submit", response_model=S.VerifiedQueryOut)
def submit_verified_query(
    vqr_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    result = vqr.submit_vqr(session, user, vqr_id)
    session.commit()
    return result


@router.post("/verified-queries/{vqr_id}/approve", response_model=S.VerifiedQueryOut)
def approve_verified_query(
    vqr_id: str,
    body: Note,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    result = vqr.approve_vqr(session, user, vqr_id, note=body.note)
    session.commit()
    return result


@router.post("/verified-queries/{vqr_id}/reject", response_model=S.VerifiedQueryOut)
def reject_verified_query(
    vqr_id: str,
    body: S.VerifiedQueryRejectIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    result = vqr.reject_vqr(session, user, vqr_id, note=body.note)
    session.commit()
    return result


@router.post("/verified-queries/{vqr_id}/archive", response_model=S.VerifiedQueryOut)
def archive_verified_query(
    vqr_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    result = vqr.archive_vqr(session, user, vqr_id)
    session.commit()
    return result
