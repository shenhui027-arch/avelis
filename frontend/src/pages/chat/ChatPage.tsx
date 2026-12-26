// 统一 AI 对话页（三段式布局，复刻 Picus AssistantPage）：
// 左：可折叠 ConversationPane（宽屏平滑折叠，窄屏抽屉）｜中：ChatView（TitleBar + 对话区 + ChatComposer）｜右：ContextPanel
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router";

import { t } from "../../i18n";
import { Drawer, cn } from "../../ui";
import { ScheduleDrawer } from "../analysis/AnalysisPage";
import type { ChatComposerSubmit } from "./ChatComposer";
import { ChatView } from "./ChatView";
import { ConversationPane } from "./ConversationPane";
import { updateDraft, usePaneFolded } from "./draftStore";
import { TitleBar } from "./TitleBar";

function useIsNarrow(breakpoint = 1024): boolean {
  const [narrow, setNarrow] = useState(() =>
    typeof window !== "undefined" ? window.innerWidth < breakpoint : false,
  );
  useEffect(() => {
    const mq = window.matchMedia(`(max-width: ${breakpoint - 1}px)`);
    const update = () => setNarrow(mq.matches);
    update();
    mq.addEventListener("change", update);
    return () => mq.removeEventListener("change", update);
  }, [breakpoint]);
  return narrow;
}

export interface ChatPageProps {
  /** 路由前缀：/chat 或 /analysis（由入口决定，默认自动跟随当前路径）。 */
  basePath?: "/chat" | "/analysis";
}

export function ChatPage({ basePath }: ChatPageProps = {}) {
  const { runId } = useParams();
  const location = useLocation();
  const navigate = useNavigate();

  const effectiveBase = basePath ?? (location.pathname.startsWith("/chat") ? "/chat" : "/analysis");
  const buildRunPath = (id: string | undefined) => {
    if (!id) return effectiveBase;
    return effectiveBase === "/chat" ? `/chat/${id}` : `/analysis/runs/${id}`;
  };

  const narrow = useIsNarrow(1024);
  const [folded, toggleFold] = usePaneFolded();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [schedulePayload, setSchedulePayload] = useState<ChatComposerSubmit | null>(null);

  useEffect(() => {
    setDrawerOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    if (!narrow) setDrawerOpen(false);
  }, [narrow]);

  // 兼容通过 location.state.draft 带入的问题草稿
  useEffect(() => {
    const draftText = (location.state as { draft?: string } | null)?.draft;
    if (draftText && !runId) {
      updateDraft(undefined, (cur) => ({ ...cur, text: draftText }));
      navigate(location.pathname + location.search, { replace: true, state: null });
    }
  }, [location.state, location.pathname, location.search, runId, navigate]);

  const paneShown = !narrow && !folded;
  const desktopPane = useRef<HTMLElement>(null);
  const paneButton = useRef<HTMLButtonElement>(null);
  const moveFocus = useRef(false);
  const togglePane = () => {
    moveFocus.current = true;
    toggleFold();
  };
  useLayoutEffect(() => {
    if (!moveFocus.current) return;
    moveFocus.current = false;
    if (!narrow) (folded ? paneButton.current : desktopPane.current?.querySelector("input"))?.focus();
  }, [folded, narrow]);

  const paneContent = (onClose: () => void, closeLabel: string) => (
    <ConversationPane
      currentRunId={runId}
      onSelectRun={(id) => {
        setDrawerOpen(false);
        navigate(buildRunPath(id));
      }}
      onNew={() => {
        setDrawerOpen(false);
        navigate(buildRunPath(undefined));
      }}
      onDeletedCurrent={() => navigate(buildRunPath(undefined))}
      onClose={onClose}
      closeLabel={closeLabel}
    />
  );

  return (
    <div className="flex h-full min-w-0 overflow-hidden bg-base">
      {/* 桌面端可折叠左栏 */}
      {!narrow ? (
        <aside
          aria-label={t("会话列表")}
          ref={desktopPane}
          aria-hidden={folded}
          inert={folded || undefined}
          data-folded={folded || undefined}
          className={cn(
            "shrink-0 overflow-hidden border-r transition-[width,border-color]",
            folded ? "w-0 border-transparent" : "w-64 border-line",
          )}
        >
          <div
            className={cn(
              "h-full transition-[opacity,transform]",
              folded ? "pointer-events-none -translate-x-2 opacity-0" : "translate-x-0 opacity-100",
            )}
          >
            {paneContent(togglePane, t("收起会话栏"))}
          </div>
        </aside>
      ) : null}

      {/* 窄屏左抽屉 */}
      {narrow ? (
        <Drawer
          open={drawerOpen}
          onOpenChange={setDrawerOpen}
          title={t("会话列表")}
          size="md"
        >
          {paneContent(() => setDrawerOpen(false), t("关闭"))}
        </Drawer>
      ) : null}

      {/* 中间对话区 + 右侧证据/上下文区 */}
      <div className="min-w-0 flex-1">
        <ChatView
          runId={runId}
          variant="page"
          narrow={narrow}
          onOpenRun={(nextId) => navigate(buildRunPath(nextId))}
          onOpenSchedule={(payload) => setSchedulePayload(payload)}
          header={(info) => (
            <TitleBar
              conversationId={info.conversationId}
              title={info.title}
              run={info.run}
              busy={info.busy}
              isWelcome={info.isWelcome}
              paneShown={paneShown}
              paneButtonRef={paneButton}
              onOpenPane={narrow ? () => setDrawerOpen(true) : togglePane}
              onNew={info.onNew}
              onDeleted={() => navigate(buildRunPath(undefined))}
              onOpenConvert={info.onOpenConvert}
              contextOpen={info.contextOpen}
              onToggleContext={info.onToggleContext}
              datasetCount={info.datasetCount}
            />
          )}
        />
      </div>

      {schedulePayload ? (
        <ScheduleDrawer
          body={{
            question: schedulePayload.text,
            window: schedulePayload.window,
            ...(schedulePayload.skills.length ? { skills: schedulePayload.skills } : {}),
            ...(schedulePayload.model
              ? { model: schedulePayload.model, reasoning_effort: schedulePayload.reasoning_effort }
              : {}),
          }}
          onClose={() => setSchedulePayload(null)}
        />
      ) : null}
    </div>
  );
}
