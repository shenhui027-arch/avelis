// FLIP entrance & layout reflow container for streaming ui_preview and incremental updateComponents.
// Respects prefers-reduced-motion: reduce.

import { useLayoutEffect, useRef, type CSSProperties, type ReactNode } from "react";

import { cellBasis, type LayoutFootprint } from "./surfaceLayout";

function prefersReducedMotion(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

export interface FlowItem {
  key: string;
  spanFull?: boolean;
  footprint?: LayoutFootprint;
  content: ReactNode;
}

export function FlowRow({
  items,
  columns = 1,
  mode,
  streamed = false,
  className = "",
}: {
  items: FlowItem[];
  columns?: 1 | 2 | 3 | 4;
  mode?: LayoutFootprint;
  streamed?: boolean;
  className?: string;
}) {
  const host = useRef<HTMLDivElement>(null);
  const previousBoxes = useRef<Map<string, DOMRect>>(new Map());
  const seenKeys = useRef<Set<string>>(new Set());

  useLayoutEffect(() => {
    const el = host.current;
    if (!el) return;
    const reduced = prefersReducedMotion();
    const nextBoxes = new Map<string, DOMRect>();
    const children = Array.from(el.children).filter((c): c is HTMLElement => c instanceof HTMLElement);

    for (const child of children) {
      const key = child.dataset.flowKey;
      if (!key) continue;
      const rect = child.getBoundingClientRect();
      nextBoxes.set(key, rect);

      if (reduced || typeof child.animate !== "function") {
        seenKeys.current.add(key);
        continue;
      }

      const prev = previousBoxes.current.get(key);
      if (prev) {
        const dx = prev.left - rect.left;
        const dy = prev.top - rect.top;
        if (Math.abs(dx) > 1 || Math.abs(dy) > 1) {
          child.animate(
            [
              { transform: `translate(${dx}px, ${dy}px)` },
              { transform: "translate(0, 0)" },
            ],
            { duration: 220, easing: "cubic-bezier(0.22, 1, 0.36, 1)" },
          );
        }
      } else if (streamed || seenKeys.current.size > 0) {
        child.animate(
          [
            { opacity: 0, transform: "translateY(8px)" },
            { opacity: 1, transform: "translateY(0)" },
          ],
          { duration: 200, easing: "cubic-bezier(0.22, 1, 0.36, 1)" },
        );
      }
      seenKeys.current.add(key);
    }

    previousBoxes.current = nextBoxes;
  }, [items, columns, streamed]);

  return (
    <div
      ref={host}
      className={`av-genui-grid ${className}`.trim()}
      data-cols={columns}
      data-mode={mode}
      style={{ "--av-cell": cellBasis(columns, mode) } as CSSProperties}
    >
      {items.map((item) => {
        const itemBasis = item.spanFull
          ? undefined
          : item.footprint
            ? cellBasis(columns, item.footprint)
            : undefined;
        return (
          <div
            key={item.key}
            data-flow-key={item.key}
            data-footprint={item.footprint}
            className={`av-genui-flow-item${item.spanFull ? " av-genui-span-full" : ""}`}
            style={itemBasis ? ({ "--av-cell": itemBasis } as CSSProperties) : undefined}
          >
            {item.content}
          </div>
        );
      })}
    </div>
  );
}
