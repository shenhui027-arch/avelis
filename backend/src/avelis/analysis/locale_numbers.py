"""按当前语言展示数字，保留指标的业务单位。"""

from __future__ import annotations

import re
from decimal import Decimal, localcontext

from avelis.analysis.grounding import WAN, YI, compact, display
from avelis.i18n import current_locale, gettext


def number_style() -> str | None:
    """导出的数字体系：英文没有“万、亿”，英文导出一律按 K、M、B；中文导出按部署配置（返回 None）。"""
    return "intl" if current_locale() == "en" else None


def localized_number(text: str, unit: str = "") -> str:
    """只翻译系统数字后缀；数据集的业务单位与自由文字保留原样。
    英文导出时，已落地的“万、亿”文字（报告存档里的数值段）按 K、M、B 重新缩写：
    保留 2 位，原文少于 2 位小数（去过零）时照样去零，显式的 +、- 保留，例如
    61.06万元→610.60K元、2000万→20M、+19.60万元→+196.00K元；“个百分点”仍走译文（英文为 pp）。"""
    if unit and not text.endswith(unit):
        return text
    numeric = text.removesuffix(unit) if unit else text
    match = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)(个百分点|万|亿)", numeric)
    if not match:
        return text
    amount, suffix = match.groups()
    if suffix in ("万", "亿") and current_locale() == "en":
        scale = WAN if suffix == "万" else YI
        prefix = "+" if amount.startswith("+") else ""
        strip = len(amount.partition(".")[2]) < 2
        with localcontext() as context:
            context.prec = max(context.prec, len(amount) + scale.adjusted() + 2)
            return prefix + compact(Decimal(amount) * scale, 2, strip=strip, style="intl") + unit
    suffixes = {"个百分点": gettext("个百分点"), "万": gettext("万"), "亿": gettext("亿")}
    return amount + suffixes[suffix] + unit


def localized_display(
    value: Decimal, meta: dict, precision: int | None = None, direction: str | None = None, raw: str = ""
) -> str:
    """展示层按当前语言格式化数值：英文 K/M/B，中文按部署配置，再翻译系统数字后缀。"""
    text = display(value, meta, precision, direction, raw, style=number_style())
    return localized_number(text, meta.get("unit") or "")
