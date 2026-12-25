// Frontend JSONL SpecStream incremental decoder & encoder for `avelis:ui:v2`.
// Mirrors `backend/src/avelis/analysis/spec_stream.py`: supports `+node` / `~prop` / `=state` JSONL lines
// as well as 100% backward compatibility with full JSON node arrays/objects.

import {
  CATALOG_V2_LIMITS,
  FORBIDDEN_INLINE_DATA_KEYS,
  V2_ALL_COMPONENTS,
  V2_DATA_COMPONENTS,
} from "./catalog.generated";
import { isSafeStatePointer, setPointerValue } from "./stateStore";

const NODE_ID_RE = /^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$/;
const UNSAFE_KEYS = new Set(["__proto__", "prototype", "constructor"]);
const MAX_SPEC_STREAM_BYTES = 65_536;
const MAX_SPEC_STREAM_LINES = 256;

export interface SpecStreamNode {
  id: string;
  component: string;
  [prop: string]: unknown;
}

export interface SpecStreamOpLog {
  line: number;
  op: "+node" | "~prop" | "=state";
  target: string;
}

export interface DecodedSpecStream {
  nodes: SpecStreamNode[];
  dataModel: Record<string, unknown>;
  format: "spec_stream" | "json_array" | "json_object";
  appliedOps: number;
  ignoredTrailing: boolean;
  ops: SpecStreamOpLog[];
}

function applyOp(
  rec: unknown,
  lineNo: number,
  nodeMap: Map<string, SpecStreamNode>,
  nodeOrder: string[],
  dataModelRef: { current: Record<string, unknown> },
  ops: SpecStreamOpLog[],
): void {
  if (Array.isArray(rec)) {
    if (rec.length < 3 || typeof rec[0] !== "string") {
      throw new Error(`Invalid SpecStream op at line ${lineNo}`);
    }
    const op = rec[0];
    if (op === "+node") {
      const nid = rec[1];
      const comp = rec[2];
      const props = rec.length >= 4 ? rec[3] : {};
      if (typeof nid !== "string" || !NODE_ID_RE.test(nid)) {
        throw new Error(`Invalid node id at line ${lineNo}`);
      }
      if (typeof comp !== "string" || !V2_ALL_COMPONENTS.has(comp)) {
        throw new Error(`Unknown component '${String(comp)}' at line ${lineNo}`);
      }
      if (!props || typeof props !== "object" || Array.isArray(props)) {
        throw new Error(`Node props must be an object at line ${lineNo}`);
      }
      const propObj = props as Record<string, unknown>;
      if (V2_DATA_COMPONENTS.has(comp)) {
        for (const k of Object.keys(propObj)) {
          if (FORBIDDEN_INLINE_DATA_KEYS.has(k)) {
            throw new Error(`Forbidden inline business data key '${k}' on ${comp} at line ${lineNo}`);
          }
        }
      }
      if (!nodeMap.has(nid)) {
        if (nodeMap.size >= CATALOG_V2_LIMITS.maxNodes) {
          throw new Error(`Node count exceeds limit ${CATALOG_V2_LIMITS.maxNodes}`);
        }
        nodeOrder.push(nid);
      }
      nodeMap.set(nid, { ...propObj, id: nid, component: comp });
      ops.push({ line: lineNo, op: "+node", target: `${nid}:${comp}` });
      return;
    }
    if (op === "~prop") {
      if (rec.length !== 4) throw new Error(`~prop requires 4 elements at line ${lineNo}`);
      const [_, nid, prop, val] = rec;
      if (typeof nid !== "string" || !nodeMap.has(nid)) {
        throw new Error(`~prop unknown node '${String(nid)}' at line ${lineNo}`);
      }
      if (typeof prop !== "string" || prop === "id" || prop === "component" || UNSAFE_KEYS.has(prop)) {
        throw new Error(`~prop forbidden key '${String(prop)}' at line ${lineNo}`);
      }
      const existing = nodeMap.get(nid)!;
      if (V2_DATA_COMPONENTS.has(existing.component) && FORBIDDEN_INLINE_DATA_KEYS.has(prop)) {
        throw new Error(`~prop forbidden inline data key '${prop}' on ${existing.component}`);
      }
      nodeMap.set(nid, { ...existing, [prop]: val });
      ops.push({ line: lineNo, op: "~prop", target: `${nid}.${prop}` });
      return;
    }
    if (op === "=state") {
      if (rec.length !== 3) throw new Error(`=state requires 3 elements at line ${lineNo}`);
      const [_, path, val] = rec;
      if (typeof path !== "string" || !isSafeStatePointer(path)) {
        throw new Error(`=state unsafe pointer '${String(path)}' at line ${lineNo}`);
      }
      dataModelRef.current = setPointerValue(dataModelRef.current, path, val);
      ops.push({ line: lineNo, op: "=state", target: path });
      return;
    }
    throw new Error(`Unknown SpecStream op '${op}' at line ${lineNo}`);
  }

  if (rec && typeof rec === "object") {
    const obj = rec as Record<string, unknown>;
    if (obj.op === "+node") {
      const { op: _op, id, component, ...rest } = obj;
      applyOp(["+node", id, component, rest], lineNo, nodeMap, nodeOrder, dataModelRef, ops);
      return;
    }
    if (obj.op === "~prop") {
      applyOp(["~prop", obj.id, obj.prop, obj.value], lineNo, nodeMap, nodeOrder, dataModelRef, ops);
      return;
    }
    if (obj.op === "=state") {
      applyOp(["=state", obj.path, obj.value], lineNo, nodeMap, nodeOrder, dataModelRef, ops);
      return;
    }
  }
  throw new Error(`Unsupported SpecStream record at line ${lineNo}`);
}

/** Encode v2 nodes and optional dataModel into compact JSONL SpecStream lines. */
export function encodeSpecStream(
  nodes: readonly SpecStreamNode[],
  dataModel?: Record<string, unknown>,
): string {
  const lines: string[] = [];
  for (const node of nodes) {
    const { id, component, ...rest } = node;
    const cleanProps: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(rest)) {
      if (v !== undefined && v !== null) cleanProps[k] = v;
    }
    const rec = Object.keys(cleanProps).length ? ["+node", id, component, cleanProps] : ["+node", id, component];
    lines.push(JSON.stringify(rec));
  }
  if (dataModel) {
    const walk = (obj: Record<string, unknown>, prefix: string) => {
      for (const [k, v] of Object.entries(obj)) {
        if (UNSAFE_KEYS.has(k)) continue;
        const p = `${prefix}/${k}`;
        if (v && typeof v === "object" && !Array.isArray(v) && Object.keys(v as Record<string, unknown>).length) {
          walk(v as Record<string, unknown>, p);
        } else {
          lines.push(JSON.stringify(["=state", p, v]));
        }
      }
    };
    walk(dataModel, "");
  }
  return lines.join("\n");
}

/** Decode JSONL SpecStream or legacy full JSON object/array into normalized nodes + dataModel. */
export function decodeSpecStream(
  raw: string,
  options?: { allowPartial?: boolean },
): DecodedSpecStream {
  const allowPartial = options?.allowPartial ?? false;
  if (typeof raw !== "string" || !raw.trim()) {
    throw new Error("SpecStream payload is empty");
  }
  if (raw.length > MAX_SPEC_STREAM_BYTES) {
    throw new Error("SpecStream payload exceeds maximum size");
  }

  const trimmed = raw.trim();
  if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
    try {
      const parsed = JSON.parse(trimmed) as unknown;
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed) && Array.isArray((parsed as { nodes?: unknown }).nodes)) {
        const obj = parsed as { nodes: SpecStreamNode[]; data_model?: Record<string, unknown> };
        return {
          nodes: obj.nodes,
          dataModel: obj.data_model ?? {},
          format: "json_object",
          appliedOps: obj.nodes.length,
          ignoredTrailing: false,
          ops: [],
        };
      }
      if (Array.isArray(parsed) && parsed.length > 0 && typeof parsed[0] === "object" && parsed[0] !== null && "component" in parsed[0]) {
        return {
          nodes: parsed as SpecStreamNode[],
          dataModel: {},
          format: "json_array",
          appliedOps: parsed.length,
          ignoredTrailing: false,
          ops: [],
        };
      }
    } catch {
      // Fall through to JSONL line-by-line decoding.
    }
  }

  const lines = raw.split(/\r?\n/);
  if (lines.length > MAX_SPEC_STREAM_LINES) {
    throw new Error(`SpecStream exceeds ${MAX_SPEC_STREAM_LINES} lines`);
  }

  const nodeMap = new Map<string, SpecStreamNode>();
  const nodeOrder: string[] = [];
  const dataModelRef = { current: {} as Record<string, unknown> };
  const ops: SpecStreamOpLog[] = [];
  let ignoredTrailing = false;

  const limit = allowPartial && !raw.endsWith("\n") && !raw.endsWith("\r") ? Math.max(0, lines.length - 1) : lines.length;
  if (limit < lines.length) ignoredTrailing = true;

  for (let i = 0; i < limit; i++) {
    const line = lines[i].trim();
    if (!line) continue;
    let rec: unknown;
    try {
      rec = JSON.parse(line);
    } catch (err) {
      if (allowPartial) {
        ignoredTrailing = true;
        break;
      }
      throw new Error(`SpecStream syntax error at line ${i + 1}: ${(err as Error).message}`);
    }
    applyOp(rec, i + 1, nodeMap, nodeOrder, dataModelRef, ops);
  }

  return {
    nodes: nodeOrder.map((id) => nodeMap.get(id)!),
    dataModel: dataModelRef.current,
    format: "spec_stream",
    appliedOps: ops.length,
    ignoredTrailing,
    ops,
  };
}

/** Stateful incremental SpecStream chunk decoder for live SSE frames. */
export function createSpecStreamDecoder() {
  let buffer = "";
  return {
    push(chunk: string): DecodedSpecStream | null {
      buffer += chunk;
      if (!buffer.trim()) return null;
      try {
        return decodeSpecStream(buffer, { allowPartial: true });
      } catch {
        return null;
      }
    },
    finish(): DecodedSpecStream {
      return decodeSpecStream(buffer, { allowPartial: false });
    },
    raw(): string {
      return buffer;
    },
  };
}
