"""离线比较同一冻结题集的两份试点评测，生成 JSON 和 Markdown。"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from decimal import Decimal
from pathlib import Path

GRADER = "pilot-e2/2"
QUESTIONS_VERSION = "pilot-e2/1"
SIDES = ("baseline", "candidate")
VERDICTS = {"passed": "通过", "failed": "失败", "unverified": "未核验", "missing": "缺行"}
OUTCOMES = {"answered": "已回答", "incomplete": "未完成", "clarify": "追问", "failed": "执行失败"}
STAGES = {"execution": "执行", "report": "报告", "evidence": "证据", "answer": "结论"}
CHANGES = {
    "regression": "回归",
    "improvement": "改善",
    "unchanged": "无变化",
    "unverified": "未核验",
    "missing": "缺行",
}
CONDITIONS = {
    "model": "模型",
    "reasoning_effort": "思考强度",
    "prompt_version": "提示词版本",
    "scope": "范围",
    "max_usd": "费用上限（美元）",
    "revision": "应用版本",
    "holdout_ids": "留出题号",
}
IDENTIFIER = re.compile(r"[\w]+(?:[./:@,+-][\w]+)*")
DATA_CHECKS = {"source", "year", "group", "rows", "store", "three_channels", "coverage", "values"}
ANSWER_CHECKS = {"winner", "pairs", "number", "no_data", "entity", "numbers"}


def _identifier(value):
    return value if isinstance(value, str) and IDENTIFIER.fullmatch(value) else None


def _identifiers(value):
    if not isinstance(value, list):
        return None
    return [item for item in value if _identifier(item) is not None]


def _number(value):
    if type(value) in (int, float) and 0 <= value <= sys.float_info.max and math.isfinite(value):
        return value
    return None


def _integer(value, minimum):
    return value if type(value) is int and value >= minimum else None


def _enum(value, allowed, default=None):
    return value if isinstance(value, str) and value in allowed else default


def _bool(value):
    return value if type(value) is bool else None


def _read(artifact, label):
    if not isinstance(artifact, dict) or not isinstance(artifact.get("meta"), dict):
        raise ValueError(f"{label}缺少有效的 meta")
    meta = artifact["meta"]
    if meta.get("grader") != GRADER:
        raise ValueError(f"{label}评分器须为 {GRADER}，请先使用当前评分器重评分（rescore）")
    if meta.get("questions_version") != QUESTIONS_VERSION:
        raise ValueError(f"{label}题集版本须为 {QUESTIONS_VERSION}（questions_version）")
    if _identifier(meta.get("truth_frozen_at")) is None:
        raise ValueError(f"{label}缺少有效的真值冻结时间（truth_frozen_at）")
    if not isinstance(artifact.get("results"), list):
        raise ValueError(f"{label}缺少有效的 results")
    return meta, artifact["results"]


def _question_ids(meta, name, label):
    value = meta.get(name)
    if value is None:
        return None
    ids = _identifiers(value)
    if ids is None or len(ids) != len(value) or len(ids) != len(set(ids)):
        raise ValueError(f"{label}的 {name} 须为无重复的题号列表")
    return sorted(ids)


def _plan(meta, label):
    plan = {"question_ids": _question_ids(meta, "question_ids", label)}
    for key, minimum in (("repeat", 1), ("planned_runs", 0)):
        plan[key] = _integer(meta.get(key), minimum)
        if meta.get(key) is not None and plan[key] is None:
            raise ValueError(f"{label}的 {key} 无效")
    if plan["question_ids"] is not None and plan["repeat"] is not None:
        count = len(plan["question_ids"]) * plan["repeat"]
        if plan["planned_runs"] is not None and plan["planned_runs"] != count:
            raise ValueError(f"{label}的 planned_runs 与选题及次数不一致")
        plan["planned_runs"] = count
    return plan


def _project(result):
    checks = result.get("checks")
    verdict = _enum(result.get("verdict"), ("passed", "failed", "unverified"), "unverified")
    failure_stage = _enum(result.get("failure_stage"), STAGES)
    evidence_ref = _identifier(result.get("evidence_ref"))
    if verdict == "passed" and (
        evidence_ref is None
        or result.get("evidence_hit") is not True
        or result.get("passed") is not True
        or result.get("outcome") != "answered"
        or failure_stage is not None
    ):
        verdict, failure_stage = "unverified", "evidence"
    return {
        "kind": _enum(result.get("kind"), ("answer", "no_data")),
        "outcome": _enum(result.get("outcome"), OUTCOMES),
        "passed": verdict == "passed",
        "verdict": verdict,
        "failure_stage": failure_stage,
        "evidence_hit": _bool(result.get("evidence_hit")),
        "evidence_ref": evidence_ref,
        "refused": _bool(result.get("refused")),
        "tables_used": _identifiers(result.get("tables_used")) or [],
        "checks": {
            key: value for key, value in checks.items() if key in DATA_CHECKS | ANSWER_CHECKS and type(value) is bool
        }
        if isinstance(checks, dict)
        else {},
        "seconds": _number(result.get("seconds")),
        "usd": _number(result.get("usd")),
        "model_requests": _integer(result.get("model_requests"), 0),
        "tools": _identifiers(result.get("tools")) or [],
        "dataset_refs": _identifiers(result.get("dataset_refs")) or [],
        "models": _identifiers(result.get("models")) or [],
        "reasoning_effort": _identifier(result.get("reasoning_effort")),
        "chart_status": _enum(result.get("chart_status"), ("unknown", "passed", "failed"), "unknown"),
    }


def _index(results, plan, label):
    indexed = {}
    ids = plan["question_ids"]
    repetitions = plan["repeat"]
    for result in results:
        if not isinstance(result, dict):
            raise ValueError(f"{label}有无效的结果行")
        question_id = _identifier(result.get("id"))
        repeat = _integer(result.get("repeat"), 1)
        if question_id is None or repeat is None:
            raise ValueError(f"{label}有无效的 id 或 repeat")
        key = (question_id, repeat)
        if key in indexed:
            raise ValueError(f"{label}有重复的 id/repeat")
        if (ids is not None and question_id not in ids) or (repetitions is not None and repeat > repetitions):
            raise ValueError(f"{label}有超出计划的 id/repeat")
        indexed[key] = _project(result)
    return indexed


def _conditions(meta, label):
    fields = {
        key: _identifier(meta.get(key)) for key in ("model", "reasoning_effort", "prompt_version", "scope", "revision")
    }
    for key in ("model", "scope"):
        values = _identifiers(meta.get(key))
        if values is not None:
            fields[key] = sorted(set(values)) or None
    fields["max_usd"] = _number(meta.get("max_usd"))
    fields["holdout_ids"] = _question_ids(meta, "holdout_ids", label)
    return fields


def _change(baseline, candidate):
    if baseline is None or candidate is None:
        return "missing"
    before, after = baseline["verdict"], candidate["verdict"]
    if "unverified" in (before, after):
        return "unverified"
    if before == after:
        return "unchanged"
    return "improvement" if after == "passed" else "regression"


def _delta(baseline, candidate, key):
    if baseline is None or candidate is None or baseline[key] is None or candidate[key] is None:
        return None
    return float(Decimal(str(candidate[key])) - Decimal(str(baseline[key])))


def _summary(rows, planned_runs=None):
    summary = {
        name: sum(row["change"] == change for row in rows)
        for name, change in (
            ("regressions", "regression"),
            ("improvements", "improvement"),
            ("unverified", "unverified"),
            ("missing", "missing"),
        )
    }
    for side in SIDES:
        counts = dict.fromkeys((*VERDICTS, "incomplete", "clarify"), 0)
        costs = []
        for row in rows:
            result = row[side]
            counts["missing" if result is None else result["verdict"]] += 1
            if result is not None:
                if result["outcome"] in ("incomplete", "clarify"):
                    counts[result["outcome"]] += 1
                if result["usd"] is not None:
                    costs.append(Decimal(str(result["usd"])))
        complete = len(costs) == len(rows) and (planned_runs is None or len(costs) >= planned_runs)
        total = float(sum(costs)) if complete else None
        summary[side] = {**counts, "usd": _number(total)}
    return summary


def compare(baseline: dict, candidate: dict) -> dict:
    """按题号和运行次数配对，只返回可公开的评分及运行指标。"""
    base_meta, base_results = _read(baseline, "基线")
    cand_meta, cand_results = _read(candidate, "候选")
    if base_meta["truth_frozen_at"] != cand_meta["truth_frozen_at"]:
        raise ValueError("基线与候选的真值冻结时间不同（truth_frozen_at）")
    base_plan, cand_plan = _plan(base_meta, "基线"), _plan(cand_meta, "候选")
    plan = {}
    for key, before in base_plan.items():
        after = cand_plan[key]
        if before is not None and after is not None and before != after:
            raise ValueError(f"基线与候选的运行计划不同（{key}）")
        plan[key] = before if before is not None else after
    plan = _plan(plan, "对照")

    base_rows = _index(base_results, plan, "基线")
    cand_rows = _index(cand_results, plan, "候选")
    keys = base_rows.keys() | cand_rows.keys()
    ids, repetitions = plan["question_ids"], plan["repeat"]
    if ids is not None and repetitions is not None:
        keys.update((qid, repeat) for qid in ids for repeat in range(1, repetitions + 1))

    rows = []
    for question_id, repeat in sorted(keys):
        before, after = base_rows.get((question_id, repeat)), cand_rows.get((question_id, repeat))
        rows.append(
            {
                "id": question_id,
                "repeat": repeat,
                "baseline": before,
                "candidate": after,
                "change": _change(before, after),
                "seconds_delta": _delta(before, after, "seconds"),
                "usd_delta": _delta(before, after, "usd"),
            }
        )

    before, after = _conditions(base_meta, "基线"), _conditions(cand_meta, "候选")
    unknown = [key for key in CONDITIONS if before[key] is None or after[key] is None]
    differences = [key for key in CONDITIONS if key not in unknown and before[key] != after[key]]
    holdout_ids = None
    summary = _summary(rows, plan["planned_runs"])
    if "holdout_ids" not in unknown:
        holdout_ids = sorted(set(before["holdout_ids"]) & set(after["holdout_ids"]))
    if holdout_ids:
        summary["holdout"] = _summary([row for row in rows if row["id"] in holdout_ids])
    meta = {
        "grader": GRADER,
        "questions_version": QUESTIONS_VERSION,
        "truth_frozen_at": base_meta["truth_frozen_at"],
        **plan,
        "holdout_ids": holdout_ids,
        "baseline": before,
        "candidate": after,
        "unknown": unknown,
        "differences": differences,
    }
    return {"meta": meta, "summary": summary, "rows": rows}


def _display(value):
    if isinstance(value, list):
        return "、".join(value) or "—"
    return "未知" if value is None else str(value)


def _summary_lines(summary):
    metrics = (*VERDICTS.items(), ("incomplete", "未完成"), ("clarify", "追问"), ("usd", "合计费用（美元）"))
    return [
        f"回归 {summary['regressions']}，改善 {summary['improvements']}，"
        f"未核验配对 {summary['unverified']}，缺行配对 {summary['missing']}。",
        "",
        "| 指标 | 基线 | 候选 |",
        "| --- | --- | --- |",
        *(
            f"| {label} | {_display(summary['baseline'][key])} | {_display(summary['candidate'][key])} |"
            for key, label in metrics
        ),
        "",
    ]


def _check_label(values):
    return "未知" if not values else ("通过" if all(values) else "失败")


def _detail(result):
    if result is None:
        return ("—", "缺行") + ("—",) * 7
    checks = result["checks"]
    data = [value for key, value in checks.items() if key in DATA_CHECKS]
    answer = [value for key, value in checks.items() if key in ANSWER_CHECKS]
    evidence = {True: "命中", False: "未命中", None: "未知"}[result["evidence_hit"]]
    if result["evidence_ref"] is not None:
        evidence += f"（{result['evidence_ref']}）"
    return (
        OUTCOMES.get(result["outcome"], "未知"),
        VERDICTS[result["verdict"]],
        STAGES.get(result["failure_stage"], "—"),
        "未核验" if result["verdict"] == "unverified" else _check_label(data),
        _check_label(answer),
        evidence,
        VERDICTS.get(result["chart_status"], "未知"),
        _display(result["seconds"]),
        _display(result["usd"]),
    )


def markdown(diff: dict) -> str:
    """将 compare 的白名单结果渲染为中文报告。"""
    meta, summary = diff["meta"], diff["summary"]
    lines = [
        "# 试点评测差异",
        "",
        f"题集 {meta['questions_version']}，评分器 {meta['grader']}，真值冻结于 {meta['truth_frozen_at']}。",
        "",
        "| 运行条件 | 基线 | 候选 | 对照 |",
        "| --- | --- | --- | --- |",
    ]
    for key, label in CONDITIONS.items():
        status = "未知" if key in meta["unknown"] else ("不同" if key in meta["differences"] else "相同")
        lines.append(f"| {label} | {_display(meta['baseline'][key])} | {_display(meta['candidate'][key])} | {status} |")
    lines.extend(["", "## 全部配对", "", *_summary_lines(summary)])
    if meta["planned_runs"] is not None and meta["planned_runs"] > len(diff["rows"]):
        lines.extend([f"计划 {meta['planned_runs']} 次，现有题号和次数可配对 {len(diff['rows'])} 次。", ""])
    if "holdout" in summary:
        lines.extend(
            [
                "## 双方共同留出题",
                "",
                f"题号 {_display(meta['holdout_ids'])}。",
                "",
                *_summary_lines(summary["holdout"]),
            ]
        )
    lines.extend(
        [
            "## 逐题配对",
            "",
            "按题号和次数配对。耗时和费用差值均为候选减基线。",
            "",
            "| 题号 | 次数 | 配对变化 | 耗时差（秒） | 费用差（美元） |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for row in diff["rows"]:
        lines.append(
            f"| {row['id']} | {row['repeat']} | {CHANGES[row['change']]} | "
            f"{_display(row['seconds_delta'])} | {_display(row['usd_delta'])} |"
        )
    lines.extend(
        [
            "",
            "## 逐次评分",
            "",
            "证据列只表示用表命中和数据集引用。图表列仅记录工具执行结果，图意和画面仍需复核。",
            "",
            "| 题号 | 次数 | 运行 | 结果 | 判定 | 失败阶段 | 取数 | 结论 | 证据 | 图表 | 耗时（秒） | 费用（美元） |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    traces = []
    for row in diff["rows"]:
        for side, label in zip(SIDES, ("基线", "候选"), strict=True):
            result = row[side]
            prefix = f"| {row['id']} | {row['repeat']} | {label} |"
            lines.append(f"{prefix} {' | '.join(_detail(result))} |")
            if result:
                tools = list(dict.fromkeys(result["tools"]))
                traces.append(
                    f"{prefix} {_display(result['models'])} | {_display(result['model_requests'])} | "
                    f"{_display(result['dataset_refs'])} | {_display(tools)} |"
                )
    if traces:
        lines.extend(
            [
                "",
                "## 运行记录",
                "",
                "| 题号 | 次数 | 运行 | 模型 | 请求次数 | 数据集 | 工具（去重） |",
                "| --- | --- | --- | --- | --- | --- | --- |",
                *traces,
            ]
        )
    return "\n".join(lines) + "\n"


def _same_file(first: Path, second: Path) -> bool:
    if first.resolve() == second.resolve():
        return True
    try:
        return first.samefile(second)
    except FileNotFoundError:
        return False


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path, metavar="BASE.json")
    parser.add_argument("candidate", type=Path, metavar="CANDIDATE.json")
    parser.add_argument("--out", type=Path, metavar="STEM")
    args = parser.parse_args()
    stem = args.out or args.candidate.with_name(f"{args.candidate.stem}-diff")
    json_path, md_path = Path(f"{stem}.json"), Path(f"{stem}.md")
    sources = (args.baseline, args.candidate)
    try:
        if any(_same_file(output, source) for output in (json_path, md_path) for source in sources):
            parser.error("输出路径与输入文件重合")
        if _same_file(json_path, md_path):
            parser.error("两份报告的输出路径重合")
        baseline, candidate = (json.loads(path.read_text(encoding="utf-8-sig")) for path in sources)
    except (OSError, RuntimeError):
        parser.error("无法读取输入文件或解析输出路径")
    except (json.JSONDecodeError, UnicodeError):
        parser.error("输入文件须为 UTF-8 JSON")
    try:
        diff = compare(baseline, candidate)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        stem.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(diff, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        md_path.write_text(markdown(diff), encoding="utf-8")
    except OSError:
        parser.error("无法写入差异报告")
    return 0


if __name__ == "__main__":
    sys.exit(main())
