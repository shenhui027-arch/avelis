"""经验重复与冲突的确定性检测与人工裁决（ADR 0024）。

检测只用经验正文、类型、引用与适用条件，不读业务数据、不调模型；裁决由人做，个人经验立即生效，
业务域经验的合并与各自保留生成待复核经验，另一位维护人批准后才替代原经验。
"""

from __future__ import annotations

from typing import Any, Literal

from sqlalchemy.orm import Session

from avelis.models import Experience, ExperienceArbitration, ExperienceVersion, User

DUPLICATE_SIMILARITY = 0.6
CONFLICT_SIMILARITY = 0.3
POOL_LIMIT = 500
APPLIES_WHEN_CHARS = 300
NEGATIVE_PREFIX = "否决："

Category = Literal["duplicate", "conflict"]
Decision = Literal["merge", "keep_both", "keep_a", "keep_b", "dismiss"]
PoolScope = Literal["personal", "domain"]


def normalize(text: str) -> str:
    """NFKC + casefold，去掉所有非字母数字字符（含空白与中英文标点）；用于“规范化后相同”。"""
    raise NotImplementedError  # TODO(codex)


def tokens(text: str) -> set[str]:
    """NFKC + casefold 后：拉丁字母、数字与下划线按整词；连续汉字按相邻两字（单字成词时取单字）。不截断。"""
    raise NotImplementedError  # TODO(codex)


def similarity(a: str, b: str) -> float:
    """Jaccard 系数；否定经验先去掉 NEGATIVE_PREFIX。两边都没有词元时：规范化相同为 1.0，否则 0.0。"""
    raise NotImplementedError  # TODO(codex)


def ref_keys(session: Session, refs: list[dict], cache: dict | None = None) -> frozenset[tuple[str, str]]:
    """引用对象键：asset → ("asset", asset_id)；metric_version → ("metric", 所属 metric_id)，同一口径的不同版本视为同一对象；
    metric → ("metric", metric_id)；查不到的 metric_version 用 ("metric_version", id)。cache 以 MetricVersion.id 缓存查询结果。"""
    raise NotImplementedError  # TODO(codex)


def classify(
    a: ExperienceVersion, b: ExperienceVersion, a_refs: frozenset, b_refs: frozenset
) -> tuple[Category, float] | None:
    """按 ADR 0024 判定候选对，返回（类别, 相似度）或 None。

    - 双方 applies_when 都非空且规范化后不同 → None（已区分开）。
    - 重复：kind 相同；normalize 相同或相似度 ≥ DUPLICATE_SIMILARITY；refs 有交集或双方都为空。
    - 冲突：恰有一方 kind == "negative"，refs 有交集，相似度 ≥ CONFLICT_SIMILARITY；
      或 kind 相同、refs 集合相同且非空、CONFLICT_SIMILARITY ≤ 相似度 < DUPLICATE_SIMILARITY。
    """
    raise NotImplementedError  # TODO(codex)


def suppressed_pairs(session: Session, experience_ids: set[str]) -> set[frozenset[tuple[str, int]]]:
    """已裁决、不再列出的候选对，元素是 frozenset({(experience_id, version), (experience_id, version)})。

    对 status 为 applied 或 pending_review 的每条 ExperienceArbitration：成员 = 原候选对两端（id, 版本）∪ results 中的
    （experience_id, version）；成员两两组合都算已裁决。status 为 rejected 的记录不再压制。只需考虑涉及 experience_ids 的记录。
    """
    raise NotImplementedError  # TODO(codex)


def list_candidates(
    session: Session, actor: User, *, scope: PoolScope, domain_id: str | None = None
) -> dict[str, Any]:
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
    decisions：personal 视角两条都是个人经验 → 全部五种；一方是业务域经验 → ["keep_both", 保留业务域那方的 keep_a/keep_b, "dismiss"]；
    domain 视角 → 全部五种。
    """
    raise NotImplementedError  # TODO(codex)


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

    通用校验：两条经验加行锁；current_version 必须分别等于 version_a / version_b（否则 Conflict 请刷新）；
    这对必须在该视角的经验池内、classify 不为 None、未被 suppressed_pairs 压制（否则 Invalid / Conflict）；
    decision 必须在 list_candidates 给这对的 decisions 内（否则 Forbidden 或 Invalid）。
    applies_when* 去首尾空白，空串视为 None，超过 APPLIES_WHEN_CHARS 报 Invalid。

    个人视角（立即生效，status="applied"）：
    - merge：content 必填；kind 缺省取 a 的 kind；refs 为双方版本引用并集（超过 experiences.MAX_REFS 报 Invalid）；
      新建个人 Experience（版本 1，applies_when，source 见下），双方 status="superseded"、当前版本 superseded_by=新版本 id。
    - keep_both：双方都是个人经验时 applies_when_a、applies_when_b 都必填且规范化后不同；一方是业务域经验时只要求个人那方。
      为个人经验各追加一个新版本（version+1，kind/content/refs 不变，写入 applies_when），旧版本 superseded_by=新版本 id，
      current_version 指向新版本；经验 id 不变。
    - keep_a / keep_b：撤销另一方（experiences.revoke_experience，reason 用“裁决保留另一条经验”加 note）。
    - dismiss：只记录。
    业务域视角（domain_id 必填，需该域维护人）：
    - merge：新建业务域 Experience：owner_id=submitted_by=actor，review_status="pending"，submitted_at=now，
      replaces=[a.id, b.id]，版本 1；status="pending_review"。
    - keep_both：applies_when_a/b 必填且不同；为 a、b 各新建一条待复核业务域 Experience（复制 kind/content/refs，写入各自
      applies_when），replaces 分别为 [a.id]、[b.id]；status="pending_review"。
    - keep_a / keep_b：撤销另一方（沿用 revoke_experience 的权限），status="applied"。
    - dismiss：status="applied"。
    新建版本的 source：{"run_id": 取被采用正文那一方版本 source 的 run_id, "checkpoint": "arbitration",
    "user_text": "", "arbitration_id": 本次裁决 id}；confirmed_by=actor。
    results：裁决后存在的经验与版本 [{"experience_id", "version"}]（新建或追加版本的经验；keep_a/keep_b 为保留的那方；
    dismiss 为双方原版本）。
    审计：audit.record(session, actor, "experience.arbitrate", "experience_arbitration", arbitration.id, scope=..,
    domain_id=.., category=.., decision=.., status=.., experience_a_id=.., version_a=.., experience_b_id=.., version_b=..,
    results=..)，不写正文。
    """
    raise NotImplementedError  # TODO(codex)


def blocking_for_approval(session: Session, experience: Experience, version: ExperienceVersion) -> list[str]:
    """批准业务域待复核经验前调用：返回与它重复或冲突、未裁决、同域已批准且有效的经验 id。

    跳过 experience.replaces 里的经验，以及 suppressed_pairs 压制的候选对。
    """
    raise NotImplementedError  # TODO(codex)


def on_approved(session: Session, actor: User, experience: Experience, version: ExperienceVersion) -> None:
    """业务域经验批准后调用（同一事务）：把 replaces 里仍有效的经验标为 superseded、其当前版本 superseded_by=version.id，
    每条写审计 experience.replace（replacement_id、from_status、to_status）；若它来自某条 pending_review 裁决，且该裁决 results
    里的经验都已批准，把裁决 status 改为 applied。"""
    raise NotImplementedError  # TODO(codex)


def on_rejected(session: Session, actor: User, experience: Experience) -> None:
    """业务域经验驳回后调用（同一事务）：它所在的 pending_review 裁决改为 rejected（候选对重新出现），原经验不变。"""
    raise NotImplementedError  # TODO(codex)


def arbitration_view(row: ExperienceArbitration, experiences: list[dict] | None = None) -> dict[str, Any]:
    """{"id","scope","domain_id","category","decision","status","experience_a_id","version_a","experience_b_id",
    "version_b","results","note","decided_by","decided_at"(isoformat),"experiences": experiences or []}"""
    raise NotImplementedError  # TODO(codex)
