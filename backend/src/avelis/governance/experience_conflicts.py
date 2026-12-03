"""经验重复与冲突的确定性检测与人工裁决（ADR 0024）。

检测只用经验正文、类型、引用与适用条件，不读业务数据、不调模型；裁决由人做，个人经验立即生效，
业务域经验的合并与各自保留生成待复核经验，裁决结果全部通过复核后才替代原经验。
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from avelis import audit
from avelis.db import new_id, utcnow
from avelis.governance import access, experiences
from avelis.governance.errors import Conflict, Forbidden, GovernanceError, Invalid, NotFound
from avelis.i18n import Msg
from avelis.models import Experience, ExperienceArbitration, ExperienceVersion, MetricVersion, User

DUPLICATE_SIMILARITY = 0.6
CONFLICT_SIMILARITY = 0.3
POOL_LIMIT = 500
APPLIES_WHEN_CHARS = 300
NEGATIVE_PREFIX = "否决："

Category = Literal["duplicate", "conflict"]
Decision = Literal["merge", "keep_both", "keep_a", "keep_b", "dismiss"]
PoolScope = Literal["personal", "domain"]

DECISIONS: tuple[str, ...] = ("merge", "keep_both", "keep_a", "keep_b", "dismiss")
_CJK = "一-鿿"
_WORDS = re.compile(rf"[{_CJK}]+|[^\W{_CJK}]+")
_NEGATIVE = unicodedata.normalize("NFKC", NEGATIVE_PREFIX)


def _fold(text: str | None) -> str:
    return unicodedata.normalize("NFKC", text or "").casefold()


def normalize(text: str) -> str:
    """NFKC + casefold，去掉所有非字母数字字符（含空白与中英文标点）；用于“规范化后相同”。"""
    return "".join(ch for ch in _fold(text) if ch.isalnum())


def tokens(text: str) -> set[str]:
    """NFKC + casefold 后：拉丁字母、数字与下划线（及其他非汉字文字）按整词；连续汉字按相邻两字（单字成词时取单字）。"""
    result: set[str] = set()
    for word in _WORDS.findall(_fold(text)):
        if "一" <= word[0] <= "鿿":
            result.update(word[i : i + 2] for i in range(max(1, len(word) - 1)))
        else:
            result.add(word)
    return result


def _body(text: str | None) -> str:
    """比较用正文：去掉否定经验的“否决：”前缀（全角、半角冒号都算）。"""
    folded = unicodedata.normalize("NFKC", text or "").strip()
    return folded[len(_NEGATIVE) :] if folded.startswith(_NEGATIVE) else folded


def _jaccard(a: frozenset[str] | set[str], b: frozenset[str] | set[str], a_norm: str, b_norm: str) -> float:
    if not a and not b:
        return 1.0 if a_norm == b_norm else 0.0
    return len(a & b) / len(a | b)


def similarity(a: str, b: str) -> float:
    """Jaccard 系数；否定经验先去掉 NEGATIVE_PREFIX。两边都没有词元时：规范化相同为 1.0，否则 0.0。"""
    a, b = _body(a), _body(b)
    return _jaccard(tokens(a), tokens(b), normalize(a), normalize(b))


def ref_keys(session: Session, refs: list[dict], cache: dict | None = None) -> frozenset[tuple[str, str]]:
    """引用对象键：asset → ("asset", asset_id)；metric_version → ("metric", 所属 metric_id)，
    同一口径的不同版本视为同一对象；metric → ("metric", metric_id)；查不到的 metric_version 用
    ("metric_version", id)。cache 以 MetricVersion.id 缓存查询结果。"""
    cache = {} if cache is None else cache
    keys: set[tuple[str, str]] = set()
    for ref in refs or []:
        object_type, object_id = str(ref.get("object_type")), str(ref.get("object_id"))
        if object_type == "metric_version":
            if object_id not in cache:
                version = session.get(MetricVersion, object_id)
                cache[object_id] = version.metric_id if version is not None else None
            metric_id = cache[object_id]
            keys.add(("metric", metric_id) if metric_id else ("metric_version", object_id))
        else:
            keys.add((object_type, object_id))
    return frozenset(keys)


@dataclass(frozen=True)
class _Entry:
    """一条经验当前版本的比较特征，每条只算一次。"""

    kind: str
    tokens: frozenset[str]
    norm: str
    has_condition: bool
    condition: str
    refs: frozenset


def _entry(version: ExperienceVersion, refs: frozenset) -> _Entry:
    body = _body(version.content)
    condition = (getattr(version, "applies_when", None) or "").strip()
    return _Entry(version.kind, frozenset(tokens(body)), normalize(body), bool(condition), normalize(condition), refs)


def _classify(a: _Entry, b: _Entry) -> tuple[Category, float] | None:
    if a.has_condition and b.has_condition and a.condition != b.condition:
        return None
    same_text = a.norm == b.norm
    score = 1.0 if same_text else _jaccard(a.tokens, b.tokens, a.norm, b.norm)
    shared = bool(a.refs & b.refs)
    if a.kind == b.kind and (same_text or score >= DUPLICATE_SIMILARITY) and (shared or not (a.refs or b.refs)):
        return "duplicate", score
    if (a.kind == "negative") != (b.kind == "negative") and shared and score >= CONFLICT_SIMILARITY:
        return "conflict", score
    if a.kind == b.kind and a.refs and a.refs == b.refs and CONFLICT_SIMILARITY <= score < DUPLICATE_SIMILARITY:
        return "conflict", score
    return None


def classify(
    a: ExperienceVersion, b: ExperienceVersion, a_refs: frozenset, b_refs: frozenset
) -> tuple[Category, float] | None:
    """按 ADR 0024 判定候选对，返回（类别, 相似度）或 None；规范化后正文相同时相似度记 1.0。

    - 双方 applies_when 都非空且规范化后不同 → None（已区分开）。
    - 重复：kind 相同；normalize 相同或相似度 ≥ DUPLICATE_SIMILARITY；refs 有交集或双方都为空。
    - 冲突：恰有一方 kind == "negative"，refs 有交集，相似度 ≥ CONFLICT_SIMILARITY；
      或 kind 相同、refs 集合相同且非空、CONFLICT_SIMILARITY ≤ 相似度 < DUPLICATE_SIMILARITY。
    """
    return _classify(_entry(a, a_refs), _entry(b, b_refs))


def _arbitration_ids(versions: Iterable[ExperienceVersion]) -> set[str]:
    """裁决生成的版本在 source 里记着裁决 id：原候选对两端都已不在池中时，仍能找到这条裁决。"""
    return {str(arb) for version in versions if (arb := (version.source or {}).get("arbitration_id"))}


def suppressed_pairs(
    session: Session, experience_ids: set[str], arbitration_ids: Iterable[str] = ()
) -> set[frozenset[tuple[str, int]]]:
    """已裁决、不再列出的候选对，元素是 frozenset({(experience_id, version), (experience_id, version)})。

    对 status 为 applied 或 pending_review 的每条 ExperienceArbitration：成员 = 原候选对两端（id, 版本）∪ results 中的
    （experience_id, version）；成员两两组合都算已裁决。status 为 rejected 的记录不再压制。只查原候选对涉及
    experience_ids 的记录，以及 arbitration_ids（池中版本 source 记下的裁决）。
    """
    ids = sorted({str(i) for i in experience_ids})
    if not ids:
        return set()
    clauses = [ExperienceArbitration.experience_a_id.in_(ids), ExperienceArbitration.experience_b_id.in_(ids)]
    extra = sorted({str(i) for i in arbitration_ids if i})
    if extra:
        clauses.append(ExperienceArbitration.id.in_(extra))
    rows = session.scalars(
        select(ExperienceArbitration).where(
            ExperienceArbitration.status.in_(("applied", "pending_review")), or_(*clauses)
        )
    )
    pairs: set[frozenset[tuple[str, int]]] = set()
    for row in rows:
        members = {(row.experience_a_id, int(row.version_a)), (row.experience_b_id, int(row.version_b))}
        for result in row.results or []:
            if isinstance(result, dict) and result.get("experience_id") and result.get("version") is not None:
                members.add((str(result["experience_id"]), int(result["version"])))
        ordered = sorted(members)
        pairs.update(frozenset((x, y)) for i, x in enumerate(ordered) for y in ordered[i + 1 :])
    return pairs


def _pair_key(a: Experience, va: ExperienceVersion, b: Experience, vb: ExperienceVersion) -> frozenset:
    return frozenset({(a.id, va.version), (b.id, vb.version)})


def _current_versions(session: Session, rows: list[Experience]) -> dict[str, ExperienceVersion]:
    """一次查询取一批经验的当前版本；缺当前版本的经验不进经验池。"""
    wanted = {row.id: row.current_version for row in rows}
    if not wanted:
        return {}
    found: dict[str, ExperienceVersion] = {}
    for version in session.scalars(
        select(ExperienceVersion).where(ExperienceVersion.experience_id.in_(sorted(wanted)))
    ):
        if wanted.get(version.experience_id) == version.version:
            found[version.experience_id] = version
    return found


def _newest_first(rows: list[Experience]) -> list[Experience]:
    rows = sorted(rows, key=lambda row: row.id)
    return sorted(rows, key=lambda row: row.created_at, reverse=True)


def _fetch(session: Session, *criteria) -> list[Experience]:
    return list(
        session.scalars(
            select(Experience)
            .where(*criteria)
            .order_by(Experience.created_at.desc(), Experience.id)
            .limit(POOL_LIMIT + 1)
        )
    )


def _refs_visible(session: Session, actor: User, version: ExperienceVersion, allowed: set[str]) -> bool:
    try:
        experiences._resolve_refs(session, actor, version.refs or [], allowed=allowed)
    except GovernanceError:
        return False
    return True


def _pool(
    session: Session, actor: User, scope: str, domain_id: str | None
) -> tuple[list[tuple[Experience, ExperienceVersion]], bool]:
    experiences._require_user(session, actor)
    if scope == "personal":
        own = _fetch(
            session,
            Experience.owner_id == actor.id,
            Experience.scope == "personal",
            Experience.status == "active",
        )
        allowed = access.domain_ids(session, actor)
        shared = (
            _fetch(
                session,
                Experience.scope == "domain",
                Experience.domain_id.in_(sorted(allowed)),
                Experience.status == "active",
                Experience.review_status == "approved",
            )
            if allowed
            else []
        )
        truncated = len(own) > POOL_LIMIT or len(shared) > POOL_LIMIT
        versions = _current_versions(session, own + shared)
        rows = [row for row in own if row.id in versions] + [
            row for row in shared if row.id in versions and _refs_visible(session, actor, versions[row.id], allowed)
        ]
    elif scope == "domain":
        if not domain_id:
            raise Invalid("业务域视角需要指定业务域")
        access.require_domain_maintainer(session, actor, domain_id)
        rows = _fetch(
            session,
            Experience.scope == "domain",
            Experience.domain_id == domain_id,
            Experience.status == "active",
            Experience.review_status.in_(("approved", "pending")),
        )
        truncated = len(rows) > POOL_LIMIT
        versions = _current_versions(session, rows)
        rows = [row for row in rows if row.id in versions]
    else:
        raise Invalid("无效的经验范围")
    rows = _newest_first(rows)
    if len(rows) > POOL_LIMIT:
        rows, truncated = rows[:POOL_LIMIT], True
    return [(row, versions[row.id]) for row in rows], truncated


def _ordered(
    scope: str, x: tuple[Experience, ExperienceVersion], y: tuple[Experience, ExperienceVersion]
) -> tuple[tuple[Experience, ExperienceVersion], tuple[Experience, ExperienceVersion]] | None:
    """a/b 次序：个人视角里个人经验在前（两条都是业务域经验时不比较）；其余按经验 id 升序。"""
    if scope == "personal":
        x_personal, y_personal = x[0].scope == "personal", y[0].scope == "personal"
        if not (x_personal or y_personal):
            return None
        if x_personal != y_personal:
            return (x, y) if x_personal else (y, x)
    return (x, y) if x[0].id <= y[0].id else (y, x)


def _decisions(scope: str, a: Experience, b: Experience) -> list[str]:
    if scope == "personal" and "domain" in (a.scope, b.scope):
        # 个人视角里只能改本人的那条：不能合并，也不能撤销业务域经验
        return ["keep_both", "keep_a" if a.scope == "domain" else "keep_b", "dismiss"]
    return list(DECISIONS)


def _shared_refs(session: Session, va: ExperienceVersion, vb: ExperienceVersion, common: frozenset, cache: dict):
    picked = [[ref for ref in version.refs or [] if ref_keys(session, [ref], cache) & common] for version in (va, vb)]
    return experiences._merge_refs(*picked)


def list_candidates(session: Session, actor: User, *, scope: PoolScope, domain_id: str | None = None) -> dict[str, Any]:
    """列出候选对：{"items": [...], "truncated": bool}。

    经验池（均只取 status == "active"，按 created_at desc 最多 POOL_LIMIT 条，超出时 truncated=True）：
    - personal：本人 scope == "personal" 的经验，与本人所在业务域（access.domain_ids）里 review_status == "approved"
      且引用对本人可见（experiences._resolve_refs 不抛 GovernanceError）的业务域经验；只比较“个人-个人”与“个人-业务域”。
    - domain：domain_id 必填，需要该域维护人（access.require_domain_maintainer，管理员也可）；该域 review_status 为
      approved 或 pending 的业务域经验两两比较。
    排除已裁决的候选对（suppressed_pairs）。每项：
    {"category", "similarity"(两位小数), "scope", "domain_id", "shared_refs": [两边版本引用里对象键相同的引用],
     "a": experiences._view(...), "b": experiences._view(...), "decisions": [本视角允许的决定]}
    a/b 次序固定：个人视角里个人经验在前；其余按 experience id 升序。排序：冲突在前，再按相似度降序。
    decisions：personal 视角两条都是个人经验 → 全部五种；一方是业务域经验 →
    ["keep_both", 保留业务域那方的 keep_a/keep_b, "dismiss"]；domain 视角 → 全部五种。
    """
    members, truncated = _pool(session, actor, scope, domain_id)
    cache: dict = {}
    keys = {experience.id: ref_keys(session, version.refs, cache) for experience, version in members}
    entries = {experience.id: _entry(version, keys[experience.id]) for experience, version in members}
    suppressed = suppressed_pairs(
        session, {experience.id for experience, _ in members}, _arbitration_ids(version for _, version in members)
    )
    items: list[dict[str, Any]] = []
    for index, x in enumerate(members):
        for y in members[index + 1 :]:
            pair = _ordered(scope, x, y)
            if pair is None:
                continue
            (a, va), (b, vb) = pair
            if _pair_key(a, va, b, vb) in suppressed:
                continue
            found = _classify(entries[a.id], entries[b.id])
            if found is None:
                continue
            category, score = found
            items.append(
                {
                    "category": category,
                    "similarity": round(score, 2),
                    "scope": scope,
                    "domain_id": domain_id if scope == "domain" else None,
                    "shared_refs": _shared_refs(session, va, vb, keys[a.id] & keys[b.id], cache),
                    "a": experiences._view(a, va),
                    "b": experiences._view(b, vb),
                    "decisions": _decisions(scope, a, b),
                }
            )
    items.sort(key=lambda item: (item["category"] != "conflict", -item["similarity"], item["a"]["id"], item["b"]["id"]))
    return {"items": items, "truncated": truncated}


def _condition(value: str | None) -> str | None:
    text = (value or "").strip()
    if len(text) > APPLIES_WHEN_CHARS:
        raise Invalid(Msg("适用条件最多 {limit} 字", limit=APPLIES_WHEN_CHARS))
    return text or None


def _require_in_pool(
    actor: User, experience: Experience | None, scope: str, domain_id: str | None, allowed: set[str]
) -> Experience:
    if experience is None or experience.scope not in ("personal", "domain"):
        raise NotFound("经验不存在")
    if experience.scope == "personal" and experience.owner_id != actor.id:
        raise NotFound("经验不存在")
    if scope == "personal" and experience.scope == "domain" and experience.domain_id not in allowed:
        raise NotFound("经验不存在")
    if experience.status != "active":
        raise Conflict("只有有效经验可以裁决")
    if scope == "personal":
        in_pool = experience.scope == "personal" or experience.review_status == "approved"
    else:
        in_pool = (
            experience.scope == "domain"
            and experience.domain_id == domain_id
            and experience.review_status in ("approved", "pending")
        )
    if not in_pool:
        raise Invalid("候选对不在该视角的经验池内")
    return experience


def _arbitration_source(version: ExperienceVersion, arbitration_id: str) -> dict:
    run_id = (version.source or {}).get("run_id")
    return {"run_id": str(run_id or ""), "checkpoint": "arbitration", "user_text": "", "arbitration_id": arbitration_id}


def _create(
    session: Session,
    actor: User,
    *,
    scope: str,
    domain_id: str | None,
    kind: str,
    content: str,
    refs: list[dict],
    applies_when: str | None,
    source: dict,
    replaces: list[str],
    now,
) -> tuple[Experience, ExperienceVersion]:
    """新建经验：个人经验立即生效；业务域经验以裁决人为提交人进入待复核（写法同 submit_experience）。"""
    shared = scope == "domain"
    experience = Experience(
        id=new_id(),
        owner_id=actor.id,
        scope="domain" if shared else "personal",
        domain_id=domain_id if shared else None,
        review_status="pending" if shared else "none",
        submitted_by=actor.id if shared else None,
        submitted_at=now if shared else None,
        replaces=list(replaces),
        current_version=1,
        status="active",
        created_at=now,
    )
    version = ExperienceVersion(
        id=new_id(),
        experience_id=experience.id,
        version=1,
        kind=kind,
        content=content,
        refs=refs,
        source=source,
        applies_when=applies_when,
        confirmed_by=actor.id,
        confirmed_at=now,
    )
    session.add(experience)
    session.flush()
    session.add(version)
    session.flush()
    return experience, version


def resolve(
    session: Session,
    actor: User,
    *,
    scope: PoolScope,
    experience_a_id: str,
    version_a: int,
    experience_b_id: str,
    version_b: int,
    decision: Decision,
    domain_id: str | None = None,
    kind: str | None = None,
    content: str | None = None,
    applies_when: str | None = None,
    applies_when_a: str | None = None,
    applies_when_b: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """裁决一个候选对，写 ExperienceArbitration 与审计 experience.arbitrate，返回 arbitration_view(...)。

    通用校验：两条经验按 id 升序加行锁；current_version 必须分别等于 version_a / version_b（否则 Conflict 请刷新）；
    这对必须在该视角的经验池内、classify 不为 None、未被 suppressed_pairs 压制（否则 Invalid / Conflict）；
    decision 必须在 list_candidates 给这对的 decisions 内（否则 Forbidden 或 Invalid）。
    applies_when* 去首尾空白，空串视为 None，超过 APPLIES_WHEN_CHARS 报 Invalid。

    个人视角（立即生效，status="applied"）：
    - merge：content 必填；kind 缺省取 a 的 kind；refs 为双方版本引用并集（超过 experiences.MAX_REFS 报 Invalid）；
      新建个人 Experience（版本 1，applies_when），双方 status="superseded"、当前版本 superseded_by=新版本 id。
    - keep_both：双方都是个人经验时 applies_when_a、applies_when_b 都必填且规范化后不同；一方是业务域经验时
      只要求个人那方。为个人经验各追加一个新版本（version+1，kind/content/refs 不变，写入 applies_when），
      旧版本 superseded_by=新版本 id，current_version 指向新版本；经验 id 不变。
    - keep_a / keep_b：撤销另一方（experiences.revoke_experience，reason 用“裁决保留另一条经验”加 note）。
    - dismiss：只记录。
    业务域视角（domain_id 必填，需该域维护人）：
    - merge：新建业务域 Experience：owner_id=submitted_by=actor，review_status="pending"，submitted_at=now，
      replaces=[a.id, b.id]，版本 1；status="pending_review"。
    - keep_both：applies_when_a/b 必填且不同；为 a、b 各新建一条待复核业务域 Experience
      （复制 kind/content/refs，写入各自 applies_when），replaces 分别为 [a.id]、[b.id]；status="pending_review"。
    - keep_a / keep_b：撤销另一方（沿用 revoke_experience 的权限），status="applied"。
    - dismiss：status="applied"。
    新建版本的 source：{"run_id": 取被采用正文那一方版本 source 的 run_id（合并正文与 b 相同时取 b，否则取 a）,
    "checkpoint": "arbitration", "user_text": "", "arbitration_id": 本次裁决 id}；confirmed_by=actor。
    results：裁决后存在的经验与版本 [{"experience_id", "version"}]（新建或追加版本的经验；keep_a/keep_b 为保留的那方；
    dismiss 为双方原版本）。返回的 experiences 是新建或改动后的经验。
    审计：experience.arbitrate（scope、domain_id、category、decision、status、双方 id 与版本、results），不写正文。
    """
    experiences._require_user(session, actor)
    if scope not in ("personal", "domain"):
        raise Invalid("无效的经验范围")
    if decision not in DECISIONS:
        raise Invalid("无效的裁决决定")
    if experience_a_id == experience_b_id:
        raise Invalid("候选对必须是两条不同的经验")
    if scope == "domain":
        if not domain_id:
            raise Invalid("业务域视角需要指定业务域")
        access.require_domain_maintainer(session, actor, domain_id)
    else:
        domain_id = None
    locked = {
        experience_id: session.get(Experience, experience_id, with_for_update=True, populate_existing=True)
        for experience_id in sorted((experience_a_id, experience_b_id))
    }
    allowed = access.domain_ids(session, actor) if scope == "personal" else set()
    a = _require_in_pool(actor, locked[experience_a_id], scope, domain_id, allowed)
    b = _require_in_pool(actor, locked[experience_b_id], scope, domain_id, allowed)
    if scope == "personal" and "personal" not in (a.scope, b.scope):
        raise Invalid("候选对不在该视角的经验池内")
    if a.current_version != version_a or b.current_version != version_b:
        raise Conflict("经验已有新版本，请刷新后再裁决")
    va, vb = experiences._current(session, a), experiences._current(session, b)
    if scope == "personal":
        for experience, version in ((a, va), (b, vb)):
            if experience.scope == "domain" and not _refs_visible(session, actor, version, allowed):
                raise Invalid("候选对不在该视角的经验池内")
    cache: dict = {}
    found = _classify(_entry(va, ref_keys(session, va.refs, cache)), _entry(vb, ref_keys(session, vb.refs, cache)))
    if found is None:
        raise Invalid("这两条经验不构成重复或冲突")
    category, _ = found
    if _pair_key(a, va, b, vb) in suppressed_pairs(session, {a.id, b.id}, _arbitration_ids((va, vb))):
        raise Conflict("该候选对已裁决")
    if decision not in _decisions(scope, a, b):
        raise Forbidden("个人视角不能合并或撤销业务域经验")
    condition = _condition(applies_when)
    conditions = {a.id: _condition(applies_when_a), b.id: _condition(applies_when_b)}

    arbitration_id, now = new_id(), utcnow()
    status = "applied"
    results: list[dict[str, Any]] = []
    changed: list[tuple[Experience, ExperienceVersion] | dict] = []
    if decision == "merge":
        text = (content or "").strip()
        if not text:
            raise Invalid("合并必须给出合并后的正文")
        refs = experiences._merge_refs(va.refs or [], vb.refs or [])
        if len(refs) > experiences.MAX_REFS:
            raise Invalid(Msg("经验引用最多 {limit} 项", limit=experiences.MAX_REFS))
        pinned, _, _ = experiences._resolve_refs(session, actor, refs, domain_id=domain_id)
        adopted = vb if text == (vb.content or "").strip() else va
        created, created_version = _create(
            session,
            actor,
            scope=scope,
            domain_id=domain_id,
            kind=kind or va.kind,
            content=text,
            refs=pinned,
            applies_when=condition,
            source=_arbitration_source(adopted, arbitration_id),
            replaces=[a.id, b.id] if scope == "domain" else [],
            now=now,
        )
        results.append({"experience_id": created.id, "version": created_version.version})
        changed.append((created, created_version))
        if scope == "domain":
            status = "pending_review"
        else:
            for experience, version in ((a, va), (b, vb)):
                experience.status = "superseded"
                version.superseded_by = created_version.id
                changed.append((experience, version))
    elif decision == "keep_both":
        targets = [(e, v) for e, v in ((a, va), (b, vb)) if scope == "domain" or e.scope == "personal"]
        if any(not conditions[e.id] for e, _ in targets):
            raise Invalid("各自保留需要为每条经验写明适用条件")
        if len(targets) == 2 and normalize(conditions[a.id]) == normalize(conditions[b.id]):
            raise Invalid("两条经验的适用条件不能相同")
        for experience, version in targets:
            if scope == "domain":
                pinned, _, _ = experiences._resolve_refs(session, actor, version.refs or [], domain_id=domain_id)
                created, created_version = _create(
                    session,
                    actor,
                    scope=scope,
                    domain_id=domain_id,
                    kind=version.kind,
                    content=version.content,
                    refs=pinned,
                    applies_when=conditions[experience.id],
                    source=_arbitration_source(version, arbitration_id),
                    replaces=[experience.id],
                    now=now,
                )
                results.append({"experience_id": created.id, "version": created_version.version})
                changed.append((created, created_version))
                status = "pending_review"
                continue
            appended = ExperienceVersion(
                id=new_id(),
                experience_id=experience.id,
                version=experience.current_version + 1,
                kind=version.kind,
                content=version.content,
                refs=list(version.refs or []),
                source=_arbitration_source(version, arbitration_id),
                applies_when=conditions[experience.id],
                confirmed_by=actor.id,
                confirmed_at=now,
            )
            session.add(appended)
            session.flush()
            version.superseded_by = appended.id
            experience.current_version = appended.version
            results.append({"experience_id": experience.id, "version": appended.version})
            changed.append((experience, appended))
    elif decision in ("keep_a", "keep_b"):
        kept, kept_version, dropped = (a, va, b) if decision == "keep_a" else (b, vb, a)
        reason = "裁决保留另一条经验" + (f"：{note.strip()}" if note and note.strip() else "")
        changed.append(experiences.revoke_experience(session, actor, dropped.id, reason=reason))
        results.append({"experience_id": kept.id, "version": kept_version.version})
    else:
        results.extend([{"experience_id": a.id, "version": va.version}, {"experience_id": b.id, "version": vb.version}])

    row = ExperienceArbitration(
        id=arbitration_id,
        scope=scope,
        domain_id=domain_id,
        category=category,
        experience_a_id=a.id,
        version_a=va.version,
        experience_b_id=b.id,
        version_b=vb.version,
        decision=decision,
        status=status,
        results=results,
        note=(note or "").strip() or None,
        decided_by=actor.id,
        decided_at=now,
    )
    session.add(row)
    audit.record(
        session,
        actor,
        "experience.arbitrate",
        "experience_arbitration",
        row.id,
        scope=scope,
        domain_id=domain_id,
        category=category,
        decision=decision,
        status=status,
        experience_a_id=a.id,
        version_a=va.version,
        experience_b_id=b.id,
        version_b=vb.version,
        results=results,
    )
    session.flush()
    views = [item if isinstance(item, dict) else experiences._view(*item) for item in changed]
    return arbitration_view(row, experiences=views)


def blocking_for_approval(session: Session, experience: Experience, version: ExperienceVersion) -> list[str]:
    """批准业务域待复核经验前调用：返回与它重复或冲突、未裁决、同域已批准且有效的经验 id。

    跳过 experience.replaces 里的经验，以及 suppressed_pairs 压制的候选对。
    """
    if experience.scope != "domain" or not experience.domain_id:
        return []
    skipped = {experience.id, *(experience.replaces or [])}
    others = [
        row
        for row in session.scalars(
            select(Experience).where(
                Experience.scope == "domain",
                Experience.domain_id == experience.domain_id,
                Experience.status == "active",
                Experience.review_status == "approved",
            )
        )
        if row.id not in skipped
    ]
    versions = _current_versions(session, others)
    others = [row for row in others if row.id in versions]
    if not others:
        return []
    cache: dict = {}
    target = _entry(version, ref_keys(session, version.refs, cache))
    suppressed = suppressed_pairs(
        session, {experience.id, *(row.id for row in others)}, _arbitration_ids([version, *versions.values()])
    )
    return sorted(
        row.id
        for row in others
        if _pair_key(experience, version, row, versions[row.id]) not in suppressed
        and _classify(target, _entry(versions[row.id], ref_keys(session, versions[row.id].refs, cache))) is not None
    )


def _replace_originals(session: Session, actor: User, experience: Experience, version: ExperienceVersion) -> None:
    for replaced_id in sorted(experience.replaces or []):
        replaced = session.get(Experience, replaced_id, with_for_update=True, populate_existing=True)
        if replaced is None or replaced.id == experience.id or replaced.status != "active":
            continue
        replaced_version = experiences._current(session, replaced)
        replaced.status = "superseded"
        replaced_version.superseded_by = version.id
        audit.record(
            session,
            actor,
            "experience.replace",
            "experience",
            replaced.id,
            version_id=replaced_version.id,
            superseded_by=version.id,
            replacement_id=experience.id,
            from_status="active",
            to_status="superseded",
        )


def _other_results(
    session: Session, arbitration: ExperienceArbitration, experience: Experience
) -> Iterable[Experience]:
    for result in arbitration.results:
        if result["experience_id"] == experience.id:
            continue
        peer = session.get(Experience, result["experience_id"], with_for_update=True, populate_existing=True)
        if peer is None:
            raise NotFound("经验不存在")
        yield peer


def on_approved(
    session: Session,
    actor: User,
    experience: Experience,
    version: ExperienceVersion,
    arbitration: ExperienceArbitration | None,
) -> None:
    """审批结论立即留存。裁决的所有结果都批准后，在本事务一起替代原经验。"""
    if arbitration is not None:
        peers = list(_other_results(session, arbitration, experience))
        if any(peer.review_status != "approved" or peer.status not in ("held", "active") for peer in peers):
            experience.status = "held"
            return
        for peer in peers:
            peer.status = "active"
            _replace_originals(session, actor, peer, experiences._current(session, peer))
    _replace_originals(session, actor, experience, version)
    if arbitration is not None:
        arbitration.status = "applied"


def _restore_early_replacements(session: Session, peer: Experience) -> None:
    """兼容旧版提前生效的组员，只还原仍指向该版本的替代关系。"""
    peer_version = experiences._current(session, peer)
    for original_id in sorted(peer.replaces or []):
        original = session.get(Experience, original_id, with_for_update=True, populate_existing=True)
        if original is None or original.status != "superseded":
            continue
        original_version = experiences._current(session, original)
        if original_version.superseded_by == peer_version.id:
            original.status = "active"
            original_version.superseded_by = None


def on_rejected(
    session: Session, actor: User, experience: Experience, arbitration: ExperienceArbitration | None
) -> None:
    """整组撤回，保留每个审批人的原始结论，释放原候选对。"""
    if arbitration is None:
        return
    arbitration.status = "rejected"
    for peer in _other_results(session, arbitration, experience):
        if peer.review_status == "pending":
            peer.review_status = "rejected"
            peer.review_note = experiences.GROUP_REJECTION_NOTE
            # 自动撤回没有单独的复核人，触发撤回的操作者记在审计里。
            peer.reviewed_at = experience.reviewed_at
        elif peer.status == "held":
            peer.status = "revoked"
        elif peer.status == "active" and peer.review_status == "approved":
            _restore_early_replacements(session, peer)
            peer.status = "revoked"
        else:
            continue
        audit.record(
            session,
            actor,
            "experience.withdraw",
            "experience",
            peer.id,
            arbitration_id=arbitration.id,
            rejected_id=experience.id,
            reason=experiences.GROUP_REJECTION_NOTE,
        )


def arbitration_view(row: ExperienceArbitration, experiences: list[dict] | None = None) -> dict[str, Any]:
    """{"id","scope","domain_id","category","decision","status","experience_a_id","version_a","experience_b_id",
    "version_b","results","note","decided_by","decided_at"(isoformat),"experiences": experiences or []}"""
    return {
        "id": row.id,
        "scope": row.scope,
        "domain_id": row.domain_id,
        "category": row.category,
        "decision": row.decision,
        "status": row.status,
        "experience_a_id": row.experience_a_id,
        "version_a": row.version_a,
        "experience_b_id": row.experience_b_id,
        "version_b": row.version_b,
        "results": [dict(item) for item in row.results or []],
        "note": row.note,
        "decided_by": row.decided_by,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "experiences": experiences or [],
    }
