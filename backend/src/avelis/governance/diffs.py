"""资产版本 Schema/SQL Diff 与指标口径版本结构化 Diff。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from avelis.governance.errors import NotFound
from avelis.models import Asset, AssetVersion, ColumnVersion, Definition, Metric, MetricVersion


def _asset_version_brief(v: AssetVersion | None) -> dict[str, Any] | None:
    if v is None:
        return None
    return {
        "id": v.id,
        "version_no": v.version_no,
        "observed_at": v.observed_at.isoformat() if v.observed_at else None,
        "kind": v.kind,
        "comment": v.comment,
        "content_hash": v.content_hash,
    }


def _col_snapshot(session: Session, version_id: str) -> dict[str, dict[str, Any]]:
    rows = session.scalars(
        select(ColumnVersion).where(ColumnVersion.asset_version_id == version_id).order_by(ColumnVersion.ordinal)
    )
    return {
        c.name: {
            "name": c.name,
            "ordinal": c.ordinal,
            "data_type": c.data_type,
            "nullable": bool(c.nullable),
            "is_key": bool(c.is_key),
            "comment": c.comment,
        }
        for c in rows
    }


def _def_snapshot(session: Session, version_id: str | None) -> Definition | None:
    if not version_id:
        return None
    return session.scalar(select(Definition).where(Definition.asset_version_id == version_id).limit(1))


def diff_asset_versions(
    session: Session,
    asset: Asset,
    from_version_id: str | None = None,
    to_version_id: str | None = None,
) -> dict[str, Any]:
    """对比资产的两个版本（默认最新与上一版本）：新增列、删除列、列属性变更、注释与视图 SQL 定义变更。"""
    versions = list(
        session.scalars(
            select(AssetVersion).where(AssetVersion.asset_id == asset.id).order_by(AssetVersion.version_no.desc())
        )
    )
    if not versions:
        raise NotFound("资产暂无版本记录")
    by_id = {v.id: v for v in versions}

    if to_version_id:
        to_v = by_id.get(to_version_id)
        if to_v is None:
            raise NotFound("目标版本不存在或不属于此资产")
    else:
        to_v = versions[0]

    if from_version_id:
        from_v = by_id.get(from_version_id)
        if from_v is None:
            raise NotFound("基准版本不存在或不属于此资产")
    else:
        idx = next((i for i, v in enumerate(versions) if v.id == to_v.id), 0)
        from_v = versions[idx + 1] if idx + 1 < len(versions) else None

    to_cols = _col_snapshot(session, to_v.id)
    from_cols = _col_snapshot(session, from_v.id) if from_v else {}

    added = [to_cols[name] for name in to_cols if name not in from_cols] if from_v else []
    removed = [from_cols[name] for name in from_cols if name not in to_cols] if from_v else []
    modified: list[dict[str, Any]] = []

    if from_v:
        for name, cur in to_cols.items():
            prev = from_cols.get(name)
            if prev is None:
                continue
            changes = []
            for field in ("data_type", "nullable", "is_key", "comment"):
                if prev[field] != cur[field]:
                    changes.append({"field": field, "before": prev[field], "after": cur[field]})
            if changes:
                modified.append({"name": name, "changes": changes})

    from_def = _def_snapshot(session, from_v.id if from_v else None)
    to_def = _def_snapshot(session, to_v.id)
    def_changed = bool(
        from_v
        and (from_def is not None or to_def is not None)
        and ((from_def.canonical_hash if from_def else None) != (to_def.canonical_hash if to_def else None))
    )
    comment_changed = bool(from_v and (from_v.comment or None) != (to_v.comment or None))

    return {
        "asset_id": asset.id,
        "has_previous": from_v is not None,
        "from_version": _asset_version_brief(from_v),
        "to_version": _asset_version_brief(to_v),
        "columns": {"added": added, "removed": removed, "modified": modified},
        "table_comment": {
            "changed": comment_changed,
            "before": from_v.comment if from_v else None,
            "after": to_v.comment,
        },
        "definition": {
            "changed": def_changed,
            "from_hash": from_def.canonical_hash if from_def else None,
            "to_hash": to_def.canonical_hash if to_def else None,
            "from_sql": from_def.raw_sql if from_def else None,
            "to_sql": to_def.raw_sql if to_def else None,
        },
        "summary": {
            "added_count": len(added),
            "removed_count": len(removed),
            "modified_count": len(modified),
            "definition_changed": def_changed,
            "table_comment_changed": comment_changed,
        },
    }


def _metric_version_brief(v: MetricVersion | None) -> dict[str, Any] | None:
    if v is None:
        return None
    return {
        "id": v.id,
        "version_no": v.version_no,
        "status": v.status,
        "kind": v.kind,
        "published_at": v.published_at.isoformat() if v.published_at else None,
        "created_at": v.created_at.isoformat() if v.created_at else None,
    }


def _diff_named_list(
    before_list: list[dict[str, Any]] | None,
    after_list: list[dict[str, Any]] | None,
    key_field: str,
) -> dict[str, Any]:
    b_map = {str(item.get(key_field, "")): item for item in (before_list or [])}
    a_map = {str(item.get(key_field, "")): item for item in (after_list or [])}
    added = [a_map[k] for k in a_map if k not in b_map]
    removed = [b_map[k] for k in b_map if k not in a_map]
    modified = [{"key": k, "before": b_map[k], "after": a_map[k]} for k in a_map if k in b_map and b_map[k] != a_map[k]]
    return {"added": added, "removed": removed, "modified": modified, "changed": bool(added or removed or modified)}


_METRIC_DIFF_FIELDS = (
    ("kind", "版本类型"),
    ("description", "说明"),
    ("base_asset_id", "基础资产"),
    ("expression", "表达式 / 公式"),
    ("filters", "过滤条件"),
    ("time_column", "时间字段"),
    ("timezone", "业务时区"),
    ("time_format", "时间格式"),
    ("data_grain", "数据粒度"),
    ("time_aggregation", "跨时间合成"),
    ("value_kind", "量纲"),
    ("polarity", "期望方向"),
    ("unit", "单位"),
    ("unit_scale", "列的倍数"),
    ("material_change_ratio", "变化显著性阈值"),
    ("dedupe_basis", "防重复依据"),
    ("grain", "统计粒度"),
)


def _norm_val(val: Any) -> Any:
    if hasattr(val, "__float__") and not isinstance(val, (int, float, bool)):
        return float(val)
    return val


def diff_metric_versions(
    session: Session,
    metric: Metric,
    from_version_id: str | None = None,
    to_version_id: str | None = None,
) -> dict[str, Any]:
    """结构化对比指标的两个版本（默认最新与上一版本）。"""
    versions = list(
        session.scalars(
            select(MetricVersion).where(MetricVersion.metric_id == metric.id).order_by(MetricVersion.version_no.desc())
        )
    )
    if not versions:
        raise NotFound("指标暂无版本记录")
    by_id = {v.id: v for v in versions}

    if to_version_id:
        to_v = by_id.get(to_version_id)
        if to_v is None:
            raise NotFound("目标版本不存在或不属于此指标")
    else:
        to_v = versions[0]

    if from_version_id:
        from_v = by_id.get(from_version_id)
        if from_v is None:
            raise NotFound("基准版本不存在或不属于此指标")
    else:
        idx = next((i for i, v in enumerate(versions) if v.id == to_v.id), 0)
        from_v = versions[idx + 1] if idx + 1 < len(versions) else None

    fields: list[dict[str, Any]] = []
    changed_fields: list[str] = []
    for field, label in _METRIC_DIFF_FIELDS:
        before = _norm_val(getattr(from_v, field, None)) if from_v else None
        after = _norm_val(getattr(to_v, field, None))
        changed = bool(from_v and before != after)
        if changed:
            changed_fields.append(field)
        fields.append({"field": field, "label": label, "changed": changed, "before": before, "after": after})

    dimensions_diff = (
        _diff_named_list(from_v.dimensions, to_v.dimensions, "name")
        if from_v
        else {"added": [], "removed": [], "modified": [], "changed": False}
    )
    joins_diff = (
        _diff_named_list(from_v.joins, to_v.joins, "alias")
        if from_v
        else {"added": [], "removed": [], "modified": [], "changed": False}
    )
    components_diff = (
        _diff_named_list(from_v.components, to_v.components, "metric_code")
        if from_v
        else {"added": [], "removed": [], "modified": [], "changed": False}
    )
    if dimensions_diff["changed"]:
        changed_fields.append("dimensions")
    if joins_diff["changed"]:
        changed_fields.append("joins")
    if components_diff["changed"]:
        changed_fields.append("components")

    return {
        "metric_id": metric.id,
        "metric_code": metric.code,
        "metric_name": metric.name,
        "has_previous": from_v is not None,
        "from_version": _metric_version_brief(from_v),
        "to_version": _metric_version_brief(to_v),
        "changed_fields": changed_fields,
        "fields": fields,
        "dimensions": dimensions_diff,
        "joins": joins_diff,
        "components": components_diff,
    }
