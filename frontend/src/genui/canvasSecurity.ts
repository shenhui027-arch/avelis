/**
 * Grammar-aware security guardrails for Avelis Intelligent-UI surfaces & sandboxed HTML/SVG/CSS payloads.
 * Protects against XSS, forbidden URL schemes, prototype-polluting JSON Pointers, DAG cycles, and payload depth bombs.
 */

const FORBIDDEN_HTML_TAGS = new Set(["script", "iframe", "object", "embed", "link", "meta", "base"]);

const URL_ATTRS = new Set([
  "src",
  "href",
  "xlink:href",
  "action",
  "formaction",
  "poster",
  "data",
  "srcset",
  "background",
]);

const SAFE_NAMESPACES = new Set([
  "http://www.w3.org/2000/svg",
  "http://www.w3.org/1999/xlink",
  "http://www.w3.org/1998/math/mathml",
]);

const SAFE_NAMESPACE_RE = /http:\/\/www\.w3\.org\/(?:2000\/svg|1999\/xlink|1998\/math\/mathml)($|["'\s;>])/g;
const SAFE_DATA_IMAGE_RE = /^data:image\/(?:png|jpeg|gif|webp);base64,[a-z0-9+/=\s]+$/i;
const SAFE_CSS_URL_RE = /^\s*(?:"#[A-Za-z_][A-Za-z0-9_:-]*"|'#[A-Za-z_][A-Za-z0-9_:-]*'|#[A-Za-z_][A-Za-z0-9_:-]*)\s*\)/i;
const CSS_COMMENT_RE = /\/\*[\s\S]*?\*\//g;
const PROTOCOL_RELATIVE_RE = /(?:^|[\s"'`(=,])\/\/(?:[a-z0-9-]+\.)+[a-z]{2,}|["'`]\s*\/\/[^\s"'`]+/;
const DANGEROUS_SCHEME_RE = /^(?:javascript|vbscript|data\s*:\s*text\/html)\s*:/i;
const UNSAFE_POINTER_SEGMENTS = new Set(["__proto__", "prototype", "constructor"]);

const JS_FORBIDDEN_CI = [
  /(?:^|[^a-z0-9_$])fetch\s*\(/i,
  /(?:^|[^a-z0-9_$])import\s*\(/i,
  /(?:^|[^a-z0-9_$])eval\s*\(/i,
  /(?:^|[^a-z0-9_$])(?:xmlhttprequest|websocket|eventsource|localstorage|sessionstorage|indexeddb)\b/i,
  /(?:^|[^a-z0-9_$])navigator\s*\.\s*sendbeacon\b/i,
  /(?:^|[^a-z0-9_$])document\s*\.\s*cookie\b/i,
  /(?:^|[^a-z0-9_$])window\s*\.\s*(?:parent|top)\b/i,
  /(?:^|[^a-z0-9_$])(?:parent|top)\s*(?:\.|\[)/i,
];
const JS_FUNCTION_CTOR_RE = /(?:^|[^a-zA-Z0-9_$])Function\s*\(/;

function hasForbiddenCSSURL(lower: string): boolean {
  let offset = 0;
  while (offset < lower.length) {
    const idx = lower.indexOf("url(", offset);
    if (idx < 0) return false;
    const after = idx + 4;
    const match = SAFE_CSS_URL_RE.exec(lower.slice(after));
    if (!match) return true;
    offset = after + match[0].length;
  }
  return false;
}

export function isSafeCanvasCSS(raw: string): boolean {
  const lower = raw.replace(CSS_COMMENT_RE, " ").toLowerCase();
  if (lower.includes("@import") || lower.includes("expression(")) return false;
  if (hasForbiddenCSSURL(lower)) return false;
  if (lower.includes("http://") || lower.includes("https://") || PROTOCOL_RELATIVE_RE.test(lower)) return false;
  return true;
}

function stripJSComments(src: string): string {
  let out = "";
  let quote = "";
  for (let i = 0; i < src.length; i++) {
    const ch = src[i];
    if (quote) {
      out += ch;
      if (ch === "\\" && i + 1 < src.length) {
        out += src[++i];
      } else if (ch === quote) {
        quote = "";
      }
      continue;
    }
    if (ch === "'" || ch === '"' || ch === "`") {
      quote = ch;
      out += ch;
      continue;
    }
    if (ch === "/" && i + 1 < src.length) {
      if (src[i + 1] === "/") {
        for (i += 2; i < src.length && src[i] !== "\n"; i++) {
          // skip line comment
        }
        if (i < src.length) out += "\n";
        continue;
      }
      if (src[i + 1] === "*") {
        for (i += 2; i + 1 < src.length && !(src[i] === "*" && src[i + 1] === "/"); i++) {
          // skip block comment
        }
        i++;
        out += " ";
        continue;
      }
    }
    out += ch;
  }
  return out;
}

export function isSafeCanvasScript(raw: string): boolean {
  const cleaned = stripJSComments(raw);
  if (JS_FUNCTION_CTOR_RE.test(cleaned)) return false;
  if (JS_FORBIDDEN_CI.some((re) => re.test(cleaned))) return false;
  const lower = cleaned.toLowerCase().replace(SAFE_NAMESPACE_RE, "$1");
  if (lower.includes("http://") || lower.includes("https://") || PROTOCOL_RELATIVE_RE.test(lower)) return false;
  return true;
}

function decodeBasicEntities(value: string): string {
  return value
    .replace(/&amp;/gi, "&")
    .replace(/&quot;/gi, '"')
    .replace(/&#39;|&apos;/gi, "'")
    .replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">")
    .replace(/&#(\d+);/g, (_, dec) => String.fromCodePoint(Number(dec)))
    .replace(/&#x([0-9a-f]+);/gi, (_, hex) => String.fromCodePoint(parseInt(hex, 16)));
}

function isSafeHTMLAttr(key: string, rawVal: string): boolean {
  const val = decodeBasicEntities(rawVal).trim();
  if (key === "xmlns" || key.startsWith("xmlns:")) {
    return SAFE_NAMESPACES.has(val.toLowerCase());
  }
  if (URL_ATTRS.has(key)) {
    return val === "" || val.startsWith("#") || SAFE_DATA_IMAGE_RE.test(val);
  }
  if (key === "style") {
    return isSafeCanvasCSS(val);
  }
  if (key.startsWith("on") && key.length > 2) {
    return isSafeCanvasScript(val);
  }
  return true;
}

/** Scans HTML/SVG tags, attributes, and inline `<style>` blocks without false-positiving text nodes. */
export function isSafeCanvasHTML(raw: string): boolean {
  const n = raw.length;
  let i = 0;
  while (i < n) {
    const lt = raw.indexOf("<", i);
    if (lt < 0) break;
    if (raw.startsWith("<!--", lt)) {
      const end = raw.indexOf("-->", lt + 4);
      i = end < 0 ? n : end + 3;
      continue;
    }
    if (raw[lt + 1] === "/" || raw[lt + 1] === "!" || raw[lt + 1] === "?") {
      const gt = raw.indexOf(">", lt + 2);
      i = gt < 0 ? n : gt + 1;
      continue;
    }
    let j = lt + 1;
    while (j < n && /[A-Za-z0-9:-]/.test(raw[j])) j++;
    const tag = raw.slice(lt + 1, j).toLowerCase();
    if (!tag) {
      i = lt + 1;
      continue;
    }
    if (FORBIDDEN_HTML_TAGS.has(tag)) return false;
    let selfClosing = false;
    while (j < n) {
      while (j < n && /\s/.test(raw[j])) j++;
      if (j >= n) break;
      if (raw[j] === ">") {
        j++;
        break;
      }
      if (raw[j] === "/" && raw[j + 1] === ">") {
        selfClosing = true;
        j += 2;
        break;
      }
      const keyStart = j;
      while (j < n && !/[\s=/>]/.test(raw[j])) j++;
      const key = raw.slice(keyStart, j).toLowerCase();
      while (j < n && /\s/.test(raw[j])) j++;
      let val = "";
      if (raw[j] === "=") {
        j++;
        while (j < n && /\s/.test(raw[j])) j++;
        if (raw[j] === '"' || raw[j] === "'") {
          const quote = raw[j++];
          const valStart = j;
          while (j < n && raw[j] !== quote) j++;
          val = raw.slice(valStart, j);
          if (j < n) j++;
        } else {
          const valStart = j;
          while (j < n && !/[\s>]/.test(raw[j])) j++;
          val = raw.slice(valStart, j);
        }
      }
      if (key && !isSafeHTMLAttr(key, val)) return false;
    }
    if (tag === "style" && !selfClosing) {
      const closeRe = /<\/style\s*>/i;
      const rest = raw.slice(j);
      const match = closeRe.exec(rest);
      const cssBody = match ? rest.slice(0, match.index) : rest;
      if (!isSafeCanvasCSS(cssBody)) return false;
      i = match ? j + match.index + match[0].length : n;
      continue;
    }
    i = j;
  }
  return true;
}

/** Validate URL protocol safety for surface links/media/SVG attributes. */
export function isSafeSurfaceUrl(raw: string, opts?: { allowRelative?: boolean; allowHttps?: boolean }): boolean {
  const trimmed = decodeBasicEntities(raw).trim();
  if (!trimmed) return true;
  if (DANGEROUS_SCHEME_RE.test(trimmed)) return false;
  if (trimmed.startsWith("#") || SAFE_DATA_IMAGE_RE.test(trimmed)) return true;
  if (opts?.allowRelative && trimmed.startsWith("/") && !trimmed.startsWith("//")) return true;
  if (opts?.allowHttps && /^https:\/\//i.test(trimmed)) return true;
  return false;
}

/** Validate JSON Pointer path against prototype pollution segments. */
export function isSafeJsonPointer(path: string): boolean {
  if (typeof path !== "string" || !path.startsWith("/") || path.length > 128) return false;
  return !path.split("/").some((seg) => UNSAFE_POINTER_SEGMENTS.has(seg));
}

/** Validate object payload nesting depth (defends against deeply nested JSON bombs). */
export function withinPayloadDepth(value: unknown, maxDepth = 12, depth = 0): boolean {
  if (depth > maxDepth) return false;
  if (Array.isArray(value)) return value.every((item) => withinPayloadDepth(item, maxDepth, depth + 1));
  if (value && typeof value === "object") {
    for (const key of Object.keys(value)) {
      if (UNSAFE_POINTER_SEGMENTS.has(key)) return false;
      if (!withinPayloadDepth((value as Record<string, unknown>)[key], maxDepth, depth + 1)) return false;
    }
  }
  return true;
}

export interface SurfaceGraphNode {
  id: string;
  component: string;
  children?: string[];
  tabs?: { title: string; child: string }[];
  bind_path?: string;
  title?: string;
  subtitle?: string;
  text?: string;
}

export type SurfaceGraphCheck =
  | { ok: true; reachable: string[] }
  | { ok: false; reason: string };

/**
 * Validate surface node graph for DAG acyclicity, unique parenting (prevents exponential DAG-to-tree blowup),
 * node count/depth limits, JSON pointer safety, and HTML/script injection guardrails.
 */
export function validateSurfaceGraph(
  nodes: ReadonlyMap<string, SurfaceGraphNode>,
  options?: { maxNodes?: number; maxDepth?: number },
): SurfaceGraphCheck {
  const maxNodes = options?.maxNodes ?? 64;
  const maxDepth = options?.maxDepth ?? 16;
  if (nodes.size === 0 || nodes.size > maxNodes) {
    return { ok: false, reason: "node_budget_exceeded" };
  }
  if (!nodes.has("root")) {
    return { ok: false, reason: "missing_root" };
  }

  const visiting = new Set<string>();
  const visited = new Set<string>();
  const reachable: string[] = [];

  function visit(id: string, depth: number): string | null {
    if (depth > maxDepth) return "depth_exceeded";
    if (visiting.has(id)) return "cycle_detected";
    if (visited.has(id)) return "duplicate_reference";
    const node = nodes.get(id);
    if (!node) return "missing_node";
    if (node.bind_path !== undefined && !isSafeJsonPointer(node.bind_path)) {
      return "unsafe_bind_path";
    }
    for (const field of [node.title, node.subtitle, node.text]) {
      if (typeof field === "string" && (!isSafeCanvasHTML(field) || DANGEROUS_SCHEME_RE.test(field.trim()))) {
        return "unsafe_text_payload";
      }
    }
    visiting.add(id);
    visited.add(id);
    reachable.push(id);
    if (Array.isArray(node.children)) {
      for (const childId of node.children) {
        const err = visit(childId, depth + 1);
        if (err) return err;
      }
    }
    if (Array.isArray(node.tabs)) {
      for (const tab of node.tabs) {
        const err = visit(tab.child, depth + 1);
        if (err) return err;
      }
    }
    visiting.delete(id);
    return null;
  }

  const err = visit("root", 0);
  if (err) return { ok: false, reason: err };
  return { ok: true, reachable };
}
