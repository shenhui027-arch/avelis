// D1/D2 溯源角标与右侧证据栏双向联动总线：
// 1. 悬停正文/原因/步骤中的 D# 角标 → 右侧对应数据集高亮；悬停右侧数据集 → 正文全部该 D# 角标高亮；
// 2. 点击任意 D# 角标 → 自动展开右侧证据面板、展开目标数据集卡片、滚动定位并闪烁 1.2s。
import { useSyncExternalStore } from "react";

export interface FlashTarget {
  runId: string;
  ref: string;
  seq: number;
}

interface HighlightState {
  hovered: { runId: string; ref: string } | null;
  flash: FlashTarget | null;
}

let flashSeq = 0;
let flashTimer: number | null = null;
let state: HighlightState = { hovered: null, flash: null };
const listeners = new Set<() => void>();

function emit(next: HighlightState) {
  state = next;
  for (const fn of listeners) fn();
}

export const evidenceHighlight = {
  hover(runId: string, ref: string | null) {
    const next = ref ? { runId, ref } : null;
    if (state.hovered?.runId === next?.runId && state.hovered?.ref === next?.ref) return;
    emit({ ...state, hovered: next });
  },

  focusDataset(runId: string, ref: string) {
    if (flashTimer !== null) window.clearTimeout(flashTimer);
    const seq = ++flashSeq;
    emit({ ...state, flash: { runId, ref, seq } });
    flashTimer = window.setTimeout(() => {
      if (state.flash?.seq === seq) emit({ ...state, flash: null });
    }, 1250);
  },

  clear() {
    if (!state.hovered && !state.flash) return;
    emit({ hovered: null, flash: null });
  },
};

export function useEvidenceHighlight() {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => {
        listeners.delete(cb);
      };
    },
    () => state,
    () => state,
  );
}
