"""试点评测的运行记录。仅从已有的运行详情和用量账本提取字段，不调用模型。"""

from __future__ import annotations

import math
import re


def run_plan(args, questions: list[dict]) -> tuple[list[dict], dict]:
    """开跑前冻结题号与运行参数。提示和部署来自操作人确认，不把本地脚本当成远端服务。"""
    if not math.isfinite(args.max_usd) or args.max_usd < 0 or args.repeat < 1:
        raise ValueError("费用上限必须是有限非负数，每题至少运行一次")
    if bool(args.provider_id) != bool(args.model_id):
        raise ValueError("--provider-id 和 --model-id 必须同时指定")
    wanted = {x.strip() for x in args.only.split(",") if x.strip()}
    holdout = {x.strip() for x in args.holdout_ids.split(",") if x.strip()}
    selected = [q for q in questions if not wanted or q["id"] in wanted]
    ids = [q["id"] for q in selected]
    if not ids or (wanted | holdout) - set(ids):
        raise ValueError("--only 必须是有效题号，--holdout-ids 必须属于本次选题")
    return selected, {
        "question_ids": ids,
        "holdout_ids": sorted(holdout),
        "repeat": args.repeat,
        "planned_runs": len(ids) * args.repeat,
        "max_usd": args.max_usd,
        "revision": args.revision,
        "prompt_version": args.prompt_version,
        "scope": args.scope,
        "requested_model": args.model_id,
        "requested_provider": args.provider_id,
        "requested_effort": args.reasoning_effort,
    }


def _objects(items) -> list[dict]:
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _label(value) -> str | None:
    return value if isinstance(value, str) and re.fullmatch(r"\w+(?:[./:@,+-]\w+)*", value) else None


def model_meta(results: list[dict]) -> dict:
    """优先汇总实际运行记录，避免故障切换或服务默认值变化被隐藏。"""
    efforts = {r["reasoning_effort"] for r in results if r.get("reasoning_effort")}
    return {
        "model": sorted({m for row in results for m in row["models"]}),
        "reasoning_effort": ",".join(sorted(efforts)) or None,
    }


def ledger_usage(entries: list[dict]) -> tuple[float | None, list[str]]:
    """仅合计美元。账本未配置单价时也会返回 0，消耗了 token 的零价记录不能用来控制预算。"""
    models = sorted({model for item in entries if (model := _label(item.get("model_id")))})
    total = 0.0
    for item in entries:
        cost = item.get("estimated_cost")
        if (
            item.get("currency") != "USD"
            or type(cost) not in (int, float)
            or not math.isfinite(cost)
            or cost < 0
            or (cost == 0 and item.get("total_tokens"))
        ):
            return None, models
        total += cost
    return (round(total, 6) if entries else None), models


def run_fields(run, models: list[str] | None = None) -> dict:
    """账本优先，旧档可回退到运行配置。图表只统计实际工具调用是否被接受，不推断图意正确。"""
    run = run if isinstance(run, dict) else {}
    choice = run.get("model_choice")
    choice = choice if isinstance(choice, dict) else {}
    configured = _label(choice.get("model_id")) or _label(run.get("model_adapter"))
    observed = [m for m in models if _label(m)] if isinstance(models, list) else []
    tools = []
    charts = []
    for step in _objects(run.get("steps")):
        tool = _label(step.get("tool"))
        if not tool or step.get("kind") != "tool":
            continue
        tools.append(tool)
        args = step.get("args")
        args = args if isinstance(args, dict) else {}
        components = args.get("components")
        has_chart = args.get("chart_kind") or (isinstance(components, list) and "chart" in components)
        if tool == "chart" or (tool == "show_ui" and has_chart):
            charts.append(step.get("status"))
    chart_status = "unknown"
    if any(status in ("error", "denied", "failed") for status in charts):
        chart_status = "failed"
    elif charts and all(status == "ok" for status in charts):
        chart_status = "passed"
    refs = [ref for ds in _objects(run.get("datasets")) if not ds.get("restricted") and (ref := _label(ds.get("ref")))]
    return {
        "models": observed or ([configured] if configured else []),
        "reasoning_effort": _label(run.get("reasoning_effort")) or _label(choice.get("reasoning_effort")),
        "tools": tools,
        "dataset_refs": refs,
        "chart_status": chart_status,
    }
