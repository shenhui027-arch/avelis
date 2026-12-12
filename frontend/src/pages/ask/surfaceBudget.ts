// Avelis surfaces carry layout only, never dataset rows. Bound the whole tree
// before A2UI validates it so invalid arrays cannot accumulate unbounded issues.
export function withinSurfaceBudget(messages: unknown[]): boolean {
  let remaining = 512;
  function visit(value: unknown, depth: number): boolean {
    if (--remaining < 0 || depth > 16) return false;
    if (Array.isArray(value)) {
      if (value.length > remaining) return false;
      for (const item of value) if (!visit(item, depth + 1)) return false;
    } else if (value && typeof value === "object") {
      for (const key in value) {
        if (Object.hasOwn(value, key) && !visit((value as Record<string, unknown>)[key], depth + 1)) return false;
      }
    }
    return true;
  }
  return Array.isArray(messages) && visit(messages, 0);
}
