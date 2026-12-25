"""Single-source compiler for `shared/genui/catalog.v2.json`.

Generates:
  - `backend/src/avelis/analysis/genui_catalog_generated.py`
  - `frontend/src/genui/catalog.generated.ts`

Usage:
  uv run python scripts/gen_genui_catalog.py          # write generated artifacts
  uv run python scripts/gen_genui_catalog.py --check  # verify zero drift (exit 1 on mismatch)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SOURCE_JSON = ROOT / "shared" / "genui" / "catalog.v2.json"
PY_OUT = ROOT / "backend" / "src" / "avelis" / "analysis" / "genui_catalog_generated.py"
TS_OUT = ROOT / "frontend" / "src" / "genui" / "catalog.generated.ts"


def _load_catalog() -> dict[str, Any]:
    return json.loads(SOURCE_JSON.read_text(encoding="utf-8"))


def _render_python(catalog: dict[str, Any]) -> str:
    components = catalog["components"]
    layout = [c["name"] for c in components if c["category"] == "layout"]
    data = [c["name"] for c in components if c["category"] == "data"]
    interactive = [c["name"] for c in components if c["category"] == "interactive"]
    all_names = [c["name"] for c in components]
    limits = catalog["limits"]

    literal_lines = "\n".join(f'    "{name}",' for name in all_names)
    layout_lines = "\n".join(f'        "{name}",' for name in layout)
    data_lines = "\n".join(f'        "{name}",' for name in data)
    inter_lines = "\n".join(f'        "{name}",' for name in interactive)
    forbidden_lines = "\n".join(f'        "{k}",' for k in catalog["forbiddenInlineDataKeys"])
    action_lines = "\n".join(f'        "{a}",' for a in catalog["allowedActions"])
    directive_lines = "\n".join(f'        "{d}",' for d in catalog["allowedDirectives"])

    meta_entries: list[str] = []
    for c in components:
        props_lines = "\n".join(f'            "{p}",' for p in c["props"])
        meta_entries.append(
            "    {\n"
            f'        "name": "{c["name"]}",\n'
            f'        "category": "{c["category"]}",\n'
            f'        "footprint": "{c["footprint"]}",\n'
            f'        "requires_dataset": {c["requiresDataset"]!r},\n'
            f'        "description": {json.dumps(c["description"], ensure_ascii=False)},\n'
            '        "props": (\n'
            f"{props_lines}\n"
            "        ),\n"
            "    },"
        )
    meta_block = "\n".join(meta_entries)

    return f'''"""Auto-generated from `shared/genui/catalog.v2.json` by `scripts/gen_genui_catalog.py`.
DO NOT EDIT MANUALLY. Run `uv run python scripts/gen_genui_catalog.py` to regenerate.
"""

from __future__ import annotations

from typing import Any, Literal

CATALOG_V2 = "{catalog["catalogId"]}"
CATALOG_V2_VERSION = "{catalog["version"]}"

MAX_SURFACE_DATASETS = {int(limits["maxDatasets"])}
MAX_SURFACE_NODES = {int(limits["maxNodes"])}
MAX_SURFACE_DEPTH = {int(limits["maxDepth"])}
MAX_EXPR_LENGTH = {int(limits["maxExprLength"])}
MAX_PARSE_DEPTH = {int(limits["maxParseDepth"])}

V2_LAYOUT_COMPONENTS: frozenset[str] = frozenset(
    {{
{layout_lines}
    }}
)

V2_DATA_COMPONENTS: frozenset[str] = frozenset(
    {{
{data_lines}
    }}
)

V2_INTERACTIVE_COMPONENTS: frozenset[str] = frozenset(
    {{
{inter_lines}
    }}
)

V2_ALL_COMPONENTS: frozenset[str] = V2_LAYOUT_COMPONENTS | V2_DATA_COMPONENTS | V2_INTERACTIVE_COMPONENTS

V2ComponentName = Literal[
{literal_lines}
]

ALLOWED_A2UI_ACTIONS: frozenset[str] = frozenset(
    {{
{action_lines}
    }}
)

ALLOWED_DIRECTIVES: frozenset[str] = frozenset(
    {{
{directive_lines}
    }}
)

FORBIDDEN_INLINE_DATA_KEYS: frozenset[str] = frozenset(
    {{
{forbidden_lines}
    }}
)

CATALOG_COMPONENTS: tuple[dict[str, Any], ...] = (
{meta_block}
)


def render_catalog_prompt(*, categories: set[str] | None = None, include_directives: bool = True) -> str:
    """Render a compact, deterministic LLM prompt fragment describing governed `avelis:ui:v2` components."""
    lines = [
        f"可用受治理界面组件（Catalog: {{CATALOG_V2}} v{{CATALOG_V2_VERSION}}，共 {{len(CATALOG_COMPONENTS)}} 个）：",
        f"- 硬约束：最多绑定 {{MAX_SURFACE_DATASETS}} 个数据集（Dn）、最多 {{MAX_SURFACE_NODES}} 个节点、"
        f"最大深度 {{MAX_SURFACE_DEPTH}}；严禁在数据组件中手填业务数值。",
    ]
    for cat_key, cat_title in (
        ("layout", "布局与叙述"),
        ("data", "受治理数据与结构图（必须绑定 dataset）"),
        ("interactive", "受治理交互控件"),
    ):
        if categories is not None and cat_key not in categories:
            continue
        entries = [c for c in CATALOG_COMPONENTS if c["category"] == cat_key]
        if not entries:
            continue
        lines.append(f"### {{cat_title}}")
        for c in entries:
            props_str = "/".join(c["props"])
            lines.append(f"- {{c['name']}} [{{c['footprint']}}] ({{props_str}})：{{c['description']}}")
    if include_directives:
        dirs = ", ".join(sorted(ALLOWED_DIRECTIVES))
        lines.append(f"- 支持声明式响应式指令：{{dirs}}（均通过 bind_path 读写画布状态，不可加指标禁止客户端聚合）。")
    return "\\n".join(lines)
'''


def _render_typescript(catalog: dict[str, Any]) -> str:
    components = catalog["components"]
    all_names = [c["name"] for c in components]
    layout = [c["name"] for c in components if c["category"] == "layout"]
    data = [c["name"] for c in components if c["category"] == "data"]
    interactive = [c["name"] for c in components if c["category"] == "interactive"]
    limits = catalog["limits"]

    union_lines = "\n".join(f'  | "{name}"' for name in all_names)
    footprint_map = "\n".join(f'  {c["name"]}: "{c["footprint"]}",' for c in components)
    meta_rows = "\n".join(
        "  {\n"
        f'    name: "{c["name"]}",\n'
        f'    category: "{c["category"]}",\n'
        f'    footprint: "{c["footprint"]}",\n'
        f"    requiresDataset: {'true' if c['requiresDataset'] else 'false'},\n"
        f"    props: {json.dumps(c['props'], ensure_ascii=False)},\n"
        "  },"
        for c in components
    )

    return f"""// Auto-generated from `shared/genui/catalog.v2.json` by `scripts/gen_genui_catalog.py`.
// DO NOT EDIT MANUALLY. Run `uv run python scripts/gen_genui_catalog.py` to regenerate.

export const CATALOG_V2_ID = "{catalog["catalogId"]}" as const;
export const CATALOG_V2_VERSION = "{catalog["version"]}" as const;

export const CATALOG_V2_LIMITS = {{
  maxDatasets: {int(limits["maxDatasets"])},
  maxNodes: {int(limits["maxNodes"])},
  maxDepth: {int(limits["maxDepth"])},
  maxExprLength: {int(limits["maxExprLength"])},
  maxParseDepth: {int(limits["maxParseDepth"])},
}} as const;

export type V2ComponentName =
{union_lines};

export type V2ComponentCategory = "layout" | "data" | "interactive";
export type V2DefaultFootprint = "compact" | "smallPlot" | "plot" | "stack";

export const V2_LAYOUT_COMPONENTS: ReadonlySet<string> = new Set({json.dumps(layout, ensure_ascii=False)});
export const V2_DATA_COMPONENTS: ReadonlySet<string> = new Set({json.dumps(data, ensure_ascii=False)});
export const V2_INTERACTIVE_COMPONENTS: ReadonlySet<string> = new Set({json.dumps(interactive, ensure_ascii=False)});
export const V2_ALL_COMPONENTS: ReadonlySet<string> = new Set({json.dumps(all_names, ensure_ascii=False)});

export const ALLOWED_DIRECTIVES: ReadonlySet<string> = new Set(
  {json.dumps(catalog["allowedDirectives"], ensure_ascii=False)},
);

export const FORBIDDEN_INLINE_DATA_KEYS: ReadonlySet<string> = new Set(
  {json.dumps(catalog["forbiddenInlineDataKeys"], ensure_ascii=False)},
);

export const COMPONENT_DEFAULT_FOOTPRINT: Readonly<Record<V2ComponentName, V2DefaultFootprint>> = {{
{footprint_map}
}};

export interface CatalogComponentMeta {{
  name: V2ComponentName;
  category: V2ComponentCategory;
  footprint: V2DefaultFootprint;
  requiresDataset: boolean;
  props: readonly string[];
}}

export const CATALOG_V2_COMPONENTS: readonly CatalogComponentMeta[] = [
{meta_rows}
];
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compile shared/genui/catalog.v2.json to Python and TypeScript.")
    parser.add_argument("--check", action="store_true", help="Exit non-zero if generated files are out of date.")
    args = parser.parse_args(argv)

    catalog = _load_catalog()
    py_content = _render_python(catalog)
    ts_content = _render_typescript(catalog)

    if args.check:
        stale: list[str] = []
        if not PY_OUT.exists() or PY_OUT.read_text(encoding="utf-8") != py_content:
            stale.append(str(PY_OUT.relative_to(ROOT)))
        if not TS_OUT.exists() or TS_OUT.read_text(encoding="utf-8") != ts_content:
            stale.append(str(TS_OUT.relative_to(ROOT)))
        if stale:
            print(f"GenUI catalog drift detected: {', '.join(stale)}", file=sys.stderr)
            return 1
        print(f"GenUI catalog in sync ({len(catalog['components'])} components).")
        return 0

    PY_OUT.write_text(py_content, encoding="utf-8", newline="\n")
    TS_OUT.write_text(ts_content, encoding="utf-8", newline="\n")
    print(
        f"Generated {PY_OUT.relative_to(ROOT)} and {TS_OUT.relative_to(ROOT)} "
        f"({len(catalog['components'])} components)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
