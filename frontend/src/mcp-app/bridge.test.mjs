import assert from "node:assert/strict";
import {
  applyHostContextToElement,
  createMcpAppBridge,
  extractAvelisPayload,
  isSafeCssValue,
  isSafeHttpUrl,
  mapHostStyleVariables,
  MCP_APPS_PROTOCOL_VERSION,
  parseHostTheme,
} from "./bridge.ts";

function createMockTransport() {
  const sent = [];
  const listeners = new Set();
  return {
    sent,
    transport: {
      postMessage(msg) {
        sent.push(msg);
      },
      subscribe(fn) {
        listeners.add(fn);
        return () => listeners.delete(fn);
      },
    },
    receive(msg) {
      for (const fn of listeners) fn(msg);
    },
  };
}

// 1. Handshake: ui/initialize -> host response -> ui/notifications/initialized
{
  const mock = createMockTransport();
  const bridge = createMcpAppBridge({ transport: mock.transport, rpcTimeoutMs: 500 });

  const connectPromise = bridge.connect();
  assert.equal(mock.sent.length, 1);
  assert.equal(mock.sent[0].jsonrpc, "2.0");
  assert.equal(mock.sent[0].method, "ui/initialize");
  assert.equal(mock.sent[0].params.protocolVersion, MCP_APPS_PROTOCOL_VERSION);

  mock.receive({
    jsonrpc: "2.0",
    id: mock.sent[0].id,
    result: {
      hostCapabilities: { serverTools: {}, openLinks: {} },
      hostContext: {
        theme: "light",
        locale: "zh-CN",
        styles: { variables: { "--color-background-primary": "#ffffff", "--color-text-primary": "#111111" } },
      },
    },
  });

  const init = await connectPromise;
  assert.equal(init.hostContext.theme, "light");
  assert.equal(bridge.canCallServerTools(), true);
  assert.equal(bridge.canOpenLinks(), true);
  assert.equal(mock.sent.length, 2);
  assert.equal(mock.sent[1].method, "ui/notifications/initialized");

  // 2. Host notifications: tool-input, tool-result, host-context-changed, ping
  const receivedInputs = [];
  const receivedResults = [];
  const receivedContexts = [];
  bridge.onToolInput((args) => receivedInputs.push(args));
  bridge.onToolResult((res) => receivedResults.push(res));
  bridge.onHostContextChanged((ctx) => receivedContexts.push(ctx));

  mock.receive({
    jsonrpc: "2.0",
    method: "ui/notifications/tool-input",
    params: { arguments: { metric: "m1" } },
  });
  assert.deepEqual(receivedInputs, [{ metric: "m1" }]);

  mock.receive({
    jsonrpc: "2.0",
    method: "ui/notifications/tool-result",
    params: {
      structuredContent: { status: "answered", data_returned: true },
      _meta: { avelis: { version: "1.12.0", view: "metric-answer", datasets: {}, surface: [] } },
    },
  });
  assert.equal(receivedResults.length, 1);
  assert.equal(receivedResults[0].structuredContent.status, "answered");

  mock.receive({
    jsonrpc: "2.0",
    method: "ui/notifications/host-context-changed",
    params: { theme: "dark", styles: { variables: { "--color-text-primary": "#f5f5f5" } } },
  });
  assert.equal(receivedContexts.length, 1);
  assert.equal(receivedContexts[0].theme, "dark");
  assert.equal(receivedContexts[0].styles.variables["--color-background-primary"], "#ffffff");
  assert.equal(receivedContexts[0].styles.variables["--color-text-primary"], "#f5f5f5");

  // Ping reply
  mock.receive({ jsonrpc: "2.0", id: 99, method: "ping", params: {} });
  assert.deepEqual(mock.sent.at(-1), { jsonrpc: "2.0", id: 99, result: {} });

  // 3. Outgoing tools/call request & error propagation
  const callPromise = bridge.callTool("lineage_neighbors", { asset_id: "asset-1", direction: "both" });
  const rpcReq = mock.sent.at(-1);
  assert.equal(rpcReq.method, "tools/call");
  assert.deepEqual(rpcReq.params, { name: "lineage_neighbors", arguments: { asset_id: "asset-1", direction: "both" } });
  mock.receive({
    jsonrpc: "2.0",
    id: rpcReq.id,
    result: { structuredContent: { nodes: [{ id: "asset-1", qualified: "c.d.t" }], edges: [] } },
  });
  const toolRes = await callPromise;
  assert.equal(toolRes.structuredContent.nodes.length, 1);

  const errPromise = bridge.callTool("ask_metric", { metric: "forbidden" });
  const errReq = mock.sent.at(-1);
  mock.receive({
    jsonrpc: "2.0",
    id: errReq.id,
    error: { code: -32000, message: "insufficient_scope" },
  });
  await assert.rejects(errPromise, /insufficient_scope/);

  // 4. Size reporting & safe openLink
  bridge.reportSize(420.3, 640);
  assert.deepEqual(mock.sent.at(-1), {
    jsonrpc: "2.0",
    method: "ui/notifications/size-changed",
    params: { height: 421, width: 640 },
  });
  await assert.rejects(bridge.openLink("javascript:alert(1)"), /Blocked unsafe URL/);

  bridge.destroy();
}

// 5. Capability gating: tools/call rejected when host lacks serverTools
{
  const mock = createMockTransport();
  const bridge = createMcpAppBridge({ transport: mock.transport, rpcTimeoutMs: 500 });
  const p = bridge.connect();
  mock.receive({ jsonrpc: "2.0", id: mock.sent[0].id, result: { hostCapabilities: {}, hostContext: {} } });
  await p;
  assert.equal(bridge.canCallServerTools(), false);
  await assert.rejects(bridge.callTool("ask_metric", {}), /serverTools/);
  bridge.destroy();
}

// 6. Theme & CSS injection guardrails
{
  assert.equal(parseHostTheme("light"), "light");
  assert.equal(parseHostTheme("dark"), "dark");
  assert.equal(parseHostTheme("custom"), null);

  assert.equal(isSafeCssValue("#1a2b3c"), true);
  assert.equal(isSafeCssValue("url(https://evil.example/x.png)"), false);
  assert.equal(isSafeCssValue("red; background: url(https://evil.example)"), false);
  assert.equal(isSafeHttpUrl("https://avelis.example/path"), true);
  assert.equal(isSafeHttpUrl("javascript:alert(1)"), false);
  assert.equal(isSafeHttpUrl("data:text/html,<script>1</script>"), false);

  const vars = mapHostStyleVariables({
    "--color-background-primary": "#f9fafb",
    "--color-text-primary": "#111827",
    "--color-border-primary": "url(https://evil.example/a)",
    "not-a-var": "#000",
  });
  assert.equal(vars["--bg-canvas"], "#f9fafb");
  assert.equal(vars["--text-primary"], "#111827");
  assert.equal("--line-default" in vars, false);
  assert.equal("not-a-var" in vars, false);

  const props = {};
  const fakeEl = {
    dataset: {},
    style: {
      setProperty(k, v) {
        props[k] = v;
      },
    },
  };
  applyHostContextToElement(fakeEl, {
    theme: "light",
    styles: { variables: { "--color-background-secondary": "#ffffff" } },
  });
  assert.equal(fakeEl.dataset.theme, "light");
  assert.equal(props["--bg-surface"], "#ffffff");
}

// 7. Payload extraction: prefers _meta.avelis and falls back safely to structuredContent
{
  const fromMeta = extractAvelisPayload({
    _meta: { avelis: { version: "1.12.0", view: "analysis-surface", datasets: {}, surface: [] } },
  });
  assert.equal(fromMeta.view, "analysis-surface");

  const fromLineage = extractAvelisPayload({
    structuredContent: {
      nodes: [{ id: "a1", qualified: "cat.db.t1" }],
      edges: [],
    },
  });
  assert.equal(fromLineage.view, "lineage-explorer");
  assert.equal(fromLineage.lineage.nodes.length, 1);

  const fromMetric = extractAvelisPayload({
    structuredContent: {
      status: "answered",
      data_returned: true,
      message: "ok",
      result: { columns: ["dim_a", "value"], rows: [["x", 10]], charts: [{ kind: "bar" }] },
    },
  });
  assert.equal(fromMetric.view, "metric-answer");
  assert.equal(fromMetric.datasets.D1.columns.length, 2);
  assert.equal(Array.isArray(fromMetric.surface), true);
}

console.log("mcp-app bridge: ok");
