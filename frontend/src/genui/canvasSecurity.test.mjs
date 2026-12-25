import assert from "node:assert/strict";
import {
  isSafeCanvasCSS,
  isSafeCanvasHTML,
  isSafeCanvasScript,
  isSafeJsonPointer,
  isSafeSurfaceUrl,
  validateSurfaceGraph,
  withinPayloadDepth,
} from "./canvasSecurity.ts";

// 1. CSS guardrails
assert.equal(isSafeCanvasCSS(".box { fill: url(#grad-1); color: var(--fg); }"), true);
assert.equal(isSafeCanvasCSS("@import url('https://evil.test/a.css');"), false);
assert.equal(isSafeCanvasCSS(".a { background: url(https://evil.test/x.png); }"), false);
assert.equal(isSafeCanvasCSS(".a { width: expression(alert(1)); }"), false);
assert.equal(isSafeCanvasCSS(".a { background: url(//evil.test/x.png); }"), false);

// 2. Script guardrails
assert.equal(isSafeCanvasScript("const x = Math.round(1.5); // fetch('ignored in comment')"), true);
assert.equal(isSafeCanvasScript("fetch('/api/secret')"), false);
assert.equal(isSafeCanvasScript("eval('1+1')"), false);
assert.equal(isSafeCanvasScript("new Function('return 1')()"), false);
assert.equal(isSafeCanvasScript("const c = document.cookie;"), false);
assert.equal(isSafeCanvasScript("window.parent.postMessage('x', '*')"), false);
assert.equal(isSafeCanvasScript("const u = 'https://evil.test/exfil';"), false);

// 3. HTML / SVG guardrails
assert.equal(
  isSafeCanvasHTML('<svg xmlns="http://www.w3.org/2000/svg"><path fill="url(#g)" d="M0 0 L10 10" /></svg>'),
  true,
);
assert.equal(isSafeCanvasHTML("<script>alert(1)</script>"), false);
assert.equal(isSafeCanvasHTML('<iframe src="https://evil.test"></iframe>'), false);
assert.equal(isSafeCanvasHTML('<a href="javascript:alert(1)">click</a>'), false);
assert.equal(isSafeCanvasHTML('<a href="&#106;avascript:alert(1)">click</a>'), false);
assert.equal(isSafeCanvasHTML('<div style="background:url(http://evil.test/x)"></div>'), false);
assert.equal(isSafeCanvasHTML('<img src="data:image/png;base64,AAAA" onerror="fetch(\'/x\')" />'), false);
assert.equal(isSafeCanvasHTML('<img src="data:image/png;base64,AAAA" />'), true);

// 4. URL & JSON Pointer & depth guardrails
assert.equal(isSafeSurfaceUrl("#section-1"), true);
assert.equal(isSafeSurfaceUrl("javascript:alert(1)"), false);
assert.equal(isSafeSurfaceUrl("data:text/html,<script>1</script>"), false);
assert.equal(isSafeSurfaceUrl("/catalog/metrics", { allowRelative: true }), true);
assert.equal(isSafeSurfaceUrl("//evil.test/x", { allowRelative: true }), false);

assert.equal(isSafeJsonPointer("/filter/region"), true);
assert.equal(isSafeJsonPointer("/__proto__/polluted"), false);
assert.equal(isSafeJsonPointer("/a/constructor/b"), false);
assert.equal(isSafeJsonPointer("no-leading-slash"), false);

assert.equal(withinPayloadDepth({ a: { b: { c: 1 } } }, 5), true);
assert.equal(withinPayloadDepth({ a: { b: { c: { d: 1 } } } }, 2), false);

// 5. Surface DAG acyclicity, unique parenting, depth & payload safety
const validNodes = new Map([
  ["root", { id: "root", component: "Grid", children: ["k1", "c1"] }],
  ["k1", { id: "k1", component: "StatGrid", title: "核心指标" }],
  ["c1", { id: "c1", component: "Chart", title: "趋势图" }],
]);
assert.deepEqual(validateSurfaceGraph(validNodes), { ok: true, reachable: ["root", "k1", "c1"] });

const cyclicNodes = new Map([
  ["root", { id: "root", component: "Grid", children: ["a"] }],
  ["a", { id: "a", component: "Section", children: ["root"] }],
]);
assert.equal(validateSurfaceGraph(cyclicNodes).ok, false);

const sharedChildNodes = new Map([
  ["root", { id: "root", component: "Grid", children: ["a", "b"] }],
  ["a", { id: "a", component: "Section", children: ["leaf"] }],
  ["b", { id: "b", component: "Section", children: ["leaf"] }],
  ["leaf", { id: "leaf", component: "Summary", title: "dup" }],
]);
assert.deepEqual(validateSurfaceGraph(sharedChildNodes), { ok: false, reason: "duplicate_reference" });

const xssNodes = new Map([
  ["root", { id: "root", component: "Summary", title: "<script>alert(1)</script>" }],
]);
assert.deepEqual(validateSurfaceGraph(xssNodes), { ok: false, reason: "unsafe_text_payload" });

const badPointerNodes = new Map([
  ["root", { id: "root", component: "ChoicePicker", bind_path: "/__proto__/x" }],
]);
assert.deepEqual(validateSurfaceGraph(badPointerNodes), { ok: false, reason: "unsafe_bind_path" });

console.log("canvasSecurity: ok");
