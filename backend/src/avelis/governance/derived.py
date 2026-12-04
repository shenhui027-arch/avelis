"""派生指标：由已发布的组成指标按公式计算（例如 metric_ratio = metric_a / metric_b）。

公式只允许：指标编码、数字、加减乘除、括号、取负。用 Python AST 白名单解析与求值，不执行任何代码。
提交时锁定每个组成指标的具体版本；问数时组成指标各自走完整治理管线，后端按维度键对齐后再计算，
除数为 0 或任一组成值缺失时结果为空（不当作 0）。
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, DivisionByZero, InvalidOperation, localcontext
from typing import Any

from avelis.governance.errors import Invalid
from avelis.i18n import Msg

MAX_COMPONENTS = 4  # 一个公式直接引用的指标数
# 派生嵌套（ADR 0032 第 4 节）：派生 → 派生 → 派生 → 基础，最多 3 层；展开后的基础版本最多 8 个
MAX_DEPTH = 3
MAX_LEAVES = 8
_OPS = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/"}


@dataclass
class DerivedExpansion:
    """沿锁定的组成版本展开后的派生树。元素都是 (Metric, MetricVersion)，按版本 id 去重、保持首次出现的顺序。"""

    nodes: list[tuple[Any, Any]] = field(default_factory=list)  # 树上的派生版本（含根），先序
    leaves: list[tuple[Any, Any]] = field(default_factory=list)  # 展开到底的基础版本
    depth: int = 0  # 根到最深基础版本经过的派生层数；根本身是基础版本时为 0


def expand(session: Any, version: Any, metric: Any = None) -> DerivedExpansion:
    """沿 version.components 锁定的版本递归展开（session 只需要 get(Model, id)，测试可传替身）。
    metric 是根版本所属的指标（调用方已有时传入，省一次查询）；组成指标按锁定条目里的 metric_id 读取。
    根是基础版本时 leaves 只有它自己、nodes 为空、depth 为 0。
    以下情况抛 Invalid（文字说明是哪个指标、什么原因）：
    - 组成指标或其锁定版本不存在；
    - 派生层数超过 MAX_DEPTH；展开后的基础版本超过 MAX_LEAVES 个；
    - 指标层面成环：展开过程中再次遇到祖先链上的同一个指标（按 metric_id 判断，不同版本也算）。
    问数、分析、MCP、看板刷新需要“派生指标最终读哪些基础版本”时都调用这里，不各自递归。"""
    from avelis.models import Metric, MetricVersion

    nodes, leaves = {}, {}
    root = metric if metric is not None else session.get(Metric, version.metric_id)
    if root is None:
        raise Invalid(Msg("组成指标 {metric} 不存在", metric=version.metric_id))

    def visit(metric, v, ancestors: tuple[str, ...]) -> int:
        if metric.id in ancestors:
            raise Invalid(Msg("派生指标在 {metric} 处循环引用", metric=metric.name))
        if v.kind != "derived":
            leaves.setdefault(v.id, (metric, v))
            if len(leaves) > MAX_LEAVES:
                raise Invalid(Msg("指标 {metric} 展开后的基础版本超过 {limit} 个", metric=root.name, limit=MAX_LEAVES))
            return len(ancestors)
        if len(ancestors) >= MAX_DEPTH:
            raise Invalid(Msg("指标 {metric} 的派生层数超过 {limit} 层", metric=root.name, limit=MAX_DEPTH))
        nodes.setdefault(v.id, (metric, v))
        if not v.components:
            raise Invalid(Msg("派生指标 {metric} 缺少锁定的组成版本", metric=metric.name))
        depth = 0
        for pin in v.components:
            child = session.get(MetricVersion, pin["version_id"])
            metric_id = pin.get("metric_id") or getattr(child, "metric_id", None)
            if child is None or getattr(child, "metric_id", metric_id) != metric_id:
                raise Invalid(Msg("组成指标 {metric} 的锁定版本不存在或不匹配", metric=pin["metric_code"]))
            component = session.get(Metric, metric_id)
            if component is None:
                raise Invalid(Msg("组成指标 {metric} 不存在", metric=pin.get("metric_name") or pin["metric_code"]))
            depth = max(depth, visit(component, child, (*ancestors, metric.id)))
        return depth

    depth = visit(root, version, ())
    return DerivedExpansion(nodes=list(nodes.values()), leaves=list(leaves.values()), depth=depth)


def evaluate_tree(session: Any, version: Any, leaf_value: Callable[[Any], Decimal | None]) -> Decimal | None:
    """逐层求值：基础版本取 leaf_value(version)；派生版本用 evaluate(expression, {组成编码: 子树值})。
    任一组成缺失或除数为 0 时为空（与 evaluate 一致）；组成版本按 components 锁定的 version_id 读取。"""
    from avelis.models import MetricVersion

    if version.kind != "derived":
        return leaf_value(version)
    values = {}
    for pin in version.components or []:
        child = session.get(MetricVersion, pin["version_id"])
        if child is None:
            return None
        values[pin["metric_code"]] = evaluate_tree(session, child, leaf_value)
    return evaluate(version.expression, values)


def linear(formula: str) -> bool:
    """只有指标名、加减和取负组成的公式才保持跨成员可加性。"""
    try:
        tree = ast.parse(formula.strip(), mode="eval")
    except SyntaxError:
        return False
    allowed = (ast.Expression, ast.Name, ast.Load, ast.BinOp, ast.Add, ast.Sub, ast.UnaryOp, ast.USub)
    return all(isinstance(node, allowed) for node in ast.walk(tree))


def parse_formula(formula: str) -> list[str]:
    """校验公式并返回引用的指标编码（按首次出现顺序）。"""
    text = (formula or "").strip()
    if not text:
        raise Invalid("派生指标需要公式，例如 metric_a / metric_b")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise Invalid(Msg("公式无法解析：{text}", text=text)) from exc
    codes: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if node.id not in codes:
                codes.append(node.id)
        elif isinstance(node, ast.BinOp):
            if type(node.op) not in _OPS:
                raise Invalid(Msg("公式只允许加减乘除：{text}", text=text))
        elif isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, ast.USub):
                raise Invalid(Msg("公式只允许取负这一种一元运算：{text}", text=text))
        elif isinstance(node, ast.Constant):
            if not isinstance(node.value, (int, float)) or isinstance(node.value, bool):
                raise Invalid(Msg("公式中的常量只能是数字：{text}", text=text))
        elif not isinstance(node, (ast.Expression, ast.Load, *_OPS, ast.USub)):
            raise Invalid(Msg("公式包含不支持的语法 {syntax}：{text}", syntax=type(node).__name__, text=text))
    if not codes:
        raise Invalid("公式至少要引用一个指标")
    if len(codes) > MAX_COMPONENTS:
        raise Invalid(Msg("一个派生指标最多引用 {limit} 个指标", limit=MAX_COMPONENTS))
    return codes


def significant12(value: Decimal) -> Decimal:
    """保留 12 位有效数字且不舍入整数位，至少保留 4 位小数。"""
    places = max(4, 11 - value.adjusted()) if value else 4
    with localcontext() as context:
        context.prec = max(context.prec, value.adjusted() + places + 2)
        rounded = value.quantize(Decimal(1).scaleb(-places))
    integer, fraction = format(rounded, "f").split(".")
    return Decimal(f"{integer}.{fraction.rstrip('0').ljust(4, '0')}")


def evaluate(formula: str, values: dict[str, Any]) -> Decimal | None:
    """按公式计算；任一引用值缺失、除数为 0 时返回 None。"""
    tree = ast.parse(formula.strip(), mode="eval")

    def ev(node: ast.AST) -> Decimal | None:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Name):
            v = values.get(node.id)
            return None if v is None else Decimal(str(v))
        if isinstance(node, ast.Constant):
            return Decimal(str(node.value))
        if isinstance(node, ast.UnaryOp):
            inner = ev(node.operand)
            return None if inner is None else -inner
        if isinstance(node, ast.BinOp):
            left, right = ev(node.left), ev(node.right)
            if left is None or right is None:
                return None
            op = type(node.op)
            try:
                if op is ast.Add:
                    return left + right
                if op is ast.Sub:
                    return left - right
                if op is ast.Mult:
                    return left * right
                if right == 0:
                    return None
                return left / right
            except (DivisionByZero, InvalidOperation):
                return None
        raise Invalid(Msg("公式包含不支持的语法 {syntax}", syntax=type(node).__name__))

    result = ev(tree)
    return None if result is None else significant12(result)
