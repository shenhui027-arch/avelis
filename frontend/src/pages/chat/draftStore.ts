// 会话草稿存储（按会话 ID 隔离，切页/开关抽屉不丢输入、技能与选区；发送失败回填），
// 以及会话置顶、左栏折叠、过程默认展开偏好（localStorage 持久化）。
import { useSyncExternalStore } from "react";
import type { AvelisSelectionRef } from "../../genui/selection";

export type WindowKind = "none" | "last_month" | "fixed";

export interface FixedWindow {
  start: string;
  end: string;
  cs: string;
  ce: string;
}

export interface ChatDraft {
  text: string;
  skills: string[];
  windowKind: WindowKind;
  fixedWindow: FixedWindow | null;
  confirmMode: "auto" | "always";
  selections: AvelisSelectionRef[];
}

export const EMPTY_DRAFT: ChatDraft = {
  text: "",
  skills: [],
  windowKind: "none",
  fixedWindow: null,
  confirmMode: "auto",
  selections: [],
};

const NEW_KEY = "__new__";
const drafts = new Map<string, ChatDraft>();
const draftListeners = new Set<() => void>();
let draftVersion = 0;

function emitDrafts() {
  draftVersion += 1;
  for (const fn of draftListeners) fn();
}

export function draftKey(id: string | undefined): string {
  return id || NEW_KEY;
}

export function getDraft(id: string | undefined): ChatDraft {
  return drafts.get(draftKey(id)) ?? EMPTY_DRAFT;
}

export function updateDraft(
  id: string | undefined,
  updater: (current: ChatDraft) => ChatDraft,
): ChatDraft {
  const key = draftKey(id);
  const current = drafts.get(key) ?? EMPTY_DRAFT;
  const next = updater(current);
  const isEmpty =
    !next.text &&
    next.skills.length === 0 &&
    next.windowKind === "none" &&
    next.fixedWindow === null &&
    next.confirmMode === "auto" &&
    next.selections.length === 0;
  if (isEmpty) drafts.delete(key);
  else drafts.set(key, next);
  emitDrafts();
  return next;
}

export function clearDraft(id: string | undefined) {
  const key = draftKey(id);
  if (!drafts.has(key)) return;
  drafts.delete(key);
  emitDrafts();
}

/** 发送失败回填：保留用户在等待期间新敲入的文字，不覆盖新选区。 */
export function restoreSubmittedDraft(id: string | undefined, submitted: ChatDraft) {
  updateDraft(id, (current) => ({
    ...submitted,
    text:
      current.text && current.text !== submitted.text
        ? [submitted.text, current.text].filter(Boolean).join("\n")
        : submitted.text,
    selections: current.selections.length ? current.selections : submitted.selections,
    skills: current.skills.length ? current.skills : submitted.skills,
  }));
}

export function useChatDraft(id: string | undefined): ChatDraft {
  useSyncExternalStore(
    (cb) => {
      draftListeners.add(cb);
      return () => {
        draftListeners.delete(cb);
      };
    },
    () => draftVersion,
    () => 0,
  );
  return getDraft(id);
}

// --- 本地偏好：置顶会话 / 左栏折叠 / 过程默认展开 ---

const PINNED_KEY = "avelis.chat.pinned";
const PANE_FOLD_KEY = "avelis.chat.paneFolded";
const ACTIVITY_OPEN_KEY = "avelis.chat.activityOpen";

function readStringSet(key: string): Set<string> {
  try {
    const parsed = JSON.parse(localStorage.getItem(key) ?? "[]");
    return Array.isArray(parsed) ? new Set(parsed.filter((x): x is string => typeof x === "string")) : new Set();
  } catch {
    return new Set();
  }
}

let pinnedCache: Set<string> | null = null;
const pinnedListeners = new Set<() => void>();

function getPinned(): Set<string> {
  if (!pinnedCache) pinnedCache = readStringSet(PINNED_KEY);
  return pinnedCache;
}

export function togglePinnedConversation(conversationId: string) {
  const next = new Set(getPinned());
  if (next.has(conversationId)) next.delete(conversationId);
  else next.add(conversationId);
  pinnedCache = next;
  try {
    localStorage.setItem(PINNED_KEY, JSON.stringify([...next]));
  } catch {
    // 忽略存储限制
  }
  for (const fn of pinnedListeners) fn();
}

export function usePinnedConversations(): Set<string> {
  return useSyncExternalStore(
    (cb) => {
      pinnedListeners.add(cb);
      return () => {
        pinnedListeners.delete(cb);
      };
    },
    getPinned,
    () => new Set(),
  );
}

let paneFoldedCache: boolean | null = null;
const paneListeners = new Set<() => void>();

function readBool(key: string, fallback: boolean): boolean {
  try {
    const raw = localStorage.getItem(key);
    if (raw === "true") return true;
    if (raw === "false") return false;
    return fallback;
  } catch {
    return fallback;
  }
}

export function usePaneFolded(): [boolean, () => void, (next: boolean) => void] {
  const value = useSyncExternalStore(
    (cb) => {
      paneListeners.add(cb);
      return () => {
        paneListeners.delete(cb);
      };
    },
    () => (paneFoldedCache ??= readBool(PANE_FOLD_KEY, true)),
    () => true,
  );
  const set = (next: boolean) => {
    paneFoldedCache = next;
    try {
      localStorage.setItem(PANE_FOLD_KEY, String(next));
    } catch {
      // 忽略存储限制
    }
    for (const fn of paneListeners) fn();
  };
  return [value, () => set(!value), set];
}

let activityOpenPref: boolean | null = null;
const activityPrefListeners = new Set<() => void>();
const foldSessionChoices = new Map<string, boolean>();

export function useActivityOpenPref(): [boolean, (open: boolean) => void] {
  const value = useSyncExternalStore(
    (cb) => {
      activityPrefListeners.add(cb);
      return () => {
        activityPrefListeners.delete(cb);
      };
    },
    () => (activityOpenPref ??= readBool(ACTIVITY_OPEN_KEY, false)),
    () => false,
  );
  const set = (next: boolean) => {
    activityOpenPref = next;
    try {
      localStorage.setItem(ACTIVITY_OPEN_KEY, String(next));
    } catch {
      // 忽略存储限制
    }
    for (const fn of activityPrefListeners) fn();
  };
  return [value, set];
}

export function getFoldChoice(key: string): boolean | undefined {
  return foldSessionChoices.get(key);
}

export function setFoldChoice(key: string, open: boolean) {
  foldSessionChoices.set(key, open);
}
