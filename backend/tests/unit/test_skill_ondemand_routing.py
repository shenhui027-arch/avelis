"""v1.12.0 两级渐进式按需 Skill 路由/加载（对标 Picus）与分析智能体统一接入单元测试。

覆盖场景：
1. 显式指定 skills=[...] 置顶直通 + 自动推荐未显式指定的高相关已授权技能；
2. 触发器（含 glob）、关键词、业务域、适用场景与优先级的确定性排序；
3. L1 紧凑目录的条数、字符与 Token 预算截断与溢出提示（绝不预注入完整 SKILL.md 正文）；
4. L2 按需加载 load_skill(name, section=None)（章节提取、围栏代码块免疫、同会话去重、会话累计预算）；
5. L2 附带参考文件 read_skill_reference(name, path) 与严格路径穿越/隐藏文件/二进制防护；
6. 权限模型完整保留：未发布/待审核拦截、跨业务域越权明确拒绝并记录审计/遥测、管理员放行；
7. 降级兜底与历史 run 快照兼容（缺失遥测字段与精简元数据字典安全恢复）；
8. AnalysisToolbox + agent.reason() 端到端接线：技能遥测（skills_indexed/skills_routed/skills_loaded）、
   propose_ui_action 前端工具挂载、PresentationRouter 提示与 show_ui(spec_stream=...) 联调。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

from avelis.analysis import agent
from avelis.analysis.spec_stream import encode_spec_stream
from avelis.analysis.tools import CONCURRENT_READ_ONLY_TOOLS, AnalysisToolbox, Budget
from avelis.governance.errors import Forbidden, Invalid, NotFound
from avelis.skills.loader import SkillLoader, extract_markdown_sections
from avelis.skills.router import (
    SkillRoutingContext,
    build_routing_context,
    format_on_demand_guidance,
    route_skills,
)


def _skill_entry(
    name: str,
    *,
    description: str = "通用分析方法",
    summary: str | None = None,
    tags: list[str] | None = None,
    triggers: list[str] | None = None,
    scenarios: list[str] | None = None,
    domains: list[str] | None = None,
    priority: int = 0,
    status: str = "listed",
    version_status: str = "approved",
    version: int = 1,
    files: list[dict] | None = None,
    title: str | None = None,
) -> dict:
    fm: dict = {"name": name, "description": description, "metadata": {}}
    if summary:
        fm["summary"] = summary
    if title:
        fm["metadata"]["title"] = title
    if tags:
        fm["tags"] = tags
    if triggers:
        fm["triggers"] = triggers
    if scenarios:
        fm["scenarios"] = scenarios
    if domains:
        fm["domains"] = domains
    if priority:
        fm["priority"] = priority
    return {
        "skill_id": f"sk-{name}",
        "name": name,
        "status": status,
        "description": description,
        "version": version,
        "version_id": f"ver-{name}-v{version}",
        "version_status": version_status,
        "frontmatter": fm,
        "files": files
        if files is not None
        else [
            {"path": "SKILL.md", "size": 512, "kind": "skill_md"},
            {"path": "references/guide.md", "size": 256, "kind": "reference"},
            {"path": "scripts/helper.py", "size": 128, "kind": "script"},
        ],
        "has_scripts": True,
        "line_count": 40,
    }


SAMPLE_BODY = """# 总体目标

用于执行结构化归因排查，严格基于已发布口径。

## 核查步骤

1. 先核查数据覆盖度与采集新鲜度。
2. 再拆解各维度贡献。

### 嵌套细节

```markdown
## 代码块里的伪标题
不要被解析成真实章节。
```

完成上述核查后继续。

## 报告表述规范

结论优先说明主要驱动因素与未解释部分。
"""


# --- 1. L1 路由：显式直通、触发器/关键词/域排序、预算截断 -------------------------------


def test_explicit_skills_pinned_first_with_auto_recommendations():
    catalog = [
        _skill_entry("alpha-method", description="基础核查方法", tags=["基础"]),
        _skill_entry("beta-method", description="自定义复盘模板", tags=["复盘"]),
        _skill_entry(
            "variance-triage",
            description="指标异动归因与波动拆解指南",
            triggers=["异动*", "波动拆解"],
            tags=["归因", "change"],
            priority=20,
        ),
        _skill_entry("unrelated-archive", description="历史归档整理手册", priority=80),
    ]
    ctx = SkillRoutingContext(
        question="为什么本周核心指标出现异动，需要做波动拆解？",
        explicit_skills=["beta-method", "alpha-method"],
        selected_tags=["change"],
        allowed_domains={"dom-1"},
    )
    res = route_skills(catalog, ctx, max_routed=3)

    # 显式技能按用户声明顺序严格置顶直通，且自动补齐高相关候选 variance-triage
    assert res.skills_routed == ["beta-method", "alpha-method", "variance-triage"]
    assert res.routed[0].explicit is True and "explicit" in res.routed[0].reasons
    assert res.routed[1].explicit is True
    assert res.routed[2].explicit is False and "trigger" in res.routed[2].reasons
    # 无关的高优先级技能不会被误自动路由
    assert "unrelated-archive" not in res.skills_routed
    assert 'pin="explicit"' in res.prompt_block
    assert 'recommended="true"' in res.prompt_block
    # L1 提示中绝不含完整正文
    assert "代码块里的伪标题" not in res.prompt_block


def test_deterministic_scoring_for_triggers_domains_and_priority():
    catalog = [
        _skill_entry(
            "generic-keyword",
            description="指标波动排查方法",
            priority=10,
        ),
        _skill_entry(
            "domain-affiliated",
            description="指标波动排查方法",
            domains=["dom-alpha"],
            priority=5,
        ),
        _skill_entry(
            "trigger-matched",
            description="特定口径异动排查手册",
            triggers=["metric_net_*", "异常跳变"],
            domains=["dom-alpha"],
            priority=1,
        ),
        _skill_entry(
            "tie-high-priority",
            description="专项对比核查",
            tags=["对比核查"],
            priority=30,
        ),
        _skill_entry(
            "tie-low-priority",
            description="专项对比核查",
            tags=["对比核查"],
            priority=5,
        ),
    ]
    ctx = SkillRoutingContext(
        question="分析 metric_net_margin 指标波动并做对比核查",
        selected_domains=["dom-alpha"],
        selected_metrics=["metric_net_margin"],
        allowed_domains={"dom-alpha"},
    )
    res = route_skills(catalog, ctx, max_routed=5)

    # trigger + domain 最高，其次 domain-affiliated 高于 generic-keyword，同词法命中按 priority 降序
    assert res.skills_routed[0] == "trigger-matched"
    assert res.skills_routed.index("domain-affiliated") < res.skills_routed.index("generic-keyword")
    assert res.skills_routed.index("tie-high-priority") < res.skills_routed.index("tie-low-priority")

    # 多次执行结果完全确定
    res_again = route_skills(catalog, ctx, max_routed=5)
    assert res.skills_indexed == res_again.skills_indexed
    assert res.skills_routed == res_again.skills_routed


def test_l1_index_respects_count_char_and_token_budgets():
    catalog = [
        _skill_entry(
            f"skill-{i:02d}",
            description=f"这是第 {i} 号通用分析技能的紧凑说明，用于验证条数与字符预算裁剪逻辑。" * 2,
            tags=[f"tag-{i}", "通用"],
            priority=50 - i,
        )
        for i in range(30)
    ]
    ctx = SkillRoutingContext(
        question="请做通用分析",
        explicit_skills=["skill-25"],
        allowed_domains=set(),
    )
    res = route_skills(catalog, ctx, max_indexed=10, char_budget=900, token_budget=400)

    assert len(res.indexed) <= 10
    assert res.skills_indexed[0] == "skill-25"  # 显式指定技能在预算紧缩时仍置顶保留
    assert res.omitted_count == 30 - len(res.indexed)
    assert res.omitted_count > 0
    assert f'count="{res.omitted_count}"' in res.prompt_block
    assert res.estimated_chars <= 950  # 含 overflow 尾标签
    guidance = format_on_demand_guidance(res)
    assert "load_skill" in guidance
    assert "skill-25" in guidance


def test_build_routing_context_extracts_selections_page_context_and_catalog_domains():
    scope = SimpleNamespace(
        question_type="change",
        metric_codes=["m_alpha"],
        dimensions=["region"],
        filters=[{"dimension": "channel", "values": ["online"]}],
    )
    catalog = SimpleNamespace(
        versions={"m_alpha": (SimpleNamespace(name="核心指标甲", domain_id="dom-a"), SimpleNamespace())}
    )
    ctx = build_routing_context(
        "为什么核心指标甲下降了？",
        explicit_skills=["exp-1"],
        selections=[{"kind": "members", "dimension": "region", "members": ["area-1"], "domain_id": "dom-b"}],
        page_context={"page": "dashboard", "host_state": {"domain": "dom-c", "metric_code": "m_beta"}},
        scope=scope,
        catalog=catalog,
        allowed_domains={"dom-a", "dom-b", "dom-c"},
    )
    assert ctx.explicit_skills == ["exp-1"]
    assert set(ctx.selected_domains) == {"dom-a", "dom-b", "dom-c"}
    assert set(ctx.selected_metrics) == {"m_alpha", "m_beta"}
    assert "change" in ctx.selected_tags and "dashboard" in ctx.selected_tags
    assert "area-1" in ctx.context_text and "核心指标甲" in ctx.context_text


# --- 2. L2 按需加载：章节提取、去重缓存、预算、路径防穿越、越权拒绝 -------------------


def test_markdown_section_extraction_ignores_fenced_headings():
    sections = extract_markdown_sections(SAMPLE_BODY)
    titles = [s["title"] for s in sections]
    assert titles == ["总体目标", "核查步骤", "嵌套细节", "报告表述规范"]
    assert "代码块里的伪标题" not in titles


def test_l2_load_skill_section_dedup_and_session_budget():
    entry = _skill_entry("diag-skill", description="分章节排查技能", title="诊断手册（标准版）")
    bodies = {("diag-skill", 1): SAMPLE_BODY}
    loader = SkillLoader(
        [entry],
        allowed_domains=set(),
        body_reader=lambda name, ver: bodies[(name, ver)],
        max_section_chars=500,
        max_session_chars=900,
    )

    # 1. 按章节按需加载（支持全角括号标题容错匹配）
    sec1 = loader.load_skill("诊断手册(标准版)", section="核查步骤")
    assert sec1["name"] == "diag-skill"
    assert sec1["section"] == "核查步骤"
    assert sec1["cached"] is False
    assert "数据覆盖度" in sec1["body"]
    assert "报告表述规范" not in sec1["body"]
    assert "diag-skill" in loader.skills_loaded
    used_after_first = sec1["session_chars_used"]

    # 2. 同会话重复加载同一章节命中去重缓存，不额外扣减预算
    sec1_again = loader.load_skill("diag-skill", section="核查步骤")
    assert sec1_again["cached"] is True
    assert sec1_again["already_loaded"] is True
    assert loader.telemetry()["session_chars_used"] == used_after_first

    # 3. 请求不存在的章节返回清晰可选章节提示
    with pytest.raises(Invalid) as exc_info:
        loader.load_skill("diag-skill", section="不存在的章节")
    assert "核查步骤" in str(exc_info.value.message.template) or "核查步骤" in str(exc_info.value.message.params)

    # 4. 加载全文后再次调用 load_skill 全文或任一章节均命中去重缓存
    full = loader.load_skill("diag-skill")
    assert full["cached"] is False
    full_again = loader.load_skill("diag-skill")
    assert full_again["cached"] is True and full_again["already_loaded"] is True


def test_l2_session_budget_truncates_gracefully():
    e1 = _skill_entry("big-one", description="长正文技能一")
    e2 = _skill_entry("big-two", description="长正文技能二")
    loader = SkillLoader(
        [e1, e2],
        allowed_domains=set(),
        body_reader=lambda name, ver: "# 章节\n" + ("内容片段" * 200),
        max_body_chars=400,
        max_session_chars=512,
    )
    first = loader.load_skill("big-one")
    assert len(first["body"]) == 400 and first["truncated"] is True

    second = loader.load_skill("big-two")
    assert len(second["body"]) == 112 and second["truncated"] is True
    assert second["session_chars_used"] == 512

    # 预算耗尽后再次加载新技能优雅返回空正文+提示，不崩溃
    e3 = _skill_entry("big-three", description="长正文技能三")
    loader.refresh_catalog([e1, e2, e3])
    third = loader.load_skill("big-three")
    assert third["body"] == "" and third["truncated"] is True
    assert "预算" in third["body_note"]


@pytest.mark.parametrize(
    "bad_path",
    [
        "",
        "   ",
        "../secret.md",
        "references/../../etc/passwd",
        "/etc/passwd",
        "\\windows\\system32\\drivers\\etc\\hosts",
        "C:\\secret.txt",
        "references/.env",
        ".git/config",
        "references/guide.md\x00.txt",
        "SKILL.md",
    ],
)
def test_read_skill_reference_blocks_path_traversal_and_unsafe_paths(bad_path):
    entry = _skill_entry("safe-skill")
    loader = SkillLoader(
        [entry],
        allowed_domains=set(),
        body_reader=lambda n, v: SAMPLE_BODY,
        file_reader=lambda n, v, p, lim: ("ok", 2, False, False),
    )
    with pytest.raises(Invalid):
        loader.read_skill_reference("safe-skill", bad_path)
    assert any(item["reason"] == "invalid_path" for item in loader.denied_attempts)


def test_read_skill_reference_success_dedup_undeclared_and_binary():
    entry = _skill_entry(
        "ref-skill",
        files=[
            {"path": "SKILL.md", "size": 100, "kind": "skill_md"},
            {"path": "references/guide.md", "size": 64, "kind": "reference"},
            {"path": "assets/logo.png", "size": 128, "kind": "asset"},
        ],
    )

    def fake_reader(name: str, ver: int, path: str, limit: int):
        if path.endswith(".png"):
            return None, 128, False, True
        return "# 参考手册\n详细校验规则", 24, False, False

    loader = SkillLoader([entry], allowed_domains=set(), body_reader=lambda n, v: SAMPLE_BODY, file_reader=fake_reader)

    # 未声明文件被拒绝（防探测）
    with pytest.raises(NotFound):
        loader.read_skill_reference("ref-skill", "references/not-declared.md")

    # 二进制文件被拒绝
    with pytest.raises(Invalid):
        loader.read_skill_reference("ref-skill", "assets/logo.png")

    # 合法参考文件成功读取并计入去重缓存与 skills_loaded
    first = loader.read_skill_reference("ref-skill", "references/guide.md")
    assert first["cached"] is False and "详细校验规则" in first["content"]
    assert "ref-skill" in loader.skills_loaded

    second = loader.read_skill_reference("ref-skill", "references/guide.md")
    assert second["cached"] is True and second["already_loaded"] is True


def test_cross_domain_and_unpublished_skills_explicitly_denied_and_recorded():
    published_open = _skill_entry("open-skill", domains=["dom-open"], description="开放域技能")
    cross_domain = _skill_entry("secret-domain-skill", domains=["dom-secret"], description="机密域技能")
    unpublished_draft = _skill_entry(
        "draft-skill", status="pending", version_status="pending", description="待审核草稿"
    )

    # L1 路由过滤跨业务域与未发布技能，并写入 denied
    ctx = SkillRoutingContext(
        question="调用 secret-domain-skill 与 draft-skill",
        explicit_skills=["secret-domain-skill", "draft-skill"],
        allowed_domains={"dom-open"},
        is_admin=False,
    )
    route = route_skills([published_open, cross_domain, unpublished_draft], ctx)
    assert route.skills_indexed == ["open-skill"]
    assert route.skills_routed == []
    denied_map = {d["name"]: d["reason"] for d in route.denied}
    assert denied_map["secret-domain-skill"] == "domain_forbidden"
    assert denied_map["draft-skill"] == "not_published"

    # L2 工具明确拒绝跨业务域与未发布加载，并记录拒绝尝试
    loader = SkillLoader(
        [published_open],
        all_known_entries=[cross_domain, unpublished_draft],
        allowed_domains={"dom-open"},
        is_admin=False,
        body_reader=lambda n, v: SAMPLE_BODY,
    )
    with pytest.raises(Forbidden):
        loader.load_skill("secret-domain-skill")
    with pytest.raises(Forbidden):
        loader.load_skill("draft-skill")
    assert {d["name"]: d["reason"] for d in loader.denied_attempts} == {
        "secret-domain-skill": "domain_forbidden",
        "draft-skill": "not_published",
    }

    # 管理员允许访问已发布的受限域技能，但仍不得加载未发布技能
    admin_loader = SkillLoader(
        [published_open, cross_domain],
        all_known_entries=[unpublished_draft],
        allowed_domains=set(),
        is_admin=True,
        body_reader=lambda n, v: SAMPLE_BODY,
    )
    loaded = admin_loader.load_skill("secret-domain-skill")
    assert loaded["name"] == "secret-domain-skill" and "总体目标" in loaded["body"]
    with pytest.raises(Forbidden):
        admin_loader.load_skill("draft-skill")


def test_empty_catalog_and_legacy_minimal_entries_fallback_gracefully():
    empty_res = route_skills([], SkillRoutingContext(question="任意问题"))
    assert empty_res.skills_indexed == []
    assert empty_res.skills_routed == []
    assert empty_res.prompt_block == ""
    assert format_on_demand_guidance(empty_res) == ""

    # 历史精简字典（无 frontmatter / files / status 字段）依然正常工作
    legacy = [
        {"skill_id": "s1", "name": "legacy-guide", "description": "历史口径对比说明", "version": 1, "version_id": "v1"}
    ]
    res = route_skills(legacy, SkillRoutingContext(question="做一次历史口径对比", allowed_domains=set()))
    assert res.skills_indexed == ["legacy-guide"]
    assert res.skills_routed == ["legacy-guide"]


# --- 3. AnalysisToolbox + agent.py 端到端接线（Skill + ClientTools + PresentationRouter + SpecStream）---


def _make_toolbox(
    monkeypatch,
    *,
    skill_catalog: list[dict] | None = None,
    explicit_skills: list[str] | None = None,
    page_context: dict | None = None,
    allowed_domains: set[str] | None = None,
    is_admin: bool = False,
):
    checkpoint = {}
    if page_context is not None:
        checkpoint["page_context"] = page_context
    run = SimpleNamespace(
        id="run-ondemand-1",
        question="核心指标为何下降",
        deliverable="report",
        deliverable_options={},
        checkpoint=checkpoint,
        report={},
        model_adapter="test-model",
    )
    user = SimpleNamespace(id="user-1", is_active=True)

    class FakeSession:
        identity_map: dict = {}

        def get(self, cls, key, **kw):
            return user

        def scalar(self, *args, **kwargs):
            return None

        def scalars(self, *args, **kwargs):
            return []

        def add(self, obj):
            pass

        def flush(self):
            pass

        def commit(self):
            pass

    box = AnalysisToolbox(
        FakeSession(),
        user,
        run,
        SimpleNamespace(cards=[], versions={}),
        Budget(),
        explicit_skills=explicit_skills,
        skill_catalog=skill_catalog,
    )
    monkeypatch.setattr(box, "_authorize", lambda: None)
    monkeypatch.setattr(
        box, "_step", lambda kind, tool, args, status, output, **kw: steps.append((kind, tool, status, output))
    )
    monkeypatch.setattr(
        box,
        "_skill_domain_scope",
        lambda: (set(allowed_domains or set()), set(), is_admin),
    )
    steps: list[tuple] = []
    return box, steps


def test_toolbox_ondemand_skill_tools_telemetry_and_historical_restore(monkeypatch):
    monkeypatch.setattr("avelis.skills.storage.skill_md_body", lambda name, ver: SAMPLE_BODY)
    monkeypatch.setattr(
        "avelis.skills.storage.read_file",
        lambda name, ver, path, limit: ("参考指南内容", 18, False, False),
    )

    open_skill = _skill_entry("triage-guide", description="核心指标异动排查指南", triggers=["下降", "异动"])
    forbidden_skill = _skill_entry("restricted-guide", domains=["dom-restricted"], description="受限域指南")

    box, steps = _make_toolbox(
        monkeypatch,
        skill_catalog=[open_skill, forbidden_skill],
        explicit_skills=["triage-guide"],
        allowed_domains={"dom-public"},
    )
    monkeypatch.setattr(
        "avelis.skills.service.lookup_skill_record",
        lambda session, name: forbidden_skill if name == "restricted-guide" else None,
    )

    # load_skill 严禁并发（兼容 M3D 并发安全约束）
    assert "load_skill" not in CONCURRENT_READ_ONLY_TOOLS

    # L1 activate_skills 不预注入完整正文，仅生成紧凑索引并记录 route 步骤
    box.activate_skills([], question="核心指标为何下降？")
    assert box.skill_context() == ""  # 推理阶段默认不预灌正文
    index_prompt = box.skill_index_prompt()
    assert "triage-guide" in index_prompt and "restricted-guide" not in index_prompt
    assert "代码块里的伪标题" not in index_prompt
    assert box.skills_indexed == ["triage-guide"]
    assert box.skills_routed == ["triage-guide"]
    assert any(s[0] == "skill" and s[1] == "route" for s in steps)

    # 工具列表中暴露 load_skill 与 read_skill_reference
    tool_names = {t.name for t in box.tools()}
    assert {"load_skill", "read_skill_reference"} <= tool_names

    # L2 按需加载章节 + 参考文件 + 越权拒绝
    loaded = json.loads(box.load_skill("triage-guide", section="核查步骤"))
    assert loaded["name"] == "triage-guide" and loaded["section"] == "核查步骤"
    assert "数据覆盖度" in loaded["body"]

    ref_out = json.loads(box.read_skill_reference("triage-guide", "references/guide.md"))
    assert ref_out["content"] == "参考指南内容"

    denied_out = json.loads(box.load_skill("restricted-guide"))
    assert denied_out["status"] == "denied"
    assert any(d.get("skill") == "restricted-guide" for d in box.denials)

    telemetry = box.skill_telemetry()
    assert telemetry["skills_indexed"] == ["triage-guide"]
    assert telemetry["skills_routed"] == ["triage-guide"]
    assert telemetry["skills_loaded"] == ["triage-guide"]
    assert any(d["name"] == "restricted-guide" for d in telemetry["skills_denied"])

    # 快照与恢复保留去重缓存，且兼容缺失新字段的历史 run 快照
    snap = box.snapshot()
    restored, _ = _make_toolbox(monkeypatch, skill_catalog=[open_skill], allowed_domains={"dom-public"})
    restored.restore(snap, check_permissions=False)
    again = json.loads(restored.load_skill("triage-guide", section="核查步骤"))
    assert again["cached"] is True and again["already_loaded"] is True

    # 历史快照不含 skills_indexed/skills_routed/skills_loaded/_skill_loader_state
    legacy_snap = {k: v for k, v in snap.items()}
    legacy_snap["state"] = {
        k: v
        for k, v in snap["state"].items()
        if k
        not in {
            "skills_indexed",
            "skills_routed",
            "skills_loaded",
            "skills_denied",
            "skill_route_meta",
            "_skill_loader_state",
        }
    }
    legacy_box, _ = _make_toolbox(monkeypatch, skill_catalog=[open_skill], allowed_domains={"dom-public"})
    legacy_box.restore(legacy_snap, check_permissions=False)
    assert legacy_box.skill_telemetry() == {"skills_indexed": [], "skills_routed": [], "skills_loaded": []}


def test_agent_reason_integrates_l1_skills_client_tools_presentation_router_and_spec_stream(monkeypatch):
    monkeypatch.setattr("avelis.skills.storage.skill_md_body", lambda name, ver: SAMPLE_BODY)
    open_skill = _skill_entry("root-cause-guide", description="指标归因分析流程", triggers=["原因", "归因"])

    box, steps = _make_toolbox(
        monkeypatch,
        skill_catalog=[open_skill],
        explicit_skills=["root-cause-guide"],
        page_context={
            "page": "dashboard",
            "route": "/dashboards/d1",
            "host_state": {"page": "dashboard", "dashboard_id": "d1"},
        },
        allowed_domains={"dom-1"},
    )
    # 构造一个受治理数据集以触发 PresentationRouter 与 SpecStream
    ds = box._dataset(
        "governed",
        "指标对比",
        ["region", "metric_val"],
        [["A", 120], ["B", 80], ["C", 50]],
        meta={"units": {"metric_val": {"kind": "level"}}, "intent": {"group_by": ["region"]}},
    )
    monkeypatch.setattr(box, "record_context_pack", lambda: f"D{ds.seq}: 指标对比")
    monkeypatch.setattr("avelis.analysis.dataset_access.can_read_dataset", lambda *a, **kw: True)
    monkeypatch.setattr("avelis.analysis.dataset_projection.dataset_meta", lambda session, d: dict(d.meta or {}))

    # 1. 验证 propose_ui_action 工具挂载与校验
    assert "propose_ui_action" in {t.name for t in box.tools()}
    action_out = json.loads(
        box.propose_ui_action(
            "navigate_to",
            {"path": "/dashboards/d1"},
            title="前往看板",
            reason="核对筛选维度",
        )
    )
    assert action_out["ok"] is True
    assert action_out["client_action"]["tool"] == "navigate_to"
    assert action_out["client_action"]["read_only"] is True
    assert action_out["client_action"]["requires_confirmation"] is False

    write_action_out = json.loads(
        box.propose_ui_action(
            "draft_dashboard_card",
            {"dashboard_id": "d1", "title": "指标卡片", "component": "chart", "dataset_ref": f"D{ds.seq}"},
        )
    )
    assert write_action_out["ok"] is True
    assert write_action_out["client_action"]["requires_confirmation"] is True

    # 2. 验证 show_ui 直接支持紧凑 SpecStream JSONL
    stream_text = encode_spec_stream(
        [
            {"id": "root", "component": "Grid", "children": ["b1"]},
            {"id": "b1", "component": "BarList", "dataset": f"D{ds.seq}", "title": "区域分布"},
        ]
    )
    ui_out = json.loads(box.show_ui(spec_stream=stream_text))
    assert ui_out["ok"] is True and ui_out["datasets"] == [f"D{ds.seq}"]

    # 3. 验证 agent.reason() 提示词注入 L1 紧凑索引（无正文）+ PresentationRouter + ClientTools，且写回遥测
    captured_messages = []

    def fake_act(state, config):
        captured_messages.extend(state["messages"])
        # 模拟模型在推理循环中按需调用 load_skill
        box.load_skill("root-cause-guide", section="核查步骤")
        box.report = {"title": "结论", "summary": [], "claims": [], "conclusion": "no_material_change"}
        return {"messages": list(state["messages"]) + [AIMessage("ok")], "notes": []}

    monkeypatch.setattr(agent, "act", fake_act)
    monkeypatch.setattr(agent, "verify", lambda state, config: {"phase": "done"})

    agent.reason(
        {
            "question": "分析这个指标变化的原因并给出归因视图",
            "deliverable": "report",
            "context": {"today": "2026-09-15", "tz": "Asia/Shanghai", "window": {}},
            "scope": {"question_type": "change", "metric_codes": []},
        },
        {"configurable": {"toolbox": box, "model": None}},
    )

    assert len(captured_messages) >= 2
    sys_text = captured_messages[0].content
    user_text = captured_messages[1].content
    # 系统提示词不包含技能正文
    assert "代码块里的伪标题" not in sys_text
    # 用户消息包含 L1 紧凑目录（而非 SKILL.md 完整正文）、PresentationRouter 提示、Catalog 提示与 ClientTools 提示
    assert "root-cause-guide" in user_text
    assert "代码块里的伪标题" not in user_text
    assert "呈现路由：" in user_text
    assert "propose_ui_action" in user_text
    # 遥测完整落入 report
    assert box.report["skill_telemetry"]["skills_indexed"] == ["root-cause-guide"]
    assert box.report["skill_telemetry"]["skills_routed"] == ["root-cause-guide"]
    assert box.report["skill_telemetry"]["skills_loaded"] == ["root-cause-guide"]


def test_clipped_skill_can_fetch_tail_section_and_caches_only_complete_versions():
    entry = _skill_entry("partial")
    loader = SkillLoader(
        [entry],
        allowed_domains=set(),
        max_body_chars=256,
        max_section_chars=256,
        body_reader=lambda name, version: "## Start\n" + "x" * 300 + f"\n## Last\ntail v{version}",
        file_reader=lambda *args: ("partial", 2000, True, False),
    )
    assert loader.load_skill("partial")["truncated"]
    assert not loader.load_skill("partial", section="Start")["cached"]
    assert not loader.load_skill("partial", section="Start")["cached"]
    assert "tail v1" in loader.load_skill("partial", section="Last")["body"]
    assert loader.load_skill("partial", section="Last")["already_loaded"]
    for _ in range(2):
        result = loader.read_skill_reference("partial", "references/guide.md")
        assert result["truncated"] and not result["cached"]
    loader.refresh_catalog([_skill_entry("partial", version=2)])
    assert "tail v2" in loader.load_skill("partial", section="Last")["body"]
