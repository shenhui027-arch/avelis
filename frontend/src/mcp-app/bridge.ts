// MCP Apps JSON-RPC 2.0 postMessage bridge (SEP-1865 / modelcontextprotocol/ext-apps).
// Zero external network requests, zero eval/new Function, strict URL & CSS value validation.

export const MCP_APPS_PROTOCOL_VERSION = [2026, "01", "26"].join("-");
export const MCP_APP_INFO = { name: "avelis-mcp-app", version: "1.12.0" } as const;
export const MAX_IN_FLIGHT_TOOL_CALLS = 24;
export const DEFAULT_RPC_TIMEOUT_MS = 30_000;

export type HostTheme = "light" | "dark";
export type AvelisViewKind = "metric-answer" | "analysis-surface" | "lineage-explorer";

export interface HostCapabilities {
  serverTools?: boolean | Record<string, unknown>;
  message?: boolean | Record<string, unknown>;
  updateModelContext?: boolean | Record<string, unknown>;
  openLinks?: boolean | Record<string, unknown>;
  [key: string]: unknown;
}

export interface HostContext {
  theme?: HostTheme;
  locale?: string;
  timeZone?: string;
  platform?: string;
  displayMode?: string;
  containerDimensions?: {
    maxHeight?: number;
    maxWidth?: number;
    height?: number;
    width?: number;
  };
  styles?: {
    variables?: Record<string, string>;
  };
}

export interface McpToolContentBlock {
  type: string;
  text?: string;
  [key: string]: unknown;
}

export interface McpToolResult {
  content?: McpToolContentBlock[];
  structuredContent?: Record<string, unknown>;
  isError?: boolean;
  _meta?: Record<string, unknown>;
}

export interface LineageNode {
  id: string;
  qualified: string;
  domain_id?: string | null;
}

export interface LineageEdge {
  id: string;
  source_asset_id: string;
  source_column?: string | null;
  target_asset_id: string;
  target_column?: string | null;
  relation?: string | null;
  origin?: string | null;
}

export interface LineagePayload {
  root_asset_id?: string | null;
  column?: string | null;
  direction?: string;
  depth?: number;
  nodes: LineageNode[];
  edges: LineageEdge[];
  truncated?: boolean;
}

export interface PendingAssumptionItem {
  item_id: string;
  text: string;
  evidence?: string[];
}

export interface PendingClarifyItem {
  dimension?: string;
  original?: string;
  options?: string[];
}

export interface AnalysisPendingPayload {
  kind: "assumptions" | "clarify";
  items?: (PendingAssumptionItem | PendingClarifyItem)[];
  question?: string;
  options?: string[];
  how_to_answer?: string;
}

export interface AvelisAppPayload {
  version: string;
  view: AvelisViewKind;
  resourceUri?: string;
  surface?: unknown[];
  datasets?: Record<string, Record<string, unknown>>;
  lineage?: LineagePayload;
  pending?: AnalysisPendingPayload | null;
  report_markdown?: string | null;
  meta?: Record<string, unknown>;
}

export interface MessageTransport {
  postMessage: (message: unknown) => void;
  subscribe: (listener: (message: unknown) => void) => () => void;
}

export interface BridgeOptions {
  transport?: MessageTransport;
  rpcTimeoutMs?: number;
  appInfo?: { name: string; version: string };
}

interface PendingRequest {
  resolve: (value: unknown) => void;
  reject: (reason: Error) => void;
  timer: ReturnType<typeof setTimeout>;
}

const UNSAFE_CSS_VALUE = /url\s*\(|@import|expression\s*\(|javascript:|data:|[;{}<>\\]/i;

const HOST_VAR_MAP: Record<string, readonly string[]> = {
  "--color-background-primary": ["--bg-canvas", "--bg-base"],
  "--color-background-secondary": ["--bg-surface"],
  "--color-background-tertiary": ["--bg-raised", "--bg-field"],
  "--color-text-primary": ["--text-primary"],
  "--color-text-secondary": ["--text-secondary"],
  "--color-text-tertiary": ["--text-tertiary"],
  "--color-border-primary": ["--line-default"],
  "--color-border-secondary": ["--line-subtle"],
  "--color-ring-primary": ["--focus-ring", "--accent"],
  "--font-sans": ["--font-sans"],
};

export function parseHostTheme(value: unknown): HostTheme | null {
  if (value === "light" || value === "dark") return value;
  return null;
}

export function isSafeCssValue(value: unknown): value is string {
  if (typeof value !== "string") return false;
  const trimmed = value.trim();
  if (!trimmed || trimmed.length > 256) return false;
  return !UNSAFE_CSS_VALUE.test(trimmed);
}

export function isSafeHttpUrl(raw: unknown): raw is string {
  if (typeof raw !== "string") return false;
  const trimmed = raw.trim();
  if (!trimmed || trimmed.length > 2048) return false;
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === "https:" || parsed.protocol === "http:";
  } catch {
    return false;
  }
}

export function mapHostStyleVariables(variables: Record<string, unknown> | undefined): Record<string, string> {
  if (!variables || typeof variables !== "object") return {};
  const mapped: Record<string, string> = {};
  for (const [hostKey, rawVal] of Object.entries(variables)) {
    if (!hostKey.startsWith("--") || !isSafeCssValue(rawVal)) continue;
    const clean = rawVal.trim();
    mapped[hostKey] = clean;
    const targets = HOST_VAR_MAP[hostKey];
    if (targets) {
      for (const target of targets) {
        mapped[target] = clean;
      }
    }
  }
  return mapped;
}

export interface ThemeTargetElement {
  dataset: Record<string, string | undefined>;
  style: {
    setProperty: (name: string, value: string) => void;
  };
}

export function applyHostContextToElement(target: ThemeTargetElement | null | undefined, ctx: HostContext | null): void {
  if (!target || !ctx) return;
  const theme = parseHostTheme(ctx.theme);
  if (theme) {
    target.dataset.theme = theme;
  }
  const mapped = mapHostStyleVariables(ctx.styles?.variables);
  for (const [prop, val] of Object.entries(mapped)) {
    target.style.setProperty(prop, val);
  }
}

function createWindowTransport(): MessageTransport {
  return {
    postMessage: (message: unknown) => {
      if (typeof window !== "undefined" && window.parent && window.parent !== window) {
        window.parent.postMessage(message, "*");
      }
    },
    subscribe: (listener: (message: unknown) => void) => {
      if (typeof window === "undefined") return () => {};
      const handler = (event: MessageEvent) => {
        // Ignore messages from unexpected non-parent sources when embedded in an iframe.
        if (window.parent && window.parent !== window && event.source && event.source !== window.parent) {
          return;
        }
        listener(event.data);
      };
      window.addEventListener("message", handler);
      return () => window.removeEventListener("message", handler);
    },
  };
}

function isObjectRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function hasCapability(capabilities: HostCapabilities, key: keyof HostCapabilities): boolean {
  const cap = capabilities[key];
  if (cap === undefined || cap === false || cap === null) return false;
  return true;
}

export interface McpAppBridge {
  connect: () => Promise<{ hostContext: HostContext; hostCapabilities: HostCapabilities }>;
  destroy: () => void;
  getHostContext: () => HostContext;
  getHostCapabilities: () => HostCapabilities;
  canCallServerTools: () => boolean;
  canOpenLinks: () => boolean;
  callTool: (name: string, args?: Record<string, unknown>) => Promise<McpToolResult>;
  reportSize: (height: number, width?: number) => void;
  openLink: (url: string) => Promise<void>;
  onToolInput: (handler: (args: Record<string, unknown>) => void) => () => void;
  onToolResult: (handler: (result: McpToolResult) => void) => () => void;
  onToolCancelled: (handler: (reason?: string) => void) => () => void;
  onHostContextChanged: (handler: (ctx: HostContext) => void) => () => void;
}

export function createMcpAppBridge(options: BridgeOptions = {}): McpAppBridge {
  const transport = options.transport ?? createWindowTransport();
  const timeoutMs = options.rpcTimeoutMs ?? DEFAULT_RPC_TIMEOUT_MS;
  const appInfo = options.appInfo ?? MCP_APP_INFO;

  let nextId = 1;
  let inFlightTools = 0;
  let connected = false;
  let destroyed = false;
  let hostContext: HostContext = {};
  let hostCapabilities: HostCapabilities = {};

  const pending = new Map<number, PendingRequest>();
  const toolInputListeners = new Set<(args: Record<string, unknown>) => void>();
  const toolResultListeners = new Set<(result: McpToolResult) => void>();
  const toolCancelledListeners = new Set<(reason?: string) => void>();
  const hostContextListeners = new Set<(ctx: HostContext) => void>();

  function sendRaw(message: Record<string, unknown>): void {
    if (destroyed) return;
    transport.postMessage({ jsonrpc: "2.0", ...message });
  }

  function sendRequest(method: string, params: Record<string, unknown>): Promise<unknown> {
    if (destroyed) {
      return Promise.reject(new Error("MCP App bridge is destroyed"));
    }
    const id = nextId++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        pending.delete(id);
        reject(new Error(`MCP App RPC timed out: ${method}`));
      }, timeoutMs);
      pending.set(id, { resolve, reject, timer });
      sendRaw({ id, method, params });
    });
  }

  function handleMessage(raw: unknown): void {
    if (destroyed || !isObjectRecord(raw) || raw.jsonrpc !== "2.0") return;

    // 1. JSON-RPC response to our outgoing request
    if (typeof raw.id === "number" && !("method" in raw)) {
      const entry = pending.get(raw.id);
      if (!entry) return;
      pending.delete(raw.id);
      clearTimeout(entry.timer);
      if (isObjectRecord(raw.error)) {
        const msg = typeof raw.error.message === "string" ? raw.error.message : "MCP App RPC error";
        entry.reject(new Error(msg));
      } else {
        entry.resolve(raw.result);
      }
      return;
    }

    // 2. Host-initiated request (e.g., ping)
    if (typeof raw.method === "string" && ("id" in raw) && raw.id !== undefined) {
      if (raw.method === "ping") {
        sendRaw({ id: raw.id, result: {} });
      }
      return;
    }

    // 3. Host notifications
    if (typeof raw.method !== "string") return;
    const params = isObjectRecord(raw.params) ? raw.params : {};

    if (raw.method === "ui/notifications/tool-input") {
      const args = isObjectRecord(params.arguments) ? params.arguments : {};
      for (const listener of toolInputListeners) listener(args);
      return;
    }

    if (raw.method === "ui/notifications/tool-result") {
      const result: McpToolResult = {
        content: Array.isArray(params.content) ? (params.content as McpToolContentBlock[]) : undefined,
        structuredContent: isObjectRecord(params.structuredContent) ? params.structuredContent : undefined,
        isError: typeof params.isError === "boolean" ? params.isError : undefined,
        _meta: isObjectRecord(params._meta) ? params._meta : undefined,
      };
      for (const listener of toolResultListeners) listener(result);
      return;
    }

    if (raw.method === "ui/notifications/tool-cancelled") {
      const reason = typeof params.reason === "string" ? params.reason : undefined;
      for (const listener of toolCancelledListeners) listener(reason);
      return;
    }

    if (raw.method === "ui/notifications/host-context-changed") {
      const incoming = params as HostContext;
      const mergedStyles =
        hostContext.styles?.variables || incoming.styles?.variables
          ? {
              variables: {
                ...(hostContext.styles?.variables ?? {}),
                ...(incoming.styles?.variables ?? {}),
              },
            }
          : undefined;
      hostContext = {
        ...hostContext,
        ...incoming,
        ...(mergedStyles ? { styles: mergedStyles } : {}),
      };
      for (const listener of hostContextListeners) listener(hostContext);
    }
  }

  const unsubscribe = transport.subscribe(handleMessage);

  return {
    async connect() {
      if (connected) {
        return { hostContext, hostCapabilities };
      }
      const raw = await sendRequest("ui/initialize", {
        protocolVersion: MCP_APPS_PROTOCOL_VERSION,
        appCapabilities: {},
        appInfo,
      });
      if (isObjectRecord(raw)) {
        if (isObjectRecord(raw.hostContext)) {
          hostContext = raw.hostContext as HostContext;
        }
        if (isObjectRecord(raw.hostCapabilities)) {
          hostCapabilities = raw.hostCapabilities as HostCapabilities;
        }
      }
      connected = true;
      sendRaw({ method: "ui/notifications/initialized", params: {} });
      return { hostContext, hostCapabilities };
    },

    destroy() {
      if (destroyed) return;
      destroyed = true;
      unsubscribe();
      for (const [, entry] of pending) {
        clearTimeout(entry.timer);
        entry.reject(new Error("MCP App bridge destroyed"));
      }
      pending.clear();
      toolInputListeners.clear();
      toolResultListeners.clear();
      toolCancelledListeners.clear();
      hostContextListeners.clear();
    },

    getHostContext: () => hostContext,
    getHostCapabilities: () => hostCapabilities,
    canCallServerTools: () => hasCapability(hostCapabilities, "serverTools"),
    canOpenLinks: () => hasCapability(hostCapabilities, "openLinks"),

    async callTool(name: string, args: Record<string, unknown> = {}) {
      if (!name || typeof name !== "string") {
        throw new Error("Tool name is required");
      }
      if (!hasCapability(hostCapabilities, "serverTools")) {
        throw new Error("Host does not support serverTools capability");
      }
      if (inFlightTools >= MAX_IN_FLIGHT_TOOL_CALLS) {
        throw new Error("Too many in-flight tool calls");
      }
      inFlightTools += 1;
      try {
        const res = await sendRequest("tools/call", { name, arguments: args });
        if (!isObjectRecord(res)) return {};
        return res as McpToolResult;
      } finally {
        inFlightTools = Math.max(0, inFlightTools - 1);
      }
    },

    reportSize(height: number, width?: number) {
      if (!Number.isFinite(height) || height <= 0) return;
      const params: Record<string, number> = { height: Math.ceil(height) };
      if (width !== undefined && Number.isFinite(width) && width > 0) {
        params.width = Math.ceil(width);
      }
      sendRaw({ method: "ui/notifications/size-changed", params });
    },

    async openLink(url: string) {
      if (!isSafeHttpUrl(url)) {
        throw new Error("Blocked unsafe URL");
      }
      if (!hasCapability(hostCapabilities, "openLinks")) {
        throw new Error("Host does not support openLinks capability");
      }
      await sendRequest("ui/open-link", { url });
    },

    onToolInput(handler) {
      toolInputListeners.add(handler);
      return () => toolInputListeners.delete(handler);
    },

    onToolResult(handler) {
      toolResultListeners.add(handler);
      return () => toolResultListeners.delete(handler);
    },

    onToolCancelled(handler) {
      toolCancelledListeners.add(handler);
      return () => toolCancelledListeners.delete(handler);
    },

    onHostContextChanged(handler) {
      hostContextListeners.add(handler);
      return () => hostContextListeners.delete(handler);
    },
  };
}

function parseJsonFromContent(content: McpToolContentBlock[] | undefined): Record<string, unknown> | null {
  if (!Array.isArray(content)) return null;
  for (const block of content) {
    if (block?.type === "text" && typeof block.text === "string" && block.text.trim()) {
      try {
        const parsed = JSON.parse(block.text);
        if (isObjectRecord(parsed)) return parsed;
      } catch {
        // Ignore non-JSON text blocks
      }
    }
  }
  return null;
}

/**
 * Extract governed Avelis MCP App payload from a host `CallToolResult`.
 * Prefers server-projected `_meta.avelis`, with safe read-only fallback from `structuredContent` or JSON text content
 * when a host strips `_meta` before forwarding `tool-result`.
 */
export function extractAvelisPayload(
  result: McpToolResult,
  fallbackView: AvelisViewKind = "metric-answer",
): AvelisAppPayload {
  const metaAvelis = result._meta?.avelis;
  if (isObjectRecord(metaAvelis) && typeof metaAvelis.view === "string") {
    return metaAvelis as unknown as AvelisAppPayload;
  }

  const raw = result.structuredContent ?? parseJsonFromContent(result.content) ?? {};

  // Detect lineage response shape
  if (Array.isArray(raw.nodes) && Array.isArray(raw.edges)) {
    return {
      version: MCP_APP_INFO.version,
      view: "lineage-explorer",
      lineage: {
        nodes: raw.nodes as LineageNode[],
        edges: raw.edges as LineageEdge[],
      },
      meta: {
        node_count: raw.nodes.length,
        edge_count: raw.edges.length,
      },
    };
  }

  // Detect analysis response shape
  if (typeof raw.run_id === "string" || fallbackView === "analysis-surface") {
    const status = typeof raw.status === "string" ? raw.status : "unknown";
    const title = typeof raw.title === "string" ? raw.title : typeof raw.question === "string" ? raw.question : undefined;
    return {
      version: MCP_APP_INFO.version,
      view: "analysis-surface",
      surface: [
        {
          version: "1.0",
          createSurface: {
            surfaceId: "mcp-analysis-fallback",
            catalogId: "avelis:ui:v2",
            components: [
              { id: "root", component: "Grid", columns: 1, children: ["summary"] },
              {
                id: "summary",
                component: "Summary",
                ...(title ? { title } : {}),
                text: typeof raw.error === "string" ? raw.error : `状态：${status}`,
              },
            ],
          },
        },
      ],
      datasets: {},
      pending: isObjectRecord(raw.pending) ? (raw.pending as unknown as AnalysisPendingPayload) : null,
      report_markdown: typeof raw.report_markdown === "string" ? raw.report_markdown : null,
      meta: {
        run_id: raw.run_id,
        status,
        title,
        verified: raw.verified,
        data_returned: Boolean(raw.data_returned),
      },
    };
  }

  // Default: metric-answer fallback from ask_metric structuredContent
  const resultData = isObjectRecord(raw.result) ? raw.result : null;
  const dataReturned = Boolean(raw.data_returned) && resultData !== null;
  const datasets: Record<string, Record<string, unknown>> = dataReturned ? { D1: resultData } : {};
  const children: string[] = [];
  const components: Record<string, unknown>[] = [];
  if (typeof raw.message === "string" && raw.message.trim()) {
    components.push({ id: "summary", component: "Summary", text: raw.message.trim() });
    children.push("summary");
  }
  if (dataReturned) {
    const charts = Array.isArray(resultData.charts) ? resultData.charts : [];
    const hasKpi = charts.some((c) => isObjectRecord(c) && c.kind === "kpi");
    const firstChart = charts.find((c) => isObjectRecord(c) && typeof c.kind === "string" && c.kind !== "kpi") as
      | { kind?: string }
      | undefined;
    if (hasKpi) {
      components.push({ id: "kpi_D1", component: "KpiStrip", dataset: "D1" });
      children.push("kpi_D1");
    }
    if (firstChart?.kind) {
      components.push({ id: "chart_D1", component: "Chart", dataset: "D1", kind: firstChart.kind });
      children.push("chart_D1");
    }
    if (Array.isArray(resultData.columns)) {
      components.push({ id: "table_D1", component: "DataTable", dataset: "D1" });
      children.push("table_D1");
    }
  }
  if (!children.length) {
    components.push({ id: "empty", component: "Callout", tone: "neutral", text: "暂无可展示的数据。" });
    children.push("empty");
  }

  return {
    version: MCP_APP_INFO.version,
    view: "metric-answer",
    surface: [
      {
        version: "1.0",
        createSurface: {
          surfaceId: "mcp-metric-fallback",
          catalogId: "avelis:ui:v2",
          components: [{ id: "root", component: "Grid", columns: 1, children }, ...components],
        },
      },
    ],
    datasets,
    meta: {
      status: raw.status,
      data_returned: dataReturned,
      answer_id: raw.answer_id,
      warnings: Array.isArray(raw.warnings) ? raw.warnings : [],
    },
  };
}
