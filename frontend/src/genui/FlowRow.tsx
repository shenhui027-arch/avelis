// FLIP entrance & layout reflow container for streaming ui_preview and incremental updateComponents.
// Respects prefers-reduced-motion: reduce.

import { useLayoutEffect, useRef, type ReactNode } from "react";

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
  content: ReactNode;
}

export function FlowRow({
  items,
  columns = 1,
  streamed = false,
  className = "",
}: {
  items: FlowItem[];
  columns?: 1 | 2 | 3 | 4;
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
    <div ref={host} className={`av-genui-grid ${className}`.trim()} data-cols={columns}>
      {items.map((item) => (
        <div
          key={item.key}
          data-flow-key={item.key}
          className={`av-genui-flow-item${item.spanFull ? " av-genui-span-full" : ""}`}
        >
          {item.content}
        </div>
      ))}
    </div>
  );
}
