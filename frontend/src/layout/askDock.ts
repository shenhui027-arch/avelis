// 全局 AI 助手抽屉（Ctrl/⌘+I）状态总线：Shell、AskDrawer 与任意业务页面（目录/血缘/变更/看板）共享。
// 业务页面只需调用 askDock.setSubject / open / prefillPrompt / attachSelection，无需额外 Provider。
import { useEffect, useSyncExternalStore } from "react";

export type PageSubjectKind =
  | "metric"
  | "asset"
  | "dashboard_card"
  | "lineage_node"
  | "change_set"
  | "dashboard"
  | "domain";

export interface PageSubject {
  kind: PageSubjectKind;
  id: string;
  name: string;
  from_date?: string;
  to_date?: string;
  /** 本地联动标记，serializeContext 只发送解析后的实际时间窗。 */
  dateLinked?: boolean;
}

/** 与 src/genui/selection.ts 的 AvelisSelectionRef 结构对齐的选区载荷。 */
export interface DockSelectionItem {
  id: string;
  run_id?: string;
  answer_id?: string;
  dataset_ref?: string;
  component_id?: string;
  kind: "rows" | "time_range" | "members" | "cells" | "dataset" | "message" | "cause";
  rows?: number[];
  dimension?: string;
  members?: string[];
  time_from?: string;
  time_to?: string;
  quote?: string;
  label: string;
}

export interface DockPrompt {
  seq: number;
  text: string;
}

export interface AskDockState {
  isOpen: boolean;
  /** 是否曾打开过（打开后保持常驻挂载，关闭或切换页面不中断流式输出与草稿）。 */
  mounted: boolean;
  subject: PageSubject | null;
  /** 用户主动移除当前页面 subject 后记录，切页时清除。 */
  subjectDismissed: boolean;
  prompt: DockPrompt | null;
  pendingSelections: DockSelectionItem[];
  /** 抽屉当前打开的 runId（undefined 表示新建对话）。 */
  runId: string | undefined;
}

let promptSeq = 0;

let state: AskDockState = {
  isOpen: false,
  mounted: false,
  subject: null,
  subjectDismissed: false,
  prompt: null,
  pendingSelections: [],
  runId: undefined,
};

const listeners = new Set<() => void>();

function emit(next: AskDockState) {
  state = next;
  for (const fn of listeners) fn();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function getSnapshot(): AskDockState {
  return state;
}

export interface OpenAskDockOptions {
  subject?: PageSubject | null;
  prompt?: string;
  selection?: DockSelectionItem;
  runId?: string;
}

export const askDock = {
  open(options?: OpenAskDockOptions) {
    let next: AskDockState = { ...state, isOpen: true, mounted: true };
    if (options?.subject !== undefined) {
      next = { ...next, subject: options.subject, subjectDismissed: false };
    }
    if (options?.prompt !== undefined) {
      next = { ...next, prompt: { seq: ++promptSeq, text: options.prompt } };
    }
    if (options?.selection) {
      const exists = next.pendingSelections.some((s) => s.id === options.selection!.id);
      if (!exists) {
        next = { ...next, pendingSelections: [...next.pendingSelections, options.selection] };
      }
    }
    if (options?.runId !== undefined) {
      next = { ...next, runId: options.runId };
    }
    emit(next);
  },

  close() {
    if (!state.isOpen) return;
    emit({ ...state, isOpen: false });
  },

  toggle() {
    if (state.isOpen) {
      emit({ ...state, isOpen: false });
    } else {
      emit({ ...state, isOpen: true, mounted: true });
    }
  },

  setSubject(subject: PageSubject | null) {
    emit({ ...state, subject, subjectDismissed: false });
  },

  refreshCardWindow(id: string, name: string, from: string | undefined, to: string | undefined, linked: boolean) {
    const subject = state.subject;
    if (subject?.kind !== "dashboard_card" || subject.id !== id || state.subjectDismissed) return;
    if (subject.from_date === from && subject.to_date === to && subject.dateLinked === linked && subject.name === name) return;
    emit({ ...state, subject: { ...subject, name, from_date: from, to_date: to, dateLinked: linked } });
  },

  dismissSubject() {
    if (!state.subject) return;
    emit({ ...state, subjectDismissed: true });
  },

  prefillPrompt(text: string, openDrawer = true) {
    emit({
      ...state,
      isOpen: openDrawer ? true : state.isOpen,
      mounted: openDrawer ? true : state.mounted,
      prompt: { seq: ++promptSeq, text },
    });
  },

  consumePrompt(seq: number) {
    if (state.prompt?.seq !== seq) return;
    emit({ ...state, prompt: null });
  },

  attachSelection(selection: DockSelectionItem, openDrawer = true) {
    const exists = state.pendingSelections.some((s) => s.id === selection.id);
    const pendingSelections = exists
      ? state.pendingSelections.map((s) => (s.id === selection.id ? selection : s))
      : [...state.pendingSelections, selection];
    emit({
      ...state,
      isOpen: openDrawer ? true : state.isOpen,
      mounted: openDrawer ? true : state.mounted,
      pendingSelections,
    });
  },

  consumePendingSelections(): DockSelectionItem[] {
    const items = state.pendingSelections;
    if (items.length === 0) return items;
    emit({ ...state, pendingSelections: [] });
    return items;
  },

  setRunId(runId: string | undefined) {
    if (state.runId === runId) return;
    emit({ ...state, runId });
  },

  getState(): AskDockState {
    return state;
  },
};

export interface UseAskDockResult {
  isOpen: boolean;
  mounted: boolean;
  subject: PageSubject | null;
  prompt: DockPrompt | null;
  pendingSelections: DockSelectionItem[];
  runId: string | undefined;
  open: typeof askDock.open;
  close: typeof askDock.close;
  toggle: typeof askDock.toggle;
  setSubject: typeof askDock.setSubject;
  dismissSubject: typeof askDock.dismissSubject;
  prefillPrompt: typeof askDock.prefillPrompt;
  attachSelection: typeof askDock.attachSelection;
  setRunId: typeof askDock.setRunId;
}

export function useAskDock(): UseAskDockResult {
  const snap = useSyncExternalStore(subscribe, getSnapshot, getSnapshot);
  return {
    isOpen: snap.isOpen,
    mounted: snap.mounted,
    subject: snap.subjectDismissed ? null : snap.subject,
    prompt: snap.prompt,
    pendingSelections: snap.pendingSelections,
    runId: snap.runId,
    open: askDock.open,
    close: askDock.close,
    toggle: askDock.toggle,
    setSubject: askDock.setSubject,
    dismissSubject: askDock.dismissSubject,
    prefillPrompt: askDock.prefillPrompt,
    attachSelection: askDock.attachSelection,
    setRunId: askDock.setRunId,
  };
}

/** 业务页面声明当前查看对象，卸载时自动清除（仅当仍为同一对象时）。 */
export function usePageSubject(subject: PageSubject | null) {
  const key = subject ? `${subject.kind}:${subject.id}:${subject.name}:${subject.from_date ?? ""}:${subject.to_date ?? ""}` : "";
  useEffect(() => {
    if (!subject) return;
    askDock.setSubject(subject);
    return () => {
      const cur = askDock.getState().subject;
      if (cur && ((cur.kind === subject.kind && cur.id === subject.id) ||
          (subject.kind === "dashboard" && cur.kind === "dashboard_card"))) {
        askDock.setSubject(null);
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
}
