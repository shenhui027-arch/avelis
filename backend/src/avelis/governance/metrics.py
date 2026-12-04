"""指标与指标版本：定义校验、依赖指纹、发布前检查（含粒度放大）、状态机、禁止自审。

状态与合法转换（谁可以做）：
  draft ──submit（域负责人/维护者）──▶ pending_review ──approve（复核者，非提交人/创建人）──▶ published
  pending_review ──reject（复核者）──▶ rejected
  published / pending_review ──（系统：依赖指纹变化）──▶ affected
  affected ──复核：restored（指纹已与本版本一致）──▶ published
  affected ──复核：new_version / retired ──▶ retired
  published ──archive（域负责人）或被同指标新版本取代──▶ archived
问数只使用 published 版本，并在执行前再次核对依赖指纹（两条状态线：观察到的事实与业务批准）。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from avelis import audit, cache
from avelis.collect.service import current_fingerprints
from avelis.config import get_settings
from avelis.connectors.base import sha256_json
from avelis.db import utcnow
from avelis.engines import engine_of
from avelis.governance import access, derived
from avelis.governance.errors import Conflict, Forbidden, Invalid, NotFound
from avelis.governance.metric_sql import BASE_ALIAS, column_ref, is_additive, parse_snippet
from avelis.i18n import Msg, dump_msg, load_msg, translate
from avelis.lineage.grain import cardinality, effective_grains
from avelis.models import (
    Asset,
    AssetVersion,
    ColumnVersion,
    Datasource,
    Domain,
    JoinPath,
    Metric,
    MetricVersion,
    MetricVersionTransition,
    User,
)

TRANSITIONS = {
    ("draft", "pending_review"),
    ("pending_review", "published"),
    ("pending_review", "rejected"),
    ("pending_review", "affected"),
    ("published", "affected"),
    ("published", "archived"),
    ("affected", "published"),
    ("affected", "pending_review"),  # 待批准时受影响：恢复后回到待批准，仍须正式复核
    ("affected", "retired"),
}
EDITABLE_FIELDS = (
    "description",
    "base_asset_id",
    "expression",
    "time_column",
    "timezone",
    "time_format",
    "data_grain",
    "time_aggregation",
    "filters",
    "dimensions",
    "joins",
    "grain",
    "dedupe_basis",
    "unit",
    "unit_scale",
    "material_change_ratio",
    "value_kind",
    "polarity",
)
# 只影响显示与分析判断的元数据：不计入依赖指纹，修改不算口径漂移
DISPLAY_FIELDS = ("unit", "unit_scale", "material_change_ratio", "value_kind", "polarity")
TIME_TYPES = ("date", "datetime", "timestamp")
TIME_DEFAULTS = {"time_format": None, "data_grain": "day", "time_aggregation": "sum"}


def encoded_time_type(data_type: str) -> str | None:
    """编码日期键只接受明确的整数或字符串类型，不把浮点数、定点数推断为日期键。"""
    normalized = data_type.lower().strip()
    # ClickHouse 的可空、低基数包装不改变底层类型
    for wrapper in ("nullable(", "lowcardinality("):
        if normalized.startswith(wrapper) and normalized.endswith(")"):
            return encoded_time_type(normalized[len(wrapper) : -1])
    name = normalized.split("(", 1)[0].split()
    name = name[0] if name else ""
    if name in (
        "tinyint",
        "smallint",
        "mediumint",
        "int",
        "integer",
        "bigint",
        "int2",
        "int4",
        "int8",
        "int16",
        "int32",
        "int64",
        "int128",
        "int256",
        "uint8",
        "uint16",
        "uint32",
        "uint64",
        "uint128",
        "uint256",
    ):
        return "integer"
    if name in (
        "char",
        "character",
        "varchar",
        "varchar2",
        "nvarchar",
        "nvarchar2",
        "nchar",
        "text",
        "tinytext",
        "mediumtext",
        "longtext",
        "string",
        "fixedstring",
        "clob",
        "nclob",
        "bpchar",
    ):
        return "string"
    return None


def _validate_time_semantics(version: MetricVersion) -> None:
    allowed = {
        "time_format": (None, "yyyymmdd", "yyyy-mm-dd", "yyyymm"),
        "data_grain": ("day", "week", "month", "quarter", "year"),
        "time_aggregation": ("sum", "last", "avg"),
        "value_kind": (None, "level", "ratio", "count"),
        "polarity": (None, "up_good", "down_good"),
    }
    for key, values in allowed.items():
        value = getattr(version, key, None)
        # SQLAlchemy 的 Python 默认值在未 flush 的新对象上尚未生效
        if value is None and key in ("data_grain", "time_aggregation"):
            value = TIME_DEFAULTS[key]
        if value not in values:
            raise Invalid(Msg("{key} 取值无效：{value}", key=key, value=value))
    if getattr(version, "time_format", None) == "yyyymm" and (getattr(version, "data_grain", None) or "day") not in (
        "month",
        "quarter",
        "year",
    ):
        raise Invalid(Msg("yyyymm 时间格式要求 data_grain 为 month、quarter 或 year"))


def transition(session: Session, version: MetricVersion, to_status: str, actor: User | None, reason: str) -> None:
    if (version.status, to_status) not in TRANSITIONS:
        raise Conflict(
            Msg("不允许从 {from_status} 转为 {to_status}", from_status=version.status, to_status=to_status),
            from_status=version.status,
            to_status=to_status,
        )
    session.add(
        MetricVersionTransition(
            metric_version_id=version.id,
            from_status=version.status,
            to_status=to_status,
            actor_id=actor.id if actor else None,
            reason=reason,
        )
    )
    version.status = to_status
    version.status_reason = reason
    if to_status in ("affected", "retired", "archived"):
        cache.invalidate_tag(f"metric_version:{version.id}")


# --- 指标 -------------------------------------------------------------------------


class MetricAIContext(BaseModel):
    """口径级语义提示；只用于检索和澄清，不参与版本与执行语义。"""

    model_config = ConfigDict(extra="forbid")

    instructions: str | None = Field(default=None, max_length=2000)
    synonyms: list[Annotated[str, StringConstraints(strip_whitespace=True, max_length=64)]] = Field(
        default_factory=list, max_length=30
    )
    examples: list[Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]] = Field(
        default_factory=list, max_length=20
    )

    @field_validator("synonyms", "examples", mode="before")
    @classmethod
    def clean_terms(cls, value):
        if isinstance(value, list):
            # 非字符串仍交给 Pydantic 拒绝，不做隐式转换。
            if all(isinstance(v, str) for v in value):
                return list(dict.fromkeys(v.strip() for v in value if v.strip()))
        return value


def metric_ai_context(metric: Metric) -> dict[str, Any]:
    return MetricAIContext.model_validate(getattr(metric, "ai_context", None) or {}).model_dump()


def update_ai_context(session: Session, actor: User, metric: Metric, context: dict[str, Any]) -> Metric:
    if actor.id != metric.owner_id:
        access.require_domain_maintainer(session, actor, metric.domain_id)
    before = metric_ai_context(metric)
    metric.ai_context = MetricAIContext.model_validate(context).model_dump()
    audit.record(session, actor, "metric.ai_context", "metric", metric.id, before=before, after=metric.ai_context)
    return metric


def create_metric(
    session: Session,
    actor: User,
    *,
    code: str,
    name: str,
    domain_id: str,
    owner_id: str | None,
    aliases: list[str],
    ai_context: dict[str, Any] | None = None,
) -> Metric:
    access.require_role(session, actor, "steward")
    if session.get(Domain, domain_id) is None:
        raise NotFound("业务域不存在")
    access.require_domain_maintainer(session, actor, domain_id)
    if session.scalar(select(Metric.id).where(Metric.code == code)):
        raise Conflict(Msg("指标编码 {code} 已存在", code=code))
    owner_id = owner_id or session.get(Domain, domain_id).owner_id
    context = MetricAIContext.model_validate(ai_context or {}).model_dump()
    metric = Metric(
        code=code,
        name=name,
        domain_id=domain_id,
        owner_id=owner_id,
        aliases=aliases,
        ai_context=context,
        created_by=actor.id,
    )
    session.add(metric)
    session.flush()
    audit.record(session, actor, "metric.create", "metric", metric.id, code=code, name=name, owner_id=owner_id)
    if ai_context is not None:
        audit.record(
            session,
            actor,
            "metric.ai_context",
            "metric",
            metric.id,
            before=MetricAIContext().model_dump(),
            after=context,
        )
    return metric


def create_version(
    session: Session, actor: User, metric: Metric, spec: dict[str, Any], *, defer_validation: bool = False
) -> MetricVersion:
    access.require_domain_maintainer(session, actor, metric.domain_id)
    number = (
        session.scalar(select(func.max(MetricVersion.version_no)).where(MetricVersion.metric_id == metric.id)) or 0
    ) + 1
    kind = spec.get("kind") or "base"
    if kind not in ("base", "derived"):
        raise Invalid("指标类型只能是 base（基础）或 derived（派生）")
    version = MetricVersion(
        metric_id=metric.id,
        version_no=number,
        status="draft",
        created_by=actor.id,
        kind=kind,
        timezone=spec.get("timezone") or get_settings().business_timezone,
        **{k: spec[k] for k in EDITABLE_FIELDS if k in spec and k != "timezone"},
    )
    if kind == "derived":
        version.time_column = ""
        version.base_asset_id = None
    # Ossie 先做结构、模型引用及目录校验；执行语义仍在提交时按正常发布流程检查。
    resolved = (
        {"dependency": [], "dimensions": spec.get("dimensions", [])}
        if defer_validation
        else validate_spec(session, version)
    )
    if kind == "derived":
        version.dimensions = resolved["dimensions"]
    version.dependency = resolved["dependency"]
    session.add(version)
    session.flush()
    session.add(
        MetricVersionTransition(
            metric_version_id=version.id, from_status=None, to_status="draft", actor_id=actor.id, reason="创建草稿"
        )
    )
    audit.record(
        session, actor, "metric_version.create", "metric_version", version.id, metric=metric.code, version_no=number
    )
    return version


def update_draft(session: Session, actor: User, version: MetricVersion, spec: dict[str, Any]) -> MetricVersion:
    metric = session.get(Metric, version.metric_id)
    access.require_domain_maintainer(session, actor, metric.domain_id)
    if version.status not in ("draft", "rejected"):
        raise Conflict("只有草稿或被驳回的版本可以修改；已发布版本请新建版本")
    for key in EDITABLE_FIELDS:
        if key in spec:
            value = spec[key]
            if key == "timezone" and not value:
                value = get_settings().business_timezone
            setattr(version, key, value)
    if "expression" in spec and (metadata := (version.publish_check or {}).get("ossie")):
        check = version.publish_check
        warnings = check.get("warnings", [])
        keep = [index for index, warning in enumerate(warnings) if warning not in metadata.get("warnings", [])]
        check = {
            **check,
            "ossie": {**metadata, "unresolved_dialect": False, "warnings": []},
            "warnings": [warnings[index] for index in keep],
        }
        if "warnings" in (messages := check.get("messages", {})):
            check["messages"] = {**messages, "warnings": [messages["warnings"][index] for index in keep]}
        version.publish_check = check
    if version.status == "rejected":
        transition_rejected_to_draft(session, version, actor)
    resolved = validate_spec(session, version)
    version.dependency = resolved["dependency"]
    if version.kind == "derived":
        version.dimensions = resolved["dimensions"]
    audit.record(session, actor, "metric_version.update", "metric_version", version.id, fields=sorted(spec))
    return version


def transition_rejected_to_draft(session: Session, version: MetricVersion, actor: User) -> None:
    session.add(
        MetricVersionTransition(
            metric_version_id=version.id,
            from_status="rejected",
            to_status="draft",
            actor_id=actor.id,
            reason="修改被驳回的版本",
        )
    )
    version.status = "draft"
    # 被驳回期间不受保留期保护：引用的资产版本可能已被清理。不留悬空引用，提交时按当前版本重新绑定（ADR 0008）
    if _purged_refs(session, version.asset_versions):
        version.asset_versions = {}
        version.status_reason = "引用的资产版本已按保留期清理：草稿不再绑定旧版本，重新提交时按当前版本绑定"
    # 派生口径经 components 固定的组成版本，间接引用它们的资产版本：组成版本不在了或其资产版本被清理，同样不留悬空引用
    components = [c for c in (version.components or []) if isinstance(c, dict)]
    if any(
        (cv := session.get(MetricVersion, c.get("version_id"))) is None or _purged_refs(session, cv.asset_versions)
        for c in components
        if c.get("version_id")
    ):
        version.components = []
        version.status_reason = (
            "组成口径版本引用的资产版本已按保留期清理：草稿不再固定旧的组成版本，需要重新提交以重新固定"
        )


def _purged_refs(session: Session, asset_versions: dict[str, Any] | None) -> bool:
    refs = [v.get("version_id") for v in (asset_versions or {}).values() if isinstance(v, dict)]
    return any(ref and session.get(AssetVersion, ref) is None for ref in refs)


# --- 定义校验与依赖 -----------------------------------------------------------------


def _asset_columns(session: Session, asset: Asset) -> dict[str, ColumnVersion]:
    return {
        c.name: c
        for c in session.scalars(
            select(ColumnVersion).where(ColumnVersion.asset_version_id == asset.current_version_id)
        )
    }


def resolve_joins(session: Session, version: MetricVersion) -> tuple[dict[str, Asset], list[dict[str, Any]]]:
    """返回 别名 → 资产，以及逐步的关联信息（含路径、方向、是否先聚合）。"""
    base = session.get(Asset, version.base_asset_id)
    if base is None or base.status != "active":
        raise Invalid("基础资产不存在或已删除", base_asset_id=version.base_asset_id)
    aliases: dict[str, Asset] = {BASE_ALIAS: base}
    steps = []
    for i, join in enumerate(version.joins or []):
        alias, path_id = join.get("alias"), join.get("join_path_id")
        left_alias = join.get("from", BASE_ALIAS)
        if not alias or alias in aliases or not alias.isidentifier():
            raise Invalid(Msg("第 {index} 个关联的别名不合法或重复：{alias}", index=i + 1, alias=alias))
        if left_alias not in aliases:
            raise Invalid(Msg("第 {index} 个关联引用了未定义的别名 {alias}", index=i + 1, alias=left_alias))
        path = session.get(JoinPath, path_id)
        if path is None:
            raise Invalid(Msg("关联路径不存在：{path_id}", path_id=path_id))
        if path.left_asset_id != aliases[left_alias].id:
            raise Invalid(Msg("关联路径 {code} 的左侧不是 {alias}", code=path.code, alias=left_alias))
        right = session.get(Asset, path.right_asset_id)
        if right is None or right.status != "active":
            raise Invalid(Msg("关联路径 {code} 的右侧资产已删除", code=path.code))
        aliases[alias] = right
        steps.append(
            {
                "alias": alias,
                "from": left_alias,
                "path": path,
                "right": right,
                "pre_aggregate": bool(join.get("pre_aggregate")),
            }
        )
    return aliases, steps


def derived_components(session: Session, version: MetricVersion) -> list[dict[str, Any]]:
    """派生指标公式引用的组成指标，以及各自当前进入过发布流程的版本（可能为空）。"""
    from avelis.governance.derived import parse_formula

    out = []
    for code in parse_formula(version.expression):
        metric = session.scalar(select(Metric).where(Metric.code == code))
        if metric is None:
            raise Invalid(Msg("公式引用了不存在的指标 {code}", code=code))
        pinned = (version.publish_check or {}).get("ossie", {}).get("components", [])
        pin = next((c for c in pinned if c.get("metric_code") == code), None)
        current = (
            session.scalar(
                select(MetricVersion).where(
                    MetricVersion.metric_id == metric.id, MetricVersion.version_no == pin["version_no"]
                )
            )
            if pin
            else latest_governed_version(session, metric)
        )
        component = {"metric": metric, "version": current}
        if pin and current is None:
            component["version"] = latest_governed_version(session, metric)
            component["warning"] = Msg(
                "组成口径 {code} 锁定的本环境版本 V{version} 已不存在，已回退到本环境当前受治理版本",
                code=code,
                version=pin["version_no"],
            )
        out.append(component)
    return out


def _shared_dimensions(components: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """组成指标共有的维度（按维度名）；只有共有维度能用于派生指标的过滤、分组。"""
    lists = [c["version"].dimensions or [] for c in components if c["version"] is not None]
    if not lists:
        return []
    names = set.intersection(*({d["name"] for d in dims} for dims in lists))
    return [{"name": d["name"], "label": d.get("label") or d["name"]} for d in lists[0] if d["name"] in names]


def validate_spec(session: Session, version: MetricVersion, *, for_publish: bool = False) -> dict[str, Any]:
    _validate_time_semantics(version)
    if version.kind == "derived":
        time_aggregation = getattr(version, "time_aggregation", None) or "sum"
        if time_aggregation != "sum":
            raise Invalid(
                Msg(
                    "派生指标不支持 time_aggregation={time_aggregation}：当前按整个时间窗口汇总组成指标后计算公式，"
                    "尚不支持对逐桶公式结果取末值（last）或均值（avg）；请使用 sum 或调整口径定义",
                    time_aggregation=time_aggregation,
                )
            )
        components = derived_components(session, version)
        if not for_publish and any(c["metric"].id == version.metric_id for c in components):
            raise Invalid("派生指标不能引用自身")
        return {
            "aliases": {},
            "steps": [],
            "dependency": [],
            "expression": None,
            "components": components,
            "dimensions": _shared_dimensions(components),
        }
    aliases, steps = resolve_joins(session, version)
    names = set(aliases)
    dialect = engine_of(session.get(Datasource, aliases[BASE_ALIAS].datasource_id)).sql.name
    columns = {alias: _asset_columns(session, asset) for alias, asset in aliases.items()}
    # 先聚合的关联只暴露关联键与 row_count
    for step in steps:
        if step["pre_aggregate"]:
            keep = {c: columns[step["alias"]][c] for c in step["path"].right_columns}
            columns[step["alias"]] = keep
    refs: list[tuple[str, str, str]] = []  # (alias, column, role)

    def check(alias: str, column: str, label: str, role: str) -> None:
        if column == "row_count" and any(s["alias"] == alias and s["pre_aggregate"] for s in steps):
            return
        if column not in columns[alias]:
            asset = aliases[alias]
            raise Invalid(
                Msg(
                    "{label}引用的列不存在：{database}.{asset}.{column}",
                    label=label if isinstance(label, Msg) else Msg(label),
                    database=asset.db_name,
                    asset=asset.name,
                    column=column,
                )
            )
        refs.append((alias, column, role))

    expression = parse_snippet(
        version.expression or "", dialect=dialect, label="表达式", aliases=names, require_aggregate=True
    )
    for alias, column in expression.columns:
        check(alias, column, "表达式", "measure")
    if version.filters:
        for alias, column in parse_snippet(
            version.filters, dialect=dialect, label="过滤条件", aliases=names, require_aggregate=False
        ).columns:
            check(alias, column, "过滤条件", "filter")
    time_alias, time_col = column_ref(version.time_column or "", dialect=dialect, label="时间字段", aliases=names)
    check(time_alias, time_col, "时间字段", "time")
    time_type = columns[time_alias][time_col].data_type
    if getattr(version, "time_format", None) is None:
        if not time_type.lower().startswith(TIME_TYPES):
            raise Invalid(
                Msg("时间字段必须是日期或时间类型：{column}（{data_type}）", column=time_col, data_type=time_type)
            )
    elif encoded_time_type(time_type) is None:
        raise Invalid(
            Msg("编码时间字段必须是整数或字符串类型：{column}（{data_type}）", column=time_col, data_type=time_type)
        )
    elif version.time_format == "yyyy-mm-dd" and encoded_time_type(time_type) != "string":
        raise Invalid(
            Msg(
                "yyyy-mm-dd 时间格式要求时间字段为字符串类型：{column}（{data_type}）",
                column=time_col,
                data_type=time_type,
            )
        )
    try:
        ZoneInfo(version.timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise Invalid(Msg("业务时区无效：{timezone}", timezone=version.timezone)) from exc
    seen_dims = set()
    for dim in version.dimensions or []:
        if not dim.get("name") or dim["name"] in seen_dims:
            raise Invalid(Msg("维度名称缺失或重复：{dimension}", dimension=dim))
        seen_dims.add(dim["name"])
        alias, column = column_ref(
            dim.get("column", ""), dialect=dialect, label=Msg("维度 {name} ", name=dim["name"]), aliases=names
        )
        check(alias, column, Msg("维度 {name} ", name=dim["name"]), "dimension")
    for step in steps:
        for c in step["path"].left_columns:
            check(step["from"], c, "关联键", "join_key")
        for c in step["path"].right_columns:
            check(step["alias"], c, "关联键", "join_key")

    fps = current_fingerprints(session)
    dependency = []
    for alias, column, role in sorted(set(refs)):
        asset = aliases[alias]
        fp = fps.get((asset.id, column))
        dependency.append(
            {
                "alias": alias,
                "asset_id": asset.id,
                "column": column,
                "role": role,
                "qualified": f"{asset.catalog_name}.{asset.db_name}.{asset.name}",
                "fingerprint": fp.fingerprint if fp else None,
                "status": fp.status if fp else "unknown",
                "reason": fp.reason if fp else Msg("尚未计算推导指纹"),
            }
        )
    return {"aliases": aliases, "steps": steps, "dependency": dependency, "expression": expression}


def dependency_fingerprint(version: MetricVersion, dependency: list[dict[str, Any]]) -> str:
    spec = {k: getattr(version, k, None) for k in EDITABLE_FIELDS if k not in DISPLAY_FIELDS}
    # 默认语义与迁移前相同，保留已有待审、已发布版本的指纹；非默认值纳入取数依赖
    time_spec = {k: spec[k] for k, default in TIME_DEFAULTS.items() if spec[k] is not None and spec[k] != default}
    for key in TIME_DEFAULTS:
        spec.pop(key)
    spec.update(time_spec)
    if version.kind == "derived":  # 派生：公式 + 每个组成指标锁定的版本及其依赖指纹
        payload = {
            "formula": version.expression,
            "components": [[c["metric_code"], c["version_id"], c["dependency_fingerprint"]] for c in dependency],
        }
        if time_spec:
            payload["time_semantics"] = time_spec
        return sha256_json(payload)
    return sha256_json({"spec": spec, "deps": [[d["asset_id"], d["column"], d["fingerprint"]] for d in dependency]})


def dependency_drift(session: Session, version: MetricVersion) -> list[dict[str, Any]]:
    """当前推导指纹与版本绑定的指纹不一致的依赖。为空表示可以按此版本问数。
    派生指标：锁定的组成版本不再是已发布、或其依赖本身已漂移，都算漂移。"""
    if version.kind == "derived":
        drift = []
        for c in version.components or []:
            cv = session.get(MetricVersion, c["version_id"])
            inner = dependency_drift(session, cv) if cv is not None and cv.status == "published" else []
            if cv is None or cv.status != "published" or inner:
                drift.append(
                    {
                        "asset_id": None,
                        "column": c["metric_code"],
                        "qualified": f"指标 {c['metric_name']}",
                        "fingerprint": c["dependency_fingerprint"],
                        "current_fingerprint": None,
                        "current_status": cv.status if cv else "missing",
                        "current_reason": f"组成指标 V{c['version_no']} 当前为 {cv.status if cv else '不存在'}",
                    }
                )
        return drift
    fps = current_fingerprints(session)
    drift = []
    for dep in version.dependency or []:
        fp = fps.get((dep["asset_id"], dep["column"]))
        current, status = (fp.fingerprint, fp.status) if fp else (None, "broken")
        if current != dep["fingerprint"] or status != "ok":
            drift.append(
                {
                    **dep,
                    "current_fingerprint": current,
                    "current_status": status,
                    "current_reason": fp.reason if fp else "字段或资产已不存在",
                }
            )
    return drift


def publish_check(session: Session, version: MetricVersion, viewer: User) -> dict[str, Any]:
    """发布前检查：依赖证据完整、关联路径已批准、关联不放大可加度量、粒度说明。
    viewer：查看（或提交、批准）的人；注释缺口提示中只沿用他能看到的上游注释。"""
    ossie = (version.publish_check or {}).get("ossie")
    if ossie and ossie.get("unresolved_dialect"):
        return _with_ossie(
            version,
            {
                "ok": False,
                "blockers": [Msg("导入表达式没有匹配的数据源方言，请维护者填写表达式后再提交")],
                "warnings": [],
                "dependency": version.dependency or [],
                "joins": [],
                "base_grains": [],
                "fan_out": [],
                "fingerprints": 0,
                "checked_at": utcnow().replace(tzinfo=timezone.utc).isoformat(),
            },
        )
    if version.kind == "derived":
        resolved = validate_spec(session, version, for_publish=True)
        return _with_ossie(version, _derived_check(session, version, resolved))
    resolved = validate_spec(session, version)
    blockers: list[str] = []
    warnings: list[str] = []
    for dep in resolved["dependency"]:
        if dep["status"] != "ok":
            blockers.append(
                Msg(
                    "依赖 {qualified}.{column} 证据不全（{status}）：{reason}",
                    qualified=dep["qualified"],
                    column=dep["column"],
                    status=dep["status"],
                    reason=dep["reason"] or Msg("原因未知"),
                )
            )
    fps = {(d["asset_id"], d["column"]): d["fingerprint"] for d in resolved["dependency"]}
    joins_report = []
    fan_out: list[str] = []  # 会放大可加度量的问题：发布时阻断，问数时按当前粒度重新判定
    additive = is_additive(resolved["expression"].expression)
    if additive and resolved["steps"]:
        outside = sorted({alias for alias, _ in resolved["expression"].columns if alias != BASE_ALIAS})
        if outside:
            fan_out.append(
                Msg(
                    "可加度量 {expression} 引用了关联侧 {aliases} 的列："
                    "关联后按基础表的行重复计数。请把该表作为基础表，或改为在关联侧先聚合后再关联",
                    expression=version.expression,
                    aliases="、".join(outside),
                )
            )
    for step in resolved["steps"]:
        path: JoinPath = step["path"]
        from avelis.governance.joins import effectively_approved

        if not effectively_approved(session, path):
            blockers.append(Msg("关联路径 {code} 尚未批准（{status}）", code=path.code, status=path.status))
        if step["pre_aggregate"]:
            card_value, basis = "n1", {"basis": f"右侧先按 {', '.join(path.right_columns)} 聚合，粒度即关联键"}
        else:
            card = cardinality(
                session,
                path.left_asset_id,
                path.left_columns,
                path.right_asset_id,
                path.right_columns,
                fingerprints=current_fingerprint_map(session),
            )
            card_value, basis = card.value, card.basis
            if card.basis.get("warning"):
                warnings.append(Msg("{code}：{warning}", code=path.code, warning=card.basis["warning"]))
        report = {
            "alias": step["alias"],
            "path": path.code,
            "cardinality": card_value,
            "basis": basis,
            "pre_aggregate": step["pre_aggregate"],
        }
        joins_report.append(report)
        if card_value in ("1n", "nn", "unknown") and additive:
            fan_out.append(
                Msg(
                    "关联 {code}（{left} → {right}）基数为 {cardinality}，会放大可加度量 {expression}，"
                    "导致重复计数。请先把右侧按关联键聚合（pre_aggregate），或改用不放大的关联路径",
                    code=path.code,
                    left=step["from"],
                    right=step["alias"],
                    cardinality=_card_label(card_value),
                    expression=version.expression,
                )
            )
    blockers.extend(fan_out)
    # 字段含义以数据库列注释为准：依赖的列缺注释时提示（AVELIS_REQUIRE_COLUMN_COMMENTS=true 时阻断发布）
    from avelis.governance.column_docs import GAPS, column_doc, visible_to

    can_see = visible_to(session, viewer)
    gaps = []
    for alias, column, role in sorted({(d["alias"], d["column"], d["role"]) for d in resolved["dependency"]}):
        doc = column_doc(session, resolved["aliases"][alias], column, can_see=can_see)
        if doc["status"] in GAPS:
            hint = Msg("（上游 {source} 有注释，可沿用）", source=doc["source"]) if doc["status"] == "inherited" else ""
            gaps.append(
                Msg(
                    "字段 {asset}.{column} 缺少数据库注释{hint}",
                    asset=doc["asset"].split(".", 1)[1],
                    column=column,
                    hint=hint,
                )
            )
    (blockers if get_settings().require_column_comments else warnings).extend(gaps)
    base_grains = [
        g.to_dict() for g in effective_grains(session, version.base_asset_id, current_fingerprint_map(session))
    ]
    if not version.grain:
        warnings.append(Msg("未填写统计粒度"))
    if version.joins and not version.dedupe_basis:
        warnings.append(Msg("涉及关联但未说明避免重复计数的依据"))
    return _with_ossie(
        version,
        {
            "ok": not blockers,
            "blockers": blockers,
            "fan_out": fan_out,
            "warnings": warnings,
            "joins": joins_report,
            "base_grains": base_grains,
            "dependency": resolved["dependency"],
            "checked_at": utcnow().replace(tzinfo=timezone.utc).isoformat(),
            "fingerprints": len(fps),
        },
    )


def _with_ossie(version: MetricVersion, check: dict[str, Any]) -> dict[str, Any]:
    """交换附加信息不参与指纹，也不能在提交或复核时随检查报告丢失。"""
    metadata = (version.publish_check or {}).get("ossie")
    if metadata:
        check["ossie"] = metadata
        check["warnings"].extend(metadata.get("warnings", []))
    check["messages"] = {key: [dump_msg(item) for item in check[key]] for key in ("blockers", "warnings", "fan_out")}
    return check


def public_publish_check(check: dict[str, Any] | None) -> dict[str, Any]:
    """原交换文档只供互通服务使用，不能随口径详情暴露其未使用的跨域目录。"""
    public = {key: value for key, value in (check or {}).items() if key not in {"ossie", "messages"}}
    messages = (check or {}).get("messages", {})
    for key in ("blockers", "warnings", "fan_out"):
        if key in messages:
            public[key] = [load_msg(item) for item in messages[key]]
        elif key in public:
            public[key] = [translate(item) for item in public[key]]
    return public


def _derived_check(session: Session, version: MetricVersion, resolved: dict[str, Any]) -> dict[str, Any]:
    """检查各组成树及整棵树的上限，只锁定直接组成版本。"""
    blockers, warnings, pinned = [], [], []
    leaves = set()
    depth = 0

    def own_name() -> str:  # 只在需要提示时读取指标名称
        own = session.get(Metric, version.metric_id)
        return own.name if own is not None else version.metric_id

    for c in resolved["components"]:
        metric, cv = c["metric"], c["version"]
        if c.get("warning"):
            warnings.append(c["warning"])
        if metric.id == version.metric_id:
            blockers.append(Msg("派生指标不能引用自身"))
            continue
        if cv is None or cv.status != "published":
            blockers.append(
                Msg(
                    "组成指标 {name}（{code}）当前没有已发布版本{detail}",
                    name=metric.name,
                    code=metric.code,
                    detail=Msg("（V{version} 为 {status}）", version=cv.version_no, status=cv.status) if cv else "",
                )
            )
            continue
        try:
            tree = derived.expand(session, cv, metric)
        except Invalid as exc:
            blockers.append(exc.message)
            continue
        depth = max(depth, 1 + tree.depth)
        leaves.update(v.id for _, v in tree.leaves)
        if any(m.id == version.metric_id for m, _ in (*tree.nodes, *tree.leaves)):
            blockers.append(Msg("派生指标在 {metric} 处循环引用", metric=own_name()))
        pinned.append(
            {
                "metric_code": metric.code,
                "metric_id": metric.id,
                "metric_name": metric.name,
                "version_id": cv.id,
                "version_no": cv.version_no,
                "kind": cv.kind,
                "dependency_fingerprint": cv.dependency_fingerprint,
            }
        )
    if depth > derived.MAX_DEPTH:
        blockers.append(Msg("指标 {metric} 的派生层数超过 {limit} 层", metric=own_name(), limit=derived.MAX_DEPTH))
    if len(leaves) > derived.MAX_LEAVES:
        blockers.append(
            Msg("指标 {metric} 展开后的基础版本超过 {limit} 个", metric=own_name(), limit=derived.MAX_LEAVES)
        )
    if not resolved["dimensions"]:
        warnings.append(Msg("组成指标没有共有维度：只能按时间范围汇总，不能按维度过滤或分组"))
    return {
        "ok": not blockers,
        "blockers": blockers,
        "fan_out": [],
        "warnings": warnings,
        "joins": [],
        "base_grains": [],
        "dependency": pinned,
        "components": pinned,
        "dimensions": resolved["dimensions"],
        "checked_at": utcnow().replace(tzinfo=timezone.utc).isoformat(),
        "fingerprints": 0,
    }


def current_fingerprint_map(session: Session) -> dict[tuple[str, str], str]:
    return {k: v.fingerprint for k, v in current_fingerprints(session).items()}


def _card_label(value: str) -> str:
    return {"1n": "1:N", "nn": "N:N", "unknown": Msg("未知"), "n1": "N:1", "11": "1:1"}[value]


# --- 状态转换 ---------------------------------------------------------------------


def submit(session: Session, actor: User, version: MetricVersion) -> MetricVersion:
    metric = session.get(Metric, version.metric_id)
    access.require_domain_maintainer(session, actor, metric.domain_id)
    if version.status != "draft":
        raise Conflict(Msg("只有草稿可以提交复核（当前 {status}）", status=version.status))
    check = publish_check(session, version, actor)
    version.publish_check = check
    version.dependency = check["dependency"]
    if not check["ok"]:
        audit.record(
            session, actor, "metric_version.submit_blocked", "metric_version", version.id, blockers=check["blockers"]
        )
        public = public_publish_check(check)
        raise Conflict(Msg("发布前检查未通过"), blockers=public["blockers"], check=public)
    version.dependency_fingerprint = dependency_fingerprint(version, check["dependency"])
    if version.kind == "derived":
        version.components = check["components"]
        version.dimensions = check["dimensions"]
        version.dependency = []
        version.asset_versions = {}
    else:
        version.asset_versions = _asset_versions(session, check["dependency"])
    version.submitted_by = actor.id
    version.submitted_at = utcnow()
    transition(session, version, "pending_review", actor, "提交复核")
    audit.record(
        session,
        actor,
        "metric_version.submit",
        "metric_version",
        version.id,
        dependency_fingerprint=version.dependency_fingerprint,
    )
    return version


def _asset_versions(session: Session, dependency: list[dict[str, Any]]) -> dict[str, Any]:
    out = {}
    for dep in dependency:
        asset = session.get(Asset, dep["asset_id"])
        v = session.get(AssetVersion, asset.current_version_id) if asset.current_version_id else None
        out[asset.id] = {
            "qualified": dep["qualified"],
            "version_id": v.id if v else None,
            "version_no": v.version_no if v else None,
        }
    return out


def approve(session: Session, actor: User, version: MetricVersion, note: str | None) -> MetricVersion:
    access.require_role(session, actor, "reviewer")
    if version.status != "pending_review":
        raise Conflict(Msg("只有待复核的版本可以批准（当前 {status}）", status=version.status))
    if not get_settings().allow_self_review and actor.id in (version.submitted_by, version.created_by):
        raise Forbidden("禁止自审：提交人或创建人不能批准同一版本（AVELIS_ALLOW_SELF_REVIEW=false）")
    check = publish_check(session, version, actor)
    if not check["ok"]:
        raise Conflict(Msg("发布前检查未通过"), blockers=public_publish_check(check)["blockers"])
    if dependency_fingerprint(version, check["dependency"]) != version.dependency_fingerprint:
        raise Conflict("提交后依赖已变化，请退回维护者重新提交", drift=dependency_drift(session, version))
    metric = session.get(Metric, version.metric_id)
    for previous in session.scalars(
        select(MetricVersion).where(
            MetricVersion.metric_id == metric.id, MetricVersion.status == "published", MetricVersion.id != version.id
        )
    ):
        transition(session, previous, "archived", actor, f"被 V{version.version_no} 取代")
    version.reviewed_by = actor.id
    version.reviewed_at = utcnow()
    version.review_note = note
    version.published_at = utcnow()
    version.publish_check = check
    transition(session, version, "published", actor, note or "复核通过")
    audit.record(session, actor, "metric_version.approve", "metric_version", version.id, note=note)
    return version


def reject(session: Session, actor: User, version: MetricVersion, note: str) -> MetricVersion:
    access.require_role(session, actor, "reviewer")
    if not get_settings().allow_self_review and actor.id in (version.submitted_by, version.created_by):
        raise Forbidden("禁止自审：提交人或创建人不能驳回同一版本")
    version.reviewed_by = actor.id
    version.reviewed_at = utcnow()
    version.review_note = note
    transition(session, version, "rejected", actor, note)
    audit.record(session, actor, "metric_version.reject", "metric_version", version.id, note=note)
    return version


def archive(session: Session, actor: User, version: MetricVersion, reason: str) -> MetricVersion:
    metric = session.get(Metric, version.metric_id)
    access.require_domain_owner(session, actor, metric.domain_id)
    transition(session, version, "archived", actor, reason)
    audit.record(session, actor, "metric_version.archive", "metric_version", version.id, reason=reason)
    return version


def status_before_affected(session: Session, version: MetricVersion) -> str | None:
    """最近一次进入“受影响”之前的状态（published 或 pending_review）。"""
    return session.scalar(
        select(MetricVersionTransition.from_status)
        .where(MetricVersionTransition.metric_version_id == version.id, MetricVersionTransition.to_status == "affected")
        .order_by(MetricVersionTransition.at.desc())
        .limit(1)
    )


def mark_affected(session: Session, version: MetricVersion, reason: str) -> bool:
    if version.status not in ("published", "pending_review"):
        return False
    transition(session, version, "affected", None, reason)
    return True


def visible_metrics(session: Session, user: User) -> list[Metric]:
    allowed = access.domain_ids(session, user)
    if not allowed:
        return []
    return list(session.scalars(select(Metric).where(Metric.domain_id.in_(allowed)).order_by(Metric.code)))


def latest_governed_version(session: Session, metric: Metric) -> MetricVersion | None:
    """问数使用的版本：最近一个进入过发布流程的版本（已发布 / 受影响 / 失效）。"""
    return session.scalar(
        select(MetricVersion)
        .where(
            MetricVersion.metric_id == metric.id,
            MetricVersion.status.in_(("published", "affected", "retired")),
        )
        .order_by(MetricVersion.version_no.desc())
        .limit(1)
    )


def metric_or_404(session: Session, metric_id: str) -> Metric:
    metric = session.get(Metric, metric_id)
    if metric is None:
        raise NotFound("指标不存在")
    return metric


def version_or_404(session: Session, version_id: str) -> MetricVersion:
    version = session.get(MetricVersion, version_id)
    if version is None:
        raise NotFound("指标版本不存在")
    return version


def describe_version(session: Session, version: MetricVersion) -> dict[str, Any]:
    metric = session.get(Metric, version.metric_id)
    base = session.get(Asset, version.base_asset_id) if version.base_asset_id else None
    return {
        "kind": version.kind,
        "components": version.components,
        "id": version.id,
        "metric_id": metric.id,
        "metric_code": metric.code,
        "metric_name": metric.name,
        "version_no": version.version_no,
        "status": version.status,
        "status_reason": version.status_reason,
        "description": version.description,
        "expression": version.expression,
        "base_asset": {"id": base.id, "qualified": f"{base.catalog_name}.{base.db_name}.{base.name}"} if base else None,
        "time_column": version.time_column,
        "timezone": version.timezone,
        "filters": version.filters,
        "time_format": getattr(version, "time_format", None),
        "data_grain": getattr(version, "data_grain", None) or "day",
        "time_aggregation": getattr(version, "time_aggregation", None) or "sum",
        "value_kind": getattr(version, "value_kind", None),
        "polarity": getattr(version, "polarity", None),
        "dimensions": version.dimensions,
        "joins": version.joins,
        "grain": version.grain,
        "dedupe_basis": version.dedupe_basis,
        "unit": version.unit,
        "unit_scale": version.unit_scale,
        "material_change_ratio": float(version.material_change_ratio)
        if version.material_change_ratio is not None
        else None,
        "dependency": version.dependency,
        "dependency_fingerprint": version.dependency_fingerprint,
        "asset_versions": version.asset_versions,
        "publish_check": public_publish_check(version.publish_check),
        "created_by": version.created_by,
        "submitted_by": version.submitted_by,
        "reviewed_by": version.reviewed_by,
        "review_note": version.review_note,
        "published_at": _iso(version.published_at),
        "created_at": _iso(version.created_at),
        "owner_id": metric.owner_id,
        "domain_id": metric.domain_id,
    }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None
