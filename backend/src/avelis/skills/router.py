"""两级渐进式按需技能路由（L1 紧凑目录索引与确定性评分，对标 Picus）。

职责：
1. 从已发布且当前用户已启用的技能元数据构建轻量 L1 目录索引（不注入 SKILL.md 正文，消除上下文膨胀）；
2. 强制执行发布态与业务域权限过滤（未发布或跨业务域越权技能一律拒绝并记录）；
3. 结合问题、选中上下文、业务域、显式指定 skills=[...] 与技能元数据（name、summary、triggers、tags、
   scenarios、priority）进行确定性路由评分；显式指定技能置顶直通，同时自动推荐高相关候选技能；
4. 严格受条数与字符/Token 预算约束，输出紧凑 L1 提示块与可观测遥测（skills_indexed / skills_routed）。
"""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from html import escape
from typing import Any

from sqlalchemy import select

from avelis.governance import access
from avelis.models import Domain

DEFAULT_MAX_INDEXED = 24
DEFAULT_MAX_ROUTED = 3
DEFAULT_CHAR_BUDGET = 3200
DEFAULT_TOKEN_BUDGET = 1200
DEFAULT_MIN_AUTO_SCORE = 25.0
MAX_SUMMARY_CHARS = 180

PUBLISHED_SKILL_STATUSES = frozenset({"listed", "published"})
PUBLISHED_VERSION_STATUSES = frozenset({"approved", "published"})

_ASCII_WORD_RE = re.compile(r"[a-z0-9]{2,}")
_IDENT_RE = re.compile(r"[a-z0-9_/-]{2,}")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_SPLIT_LIST_RE = re.compile(r"[,;\r\n|]+")


def estimate_tokens(text: str) -> int:
    """保守估算文本 token 数（CJK 按 ~1 字符/token，ASCII 约 4 字符/token）。"""
    if not text:
        return 0
    cjk = sum(len(run) for run in _CJK_RUN_RE.findall(text))
    other = max(0, len(text) - cjk)
    return cjk + (other + 3) // 4


def _one_line(text: str, *, max_chars: int | None = None) -> str:
    compact = " ".join((text or "").split())
    if max_chars is not None and len(compact) > max_chars:
        return compact[: max(1, max_chars - 1)].rstrip() + "…"
    return compact


def _parse_str_list(value: Any) -> tuple[str, ...]:
    items: list[str] = []
    if isinstance(value, str):
        for part in _SPLIT_LIST_RE.split(value):
            cleaned = part.strip()
            if cleaned:
                items.append(cleaned)
    elif isinstance(value, (list, tuple, set)):
        for elem in value:
            if isinstance(elem, str):
                cleaned = elem.strip()
                if cleaned:
                    items.append(cleaned)
    return tuple(dict.fromkeys(items))


def _parse_priority(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return max(-100, min(100, int(value)))
    if isinstance(value, str):
        try:
            return max(-100, min(100, int(value.strip())))
        except ValueError:
            return 0
    return 0


def _grams(text: str) -> set[str]:
    lowered = (text or "").lower()
    out = set(_ASCII_WORD_RE.findall(lowered.replace("_", " ").replace("-", " ")))
    out |= set(_IDENT_RE.findall(lowered))
    for run in _CJK_RUN_RE.findall(lowered):
        if len(run) == 1:
            out.add(run)
        else:
            out |= {run[i : i + 2] for i in range(len(run) - 1)}
    return out


def _tokens_for_glob(text: str) -> set[str]:
    lowered = (text or "").lower()
    tokens = set(re.findall(r"[a-z0-9_.:-]+", lowered))
    for run in _CJK_RUN_RE.findall(lowered):
        tokens.add(run)
    return tokens


@dataclass(frozen=True)
class SkillMeta:
    """标准化后的技能 L1 元数据。"""

    skill_id: str
    name: str
    version: int
    version_id: str
    summary: str
    title: str
    tags: tuple[str, ...] = ()
    triggers: tuple[str, ...] = ()
    scenarios: tuple[str, ...] = ()
    domains: tuple[str, ...] = ()
    priority: int = 0
    status: str = "listed"
    version_status: str = "approved"
    files: tuple[dict[str, Any], ...] = ()
    has_scripts: bool = False
    line_count: int = 0


def normalize_skill_meta(entry: dict[str, Any]) -> SkillMeta:
    """兼容完整数据库行、frontmatter 扩展字段与历史精简字典。"""
    frontmatter = entry.get("frontmatter") if isinstance(entry.get("frontmatter"), dict) else {}
    metadata = frontmatter.get("metadata") if isinstance(frontmatter.get("metadata"), dict) else {}

    name = str(entry.get("name") or frontmatter.get("name") or "").strip()
    raw_summary = (
        entry.get("summary")
        or frontmatter.get("summary")
        or metadata.get("summary")
        or entry.get("description")
        or frontmatter.get("description")
        or ""
    )
    title = str(entry.get("title") or metadata.get("title") or frontmatter.get("title") or name).strip()

    tags = tuple(
        dict.fromkeys(
            [
                *_parse_str_list(entry.get("tags")),
                *_parse_str_list(frontmatter.get("tags")),
                *_parse_str_list(metadata.get("tags")),
                *_parse_str_list(metadata.get("category")),
            ]
        )
    )
    triggers = tuple(
        dict.fromkeys(
            [
                *_parse_str_list(entry.get("triggers")),
                *_parse_str_list(frontmatter.get("triggers")),
                *_parse_str_list(metadata.get("triggers")),
                *_parse_str_list(metadata.get("avelis-triggers")),
            ]
        )
    )
    scenarios = tuple(
        dict.fromkeys(
            [
                *_parse_str_list(entry.get("scenarios")),
                *_parse_str_list(entry.get("when_to_use")),
                *_parse_str_list(frontmatter.get("scenarios")),
                *_parse_str_list(frontmatter.get("when_to_use")),
                *_parse_str_list(metadata.get("scenarios")),
                *_parse_str_list(metadata.get("when_to_use")),
            ]
        )
    )
    domains = tuple(
        dict.fromkeys(
            [
                *_parse_str_list(entry.get("domains")),
                *_parse_str_list(entry.get("domain")),
                *_parse_str_list(entry.get("domain_id")),
                *_parse_str_list(frontmatter.get("domains")),
                *_parse_str_list(frontmatter.get("domain")),
                *_parse_str_list(metadata.get("domains")),
                *_parse_str_list(metadata.get("domain")),
            ]
        )
    )
    priority_raw = (
        entry["priority"] if "priority" in entry else frontmatter.get("priority", metadata.get("priority", 0))
    )
    status = str(entry.get("status") or "listed").strip().lower()
    version_status = str(entry.get("version_status") or "approved").strip().lower()

    raw_files = entry.get("files") if isinstance(entry.get("files"), list) else []
    files = tuple(dict(f) for f in raw_files if isinstance(f, dict) and f.get("path"))

    return SkillMeta(
        skill_id=str(entry.get("skill_id") or entry.get("id") or name),
        name=name,
        version=int(entry.get("version") or 1),
        version_id=str(entry.get("version_id") or ""),
        summary=_one_line(str(raw_summary), max_chars=MAX_SUMMARY_CHARS),
        title=_one_line(title, max_chars=80) or name,
        tags=tags,
        triggers=triggers,
        scenarios=scenarios,
        domains=domains,
        priority=_parse_priority(priority_raw),
        status=status,
        version_status=version_status,
        files=files,
        has_scripts=bool(entry.get("has_scripts", False)),
        line_count=int(entry.get("line_count") or 0),
    )


def is_skill_authorized(
    meta: SkillMeta,
    *,
    allowed_domains: set[str] | None = None,
    allowed_domain_names: set[str] | None = None,
    is_admin: bool = False,
) -> tuple[bool, str | None]:
    """校验技能发布态与业务域访问权限。

    - 未上架/未批准的技能一律拒绝（reason="not_published"）；
    - 声明了 domains 的技能仅允许管理员或拥有对应业务域权限的用户访问（fail-closed，reason="domain_forbidden"）；
    - 未声明 domains 的全局技能对所有已启用该技能的用户可见。
    """
    if meta.status not in PUBLISHED_SKILL_STATUSES or meta.version_status not in PUBLISHED_VERSION_STATUSES:
        return False, "not_published"
    if not meta.domains or is_admin:
        return True, None
    allowed_norm: set[str] = set()
    if allowed_domains is not None:
        allowed_norm.update(item.strip().lower() for item in allowed_domains if isinstance(item, str) and item.strip())
    if allowed_domain_names is not None:
        allowed_norm.update(
            item.strip().lower() for item in allowed_domain_names if isinstance(item, str) and item.strip()
        )
    if not allowed_norm:
        return False, "domain_forbidden"
    skill_domains_norm = {d.strip().lower() for d in meta.domains if d.strip()}
    if skill_domains_norm & allowed_norm:
        return True, None
    return False, "domain_forbidden"


def resolve_user_domain_scope(session: Any, user: Any) -> tuple[set[str], set[str], bool]:
    """安全获取用户可访问的业务域 ID 集合、业务域名称集合及管理员标记。"""
    if session is None or user is None:
        return set(), set(), False
    try:
        admin = bool(access.is_admin(session, user))
        ids = set(access.domain_ids(session, user) or set())
    except Exception:  # noqa: BLE001 - 兼容轻量测试替身会话
        return set(), set(), False
    names: set[str] = set()
    if ids and hasattr(session, "scalars"):
        try:
            for item in session.scalars(select(Domain.name).where(Domain.id.in_(ids))):
                if isinstance(item, str) and item.strip():
                    names.add(item.strip())
        except Exception:  # noqa: BLE001 - 测试内存替身可能无 Domain 表
            pass
    return ids, names, admin


@dataclass
class SkillRoutingContext:
    """L1 技能路由输入上下文。"""

    question: str = ""
    explicit_skills: list[str] = field(default_factory=list)
    selected_domains: list[str] = field(default_factory=list)
    selected_metrics: list[str] = field(default_factory=list)
    selected_tags: list[str] = field(default_factory=list)
    context_text: str = ""
    allowed_domains: set[str] | None = None
    allowed_domain_names: set[str] | None = None
    is_admin: bool = False


def build_routing_context(
    question: str,
    *,
    explicit_skills: Sequence[str] | None = None,
    selections: Sequence[dict[str, Any]] | None = None,
    page_context: dict[str, Any] | None = None,
    scope: Any = None,
    catalog: Any = None,
    allowed_domains: set[str] | None = None,
    allowed_domain_names: set[str] | None = None,
    is_admin: bool = False,
) -> SkillRoutingContext:
    """从问题、选中上下文、页面状态、范围与可见口径构建标准化路由上下文。"""
    selected_domains: list[str] = []
    selected_metrics: list[str] = []
    selected_tags: list[str] = []
    context_parts: list[str] = []

    if scope is not None:
        if hasattr(scope, "model_dump"):
            scope_dict = scope.model_dump()
        elif isinstance(scope, dict):
            scope_dict = scope
        elif hasattr(scope, "__dict__"):
            scope_dict = vars(scope)
        else:
            scope_dict = {}
        qtype = scope_dict.get("question_type")
        if isinstance(qtype, str) and qtype.strip():
            selected_tags.append(qtype.strip())
        for code in scope_dict.get("metric_codes") or []:
            if isinstance(code, str) and code.strip():
                selected_metrics.append(code.strip())
        for dim in scope_dict.get("dimensions") or []:
            if isinstance(dim, str) and dim.strip():
                context_parts.append(dim.strip())
        for flt in scope_dict.get("filters") or []:
            if isinstance(flt, dict):
                if flt.get("dimension"):
                    context_parts.append(str(flt["dimension"]))
                for val in flt.get("values") or []:
                    context_parts.append(str(val))

    if catalog is not None and selected_metrics:
        versions = getattr(catalog, "versions", None) or {}
        for code in selected_metrics:
            pair = versions.get(code)
            if not pair:
                continue
            metric = pair[0]
            domain_id = getattr(metric, "domain_id", None)
            if isinstance(domain_id, str) and domain_id.strip():
                selected_domains.append(domain_id.strip())
            metric_name = getattr(metric, "name", None)
            if isinstance(metric_name, str) and metric_name.strip():
                context_parts.append(metric_name.strip())

    for sel in selections or []:
        if not isinstance(sel, dict):
            continue
        for key in ("kind", "dimension", "label", "quote", "dataset_ref"):
            val = sel.get(key)
            if isinstance(val, str) and val.strip():
                if key == "kind":
                    selected_tags.append(val.strip())
                else:
                    context_parts.append(val.strip())
        for member in sel.get("members") or []:
            if isinstance(member, str) and member.strip():
                context_parts.append(member.strip())
        if sel.get("domain_id"):
            selected_domains.append(str(sel["domain_id"]))
        if sel.get("domain"):
            selected_domains.append(str(sel["domain"]))

    if isinstance(page_context, dict):
        for key in ("page", "route", "title", "view"):
            val = page_context.get(key)
            if isinstance(val, str) and val.strip():
                selected_tags.append(val.strip())
                context_parts.append(val.strip())
        for key in ("domain_id", "domain"):
            val = page_context.get(key)
            if isinstance(val, str) and val.strip():
                selected_domains.append(val.strip())
        host_state = page_context.get("host_state")
        if isinstance(host_state, dict):
            for key in ("page", "domain_id", "domain", "metric_code", "asset", "node", "view"):
                val = host_state.get(key)
                if isinstance(val, str) and val.strip():
                    if key in ("domain_id", "domain"):
                        selected_domains.append(val.strip())
                    elif key == "metric_code":
                        selected_metrics.append(val.strip())
                    else:
                        context_parts.append(val.strip())

    return SkillRoutingContext(
        question=(question or "").strip(),
        explicit_skills=list(
            dict.fromkeys(s.strip() for s in (explicit_skills or []) if isinstance(s, str) and s.strip())
        ),
        selected_domains=list(dict.fromkeys(selected_domains)),
        selected_metrics=list(dict.fromkeys(selected_metrics)),
        selected_tags=list(dict.fromkeys(selected_tags)),
        context_text=" ".join(context_parts),
        allowed_domains=allowed_domains,
        allowed_domain_names=allowed_domain_names,
        is_admin=is_admin,
    )


@dataclass(frozen=True)
class RoutedSkill:
    """单个技能的路由评分结果。"""

    meta: SkillMeta
    score: float
    relevance_score: float
    explicit: bool
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.meta.name,
            "version": self.meta.version,
            "score": round(self.score, 2),
            "relevance_score": round(self.relevance_score, 2),
            "explicit": self.explicit,
            "reasons": list(self.reasons),
            "priority": self.meta.priority,
            "domains": list(self.meta.domains),
        }


@dataclass(frozen=True)
class SkillRouteResult:
    """L1 技能路由与紧凑索引结果。"""

    indexed: tuple[RoutedSkill, ...]
    routed: tuple[RoutedSkill, ...]
    denied: tuple[dict[str, str], ...]
    total_authorized: int
    omitted_count: int
    prompt_block: str
    estimated_chars: int
    estimated_tokens: int

    @property
    def skills_indexed(self) -> list[str]:
        return [item.meta.name for item in self.indexed]

    @property
    def skills_routed(self) -> list[str]:
        return [item.meta.name for item in self.routed]

    def telemetry(self) -> dict[str, Any]:
        return {
            "skills_indexed": self.skills_indexed,
            "skills_routed": self.skills_routed,
            "total_authorized": self.total_authorized,
            "omitted_count": self.omitted_count,
            "estimated_chars": self.estimated_chars,
            "estimated_tokens": self.estimated_tokens,
            "denied": [dict(d) for d in self.denied],
            "routed_details": [item.to_dict() for item in self.routed],
        }


def _match_trigger(pattern: str, text_lower: str, tokens: set[str]) -> bool:
    pat = pattern.strip().lower()
    if not pat:
        return False
    has_glob = any(ch in pat for ch in ("*", "?", "["))
    if has_glob:
        if any(fnmatch.fnmatchcase(tok, pat) for tok in tokens):
            return True
        return fnmatch.fnmatchcase(text_lower, pat)
    if pat in text_lower:
        return True
    return pat in tokens


def _score_skill(
    meta: SkillMeta,
    context: SkillRoutingContext,
    *,
    explicit_rank: int | None,
    combined_lower: str,
    combined_grams: set[str],
    combined_tokens: set[str],
    selected_domains_lower: set[str],
    selected_tags_lower: set[str],
) -> RoutedSkill:
    reasons: list[str] = []
    relevance = 0.0

    # 1. 名称/标题直接命中
    name_lower = meta.name.lower()
    title_lower = meta.title.lower()
    if name_lower and (name_lower in combined_lower or name_lower.replace("-", " ") in combined_lower):
        relevance += 120.0
        reasons.append("name")
    elif title_lower and title_lower != name_lower and len(title_lower) >= 2 and title_lower in combined_lower:
        relevance += 100.0
        reasons.append("title")

    # 2. Trigger 规则命中（支持 glob 模式与词组触发）
    trigger_hits = 0
    for trigger in meta.triggers:
        if _match_trigger(trigger, combined_lower, combined_tokens):
            trigger_hits += 1
    if trigger_hits:
        relevance += min(160.0, trigger_hits * 80.0)
        reasons.append("trigger")

    # 3. 业务域亲和度命中
    skill_domains_lower = {d.strip().lower() for d in meta.domains if d.strip()}
    if skill_domains_lower and (skill_domains_lower & selected_domains_lower):
        relevance += 55.0
        reasons.append("domain")

    # 4. Tags 与适用场景命中
    tag_hits = 0
    for tag in meta.tags:
        tag_l = tag.strip().lower()
        if not tag_l:
            continue
        if tag_l in selected_tags_lower or tag_l in combined_lower or tag_l in combined_tokens:
            tag_hits += 1
    if tag_hits:
        relevance += min(90.0, tag_hits * 35.0)
        reasons.append("tag")

    scenario_hits = 0
    for sc in meta.scenarios:
        sc_l = sc.strip().lower()
        if not sc_l:
            continue
        if sc_l in combined_lower:
            scenario_hits += 1
        else:
            sc_grams = _grams(sc_l)
            if sc_grams and len(sc_grams & combined_grams) >= max(2, min(3, len(sc_grams))):
                scenario_hits += 1
    if scenario_hits:
        relevance += min(80.0, scenario_hits * 40.0)
        reasons.append("scenario")

    # 5. 摘要/描述词法与二元组重叠
    if combined_grams:
        meta_text = " ".join([meta.name.replace("-", " "), meta.title, meta.summary, *meta.tags, *meta.scenarios])
        meta_grams = _grams(meta_text)
        overlap = combined_grams & meta_grams
        if overlap:
            ratio = len(overlap) / max(1, min(len(combined_grams), 12))
            kw_score = min(45.0, len(overlap) * 8.0 + ratio * 20.0)
            relevance += kw_score
            reasons.append("keyword")

    explicit = explicit_rank is not None
    if explicit:
        reasons.insert(0, "explicit")
        # 显式指定技能置顶直通，保留用户声明顺序
        total_score = 10_000.0 - explicit_rank * 10.0 + relevance + meta.priority * 0.5
    else:
        total_score = relevance + (meta.priority * 0.5 if relevance > 0 else meta.priority * 0.05)

    return RoutedSkill(
        meta=meta,
        score=total_score,
        relevance_score=relevance,
        explicit=explicit,
        reasons=tuple(dict.fromkeys(reasons)),
    )


def _format_index_entry(item: RoutedSkill, *, is_routed: bool, max_summary: int = MAX_SUMMARY_CHARS) -> str:
    meta = item.meta
    attrs = [f'name="{escape(meta.name)}"']
    if item.explicit:
        attrs.append('pin="explicit"')
    elif is_routed:
        attrs.append('recommended="true"')
    if meta.priority:
        attrs.append(f'priority="{meta.priority}"')
    if meta.domains:
        attrs.append(f'domains="{escape(",".join(meta.domains[:3]))}"')
    summary = _one_line(meta.summary, max_chars=max_summary)
    extras: list[str] = []
    if meta.tags:
        extras.append("tags:" + ",".join(meta.tags[:4]))
    if meta.scenarios:
        extras.append("when:" + _one_line(meta.scenarios[0], max_chars=60))
    if is_routed and item.reasons:
        extras.append("match:" + ",".join(item.reasons[:3]))
    extra_str = f" | {'; '.join(extras)}" if extras else ""
    return f"<skill {' '.join(attrs)}>{escape(summary + extra_str)}</skill>"


def route_skills(
    catalog_entries: Iterable[dict[str, Any]],
    context: SkillRoutingContext,
    *,
    max_indexed: int = DEFAULT_MAX_INDEXED,
    max_routed: int = DEFAULT_MAX_ROUTED,
    char_budget: int = DEFAULT_CHAR_BUDGET,
    token_budget: int = DEFAULT_TOKEN_BUDGET,
    min_auto_score: float = DEFAULT_MIN_AUTO_SCORE,
) -> SkillRouteResult:
    """执行 L1 确定性路由评分并构造受预算约束的紧凑目录索引。"""
    normalized: list[SkillMeta] = []
    seen_names: set[str] = set()
    for raw in catalog_entries or []:
        if not isinstance(raw, dict):
            continue
        meta = normalize_skill_meta(raw)
        if not meta.name or meta.name in seen_names:
            continue
        seen_names.add(meta.name)
        normalized.append(meta)

    authorized: list[SkillMeta] = []
    denied: list[dict[str, str]] = []
    for meta in normalized:
        ok, reason = is_skill_authorized(
            meta,
            allowed_domains=context.allowed_domains,
            allowed_domain_names=context.allowed_domain_names,
            is_admin=context.is_admin,
        )
        if ok:
            authorized.append(meta)
        else:
            denied.append({"name": meta.name, "reason": reason or "unauthorized"})

    authorized_names = {m.name for m in authorized}
    denied_names = {d["name"] for d in denied}
    for exp_name in context.explicit_skills:
        if exp_name not in authorized_names and exp_name not in denied_names:
            denied.append({"name": exp_name, "reason": "not_available"})

    if not authorized:
        return SkillRouteResult(
            indexed=(),
            routed=(),
            denied=tuple(denied),
            total_authorized=0,
            omitted_count=0,
            prompt_block="",
            estimated_chars=0,
            estimated_tokens=0,
        )

    explicit_order = {name: idx for idx, name in enumerate(context.explicit_skills)}
    combined_text = " ".join(
        part
        for part in (
            context.question,
            context.context_text,
            " ".join(context.selected_metrics),
            " ".join(context.selected_tags),
        )
        if part
    )
    combined_lower = combined_text.lower()
    combined_grams = _grams(combined_text)
    combined_tokens = _tokens_for_glob(combined_text) | {
        item.lower() for item in (*context.selected_metrics, *context.selected_tags)
    }
    selected_domains_lower = {d.strip().lower() for d in context.selected_domains if d.strip()}
    selected_tags_lower = {t.strip().lower() for t in context.selected_tags if t.strip()}

    scored = [
        _score_skill(
            meta,
            context,
            explicit_rank=explicit_order.get(meta.name),
            combined_lower=combined_lower,
            combined_grams=combined_grams,
            combined_tokens=combined_tokens,
            selected_domains_lower=selected_domains_lower,
            selected_tags_lower=selected_tags_lower,
        )
        for meta in authorized
    ]
    # 确定性排序：显式置顶（保持声明顺序）→ 总分降序 → 优先级降序 → 名称升序
    scored.sort(
        key=lambda item: (
            0 if item.explicit else 1,
            explicit_order.get(item.meta.name, 0) if item.explicit else 0,
            -item.score,
            -item.meta.priority,
            item.meta.name,
        )
    )

    explicit_items = [item for item in scored if item.explicit]
    auto_slots = max(0, max_routed - len(explicit_items))
    auto_items = [item for item in scored if not item.explicit and item.relevance_score >= min_auto_score][:auto_slots]
    routed = tuple([*explicit_items, *auto_items])
    routed_names = {item.meta.name for item in routed}

    # 构建受条数、字符与 token 三重预算约束的 L1 紧凑目录
    header = f'<available_skills mode="on_demand" total_authorized="{len(authorized)}" routed="{len(routed)}">'
    footer_template = "\n</available_skills>"
    overflow_reserve = 110  # 预留截断提示空间

    indexed_items: list[RoutedSkill] = []
    lines: list[str] = [header]
    used_chars = len(header) + len(footer_template)
    used_tokens = estimate_tokens(header + footer_template)

    effective_max_indexed = max(0, max_indexed)
    for idx, item in enumerate(scored):
        if len(indexed_items) >= effective_max_indexed:
            break
        remaining_after = len(scored) - (idx + 1)
        reserve = overflow_reserve if remaining_after > 0 else 0
        line = _format_index_entry(item, is_routed=item.meta.name in routed_names)
        add_chars = len(line) + 1
        add_tokens = estimate_tokens(line) + 1

        fits_chars = char_budget <= 0 or (used_chars + add_chars + reserve) <= char_budget
        fits_tokens = token_budget <= 0 or (used_tokens + add_tokens + (reserve // 2)) <= token_budget
        if not (fits_chars and fits_tokens):
            # 尝试用更短摘要容纳显式或高分推荐条目
            if item.explicit or not indexed_items:
                short_line = _format_index_entry(item, is_routed=item.meta.name in routed_names, max_summary=48)
                short_chars = len(short_line) + 1
                short_tokens = estimate_tokens(short_line) + 1
                if (char_budget <= 0 or used_chars + short_chars <= char_budget) and (
                    token_budget <= 0 or used_tokens + short_tokens <= token_budget
                ):
                    lines.append(short_line)
                    indexed_items.append(item)
                    used_chars += short_chars
                    used_tokens += short_tokens
                    continue
            break

        lines.append(line)
        indexed_items.append(item)
        used_chars += add_chars
        used_tokens += add_tokens

    omitted = max(0, len(authorized) - len(indexed_items))
    if omitted > 0:
        lines.append(
            f'<overflow count="{omitted}">另有 {omitted} 个已授权技能未展开，'
            "按需调用 load_skill(name) 获取完整指南。</overflow>"
        )
    lines.append("</available_skills>")
    prompt_block = "\n".join(lines)
    return SkillRouteResult(
        indexed=tuple(indexed_items),
        routed=routed,
        denied=tuple(denied),
        total_authorized=len(authorized),
        omitted_count=omitted,
        prompt_block=prompt_block,
        estimated_chars=len(prompt_block),
        estimated_tokens=estimate_tokens(prompt_block),
    )


def format_on_demand_guidance(route: SkillRouteResult) -> str:
    """生成面向推理智能体的紧凑 L1 技能提示块（不含完整 SKILL.md 正文）。"""
    if not route.prompt_block:
        return ""
    parts = [
        "可用技能目录（L1 紧凑索引，正文未预加载以节省上下文；脚本只读不执行）：",
        route.prompt_block,
    ]
    explicit_names = [item.meta.name for item in route.routed if item.explicit]
    auto_names = [item.meta.name for item in route.routed if not item.explicit]
    hints: list[str] = []
    if explicit_names:
        hints.append(
            f"用户显式指定了技能 {', '.join(explicit_names)}，请优先调用 load_skill(name) 按需加载其完整方法。"
        )
    if auto_names:
        hints.append(
            f"系统按当前问题与上下文推荐候选技能 {', '.join(auto_names)}；"
            "如需采用请调用 load_skill(name, section=...) 按需加载。"
        )
    if not hints:
        hints.append(
            "如目录中有与当前问题相关的技能，可按需调用 load_skill(name, section=...) 加载全文或指定章节，"
            "或用 read_skill_reference(name, path) 读取附带参考文档。"
        )
    parts.append(" ".join(hints))
    return "\n".join(parts)
