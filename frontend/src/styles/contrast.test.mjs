// Run: node src/styles/contrast.test.mjs（在 frontend/ 下，pnpm test 会带上）。
// 设计令牌对比度门禁（WCAG 2.2 AA），完全由 design/tokens.json 驱动，不再去匹配某个 CSS 文件里的原文：
// 1. 文字色在全部底色上 ≥4.5:1；图标、焦点环、输入框描边、分区与图表色等非文字元素 ≥3:1（1.4.11）；
// 2. 淡底（accent-subtle 等）叠到各级底色上后，文字仍 ≥4.5:1；
// 3. 实底控件：钴蓝实底、危险实底上的白字 ≥4.5:1，开关圆点 ≥3:1；
// 4. 墨色三档拉得开（正文 ≥12、次要 ≥6、说明 4.5–7.5 且比次要低一档）；
// 5. 表面层级：深色主题没有纯黑，画布 → 卡面 → 浮起每级 L* 至少差一档；
// 6. 图表：分类色相邻两色在正常视觉与红绿色弱（Machado 2009）下都可区分，顺序色阶亮度单调；
// 7. tokens.css / tw-theme.css 与 tokens.json 一致（改了令牌要跑 pnpm gen:tokens）。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (path) => readFileSync(new URL(path, import.meta.url), "utf8");
const tokens = JSON.parse(read("../../design/tokens.json"));
const themes = tokens.color.themes.map((t) => t.id);

// --- 颜色数学 --------------------------------------------------------------------------------------
const hex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
const parseColor = (val) => {
  if (/^#[0-9a-f]{6}$/i.test(val)) return { rgb: hex(val), alpha: 1 };
  if (/^#[0-9a-f]{8}$/i.test(val)) return { rgb: hex(val.slice(0, 7)), alpha: parseInt(val.slice(7, 9), 16) / 255 };
  const m = val.match(/^rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)(?:\s*,\s*([\d.]+))?\s*\)$/i);
  if (m) return { rgb: [Number(m[1]), Number(m[2]), Number(m[3])], alpha: m[4] == null ? 1 : Number(m[4]) };
  throw new Error(`颜色令牌只支持 #rrggbb / #rrggbbaa / rgba()：${val}`);
};
const mix = (a, b, share) => a.map((v, i) => v * share + b[i] * (1 - share));
const over = (fg, bgRgb) => (fg.alpha >= 1 ? fg.rgb : mix(fg.rgb, bgRgb, fg.alpha));
const lin = (v) => { const c = v / 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
const lum = (c) => c.map(lin).reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);
const contrast = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
const lstar = (c) => { const y = lum(c); return y > 216 / 24389 ? 116 * Math.cbrt(y) - 16 : (24389 / 27) * y; };
const oklab = (linRgb) => {
  const [r, g, b] = linRgb;
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
};
// Machado, Oliveira & Fernandes (2009)，严重度 1.0，作用在线性 RGB 上
const CVD = {
  deuteranopia: [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.01182, 0.04294, 0.968881]],
  protanopia: [[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]],
};
const simulate = (rgb, matrix) => {
  const l = rgb.map(lin);
  return matrix.map((row) => Math.min(1, Math.max(0, row[0] * l[0] + row[1] * l[1] + row[2] * l[2])));
};
const deltaE = (a, b, matrix) => {
  const [p, q] = [a, b].map((c) => oklab(matrix ? simulate(c, matrix) : c.map(lin)));
  return Math.hypot(p[0] - q[0], p[1] - q[1], p[2] - q[2]);
};

// --- 令牌读取 --------------------------------------------------------------------------------------
const palette = (theme) => Object.fromEntries(tokens.color.tokens.map((t) => [t.name, typeof t.value === "object" ? t.value[theme] : t.value]));
const errors = [];
const check = (ok, message) => { if (!ok) errors.push(message); };
const need = (theme, label, fg, bg, min) => {
  const ratio = contrast(fg, bg);
  check(ratio >= min, `${theme} 主题 ${label} 对比度 ${ratio.toFixed(2)}:1 < ${min}:1`);
};

const SURFACES = ["bg-canvas", "bg-sidebar", "bg-base", "bg-surface", "bg-raised", "bg-overlay", "bg-active", "bg-field", "bg-seg-thumb"];
const TEXT = ["text-primary", "text-secondary", "text-tertiary", "accent", "accent-text", "signal", "flow", "ok", "warn", "danger",
  "mod-collect-text", "mod-ask-text", "mod-lineage-text", "mod-catalog-text", "mod-change-text"];
const UI = ["focus-ring", "mod-collect", "mod-ask", "mod-lineage", "mod-catalog", "mod-change",
  "domain-violet", "domain-teal", "domain-sky", "domain-rose", "domain-lime", "domain-sand"];
const VIZ = ["viz-1", "viz-2", "viz-3", "viz-4", "viz-5", "viz-6", "viz-7", "viz-8", "viz-neutral", "viz-div-neg", "viz-div-pos"];
const SUBTLE = [
  ["accent-subtle", ["accent-text", "accent"]], ["signal-subtle", ["signal", "flow"]], ["ok-subtle", ["ok"]], ["warn-subtle", ["warn"]],
  ["danger-subtle", ["danger"]], ["mod-collect-subtle", ["mod-collect-text"]], ["mod-ask-subtle", ["mod-ask-text"]],
  ["mod-lineage-subtle", ["mod-lineage-text"]], ["mod-catalog-subtle", ["mod-catalog-text"]], ["mod-change-subtle", ["mod-change-text"]],
];
const COMPOSITE_BASES = ["bg-canvas", "bg-sidebar", "bg-base", "bg-surface", "bg-raised", "bg-overlay", "bg-active"];

for (const theme of themes) {
  const raw = palette(theme);
  const c = (name) => {
    assert.ok(raw[name] !== undefined, `${theme} 主题缺少令牌 ${name}`);
    return parseColor(raw[name]);
  };
  const solid = (name) => c(name).rgb;

  // 1. 文字与非文字元素
  for (const s of SURFACES) {
    for (const fg of TEXT) need(theme, `${fg} on ${s}`, solid(fg), solid(s), 4.5);
    for (const fg of UI) need(theme, `${fg} on ${s}`, solid(fg), solid(s), 3);
  }
  for (const s of ["bg-surface", "bg-raised", "bg-overlay"]) for (const fg of VIZ) need(theme, `${fg} on ${s}`, solid(fg), solid(s), 3);
  for (const s of ["bg-field", "bg-surface", "bg-base"]) need(theme, `line-input on ${s}`, solid("line-input"), solid(s), 3);

  // 2. 淡底叠加
  for (const [bg, fgs] of SUBTLE) {
    for (const base of COMPOSITE_BASES) {
      const comp = over(c(bg), solid(base));
      for (const fg of ["text-primary", "text-secondary", "text-tertiary", ...fgs]) need(theme, `${fg} on ${bg}@${base}`, solid(fg), comp, 4.5);
    }
  }

  // 3. 实底控件
  for (const bg of ["accent-solid", "accent-solid-hover", "brand-gradient"]) need(theme, `text-on-primary on ${bg}`, solid("text-on-primary"), solid(bg), 4.5);
  for (const bg of ["danger-solid", "danger-solid-hover"]) need(theme, `text-on-accent on ${bg}`, solid("text-on-accent"), solid(bg), 4.5);
  need(theme, "开关圆点 text-on-accent on accent-solid", solid("text-on-accent"), solid("accent-solid"), 3);
  for (const s of ["bg-surface", "bg-base"]) need(theme, `accent-solid（按钮轮廓）on ${s}`, solid("accent-solid"), solid(s), 3);
  // 登录按钮禁用态（login.css：品牌色与浮起/卡面底的实混，次级文字）
  const disabled = theme === "light" ? mix(solid("brand-gradient"), solid("bg-raised"), 0.10) : mix(solid("brand-gradient"), solid("bg-surface"), 0.22);
  need(theme, "text-secondary on 登录按钮禁用态", solid("text-secondary"), disabled, 4.5);

  // 4. 墨色三档
  const surface = solid("bg-surface");
  const [p, s2, t3] = ["text-primary", "text-secondary", "text-tertiary"].map((n) => contrast(solid(n), surface));
  check(p >= 12, `${theme} 主题 text-primary 只有 ${p.toFixed(2)}:1，正文要 ≥12:1`);
  check(s2 >= 6, `${theme} 主题 text-secondary 只有 ${s2.toFixed(2)}:1，次要文字要 ≥6:1`);
  check(t3 >= 4.5 && t3 <= 7.5, `${theme} 主题 text-tertiary 为 ${t3.toFixed(2)}:1，说明文字应在 4.5–7.5:1`);
  check(s2 / t3 >= 1.2, `${theme} 主题次要与说明文字拉不开（${s2.toFixed(2)} vs ${t3.toFixed(2)}）`);

  // 5. 表面层级
  for (const name of SURFACES) check(raw[name].toLowerCase() !== "#000000", `${theme} 主题 ${name} 不能是纯黑`);
  const L = (n) => lstar(solid(n));
  if (theme === "dark") {
    check(L("bg-surface") - L("bg-canvas") >= 3, `深色主题卡面与画布 L* 只差 ${(L("bg-surface") - L("bg-canvas")).toFixed(1)}`);
    check(L("bg-raised") - L("bg-surface") >= 2.5, `深色主题浮起与卡面 L* 只差 ${(L("bg-raised") - L("bg-surface")).toFixed(1)}`);
    check(L("bg-overlay") - L("bg-surface") >= 3, `深色主题浮层与卡面 L* 只差 ${(L("bg-overlay") - L("bg-surface")).toFixed(1)}`);
  } else {
    check(L("bg-surface") - L("bg-canvas") >= 3, `浅色主题卡面与画布 L* 只差 ${(L("bg-surface") - L("bg-canvas")).toFixed(1)}`);
    check(L("bg-surface") - L("bg-raised") >= 2.5, `浅色主题卡面与浮起 L* 只差 ${(L("bg-surface") - L("bg-raised")).toFixed(1)}`);
  }

  // 6. 图表色
  const cats = ["viz-1", "viz-2", "viz-3", "viz-4", "viz-5", "viz-6", "viz-7", "viz-8"].map(solid);
  for (let i = 0; i + 1 < cats.length; i += 1) {
    const normal = deltaE(cats[i], cats[i + 1]);
    check(normal >= 0.1, `${theme} 主题 viz-${i + 1} 与 viz-${i + 2} 太接近（ΔE_OK ${normal.toFixed(3)}）`);
    for (const [kind, matrix] of Object.entries(CVD)) {
      const d = deltaE(cats[i], cats[i + 1], matrix);
      check(d >= 0.04, `${theme} 主题 viz-${i + 1} 与 viz-${i + 2} 在 ${kind} 下难以区分（ΔE_OK ${d.toFixed(3)}）`);
    }
  }
  const seq = [1, 2, 3, 4, 5, 6].map((i) => lum(solid(`viz-seq-${i}`)));
  const down = seq.every((v, i) => i === 0 || v < seq[i - 1]);
  const up = seq.every((v, i) => i === 0 || v > seq[i - 1]);
  check(down || up, `${theme} 主题 viz-seq-1..6 亮度不单调`);
  const div = ["viz-div-neg", "viz-div-neg-soft", "viz-div-mid", "viz-div-pos-soft", "viz-div-pos"].map(solid);
  check(deltaE(div[0], div[4], CVD.deuteranopia) >= 0.1, `${theme} 主题发散色两端在色弱下难以区分`);
}

// 7. 生成文件与 tokens.json 一致
const css = read("./tokens.css");
const [darkBlock, lightBlock] = css.split(':root[data-theme="light"]');
for (const t of tokens.color.tokens) {
  const v = typeof t.value === "object" ? t.value : { dark: t.value, light: t.value };
  check(darkBlock.includes(`--${t.name}: ${v.dark};`), `tokens.css 的深色值与 tokens.json 不一致：--${t.name}（请运行 pnpm gen:tokens）`);
  check(lightBlock?.includes(`--${t.name}: ${v.light};`), `tokens.css 的浅色值与 tokens.json 不一致：--${t.name}（请运行 pnpm gen:tokens）`);
}
const tw = read("./tw-theme.css");
check(tw.includes("--color-*: initial;"), "tw-theme.css 必须清空 Tailwind 默认色板（--color-*: initial）");
check(tw.includes("--text-*: initial;"), "tw-theme.css 必须清空 Tailwind 默认字号（--text-*: initial）");
for (const t of tokens.radius.tokens) check(css.includes(`--${t.name}: ${t.value};`) && tw.includes(`--${t.name}: ${t.value};`), `圆角 --${t.name} 在 tokens.css 与 tw-theme.css 中必须同值`);

if (errors.length) {
  console.error(`contrast: ${errors.length} 项不通过`);
  for (const e of errors) console.error(`  ${e}`);
  process.exit(1);
}
console.log(`contrast: ok（${themes.length} 套主题 × ${tokens.color.tokens.length} 个颜色令牌）`);
