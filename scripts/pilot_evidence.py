"""pilot-e2/2 的单数据集证据。仅识别能从试点运行详情复核的查询形状，不执行 SQL。"""

from __future__ import annotations

from math import isfinite

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError


def parse_query(sql: object) -> exp.Select | None:
    if not isinstance(sql, str) or not sql.strip():
        return None
    try:
        statements = sqlglot.parse(sql, read="starrocks")
    except (SqlglotError, ValueError, RecursionError):
        return None
    if len(statements) == 1 and isinstance(statements[0], exp.Select):
        return statements[0]
    return None


def query_tables(query: exp.Select | None) -> set[str]:
    if query is None:
        return set()
    return {
        f"{table.db}.{table.name}".lower()
        for table in query.find_all(exp.Table)
        if table.db.lower() in ("tpcds_dw", "tpcds")
    }


def _conditions(node: exp.Expression) -> list[exp.Expression]:
    # 不从 NOT、OR 或无关子查询里摘出一个碰巧符合题意的条件。
    if isinstance(node, exp.Paren):
        return _conditions(node.this)
    if isinstance(node, exp.And):
        return _conditions(node.this) + _conditions(node.expression)
    return [node]


def _literal(node: exp.Expression) -> str | None:
    if isinstance(node, exp.Cast):
        node = node.this
    return node.name.lower() if isinstance(node, exp.Literal) else None


def _year_scope(conditions: list, year: int, *, only_year: bool) -> bool:
    start, end, until = f"{year}-01-01", f"{year}-12-31", f"{year + 1}-01-01"
    starts, ends = set(), set()
    years = set()
    for term in conditions:
        left = term.this
        if isinstance(term, exp.EQ):
            if (
                (isinstance(left, exp.Column) and left.name.lower() in ("year", "d_year", "sales_year"))
                or (isinstance(left, exp.Year) and left.find(exp.Column))
                or (isinstance(left, exp.Extract) and left.this.name.upper() == "YEAR" and left.find(exp.Column))
            ):
                years.add(_literal(term.expression))
                continue
        if not isinstance(left, exp.Column) or left.name.lower() not in ("d_date", "date", "sold_date", "sales_date"):
            if only_year:
                return False
            continue
        if isinstance(term, exp.Between):
            if (_literal(term.args["low"]), _literal(term.args["high"])) != (start, end):
                return False
            starts.add(left)
            ends.add(left)
        elif isinstance(term, exp.GTE) and _literal(term.expression) == start:
            starts.add(left)
        elif (isinstance(term, exp.LTE) and _literal(term.expression) == end) or (
            isinstance(term, exp.LT) and _literal(term.expression) == until
        ):
            ends.add(left)
        else:
            return False
    return (years == {str(year)} if years else bool(starts)) and starts == ends


def _shape(ds: dict) -> bool:
    columns, rows, count = ds.get("columns"), ds.get("rows"), ds.get("row_count")
    return (
        not any(ds.get(key) for key in ("restricted", "truncated", "error", "partial"))
        and ds.get("status") not in ("error", "failed", "timeout")
        and isinstance(columns, list)
        and bool(columns)
        and all(isinstance(c, str) and c for c in columns)
        and isinstance(rows, list)
        and type(count) is int
        and count == len(rows)
        and all(isinstance(r, list) and len(r) == len(columns) for r in rows)
    )


def _grouped(query: exp.Select, names: list[str]) -> bool:
    group = query.args.get("group")
    if not names:
        return group is None
    if not group or len(group.expressions) != 1:
        return False
    key = group.expressions[0]
    if isinstance(key, exp.Literal) and key.is_int:
        pos = int(key.name) - 1
        if not 0 <= pos < len(query.expressions):
            return False
        key = query.expressions[pos].unalias()
    return isinstance(key, exp.Column) and key.name.lower() in names


def _numeric(cell: object) -> float | None:
    if isinstance(cell, bool) or not isinstance(cell, (str, int, float)):
        return None
    try:
        value = float(cell)
    except (ValueError, OverflowError):
        return None
    return value if isfinite(value) else None


def dataset_evidence(ds: dict, query: exp.Select | None, spec: dict, assets: set[str]) -> tuple[dict, list | None]:
    """返回检查项和 (实体, 数值) 行。None 是证据不足，[] 才表示取到了空集。"""
    checks = {"source": False, "year": False, "group": False, "rows": False}
    if query is None:
        return checks, None
    tables = query_tables(query)
    where = query.args.get("where")
    conditions = _conditions(where.this) if where else []
    checks["source"] = bool(tables & assets) and len(list(query.find_all(exp.Select))) == 1
    empty = spec.get("empty", [])
    checks["year"] = _year_scope(conditions, spec["year"], only_year=bool(empty))
    filters = {
        (term.this.name.lower(), _literal(term.expression))
        for term in conditions
        if isinstance(term, exp.EQ) and isinstance(term.this, exp.Column)
    }
    if spec.get("store"):
        checks["store"] = ("channel", "store") in filters or bool(tables & {"tpcds.store_sales", "tpcds.store_returns"})
    if spec.get("three_channels"):
        checks["three_channels"] = ("channel_count", "3") in filters

    if empty:
        # 单渠道或被 HAVING、OFFSET、LIMIT 0 排空的结果不能证明全渠道无数据。
        limit = query.args.get("limit")
        checks["coverage"] = (
            bool(tables & {"tpcds_dw.dwd_sales", "tpcds_dw.dws_channel_daily"})
            and not query.args.get("having")
            and not query.args.get("offset")
            and (not limit or _literal(limit.expression) != "0")
        )
    counts = [i for i, col in enumerate(query.expressions) if isinstance(col.unalias(), exp.Count)]
    # p10 只有明确的全量 COUNT(*) 和销售额按渠道分组的空结果可以证明无数据。
    grouped_empty = "zero_rows" in empty and not counts
    groups = ["channel", "sales_channel", "渠道", "销售渠道"] if grouped_empty else spec["group"]
    checks["group"] = _grouped(query, groups)
    if not _shape(ds) or len(ds["columns"]) != len(query.expressions):
        return checks, None
    keys = [i for i, name in enumerate(ds["columns"]) if name.lower() in groups]
    values = [
        i
        for i, name in enumerate(ds["columns"])
        if name.lower() in spec["value"] and not isinstance(query.expressions[i].unalias(), exp.Literal)
    ]
    if grouped_empty or spec["mode"] == "pairs":
        values = [
            i
            for i, col in enumerate(query.expressions)
            if isinstance(col.unalias(), exp.Sum)
            and isinstance(col.unalias().this, exp.Column)
            and col.unalias().this.name.lower() in ("ext_sales_price", "sales_amount")
        ]
    if "zero_count" in empty and counts:
        if len(counts) != 1 or not isinstance(query.expressions[counts[0]].unalias().this, exp.Star):
            return checks, None
        values = [i for i in counts if i in values]
    if len(values) != 1 or len(keys) != int(bool(groups)) or (not groups and len(ds["rows"]) != 1):
        return checks, None

    rows = []
    for row in ds["rows"]:
        key = row[keys[0]] if keys else None
        value = _numeric(row[values[0]])
        if value is None or (keys and (isinstance(key, bool) or not isinstance(key, (str, int)))):
            return checks, None
        rows.append((key, value))
    checks["rows"] = True
    return checks, rows if all(checks.values()) else None
