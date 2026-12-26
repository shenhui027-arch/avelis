"""M8 分析智能体验收（ADR 0007）：合成电商数据集（scripts/ec_data.py，已灌入演示 StarRocks）。

确定性部分不依赖模型：直接驱动工具箱，断言受治理查询的值与生成数据集的标准答案（.demo/ec-truth.json）一致，
计算工具与数字核验的结果正确，越权与预算被拒绝；导出、任务暂停、定时入队走 HTTP API 与 worker 函数。
真实模型部分（llm）：对预埋了原因的问题发起分析，断言报告找到原因、全部核验通过、每一步都经过治理。
"""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

import pytest

from tests.conftest import Api

pytestmark = pytest.mark.acceptance
ctx: dict = {}
AUG, SEP = ("2026-08-01", "2026-08-31"), ("2026-09-01", "2026-09-30")


def truth() -> dict:
    import demo
    import ec_data

    path = demo.STATE / "ec-truth.json"
    if not path.exists():
        path.write_text(json.dumps(ec_data.generate().truth, ensure_ascii=False), encoding="utf-8")
    return json.loads(path.read_text(encoding="utf-8"))


def toolbox(username: str, budget=None):
    """以某个用户身份建一个分析运行与工具箱（不经过模型）。"""
    from sqlalchemy import select

    from avelis.analysis.tools import AnalysisToolbox, Budget
    from avelis.ask import service
    from avelis.db import session_scope
    from avelis.models import AnalysisRun, User

    scope = session_scope()
    session = scope.__enter__()
    user = session.scalar(select(User).where(User.username == username))
    run = AnalysisRun(user_id=user.id, question="验收：工具箱", trigger="manual", status="running")
    session.add(run)
    session.flush()
    box = AnalysisToolbox(
        session, user, run, service.visible_catalog(session, user, with_values=False), budget or Budget()
    )
    original_exit = scope.__exit__

    def close(*exc):  # 不经过模型的验收运行：结束时标为已停止，不在分析记录里一直显示“进行中”
        if run.status == "running":
            run.status = "stopped"
        return original_exit(*exc)

    scope.__exit__ = close
    return scope, session, run, box


def grounding_view(ds) -> dict:
    """数据集交给 ground_report 的结构（与 agent.verify 相同）。"""
    return {
        "kind": ds.kind,
        "columns": ds.columns,
        "rows": [dict(zip(ds.columns, r)) for r in ds.rows],
        "summary": ds.meta.get("summary"),
        "truncated": ds.truncated,
        **{k: ds.meta.get(k) for k in ("units", "summary_units", "window", "explore", "assumption", "partial")},
    }


def rows(ds_json: str) -> list[dict]:
    view = json.loads(ds_json)
    assert "error" not in view, view
    return [dict(zip(view["columns"], r)) for r in view["rows"]]


def test_00_setup_ec_domain_and_metrics(stack, admin: Api):
    import demo
    import ec_data

    from avelis import demo_setup

    client, env, _ = stack
    conn = demo.sr_root(env)
    try:
        assert ec_data.loaded_checksum(conn), "电商数据集未灌入：先运行 uv run scripts/ec_data.py load"
    finally:
        conn.close()
    demo_setup.setup(reset=False, metrics=True, ec=True)
    pw = env["AVELIS_DEMO_USER_PASSWORD"]
    ctx["apis"] = {u: Api(client, u, pw) for u in ("zhang", "li", "wang", "sun")}
    metrics = {m["code"]: m for m in admin.get("/api/metrics")}
    for code in (
        "ec_gmv",
        "ec_orders",
        "ec_aov",
        "ec_store_sales",
        "ec_visitors",
        "ec_conversion",
        "ec_roi",
        "ec_delivery_hours",
        "ec_satisfaction",
        "ec_category_sales",
        "ec_refund",
    ):
        assert metrics[code]["versions"][0]["status"] == "published", (code, metrics[code])
    ds = next(d for d in admin.get("/api/datasources") if d["name"] == demo_setup.EC_SOURCE)
    assets = admin.get("/api/assets", params={"datasource_id": ds["id"]})
    assert len(assets) == len(ec_data.TABLES) + len(ec_data.VIEWS)
    domain = next(d for d in admin.get("/api/domains") if d["code"] == "ec")
    assert all(a["domain_id"] == domain["id"] for a in assets)
    ctx["truth"] = truth()


def test_01_governed_query_matches_generated_truth_and_contribution(admin: Api):
    scope, session, run, box = toolbox("wang")
    try:
        d1 = rows(
            box.query_metric(
                metric_codes=["ec_gmv"],
                start_date=SEP[0],
                end_date=SEP[1],
                group_by=["region"],
                filters=[{"dimension": "channel", "values": ["门店"]}],
                compare="custom",
                compare_start=AUG[0],
                compare_end=AUG[1],
                purpose="各区域门店成交额 9 月对比自然月 8 月",
            )
        )
        by_region = {r["region"]: r for r in d1}
        expected = ctx["truth"]["region_channel_month"]
        assert Decimal(str(by_region["华南"]["成交额"])) == Decimal(
            expected[str(("SC", "门店", "2026-09"))]["paid_amount"]
        )
        assert Decimal(str(by_region["华南"]["成交额·对比期"])) == Decimal(
            expected[str(("SC", "门店", "2026-08"))]["paid_amount"]
        )  # 自定义对比期：自然月 8 月
        # 差额拆解的各区域变化相加等于总变化
        contribution = json.loads(
            box.contribution(dataset="D1", keys=["region"], current="成交额", previous="成交额·对比期")
        )
        changes = [Decimal(str(r[contribution["columns"].index("change")])) for r in contribution["rows"]]
        assert len(changes) == 4 and sum(changes) == Decimal(str(contribution["summary"]["total"]["change"]))
        # 门店维度下钻：深圳福田中心店 9 月 10 日关店，是华南门店成交额下降最多的门店
        rows(
            box.query_metric(
                metric_codes=["ec_store_sales"],
                start_date=SEP[0],
                end_date=SEP[1],
                group_by=["store"],
                filters=[{"dimension": "region", "values": ["华南"]}],
                compare="previous_period",
                purpose="华南各门店 9 月对比上一期",
            )
        )
        drill = rows(box.contribution(dataset="D3", keys=["store"], current="门店成交额", previous="门店成交额·上一期"))
        assert drill[0]["store"] == "深圳福田中心店" and Decimal(str(drill[0]["change"])) < 0
        ctx["contribution_ds"] = {"rows": drill}
    finally:
        scope.__exit__(None, None, None)


def test_02_factor_decomposition_and_daily_gap(admin: Api):
    scope, session, run, box = toolbox("wang")
    try:
        rows(
            box.query_metric(
                metric_codes=["ec_gmv", "ec_orders", "ec_aov"],
                start_date=SEP[0],
                end_date=SEP[1],
                filters=[{"dimension": "region", "values": ["华东"]}, {"dimension": "channel", "values": ["线上"]}],
                compare="previous_period",
                purpose="华东线上成交额 = 订单数 × 客单价",
            )
        )
        out = json.loads(
            box.factor_decompose(
                dataset="D1",
                total={"name": "成交额", "current": "成交额", "previous": "成交额·上一期"},
                factors=[
                    {"name": "订单数", "current": "订单数", "previous": "订单数·上一期", "metric_code": "ec_orders"},
                    {"name": "客单价", "current": "客单价", "previous": "客单价·上一期", "metric_code": "ec_aov"},
                ],
            )
        )
        assert "error" not in out, out
        factor_rows = [dict(zip(out["columns"], r)) for r in out["rows"]]
        parts = {r["factor"]: r for r in factor_rows}
        change = Decimal(str(out["summary"]["total"]["change"]))
        # 各行（含输入不一致时单列的“未解释差额”）相加正好等于总差额；未解释差额不归给任何因子
        assert sum(Decimal(str(r["contribution"])) for r in factor_rows) == change
        assert abs(Decimal(str(out["summary"]["unexplained"]))) <= abs(change) * Decimal("0.005")
        assert Decimal(str(parts["订单数"]["contribution"])) < 0  # 抖音投放削减：订单数下降是主因
        assert parts["订单数"]["factor_metric_code"] == "ec_orders"  # 原因按编码关联
        # 按日看门店订单：北京 3 家店 9 月 28 日客流计数器故障，门店日视图当天缺这 3 家店
        daily = rows(
            box.query_metric(
                metric_codes=["ec_store_orders"],
                start_date="2026-09-27",
                end_date="2026-09-28",
                group_by=["store"],
                filters=[{"dimension": "city", "values": ["北京"]}],
                time_grain="day",
                purpose="北京门店按日",
            )
        )
        per_day = {d: len([r for r in daily if r["period"] == d]) for d in ("2026-09-27", "2026-09-28")}
        assert per_day == {"2026-09-27": 5, "2026-09-28": 2}
        cover = json.loads(box.coverage(dataset="D3", keys=["store"], start_date="2026-09-27", end_date="2026-09-28"))
        assert cover["summary"]["members_with_gaps"] == 3 and cover["summary"]["missing_total"] == 3
        # 派生数字：排除某家店后的合计由工具从数据集中算出，可被引用、可核验
        derived = json.loads(
            box.derive(
                label="9-27 其余门店订单",
                formula="total - one",
                values=[
                    {"name": "total", "dataset": "D3", "column": "门店订单数", "match": {"period": "2026-09-27"}},
                    {
                        "name": "one",
                        "dataset": "D3",
                        "column": "门店订单数",
                        "match": {"period": "2026-09-27", "store": daily[0]["store"]},
                    },
                ],
            )
        )
        day = [r for r in daily if r["period"] == "2026-09-27"]
        assert Decimal(str(derived["summary"]["value"])) == sum(Decimal(str(r["门店订单数"])) for r in day) - Decimal(
            str(next(r for r in day if r["store"] == daily[0]["store"])["门店订单数"])
        )
        assert "error" in json.loads(
            box.derive(
                label="x", formula="__import__('os')", values=[{"name": "a", "dataset": "D3", "column": "门店订单数"}]
            )
        )
        # 同一天按订单为主表的口径不缺：数据缺口来自客流表（靠血缘定位）
        lineage = json.loads(box.lineage(qualified="default_catalog.ec_dw.dws_store_daily"))
        sources = {e["source"] for e in lineage["edges"]}
        assert "default_catalog.ec_org.store_daily_traffic" in sources
    finally:
        scope.__exit__(None, None, None)


def test_02b_explain_change_verdict_and_automatic_factor_decomposition(admin: Api):
    """ADR 0009 第 7 点：explain_change 的判定就是报告的结论类型；成交额是已发布比率口径“客单价 = 成交额 / 订单数”的
    分子，自动给出 成交额 = 订单数 × 客单价 的 LMDI 拆解（真实数据，与生成数据集的标准答案对账）。"""
    t = ctx["truth"]
    month_total = lambda m: sum(Decimal(v["paid_amount"]) for k, v in t["region_month"].items() if m in k)  # noqa: E731
    scope, session, run, box = toolbox("wang")
    try:
        out = json.loads(
            box.dispatch(
                "explain_change",
                {
                    "metric_code": "ec_gmv",
                    "start_date": SEP[0],
                    "end_date": SEP[1],
                    "compare_start": AUG[0],
                    "compare_end": AUG[1],
                    "dimensions": ["region"],
                },
            )
        )
        assert "error" not in out, out
        summary = box.datasets()[out["dataset"]].meta["summary"]
        change = month_total("2026-09") - month_total("2026-08")
        assert Decimal(str(summary["total"]["change"])) == change and summary["conclusion"] == "ranked_reasons"
        from avelis.analysis.grounding import scope_key

        assert box.explanations[scope_key("ec_gmv", [], summary["scope"])] == "ranked_reasons"
        factor = summary["factor_decomposition"]
        assert factor["ratio_metric"] == "ec_aov" and factor["factors"] == ["ec_orders", "ec_aov"], factor
        ds = box.datasets()[factor["dataset"]]
        parts = {r["factor_metric_code"]: r for r in (dict(zip(ds.columns, row)) for row in ds.rows)}
        assert sum(Decimal(str(r["contribution"])) for r in parts.values()) == change  # 贡献相加等于总差额
        assert Decimal(str(parts["ec_orders"]["contribution"])) < 0  # 订单数下降是负贡献
        # 第 7 点第 9 条：带筛选（华东）时总量、各维度与因子拆解的分母都只取华东，判定按这个范围单独登记
        east = [{"dimension": "region", "values": ["华东"]}]
        out = json.loads(
            box.dispatch(
                "explain_change",
                {
                    "metric_code": "ec_gmv",
                    "start_date": SEP[0],
                    "end_date": SEP[1],
                    "compare_start": AUG[0],
                    "compare_end": AUG[1],
                    "filters": east,
                },
            )
        )
        assert "error" not in out, out
        summary = box.datasets()[out["dataset"]].meta["summary"]
        ec = lambda m: Decimal(t["region_month"][str(("EC", m))]["paid_amount"])  # noqa: E731
        assert Decimal(str(summary["total"]["change"])) == ec("2026-09") - ec("2026-08")
        assert summary["scanned"] == ["channel"] and summary["scope"]["filters"] == east  # 区域被筛选：不再扫描
        factor = summary["factor_decomposition"]
        ds = box.datasets()[factor["dataset"]]
        assert sum(Decimal(str(dict(zip(ds.columns, row))["contribution"])) for row in ds.rows) == ec("2026-09") - ec(
            "2026-08"
        )
        assert box.explanations[scope_key("ec_gmv", east, summary["scope"])] == summary["conclusion"]
    finally:
        scope.__exit__(None, None, None)


def test_03_permission_budget_and_verification(admin: Api):
    from avelis.analysis.tools import Budget
    from avelis.analysis.verify import ground_report

    scope, session, run, box = toolbox("sun")  # 孙悦不在电商经营域
    try:
        denied = json.loads(
            box.query_metric(metric_codes=["ec_gmv"], start_date=SEP[0], end_date=SEP[1], purpose="越权")
        )
        assert denied["status"] == "denied" and not box.datasets()
        assert "ec_gmv" not in {m["code"] for m in json.loads(box.search_metrics())["metrics"]}
        assert "error" in json.loads(box.describe_asset(qualified="default_catalog.ec_dw.dws_region_daily"))
    finally:
        scope.__exit__(None, None, None)
    scope, session, run, box = toolbox("wang", Budget(tool_calls=5, queries=1))  # 其余工具 3 次，2 次留给报告
    try:  # 经统一分发层调用（与模型调用同一路径）：每次尝试都计数
        rows(
            box.dispatch(
                "query_metric",
                {
                    "metric_codes": ["ec_refund"],
                    "start_date": SEP[0],
                    "end_date": SEP[1],
                    "group_by": ["region"],
                    "purpose": "退款",
                },
            )
        )
        again = json.loads(
            box.dispatch(
                "query_metric",
                {"metric_codes": ["ec_refund"], "start_date": AUG[0], "end_date": AUG[1], "purpose": "超出查询预算"},
            )
        )
        assert "查询额度已用完" in again["error"] and "计算工具与 submit_report 仍可用" in again["error"]
        box.dispatch("search_metrics", {})
        over = json.loads(box.dispatch("search_metrics", {}))
        assert "上限" in over["error"] and box.budget.used_tools == 3  # 工具次数用完
        ds = box.datasets()["D1"]
        rendered, verification = ground_report(
            {
                "title": "退款",
                "summary": "退款",
                "claims": [
                    {
                        "type": "fact",
                        "parts": ["华南退款 ", {"dataset": "D1", "column": "退款金额", "match": {"region": "华南"}}],
                    },
                    {"type": "fact", "parts": ["华南退款 1.00"], "refs": ["D1"]},
                    {
                        "type": "fact",
                        "parts": ["西藏退款 ", {"dataset": "D1", "column": "退款金额", "match": {"region": "西藏"}}],
                    },
                ],
            },
            {"D1": grounding_view(ds)},
            None,
        )
        assert [c["status"] for c in verification["claims"]] == ["verified", "unverified", "unverified"]
        assert (
            rendered["claims"][0]["text"].startswith("华南退款 ")
            and rendered["claims"][0]["segments"][1]["measure"] == "level"
        )
    finally:
        scope.__exit__(None, None, None)


def test_04_api_requires_model_and_result_policy(admin: Api):
    wang = ctx["apis"]["wang"]
    refused = wang.post("/api/analysis/runs", {"question": "为什么 9 月华南门店成交额下降？"}, expect=409)
    assert "支持工具调用的模型" in refused["detail"]
    admin.put("/api/model-settings", {"policy": {"send_results": False, "send_code": True}})
    off = wang.post("/api/analysis/runs", {"question": "为什么 9 月华南门店成交额下降？"}, expect=409)
    assert "需保密请接入本地模型" in off["detail"]
    admin.put("/api/model-settings", {"policy": {"send_results": True, "send_code": True}})


def test_05_export_and_dataset_csv(admin: Api):
    """用确定性工具箱产出的运行验证导出：PDF / Markdown / CSV 与报告一致，他人不可见。"""
    from avelis.analysis.verify import ground_report

    scope, session, run, box = toolbox("wang")
    try:
        d = rows(
            box.query_metric(
                metric_codes=["ec_visitors"],
                start_date=SEP[0],
                end_date=SEP[1],
                group_by=["district"],
                purpose="各商圈等级客流",
            )
        )
        top = max(d, key=lambda r: Decimal(str(r["进店客流"])))
        ds = box.datasets()["D1"]
        run.report, run.verification = ground_report(
            {
                "title": "商圈等级与客流",
                "summary": "核心商圈客流最高。",
                "claims": [
                    {
                        "type": "fact",
                        "parts": [
                            {"dataset": "D1", "label": "district", "match": {"district": top["district"]}},
                            "客流 ",
                            {"dataset": "D1", "column": "进店客流", "match": {"district": top["district"]}},
                        ],
                    },
                    {"type": "fact", "parts": ["社区店客流 1"], "refs": ["D1"]},
                ],
            },
            {"D1": grounding_view(ds)},
            None,
        )
        run.status = "succeeded"
        run_id = run.id
    finally:
        scope.__exit__(None, None, None)
    wang, li = ctx["apis"]["wang"], ctx["apis"]["li"]
    view = wang.get(f"/api/analysis/runs/{run_id}")
    assert view["verification"]["unverified"] == 1 and view["datasets"][0]["ref"] == "D1"
    md = wang.client.get(f"/api/analysis/runs/{run_id}/export", params={"format": "md"}, headers=wang.headers)
    assert md.status_code == 200 and "关键发现" in md.text and "## 附录" not in md.text and "```sql" not in md.text
    full = wang.client.get(
        f"/api/analysis/runs/{run_id}/export", params={"format": "md", "audience": "full"}, headers=wang.headers
    )
    assert full.status_code == 200 and "正文直接写了数字或数量，没有引用数据，来源无法核实" in full.text
    assert "出现数字“1”" not in full.text  # 给模型的原始修订提示不进入交付文件。
    assert all(part in full.text for part in ("## 附录", "### 用到的数据", "### 查询明细", "#### D1 ", "```sql"))
    sources = wang.client.get(f"/api/analysis/runs/{run_id}/export", params={"format": "csv"}, headers=wang.headers)
    lines = sources.content.decode("utf-8-sig").splitlines()
    assert lines[0].startswith("位置,类型,显示值,来源标签,数据集,取值路径") and any(
        ",D1,D1.进店客流[district=" in x and ",水平值," in x for x in lines
    )
    pdf = wang.client.get(f"/api/analysis/runs/{run_id}/export", params={"format": "pdf"}, headers=wang.headers)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and len(pdf.content) > 5000
    csv = wang.client.get(f"/api/analysis/runs/{run_id}/datasets/1/csv", headers=wang.headers)
    assert csv.content.startswith(b"\xef\xbb\xbf") and "进店客流" in csv.content.decode("utf-8-sig")
    li.get(f"/api/analysis/runs/{run_id}", expect=404)  # 只有发起人与管理员可见


def test_06_tasks_pause_and_schedule(admin: Api):
    from avelis.analysis import service as analysis_service
    from avelis.db import session_scope, utcnow
    from avelis.models import AnalysisTask, Job

    wang = ctx["apis"]["wang"]
    task = wang.post(
        "/api/analysis/tasks",
        {
            "title": "月度门店成交额归因",
            "question": "上个月门店成交额为什么变化？",
            "window": {"kind": "last_month"},
            "schedule_cron": "0 9 1 * *",
        },
        expect=201,
    )
    assert task["status"] == "active" and task["next_run_at"]
    bad = wang.post(
        "/api/analysis/tasks", {"question": "上个月门店成交额为什么变化？", "schedule_cron": "61 9 * * *"}, expect=422
    )
    assert "cron" in json.dumps(bad, ensure_ascii=False)  # 问题合法，拒绝来自 cron 校验
    leap = wang.post(
        "/api/analysis/tasks", {"question": "闰日复盘：成交额为什么变化？", "schedule_cron": "0 9 29 2 *"}, expect=201
    )
    assert leap["next_run_at"].startswith("2028-02-29")
    wang.patch(f"/api/analysis/tasks/{leap['id']}", {"status": "paused"})
    # 未配置分析模型：手动运行时任务暂停并通知（不静默跳过）
    paused = wang.post(f"/api/analysis/tasks/{task['id']}/run", expect=409)
    assert "暂停" in paused["detail"]
    assert next(t for t in wang.get("/api/analysis/tasks") if t["id"] == task["id"])["status"] == "paused"
    note = wang.get("/api/notifications", params={"unread": True})[0]
    assert note["kind"] == "analysis_paused" and "分析模式需要" in note["body"]
    assert note["link"] == "/analysis/tasks"  # 前端已有的任务页
    assert wang.client.post(f"/api/notifications/{note['id']}/read", headers=wang.headers).status_code == 204
    assert not wang.get("/api/notifications", params={"unread": True})
    # 恢复后到期：worker 的定时扫描入队一次分析任务，重复扫描不重复入队
    wang.patch(f"/api/analysis/tasks/{task['id']}", {"status": "active"})
    with session_scope() as session:
        session.get(AnalysisTask, task["id"]).next_run_at = utcnow() - timedelta(minutes=1)
    first, second = analysis_service.schedule_due(), analysis_service.schedule_due()
    assert len(first) == 1 and second == []
    with session_scope() as session:
        job = session.get(Job, first[0])
        assert job.kind == "analysis" and job.payload == {"task_id": task["id"], "trigger": "schedule"}
        assert session.get(AnalysisTask, task["id"]).next_run_at.replace(tzinfo=None) > utcnow()
    # worker 执行这条定时任务：未配置分析模型 → 任务暂停并通知，Job 记为 skipped（不记为成功，不创建运行）
    from avelis import jobs

    jobs.run_job(first[0])
    with session_scope() as session:
        job = session.get(Job, first[0])
        assert job.status == "skipped" and job.result["outcome"] == "paused", (job.status, job.result)
        assert session.get(AnalysisTask, task["id"]).status == "paused"
    assert wang.get("/api/notifications", params={"unread": True})[0]["kind"] == "analysis_paused"


def assert_grounded(run: dict) -> None:
    """真实模型的报告必须全部核验通过：每条事实与计算类结论都引用了数据集、其中每个数字都在数据集中找到，
    标题、摘要与“未解释”中的数字也一样（核验后有一轮修订）。不再放宽为“至多 20% 未核实”。"""
    import demo

    # 完整运行（报告、核验、步骤、数据集）留底：后面的验收模块会重置元数据库，事后只能看这个文件
    out = demo.STATE / "acceptance" / f"analysis-run-{run['id']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(run, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    report, verification = run["report"], run["verification"]
    checks = [c for c in verification["claims"] if c["type"] in ("fact", "calc")]
    assert checks, report
    problems = []
    for c in checks:
        if c["status"] == "verified":
            continue
        claim = report["claims"][c["index"]]
        problems.append(
            f"结论 #{c['index']}（{c['type']}，引用 {claim.get('refs')}）\n  原文：{claim.get('text')}\n"
            f"  片段：{json.dumps(claim.get('parts'), ensure_ascii=False)}\n"
            f"  原因：{'；'.join(c.get('problems') or []) or '未知'}"
        )
    for f in verification.get("fields", []):
        if f["status"] != "verified":
            problems.append(
                f"字段 {f['field']}\n  原文：{report.get(f['field'])}\n  原因：{'；'.join(f.get('problems') or [])}"
            )
    for c in verification.get("causes", []):
        if c["status"] != "verified":
            cause = (report.get("causes") or [])[c["index"]]
            problems.append(
                f"原因 #{c['index']}：{json.dumps(cause.get('entity') or cause.get('raw'), ensure_ascii=False)}\n"
                f"  原因：{'；'.join(c.get('problems') or [])}"
            )
    problems += [f"结论类型：{p}" for p in (verification.get("conclusion") or {}).get("problems", [])]
    full = "\n".join(f"{k}: {report.get(k)}" for k in ("title", "summary", "unexplained", "conclusion"))
    message = f"运行 {run['id']} 未全部核实（完整 JSON：{out}）\n" + "\n".join(problems) + f"\n--- 报告字段 ---\n{full}"
    if not (verification["ok"] and not problems):
        print(message)  # 断言说明可能被 pytest 截断；标准输出在失败时完整显示
    assert verification["ok"] and not problems, message


def real_model_question(api: Api, question_id: str) -> tuple[dict, dict]:
    """用真实模型运行评测集里的一题（与 scripts/eval_analysis.py 同一份题目与判分）；只有传输层错误（连接失败、SSL、
    超时、模型服务返回 5xx）时重跑一次，内容问题（模型写错表名、列名等）不重跑。"""
    from tests.eval.scoring import load_questions, transport_error

    question = {q["id"]: q for q in load_questions()["questions"]}[question_id]

    def ask() -> dict:
        return api.post(
            "/api/analysis/runs?wait=true", {"question": question["question"], "window": question["window"]}, expect=201
        )

    run = ask()
    if transport_error(run):
        run = ask()
    return question, run


def assert_primary_cause(question: dict, run: dict) -> None:
    """运行成功、首要原因命中（causes 第一项的类型、方向、实体都对）、来源未通过数为 0。"""
    from tests.eval.scoring import score

    assert run["status"] == "succeeded", run.get("error")
    assert_grounded(run)  # 来源未通过数为 0；失败时输出完整的未通过项并留存运行 JSON
    result = score(question, run)
    assert result["sources_failed"] == 0 and result["primary_hit"], (
        result,
        (run["report"].get("causes") or [])[:3],
        run["report"].get("conclusion"),
    )


@pytest.mark.llm
def test_07_real_model_finds_planted_cause(stack, admin: Api):
    (
        """真实模型（.env 中的 DeepSeek）：为什么 9 月华南门店成交额比 8 月低？"""
        """预埋原因：深圳福田中心店 9 月 10 日关店（评测题 d01）。"""
    )
    from avelis.bootstrap import model_from_env

    model_from_env()
    question, run = real_model_question(ctx["apis"]["wang"], "d01")
    assert_primary_cause(question, run)
    governed = [d for d in run["datasets"] if d["kind"] == "governed"]
    assert governed and all(d["sql"] for d in governed)
    used = run["budget"]["used"]
    limits = run["budget"]["limits"]  # 修订会追加工具次数：与运行记录的上限比较
    assert used["queries"] <= limits["queries"] and used["tool_calls"] <= limits["tool_calls"]
    # ADR 0012：先是理解阶段的一次模型调用与 scope，随后是系统预检（不经模型）
    assert [s["tool"] for s in run["steps"][:2]] == ["model", "understand"]
    assert ((run["plan"] or {}).get("scope") or {}).get("question_type") == "change"
    ctx["llm_run"] = run["id"]


@pytest.mark.llm
def test_08_real_model_online_orders_cause(admin: Api):
    """华东 9 月线上订单为什么下降？预埋原因：抖音投放 9 月起削减 60%（评测题 d02）。"""
    question, run = real_model_question(ctx["apis"]["wang"], "d02")
    assert_primary_cause(question, run)
    pdf = ctx["apis"]["wang"].client.get(
        f"/api/analysis/runs/{run['id']}/export", params={"format": "pdf"}, headers=ctx["apis"]["wang"].headers
    )
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
