"""技能市场、版本化技能包与两级按需路由/加载。"""

from avelis.skills.loader import SkillLoader, extract_markdown_sections, slice_markdown_section, validate_reference_path
from avelis.skills.router import (
    RoutedSkill,
    SkillMeta,
    SkillRouteResult,
    SkillRoutingContext,
    build_routing_context,
    format_on_demand_guidance,
    is_skill_authorized,
    normalize_skill_meta,
    resolve_user_domain_scope,
    route_skills,
)

__all__ = [
    "RoutedSkill",
    "SkillLoader",
    "SkillMeta",
    "SkillRouteResult",
    "SkillRoutingContext",
    "build_routing_context",
    "extract_markdown_sections",
    "format_on_demand_guidance",
    "is_skill_authorized",
    "normalize_skill_meta",
    "resolve_user_domain_scope",
    "route_skills",
    "slice_markdown_section",
    "validate_reference_path",
]
