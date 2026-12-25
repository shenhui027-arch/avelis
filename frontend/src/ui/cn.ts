import { extendTailwindMerge } from "tailwind-merge";

// 与 src/styles/tw-theme.css 保持一致：自定义令牌必须注册，否则 text-body（字号）和 text-fg（颜色）会被误判为同组冲突。
const COLORS = [
  "transparent", "current",
  "canvas", "sidebar", "base", "surface", "raised", "overlay", "active", "field", "scrim", "seg-thumb",
  "line-subtle", "line", "line-strong", "line-input",
  "fg", "fg-secondary", "fg-tertiary", "fg-disabled", "on-accent", "on-primary",
  "accent", "accent-hover", "accent-subtle", "accent-text", "accent-solid", "accent-solid-hover", "focus",
  "ok", "ok-subtle", "warn", "warn-subtle", "danger", "danger-subtle", "danger-solid", "danger-solid-hover",
  "domain-violet", "domain-teal", "domain-sky", "domain-rose", "domain-lime", "domain-sand",
  "viz-1", "viz-2", "viz-3", "viz-4", "viz-5", "viz-6", "viz-7", "viz-8",
  "viz-neutral", "viz-grid", "viz-axis",
  "viz-seq-1", "viz-seq-2", "viz-seq-3", "viz-seq-4", "viz-seq-5", "viz-seq-6",
  "viz-div-neg", "viz-div-neg-soft", "viz-div-mid", "viz-div-pos-soft", "viz-div-pos",
];

const TEXT_SIZES = [
  "display", "figure", "title-lg", "title-md", "heading", "title", "reading",
  "body", "body-strong", "body-compact", "body-compact-strong",
  "caption", "caption-strong", "micro", "mono", "mono-strong", "num", "mono-micro",
];

export const twMerge = extendTailwindMerge({
  extend: {
    theme: {
      color: COLORS,
      text: TEXT_SIZES,
      font: ["ui", "code"],
      "font-weight": ["regular", "medium", "semibold"],
      radius: ["xs", "sm", "md", "lg", "xl", "full"],
      shadow: ["card", "float", "modal", "ring"],
      breakpoint: ["tablet", "desktop", "wide"],
    },
  },
});

export type ClassValue = string | number | null | false | undefined | ClassValue[];

function flatten(input: ClassValue[], out: string[]) {
  for (const v of input) {
    if (!v && v !== 0) continue;
    if (Array.isArray(v)) flatten(v, out);
    else out.push(String(v));
  }
  return out;
}

/** 合并类名：后写的覆盖先写的（按 Tailwind 语义去重）。 */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(flatten(inputs, []).join(" "));
}

/** 极简 variant 工具：cva 风格，按 props 选类名。 */
export function variants<V extends Record<string, Record<string, string>>>(
  base: string,
  table: V,
  defaults: { [K in keyof V]: keyof V[K] },
) {
  return (props: { [K in keyof V]?: keyof V[K] | null } = {}, ...extra: ClassValue[]) =>
    cn(
      base,
      ...(Object.keys(table) as (keyof V)[]).map((k) => table[k][String(props[k] ?? defaults[k])]),
      ...extra,
    );
}

/** 焦点环：所有可交互元素统一使用。 */
export const focusRing = "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus";
