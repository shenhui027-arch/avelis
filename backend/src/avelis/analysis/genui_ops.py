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
