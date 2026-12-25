// 由设计系统 Avelis UI 的 design/tokens.json 生成两份 CSS（深色为默认主题，浅色用 [data-theme="light"]）：
// 1. src/styles/tokens.css：全部令牌的 CSS 变量（旧样式与新组件共用）；
// 2. src/styles/tw-theme.css：Tailwind v4 的 @theme 映射。清空 Tailwind 默认色板与字号（--color-*: initial），
//    只注册 Avelis 语义令牌，工具类直接引用 tokens.css 的变量，所以切主题不需要重新生成。
import { readFileSync, writeFileSync } from "node:fs";

const tokens = JSON.parse(readFileSync(new URL("../design/tokens.json", import.meta.url), "utf8"));
const [primary, ...others] = tokens.color.themes.map((t) => t.id);
const value = (v, theme) => (typeof v === "object" ? v[theme] ?? v[primary] : v);
const lines = (theme) => {
  const out = [];
  for (const t of tokens.color.tokens) out.push(`  --${t.name}: ${value(t.value, theme)};`);
  for (const t of tokens.shadow?.tokens ?? []) out.push(`  --${t.name}: ${value(t.value, theme)};`);
  return out;
};
const base = [];
const { "sans-hant": sansHant, ...families } = tokens.type.families;
for (const [name, stack] of Object.entries(families)) base.push(`  --font-${name}: ${stack};`);
// 排版：每个样式生成 font 简写变量（--type-<name>），页面与组件用它而不是手写字号
const styles = tokens.type.groups.flatMap((group) => group.styles.map((st) => ({ ...st, family: group.family })));
for (const st of styles) {
  base.push(`  --type-${st.name}: ${st.fontWeight} ${st.fontSize}/${st.lineHeight} var(--font-${st.family});`);
  // 只需改字号、沿用继承的字重与字族时用 --fs-<name>
  base.push(`  --fs-${st.name}: ${st.fontSize};`);
}
for (const family of ["spacing", "radius", "size"]) {
  for (const t of tokens[family]?.tokens ?? []) base.push(`  --${t.name}: ${t.value};`);
}
const header = (what) => `/* ${tokens.name} v${tokens.version} — ${what}; generated from design/tokens.json by scripts/gen-tokens.mjs; do not edit */`;
const density = Object.entries(tokens.density ?? {}).map(([id, vars]) =>
  `:root[data-density="${id}"] {\n${Object.entries(vars).map(([k, v]) => `  --${k}: ${v};`).join("\n")}\n}`);
const css = [
  header("CSS variables"),
  `:root {\n  color-scheme: dark;\n${[...base, ...lines(primary)].join("\n")}\n}`,
  ...others.map((id) => `:root[data-theme="${id}"] {\n  color-scheme: ${id};\n${lines(id).join("\n")}\n}`),
  ...(sansHant ? [`/* 繁体界面用 Noto Sans TC 的字形 */\n:root:lang(zh-TW), :root:lang(zh-Hant) {\n  --font-sans: ${sansHant};\n}`] : []),
  ...density,
  "",
].join("\n\n");
writeFileSync(new URL("../src/styles/tokens.css", import.meta.url), css);

// --- Tailwind v4 主题 -----------------------------------------------------------------------------
// 颜色名与旧变量不同（--color-*），避免自引用；圆角名相同时取完全相同的字面值。
const colorNames = tokens.color.tokens.map((t) => t.name);
const alias = {
  "bg-canvas": "canvas", "bg-sidebar": "sidebar", "bg-base": "base", "bg-surface": "surface", "bg-raised": "raised",
  "bg-overlay": "overlay", "bg-active": "active", "bg-field": "field", "bg-scrim": "scrim", "bg-seg-thumb": "seg-thumb",
  "line-subtle": "line-subtle", "line-default": "line", "line-strong": "line-strong", "line-input": "line-input",
  "text-primary": "fg", "text-secondary": "fg-secondary", "text-tertiary": "fg-tertiary", "text-disabled": "fg-disabled",
  "text-on-accent": "on-accent", "text-on-primary": "on-primary", "focus-ring": "focus",
};
const skip = /^(mod-|hero-|brand-|grid-dot|edge-|signal|flow)/;
const tw = ["  --color-*: initial;", "  --color-transparent: transparent;", "  --color-current: currentColor;"];
for (const name of colorNames) {
  if (skip.test(name)) continue;
  tw.push(`  --color-${alias[name] ?? name}: var(--${name});`);
}
tw.push("  --font-*: initial;", "  --font-ui: var(--font-sans);", "  --font-code: var(--font-mono);");
tw.push("  --text-*: initial;");
for (const st of styles) {
  tw.push(`  --text-${st.name}: ${st.fontSize};`, `  --text-${st.name}--line-height: ${st.lineHeight};`, `  --text-${st.name}--font-weight: ${st.fontWeight};`);
}
tw.push("  --font-weight-*: initial;");
for (const [name, w] of Object.entries(tokens.type.weights ?? { regular: 400, medium: 500, semibold: 600 })) tw.push(`  --font-weight-${name}: ${w};`);
tw.push("  --radius-*: initial;");
for (const t of tokens.radius.tokens) tw.push(`  --${t.name}: ${t.value};`);
tw.push("  --shadow-*: initial;", "  --shadow-card: var(--shadow-glass);", "  --shadow-float: var(--shadow-overlay);",
  "  --shadow-modal: var(--shadow-dialog);", "  --shadow-ring: var(--shadow-glow);");
tw.push("  --breakpoint-*: initial;", "  --breakpoint-tablet: 768px;", "  --breakpoint-desktop: 1024px;", "  --breakpoint-wide: 1280px;");
const twCss = [
  header("Tailwind v4 theme"),
  `@theme inline {\n${tw.join("\n")}\n}`,
  "",
].join("\n\n");
writeFileSync(new URL("../src/styles/tw-theme.css", import.meta.url), twCss);
console.log("tokens.css + tw-theme.css written");
