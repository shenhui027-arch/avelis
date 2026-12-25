// Path-subscribed reactive state container for `avelis:ui:v2` surfaces (zero external dependencies, SSR/Node-safe).
// Powers zero-roundtrip local filtering/sorting/conditional rendering between ChoicePicker/FilterBar/DateRangePicker
// and same-surface Chart/DataTable/KpiStrip/OperationView components.

const UNSAFE_SEGMENTS = new Set(["__proto__", "prototype", "constructor"]);
const MAX_HISTORY = 40;

export interface StateChangeRecord {
  seq: number;
  path: string;
  value: unknown;
  at: number;
}

export interface SurfaceStateStore {
  getSnapshot: () => Record<string, unknown>;
  get: (path: string) => unknown;
  set: (path: string, value: unknown) => void;
  reset: (nextInitial: Record<string, unknown>) => void;
  subscribePath: (path: string, listener: () => void) => () => void;
  subscribeAll: (listener: () => void) => () => void;
  getHistory: () => readonly StateChangeRecord[];
}

export function isSafeStatePointer(path: string): boolean {
  if (typeof path !== "string" || !path.startsWith("/") || path.length > 128) return false;
  return !path.split("/").some((seg) => UNSAFE_SEGMENTS.has(seg));
}

export function normalizePointer(path: string): string {
  const segs = path.split("/").filter(Boolean);
  return "/" + segs.join("/");
}

export function getPointerValue(obj: Record<string, unknown>, path: string | undefined): unknown {
  if (!path || !isSafeStatePointer(path)) return undefined;
  const segs = path.split("/").filter(Boolean);
  let cur: unknown = obj;
  for (const seg of segs) {
    if (!cur || typeof cur !== "object" || !Object.hasOwn(cur, seg)) return undefined;
    cur = (cur as Record<string, unknown>)[seg];
  }
  return cur;
}

export function setPointerValue(
  obj: Record<string, unknown>,
  path: string,
  value: unknown,
): Record<string, unknown> {
  if (!isSafeStatePointer(path)) return obj;
  const segs = path.split("/").filter(Boolean);
  if (!segs.length) return obj;
  const clone: Record<string, unknown> = { ...obj };
  let cur: Record<string, unknown> = clone;
  for (let i = 0; i < segs.length - 1; i++) {
    const key = segs[i];
    const existing = cur[key];
    cur[key] =
      existing && typeof existing === "object" && !Array.isArray(existing)
        ? { ...(existing as Record<string, unknown>) }
        : {};
    cur = cur[key] as Record<string, unknown>;
  }
  cur[segs[segs.length - 1]] = value;
  return clone;
}

function pathsOverlap(a: string, b: string): boolean {
  if (a === b || a === "/" || b === "/") return true;
  return a.startsWith(b + "/") || b.startsWith(a + "/");
}

/** Create a lightweight path-subscribed state container compatible with React's `useSyncExternalStore`. */
export function createSurfaceStateStore(initial: Record<string, unknown> = {}): SurfaceStateStore {
  let state: Record<string, unknown> = { ...initial };
  let seq = 0;
  const history: StateChangeRecord[] = [];
  const pathListeners = new Map<string, Set<() => void>>();
  const allListeners = new Set<() => void>();

  const emit = (changedPath: string | null) => {
    for (const listener of allListeners) listener();
    if (changedPath === null) {
      for (const set of pathListeners.values()) {
        for (const listener of set) listener();
      }
      return;
    }
    for (const [subPath, set] of pathListeners.entries()) {
      if (pathsOverlap(subPath, changedPath)) {
        for (const listener of set) listener();
      }
    }
  };

  return {
    getSnapshot: () => state,
    get: (path) => getPointerValue(state, path),
    set: (path, value) => {
      if (!isSafeStatePointer(path)) return;
      const norm = normalizePointer(path);
      const prev = getPointerValue(state, norm);
      if (Object.is(prev, value)) return;
      state = setPointerValue(state, norm, value);
      seq += 1;
      history.push({ seq, path: norm, value, at: Date.now() });
      if (history.length > MAX_HISTORY) history.shift();
      emit(norm);
    },
    reset: (nextInitial) => {
      state = { ...nextInitial };
      emit(null);
    },
    subscribePath: (path, listener) => {
      const norm = normalizePointer(path);
      let set = pathListeners.get(norm);
      if (!set) {
        set = new Set();
        pathListeners.set(norm, set);
      }
      set.add(listener);
      return () => {
        set?.delete(listener);
        if (set && set.size === 0) pathListeners.delete(norm);
      };
    },
    subscribeAll: (listener) => {
      allListeners.add(listener);
      return () => {
        allListeners.delete(listener);
      };
    },
    getHistory: () => history,
  };
}
