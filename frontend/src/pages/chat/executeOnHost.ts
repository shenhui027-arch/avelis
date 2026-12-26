import { t } from "../../i18n";
import { executeClientAction, type ClientActionItem, type ClientActionRuntime } from "../../layout/clientTools";
import { hostContextRegistry, type HostActionHandlers } from "../../layout/hostContext";
import type { ChatRun } from "./chatApi";
import { actionStore } from "./clientActionState";

const capability = {
  set_dashboard_filter: "setDashboardFilter",
  focus_lineage_node: "focusLineageNode",
  open_version_diff: "openVersionDiff",
  draft_dashboard_card: "draftDashboardCard",
  stage_batch_review: "stageBatchReview",
} as const satisfies Record<string, keyof HostActionHandlers>;

function draftSource(run: ChatRun, args: ClientActionItem["args"]): ClientActionRuntime["draftSource"] {
  if (args.dataset_ref) {
    const data = run.datasets?.find(d => d.ref === args.dataset_ref);
    if (!data || data.restricted || data.kind !== "governed" || data.inputs?.length ||
        (args.answer_id && args.answer_id !== data.answer_id)) return;
    return { type: "dataset", run_id: run.id, dataset_seq: data.seq };
  }
  const answer = run.answer;
  if (answer && answer.id === args.answer_id && answer.status === "answered") {
    return { type: "answer", answer_id: answer.id };
  }
}

// A navigation unmounts the transcript. Wait outside the component and apply
// once to the requested route, never to a stale registration or a new session.
export async function executeOnHost(run: ChatRun, action: ClientActionItem, runtime: ClientActionRuntime) {
  const pending = actionStore.get(run.id, action);
  if (action.tool === "draft_dashboard_card") {
    const source = draftSource(run, action.args);
    if (!source) return { ok: false, message: t("当前分析没有可固定的对应数据") };
    runtime = { ...runtime, draftSource: source };
  }
  const apply = (currentPath: string) => {
    const canUndo = hostContextRegistry.captureOwner();
    const outcome = executeClientAction(action, {
      ...runtime, currentPath, hostHandlers: hostContextRegistry.getHandlers(),
    });
    return outcome.undo ? { ...outcome, canUndo } : outcome;
  };
  if (action.tool === "navigate_to") {
    // The data router resolves after navigation. Never acknowledge a rejected or interrupted transition.
    let landing: Promise<void> | undefined;
    const visit = async (to: string) => {
      const target = new URL(to, window.location.href);
      const defaultPath: Record<string, string> = {
        "/catalog": "/catalog/metrics", "/settings": "/settings/datasources", "/skills": "/skills/market",
      };
      await runtime.navigate(to);
      if (window.location.href !== target.href && window.location.pathname !== defaultPath[target.pathname]) {
        throw new Error("Navigation did not reach the requested page");
      }
    };
    const result = executeClientAction(action, {
      ...runtime, navigate: to => { landing = visit(to); return landing; },
    });
    await landing;
    return result;
  }
  const result = apply(runtime.currentPath);
  const target = result.targetPath;
  if (!target) return result;
  const path = target.split("?")[0];
  const key = capability[action.tool];
  if (runtime.currentPath.split("?")[0] !== path) await runtime.navigate(target);
  const stillRequested = () => window.location.pathname === path && actionStore.get(run.id, action) === pending;
  if (!stillRequested()) return result;
  const ready = await new Promise<boolean>(resolve => {
    const finish = (ok: boolean) => {
      clearTimeout(timer);
      unsubscribe();
      window.removeEventListener("popstate", check);
      resolve(ok);
    };
    const check = () => {
      if (!stillRequested()) finish(false);
      else if (hostContextRegistry.getHandlers()?.[key]) finish(true);
    };
    window.addEventListener("popstate", check);
    const unsubscribe = hostContextRegistry.subscribe(check);
    const timer = setTimeout(() => finish(false), 8000);
    check();
  });
  if (!ready || !stillRequested()) return result;
  return apply(target);
}
