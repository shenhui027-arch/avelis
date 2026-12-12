import { createContext, useContext, type ReactNode } from "react";
import type { ChartSpec } from "./chartOption";

export type OnSelectMember = (dimension: string, value: string) => void;
export const MemberSelection = createContext<{
  select: OnSelectMember; selected?: { dimension: string; value: string };
} | null>(null);

/** Only category-aligned series have a direct dataIndex → member mapping. */
export function chartMember(spec: ChartSpec, index: number) {
  if (spec.x?.role !== "dimension" || ![
    "bar", "column", "grouped_bar", "diverging_bar", "dot_plot", "pie", "donut", "pareto", "funnel",
    "line", "step_line", "area", "combo", "stacked_bar", "percent_stacked_bar", "stacked_area",
  ].includes(spec.kind)) return;
  if (spec.others && (spec.others.category_count ?? spec.others.count) > 0 && index === spec.categories.length - 1) return;
  const value = spec.categories[index];
  if (value == null || value === "") return;
  return { dimension: spec.x.column, value: String(value) };
}

export function MemberLabel({ dimension, value, children }: { dimension: string; value: unknown; children: ReactNode }) {
  const actions = useContext(MemberSelection);
  if (!actions || (typeof value !== "string" && typeof value !== "number") || value === "") return children;
  const raw = String(value);
  return <button type="button" className="av-member-label"
    aria-pressed={actions.selected?.dimension === dimension && actions.selected.value === raw}
    onClick={() => actions.select(dimension, raw)}>{children}</button>;
}
