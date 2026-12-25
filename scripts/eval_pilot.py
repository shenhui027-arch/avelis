"""v1.3 E2：在 TPC-DS 试点数仓上跑一轮分析评测（题集 backend/tests/eval/pilot_questions.yaml）。

  uv run --project backend python scripts/eval_pilot.py truth
      用只读账号在试点数仓上执行每题的 truth_sql，冻结到 backend/tests/eval/pilot_truth.json（开跑前做一次）
  uv run --project backend python scripts/eval_pilot.py run --accounts <账号文件> [--repeat 2] [--only p01,p02]
      对已部署的应用（--base-url，默认 http://127.0.0.1:8080）逐题发起分析；模拟只会全部确认、不回答追问的用户；
      结果写到 .demo/eval/pilot-<时间>.json 与同名 .md
  uv run --project backend python scripts/eval_pilot.py rescore <结果 json> --grader pilot-e2/2
      按当前题集与真值离线复评，另存为 *-rescored-v2.json 和 .md
  python scripts/pilot_diff.py <基线 json> <候选 json>
      离线比较两份新版评分档案，见 backend/tests/eval/pilot_comparison.md

run 和 rescore 默认沿用 pilot-e2/1。选择 pilot-e2/2 时核对报告与同一数据集的范围、粒度和结果行。
缺少必要证据时记为未核验，不计入答对。只读取 API 已返回的数据，不向数仓补查。

账号文件是 {用户名: 口令} 的 JSON，只发给 --base-url 指向的本机应用，不打印。
费用取应用的模型用量账本，累计达到 --max-usd 或无法确认美元估算时不再发起新的运行。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from contextlib import closing
from datetime import datetime
from decimal import Decimal, InvalidOperation
from functools import cache
from pathlib import Path

import httpx
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import demo  # noqa: E402
from pilot_evidence import dataset_evidence, parse_query, query_tables  # noqa: E402
from pilot_records import ledger_usage, model_meta, run_fields, run_plan  # noqa: E402

EVAL = ROOT / "backend" / "tests" / "eval"
QUESTIONS = EVAL / "pilot_questions.yaml"
TRUTH = EVAL / "pilot_truth.json"
OUT = demo.STATE / "eval"
GRADER = "pilot-e2/1"
GRADER_V2 = "pilot-e2/2"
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


def grade(q: dict, truth_rows: list, run: dict | None, *, grader: str = GRADER) -> dict:
    if grader == GRADER_V2:
        return grade_v2(q, truth_rows, run)
    if grader != GRADER:
        raise ValueError(f"未知判分版本 {grader}")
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


# ---------- pilot-e2/2：答案与证据分别核对 ----------


@cache
def checks_v2() -> dict:
    config = yaml.safe_load((EVAL / "pilot_checks_v2.yaml").read_text(encoding="utf-8"))
    if config["version"] != GRADER_V2:
        raise ValueError("试点评分规则版本不符")
    return config["questions"]


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _report_records(report: dict):
    fields = report.get("fields")
    fields = fields if isinstance(fields, dict) else {}
    for name in ("title", "summary"):
        field = fields.get(name)
        yield report.get(name), field if isinstance(field, dict) else {}
    for claim in _list(report.get("claims")):
        if isinstance(claim, dict) and not claim.get("restricted"):
            yield claim.get("text"), claim


def _report_contents(report: dict, *, include_claims: bool = False) -> tuple[str, set[str]]:
    """只看交付给读者的正文。引用优先取标题/摘要，其次取结论，不从 SQL、方法或问题中凑数。"""
    parts, records = zip(*_report_records(report))

    def refs(records):
        found = set()
        for record in records:
            if not isinstance(record, dict):
                continue
            found.update(r for r in _list(record.get("refs")) if isinstance(r, str))
            for part in _list(record.get("segments")) + _list(record.get("parts")):
                if isinstance(part, dict):
                    ref = part.get("ref") or part.get("dataset")
                    if isinstance(ref, str) and ref != "window":
                        found.add(ref)
        return found

    cited = refs(records) if include_claims else refs(records[:2]) or refs(records[2:])
    return "\n".join(p for p in parts if isinstance(p, str)), cited


def _same_amount(segment: dict, part: dict, ds: dict, column: str) -> bool:
    """依据 API 的 part.match 或 part.row（从 1 开始）重新定位单元格，再验原值和读者看到的金额。"""
    columns = ds["columns"]
    if column not in columns or part.get("dataset") != ds["ref"] or part.get("column") != column:
        return False
    match, index = part.get("match"), part.get("row")
    if isinstance(match, dict) and match and all(k in columns for k in match):
        rows = [row for row in ds["rows"] if all(str(row[columns.index(k)]) == str(v) for k, v in match.items())]
        key = ",".join(f"{k}={v}" for k, v in match.items())
    elif type(index) is int and 1 <= index <= len(ds["rows"]):
        rows, key = [ds["rows"][index - 1]], f"#{index}"
    else:
        return False
    path = f"{ds['ref']}.{column}[{key}]"
    if len(rows) != 1 or segment.get("path", path) != path:
        return False
    try:
        raw = Decimal(str(segment.get("raw")))
        return (
            raw.is_finite()
            and raw == Decimal(str(rows[0][columns.index(column)]))
            and number_present(float(raw), segment["text"], "amount")
        )
    except InvalidOperation:
        return False


def _amount_report(report: dict, evidence: dict, spec: dict) -> tuple[str, bool | None]:
    """结构化报告排除天数、日均额、差额等其他指标。仍核对明文，不能用正确的底表掩盖报告中的错配。"""
    lines = []
    valid = None
    for text, record in _report_records(report):
        if not isinstance(text, str):
            continue
        segments, parts = _list(record.get("segments")), _list(record.get("parts"))
        if not segments or not all(isinstance(s, dict) and isinstance(s.get("text"), str) for s in segments):
            lines.append(text)
            continue
        if "".join(s["text"] for s in segments) != text:
            return text, False
        line = []
        for segment in segments:
            if segment.get("kind") not in ("count", "value"):
                line.append(segment["text"])
                continue
            i = segment.get("part")
            part = parts[i - 1] if type(i) is int and 1 <= i <= len(parts) else None
            if not isinstance(part, dict):
                line.append(segment["text"])  # 旧档没有 parts，不能据此排除任何数字。
                continue
            column = part.get("column")
            if isinstance(column, str) and column.lower() in spec["value"]:
                ref = segment.get("ref")
                ds = evidence.get(ref) if isinstance(ref, str) else None
                valid = valid is not False and ds is not None and _same_amount(segment, part, ds, column)
                line.append(segment["text"])
            elif re.search(r"(?:全年|年度).{0,6}(?:销售额|金额)(?:为|是|约|达|[:：])?\s*$", "".join(line)):
                # 错把其他字段标作年度销售额也属于答案冲突。
                valid = False
                line.append(segment["text"])
            else:
                line.append(" ")
        lines.append("".join(line))
    return "\n".join(lines), valid


def _labels(q: dict, truth: list) -> dict[str, str]:
    kind = q.get("aliases")
    labels = {row[0] for row in truth}
    labels.update(ALIASES.get(kind, {}))
    if kind == "month":
        labels.update(range(1, 13))
    return {name.casefold(): str(key) for key in labels for name in entity_aliases(key, kind)}


_TOP = re.compile(r"最高|最多|最大|第一(?:名|位)?|冠军|居首|领先|居首位|拔得头筹|夺冠|highest|top\s*1\b", re.I)
_TOP_NEG_PREFIX = re.compile(
    r"(?:并不是|并不|并非是|并非|绝不是|绝非|远非|并没有|不是|不再是|算不上|称不上|不算|未必是|未必|未能|未达|不居|从不|从未|不曾)"
    r"[^，,、。；;！!？?\n]{0,4}$"
    r"|(?:非|不|没)$"
    r"|\b(?:not|never|isn['’]t|wasn['’]t|no\s+longer)(?:\s+(?:the|a|actually|really))?\s*$",
    re.I,
)
_TOP_NEG_SUFFIX = re.compile(
    r"并不是|并不|并非是|并非|绝不是|绝非|远非|并没有|不是|不再是|算不上|称不上|不算|未必是|未必|没有|未曾"
)
_NO_RESULT = re.compile(
    r"(?:没有(?:任何)?|暂无|无|未查到|未找到|未发现|不存在)(?:相关|对应|任何|可用|销售|交易|渠道|的)*"
    r"(?:数据|记录|结果|销售额)|(?:查询结果|结果集|数据集)为空|(?:未|没有)覆盖|超出.{0,8}范围|(?<!\d)0\s*行"
)
_QUERY_FAILURE = re.compile(
    r"(?:查询|取数|执行|请求|访问|获取).{0,6}(?:失败|超时|异常|不可用|报错|被拒)"
    r"|未(?:能)?取到|无法(?:查询|获取|取数|访问)|权限不足"
)


def _answer_checks(q: dict, truth: list, mode: str, text: str) -> dict:
    if mode == "scalar":
        return {"number": number_present(float(truth[0][1]), text, q["number_kind"])}

    labels = _labels(q, truth)
    alternatives = []
    for alias in sorted(labels, key=len, reverse=True):
        token = re.escape(alias)
        if alias.isascii() and alias[0].isalpha():
            token = rf"(?<![a-z]){token}(?![a-z])"
        elif alias[0].isdigit():
            token = rf"(?<!\d){token}"
        alternatives.append(token)
    pattern = re.compile("|".join(alternatives), re.I)
    winners, amounts = set(), {}
    for sentence in re.split(r"[。；;！!？?\n]", text):
        mentions = list(pattern.finditer(sentence))
        for top in _TOP.finditer(sentence):
            before = [m for m in mentions if m.end() <= top.start()]
            after = [m for m in mentions if m.start() >= top.end()]
            # “最高的是目录”和“目录最高，超过门店”分别取断言右边和左边的主体。
            prefix = re.split(r"[，,、]", sentence[: top.start()])[-1]
            suffix = sentence[top.end() : after[0].start()].strip() if after else ""
            if _TOP_NEG_PREFIX.search(prefix) or _TOP_NEG_SUFFIX.search(suffix):
                winners.add(None)
            elif after and re.fullmatch(r"(?:的[^，,、\d]{0,8})?(?:为|是|[:：])?[\s“「]*", suffix):
                winners.add(labels[after[0].group().casefold()])
            elif before and (
                pattern.search(prefix)
                or (
                    len(re.findall(r"[，,、]", sentence[before[-1].end() : top.start()])) == 1
                    and re.fullmatch(r"(?:在)?(?:各|全)?(?:渠道|品类|月份)?中?", prefix)
                )
            ):
                winners.add(labels[before[-1].group().casefold()])
        for i, mention in enumerate(mentions):
            end = mentions[i + 1].start() if i + 1 < len(mentions) else len(sentence)
            fragment = sentence[mention.end() : end]
            fragment = re.sub(r"\bD\d+\b|\d{4}\s*年|第\s*\d+\s*名", "", fragment)
            values = [v for v, percent in numbers_in(fragment) if not percent]
            if values:
                amounts.setdefault(labels[mention.group().casefold()], []).extend(values)

    checks = {"winner": winners == {str(truth[0][0])}}
    if mode in ("pairs", "winner_amount"):
        required = truth if mode == "pairs" else truth[:1]
        checks["pairs"] = all(
            amounts.get(str(label)) and all(abs(n / expected - 1) <= 0.01 for n in amounts[str(label)])
            for label, expected in required
        )
    return checks


def _rows_match(q: dict, truth: list, mode: str, rows: list) -> bool:
    if mode == "empty":
        return truth[0][1] == 0 and (not rows or rows == [(None, 0)])
    if not rows:
        return False
    if mode == "scalar":
        value, expected = rows[0][1], truth[0][1]
        if q["number_kind"] == "ratio":
            return abs(value - expected) <= 0.001
        return value.is_integer() and abs(value / expected - 1) <= 0.01
    labels = _labels(q, truth)
    actual = {labels.get(str(key).strip().casefold(), str(key).strip()): n for key, n in rows}
    if len(actual) != len(rows):
        return False
    top = str(truth[0][0])
    highest = max(actual.values())
    if [key for key, value in actual.items() if value == highest] != [top]:
        return False
    required = truth if mode == "pairs" else truth[:1]
    return (mode != "pairs" or len(rows) == len(required)) and all(
        str(key) in actual and abs(actual[str(key)] / expected - 1) <= 0.01 for key, expected in required
    )


def grade_v2(q: dict, truth: list, run: dict | None) -> dict:
    spec = checks_v2()[q["id"]]
    mode = spec["mode"]
    run = run if isinstance(run, dict) else {}
    report = run.get("report")
    report = report if isinstance(report, dict) else {}
    state = outcome({**run, "report": report})
    # 空集和占比的原始分子分母可能只在结论中引用，摘要仅引用邻近年份或计算结果。
    text, cited = _report_contents(report, include_claims=mode == "empty" or spec.get("promo_share", False))
    datasets = [(ds, parse_query(ds.get("sql"))) for ds in _list(run.get("datasets")) if isinstance(ds, dict)]
    used = set().union(*(query_tables(query) for _, query in datasets))
    assets = {a.lower() for a in q["assets"]}
    queries = [s for s in _list(run.get("steps")) if isinstance(s, dict) and s.get("tool") == "query_sql"]
    failed = bool(run.get("error") or _QUERY_FAILURE.search(text)) or (
        bool(queries) and all(s.get("status") in ("failed", "error", "timeout", "rejected") for s in queries)
    )
    refused = state == "answered" and not failed and bool(_NO_RESULT.search(text))
    checks = {}
    result = {
        "id": q["id"],
        "kind": q["kind"],
        "outcome": state,
        "checks": checks,
        "tables_used": sorted(used),
        "evidence_hit": bool(used & assets),
        "refused": refused,
        "evidence_ref": None,
    }

    def finish(verdict, stage=None):
        return {**result, "passed": verdict == "passed", "verdict": verdict, "failure_stage": stage}

    if state == "failed" or failed:
        return finish("failed", "execution")
    if state != "answered" or not text.strip():
        return finish("failed", "report")

    best = {"source": False, "year": False, "group": False, "rows": False}
    confirmed = []
    evidence_by_ref = {}
    for ds, query in datasets:
        ref = ds.get("ref")
        if not isinstance(ref, str) or not ref or (cited and ref not in cited):
            continue
        evidence, rows = dataset_evidence(ds, query, spec, assets)
        if mode == "pairs" and rows is not None and len(rows) < len(truth):
            evidence["rows"] = False
            rows = None
        if sum(evidence.values()) > sum(best.values()):
            best = evidence
        if rows is not None:
            confirmed.append((ref, _rows_match(q, truth, mode, rows)))
            evidence_by_ref[ref] = ds
    if mode in ("pairs", "winner_amount"):
        text, valid_references = _amount_report(report, evidence_by_ref, spec)
        if valid_references is not None:
            checks["references"] = valid_references
    answer = {"no_data": refused} if mode == "empty" else _answer_checks(q, truth, mode, text)
    checks.update(answer)
    checks.update(best)
    if not confirmed:
        return finish("unverified", "evidence")
    # 同一范围的结果互相矛盾时不能只挑正确的一份。
    result["evidence_ref"] = next((ref for ref, ok in confirmed if not ok), confirmed[0][0])
    checks["values"] = all(ok for _, ok in confirmed)
    if not checks["values"]:
        return finish("failed", "evidence")
    if not all(answer.values()) or not checks.get("references", True) or (refused and mode != "empty"):
        return finish("failed", "answer")
    return finish("passed")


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

    def ask(self, headers, question: str, **options) -> dict:
        run = self.call(headers, "POST", "/api/analysis/runs", json={"question": question, **options})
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

    def usage(self, headers, run_id: str) -> tuple[float | None, list[str]]:
        entries = {}
        offset = 0
        while True:
            params = {"days": 2, "limit": 200, "offset": offset}
            page = self.call(headers, "GET", "/api/llm-usage/ledger", params=params)
            for item in page["items"]:
                if item.get("run_id") == run_id:
                    entries[item["id"]] = item
            offset += len(page["items"])
            if not page["items"] or offset >= page["total"]:
                return ledger_usage(list(entries.values()))


def run_eval(args) -> int:
    question_set = yaml.safe_load(QUESTIONS.read_text(encoding="utf-8"))
    questions, plan = run_plan(args, question_set["questions"])
    truth = json.loads(TRUTH.read_text(encoding="utf-8"))
    if question_set["version"] != truth["version"] or not set(plan["question_ids"]) <= truth["questions"].keys():
        raise ValueError("题集与冻结真值不匹配")
    options = {}
    if args.model_id:
        options["model"] = {"provider_id": args.provider_id, "model_id": args.model_id}
    if args.reasoning_effort:
        options["reasoning_effort"] = args.reasoning_effort
    accounts = json.loads(Path(args.accounts).read_text(encoding="utf-8"))
    app = App(args.base_url, accounts)
    started = datetime.now()
    stem = OUT / f"pilot-{started:%Y%m%d-%H%M%S-%f}"
    partial = stem.with_suffix(".partial.json")
    partial.parent.mkdir(parents=True, exist_ok=True)
    meta = {
        **plan,
        "started": started.isoformat(timespec="seconds"),
        "grader": args.grader,
        "questions_version": question_set["version"],
        "truth_frozen_at": truth.get("frozen_at"),
        "user": args.user,
        **model_meta([]),
        "usd": 0.0,
    }
    results, runs = [], []
    for attempt in range(1, args.repeat + 1):
        for q in questions:
            if meta["usd"] is None or meta["usd"] >= args.max_usd:
                print("美元估算未知或已达上限，停止发起新运行")
                return write(meta, results, runs, stem)
            headers = app.login(args.user)
            began = time.monotonic()
            try:
                run = app.ask(headers, q["question"], **options)
            except httpx.HTTPError as exc:
                run = {"status": "failed", "error": type(exc).__name__}
            seconds = round(time.monotonic() - began, 1)
            try:
                usd, models = app.usage(headers, run["id"]) if run.get("id") else (None, [])
            except (httpx.HTTPError, KeyError, TypeError, ValueError):
                usd, models = None, []
            if run.get("status") == "timeout":
                usd = None  # 服务端可能还在执行，不能把此刻的账本当成最终费用。
            result = {
                **grade(q, truth["questions"][q["id"]], run, grader=args.grader),
                **run_fields(run, models),
                "repeat": attempt,
                "run_id": run.get("id"),
                "seconds": seconds,
                "usd": usd,
                "model_requests": ((run.get("budget") or {}).get("used") or {}).get("model_requests"),
                "error": run.get("error"),
            }
            results.append(result)
            runs.append({"id": q["id"], "repeat": attempt, "run": run})
            meta.update(model_meta(results))
            meta["usd"] = round(meta["usd"] + usd, 6) if usd is not None else None
            # 每跑完一题落盘一次：中途出错也保留已跑的运行与费用
            snapshot = {"meta": meta, "results": results, "runs": runs}
            temp = partial.with_suffix(".tmp")
            temp.write_text(json.dumps(snapshot, ensure_ascii=False, default=str), "utf-8")
            temp.replace(partial)
            verdict = "未核验" if result.get("verdict") == "unverified" else "答对" if result["passed"] else "未答对"
            hit = "命中" if result["evidence_hit"] else "未命中"
            estimate = f"{usd:.6f} 美元" if usd is not None else "费用未知"
            print(
                f"[{attempt}/{args.repeat}] {q['id']}：{verdict}（{result['outcome']}，证据{hit}，"
                f"{seconds}s，{estimate}）",
                flush=True,
            )
    return write(meta, results, runs, stem)


def rescore(path: Path, *, grader: str = GRADER) -> int:
    saved = json.loads(path.read_text(encoding="utf-8"))
    questions = {q["id"]: q for q in load_questions()}
    frozen = json.loads(TRUTH.read_text(encoding="utf-8"))
    source = saved["meta"]
    if grader == GRADER_V2 and (
        source.get("questions_version") != frozen["version"]
        or source.get("truth_frozen_at") not in (None, frozen["frozen_at"])
    ):
        raise ValueError("原档的题集版本或真值冻结时间与当前真值不符，无法重判")
    truth = frozen["questions"]
    old = {(r["id"], r["repeat"]): r for r in saved["results"]}
    results = []
    for item in saved["runs"]:
        prev = old[(item["id"], item["repeat"])]
        keep = {k: prev.get(k) for k in ("repeat", "run_id", "seconds", "usd", "model_requests", "error")}
        keep.update(run_fields(item["run"], prev.get("models")))
        results.append({**grade(questions[item["id"]], truth[item["id"]], item["run"], grader=grader), **keep})
    meta = {**model_meta(results), **source, "grader": grader, "rescored_from": path.name}
    suffix = "-rescored-v2" if grader == GRADER_V2 else "-rescored"
    return write(meta, results, saved["runs"], path.with_name(path.stem + suffix))


def write(meta: dict, results: list[dict], runs: list[dict], stem: Path) -> int:
    stem.parent.mkdir(parents=True, exist_ok=True)
    summary = summarize(results, meta)
    payload = {"meta": meta, "summary": summary, "results": results, "runs": runs}
    Path(f"{stem}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), "utf-8")
    Path(f"{stem}.md").write_text(markdown(meta, summary, results), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    print(f"结果：{stem}.json、{stem}.md")
    return 0


def summarize(results: list[dict], meta: dict) -> dict:
    n = len(results)
    count = lambda pred: sum(1 for r in results if pred(r))  # noqa: E731
    answerable = [r for r in results if r["kind"] == "answer"]
    usd = sum(r["usd"] for r in results) if all(r.get("usd") is not None for r in results) else None
    seconds = sorted(r["seconds"] for r in results if r.get("seconds") is not None)
    return {
        "runs": n,
        "planned_runs": meta.get("planned_runs", n),
        "passed": count(lambda r: r["passed"]),
        **(
            {"unverified": count(lambda r: r.get("verdict") == "unverified")} if meta.get("grader") == GRADER_V2 else {}
        ),
        "first_answer_correct": f"{sum(r['passed'] for r in answerable)}/{len(answerable)}",
        "evidence_hit": f"{count(lambda r: r['evidence_hit'])}/{n}",
        "clarify": count(lambda r: r["outcome"] == "clarify"),
        "incomplete": count(lambda r: r["outcome"] == "incomplete"),
        "failed": count(lambda r: r["outcome"] == "failed"),
        "refused": count(lambda r: r["refused"]),
        "seconds_median": seconds[n // 2] if n and len(seconds) == n else None,
        "usd": round(usd, 6) if usd is not None else None,
        "cny_estimate": float((Decimal(str(usd)) * USD_TO_CNY).quantize(Decimal("0.01"))) if usd is not None else None,
    }


def markdown(meta: dict, summary: dict, results: list[dict]) -> str:
    lines = [
        f"# 试点 E2 结果（{meta['started']}）",
        "",
        f"题集 {meta['questions_version']}，判分 {meta['grader']}，真值冻结于 {meta.get('truth_frozen_at')}；"
        f"每题 {meta['repeat']} 次。",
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
        verdict = "未核验" if r.get("verdict") == "unverified" else "是" if r["passed"] else "否"
        lines.append(
            f"| {r['id']} | {r['repeat']} | {r['outcome']} | {verdict} | "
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
    p_run.add_argument("--revision", help="实际部署的提交标识")
    p_run.add_argument("--prompt-version", help="部署使用的提示版本")
    p_run.add_argument("--scope", help="脱敏的业务范围标识")
    p_run.add_argument("--holdout-ids", default="", help="开跑前划定的留出题号，逗号分隔")
    p_run.add_argument("--provider-id", help="与 --model-id 同时指定，默认沿用服务配置")
    p_run.add_argument("--model-id")
    p_run.add_argument("--reasoning-effort")
    p_run.add_argument("--max-usd", type=float, default=2.5, help="累计估算费用上限（美元），达到后不再发起新运行")
    p_rescore = sub.add_parser("rescore", help="按当前题集与真值重新判分")
    p_rescore.add_argument("path", type=Path)
    for command in (p_run, p_rescore):
        command.add_argument("--grader", choices=[GRADER, GRADER_V2], default=GRADER, help="判分版本（默认保留旧版）")
    args = parser.parse_args()
    if args.cmd == "truth":
        return freeze_truth()
    try:
        if args.cmd == "rescore":
            return rescore(args.path, grader=args.grader)
        return run_eval(args)
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
