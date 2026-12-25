// 单元测试：验证增量字节流 SSE 解析（跨 chunk UTF-8、\r\n 拆分）与 protocol=v2 流式归约器。
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { createByteSseParser } from "./sse.ts";
import { applyStreamEvent, createInitialOverlay, stopOverlayLocally } from "./reducer.ts";

describe("createByteSseParser", () => {
  it("handles split UTF-8 bytes, split CRLF, comments, and multi-line data", () => {
    const events = [];
    const parser = createByteSseParser((ev) => events.push(ev));
    const enc = new TextEncoder();
    const raw = enc.encode(": heartbeat\r\nevent: thinking\r\ndata: {\"delta\":\"你好\"}\r\n\r\nevent: text\ndata: line1\ndata: line2\n\n");
    // 逐 3 字节投喂，强制切开中文 UTF-8 与 \r\n
    for (let i = 0; i < raw.length; i += 3) {
      parser.push(raw.slice(i, i + 3));
    }
    parser.flush();

    assert.equal(events.length, 2);
    assert.equal(events[0].event, "thinking");
    assert.equal(events[0].data, "{\"delta\":\"你好\"}");
    assert.equal(events[1].event, "text");
    assert.equal(events[1].data, "line1\nline2");
  });
});

describe("applyStreamEvent", () => {
  it("reduces protocol=v2 lifecycle: start -> thinking -> step_start -> dataset -> step_end -> ui_preview -> done", () => {
    let state = createInitialOverlay("run-1", 1000);
    state = applyStreamEvent(state, { type: "start", payload: { status: "running" }, now: 1010 });
    state = applyStreamEvent(state, { type: "thinking", payload: { delta: "先看口径" }, now: 1020 });
    state = applyStreamEvent(state, { type: "thinking", payload: { delta: "再查数据" }, now: 1030 });
    assert.equal(state.thoughts.length, 1);
    assert.equal(state.thoughts[0].text, "先看口径再查数据");
    assert.equal(state.thoughts[0].endedAt, null);

    state = applyStreamEvent(state, {
      type: "step_start",
      payload: { phase: "tool", tool: "query_metric", after_seq: 1 },
      now: 1100,
    });
    assert.equal(state.thoughts[0].endedAt, 1100);
    assert.equal(state.activeTool, "query_metric");

    state = applyStreamEvent(state, {
      type: "dataset",
      payload: { dataset: { ref: "D1", seq: 1, title: "指标查询" } },
      now: 1150,
    });
    assert.equal(state.datasets.length, 1);
    assert.equal(state.datasets[0].ref, "D1");

    state = applyStreamEvent(state, {
      type: "step_end",
      payload: { step: { seq: 1, kind: "tool", tool: "query_metric", status: "ok", dataset: "D1" } },
      now: 1200,
    });
    assert.equal(state.steps.length, 1);
    assert.equal(state.afterSeq, 1);

    state = applyStreamEvent(state, {
      type: "ui_preview",
      payload: { preview: { components: [{ id: "k1" }] } },
      now: 1250,
    });
    assert.ok(state.uiPreview);

    state = applyStreamEvent(state, { type: "notice", payload: { code: "budget", message: "接近预算上限" }, now: 1260 });
    assert.equal(state.notices.length, 1);

    state = applyStreamEvent(state, { type: "done", payload: { status: "succeeded" }, now: 1300 });
    assert.equal(state.finished, true);
    assert.equal(state.status, "succeeded");
    assert.equal(state.uiPreview, null);
  });

  it("freezes live overlay immediately on stopOverlayLocally", () => {
    let state = createInitialOverlay("run-2", 2000);
    state = applyStreamEvent(state, { type: "thinking", payload: { delta: "推理中" }, now: 2010 });
    const stopped = stopOverlayLocally(state, 2050);
    assert.equal(stopped.status, "stopped");
    assert.equal(stopped.phase, null);
    assert.equal(stopped.thoughts[0].endedAt, 2050);
  });

  it("collects and deduplicates protocol=v2 client_action events", () => {
    let state = createInitialOverlay("run-3", 3000);
    state = applyStreamEvent(state, {
      type: "client_action",
      payload: {
        action_id: "act_1",
        tool: "navigate_to",
        args: { path: "/lineage" },
        read_only: true,
        requires_confirmation: false,
        title: "定位血缘",
      },
      now: 3010,
    });
    state = applyStreamEvent(state, {
      type: "client_action",
      payload: {
        action_id: "act_1",
        tool: "navigate_to",
        args: { path: "/lineage" },
        read_only: true,
        requires_confirmation: false,
        title: "定位血缘",
        status: "applied",
      },
      now: 3020,
    });
    assert.equal(state.clientActions.length, 1);
    assert.equal(state.clientActions[0].status, "applied");
  });
});
