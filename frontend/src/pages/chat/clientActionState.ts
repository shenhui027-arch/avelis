import type { ClientActionExecutionOutcome, ClientActionItem, ClientActionStatus } from "../../layout/clientTools";
import type { ClientActionResultPayload } from "./chatApi";

type Send = (runId: string, receipt: ClientActionResultPayload) => Promise<unknown>;
type Key = Pick<ClientActionItem, "action_id" | "tool">;

export interface ActionState {
  key: string;
  runId: string;
  status: ClientActionStatus;
  busy: boolean;
  feedback?: string;
  retry?: () => void;
  undo?: () => void;
  undoLabel?: string;
}

// Both the transcript and global bar observe the same action. A retry only resends
// the receipt; it never invokes a host callback twice.
export function createActionStore() {
  const states = new Map<string, ActionState>();
  const listeners = new Set<() => void>();
  let stack: { key: string; canUndo?: () => boolean }[] = [];
  const keyOf = (runId: string, action: Key) => JSON.stringify([runId, action.action_id]);
  const notify = () => { for (const listener of listeners) listener(); };
  const top = () => states.get(stack[stack.length - 1]?.key);
  const retryable = () => Array.from(states.values()).find(state => state.retry && !state.busy);
  const update = (state: ActionState) => {
    states.set(state.key, state);
    if (states.size > 200) {
      for (const [key, previous] of states) {
        if (!previous.busy && !previous.retry && !stack.some(item => item.key === key)) {
          states.delete(key);
          break;
        }
      }
    }
    notify();
  };

  async function perform(
    runId: string, action: Key, execute: () => Promise<ClientActionExecutionOutcome> | ClientActionExecutionOutcome,
    send: Send, failureMessage: string, reject = false,
  ) {
    const key = keyOf(runId, action);
    if (states.has(key)) return;
    const pending: ActionState = { key, runId, status: "pending", busy: true };
    update(pending);
    let result: ClientActionExecutionOutcome;
    try {
      result = await execute();
    } catch {
      result = { ok: false, message: failureMessage };
    }
    if (states.get(key) !== pending) return;
    const status = reject ? "rejected" : result.ok ? "applied" : "failed";
    const entry: ActionState = { key, runId, status, busy: false, feedback: result.message };

    async function persist(next: ActionState, payload: ClientActionResultPayload) {
      const saving = { ...next, busy: true, retry: undefined };
      update(saving);
      try {
        await send(runId, payload);
        if (states.get(key) === saving) update(next);
      } catch {
        if (states.get(key) === saving) {
          const failed: ActionState = { ...next, retry: () => {
            if (states.get(key) === failed) void persist(next, payload);
          } };
          update(failed);
        }
      }
    }

    const undo = result.undo;
    if (status === "applied" && undo && result.canUndo?.() !== false) {
      entry.undoLabel = result.undoLabel;
      entry.undo = async () => {
        if (top() !== entry || result.canUndo?.() === false) return;
        stack.pop();
        const reversed: ActionState = { key, runId, status: "undone", busy: false };
        try {
          const completed = undo();
          if (completed) await completed;
        } catch {
          if (states.get(key) === entry) update({ ...entry, undo: undefined, feedback: failureMessage });
          return;
        }
        if (states.get(key) !== entry) return;
        void persist(reversed, { action_id: action.action_id, tool: action.tool, status: "undone" });
      };
      stack.push({ key, canUndo: result.canUndo });
      if (stack.length > 20) {
        const old = states.get(stack.shift()!.key);
        if (old && !old.busy && !old.retry) update({ ...old, undo: undefined });
      }
    }
    await persist(entry, {
      action_id: action.action_id, tool: action.tool, status,
      message: result.message.slice(0, 500), metadata: result.metadata,
    });
  }

  return {
    perform,
    get: (runId: string, action: Key) => states.get(keyOf(runId, action)),
    top,
    retryable,
    pruneUndos() {
      const active = stack.filter(item => item.canUndo?.() !== false);
      if (active.length !== stack.length) {
        stack = active;
        notify();
      }
    },
    dismiss(key: string) {
      const entry = states.get(key);
      if (!entry || entry.busy || entry.retry) return;
      stack = stack.filter(item => item.key !== key);
      update({ ...entry, undo: undefined });
    },
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    clear() { states.clear(); stack = []; notify(); },
  };
}

export const actionStore = createActionStore();
