// 左侧应用导航的精简“最近对话”入口与“已归档”页：
// 完整分组/置顶/搜索对话栏位于 pages/chat/ConversationPane.tsx；应用侧栏只保留最近 4 条快捷跳转与“查看全部”抽屉，保持侧栏简洁克制。
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type MouseEvent as ReactMouseEvent } from "react";
import { createPortal } from "react-dom";
import { Link, useLocation, useNavigate } from "react-router";

import { api, unwrap, type Schemas } from "../api/client";
import { errorText, useTimeZone } from "../api/hooks";
import { Icon } from "../components/Icon";
import { getEnabledMenuItems, handleMenuKeyDown, restoreOverlayFocus, useOverlay } from "../components/overlay";
import { ConfirmDialog, Dot, Drawer, Empty, QueryState, statusOf, type Tone } from "../components/ui";
import { formatTime } from "../format";
import { t } from "../i18n";
import { EmptyState } from "../ui";

type Conversation = Schemas["AnalysisConversationOut"] & { archived_at?: string | null };

const RUN_TONE: Record<string, Tone> = { running: "info", queued: "info", waiting: "warn", failed: "danger", stopped: "" };
const LIVE = new Set(["queued", "running", "waiting"]);
const SIDEBAR_LIMIT = 4;

export function UnavailableConversation() {
  return (
    <Empty
      icon="ask"
      text={t("无法打开这段对话")}
      action={<Link className="av-btn av-btn--primary" to="/analysis">{t("新建提问")}</Link>}
    />
  );
}

export const useConversations = (archived = false) =>
  useQuery({
    queryKey: ["analysis-conversations", archived],
    refetchInterval: archived ? false : 15_000,
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/analysis/conversations", { params: { query: { archived } }, signal })) as Promise<Conversation[]>,
  });

export const useArchivedCount = () =>
  useQuery({
    queryKey: ["analysis-conversations", "archived-count"],
    staleTime: 30_000,
    queryFn: ({ signal }) => unwrap(api.GET("/api/analysis/conversations/archived-count", { signal })),
    // 旧服务可能把 archived-count 当作会话 ID。异常数据只隐藏计数，不阻断主页面。
    select: count => Number.isSafeInteger(count) && count >= 0 ? count : 0,
  });

const isPlaceholderTitle = (s?: string | null) => {
  const trimmed = s?.trim();
  return !trimmed || trimmed === "分析未完成" || trimmed === "Analysis incomplete";
};

const titleOf = (c: Conversation) =>
  (!isPlaceholderTitle(c.display_title) ? c.display_title!.trim() : undefined) ||
  (!isPlaceholderTitle(c.title) ? c.title.trim() : undefined) ||
  c.question;

function useConversationActions() {
  const qc = useQueryClient();
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["analysis-conversations"] });
    void qc.invalidateQueries({ queryKey: ["analysis-conversation"] });
    void qc.invalidateQueries({ queryKey: ["analysis-runs"] });
  };
  const call = async (p: Promise<unknown>) => {
    await p;
    refresh();
  };
  return {
    rename: (id: string, title: string) =>
      call(
        unwrap(
          api.PATCH("/api/analysis/conversations/{conversation_id}", {
            params: { path: { conversation_id: id } },
            body: { display_title: title },
          }),
        ),
      ),
    archive: (id: string) =>
      call(unwrap(api.POST("/api/analysis/conversations/{conversation_id}/archive", { params: { path: { conversation_id: id } } }))),
    restore: (id: string) =>
      call(unwrap(api.POST("/api/analysis/conversations/{conversation_id}/restore", { params: { path: { conversation_id: id } } }))),
    remove: (id: string) =>
      call(unwrap(api.DELETE("/api/analysis/conversations/{conversation_id}", { params: { path: { conversation_id: id } } }))),
  };
}

type Menu = { c: Conversation; x: number; y: number };

function ContextMenu({
  menu,
  onClose,
  items,
}: {
  menu: Menu;
  onClose: () => void;
  items: { label: string; icon: string; danger?: boolean; disabled?: string; run: () => void }[];
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [opener] = useState(() => document.activeElement as HTMLElement | null);
  const closeAndRestore = () => {
    onClose();
    restoreOverlayFocus(opener);
  };
  useOverlay(true, closeAndRestore);
  useEffect(() => {
    const enabled = getEnabledMenuItems(ref.current);
    (enabled[0] ?? ref.current)?.focus();
  }, []);
  useEffect(() => {
    const outside = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) onClose();
    };
    window.addEventListener("mousedown", outside);
    window.addEventListener("blur", onClose);
    return () => {
      window.removeEventListener("mousedown", outside);
      window.removeEventListener("blur", onClose);
    };
  }, [onClose]);
  const y = Math.min(menu.y, window.innerHeight - 140);
  return createPortal(
    <div
      ref={ref}
      className="av-root av-menu av-ctxmenu"
      role="menu"
      tabIndex={-1}
      style={{ left: menu.x, top: y }}
      onKeyDown={(e) => handleMenuKeyDown(e, ref.current, closeAndRestore)}
    >
      {items.map((it) => (
        <button
          key={it.label}
          type="button"
          role="menuitem"
          className={`av-menu__item${it.danger ? " is-danger" : ""}`}
          disabled={!!it.disabled}
          title={it.disabled}
          onClick={() => {
            onClose();
            it.run();
          }}
        >
          <Icon name={it.icon} small />
          {it.label}
        </button>
      ))}
    </div>,
    document.body,
  );
}

function Toast({ text, action, onDone }: { text: string; action?: { label: string; run: () => void }; onDone: () => void }) {
  const [paused, setPaused] = useState(false);
  const done = useRef(onDone);
  done.current = onDone;
  useEffect(() => {
    if (paused) return;
    const timer = setTimeout(() => done.current(), 8000);
    return () => clearTimeout(timer);
  }, [text, paused]);
  return createPortal(
    <div className="av-root av-toast" role="status" onMouseEnter={() => setPaused(true)} onMouseLeave={() => setPaused(false)}>
      <span>{text}</span>
      {action ? (
        <button
          type="button"
          onClick={() => {
            action.run();
            onDone();
          }}
        >
          {action.label}
        </button>
      ) : null}
    </div>,
    document.body,
  );
}

/** 左侧精简最近对话（展示最近 4 条 + “查看全部”入口，完整分组与置顶在对话页左栏 ConversationPane）。 */
export function RecentConversations() {
  const list = useConversations(false);
  const { data: archivedCount = 0 } = useArchivedCount();
  const location = useLocation();
  const navigate = useNavigate();
  const actions = useConversationActions();
  const [menu, setMenu] = useState<Menu | null>(null);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Conversation | null>(null);
  const [allOpen, setAllOpen] = useState(false);
  const [allQuery, setAllQuery] = useState("");
  const [toast, setToast] = useState<{ text: string; action?: { label: string; run: () => void } } | null>(null);

  const items = list.data ?? [];
  const currentRun =
    location.pathname.match(/^\/analysis\/runs\/([^/]+)/)?.[1] ??
    location.pathname.match(/^\/chat\/([^/]+)/)?.[1];
  const isCurrent = (c: Conversation) => currentRun === c.latest_run_id || currentRun === c.id;
  const open = (e: ReactMouseEvent, c: Conversation) => {
    e.preventDefault();
    e.stopPropagation();
    setMenu({ c, x: e.clientX, y: e.clientY });
  };
  const leaveIfCurrent = (c: Conversation) => {
    if (isCurrent(c)) navigate("/analysis");
  };
  if (!items.length && !archivedCount) return null;

  const recentItems = items.slice(0, SIDEBAR_LIMIT);
  const qLower = allQuery.trim().toLowerCase();
  const filteredAll = items.filter(
    (c) => !qLower || titleOf(c).toLowerCase().includes(qLower) || c.question.toLowerCase().includes(qLower),
  );

  return (
    <>
      <div className="av-sb__sec-row av-sb__label">
        <span>{t("最近对话")}</span>
        {items.length > 0 ? (
          <button type="button" className="av-sb__sec-link" onClick={() => { setAllQuery(""); setAllOpen(true); }}>
            {t("查看全部")}
          </button>
        ) : null}
      </div>
      <div className="av-sb__recent">
        {recentItems.map((c) => {
          const tone: Tone = c.status === "succeeded" ? "ok" : RUN_TONE[c.status] ?? "";
          const stateLabel = c.status === "waiting" ? t("待确认") : statusOf(c.status)[1];
          return renaming === c.id ? (
            <RenameField
              key={c.id}
              initial={titleOf(c)}
              onCancel={() => setRenaming(null)}
              onSave={async (next) => {
                await actions.rename(c.id, next);
                setRenaming(null);
              }}
            />
          ) : (
            <div key={c.id} className="av-sb__rc-row" onContextMenu={(e) => open(e, c)}>
              <Link
                to={`/analysis/runs/${c.latest_run_id}`}
                className="av-sb__rc"
                aria-current={isCurrent(c) ? "page" : undefined}
                title={titleOf(c)}
              >
                <Dot tone={tone} label={stateLabel} className={LIVE.has(c.status) ? "is-live" : undefined} />
                <span>{titleOf(c)}</span>
              </Link>
              <button
                type="button"
                className="av-sb__rc-more"
                aria-label={t("{{title}} 的更多操作", { title: titleOf(c) })}
                onClick={(e) => open(e, c)}
              >
                <Icon name="more" small />
              </button>
            </div>
          );
        })}
        {archivedCount ? (
          <Link
            to="/analysis/archived"
            className="av-sb__rc av-sb__archived"
            aria-current={location.pathname === "/analysis/archived" ? "page" : undefined}
          >
            <Icon name="archive" small />
            <span>{t("已归档 · {{count}}", { count: archivedCount })}</span>
          </Link>
        ) : null}
      </div>

      {menu ? (
        <ContextMenu
          menu={menu}
          onClose={() => setMenu(null)}
          items={[
            { label: t("重命名"), icon: "edit", run: () => setRenaming(menu.c.id) },
            {
              label: t("归档"),
              icon: "archive",
              disabled: LIVE.has(menu.c.status) ? t("正在分析或等待确认，先停止再归档") : undefined,
              run: () => {
                const c = menu.c;
                void actions
                  .archive(c.id)
                  .then(() => {
                    leaveIfCurrent(c);
                    setToast({
                      text: t("已归档“{{title}}”", { title: titleOf(c) }),
                      action: { label: t("撤销"), run: () => void actions.restore(c.id) },
                    });
                  })
                  .catch((e) => setToast({ text: errorText(e) }));
              },
            },
            {
              label: t("删除"),
              icon: "trash",
              danger: true,
              disabled: LIVE.has(menu.c.status) ? t("正在分析或等待确认，先停止再删除") : undefined,
              run: () => setDeleting(menu.c),
            },
          ]}
        />
      ) : null}

      {deleting ? (
        <DeleteDialog
          c={deleting}
          onCancel={() => setDeleting(null)}
          onDone={() => {
            leaveIfCurrent(deleting);
            setToast({ text: t("已删除“{{title}}”", { title: titleOf(deleting) }) });
            setDeleting(null);
          }}
          remove={actions.remove}
        />
      ) : null}

      {allOpen ? (
        <Drawer title={t("全部对话")} onClose={() => setAllOpen(false)}>
          <div className="av-stack">
            <div className="av-archived__bar">
              <span className="av-archived__search">
                <Icon name="search" small />
                <input
                  type="search"
                  value={allQuery}
                  placeholder={t("搜索对话…")}
                  aria-label={t("搜索对话…")}
                  onChange={(e) => setAllQuery(e.target.value)}
                />
              </span>
              {archivedCount ? (
                <Link to="/analysis/archived" className="av-btn av-btn--ghost av-btn--sm" onClick={() => setAllOpen(false)}>
                  <Icon name="archive" small />
                  {t("已归档 · {{count}}", { count: archivedCount })}
                </Link>
              ) : null}
            </div>
            {filteredAll.length === 0 ? (
              <Empty text={t("没有匹配的对话")} compact />
            ) : (
              <div className="av-analysis__list">
                {filteredAll.map((c) => (
                  <Link
                    key={c.id}
                    to={`/analysis/runs/${c.latest_run_id}`}
                    className="av-row av-archived__row"
                    onClick={() => setAllOpen(false)}
                  >
                    <span className="av-row__main">
                      <span className="av-row__title">{titleOf(c)}</span>
                      <span className="av-row__meta">
                        {t("{{count}} 轮", { count: c.turn_count })}
                        {c.trigger === "mcp" ? t(" · 来自 MCP") : ""}
                      </span>
                    </span>
                    <Dot tone={c.status === "succeeded" ? "ok" : RUN_TONE[c.status] ?? ""} label={statusOf(c.status)[1]} />
                  </Link>
                ))}
              </div>
            )}
          </div>
        </Drawer>
      ) : null}
      {toast ? <Toast text={toast.text} action={toast.action} onDone={() => setToast(null)} /> : null}
    </>
  );
}

function DeleteDialog({
  c,
  onCancel,
  onDone,
  remove,
}: {
  c: Conversation;
  onCancel: () => void;
  onDone: () => void;
  remove: (id: string) => Promise<void>;
}) {
  return (
    <ConfirmDialog
      title={t("删除这段对话？")}
      danger
      confirm={t("删除")}
      body={t("“{{title}}”的 {{count}} 轮分析、过程记录和数据集会被永久删除，不能恢复。已保存的个人经验和提交的关联路径不受影响。", {
        title: titleOf(c),
        count: c.turn_count,
      })}
      onCancel={onCancel}
      onConfirm={async () => {
        await remove(c.id);
        onDone();
      }}
    />
  );
}

function RenameField({ initial, onSave, onCancel }: { initial: string; onSave: (t: string) => Promise<void>; onCancel: () => void }) {
  const [text, setText] = useState(initial);
  const [busy, setBusy] = useState(false);
  return (
    <form
      className="av-sb__rename"
      onSubmit={async (e) => {
        e.preventDefault();
        if (busy) return;
        setBusy(true);
        try {
          await onSave(text.trim());
        } catch {
          setBusy(false);
        }
      }}
    >
      <input
        autoFocus
        value={text}
        maxLength={80}
        aria-label={t("对话名称")}
        disabled={busy}
        onFocus={(e) => e.currentTarget.select()}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing || e.keyCode === 229) return;
          if (e.key === "Escape") {
            e.preventDefault();
            e.stopPropagation();
            onCancel();
          }
        }}
        onBlur={() => {
          if (!busy) onCancel();
        }}
      />
    </form>
  );
}

export function ArchivedConversations() {
  const list = useConversations(true);
  const tz = useTimeZone();
  const actions = useConversationActions();
  const [q, setQ] = useState("");
  const [deleting, setDeleting] = useState<Conversation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const allArchived = list.data ?? [];
  const items = allArchived.filter((c) => titleOf(c).toLowerCase().includes(q.trim().toLowerCase()));
  const isArchivedEmpty = list.isSuccess && allArchived.length === 0;

  return (
    <section className="av-archived">
      {allArchived.length > 0 ? (
        <div className="av-archived__bar">
          <span className="av-archived__search">
            <Icon name="search" small />
            <input
              type="search"
              value={q}
              placeholder={t("搜索已归档的对话")}
              aria-label={t("搜索已归档的对话")}
              onChange={(e) => setQ(e.target.value)}
            />
          </span>
        </div>
      ) : null}
      {error ? <div className="av-banner av-banner--danger" role="alert">{error}</div> : null}
      {isArchivedEmpty ? (
        <EmptyState
          bordered
          icon={<Icon name="archive" />}
          title={t("暂无已归档对话")}
          description={t("在左侧对话上右键或点击菜单可以归档")}
          actions={<Link className="av-btn av-btn--secondary av-btn--sm" to="/analysis">{t("开始问数")}</Link>}
        />
      ) : (
        <QueryState
          query={list}
          rows={3}
          isEmpty={(data) => data.length === 0}
          emptyText={t("暂无已归档对话")}
        >
          {() =>
            !items.length ? (
              <EmptyState bordered size="sm" icon={<Icon name="search" />} title={t("没有匹配的对话")} />
            ) : (
              <div className="av-analysis__list">
                {items.map((c) => (
                  <div key={c.id} className="av-row av-archived__row">
                    <Link to={`/analysis/runs/${c.latest_run_id}`} className="av-row__main">
                      <span className="av-row__title">{titleOf(c)}</span>
                      <span className="av-row__meta">
                        {t("{{count}} 轮 · 最近 {{time}}", { count: c.turn_count, time: formatTime(c.updated_at, tz) })}
                        {c.archived_at ? t(" · 归档于 {{time}}", { time: formatTime(c.archived_at, tz) }) : ""}
                      </span>
                    </Link>
                    <span className="av-actions">
                      <button
                        type="button"
                        className="av-btn av-btn--secondary av-btn--sm"
                        onClick={() => actions.restore(c.id).catch((e) => setError(errorText(e)))}
                      >
                        <Icon name="refresh" small />
                        {t("恢复")}
                      </button>
                      <button
                        type="button"
                        className="av-btn av-btn--ghost av-btn--sm av-archived__delete"
                        onClick={() => setDeleting(c)}
                      >
                        <Icon name="trash" small />
                        {t("删除")}
                      </button>
                    </span>
                  </div>
                ))}
              </div>
            )
          }
        </QueryState>
      )}
      {deleting ? (
        <DeleteDialog c={deleting} onCancel={() => setDeleting(null)} onDone={() => setDeleting(null)} remove={actions.remove} />
      ) : null}
    </section>
  );
}
