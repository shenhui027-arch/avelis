"""Governed GenUI operations: safe deterministic What-If expression evaluator, server baseline projection,
OperationView validation, and surface security guardrails.

Zero eval / exec / dynamic code execution. All business baselines are projected strictly from
authorized backend datasets so the model never injects unverified numbers.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

MAX_EXPR_LENGTH = 256
MAX_PARSE_DEPTH = 32
ALLOWED_EXPR_FUNCTIONS: frozenset[str] = frozenset({"min", "max", "clamp", "abs", "round", "floor", "ceil", "pow"})
WHATIF_KEY_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,31}$")
_ALLOWED_EXPR_CHARS_RE = re.compile(r"^[0-9a-zA-Z_+\-*/().,\s]+$")
_FORBIDDEN_IDENT_NAMES = frozenset({"__proto__", "prototype", "constructor", "eval", "exec", "import"})
_FORBIDDEN_URL_SCHEME_RE = re.compile(r"(?:javascript|vbscript|data\s*:\s*text/html)\s*:", re.IGNORECASE)
_FORBIDDEN_HTML_TAG_RE = re.compile(r"<\s*/?\s*(?:script|iframe|object|embed|link|meta|base)\b", re.IGNORECASE)


def _is_finite(value: float) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _to_float(raw: Any) -> float | None:
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, (int, float)):
        v = float(raw)
        return v if math.isfinite(v) else None
    if isinstance(raw, Decimal):
        v = float(raw)
        return v if math.isfinite(v) else None
    if isinstance(raw, str):
        text = raw.strip().replace(",", "")
        if not text:
            return None
        try:
            v = float(text)
        except ValueError:
            return None
        return v if math.isfinite(v) else None
    return None


@dataclass(frozen=True)
class _Token:
    kind: str  # "number" | "ident" | "op" | "lparen" | "rparen" | "comma"
    num: float = 0.0
    text: str = ""


def _tokenize(expr: str) -> list[_Token] | None:
    if not isinstance(expr, str) or not expr or len(expr) > MAX_EXPR_LENGTH or not expr.strip():
        return None
    if not _ALLOWED_EXPR_CHARS_RE.fullmatch(expr):
        return None
    tokens: list[_Token] = []
    i = 0
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch in " \t\n\r":
            i += 1
            continue
        if ("0" <= ch <= "9") or ch == ".":
            start = i
            saw_digit = False
            saw_dot = False
            while i < n:
                c = expr[i]
                if "0" <= c <= "9":
                    saw_digit = True
                    i += 1
                elif c == "." and not saw_dot:
                    saw_dot = True
                    i += 1
                else:
                    break
            if not saw_digit or expr[i - 1] == "." or (i < n and expr[i] == "."):
                return None
            try:
                val = float(expr[start:i])
            except ValueError:
                return None
            if not math.isfinite(val):
                return None
            tokens.append(_Token(kind="number", num=val))
            continue
        if ("a" <= ch <= "z") or ("A" <= ch <= "Z") or ch == "_":
            start = i
            i += 1
            while i < n and (
                ("a" <= expr[i] <= "z") or ("A" <= expr[i] <= "Z") or ("0" <= expr[i] <= "9") or expr[i] == "_"
            ):
                i += 1
            ident = expr[start:i]
            if ident in _FORBIDDEN_IDENT_NAMES or ident.startswith("__"):
                return None
            tokens.append(_Token(kind="ident", text=ident))
            continue
        if ch in "+-*/":
            tokens.append(_Token(kind="op", text=ch))
        elif ch == "(":
            tokens.append(_Token(kind="lparen"))
        elif ch == ")":
            tokens.append(_Token(kind="rparen"))
        elif ch == ",":
            tokens.append(_Token(kind="comma"))
        else:
            return None
        i += 1
    return tokens if tokens else None


def _valid_arity(name: str, count: int) -> bool:
    if name in ("abs", "floor", "ceil"):
        return count == 1
    if name == "round":
        return count in (1, 2)
    if name == "pow":
        return count == 2
    if name == "clamp":
        return count == 3
    if name in ("min", "max"):
        return count >= 1
    return False


class _ExprParser:
    def __init__(self, tokens: list[_Token]):
        self.tokens = tokens
        self.pos = 0

    def _peek(self) -> _Token | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _consume(self) -> _Token:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def parse(self) -> dict[str, Any] | None:
        node = self._parse_add_sub(0)
        if node is None or self.pos != len(self.tokens):
            return None
        return node

    def _parse_add_sub(self, depth: int) -> dict[str, Any] | None:
        if depth > MAX_PARSE_DEPTH:
            return None
        left = self._parse_mul_div(depth + 1)
        if left is None:
            return None
        while True:
            tok = self._peek()
            if tok is not None and tok.kind == "op" and tok.text in ("+", "-"):
                self._consume()
                right = self._parse_mul_div(depth + 1)
                if right is None:
                    return None
                left = {"kind": "binary", "op": tok.text, "left": left, "right": right}
            else:
                break
        return left

    def _parse_mul_div(self, depth: int) -> dict[str, Any] | None:
        if depth > MAX_PARSE_DEPTH:
            return None
        left = self._parse_unary(depth + 1)
        if left is None:
            return None
        while True:
            tok = self._peek()
            if tok is not None and tok.kind == "op" and tok.text in ("*", "/"):
                self._consume()
                right = self._parse_unary(depth + 1)
                if right is None:
                    return None
                left = {"kind": "binary", "op": tok.text, "left": left, "right": right}
            else:
                break
        return left

    def _parse_unary(self, depth: int) -> dict[str, Any] | None:
        if depth > MAX_PARSE_DEPTH:
            return None
        tok = self._peek()
        if tok is not None and tok.kind == "op" and tok.text in ("+", "-"):
            self._consume()
            arg = self._parse_unary(depth + 1)
            if arg is None:
                return None
            return {"kind": "unary", "op": tok.text, "arg": arg}
        return self._parse_primary(depth + 1)

    def _parse_primary(self, depth: int) -> dict[str, Any] | None:
        if depth > MAX_PARSE_DEPTH:
            return None
        tok = self._peek()
        if tok is None:
            return None
        if tok.kind == "number":
            self._consume()
            return {"kind": "number", "value": tok.num}
        if tok.kind == "lparen":
            self._consume()
            inner = self._parse_add_sub(depth + 1)
            nxt = self._peek()
            if inner is None or nxt is None or nxt.kind != "rparen":
                return None
            self._consume()
            return inner
        if tok.kind == "ident":
            self._consume()
            nxt = self._peek()
            if nxt is not None and nxt.kind == "lparen":
                if tok.text not in ALLOWED_EXPR_FUNCTIONS:
                    return None
                self._consume()  # '('
                if self._peek() is None or self._peek().kind == "rparen":
                    return None
                args: list[dict[str, Any]] = []
                while True:
                    arg = self._parse_add_sub(depth + 1)
                    if arg is None:
                        return None
                    args.append(arg)
                    sep = self._peek()
                    if sep is not None and sep.kind == "comma":
                        self._consume()
                        continue
                    break
                close = self._peek()
                if close is None or close.kind != "rparen":
                    return None
                self._consume()  # ')'
                if not _valid_arity(tok.text, len(args)):
                    return None
                return {"kind": "call", "name": tok.text, "args": args}
            return {"kind": "var", "name": tok.text}
        return None


def _check_identifiers(node: dict[str, Any], allowed_vars: AbstractSet[str]) -> bool:
    kind = node["kind"]
    if kind == "number":
        return True
    if kind == "var":
        return node["name"] in allowed_vars
    if kind == "unary":
        return _check_identifiers(node["arg"], allowed_vars)
    if kind == "binary":
        return _check_identifiers(node["left"], allowed_vars) and _check_identifiers(node["right"], allowed_vars)
    if kind == "call":
        return node["name"] in ALLOWED_EXPR_FUNCTIONS and all(
            _check_identifiers(arg, allowed_vars) for arg in node["args"]
        )
    return False


def _eval_node(node: dict[str, Any], vars_map: Mapping[str, float]) -> float | None:
    kind = node["kind"]
    if kind == "number":
        v = node["value"]
        return v if _is_finite(v) else None
    if kind == "var":
        name = node["name"]
        if name not in vars_map:
            return None
        v = vars_map[name]
        return float(v) if _is_finite(v) else None
    if kind == "unary":
        v = _eval_node(node["arg"], vars_map)
        if v is None:
            return None
        out = -v if node["op"] == "-" else v
        return out if _is_finite(out) else None
    if kind == "binary":
        left = _eval_node(node["left"], vars_map)
        right = _eval_node(node["right"], vars_map)
        if left is None or right is None:
            return None
        op = node["op"]
        try:
            if op == "+":
                out = left + right
            elif op == "-":
                out = left - right
            elif op == "*":
                out = left * right
            elif op == "/":
                if right == 0:
                    return None
                out = left / right
            else:
                return None
        except OverflowError:
            return None
        return out if _is_finite(out) else None
    if kind == "call":
        vals: list[float] = []
        for arg in node["args"]:
            v = _eval_node(arg, vars_map)
            if v is None:
                return None
            vals.append(v)
        name = node["name"]
        try:
            if name == "min":
                out = min(vals)
            elif name == "max":
                out = max(vals)
            elif name == "clamp":
                x, lo, hi = vals
                out = min(hi, max(lo, x)) if lo <= hi else min(lo, max(hi, x))
            elif name == "abs":
                out = abs(vals[0])
            elif name == "floor":
                out = float(math.floor(vals[0]))
            elif name == "ceil":
                out = float(math.ceil(vals[0]))
            elif name == "round":
                if len(vals) == 1:
                    out = float(round(vals[0]))
                else:
                    digits = int(math.trunc(vals[1]))
                    if digits < -10 or digits > 10:
                        return None
                    factor = 10.0**digits
                    out = round(vals[0] * factor) / factor
            elif name == "pow":
                # Guard against huge exponents or complex results
                if abs(vals[1]) > 100 or (vals[0] < 0 and not float(vals[1]).is_integer()):
                    return None
                out = math.pow(vals[0], vals[1])
            else:
                return None
        except (OverflowError, ValueError):
            return None
        return out if _is_finite(out) else None
    return None


def validate_safe_expr(expr: str, allowed_vars: AbstractSet[str]) -> bool:
    """Validate syntax, depth/length bounds, allowed functions, and declared variable identifiers."""
    tokens = _tokenize(expr)
    if not tokens:
        return False
    ast_node = _ExprParser(tokens).parse()
    if ast_node is None:
        return False
    return _check_identifiers(ast_node, allowed_vars)


def evaluate_safe_expr(expr: str, vars_map: Mapping[str, float]) -> float | None:
    """Safely evaluate a declarative arithmetic expression against flat numeric variables."""
    tokens = _tokenize(expr)
    if not tokens:
        return None
    ast_node = _ExprParser(tokens).parse()
    if ast_node is None:
        return None
    out = _eval_node(ast_node, vars_map)
    if out is None:
        return None
    if out == 0:
        return 0.0
    return out


def _auto_step(min_val: float, max_val: float, step: float | None) -> float:
    if step is not None and _is_finite(step) and step > 0:
        return float(step)
    span = max_val - min_val
    if span >= 10 and float(min_val).is_integer() and float(max_val).is_integer():
        return 1.0
    if span <= 0:
        return 1.0
    raw = span / 100.0
    mag = 10.0 ** math.floor(math.log10(raw))
    rounded = round(raw / mag) * mag
    return rounded if rounded > 0 else 0.01


def project_whatif_node(node: dict[str, Any], dataset: Any, meta: dict[str, Any]) -> dict[str, Any]:
    """Validate and project authoritative dataset baselines for a `WhatIfSimulator` node.

    Every dataset-bound control resolves its baseline value deterministically on the server from
    `dataset.rows[row_index][column]`. All metric expressions are validated and pre-evaluated at baseline.
    """
    controls_raw = node.get("whatif_controls") or []
    metrics_raw = node.get("whatif_metrics") or []
    if not controls_raw or not metrics_raw:
        raise ValueError("WhatIfSimulator 必须同时提供 whatif_controls 与 whatif_metrics")

    columns = list(getattr(dataset, "columns", None) or [])
    rows = list(getattr(dataset, "rows", None) or [])
    col_idx = {col: idx for idx, col in enumerate(columns)}

    projected_controls: list[dict[str, Any]] = []
    baseline_vars: dict[str, float] = {}
    seen_keys: set[str] = set()

    for ctrl in controls_raw:
        key = str(ctrl.get("key") or "").strip()
        if not WHATIF_KEY_RE.fullmatch(key) or key in seen_keys or key in _FORBIDDEN_IDENT_NAMES:
            raise ValueError(f"WhatIfSimulator 存在非法或重复的参数键：{key or '空'}")
        seen_keys.add(key)

        column = ctrl.get("column")
        row_index = int(ctrl.get("row_index") or 0)
        if column is not None:
            if column not in col_idx:
                raise ValueError(f"WhatIfSimulator 参数 {key} 引用的列 {column} 不在数据集中")
            if row_index < 0 or row_index >= len(rows):
                raise ValueError(f"WhatIfSimulator 参数 {key} 的行索引 {row_index} 超出数据集范围")
            base_val = _to_float(rows[row_index][col_idx[column]])
            if base_val is None:
                raise ValueError(f"WhatIfSimulator 参数 {key} 引用的列 {column} 基准值非数值")
            min_factor = float(ctrl.get("min_factor") if ctrl.get("min_factor") is not None else 0.5)
            max_factor = float(ctrl.get("max_factor") if ctrl.get("max_factor") is not None else 1.5)
            if base_val == 0:
                c_min = float(ctrl.get("min") if ctrl.get("min") is not None else -100.0)
                c_max = float(ctrl.get("max") if ctrl.get("max") is not None else 100.0)
            else:
                lo_cand = base_val * min_factor
                hi_cand = base_val * max_factor
                c_min = float(ctrl.get("min") if ctrl.get("min") is not None else min(lo_cand, hi_cand))
                c_max = float(ctrl.get("max") if ctrl.get("max") is not None else max(lo_cand, hi_cand))
        else:
            # Pure relative/assumption parameter (e.g. delta_pct in [-30, 30] or factor in [0.5, 1.5])
            c_min = _to_float(ctrl.get("min"))
            c_max = _to_float(ctrl.get("max"))
            base_val = _to_float(ctrl.get("default"))
            if c_min is None or c_max is None or base_val is None:
                raise ValueError(f"WhatIfSimulator 相对假设参数 {key} 必须提供 min/max/default 或绑定 dataset column")

        if not (_is_finite(c_min) and _is_finite(c_max) and _is_finite(base_val)) or c_max <= c_min:
            raise ValueError(f"WhatIfSimulator 参数 {key} 的取值区间不合法（需要 max > min）")
        clamped_base = min(c_max, max(c_min, base_val))
        step = _auto_step(c_min, c_max, _to_float(ctrl.get("step")))
        baseline_vars[key] = clamped_base
        projected_controls.append(
            {
                "key": key,
                "label": str(ctrl.get("label") or key),
                "column": column,
                "row_index": row_index if column is not None else None,
                "baseline": clamped_base,
                "min": c_min,
                "max": c_max,
                "step": step,
                "unit": ctrl.get("unit"),
            }
        )

    # Explicit control keys keep formulas transparent & auditable.
    allowed_vars = frozenset(baseline_vars.keys())
    projected_metrics: list[dict[str, Any]] = []
    for metric in metrics_raw:
        label = str(metric.get("label") or "").strip()
        expr = str(metric.get("expr") or "").strip()
        if not label or not expr:
            raise ValueError("WhatIfSimulator 指标必须提供 label 与 expr")
        if not validate_safe_expr(expr, allowed_vars):
            raise ValueError(f"WhatIfSimulator 公式不合法或引用了未声明变量：{expr}")
        base_out = evaluate_safe_expr(expr, baseline_vars)
        if base_out is None:
            raise ValueError(f"WhatIfSimulator 公式在基准值下无法求值（可能除零或溢出）：{expr}")
        projected_metrics.append(
            {
                "label": label,
                "expr": expr,
                "baseline": base_out,
                "unit": metric.get("unit"),
                "max_value": metric.get("max_value"),
                "warn_at": metric.get("warn_at"),
                "bad_at": metric.get("bad_at"),
                "invert_tone": bool(metric.get("invert_tone", False)),
            }
        )

    return {
        "dataset_ref": node.get("dataset"),
        "metric_version_ids": list(meta.get("metric_version_ids") or []),
        "controls": projected_controls,
        "metrics": projected_metrics,
    }


def validate_operation_node(node: dict[str, Any], dataset: Any, meta: dict[str, Any]) -> dict[str, Any]:
    """Validate column references for `OperationView` and compute allowed derived column modes."""
    columns = list(getattr(dataset, "columns", None) or [])
    col_set = set(columns)
    for field in ("measure", "dimension"):
        val = node.get(field)
        if val is not None and val not in col_set:
            raise ValueError(f"OperationView 节点 {node.get('id')} 引用的列 {val} 不在数据集中")
    op = node.get("operation")
    if isinstance(op, dict):
        for field in ("sort_by", "filter_column"):
            val = op.get(field)
            if val is not None and val not in col_set:
                raise ValueError(f"OperationView 操作配置引用的列 {val} 不在数据集中")

    truncated = bool(getattr(dataset, "truncated", False))
    denominator_ok = not truncated and meta.get("denominator_ok") is not False
    return {
        "allow_share": denominator_ok,
        "row_count": len(getattr(dataset, "rows", None) or []),
        "columns": columns,
    }


def validate_surface_text_safety(text: str | None) -> bool:
    """Reject raw script/iframe tags and dangerous URL schemes in narrative/label payloads."""
    if not text:
        return True
    if _FORBIDDEN_HTML_TAG_RE.search(text):
        return False
    if _FORBIDDEN_URL_SCHEME_RE.search(text):
        return False
    return True


_ALLOWED_DIAGRAM_TONES = frozenset({"neutral", "accent", "ok", "warn", "danger"})
_NON_ADDITIVE_UNIT_KINDS = frozenset({"rate", "ratio", "rate_change", "index", "avg"})
_ALLOWED_DIRECTIVE_KEYS = frozenset({"$cond", "$filter", "$sort", "$format", "$math", "$aggregate"})


def _is_safe_pointer(path: Any) -> bool:
    if not isinstance(path, str) or not path.startswith("/") or len(path) > 128:
        return False
    return not any(seg in _FORBIDDEN_IDENT_NAMES for seg in path.split("/"))


def _is_non_additive(column: str | None, meta: dict[str, Any]) -> bool:
    if meta.get("additive") is False or meta.get("denominator_ok") is False:
        return True
    units = meta.get("units") if isinstance(meta.get("units"), dict) else {}
    if column and isinstance(units.get(column), dict):
        kind = str(units[column].get("kind") or "").lower()
        if kind in _NON_ADDITIVE_UNIT_KINDS:
            return True
    return False


def validate_directives(
    directives: dict[str, Any] | None,
    dataset: Any | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate declarative reactive directives (`$cond`, `$filter`, `$sort`, `$format`, `$math`, `$aggregate`).

    Enforces zero-eval expression safety, safe JSON Pointers, column existence, and Avelis's
    governed non-additive guard (forbids client-side `sum` on non-additive ratios/rates or truncated datasets).
    """
    if not directives:
        return {}
    if not isinstance(directives, dict):
        raise ValueError("directives 必须是对象")
    bad_keys = sorted(set(directives.keys()) - _ALLOWED_DIRECTIVE_KEYS)
    if bad_keys:
        raise ValueError(f"directives 包含不支持的指令：{', '.join(bad_keys)}")

    meta = meta or {}
    columns = set(getattr(dataset, "columns", None) or []) if dataset is not None else set()
    truncated = bool(getattr(dataset, "truncated", False)) if dataset is not None else False

    if "$cond" in directives:
        cond = directives["$cond"]
        if not isinstance(cond, dict) or not _is_safe_pointer(cond.get("path")):
            raise ValueError("$cond 指令必须包含合法的 JSON Pointer path")
        if cond.get("op", "truthy") not in {"truthy", "falsy", "eq", "neq", "in", "not_empty"}:
            raise ValueError("$cond 指令的 op 不受支持")

    if "$filter" in directives:
        flt = directives["$filter"]
        rules = flt if isinstance(flt, list) else [flt]
        if not rules or len(rules) > 8:
            raise ValueError("$filter 指令规则数必须在 1–8 条之间")
        for rule in rules:
            if not isinstance(rule, dict):
                raise ValueError("$filter 规则必须是对象")
            col = rule.get("column")
            if not isinstance(col, str) or (columns and col not in columns):
                raise ValueError(f"$filter 引用的列 {col!r} 不在数据集中")
            if not _is_safe_pointer(rule.get("bind_path")):
                raise ValueError("$filter 必须提供合法的 bind_path")
            if rule.get("op", "in") not in {"in", "eq", "neq", "contains", "range"}:
                raise ValueError("$filter 运算符不受支持")

    if "$sort" in directives:
        srt = directives["$sort"]
        if not isinstance(srt, dict):
            raise ValueError("$sort 指令必须是对象")
        if "bind_path" in srt and not _is_safe_pointer(srt["bind_path"]):
            raise ValueError("$sort bind_path 不合法")
        col = srt.get("column")
        if col is not None and columns and col not in columns:
            raise ValueError(f"$sort 引用的列 {col!r} 不在数据集中")
        if srt.get("order", "desc") not in {"asc", "desc"}:
            raise ValueError("$sort order 只能为 asc 或 desc")

    if "$format" in directives:
        fmt = directives["$format"]
        if not isinstance(fmt, dict):
            raise ValueError("$format 指令必须是对象")
        if fmt.get("kind", "number") not in {"number", "percent", "currency", "compact", "delta"}:
            raise ValueError("$format kind 不受支持")

    if "$math" in directives:
        m = directives["$math"]
        if not isinstance(m, dict) or not isinstance(m.get("expr"), str):
            raise ValueError("$math 指令必须提供 expr 表达式")
        variables = m.get("vars", {})
        if (
            not isinstance(variables, dict)
            or len(variables) > 32
            or any(
                not isinstance(v, int | float) and not (isinstance(v, str) and _is_safe_pointer(v))
                for v in variables.values()
            )
        ):
            raise ValueError("$math 变量必须绑定数值或安全的状态路径")
        vars_declared = set(variables)
        if "$aggregate" in directives:
            if "aggregate" in variables:
                raise ValueError("$math 不能覆盖数据集聚合结果")
            vars_declared.add("aggregate")
        if not validate_safe_expr(m["expr"], vars_declared):
            raise ValueError(f"$math 表达式不合法或包含未声明变量：{m['expr']}")

    if "$aggregate" in directives:
        agg = directives["$aggregate"]
        if not isinstance(agg, dict):
            raise ValueError("$aggregate 指令必须是对象")
        op = agg.get("op")
        col = agg.get("column")
        if op not in {"sum", "avg", "min", "max", "count"}:
            raise ValueError(f"$aggregate 聚合函数不受支持：{op!r}")
        if op != "count":
            if not isinstance(col, str) or (columns and col not in columns):
                raise ValueError(f"$aggregate 引用的列 {col!r} 不在数据集中")
            if op == "sum" and (truncated or _is_non_additive(col, meta)):
                raise ValueError(f"受治理边界禁止对不可加或已截断列 {col} 执行客户端 sum 聚合")

    return {"valid": True, "directives": sorted(directives.keys()), "allow_sum": not truncated}


def project_formula_tree_node(node: dict[str, Any], dataset: Any, meta: dict[str, Any]) -> dict[str, Any]:
    """Project authoritative dataset values into a `FormulaTree` derived-metric breakdown.

    The model declares structure (`id`, `label`, `column`, `operator`, `children`); all displayed numbers
    are resolved strictly on the server from `dataset.rows[row_index][column]`.
    """
    raw_nodes = node.get("formula_nodes") or []
    if not isinstance(raw_nodes, list) or not raw_nodes or len(raw_nodes) > 32:
        raise ValueError("FormulaTree 必须提供 1–32 个 formula_nodes 节点")

    columns = list(getattr(dataset, "columns", None) or [])
    rows = list(getattr(dataset, "rows", None) or [])
    col_idx = {col: idx for idx, col in enumerate(columns)}

    by_id: dict[str, dict[str, Any]] = {}
    for item in raw_nodes:
        nid = str(item.get("id") or "").strip()
        label = str(item.get("label") or "").strip()
        if not nid or not label or nid in by_id:
            raise ValueError(f"FormulaTree 节点 id 重复或标签为空：{nid!r}")
        if not validate_surface_text_safety(label) or not validate_surface_text_safety(item.get("expression")):
            raise ValueError("FormulaTree 节点文本包含不安全内容")
        col = item.get("column")
        row_index = int(item.get("row_index") or 0)
        resolved_val: float | None = None
        if col is not None:
            if col not in col_idx:
                raise ValueError(f"FormulaTree 节点 {nid} 引用的列 {col} 不在数据集中")
            if row_index < 0 or row_index >= len(rows):
                raise ValueError(f"FormulaTree 节点 {nid} 的行索引 {row_index} 越界")
            resolved_val = _to_float(rows[row_index][col_idx[col]])
        by_id[nid] = {
            "id": nid,
            "label": label,
            "column": col,
            "operator": item.get("operator"),
            "expression": item.get("expression"),
            "unit": item.get("unit"),
            "tone": item.get("tone") if item.get("tone") in _ALLOWED_DIAGRAM_TONES else "neutral",
            "value": resolved_val,
            "children": list(item.get("children") or []),
        }

    # Verify acyclicity starting from root (first node or id="root")
    root_id = "root" if "root" in by_id else raw_nodes[0]["id"]
    visiting: set[str] = set()
    visited: set[str] = set()

    def _walk(curr: str, depth: int) -> None:
        if depth > 12:
            raise ValueError("FormulaTree 嵌套层级超过上限 12")
        if curr in visiting:
            raise ValueError(f"FormulaTree 存在环引用：{curr}")
        if curr not in by_id:
            raise ValueError(f"FormulaTree 引用了不存在的子节点：{curr}")
        visiting.add(curr)
        visited.add(curr)
        for child_id in by_id[curr]["children"]:
            _walk(child_id, depth + 1)
        visiting.remove(curr)

    _walk(root_id, 0)
    return {
        "root_id": root_id,
        "dataset_ref": node.get("dataset"),
        "metric_version_ids": list(meta.get("metric_version_ids") or []),
        "nodes": [by_id[item["id"]] for item in raw_nodes],
    }


def project_causal_flow_node(node: dict[str, Any], dataset: Any, meta: dict[str, Any]) -> dict[str, Any]:
    """Project an authorized attribution/change dataset into a governed `CausalFlow` graph."""
    columns = list(getattr(dataset, "columns", None) or [])
    rows = list(getattr(dataset, "rows", None) or [])
    if not columns or not rows:
        raise ValueError("CausalFlow 绑定的数据集为空")

    dim_col = node.get("dimension")
    measure_col = node.get("measure")
    if dim_col is not None and dim_col not in columns:
        raise ValueError(f"CausalFlow 维度列 {dim_col} 不在数据集中")
    if measure_col is not None and measure_col not in columns:
        raise ValueError(f"CausalFlow 度量列 {measure_col} 不在数据集中")

    from avelis.analysis.dataset_projection import build_column_roles

    roles = build_column_roles(columns, meta)
    if dim_col is None:
        dim_col = next((c for c in columns if roles.get(c, {}).get("role") in ("dimension", "time")), columns[0])
    if measure_col is None:
        measure_col = next(
            (c for c in columns if roles.get(c, {}).get("role") == "change"),
            next((c for c in columns if roles.get(c, {}).get("role") == "measure"), columns[-1]),
        )

    dim_idx = columns.index(dim_col)
    val_idx = columns.index(measure_col)
    limit = int(node.get("limit") or 8)

    drivers: list[dict[str, Any]] = []
    total_abs = 0.0
    net_delta = 0.0
    for r_idx, row in enumerate(rows):
        v = _to_float(row[val_idx])
        if v is None:
            continue
        label = str(row[dim_idx] if row[dim_idx] is not None else f"#{r_idx + 1}")
        total_abs += abs(v)
        net_delta += v
        drivers.append({"row_index": r_idx, "label": label, "value": v})

    if not drivers:
        raise ValueError("CausalFlow 数据集缺少可用数值列")

    drivers.sort(key=lambda item: abs(item["value"]), reverse=True)
    truncated = bool(getattr(dataset, "truncated", False))
    allow_share = not truncated and meta.get("denominator_ok") is not False and total_abs > 1e-12
    top_drivers = drivers[:limit]
    for d in top_drivers:
        d["direction"] = "positive" if d["value"] >= 0 else "negative"
        d["share"] = round(abs(d["value"]) / total_abs, 4) if allow_share else None

    return {
        "dataset_ref": node.get("dataset"),
        "dimension": dim_col,
        "measure": measure_col,
        "net_delta": round(net_delta, 6),
        "allow_share": allow_share,
        "drivers": top_drivers,
    }


def project_governed_diagram_node(node: dict[str, Any], dataset: Any, meta: dict[str, Any]) -> dict[str, Any]:
    """Validate and project a whitelisted `GovernedDiagram` (flow/hierarchy/stage).

    Strictly forbids raw HTML/SVG injection and inline model numbers: every numeric badge/weight
    must bind to an authorized dataset column projected on the server.
    """
    spec = node.get("diagram_spec")
    if not isinstance(spec, dict):
        raise ValueError("GovernedDiagram 必须提供 diagram_spec")
    kind = spec.get("kind", "flow")
    direction = spec.get("direction", "LR")
    if kind not in ("flow", "hierarchy", "stage"):
        raise ValueError(f"GovernedDiagram 不支持的图类型：{kind!r}")
    if direction not in ("LR", "TB"):
        raise ValueError(f"GovernedDiagram 不支持的方向：{direction!r}")

    raw_nodes = spec.get("nodes") or []
    raw_edges = spec.get("edges") or []
    if not raw_nodes or len(raw_nodes) > 32:
        raise ValueError("GovernedDiagram 节点数必须在 1–32 之间")
    if len(raw_edges) > 64:
        raise ValueError("GovernedDiagram 连线数不能超过 64")

    columns = list(getattr(dataset, "columns", None) or [])
    rows = list(getattr(dataset, "rows", None) or [])
    col_idx = {col: idx for idx, col in enumerate(columns)}

    projected_nodes: list[dict[str, Any]] = []
    node_ids: set[str] = set()
    for n in raw_nodes:
        nid = str(n.get("id") or "").strip()
        label = str(n.get("label") or "").strip()
        if not nid or not label or nid in node_ids:
            raise ValueError(f"GovernedDiagram 节点 id 重复或标签为空：{nid!r}")
        if not validate_surface_text_safety(label) or not validate_surface_text_safety(n.get("role")):
            raise ValueError("GovernedDiagram 节点文本包含不安全内容")
        tone = n.get("tone") or "neutral"
        if tone not in _ALLOWED_DIAGRAM_TONES:
            raise ValueError(f"GovernedDiagram 不支持的语义色：{tone!r}")
        m_col = n.get("metric_column")
        r_idx = int(n.get("row_index") or 0)
        resolved_val: float | None = None
        if m_col is not None:
            if m_col not in col_idx:
                raise ValueError(f"GovernedDiagram 节点 {nid} 引用的列 {m_col} 不在数据集中")
            if r_idx < 0 or r_idx >= len(rows):
                raise ValueError(f"GovernedDiagram 节点 {nid} 行索引 {r_idx} 越界")
            resolved_val = _to_float(rows[r_idx][col_idx[m_col]])
        node_ids.add(nid)
        projected_nodes.append(
            {
                "id": nid,
                "label": label,
                "role": n.get("role"),
                "tone": tone,
                "metric_column": m_col,
                "value": resolved_val,
            }
        )

    projected_edges: list[dict[str, Any]] = []
    for e in raw_edges:
        src = str(e.get("source") or "").strip()
        tgt = str(e.get("target") or "").strip()
        if src not in node_ids or tgt not in node_ids:
            raise ValueError(f"GovernedDiagram 连线引用了不存在的节点：{src} -> {tgt}")
        if src == tgt:
            raise ValueError(f"GovernedDiagram 禁止自环连线：{src}")
        lbl = e.get("label")
        if not validate_surface_text_safety(lbl):
            raise ValueError("GovernedDiagram 连线标签包含不安全内容")
        w_col = e.get("weight_column")
        r_idx = int(e.get("row_index") or 0)
        weight_val: float | None = None
        if w_col is not None:
            if w_col not in col_idx:
                raise ValueError(f"GovernedDiagram 连线引用的权重列 {w_col} 不在数据集中")
            if r_idx < 0 or r_idx >= len(rows):
                raise ValueError(f"GovernedDiagram 连线行索引 {r_idx} 越界")
            weight_val = _to_float(rows[r_idx][col_idx[w_col]])
        projected_edges.append(
            {
                "source": src,
                "target": tgt,
                "label": lbl,
                "weight_column": w_col,
                "weight": weight_val,
            }
        )

    return {
        "kind": kind,
        "direction": direction,
        "dataset_ref": node.get("dataset"),
        "metric_version_ids": list(meta.get("metric_version_ids") or []),
        "nodes": projected_nodes,
        "edges": projected_edges,
    }
