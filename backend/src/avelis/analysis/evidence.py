"""提议项与报告的依据（v1.3 T4-B）：引用是怎么找到的、查看者能看到什么。

- annotate_found_by：生成提议时给每个引用标出来源
  （来源闭包、参考表及其命中理由、已核验查询、经验、模型推断、已发布口径）。
- describe_refs：返回运行视图时按当前查看者的权限把引用解析为名称、数据源与版本；无权或已不存在的对象不泄露名称与理由。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any

from sqlalchemy.orm import Session
from sqlglot import exp, parse_one
from sqlglot.errors import ParseError, TokenError

from avelis.governance import access, vqr
from avelis.models import Asset, Datasource, Experience, Metric, MetricVersion, User, VerifiedQuery

FOUND_BY = ("source_closure", "reference_table", "vqr", "experience", "model_inferred", "published_metric")


def annotate_found_by(
    refs: Iterable[Mapping[str, Any]],
    *,
    closure_ids: set[str],
    reference_tables: Mapping[str, list[str]],
    vqr_asset_ids: Mapping[str, str],
    experience_asset_ids: Mapping[str, tuple[str, int]],
) -> list[dict[str, Any]]:
    """返回新列表（不改入参）。资产引用按优先级判定：来源闭包 > 参考表（附 via）> 已核验查询（附 vqr_id）
    > 经验（附 experience_id、experience_version）> 模型推断；口径引用一律为 published_metric。"""
    annotated = []
    for ref in refs:
        item = dict(ref)
        object_type, object_id = item.get("object_type"), item.get("object_id")
        item["found_by"] = "model_inferred"
        if object_type in ("metric", "metric_version"):
            item["found_by"] = "published_metric"
        elif object_type == "asset" and isinstance(object_id, str):
            if object_id in closure_ids:
                item["found_by"] = "source_closure"
            elif object_id in reference_tables:
                item.update(found_by="reference_table", via=list(reference_tables[object_id]))
            elif object_id in vqr_asset_ids:
                item.update(found_by="vqr", vqr_id=vqr_asset_ids[object_id])
            elif object_id in experience_asset_ids:
                experience_id, version = experience_asset_ids[object_id]
                item.update(found_by="experience", experience_id=experience_id, experience_version=version)
        annotated.append(item)
    return annotated


def describe_refs(session: Session, user: User, refs: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """把带 found_by 的引用解析为可展示的依据。

    资产：access.can_read_asset 为真时 visible=True、label=“库.表”（db_name.name）、datasource=数据源名、
    保留 found_by 与 via；否则（无权或对象不存在）只返回 object_type、object_id、visible=False、label=None、
    datasource=None、found_by、via=[]。口径：所属业务域在 access.domain_ids 内时 label=“名称（编码）”、
    metric_id 为所属口径（口径版本引用据此链接到口径页）、version 取引用里的版本号；否则同样隐藏。
    其余键（vqr_id、experience_id…）只在可见时保留。
    """
    described = []
    allowed = None
    for ref in refs:
        object_type, object_id = ref.get("object_type"), ref.get("object_id")
        default_source = "published_metric" if object_type in ("metric", "metric_version") else "model_inferred"
        item = {
            "object_type": object_type,
            "object_id": object_id,
            "visible": False,
            "label": None,
            "datasource": None,
            "found_by": ref.get("found_by") or default_source,
            "via": [],
        }
        described.append(item)
        if not isinstance(object_id, str) or not object_id:
            continue
        if allowed is None:
            allowed = access.domain_ids(session, user)
        if object_type == "asset":
            asset = session.get(Asset, object_id)
            if asset is not None and access.can_read_asset(session, user, asset, allowed):
                datasource = session.get(Datasource, asset.datasource_id) if asset.datasource_id else None
                item.update(
                    visible=True,
                    label=f"{asset.db_name}.{asset.name}",
                    datasource=datasource.name if datasource is not None else None,
                )
        elif object_type in ("metric", "metric_version"):
            version = session.get(MetricVersion, object_id) if object_type == "metric_version" else None
            metric_id = object_id if object_type == "metric" else (version.metric_id if version else None)
            metric = session.get(Metric, metric_id) if metric_id else None
            if metric is not None and metric.domain_id in allowed:
                item.update(visible=True, label=f"{metric.name}（{metric.code}）", metric_id=metric.id)
                if version is not None:
                    item["version"] = version.version_no
        elif object_type == "experience" and access.can_see_object(session, user, object_type, object_id, allowed):
            experience = session.get(Experience, object_id)
            item.update(visible=True, label=experience.id, version=experience.current_version, scope=experience.scope)
        elif object_type == "verified_query" and access.can_see_object(session, user, object_type, object_id, allowed):
            query = session.get(VerifiedQuery, object_id)
            item.update(visible=True, label=query.title, status=query.status)
        if item["visible"]:
            item["via"] = list(ref.get("via") or [])
            for key in ("version", "vqr_id", "experience_id", "experience_version"):
                if key in ref:
                    item[key] = ref[key]
    return described


def assets_from_vqr(recalled: Iterable[Mapping[str, Any]], resolve: Callable[[str], str | None]) -> dict[str, str]:
    """召回的标准查询 → {资产 id: VQR 编号}。

    recalled 是 recall_vqr 的结果（含 id、sql_text、dialect）；解析每条 SQL 引用的表（不含 CTE 名），
    把“库.表”（写明 Catalog 时只用“Catalog.库.表”）交给 resolve 换成资产 id，resolve 返回 None 的跳过；
    同一资产被多条命中时取先出现的那条。解析失败的条目跳过，不抛异常。
    """
    assets: dict[str, str] = {}
    for query in recalled:
        if not (query_id := query.get("id")) or not (sql := query.get("sql_text")):
            continue
        dialect = (query.get("dialect") or "").strip().lower() or "postgres"
        try:
            statement = parse_one(sql, read=vqr._DIALECT_ALIASES.get(dialect, dialect))
        except (ParseError, TokenError, ValueError):
            continue
        if not isinstance(statement, exp.Query):
            continue
        for table in statement.find_all(exp.Table):
            # CTE 引用没有库名前缀，无法确定库的实体表同样跳过。
            if not table.db or not isinstance(table.this, exp.Identifier):
                continue
            # 写明 Catalog 的只按全名对应，找不到就跳过，不退回“库.表”去匹配别的 Catalog 里的同名表。
            name = f"{table.db}.{table.name}"
            asset_id = resolve(f"{table.catalog}.{name}" if table.catalog else name)
            if asset_id is not None:
                assets.setdefault(asset_id, query_id)
    return assets
