"""Avelis 一稿多端企业触达：SurfaceV2 AST → 企业 IM 交互卡片 & 高保真 HTML 定时报告。"""

from __future__ import annotations

from avelis.delivery.card_compiler import (
    SUPPORTED_PLATFORMS,
    CompiledCard,
    Platform,
    build_safe_callback_url,
    compile_surface_card,
)
from avelis.delivery.report_renderer import (
    GRAPHITE_COBALT_TOKENS,
    render_surface_fragment,
    render_surface_html,
)

__all__ = [
    "GRAPHITE_COBALT_TOKENS",
    "SUPPORTED_PLATFORMS",
    "CompiledCard",
    "Platform",
    "build_safe_callback_url",
    "compile_surface_card",
    "render_surface_fragment",
    "render_surface_html",
]
