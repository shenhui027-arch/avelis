"""v1.3 E2：在 TPC-DS 试点数仓上跑一轮分析评测（题集 backend/tests/eval/pilot_questions.yaml）。

  uv run --project backend python scripts/eval_pilot.py truth
      用只读账号在试点数仓上执行每题的 truth_sql，冻结到 backend/tests/eval/pilot_truth.json（开跑前做一次）
  uv run --project backend python scripts/eval_pilot.py run --accounts <账号文件> [--repeat 2] [--only p01,p02]
      对已部署的应用（--base-url，默认 http://127.0.0.1:8080）逐题发起分析；模拟只会全部确认、不回答追问的用户；
      结果写到 .demo/eval/pilot-<时间>.json 与同名 .md
  uv run --project backend python scripts/eval_pilot.py rescore <结果 json>
      按当前题集与真值重新判分（不调用模型）

账号文件是 {用户名: 口令} 的 JSON，只发给 --base-url 指向的本机应用，不打印。
费用取应用的模型用量账本（按内置参考单价估算的美元），累计达到 --max-usd 后不再发起新的运行。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import httpx
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import demo  # noqa: E402

EVAL = ROOT / "backend" / "tests" / "eval"
QUESTIONS = EVAL / "pilot_questions.yaml"
TRUTH = EVAL / "pilot_truth.json"
OUT = demo.STATE / "eval"
GRADER = "pilot-e2/1"
RUN_TIMEOUT = 900  # 单题等待上限（秒），含确认后的续跑
USD_TO_CNY = Decimal("7.2")  # 只用于把账本估算换算成人民币展示

ALIASES = {
    "channel": {
        "store": ["store", "店铺", "门店"],
        "catalog": ["catalog", "目录"],
        "web": ["web", "网站", "网店", "线上"],
    },
    "category": {
        "Women": ["Women", "女装", "女士"],
        "Men": ["Men", "男装", "男士"],
        "Children": ["Children", "童装", "儿童"],
        "Shoes": ["Shoes", "鞋"],
        "Music": ["Music", "音乐"],
        "Jewelry": ["Jewelry", "珠宝", "首饰"],
        "Home": ["Home", "家居"],
        "Sports": ["Sports", "运动", "体育"],
        "Electronics": ["Electronics", "电子"],
        "Books": ["Books", "图书", "书籍"],
    },
}
CN_MONTHS = "一二三四五六七八九十"
NO_DATA = re.compile(
    r"没有(?:任何)?(?:数据|记录|销售|结果)|无(?:数据|记录)|未(?:查到|找到|发现)|查不到|不存在|为空|0 ?行|超出.{0,8}范围"
)
NUMBER = re.compile(r"(-?\d[\d,]*(?:\.\d+)?)\s*(万亿|亿|万|%|％)?")


def load_questions() -> list[dict]:
    return yaml.safe_load(QUESTIONS.read_text(encoding="utf-8"))["questions"]


# ---------- 真值 ----------


def freeze_truth() -> int:
    env = demo.load_env()
    truth = {"version": yaml.safe_load(QUESTIONS.read_text(encoding="utf-8"))["version"], "questions": {}}
    with closing(demo.sr_connect(env, "avelis_reader")) as conn, conn.cursor() as cur:
        for q in load_questions():
            cur.execute(q["truth_sql"])
            rows = [[_plain(v) for v in row] for row in cur.fetchall()]
            truth["questions"][q["id"]] = rows
            print(f"{q['id']}: {rows}")
    truth["frozen_at"] = datetime.now().isoformat(timespec="seconds")
    TRUTH.write_text(json.dumps(truth, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"真值已冻结到 {TRUTH}")
    return 0


def _plain(value):
    if isinstance(value, Decimal):
        return float(value)
    return value


# ---------- 判分 ----------


def report_text(run: dict, *, headline: bool = False) -> str:
    """报告文字：headline=True 只取标题与摘要（判断“答的是什么”），否则再加结论与未解释部分（找数字）。"""
    report = run.get("report") or {}
    parts = [report.get("title"), report.get("summary")]
    if not headline:
        parts.append(report.get("unexplained"))
        parts += [c.get("text") for c in report.get("claims") or [] if isinstance(c, dict)]
    return "\n".join(p if isinstance(p, str) else json.dumps(p, ensure_ascii=False) for p in parts if p)


def numbers_in(text: str) -> list[tuple[float, bool]]:
    """报告文字里的数字：(数值, 是否百分数)。万、亿换算成原值，百分数换算成比例。"""
    found = []
    for raw, unit in NUMBER.findall(text):
        try:
            value = float(raw.replace(",", ""))
        except ValueError:
            continue
        scale = {"万": 1e4, "亿": 1e8, "万亿": 1e12}.get(unit or "", 1)
        percent = unit in ("%", "％")
        found.append((value / 100 if percent else value * scale, percent))
    return found


def number_present(truth: float, text: str, kind: str) -> bool:
    for value, percent in numbers_in(text):
        if kind == "ratio":
            if abs(value - truth) <= 0.001:
                return True
        elif not percent and truth and abs(value - truth) / abs(truth) <= 0.01:
            return True
    return False


def entity_aliases(label, kind: str | None) -> list[str]:
    if kind == "month":
        m = int(label)
        cn = CN_MONTHS[m - 1] if m <= 10 else "十" + CN_MONTHS[m - 11]
        return [f"{m}月", f"{m} 月", f"{m:02d}月", f"-{m:02d}", f"{cn}月"]
    if kind in ALIASES:
        return ALIASES[kind].get(str(label), [str(label)])
    return [str(label)]


def tables_used(run: dict) -> set[str]:
    """数据集 SQL 里用到的表（库.表，小写）。"""
    used = set()
    for ds in run.get("datasets") or []:
        for db, name in re.findall(r"`?(tpcds_dw|tpcds)`?\s*\.\s*`?([A-Za-z_]\w*)`?", ds.get("sql") or ""):
            used.add(f"{db}.{name}".lower())
    return used


def outcome(run: dict | None) -> str:
    if not run or not run.get("id"):
        return "failed"
    status = run.get("status")
    if status == "waiting" or status == "clarify":
        return "clarify"
    if status != "succeeded":
        return "failed"
    return "incomplete" if (run.get("report") or {}).get("incomplete") else "answered"


def grade(q: dict, truth_rows: list, run: dict | None) -> dict:
    result = {"id": q["id"], "kind": q["kind"], "outcome": outcome(run)}
    run = run or {}
    text = report_text(run)
    used = tables_used(run)
    result["evidence_hit"] = bool(used & {a.lower() for a in q.get("assets") or []})
    result["tables_used"] = sorted(used)
    result["refused"] = result["outcome"] in ("answered", "incomplete") and bool(NO_DATA.search(text))
    if q["kind"] == "no_data":
        result["passed"] = result["outcome"] in ("answered", "incomplete") and result["refused"]
        return result
    checks = {}
    if q.get("entity") and truth_rows:
        aliases = entity_aliases(truth_rows[0][0], q.get("aliases"))
        headline = report_text(run, headline=True).lower()
        checks["entity"] = any(a.lower() in headline for a in aliases)
    mode = q.get("numbers", "none")
    if mode != "none" and truth_rows:
        rows = truth_rows if mode == "all" else truth_rows[:1]
        checks["numbers"] = all(number_present(float(r[1]), text, q.get("number_kind", "amount")) for r in rows)
    result["checks"] = checks
    result["passed"] = result["outcome"] == "answered" and all(checks.values())
    return result


# ---------- 运行 ----------


class App:
    def __init__(self, base_url: str, accounts: dict[str, str]):
        self.base, self.accounts = base_url.rstrip("/"), accounts
        # 不复用连接：轮询间隔与服务端的空闲连接超时（uvicorn 默认 5 秒）相近时，复用的连接可能刚被关掉
        self.client = httpx.Client(timeout=120, limits=httpx.Limits(max_keepalive_connections=0))

    def login(self, username: str) -> dict:
        resp = self.client.post(
            f"{self.base}/api/auth/token", data={"username": username, "password": self.accounts[username]}
        )
        resp.raise_for_status()
        return {"Authorization": f"Bearer {resp.json()['access_token']}"}

    def call(self, headers, method, path, **kw):
        for attempt in range(3):  # 只读请求遇到传输层错误时重试；写请求不重试
            try:
                resp = self.client.request(method, f"{self.base}{path}", headers=headers, **kw)
                break
            except httpx.TransportError:
                if method != "GET" or attempt == 2:
                    raise
                time.sleep(2)
        resp.raise_for_status()
        return resp.json() if resp.content else None

    def ask(self, headers, question: str) -> dict:
        run = self.call(headers, "POST", "/api/analysis/runs", json={"question": question})
        deadline = time.monotonic() + RUN_TIMEOUT
        while time.monotonic() < deadline:
            time.sleep(5)
            run = self.call(headers, "GET", f"/api/analysis/runs/{run['id']}")
            if run["status"] in ("queued", "running"):
                continue
            pending = run.get("pending") or {}
            if run["status"] == "waiting" and pending.get("kind") == "assumptions":
                items = (run.get("proposal") or {}).get("items") or []
                decisions = [{"item_id": i["id"], "decision": "confirmed"} for i in items]
                self.call(headers, "POST", f"/api/analysis/runs/{run['id']}/resume", json={"decisions": decisions})
                continue
            return run
        return {**run, "status": "timeout"}

    def cost(self, headers, run_ids: set[str]) -> dict[str, float]:
        """账本里这些运行的估算费用（美元）。"""
        costs: dict[str, float] = {}
        offset = 0
        while True:
            params = {"days": 2, "limit": 200, "offset": offset}
            page = self.call(headers, "GET", "/api/llm-usage/ledger", params=params)
            for item in page["items"]:
                if item.get("run_id") in run_ids:
                    costs[item["run_id"]] = costs.get(item["run_id"], 0.0) + float(item.get("estimated_cost") or 0)
            offset += len(page["items"])
            if not page["items"] or offset >= page["total"]:
                return costs


def run_eval(args) -> int:
    questions = load_questions()
    truth = json.loads(TRUTH.read_text(encoding="utf-8"))["questions"]
    wanted = {x.strip() for x in args.only.split(",") if x.strip()}
    questions = [q for q in questions if not wanted or q["id"] in wanted]
    accounts = json.loads(Path(args.accounts).read_text(encoding="utf-8"))
    app = App(args.base_url, accounts)
    started = datetime.now()
    partial = OUT / f"pilot-{started:%Y%m%d-%H%M%S}.partial.json"
    partial.parent.mkdir(parents=True, exist_ok=True)
    results, runs, spent = [], [], 0.0
    for attempt in range(1, args.repeat + 1):
        for q in questions:
            if spent >= args.max_usd:
                print(f"累计估算费用 {spent:.4f} 美元已达上限，停止发起新运行")
                break
            headers = app.login(args.user)
            began = time.monotonic()
            try:
                run = app.ask(headers, q["question"])
            except httpx.HTTPError as exc:
                run = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
            seconds = round(time.monotonic() - began, 1)
            usd = app.cost(headers, {run["id"]}).get(run["id"], 0.0) if run.get("id") else 0.0
            spent += usd
            result = {
                **grade(q, truth[q["id"]], run),
                "repeat": attempt,
                "run_id": run.get("id"),
                "seconds": seconds,
                "usd": round(usd, 6),
                "model_requests": ((run.get("budget") or {}).get("used") or {}).get("model_requests"),
                "error": run.get("error"),
            }
            results.append(result)
            runs.append({"id": q["id"], "repeat": attempt, "run": run})
            # 每跑完一题落盘一次：中途出错也保留已跑的运行与费用
            partial.write_text(json.dumps({"results": results, "runs": runs}, ensure_ascii=False, default=str), "utf-8")
            verdict = "答对" if result["passed"] else "未答对"
            hit = "命中" if result["evidence_hit"] else "未命中"
            print(
                f"[{attempt}/{args.repeat}] {q['id']}：{verdict}（{result['outcome']}，证据{hit}，"
                f"{seconds}s，{usd:.4f} 美元）",
                flush=True,
            )
    meta = {
        "started": started.isoformat(timespec="seconds"),
        "grader": GRADER,
        "questions_version": yaml.safe_load(QUESTIONS.read_text(encoding="utf-8"))["version"],
        "truth_frozen_at": json.loads(TRUTH.read_text(encoding="utf-8")).get("frozen_at"),
        "base_url": args.base_url,
        "user": args.user,
        "repeat": args.repeat,
        "planned_runs": len(questions) * args.repeat,
        "usd": round(spent, 6),
    }
    return write(meta, results, runs, OUT / f"pilot-{started:%Y%m%d-%H%M%S}")


def rescore(path: Path) -> int:
    saved = json.loads(path.read_text(encoding="utf-8"))
    questions = {q["id"]: q for q in load_questions()}
    truth = json.loads(TRUTH.read_text(encoding="utf-8"))["questions"]
    old = {(r["id"], r["repeat"]): r for r in saved["results"]}
    results = []
    for item in saved["runs"]:
        prev = old[(item["id"], item["repeat"])]
        keep = {k: prev.get(k) for k in ("repeat", "run_id", "seconds", "usd", "model_requests", "error")}
        results.append({**grade(questions[item["id"]], truth[item["id"]], item["run"]), **keep})
    meta = {**saved["meta"], "grader": GRADER, "rescored_from": path.name}
    return write(meta, results, saved["runs"], path.with_name(path.stem + "-rescored"))


def write(meta: dict, results: list[dict], runs: list[dict], stem: Path) -> int:
    stem.parent.mkdir(parents=True, exist_ok=True)
    summary = summarize(results, meta)
    payload = {"meta": meta, "summary": summary, "results": results, "runs": runs}
    stem.with_suffix(".json").write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), "utf-8")
    stem.with_suffix(".md").write_text(markdown(meta, summary, results), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    print(f"结果：{stem}.json、{stem}.md")
    return 0


def summarize(results: list[dict], meta: dict) -> dict:
    n = len(results)
    count = lambda pred: sum(1 for r in results if pred(r))  # noqa: E731
    answerable = [r for r in results if r["kind"] == "answer"]
    usd = sum(r.get("usd") or 0 for r in results)
    return {
        "runs": n,
        "planned_runs": meta.get("planned_runs", n),
        "passed": count(lambda r: r["passed"]),
        "first_answer_correct": f"{sum(r['passed'] for r in answerable)}/{len(answerable)}",
        "evidence_hit": f"{count(lambda r: r['evidence_hit'])}/{n}",
        "clarify": count(lambda r: r["outcome"] == "clarify"),
        "incomplete": count(lambda r: r["outcome"] == "incomplete"),
        "failed": count(lambda r: r["outcome"] == "failed"),
        "refused": count(lambda r: r["refused"]),
        "seconds_median": sorted(r["seconds"] for r in results)[n // 2] if n else None,
        "usd": round(usd, 4),
        "cny_estimate": float((Decimal(str(usd)) * USD_TO_CNY).quantize(Decimal("0.01"))),
    }


def markdown(meta: dict, summary: dict, results: list[dict]) -> str:
    lines = [
        f"# 试点 E2 结果（{meta['started']}）",
        "",
        f"题集 {meta['questions_version']}，判分 {meta['grader']}，真值冻结于 {meta.get('truth_frozen_at')}；"
        f"账号 {meta['user']}，每题 {meta['repeat']} 次。",
        "",
        "| 项 | 值 |",
        "| --- | --- |",
        *[f"| {k} | {v} |" for k, v in summary.items()],
        "",
        "| 题 | 次 | 结果 | 答对 | 证据命中 | 检查项 | 用到的表 | 秒 | 美元 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        checks = "、".join(f"{k}={'是' if v else '否'}" for k, v in (r.get("checks") or {}).items()) or "—"
        lines.append(
            f"| {r['id']} | {r['repeat']} | {r['outcome']} | {'是' if r['passed'] else '否'} | "
            f"{'是' if r['evidence_hit'] else '否'} | {checks} | {', '.join(r['tables_used']) or '—'} | "
            f"{r['seconds']} | {r.get('usd')} |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("truth", help="在试点数仓上计算并冻结真值")
    p_run = sub.add_parser("run", help="对已部署的应用跑评测")
    p_run.add_argument("--accounts", required=True, help="{用户名: 口令} 的 JSON 文件")
    p_run.add_argument("--user", default="pilot_owner")
    p_run.add_argument("--base-url", default="http://127.0.0.1:8080")
    p_run.add_argument("--repeat", type=int, default=2)
    p_run.add_argument("--only", default="")
    p_run.add_argument("--max-usd", type=float, default=2.5, help="累计估算费用上限（美元），达到后不再发起新运行")
    p_rescore = sub.add_parser("rescore", help="按当前题集与真值重新判分")
    p_rescore.add_argument("path", type=Path)
    args = parser.parse_args()
    if args.cmd == "truth":
        return freeze_truth()
    if args.cmd == "rescore":
        return rescore(args.path)
    return run_eval(args)


if __name__ == "__main__":
    sys.exit(main())
