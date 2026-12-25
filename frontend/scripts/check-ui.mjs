// 界面控件与设计系统检查：node scripts/check-ui.mjs（在 frontend/ 下）。任一项不通过时退出码为 1。
// 1. 浏览器原生的弹出层由系统绘制，在 Avelis 主题里会变成白底或系统风格，所以源码里不允许出现：
//    - <select> / <datalist> / input list=…：下拉用 Select，带候选的输入用 SuggestInput；
//    - type="date|time|datetime-local|month|week"：日期用 DateInput / DateRange，时间用两个 Select；
//    - confirm() / alert() / prompt()：二次确认用 ConfirmDialog，提示用 Banner / Notice / Toast。
// 2. 设计系统（v6 石墨·钴靛）：
//    - 颜色只来自令牌：TS/TSX 与页面 CSS 里不写 hex / rgb()（tokens.css 由 tokens.json 生成；二维码等必须固定黑白的地方在下方白名单）；
//    - 不用 Tailwind 默认色板类名（bg-blue-500 …）、任意值颜色（bg-[#…]）与任意值字号（text-[13px]）；
//    - Radix 原语只在 src/ui/ 里封装，页面从 src/ui 引组件；lucide-react 只在 components/Icon.tsx 与 src/ui/ 里引用；
//    - 第三方样式表不在 TS/TSX 里 import（统一在 styles/index.css 按 vendor 层引入）；页面私有 CSS 要把内容包进 @layer legacy { … }，
//      否则未分层的样式会盖过整个层叠体系。
// 组件在 src/ui/ 与 src/components/controls.tsx，规则见 DESIGN.md 与 docs/development.md 的“界面控件”。
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const src = fileURLToPath(new URL("../src/", import.meta.url));
const rel = (p) => relative(src, p).replace(/\\/g, "/");

const PALETTE = "slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose";
const CODE_RULES = [
  [/<select\b/, "原生 <select>：改用 Select（src/ui 或 components/controls）"],
  [/<datalist\b|<input\b[^>]*\blist=/, "原生 datalist：改用 SuggestInput"],
  [/type=["'{`]*(date|time|datetime-local|month|week)["'`}]/, "原生日期/时间输入：改用 DateInput / DateRange（时间用两个 Select）"],
  [/(?<![\w.$])(window\.)?(confirm|alert|prompt)\(/, "浏览器原生对话框：改用 ConfirmDialog / Notice / Toast"],
  [new RegExp(`(?<![\\w-])(?:[a-z-]+:)*(?:bg|text|border|ring|outline|fill|stroke|from|via|to|divide|decoration|caret|accent|shadow|placeholder)-(?:${PALETTE})-\\d{2,3}\\b`),
    "Tailwind 默认色板类名：改用 Avelis 语义令牌（bg-surface、text-fg-secondary、border-line …）"],
  [/\b[a-z-]+-\[(?:#|rgb|hsl|oklch)/, "Tailwind 任意值颜色：改用令牌"],
  [/\btext-\[\d+(?:\.\d+)?(?:px|rem|em)\]/, "Tailwind 任意值字号：改用字号令牌（text-body、text-caption …）"],
  [/["'`]#[0-9a-fA-F]{3,8}\b|\brgba?\(\s*\d/, "写死的颜色值：改用 CSS 变量 / Tailwind 令牌类"],
];
const COLOR_ALLOW = new Set(["pages/account/SecurityPage.tsx"]); // 二维码必须是纯黑白
const IMPORT_RULES = [
  [/from\s+["']@radix-ui\//, (f) => f.startsWith("ui/"), "Radix 原语只在 src/ui/ 里封装：页面改用 src/ui 导出的组件"],
  [/from\s+["']lucide-react["']/, (f) => f.startsWith("ui/") || f === "components/Icon.tsx", "lucide-react 只在 components/Icon.tsx 与 src/ui/ 里引用：页面写 <Icon name=… />"],
];

function walk(path, out = []) {
  for (const name of readdirSync(path)) {
    const p = join(path, name);
    if (statSync(p).isDirectory()) walk(p, out);
    else out.push(p);
  }
  return out;
}

const errors = [];
const files = walk(src);
for (const file of files.filter((f) => /\.(tsx|ts)$/.test(f) && !f.endsWith(".d.ts"))) {
  const name = rel(file);
  const isTest = /\.test\.|chartFixtures/.test(name);
  readFileSync(file, "utf8").split(/\r?\n/).forEach((line, i) => {
    if (/^\s*(\/\/|\*|\/\*)/.test(line)) return; // 注释里提到不算
    const where = `${name}:${i + 1}`;
    CODE_RULES.forEach(([pattern, message], k) => {
      if (k === CODE_RULES.length - 1 && (COLOR_ALLOW.has(name) || isTest)) return;
      if (pattern.test(line)) errors.push(`${where}  ${message}`);
    });
    for (const [pattern, allowed, message] of IMPORT_RULES) if (pattern.test(line) && !allowed(name)) errors.push(`${where}  ${message}`);
    const css = line.match(/^\s*import\s+["']([^"']+\.css)["']/);
    if (css) {
      if (!css[1].startsWith(".")) errors.push(`${where}  第三方样式表 ${css[1]}：改到 styles/index.css 里按 vendor 层引入`);
      else if (!name.startsWith("main.tsx") || !css[1].endsWith("styles/index.css")) {
        const target = resolve(dirname(file), css[1]);
        const body = readFileSync(target, "utf8").replace(/^\s*(\/\*[\s\S]*?\*\/\s*)*/, "");
        if (!/^@layer (legacy|components) \{/.test(body)) errors.push(`${where}  ${css[1]} 没有包进 @layer legacy { … }，未分层的样式会盖过整个层叠体系`);
      }
    }
  });
}
// 页面与组件 CSS（不含生成的令牌文件）：颜色只用变量（v6 Wave 4 起已清空历史豁免基线）
const GENERATED = new Set(["styles/tokens.css", "styles/tw-theme.css"]);
const CSS_COLOR_BASELINE = new Set();
for (const file of files.filter((f) => f.endsWith(".css"))) {
  const name = rel(file);
  if (GENERATED.has(name) || CSS_COLOR_BASELINE.has(name)) continue;
  readFileSync(file, "utf8").split(/\r?\n/).forEach((line, i) => {
    if (/#[0-9a-fA-F]{3,8}\b(?![\w-])|\brgba?\(\s*\d/.test(line.replace(/\/\*.*?\*\//g, ""))) errors.push(`${name}:${i + 1}  写死的颜色值：改用 CSS 变量`);
  });
}

if (errors.length) {
  console.error(`界面控件与设计系统：${errors.length} 处不合规`);
  for (const e of errors) console.error(`  ${e}`);
  process.exit(1);
}
console.log("界面控件与设计系统：ok（无原生弹出层；颜色、字号、图标与 Radix 均经由设计系统）");
