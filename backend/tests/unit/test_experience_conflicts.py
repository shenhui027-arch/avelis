"""经验重复与冲突的确定性检测与人工裁决（ADR 0024）：纯函数与内存会话上的裁决流程，不连接数据库或模型。"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from avelis.api import analysis as analysis_api
from avelis.api.deps import current_user, get_session
from avelis.api.schemas import ExperienceOut
from avelis.governance import experience_conflicts as ec
from avelis.governance import experiences
from avelis.governance.errors import Conflict, Forbidden, GovernanceError, Invalid, NotFound
from avelis.i18n import locale_context
from avelis.models import (
    AnalysisRun,
    Asset,
    AssetVersion,
    AuditEvent,
    Domain,
    Experience,
    ExperienceArbitration,
    ExperienceVersion,
    Metric,
    MetricVersion,
    User,
)
from tests.unit.test_m3a_vqr_and_experiences import GovMemorySession

WINDOW_A = "统计窗口按 key_a 对齐"
WINDOW_B = "统计窗口按 key_b 汇总"  # 与 WINDOW_A 相似度 0.5：同一对象、说法不同


def version(content, kind="rule", applies_when=None):
    return ExperienceVersion(kind=kind, content=content, applies_when=applies_when, refs=[], source={})


# --- 纯函数 ---------------------------------------------------------------------------


def test_tokens_keep_latin_words_and_split_chinese_into_bigrams():
    assert ec.tokens("Key_A 按区域对齐") == {"key_a", "按区", "区域", "域对", "对齐"}
    assert ec.tokens("按 X2") == {"按", "x2"}  # 单字成词取单字
    assert ec.tokens("ＫＥＹ＿Ａ，区域") == {"key_a", "区域"}  # NFKC 后全角转半角
    assert ec.normalize("A, b。 C！") == "abc"


def test_similarity_is_jaccard_and_ignores_negative_prefix():
    assert ec.similarity(WINDOW_A, WINDOW_A) == 1.0
    assert ec.similarity(WINDOW_A, WINDOW_B) == pytest.approx(0.5)
    assert ec.similarity("否决：" + WINDOW_A, WINDOW_A) == 1.0
    assert ec.similarity("否决:" + WINDOW_A, WINDOW_A) == 1.0
    assert ec.similarity("！！", "？？") == 1.0  # 都没有词元：规范化相同
    assert ec.similarity("", "key_a") == 0.0


def test_ref_keys_treat_versions_of_one_metric_as_the_same_object():
    calls = []

    class Store:
        def get(self, cls, id_):
            calls.append(id_)
            return {"mv1": MetricVersion(id="mv1", metric_id="m1"), "mv2": MetricVersion(id="mv2", metric_id="m1")}.get(
                id_
            )

    cache: dict = {}
    refs = [
        {"object_type": "metric_version", "object_id": "mv1", "version": 1},
        {"object_type": "metric_version", "object_id": "mv2", "version": 2},
        {"object_type": "metric_version", "object_id": "missing", "version": 1},
        {"object_type": "metric", "object_id": "m9"},
        {"object_type": "asset", "object_id": "a1", "version": 1},
    ]
    keys = ec.ref_keys(Store(), refs, cache)
    assert keys == {("metric", "m1"), ("metric_version", "missing"), ("metric", "m9"), ("asset", "a1")}
    ec.ref_keys(Store(), refs, cache)
    assert calls == ["mv1", "mv2", "missing"]  # 结果按口径版本缓存


def test_classify_duplicates_conflicts_and_distinguished_conditions():
    shared, other = frozenset({("metric", "m1")}), frozenset({("asset", "a9")})
    a, same = version(WINDOW_A), version(WINDOW_A + "。")
    assert ec.classify(a, same, shared, shared) == ("duplicate", 1.0)
    assert ec.classify(a, same, frozenset(), frozenset()) == ("duplicate", 1.0)  # 双方都没有引用
    assert ec.classify(a, same, shared, other) is None  # 引用没有交集
    assert ec.classify(a, version(WINDOW_A, kind="join"), shared, shared) is None  # 类型不同、都不是否定
    negative = version("否决：" + WINDOW_A, kind="negative")
    assert ec.classify(negative, a, shared, shared | other) == ("conflict", 1.0)
    assert ec.classify(negative, a, shared, other) is None
    assert ec.classify(a, version(WINDOW_B), shared, shared) == ("conflict", pytest.approx(0.5))
    assert ec.classify(a, version(WINDOW_B), shared, shared | other) is None  # 引用集合不同：不算说法不同
    assert ec.classify(a, version(WINDOW_B), frozenset(), frozenset()) is None
    # 双方都写了不同的适用条件：已区分开；只有一方写、或写得一样，仍是候选
    assert (
        ec.classify(version(WINDOW_A, applies_when="按月"), version(WINDOW_A, applies_when="按周"), shared, shared)
        is None
    )
    assert ec.classify(version(WINDOW_A, applies_when="按月"), same, shared, shared)[0] == "duplicate"
    assert ec.classify(
        version(WINDOW_A, applies_when="按 月"), version(WINDOW_A, applies_when="按月。"), shared, shared
    )


# --- 经验池与裁决 -------------------------------------------------------------------------


@pytest.fixture
def pool():
    users = [User(id=f"u{n}", username=f"user-{n}", is_active=True) for n in range(1, 5)]
    metric = Metric(id="m1", code="metric_a", name="口径甲", domain_id="domain-a", owner_id="u1", aliases=[])
    session = GovMemorySession(
        [
            *users,
            Domain(id="domain-a", code="space_a", name="业务域甲", owner_id="u2"),
            Domain(id="domain-b", code="space_b", name="业务域乙", owner_id="u4"),
            Asset(
                id="a1",
                status="active",
                datasource_id="ds",
                domain_id="domain-a",
                catalog_name="catalog",
                db_name="space",
                name="records",
                current_version_id="av1",
            ),
            AssetVersion(id="av1", asset_id="a1", version_no=1, key_columns=[], unique_keys=[]),
            metric,
            MetricVersion(id="mv1", metric_id="m1", version_no=1, status="published", kind="base"),
            MetricVersion(id="mv2", metric_id="m1", version_no=2, status="published", kind="base"),
            *[AnalysisRun(id=f"r{n}", user_id=f"u{n}", question="q") for n in range(1, 5)],
        ]
    )
    session.roles = {"u1": {"analyst"}, "u2": {"analyst", "steward"}, "u3": {"analyst", "steward"}, "u4": {"analyst"}}
    session.domains = {"u1": {"domain-a"}, "u2": {"domain-a"}, "u3": {"domain-a"}, "u4": {"domain-b"}}
    session.domain_roles = {
        ("domain-a", "u1"): "viewer",
        ("domain-a", "u2"): "maintainer",
        ("domain-a", "u3"): "maintainer",
    }
    return session, {user.id: user for user in users}


def save(session, user, content, *, kind="rule", ref="mv1"):
    number = 2 if ref == "mv2" else 1
    return experiences.save_experience(
        session,
        user,
        kind=kind,
        content=content,
        refs=[{"object_type": "metric_version", "object_id": ref, "version": number}],
        source={"run_id": f"r{user.id[1:]}", "checkpoint": "assumptions", "user_text": content},
    )


def shared(session, users, content, *, owner="u1", approver="u2", **kwargs):
    saved = save(session, users[owner], content, **kwargs)
    experiences.submit_experience(session, users[owner], saved["id"], domain_id="domain-a")
    return experiences.approve_experience(session, users[approver], saved["id"])


def resolve(session, actor, item, decision, **kwargs):
    return ec.resolve(
        session,
        actor,
        scope=item["scope"],
        domain_id=item["domain_id"],
        experience_a_id=item["a"]["id"],
        version_a=item["a"]["version"],
        experience_b_id=item["b"]["id"],
        version_b=item["b"]["version"],
        decision=decision,
        **kwargs,
    )


def candidates(session, actor, scope="personal", domain_id=None):
    return ec.list_candidates(session, actor, scope=scope, domain_id=domain_id)["items"]


@pytest.fixture
def domain_keep_both(pool):
    session, users = pool
    shared(session, users, WINDOW_A)
    second = save(session, users["u1"], WINDOW_B)
    experiences.submit_experience(session, users["u1"], second["id"], domain_id="domain-a")
    # 模拟启用冲突检测前就已共享的两条经验。
    session.get(Experience, second["id"]).review_status = "approved"
    [item] = candidates(session, users["u2"], "domain", "domain-a")
    result = resolve(session, users["u2"], item, "keep_both", applies_when_a="按月", applies_when_b="按周")
    return item, result


def audit_events(session, action):
    return [row for row in session.added if isinstance(row, AuditEvent) and row.action == action]


def assert_originals_active(session, reader, pair):
    originals = [pair["a"], pair["b"]]
    for old in originals:
        row = session.get(Experience, old["id"])
        assert (row.status, row.review_status) == ("active", "approved")
        assert session.get(ExperienceVersion, old["version_id"]).superseded_by is None
    recalled = experiences.recall(session, reader, metric_codes=["metric_a"])
    assert {row["id"] for row in recalled} == {old["id"] for old in originals}


def test_personal_merge_supersedes_both_and_the_pair_disappears(pool):
    session, users = pool
    first = save(session, users["u1"], WINDOW_A, ref="mv1")
    second = save(session, users["u1"], WINDOW_A + "。", ref="mv2")  # 同一口径的另一个版本
    [item] = candidates(session, users["u1"])
    assert item["category"] == "duplicate" and item["similarity"] == 1.0 and item["scope"] == "personal"
    assert [item["a"]["id"], item["b"]["id"]] == sorted([first["id"], second["id"]])
    assert item["decisions"] == ["merge", "keep_both", "keep_a", "keep_b", "dismiss"]
    assert {ref["object_id"] for ref in item["shared_refs"]} == {"mv1", "mv2"}
    assert candidates(session, users["u2"]) == []  # 个人经验只在本人的经验池里

    result = resolve(
        session, users["u1"], item, "merge", content="统计窗口按 key_a 对齐（合并）", applies_when=" 按月 "
    )
    assert result["status"] == "applied" and result["decision"] == "merge" and result["category"] == "duplicate"
    merged = result["experiences"][0]
    assert merged["status"] == "active" and merged["scope"] == "personal" and merged["applies_when"] == "按月"
    assert merged["source"] == {
        "run_id": "r1",
        "checkpoint": "arbitration",
        "user_text": "",
        "arbitration_id": result["id"],
    }
    assert {ref["object_id"] for ref in merged["refs"]} == {"mv1", "mv2"}
    assert result["results"] == [{"experience_id": merged["id"], "version": 1}]
    for old in (first, second):
        assert session.get(Experience, old["id"]).status == "superseded"
        assert session.get(ExperienceVersion, old["version_id"]).superseded_by == merged["version_id"]
    assert {view["status"] for view in result["experiences"][1:]} == {"superseded"}
    assert session.get(ExperienceArbitration, result["id"]).decided_by == "u1"
    arbitrate = [row for row in session.added if isinstance(row, AuditEvent) and row.action == "experience.arbitrate"]
    assert len(arbitrate) == 1 and arbitrate[0].object_id == result["id"]
    assert "content" not in arbitrate[0].detail and "合并" not in str(arbitrate[0].detail)
    assert candidates(session, users["u1"]) == []


def test_personal_keep_both_appends_versions_with_distinct_conditions(pool):
    session, users = pool
    first = save(session, users["u1"], WINDOW_A)
    second = save(session, users["u1"], WINDOW_B)
    [item] = candidates(session, users["u1"])
    assert item["category"] == "conflict" and item["similarity"] == 0.5
    with pytest.raises(Invalid):
        resolve(session, users["u1"], item, "keep_both", applies_when_a="按月")
    with pytest.raises(Invalid):
        resolve(session, users["u1"], item, "keep_both", applies_when_a="按月", applies_when_b=" 按月。")
    with pytest.raises(Invalid):
        resolve(session, users["u1"], item, "keep_both", applies_when_a="长" * 301, applies_when_b="按周")
    result = resolve(session, users["u1"], item, "keep_both", applies_when_a="按月", applies_when_b="按周")
    assert result["status"] == "applied"
    assert {(r["experience_id"], r["version"]) for r in result["results"]} == {(first["id"], 2), (second["id"], 2)}
    conditions = {item["a"]["id"]: "按月", item["b"]["id"]: "按周"}
    for old in (first, second):
        experience = session.get(Experience, old["id"])  # 经验 id 不变，追加新版本
        assert experience.status == "active" and experience.current_version == 2
        current = experiences._current(session, experience)
        assert current.applies_when == conditions[old["id"]]
        assert current.content == old["content"] and current.refs == old["refs"] and current.kind == old["kind"]
        assert current.source["arbitration_id"] == result["id"] and current.source["checkpoint"] == "arbitration"
        assert session.get(ExperienceVersion, old["version_id"]).superseded_by == current.id
    listed = {view["id"]: view for view in experiences.list_experiences(session, users["u1"])}
    assert {listed[first["id"]]["applies_when"], listed[second["id"]]["applies_when"]} == {"按月", "按周"}
    assert candidates(session, users["u1"]) == []


def test_keep_one_revokes_the_other_and_dismiss_only_records_until_a_new_version(pool):
    session, users = pool
    save(session, users["u1"], WINDOW_A)
    save(session, users["u1"], WINDOW_A + "！")
    [item] = candidates(session, users["u1"])
    result = resolve(session, users["u1"], item, "keep_a", note="以前者为准")
    kept_id, dropped = item["a"]["id"], item["b"]["id"]
    assert session.get(Experience, dropped).status == "revoked" and result["experiences"][0]["id"] == dropped
    assert session.get(Experience, kept_id).status == "active"
    assert result["results"] == [{"experience_id": kept_id, "version": 1}]
    revoke = next(row for row in session.added if isinstance(row, AuditEvent) and row.action == "experience.revoke")
    assert revoke.object_id == dropped
    assert "裁决保留另一条经验" in revoke.detail["reason"] and "以前者为准" in revoke.detail["reason"]
    assert candidates(session, users["u1"]) == []

    negative = save(session, users["u1"], "否决：" + WINDOW_A, kind="negative")
    [item] = candidates(session, users["u1"])
    assert item["category"] == "conflict" and {item["a"]["id"], item["b"]["id"]} == {kept_id, negative["id"]}
    result = resolve(session, users["u1"], item, "dismiss")
    assert result["status"] == "applied" and result["experiences"] == []
    assert {(r["experience_id"], r["version"]) for r in result["results"]} == {(kept_id, 1), (negative["id"], 1)}
    assert session.get(Experience, negative["id"]).status == "active" and candidates(session, users["u1"]) == []
    # 任一方有了新版本后重新参与检测
    kept = session.get(Experience, kept_id)
    current = experiences._current(session, kept)
    session.add(
        ExperienceVersion(
            id="manual-v2",
            experience_id=kept.id,
            version=2,
            kind=current.kind,
            content=current.content,
            refs=current.refs,
            source=current.source,
            confirmed_by="u1",
            confirmed_at=current.confirmed_at,
        )
    )
    kept.current_version = 2
    [again] = candidates(session, users["u1"])
    assert {again["a"]["version"], again["b"]["version"]} == {1, 2}


def test_personal_view_only_changes_own_experience_in_a_mixed_pair(pool):
    session, users = pool
    domain_rule = shared(session, users, WINDOW_A, owner="u3", approver="u2")
    own = save(session, users["u1"], WINDOW_A + "。")
    [item] = candidates(session, users["u1"])
    assert item["a"]["id"] == own["id"] and item["b"]["id"] == domain_rule["id"]  # 个人经验在前
    assert item["decisions"] == ["keep_both", "keep_b", "dismiss"]
    for decision in ("merge", "keep_a"):
        with pytest.raises(Forbidden):
            resolve(session, users["u1"], item, decision, content="合并正文")
    with pytest.raises(Invalid):
        resolve(session, users["u1"], item, "keep_both", applies_when_b="只写业务域那条")
    result = resolve(session, users["u1"], item, "keep_both", applies_when_a="本人按月统计时")
    assert result["results"] == [{"experience_id": own["id"], "version": 2}]
    domain_experience = session.get(Experience, domain_rule["id"])
    assert domain_experience.current_version == 1 and domain_experience.status == "active"
    assert experiences._current(session, domain_experience).applies_when is None
    assert candidates(session, users["u1"]) == []
    # 业务域经验之间只在业务域视角里比较（历史数据里两条已批准的重复经验）
    legacy = save(session, users["u3"], WINDOW_A + "！")
    experiences.submit_experience(session, users["u3"], legacy["id"], domain_id="domain-a")
    session.get(Experience, legacy["id"]).review_status = "approved"
    assert candidates(session, users["u3"]) == []
    [pair] = candidates(session, users["u2"], "domain", "domain-a")
    assert {pair["a"]["id"], pair["b"]["id"]} == {domain_rule["id"], legacy["id"]}


def test_domain_merge_waits_for_another_maintainer_and_then_supersedes(pool):
    session, users = pool
    approved = shared(session, users, WINDOW_A)
    pending = save(session, users["u1"], WINDOW_A + "。", ref="mv2")
    experiences.submit_experience(session, users["u1"], pending["id"], domain_id="domain-a")
    # 与已批准经验重复、尚未裁决：批准被拒
    with pytest.raises(Conflict, match="请先裁决"):
        experiences.approve_experience(session, users["u3"], pending["id"])
    with pytest.raises(Forbidden):
        candidates(session, users["u1"], "domain", "domain-a")
    with pytest.raises(Invalid):
        candidates(session, users["u2"], "domain")
    [item] = candidates(session, users["u2"], "domain", "domain-a")
    assert item["domain_id"] == "domain-a" and item["decisions"] == list(ec.DECISIONS)

    result = resolve(session, users["u2"], item, "merge", content=WINDOW_A, applies_when="按月")
    assert result["status"] == "pending_review" and result["domain_id"] == "domain-a"
    merged = result["experiences"][0]
    assert merged["review_status"] == "pending" and merged["owner_id"] == merged["submitted_by"] == "u2"
    assert merged["replaces"] == [item["a"]["id"], item["b"]["id"]] and merged["applies_when"] == "按月"
    assert set(merged["replaces"]) == {approved["id"], pending["id"]}
    # 批准前原经验照常生效
    assert session.get(Experience, approved["id"]).status == "active"
    recalled = experiences.recall(session, users["u3"], metric_codes=["metric_a"])
    assert approved["id"] in {entry["id"] for entry in recalled}
    assert candidates(session, users["u2"], "domain", "domain-a") == []

    with pytest.raises(Forbidden, match="禁止自审"):
        experiences.approve_experience(session, users["u2"], merged["id"])
    experiences.approve_experience(session, users["u3"], merged["id"])
    for old in (approved, pending):
        assert session.get(Experience, old["id"]).status == "superseded"
        assert session.get(ExperienceVersion, old["version_id"]).superseded_by == merged["version_id"]
    assert session.get(ExperienceArbitration, result["id"]).status == "applied"
    replaced = [row for row in session.added if isinstance(row, AuditEvent) and row.action == "experience.replace"]
    assert {row.object_id for row in replaced} == {approved["id"], pending["id"]}
    assert all(row.detail["replacement_id"] == merged["id"] for row in replaced)
    assert candidates(session, users["u2"], "domain", "domain-a") == []


def test_domain_rejection_marks_arbitration_rejected_and_the_pair_reappears(pool):
    session, users = pool
    approved = shared(session, users, WINDOW_A)
    pending = save(session, users["u1"], WINDOW_B)
    experiences.submit_experience(session, users["u1"], pending["id"], domain_id="domain-a")
    [item] = candidates(session, users["u2"], "domain", "domain-a")
    assert item["category"] == "conflict"
    result = resolve(session, users["u2"], item, "merge", content=WINDOW_B)
    merged = result["experiences"][0]
    experiences.reject_experience(session, users["u3"], merged["id"], note="正文不准确")
    assert session.get(ExperienceArbitration, result["id"]).status == "rejected"
    assert session.get(Experience, approved["id"]).status == "active"
    assert session.get(Experience, pending["id"]).review_status == "pending"
    [again] = candidates(session, users["u2"], "domain", "domain-a")
    assert {again["a"]["id"], again["b"]["id"]} == {approved["id"], pending["id"]}


def test_domain_keep_both_creates_two_reviews_and_applies_after_both_approvals(pool):
    session, users = pool
    first = shared(session, users, WINDOW_A)
    second = save(session, users["u1"], WINDOW_B)
    experiences.submit_experience(session, users["u1"], second["id"], domain_id="domain-a")
    [item] = candidates(session, users["u2"], "domain", "domain-a")
    with pytest.raises(Invalid):
        resolve(session, users["u2"], item, "keep_both", applies_when_a="按月")
    result = resolve(session, users["u2"], item, "keep_both", applies_when_a="按月", applies_when_b="按周")
    assert result["status"] == "pending_review" and len(result["results"]) == 2
    created = {view["replaces"][0]: view for view in result["experiences"]}
    assert set(created) == {first["id"], second["id"]}
    assert all(view["review_status"] == "pending" and view["version"] == 1 for view in created.values())
    # 裁决生成的待复核经验与它要替代的原经验、与另一方之间不算未裁决
    experiences.approve_experience(session, users["u3"], created[first["id"]]["id"])
    assert session.get(Experience, first["id"]).status == "active"
    assert session.get(ExperienceArbitration, result["id"]).status == "pending_review"
    experiences.approve_experience(session, users["u3"], created[second["id"]]["id"])
    assert session.get(Experience, second["id"]).status == "superseded"
    assert session.get(ExperienceArbitration, result["id"]).status == "applied"
    assert candidates(session, users["u2"], "domain", "domain-a") == []


def test_domain_keep_both_holds_first_approval_then_replaces_both(pool, domain_keep_both):
    session, users = pool
    pair, result = domain_keep_both
    first, second = result["experiences"]
    arbitration = session.get(ExperienceArbitration, result["id"])

    approved = experiences.approve_experience(session, users["u3"], first["id"], note="按月可用")
    assert ExperienceOut.model_validate(approved).status == "held"
    assert (session.get(Experience, first["id"]).status, approved["review_status"]) == ("held", "approved")
    assert (approved["reviewed_by"], approved["review_note"]) == ("u3", "按月可用")
    assert approved["reviewed_at"] and approved["superseded_by"] is None
    assert session.get(Experience, second["id"]).review_status == "pending"
    assert arbitration.status == "pending_review"
    assert_originals_active(session, users["u1"], pair)
    [event] = [e for e in audit_events(session, "experience.approve") if e.object_id == first["id"]]
    assert (event.actor_id, event.detail["note"]) == ("u3", "按月可用")
    assert audit_events(session, "experience.replace") == []

    last = experiences.approve_experience(session, users["u3"], second["id"])
    assert (last["status"], arbitration.status) == ("active", "applied")
    for old, new in ((pair["a"], first), (pair["b"], second)):
        assert new["replaces"] == [old["id"]]
        assert session.get(Experience, new["id"]).status == "active"
        assert session.get(Experience, old["id"]).status == "superseded"
        assert session.get(ExperienceVersion, old["version_id"]).superseded_by == new["version_id"]
    replaced = audit_events(session, "experience.replace")
    assert len(replaced) == 2
    assert {(e.object_id, e.detail["replacement_id"], e.detail["superseded_by"]) for e in replaced} == {
        (pair["a"]["id"], first["id"], first["version_id"]),
        (pair["b"]["id"], second["id"], second["version_id"]),
    }
    recalled = experiences.recall(session, users["u1"], metric_codes=["metric_a"])
    assert {row["id"] for row in recalled} == {first["id"], second["id"]}


def test_domain_keep_both_rejecting_second_withdraws_held_and_reopens_pair(pool, domain_keep_both):
    session, users = pool
    pair, result = domain_keep_both
    first, second = result["experiences"]
    approved = experiences.approve_experience(session, users["u3"], first["id"], note="按月可用")
    rejected = experiences.reject_experience(session, users["u3"], second["id"], note="按周不适用")
    assert (rejected["review_status"], rejected["review_note"]) == ("rejected", "按周不适用")
    withdrawn = session.get(Experience, first["id"])
    assert (withdrawn.status, withdrawn.review_status) == ("revoked", "approved")
    assert (withdrawn.reviewed_by, withdrawn.review_note) == ("u3", "按月可用")
    assert withdrawn.reviewed_at.isoformat() == approved["reviewed_at"]
    assert session.get(ExperienceArbitration, result["id"]).status == "rejected"
    [event] = audit_events(session, "experience.withdraw")
    assert (event.object_id, event.detail["arbitration_id"], event.detail["rejected_id"]) == (
        first["id"],
        result["id"],
        second["id"],
    )
    assert event.detail["reason"] == "同一裁决中的另一条经验已被驳回"
    assert audit_events(session, "experience.replace") == []
    assert_originals_active(session, users["u1"], pair)
    [again] = candidates(session, users["u2"], "domain", "domain-a")
    assert again == pair
    retry = resolve(session, users["u2"], again, "keep_both", applies_when_a="工作日", applies_when_b="周末")
    assert retry["id"] != result["id"] and retry["status"] == "pending_review"


def test_domain_keep_both_rejecting_first_withdraws_pending_sibling(pool, domain_keep_both):
    session, users = pool
    pair, result = domain_keep_both
    first, second = result["experiences"]
    experiences.reject_experience(session, users["u3"], first["id"], note="需重新裁决")
    assert session.get(ExperienceArbitration, result["id"]).status == "rejected"
    sibling = session.get(Experience, second["id"])
    assert (sibling.review_status, sibling.review_note) == ("rejected", "同一裁决中的另一条经验已被驳回")
    for locale, reason in (
        ("en", "Another experience in the same arbitration was rejected."),
        ("zh-TW", "同一裁決中的另一條經驗已被駁回"),
    ):
        with locale_context(locale):
            rows = experiences.list_experiences(session, users["u2"], scope="domain", review_status="rejected")
            assert {row["id"]: row["review_note"] for row in rows} == {first["id"]: "需重新裁决", second["id"]: reason}
    [event] = audit_events(session, "experience.withdraw")
    assert event.object_id == sibling.id and event.detail["reason"] == sibling.review_note
    assert event.detail["arbitration_id"] == result["id"]
    for new in (first, second):
        with pytest.raises(Conflict):
            experiences.approve_experience(session, users["u3"], new["id"])
        with pytest.raises(Conflict):
            experiences.submit_experience(session, users["u2"], new["id"], domain_id="domain-a")
    assert_originals_active(session, users["u1"], pair)
    assert candidates(session, users["u2"], "domain", "domain-a") == [pair]


def test_domain_keep_both_rejection_restores_legacy_early_replacement(pool, domain_keep_both):
    session, users = pool
    pair, result = domain_keep_both
    first, second = result["experiences"]
    # 升级时尚待复核的旧裁决：第一条已经替代了原经验。
    session.get(Experience, first["id"]).review_status = "approved"
    session.get(Experience, pair["a"]["id"]).status = "superseded"
    session.get(ExperienceVersion, pair["a"]["version_id"]).superseded_by = first["version_id"]
    experiences.reject_experience(session, users["u3"], second["id"], note="重新划分条件")
    assert session.get(Experience, first["id"]).status == "revoked"
    assert_originals_active(session, users["u1"], pair)
    assert candidates(session, users["u2"], "domain", "domain-a") == [pair]


def test_keep_both_on_identical_text_survives_approval_dedup_and_recall(pool):
    """正文与引用完全相同、只靠适用条件区分的两条：批准查重与召回去重都不能把其中一条吞掉。"""
    session, users = pool
    first = shared(session, users, WINDOW_A)
    second = save(session, users["u1"], WINDOW_A)
    experiences.submit_experience(session, users["u1"], second["id"], domain_id="domain-a")
    with pytest.raises(Conflict, match="相同的已共享经验"):
        experiences.approve_experience(session, users["u3"], second["id"])
    [item] = candidates(session, users["u2"], "domain", "domain-a")
    result = resolve(session, users["u2"], item, "keep_both", applies_when_a="按月", applies_when_b="按周")
    for view in result["experiences"]:
        experiences.approve_experience(session, users["u3"], view["id"])
    assert {session.get(Experience, old["id"]).status for old in (first, second)} == {"superseded"}
    recalled = experiences.recall(session, users["u1"], metric_codes=["metric_a"])
    assert {entry["applies_when"] for entry in recalled} == {"按月", "按周"}


def test_stale_versions_arbitrated_pairs_and_unrelated_pairs_are_rejected(pool):
    session, users = pool
    first = save(session, users["u1"], WINDOW_A)
    unrelated = save(session, users["u1"], "完全不同的说明 key_z")
    second = save(session, users["u1"], WINDOW_A + "。")
    [item] = candidates(session, users["u1"])
    assert {first["id"], second["id"]} == {item["a"]["id"], item["b"]["id"]}
    with pytest.raises(Conflict, match="新版本"):
        resolve(session, users["u1"], {**item, "a": {**item["a"], "version": 9}}, "dismiss")
    with pytest.raises(Invalid):  # 不构成重复或冲突
        resolve(session, users["u1"], {**item, "b": {**item["b"], "id": unrelated["id"]}}, "dismiss")
    with pytest.raises(Invalid):  # 同一条经验
        resolve(session, users["u1"], {**item, "b": item["a"]}, "dismiss")
    with pytest.raises(NotFound):  # 别人的个人经验
        resolve(session, users["u2"], item, "dismiss")
    resolve(session, users["u1"], item, "dismiss")
    with pytest.raises(Conflict, match="已裁决"):
        resolve(session, users["u1"], item, "dismiss")


def test_conflicts_are_listed_before_duplicates_and_api_serializes_arbitration(pool):
    session, users = pool
    save(session, users["u1"], WINDOW_A)
    save(session, users["u1"], WINDOW_A + "。")
    save(session, users["u1"], "否决：统计窗口按 key_c 对齐", kind="negative")
    app = FastAPI()
    app.include_router(analysis_api.router)
    app.dependency_overrides[current_user] = lambda: users["u1"]
    app.dependency_overrides[get_session] = lambda: session

    @app.exception_handler(GovernanceError)
    async def governance_error(_, exc):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

    with TestClient(app) as client:
        listed = client.get("/api/analysis/experiences/conflicts")
        assert listed.status_code == 200, listed.text
        body = listed.json()
        assert body["truncated"] is False
        categories = [item["category"] for item in body["items"]]
        assert categories == sorted(categories, key=lambda c: c != "conflict") and "duplicate" in categories
        duplicate = next(item for item in body["items"] if item["category"] == "duplicate")
        payload = {
            "scope": "personal",
            "experience_a_id": duplicate["a"]["id"],
            "version_a": duplicate["a"]["version"],
            "experience_b_id": duplicate["b"]["id"],
            "version_b": duplicate["b"]["version"],
            "decision": "merge",
            "content": WINDOW_A,
        }
        resolved = client.post("/api/analysis/experiences/conflicts/resolve", json=payload)
        assert resolved.status_code == 200, resolved.text
        result = resolved.json()
        assert result["status"] == "applied" and result["results"][0]["version"] == 1
        assert result["experiences"][0]["source"]["arbitration_id"] == result["id"]
        assert client.post("/api/analysis/experiences/conflicts/resolve", json=payload).status_code == 409
        assert client.get("/api/analysis/experiences/conflicts", params={"scope": "domain"}).status_code == 422
        assert client.get("/api/analysis/experiences/conflicts", params={"scope": "other"}).status_code == 422
