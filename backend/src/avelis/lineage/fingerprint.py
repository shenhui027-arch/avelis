"""字段推导指纹。

实体表字段：字段身份（字段 ID，删除后同名重建是新 ID）+ 类型。
外部表 / Catalog 表字段：自身字段身份 + 类型 + 身份映射到的他库字段指纹。
视图字段：视图的规范化定义 + 本列表达式 + 取值来源的指纹 + 视图内全部影响条件（过滤、关联键、分组）及其来源指纹
  + 引用到的表是否仍存在。纳入规范化定义是保守做法：CTE 中间表达式、DISTINCT、LIMIT 等行集语义的任何变化都会改变指纹，
  宁可多复核一次，也不让语义已变的口径继续被当作已发布使用。

因此：视图表达式变化、过滤或关联变化、上游字段被删除或重建、他库字段类型变化，都会改变指纹；
只改格式不会。指纹 status：ok 正常；broken 上游缺失；unknown 证据不全（未解析、来源未采集）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from avelis.connectors.base import sha256_json
from avelis.lineage.sql import PARSER_VERSION
from avelis.models import (
    Asset,
    AssetVersion,
    ColumnFingerprint,
    ColumnVersion,
    Definition,
    IdentityLink,
    LineageEdge,
    ParseResult,
)

BASE_KINDS = {"table", "materialized_view"}
EXTERNAL_KINDS = {"external_table", "catalog_table"}


@dataclass
class Fingerprint:
    fingerprint: str
    status: str
    reason: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)


class GraphState:
    """一次计算所需的全部当前状态，按需从元数据库读入。"""

    def __init__(self, session: Session, asset_ids: set[str] | None = None):
        self.session = session
        self.scope = asset_ids
        self.assets: dict[str, Asset] = {}
        self.versions: dict[str, AssetVersion] = {}
        self.columns: dict[str, dict[str, ColumnVersion]] = {}
        self.definitions: dict[str, Definition] = {}
        self.parses: dict[str, ParseResult] = {}
        self.edges: dict[str, list[LineageEdge]] = {}
        self.links: dict[str, IdentityLink] = {}
        self._root_order = {}
        self._loaded: set[str] = set()
        self._boundary_status: dict[str, str | None] = {}
        self.cached: dict[tuple[str, str], Fingerprint] = {}
        if asset_ids is None:
            self._load(None)
        else:
            ids = list(asset_ids)
            for start in range(0, len(ids), 5000):
                self._load(ids[start : start + 5000])

    def _load(self, ids: list[str] | None) -> None:
        def rows(statement, key=Asset.id):
            if ids is not None:
                statement = statement.where(key.in_(ids))
            return self.session.execute(statement)

        # 旧采集器逐表写入首版；首次观察时间保留原来的快照顺序，也不会随 last_seen 更新而变动。
        first = aliased(AssetVersion)
        for asset, version, observed_at in rows(
            select(Asset, AssetVersion, func.coalesce(first.observed_at, Asset.first_seen_at))
            .select_from(Asset)
            .outerjoin(AssetVersion, AssetVersion.id == Asset.current_version_id)
            .outerjoin(first, (first.asset_id == Asset.id) & (first.version_no == 1))
        ):
            self.assets[asset.id] = asset
            self._root_order[asset.id] = (observed_at, asset.id)
            if version:
                self.versions[version.id] = version
        if ids is not None:
            self._loaded.update(ids)
        for (col,) in rows(
            select(ColumnVersion)
            .join(Asset, Asset.current_version_id == ColumnVersion.asset_version_id)
            .order_by(ColumnVersion.ordinal)
        ):
            self.columns.setdefault(col.asset_version_id, {})[col.name] = col
        for definition, parse in rows(
            select(Definition, ParseResult)
            .join(Asset, Asset.current_version_id == Definition.asset_version_id)
            .outerjoin(
                ParseResult,
                (ParseResult.definition_id == Definition.id) & (ParseResult.parser_version == PARSER_VERSION),
            )
        ):
            self.definitions[definition.asset_version_id] = definition
            if parse:
                self.parses[definition.id] = parse

        upstream = set()
        for (edge,) in rows(
            select(LineageEdge)
            .where(LineageEdge.status == "active", LineageEdge.origin.in_(("parsed", "manual")))
            .order_by(LineageEdge.created_at, LineageEdge.id),
            LineageEdge.target_asset_id,
        ):
            self.edges.setdefault(edge.target_asset_id, []).append(edge)
            if edge.source_asset_id:
                upstream.add(edge.source_asset_id)
        for (link,) in rows(
            select(IdentityLink).where(IdentityLink.superseded_at.is_(None)), IdentityLink.source_asset_id
        ):
            self.links[link.source_asset_id] = link
            if link.target_asset_id:
                upstream.add(link.target_asset_id)
        if self.scope is not None:
            self._load_boundary(upstream - self.scope - self._boundary_status.keys())

    def _load_boundary(self, upstream: set[str]) -> None:
        # 表级边只需要存活状态；列级边优先复用指纹，不展开上游定义和边。
        ids = list(upstream)
        self._boundary_status.update(dict.fromkeys(ids))
        for start in range(0, len(ids), 5000):
            batch = ids[start : start + 5000]
            self._boundary_status.update(
                self.session.execute(select(Asset.id, Asset.status).where(Asset.id.in_(batch))).all()
            )
            for row in self.session.scalars(
                select(ColumnFingerprint).where(
                    ColumnFingerprint.asset_id.in_(batch), ColumnFingerprint.superseded_at.is_(None)
                )
            ):
                self.cached[row.asset_id, row.column_name] = Fingerprint(
                    row.fingerprint, row.status, row.reason, row.detail
                )

    def load_missing(self, asset_id: str) -> None:
        if self.scope is not None and asset_id not in self._loaded:
            self._load([asset_id])

    def is_active(self, asset_id: str | None) -> bool:
        asset = self.assets.get(asset_id)
        return asset.status == "active" if asset else self._boundary_status.get(asset_id) == "active"

    def column(self, asset_id: str, name: str) -> ColumnVersion | None:
        asset = self.assets.get(asset_id)
        if asset is None or asset.status != "active" or not asset.current_version_id:
            return None
        return self.columns.get(asset.current_version_id, {}).get(name)

    def column_names(self, asset_id: str) -> list[str]:
        asset = self.assets[asset_id]
        return list(self.columns.get(asset.current_version_id or "", {}).keys())


def compute_fingerprints(state: GraphState) -> dict[tuple[str, str], Fingerprint]:
    memo: dict[tuple[str, str], Fingerprint] = {}
    active = set()

    def fp(asset_id: str, column: str) -> Fingerprint:
        key = (asset_id, column)
        if key in memo:
            return memo[key]
        if key in state.cached:
            return state.cached[key]
        state.load_missing(asset_id)
        if key in active:
            return Fingerprint(sha256_json(["cycle", asset_id, column]), "unknown", "血缘存在环")
        active.add(key)
        try:
            result = _compute(asset_id, column)
        finally:
            active.discard(key)
        memo[key] = result
        return result

    def _compute(asset_id: str, column: str) -> Fingerprint:
        asset = state.assets.get(asset_id)
        if asset is None or asset.status != "active":
            return Fingerprint(sha256_json(["missing-asset", asset_id, column]), "broken", "上游资产已删除")
        col = state.column(asset_id, column)
        if col is None:
            return Fingerprint(
                sha256_json(["missing-column", asset_id, column]),
                "broken",
                f"字段 {asset.db_name}.{asset.name}.{column} 已不存在",
            )
        if asset.kind in BASE_KINDS or (asset.kind == "table"):
            return Fingerprint(sha256_json(["base", col.column_id, col.data_type]), "ok")
        if asset.kind in EXTERNAL_KINDS:
            return _external(asset, col)
        if asset.kind == "view":
            return _view(asset, column)
        return Fingerprint(
            sha256_json(["opaque", col.column_id, col.data_type]), "unknown", f"{asset.kind} 的字段来源未解析"
        )

    def _external(asset: Asset, col: ColumnVersion) -> Fingerprint:
        own = ["ext", col.column_id, col.data_type]
        link = state.links.get(asset.id)
        if link is None or link.status not in ("confirmed", "candidate") or not link.target_asset_id:
            reason = "外部来源未匹配到他库真实表" if link is None else f"外部来源匹配状态：{link.status}"
            return Fingerprint(
                sha256_json(own + ["unlinked", link.status if link else None]),
                "unknown",
                reason,
                {"link_status": link.status if link else None},
            )
        upstream = fp(link.target_asset_id, col.name)
        status = upstream.status if upstream.status != "ok" else ("ok" if link.status == "confirmed" else "unknown")
        return Fingerprint(
            sha256_json(own + [link.target_asset_id, upstream.fingerprint]),
            status,
            upstream.reason or (None if link.status == "confirmed" else "外部来源仅为候选匹配"),
            {"link_status": link.status, "upstream": [link.target_asset_id, col.name]},
        )

    def _view(asset: Asset, column: str) -> Fingerprint:
        definition = state.definitions.get(asset.current_version_id or "")
        if definition is None:
            return Fingerprint(sha256_json(["no-definition", asset.id, column]), "unknown", "未读到视图定义")
        parse = state.parses.get(definition.id)
        if parse is None or parse.status in ("failed", "unsupported"):
            reason = parse.reason if parse else "定义尚未解析"
            return Fingerprint(sha256_json(["unparsed", definition.canonical_hash, column]), "unknown", reason)
        edges = [e for e in state.edges.get(asset.id, []) if e.target_asset_version_id == asset.current_version_id]
        values = [e for e in edges if e.target_column == column and e.relation.startswith("value_")]
        influences = [e for e in edges if e.target_column is None]
        expression = next((c["expression"] for c in parse.details.get("columns", []) if c["name"] == column), None)
        statuses, reasons, parts_v, parts_i = [], [], [], []
        for edge in values + influences:
            if edge.relation == "table":
                if not state.is_active(edge.source_asset_id):
                    statuses.append("broken" if edge.source_asset_id else "unknown")
                    reasons.append(f"来源表 {edge.source_ref} " + ("已删除" if edge.source_asset_id else "未采集"))
                parts_i.append(["table", edge.source_asset_id or edge.source_ref])
                continue
            if edge.source_asset_id is None:
                statuses.append("unknown")
                reasons.append(f"来源 {edge.source_ref} 未采集")
                part = ["unresolved", edge.source_ref, edge.source_column]
            else:
                up = fp(edge.source_asset_id, edge.source_column or "")
                statuses.append(up.status)
                if up.reason:
                    reasons.append(up.reason)
                part = [edge.source_asset_id, edge.source_column, up.fingerprint]
            if edge.target_column is None:
                parts_i.append([edge.relation, edge.expression, *part])
            else:
                parts_v.append([edge.relation, *part])
        if parse.status == "partial":
            statuses.append("unknown")
            reasons.append(parse.reason or "部分解析")
        status = "broken" if "broken" in statuses else "unknown" if "unknown" in statuses else "ok"
        digest = sha256_json(
            ["view", definition.canonical_hash, expression, sorted(map(str, parts_v)), sorted(map(str, parts_i))]
        )
        return Fingerprint(
            digest,
            status,
            "；".join(dict.fromkeys(reasons)) or None,
            {"expression": expression, "value_sources": len(values), "influences": len(influences)},
        )

    # 环的递归入口依赖遍历顺序。限定范围和全量查询使用同一顺序。
    for asset_id in sorted(state.assets, key=state._root_order.__getitem__):
        asset = state.assets[asset_id]
        if asset.status != "active" or not asset.current_version_id:
            continue
        for name in state.column_names(asset.id):
            fp(asset.id, name)
    return memo if state.scope is None else {key: fp for key, fp in memo.items() if key[0] in state.scope}
