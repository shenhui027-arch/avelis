// Run: node src/pages/dashboards/cardWindow.test.mjs (from frontend/).
// 回归 Issue #251：验证看板普通卡片底栏与放大查看抽屉均直接读取 API 返回的生效 out.window 渲染对比日期文案。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const ts = require("typescript");

const pageSource = readFileSync(new URL("./DashboardPage.tsx", import.meta.url), "utf8");

// 1. 提取并执行 DashboardPage.tsx 中的真实 windowText 实现
const fnMatch = pageSource.match(/function windowText\(w: unknown\): string \{[\s\S]*?\n\}/);
assert.ok(fnMatch, "DashboardPage.tsx must define windowText");

const wrapped = `
const t = (key: string, params?: Record<string, string>) =>
  key.replace(/\\{\\{(\\w+)\\}\\}/g, (_, k) => params?.[k] ?? "");
export ${fnMatch[0]}
`;
const js = ts.transpileModule(wrapped, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { windowText } = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));

// 2. 验证滚动按月对比生效窗口与无对比窗口文案
assert.equal(
  windowText({
    start: "2027-01-01",
    end: "2027-01-31",
    compare_start: "2026-12-01",
    compare_end: "2026-12-31",
  }),
  "2027-01-01 ~ 2027-01-31，对比 2026-12-01 ~ 2026-12-31",
);
assert.equal(
  windowText({ start: "2027-01-01", end: "2027-01-31" }),
  "2027-01-01 ~ 2027-01-31",
);
assert.equal(windowText(null), "");

// 3. 验证普通卡片底栏 (.av-dash-card__ft) 与展开抽屉 (.av-dash-expand) 均直接读取 API 的 out.window
const footerMatch = pageSource.match(/<footer className="av-dash-card__ft av-caption">[\s\S]*?<\/footer>/);
assert.ok(footerMatch, "CardView normal footer must exist");
assert.ok(footerMatch[0].includes("windowText(out.window)"), "Normal card footer must render windowText(out.window)");

const expandMatch = pageSource.match(/<div className="av-dash-expand">[\s\S]*?<\/div>\s*<\/Drawer>/);
assert.ok(expandMatch, "CardView expanded drawer must exist");
assert.ok(expandMatch[0].includes("windowText(out.window)"), "Expanded card drawer must render windowText(out.window)");

console.log("cardWindow: ok");
