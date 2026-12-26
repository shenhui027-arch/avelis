"""Frontend subprocess runner, Vite SSR module evaluator, and CSS/WCAG contrast utilities."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
FRONTEND_DIR = REPO_ROOT / "frontend"
DOCS_DIR = REPO_ROOT / "docs"


def _resolve_bin(name: str) -> str:
    candidates = [name]
    if os.name == "nt":
        candidates = [f"{name}.cmd", f"{name}.exe", name]
    for candidate in candidates:
        found = shutil.which(candidate)
        if found:
            return found
    raise RuntimeError(f"Required executable '{name}' not found on PATH")


def run_pnpm(*args: str, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    pnpm_bin = _resolve_bin("pnpm")
    return subprocess.run(
        [pnpm_bin, "--dir", str(FRONTEND_DIR), *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def run_node(script_rel: str, *args: str, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    node_bin = _resolve_bin("node")
    return subprocess.run(
        [node_bin, script_rel, *args],
        cwd=str(FRONTEND_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def run_vite_ssr(script_body: str, *, lang: str = "zh-CN", timeout: int = 60) -> Any:
    """Execute an ESM snippet inside Vite's SSR loader in frontend/ and return parsed JSON stdout."""
    node_bin = _resolve_bin("node")
    prelude = f"""
import {{ createServer }} from "./node_modules/vite/dist/node/index.js";
import {{ createRequire }} from "node:module";
const require = createRequire(import.meta.url);
const React = require("react");
const {{ renderToStaticMarkup }} = require("react-dom/server");
const {{ QueryClient, QueryClientProvider }} = await import("@tanstack/react-query");
const {{ MemoryRouter }} = await import("react-router");

function setupBrowserGlobals(lang) {{
  const makeStorage = (initial = []) => {{
    const store = new Map(initial);
    return {{
      getItem: (k) => store.get(k) ?? null,
      setItem: (k, v) => store.set(k, String(v)),
      removeItem: (k) => store.delete(k),
      clear: () => store.clear(),
    }};
  }};
  const storage = makeStorage([["avelis.lang", lang]]);
  const sessionStore = makeStorage();
  const media = {{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }};
  Object.assign(globalThis, {{
    localStorage: storage,
    sessionStorage: sessionStore,
    document: {{
      documentElement: {{ lang: "", dataset: {{}} }},
      cookie: "",
      title: "",
      addEventListener() {{}},
      removeEventListener() {{}},
      querySelector() {{ return null; }},
      querySelectorAll() {{ return []; }},
    }},
    window: {{
      localStorage: storage,
      sessionStorage: sessionStore,
      matchMedia: () => media,
      addEventListener() {{}},
      removeEventListener() {{}},
      location: {{ search: "", hash: "", pathname: "/", href: "http://localhost/", reload() {{}}, replace() {{}} }},
    }},
  }});
  Object.defineProperty(globalThis, "navigator", {{
    value: {{ language: lang, languages: [lang], clipboard: {{ writeText: async () => undefined }} }},
    configurable: true,
  }});
}}

setupBrowserGlobals({json.dumps(lang)});
const server = await createServer({{
  root: process.cwd(),
  logLevel: "error",
  appType: "custom",
  server: {{ middlewareMode: true, hmr: false }},
  ssr: {{ external: ["react", "react-dom", "@tanstack/react-query", "react-router"] }},
}});
try {{
  {script_body}
}} finally {{
  await server.close();
}}
"""
    proc = subprocess.run(
        [node_bin, "--input-type=module", "-e", prelude],
        cwd=str(FRONTEND_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"Vite SSR script failed (exit={proc.returncode}):\n{proc.stderr}\n{proc.stdout}")
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    return json.loads(lines[-1]) if lines else None


def parse_hex_color(hex_str: str) -> tuple[int, int, int]:
    cleaned = hex_str.strip().lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(c * 2 for c in cleaned)
    return int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    def _lin(c: int) -> float:
        v = c / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (_lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(fg: tuple[int, int, int], bg: tuple[int, int, int]) -> float:
    l1 = relative_luminance(fg)
    l2 = relative_luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def blend_rgb(
    fg: tuple[int, int, int],
    bg: tuple[int, int, int],
    alpha: float,
) -> tuple[int, int, int]:
    return (
        round(fg[0] * alpha + bg[0] * (1.0 - alpha)),
        round(fg[1] * alpha + bg[1] * (1.0 - alpha)),
        round(fg[2] * alpha + bg[2] * (1.0 - alpha)),
    )


def parse_css_color(value: str, base_bg: tuple[int, int, int] = (255, 255, 255)) -> tuple[int, int, int] | None:
    value = value.strip()
    if value.startswith("#") and len(value) in (4, 7):
        return parse_hex_color(value)
    m = re.match(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([0-9.]+))?\s*\)", value, re.IGNORECASE)
    if m:
        rgb = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        alpha = float(m.group(4)) if m.group(4) is not None else 1.0
        return blend_rgb(rgb, base_bg, alpha)
    return None
