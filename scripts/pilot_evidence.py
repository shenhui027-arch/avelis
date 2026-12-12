"""pilot-e2/2 的单数据集证据。仅识别能从试点运行详情复核的查询形状，不执行 SQL。"""

from __future__ import annotations

import re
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
        and (count == len(rows) or count > len(rows) == 50)
        and all(isinstance(r, list) and len(r) == len(columns) for r in rows)
    )


def _grouped(query: exp.Select, names: list[str], conditions: list, spec: dict) -> bool:
    group = query.args.get("group")
    if not names:
        return group is None
    if not group:
        return False
    # 仅去除 WHERE 已固定为题目年份的同一列，其他额外维度会改变分组粒度。
    fixed = {
        term.this
        for term in conditions
        if isinstance(term, exp.EQ)
        and isinstance(term.this, exp.Column)
        and term.this.name.lower() in ("d_year", "year", "sales_year")
        and _literal(term.expression) == str(spec["year"])
    }
    keys = [k for k in group.expressions if k not in fixed]
    if len(keys) != 1:
        return False
    key = keys[0]
    if isinstance(key, exp.Literal) and key.is_int:
        pos = int(key.name) - 1
        if not 0 <= pos < len(query.expressions):
            return False
        key = query.expressions[pos].unalias()
    if isinstance(key, exp.Column) and not key.table:
        key = next((col.unalias() for col in query.expressions if col.alias and col.alias == key.name), key)
    if spec.get("calendar_month") and isinstance(key, (exp.TimestampTrunc, exp.DateTrunc)):
        return (
            key.args["unit"].name.upper() == "MONTH"
            and isinstance(key.this, exp.Column)
            and key.this.name.lower() in ("d_date", "date", "sales_date", "sold_date")
            and any(col.unalias() == key and col.alias_or_name.lower() in names for col in query.expressions)
        )
    return isinstance(key, exp.Column) and key.name.lower() in names


def _numeric(cell: object) -> float | None:
    if isinstance(cell, bool) or not isinstance(cell, (str, int, float)):
        return None
    try:
        value = float(cell)
    except (ValueError, OverflowError):
        return None
    return value if isfinite(value) else None


def _ranked_preview(query: exp.Select, index: int, rows: list) -> bool:
    """只在 SQL 能证明首行代表最高值时使用 API 的前 50 行，完整性和同分仍需单独检查。"""
    order = query.args.get("order")
    if not order or not order.expressions or query.args.get("offset") or len(rows) < 2:
        return False
    projection = query.expressions[index]
    keys = order.expressions
    # StarRocks 生成 SQL 可能在实际排序列前模拟 NULLS FIRST/LAST。
    if isinstance(keys[0].this, exp.Case):
        case = keys[0].this
        branches = case.args.get("ifs", [])
        if len(branches) != 1 or not isinstance(branches[0].this, exp.Is):
            return False
        condition = branches[0].this
        if condition.this != projection.unalias() or not isinstance(condition.expression, exp.Null):
            return False
        if not all(isinstance(expr, exp.Literal) for expr in (branches[0].args.get("true"), case.args.get("default"))):
            return False
        keys = keys[1:]
    if not keys or not keys[0].args.get("desc"):
        return False
    key = keys[0].this
    if key != projection.unalias() and not (isinstance(key, exp.Column) and key.name == projection.alias):
        return False
    values = [v for _, v in rows]
    return values == sorted(values, reverse=True) and values[0] > values[1]


def _promo_case(node: exp.Expression) -> bool:
    """只识别促销维表键命中的二分 CASE，不把其他促销定义当作同一口径。"""
    if not isinstance(node, exp.Case) or len(node.args["ifs"]) != 1:
        return False
    condition = node.args["ifs"][0].this
    return (
        isinstance(condition, exp.Not)
        and isinstance(condition.this, exp.Is)
        and isinstance(condition.this.expression, exp.Null)
        and isinstance(condition.this.this, exp.Column)
        and condition.this.this.name.lower() == "p_promo_sk"
    )


def _promo_share(query: exp.Select, rows: list) -> float | None:
    """在同一店铺查询内复算占比，支持总额和促销额两列，或促销命中与未命中两行。"""
    if not any(
        join.side == "LEFT"
        and isinstance(join.this, exp.Table)
        and join.this.name.lower() == "promotion"
        and isinstance(join.args.get("on"), exp.EQ)
        and {c.name.lower() for c in join.args["on"].find_all(exp.Column)}
        in ({"p_promo_sk", "ss_promo_sk"}, {"p_promo_sk", "promo_sk"})
        for join in query.args.get("joins", [])
    ):
        return None
    exprs = [col.unalias() for col in query.expressions]
    sales = [
        i
        for i, expr in enumerate(exprs)
        if isinstance(expr, exp.Sum)
        and isinstance(expr.this, exp.Column)
        and expr.this.name.lower() in ("ss_ext_sales_price", "ext_sales_price")
    ]
    if len(sales) != 1:
        return None
    amount = sales[0]
    group = query.args.get("group")
    if not group and len(rows) == 1:
        numerators = [
            i
            for i, expr in enumerate(exprs)
            if isinstance(expr, exp.Sum)
            and _promo_case(expr.this)
            and expr.this.args["ifs"][0].args["true"] == exprs[amount].this
            and _literal(expr.this.args.get("default")) == "0"
        ]
        if len(numerators) != 1:
            return None
        numerator, total = _numeric(rows[0][numerators[0]]), _numeric(rows[0][amount])
    elif group and len(group.expressions) == 1 and len(rows) == 2:
        key = group.expressions[0]
        if not _promo_case(key) or key not in exprs:
            return None
        yes, no = _literal(key.args["ifs"][0].args["true"]), _literal(key.args.get("default"))
        if yes is None or no is None or yes == no:
            return None
        amounts = {str(row[exprs.index(key)]).lower(): _numeric(row[amount]) for row in rows}
        if set(amounts) != {yes, no} or None in amounts.values():
            return None
        numerator, total = amounts[yes], sum(amounts.values())
    else:
        return None
    return numerator / total if numerator is not None and total else None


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
    grouped_empty = "zero_rows" in empty and query.args.get("group") is not None
    groups = ["channel", "sales_channel", "渠道", "销售渠道"] if grouped_empty else spec["group"]
    checks["group"] = _grouped(query, groups, conditions, spec)
    if not _shape(ds) or len(ds["columns"]) != len(query.expressions):
        return checks, None
    keys = [i for i, name in enumerate(ds["columns"]) if name.lower() in groups]
    values = [
        i
        for i, name in enumerate(ds["columns"])
        if name.lower() in spec["value"] and not isinstance(query.expressions[i].unalias(), exp.Literal)
    ]
    if spec.get("promo_share") and not values:
        share = _promo_share(query, ds["rows"])
        if share is not None:
            checks["rows"] = checks["group"] = True
            return checks, [(None, share)] if all(checks.values()) else None
    if grouped_empty or (not empty and spec.get("sum_columns")):
        measures = spec["sum_columns"]
        values = [
            i
            for i, col in enumerate(query.expressions)
            if isinstance(col.unalias(), exp.Sum)
            and isinstance(col.unalias().this, exp.Column)
            and col.unalias().this.name.lower() in measures
        ]
    if "zero_count" in empty and not grouped_empty:
        if len(counts) != 1 or not isinstance(query.expressions[counts[0]].unalias().this, exp.Star):
            return checks, None
        values = [i for i in counts if i in values]
    if len(values) != 1 or len(keys) != int(bool(groups)) or (not groups and len(ds["rows"]) != 1):
        return checks, None

    rows = []
    for row in ds["rows"]:
        key = row[keys[0]] if keys else None
        if key is None and spec.get("exclude_null_group"):
            # 这些题目的冻结 SQL 明确限定分组列 IS NOT NULL。
            continue
        if spec.get("calendar_month") and isinstance(key, str) and "-" in key:
            month = re.fullmatch(rf"{spec['year']}-(0[1-9]|1[0-2])-01(?: 00:00:00)?", key)
            if not month:
                return checks, None
            key = int(month[1])
        value = _numeric(row[values[0]])
        # 未知退货原因也参与排名，不能忽略金额更大的 NULL 组。
        if key is None and spec.get("rank_null_group"):
            key = "<NULL>"
        if value is None or (keys and (isinstance(key, bool) or not isinstance(key, (str, int)))):
            return checks, None
        rows.append((key, value))
    if ds["row_count"] != len(ds["rows"]):
        if spec["mode"] not in ("winner", "winner_amount") or not _ranked_preview(query, values[0], rows):
            return checks, None
    checks["rows"] = True
    return checks, rows if all(checks.values()) else None
