import assert from "node:assert/strict";
import { registerHooks } from "node:module";

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.startsWith("./") && !/\.(?:ts|tsx|js|mjs)$/.test(specifier)) {
      return nextResolve(`${specifier}.ts`, context);
    }
    return nextResolve(specifier, context);
  },
});

const { createSpecStreamDecoder, decodeSpecStream, encodeSpecStream } = await import("./specStream.ts");

const sampleNodes = [
  { id: "root", component: "Grid", children: ["kpi", "chart", "ops"] },
  { id: "kpi", component: "KpiStrip", dataset: "D1", title: "核心指标" },
  { id: "chart", component: "Chart", dataset: "D1", kind: "bar", title: "趋势图" },
  { id: "ops", component: "OperationView", dataset: "D1", title: "明细探索", measure: "val", dimension: "grp" },
];
const sampleModel = { filter: { grp: ["A"] } };

// 1. Roundtrip encode/decode + verify >= 40% compact token savings vs verbose A2UI envelope
const stream = encodeSpecStream(sampleNodes, sampleModel);
const decoded = decodeSpecStream(stream);
assert.equal(decoded.format, "spec_stream");
assert.equal(decoded.nodes.length, 4);
assert.deepEqual(decoded.dataModel, sampleModel);

const verboseJson = JSON.stringify(
  [
    { version: "1.0", createSurface: { surfaceId: "s1", catalogId: "avelis:ui:v2", components: sampleNodes } },
    { version: "1.0", updateDataModel: { surfaceId: "s1", value: sampleModel } },
  ],
  null,
  2,
);
const savings = 1 - stream.length / verboseJson.length;
assert.ok(savings >= 0.4, `expected >=40% savings, got ${(savings * 100).toFixed(1)}%`);

// 2. Incremental chunked streaming with ~prop patch and unterminated trailing line ignored safely
const decoder = createSpecStreamDecoder();
const part1 = decoder.push('["+node","root","Grid",{"children":["k1"]}]\n["+node","k1","StatGrid",{"dataset":"D1"}]\n["~prop","k1","ti');
assert.ok(part1 !== null);
assert.equal(part1.nodes.length, 2);
assert.equal(part1.ignoredTrailing, true);
assert.equal(part1.nodes[1].title, undefined);

decoder.push('tle","补丁标题"]\n["=state","/mode","detail"]\n');
const final = decoder.finish();
assert.equal(final.nodes[1].title, "补丁标题");
assert.equal(final.dataModel.mode, "detail");

// 3. Backward compatibility with full JSON object & array
const fromJsonObj = decodeSpecStream(JSON.stringify({ nodes: sampleNodes, data_model: sampleModel }));
assert.equal(fromJsonObj.format, "json_object");
assert.equal(fromJsonObj.nodes.length, 4);

const fromJsonArr = decodeSpecStream(JSON.stringify(sampleNodes));
assert.equal(fromJsonArr.format, "json_array");
assert.equal(fromJsonArr.nodes.length, 4);

// 4. Security: rejects inline business numbers on +node and ~prop, rejects unsafe state pointer
assert.throws(
  () => decodeSpecStream('["+node","root","StatGrid",{"dataset":"D1","values":[1,2,3]}]'),
  /Forbidden inline/,
);
assert.throws(
  () => decodeSpecStream('["+node","root","StatGrid",{"dataset":"D1"}]\n["~prop","root","rows",[[1]]]'),
  /forbidden inline/,
);
assert.throws(
  () => decodeSpecStream('["=state","/__proto__/x",1]'),
  /unsafe pointer/,
);

console.log("specStream: ok");
