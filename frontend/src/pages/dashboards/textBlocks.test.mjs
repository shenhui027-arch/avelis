// Run: node src/pages/dashboards/textBlocks.test.mjs (from frontend/).
// 看板文字卡片的轻量格式：标题、列表、分隔线、加粗与分段；只有一个标题或分隔线时是版面元素。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const ts = require("typescript");
const source = readFileSync(new URL("./textBlocks.ts", import.meta.url), "utf8");
const js = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const { inlines, textBlocks, bareBlock } = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));

assert.deepEqual(inlines("先看 **成交额** 再看*订单*"), [
  { text: "先看 ", strong: false }, { text: "成交额", strong: true }, { text: " 再看*订单*", strong: false }]);
assert.deepEqual(inlines(""), []);

const blocks = textBlocks("## 经营概览\n这张看板每天刷新。\n第二行\n\n- 成交额看趋势\n- **订单数**看结构\n---\n结尾");
assert.deepEqual(blocks.map((b) => b.type), ["heading", "paragraph", "list", "divider", "paragraph"]);
assert.equal(blocks[0].level, 2);
assert.equal(blocks[1].content[0].text, "这张看板每天刷新。\n第二行");
assert.equal(blocks[2].items.length, 2);
assert.equal(blocks[2].items[1][0].strong, true);

// 列表后紧跟普通行：列表结束、另起一段；段落后紧跟列表：段落先结束
assert.deepEqual(textBlocks("- a\nb").map((b) => b.type), ["list", "paragraph"]);
assert.deepEqual(textBlocks("a\n- b").map((b) => b.type), ["paragraph", "list"]);
// 井号后没有空格不是标题；CRLF 换行照常
assert.deepEqual(textBlocks("#标签").map((b) => b.type), ["paragraph"]);
assert.deepEqual(textBlocks("# 标题\r\n正文").map((b) => b.type), ["heading", "paragraph"]);

// 版面元素
assert.equal(bareBlock("## 小节标题")?.type, "heading");
assert.equal(bareBlock("---")?.type, "divider");
const section = bareBlock("## 标题\n\n说明 **重点**");
assert.equal(section?.type, "section");
assert.deepEqual(section.heading.content, [{ text: "标题", strong: false }]);
assert.deepEqual(section.note, [{ text: "说明 ", strong: false }, { text: "重点", strong: true }]);
assert.equal(bareBlock("## 标题\n正文")?.type, "section");
assert.equal(bareBlock("### 小标题\n正文"), null);
assert.equal(bareBlock("## 标题\n\n正文\n\n- 列表"), null);
assert.equal(bareBlock("## 标题\n\n第一段\n\n第二段"), null);
assert.equal(bareBlock("正文"), null);
assert.equal(bareBlock(""), null);

console.log("textBlocks: ok");
