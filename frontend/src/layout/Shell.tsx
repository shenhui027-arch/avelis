import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "motion/react";
import { lazy, Suspense, useEffect, useRef, useState, type ReactNode } from "react";
import { Link, Navigate, NavLink, Outlet, useLocation, useNavigate } from "react-router";

import { api, logout, unwrap } from "../api/client";
import { useAnalysisTasks, useAppSettings, useDatasources } from "../api/hooks";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { Icon } from "../components/Icon";
import { Logo, LogoMark } from "../components/Logo";
import { useOverlay, usePopover } from "../components/overlay";
import { isImeComposing } from "../components/shortcuts";
import { RecentConversations } from "./Conversations";
import { PageHeader, Plat, Skeleton } from "../components/ui";
import { formatTime } from "../format";
import { t } from "../i18n";
import { MEDIA } from "./breakpoints";
import { LanguageMenuGroup } from "../i18n/LanguageMenu";
import { setThemePref, useThemePref, type ThemePref } from "../theme";

const CommandPalette = lazy(() =>
  import("../components/CommandPalette").then((m) => ({ default: m.CommandPalette })),
);

// 侧边栏：品牌、数据源、新问题、主导航、我的（经验与定时任务）、最近对话，底部是设置、通知与用户菜单。
// 收起后只留图标（72px），偏好存在本机浏览器。

const NAV: { to: string; label: string; icon: string; mod: string; end?: boolean }[] = [
  { to: "/", label: t("工作台"), icon: "home", mod: "collect", end: true },
  { to: "/analysis", label: t("问数"), icon: "ask", mod: "ask" },
  { to: "/dashboards", label: t("看板"), icon: "chart", mod: "ask" },
  { to: "/lineage", label: t("血缘"), icon: "lineage", mod: "lineage" },
  { to: "/catalog", label: t("目录"), icon: "catalog", mod: "catalog" },
  { to: "/changes", label: t("变更"), icon: "change", mod: "change" },
  { to: "/skills", label: t("技能"), icon: "skill", mod: "ask" },
];

export function useMe() {
  return useQuery({ queryKey: ["me"], queryFn: ({ signal }) => unwrap(api.GET("/api/me", { signal })), retry: false });
}

export function useRoles(): Set<string> {
  return new Set(useMe().data?.roles ?? []);
}

/** 未登录时去登录页，并记住要访问的页面。 */
export function RequireLogin({ children }: { children: ReactNode }) {
  const location = useLocation();
  const me = useMe();
  if (me.isPending) return null;
  if (!me.data) return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  if (me.data.must_change_password && !location.pathname.startsWith("/account/password")) {
    return <Navigate to="/account/password" replace state={{ from: location.pathname + location.search }} />;
  }
  return <>{children}</>;
}

/** 向上弹出的菜单：从按钮处升起，收起时更快 */
const MENU_MOTION = {
  initial: { opacity: 0, y: 6, scale: 0.98 }, animate: { opacity: 1, y: 0, scale: 1 },
  exit: { opacity: 0, y: 4, scale: 0.98, transition: { duration: 0.14 } }, style: { transformOrigin: "bottom left" },
} as const;

/** 当前导航项的底块：同一个 layoutId，切换页面时从上一项滑到新项。 */
function NavPill({ active }: { active: boolean }) {
  return active ? <motion.span layoutId="av-sb-pill" className="av-sb__pill" aria-hidden /> : null;
}

const ROLE_LABEL: Record<string, string> = { admin: t("管理员"), steward: t("维护者"), reviewer: t("复核者"), analyst: t("查询者") };
const THEMES: [ThemePref, string][] = [["system", t("跟随系统")], ["dark", t("深色")], ["light", t("浅色")]];

function UserMenu() {
  const me = useMe();
  const tz = useAppSettings().data?.business_timezone;
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const theme = useThemePref();
  const { open, setOpen, ref, triggerRef, menuRef, onTriggerKeyDown, onMenuKeyDown } = usePopover();
  if (!me.data) return null;
  const u = me.data;
  return (
    <div className="av-usermenu av-sb__user" ref={ref}>
      <button ref={triggerRef} type="button" className="av-sb__me" aria-haspopup="menu" aria-expanded={open} title={u.display_name}
        onClick={() => setOpen(!open)} onKeyDown={onTriggerKeyDown}>
        <span className="av-avatar">{u.display_name.slice(0, 1)}</span>
        <span className="av-sb__label av-sb__who"><b>{u.display_name}</b>
          <span>{u.roles.map((r) => ROLE_LABEL[r] ?? r).join(" · ")}</span></span>
      </button>
      <AnimatePresence>{open ? (
        <motion.div ref={menuRef} className="av-menu av-menu--up" role="menu" tabIndex={-1} onKeyDown={onMenuKeyDown} data-motion {...MENU_MOTION}>
          <div className="av-menu__head">
            <b>{u.display_name}</b>
            <span className="av-mono">{u.username}</span>
            {tz ? <span>{t("业务时区 {{tz}}", { tz })}</span> : null}
          </div>
          <div className="av-menu__group" role="group" aria-label={t("主题")}>
            {THEMES.map(([value, label]) => (
              <button key={value} type="button" role="menuitemradio" aria-checked={theme === value}
                className="av-menu__item" onClick={() => setThemePref(value)}>
                <Icon name={theme === value ? "check" : "palette"} />{label}
              </button>
            ))}
          </div>
          <LanguageMenuGroup />
          <button type="button" role="menuitem" className="av-menu__item"
            onClick={() => { setOpen(false); navigate("/account/security"); }}>
            <Icon name="shield" />{t("账号安全")}
          </button>
          <button type="button" role="menuitem" className="av-menu__item"
            onClick={() => { setOpen(false); navigate("/account/password"); }}>
            <Icon name="lock" />{t("修改密码")}
          </button>
          <button type="button" role="menuitem" className="av-menu__item"
            onClick={async () => {
              try {
                await logout();
              } finally {
                // 先取消进行中的查询再清缓存：下一个登录的账号不会看到上一个账号的数据
                await queryClient.cancelQueries();
                queryClient.clear();
                navigate("/login", { replace: true });
              }
            }}>
            <Icon name="logout" />{t("退出登录")}
          </button>
        </motion.div>
      ) : null}</AnimatePresence>
    </div>
  );
}

/** 站内通知（定时分析完成、失败、任务暂停及原因）：未读计数，点开后标为已读并跳到链接。 */
function NotificationBell() {
  const me = useMe();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { open, setOpen, ref, triggerRef, menuRef, onTriggerKeyDown, onMenuKeyDown } = usePopover();
  const list = useQuery({ queryKey: ["notifications"], queryFn: ({ signal }) => unwrap(api.GET("/api/notifications", { signal })),
    enabled: !!me.data, refetchInterval: 60_000 });
  const items = list.data ?? [];
  const unread = items.filter((n) => !n.read_at).length;
  return (
    <div className="av-usermenu av-notices" ref={ref}>
      <button ref={triggerRef} type="button" className="av-sb__icon" aria-haspopup="menu" aria-expanded={open}
        aria-label={unread ? t("通知（{{count}} 条未读）", { count: unread }) : t("通知")} onClick={() => setOpen(!open)} onKeyDown={onTriggerKeyDown}>
        <Icon name="bell" />
        {unread ? <span className="av-notices__count">{unread > 99 ? "99+" : unread}</span> : null}
      </button>
      <AnimatePresence>{open ? (
        <motion.div ref={menuRef} className="av-menu av-menu--up" role="menu" tabIndex={-1} onKeyDown={onMenuKeyDown} data-motion {...MENU_MOTION}>
          {items.length === 0 ? <div className="av-menu__head">{t("没有通知")}</div> : null}
          {items.slice(0, Math.max(30, unread)).map((n) => ( // 后端未读优先：未读的都能看到
            <button key={n.id} type="button" role="menuitem" className="av-menu__item av-notice"
              data-unread={!n.read_at} onClick={async () => {
                setOpen(false);
                if (!n.read_at) {
                  await api.POST("/api/notifications/{notification_id}/read",
                    { params: { path: { notification_id: n.id } } });
                  await queryClient.invalidateQueries({ queryKey: ["notifications"] });
                }
                if (n.link) navigate(n.link);
              }}>
              <b>{n.title}</b>
              {n.body ? <span>{n.body}</span> : null}
              <span>{formatTime(n.created_at)}</span>
            </button>
          ))}
        </motion.div>
      ) : null}</AnimatePresence>
    </div>
  );
}


// 手机宽度（<768）侧栏移出屏幕，由顶栏的菜单按钮拉出抽屉；平板宽度（<1024）在未保存偏好时自动收起为图标栏
const COMPACT = MEDIA.mobile;
const NARROW = MEDIA.tablet;

function savedCollapsed(): boolean | null {
  try {
    const saved = localStorage.getItem("avelis.sidebar");
    return saved ? saved === "collapsed" : null;
  } catch {
    return null; // 拿不到存储时按屏宽决定
  }
}

function useCollapsed() {
  const [compact, setCompact] = useState(() => window.matchMedia(COMPACT).matches);
  const [collapsed, setCollapsed] = useState(() =>
    window.matchMedia(COMPACT).matches ? true : (savedCollapsed() ?? window.matchMedia(NARROW).matches));
  useEffect(() => {
    const compactMedia = window.matchMedia(COMPACT);
    const narrowMedia = window.matchMedia(NARROW);
    const syncCompact = () => {
      setCompact(compactMedia.matches);
      setCollapsed(compactMedia.matches ? true : (savedCollapsed() ?? narrowMedia.matches));
    };
    const follow = () => { if (!compactMedia.matches && savedCollapsed() === null) setCollapsed(narrowMedia.matches); };
    compactMedia.addEventListener("change", syncCompact);
    narrowMedia.addEventListener("change", follow);
    return () => {
      compactMedia.removeEventListener("change", syncCompact);
      narrowMedia.removeEventListener("change", follow);
    };
  }, []);
  return [compact || collapsed, setCollapsed, compact] as const;
}

function Sidebar({ onOpenCommand }: { onOpenCommand: () => void }) {
  const navigate = useNavigate();
  const location = useLocation();
  const sources = useDatasources();
  const tasks = useAnalysisTasks();
  const [wideCollapsed, setCollapsed, compact] = useCollapsed();
  // 窄屏默认收起，可临时展开为浮层（保留最近对话入口）；切换页面、点外部或按 Esc 收回
  const [overlay, setOverlay] = useState(false);
  const collapsed = compact ? !overlay : wideCollapsed;
  useEffect(() => { setOverlay(false); }, [location.pathname, compact]);
  useOverlay(compact && overlay, () => setOverlay(false));
  const allSources = sources.data ?? [];
  const failedSources = allSources.filter((d) => d.last_run?.status === "failed");
  const primary = failedSources[0] ?? allSources.find((d) => d.engine.capabilities.includes("query")) ?? allSources[0];
  const ok = failedSources.length > 0 ? false : (primary?.last_run ? primary.last_run.status === "succeeded" : null);
  const wsTitle = failedSources.length > 0
    ? t("采集失败：{{names}}", { names: failedSources.map((d) => d.name).join("、") })
    : t("数据源与最近一次采集");
  const wsSummary = failedSources.length > 1
    ? t("{{count}} 个数据源异常", { count: failedSources.length })
    : failedSources.length === 1
      ? t("采集失败")
      : ok === null
        ? t("尚未采集")
        : allSources.length > 1
          ? t("{{count}} 个数据源正常", { count: allSources.length })
          : t("采集正常");
  const toggle = () => {
    if (compact) { setOverlay(!overlay); return; }
    setCollapsed(!collapsed);
    try {
      localStorage.setItem("avelis.sidebar", collapsed ? "open" : "collapsed");
    } catch {
      // 拿不到存储时只在本次生效
    }
  };
  return (
    <>
    {compact && overlay ? <div className="av-sb__scrim" aria-hidden="true" onClick={() => setOverlay(false)} /> : null}
    {compact ? (
      <header className="av-mtop">
        <button type="button" className="av-mtop__btn" onClick={() => setOverlay(true)} aria-label={t("打开导航")} aria-expanded={overlay}>
          <Icon name="menu" />
        </button>
        <Link to="/" className="av-mtop__logo" aria-label={t("Avelis 工作台")}><LogoMark size={24} /></Link>
        <span className="av-mtop__title">{routeTitle(location.pathname, location.search)}</span>
        <button type="button" className="av-mtop__btn av-mtop__btn--primary" onClick={() => navigate("/analysis")} aria-label={t("新建提问")}>
          <Icon name="plus" />
        </button>
      </header>
    ) : null}
    <nav className={`av-sb${collapsed ? " is-collapsed" : ""}${compact ? " is-drawer" : ""}${compact && overlay ? " is-overlay" : ""}`} aria-label={t("主导航")}
      inert={compact && !overlay ? true : undefined}>
      <div className="av-sb__brand">
        <Link to="/" aria-label={t("Avelis 工作台")}>{collapsed ? <LogoMark size={28} /> : <Logo size={28} />}</Link>
        <button type="button" className="av-sb__icon av-sb__toggle" onClick={toggle}
          aria-label={collapsed ? t("展开侧边栏") : t("收起侧边栏")} aria-expanded={!collapsed}>
          <Icon name="sidebar" />
        </button>
      </div>
      {primary ? (
        <Link className="av-sb__ws" to={`/settings/datasources/${primary.id}`} title={wsTitle}>
          <Plat kind={primary.kind} />
          <span className="av-sb__label">{primary.name}
            <small><span className={`av-dot${ok === null ? "" : ok ? " av-dot--ok" : " av-dot--danger"}`} />
              {wsSummary}</small></span>
        </Link>
      ) : null}
      <button type="button" className="av-sb__new" onClick={() => navigate("/analysis")} title={t("新建提问")}>
        <Icon name="plus" /><span className="av-sb__label">{t("新建提问")}</span>
      </button>
      <button type="button" className="av-sb__cmd" onClick={onOpenCommand} title={t("命令面板")}>
        <Icon name="search" small />
        <span className="av-sb__label">{t("快速跳转")}</span>
        <kbd className="av-kbd av-sb__label">⌘K</kbd>
      </button>
      {NAV.map((n) => n.to === "/analysis" ? (
        // 问数下的经验与定时任务归“我的”，这里只在对话相关页面高亮
        <Link key={n.to} to={n.to} className={`av-sb__nv tone-${n.mod}`} data-mod={n.mod} title={n.label}
          aria-current={/^\/analysis\/?(runs(\/.*)?)?$/.test(location.pathname) ? "page" : undefined}>
          <NavPill active={/^\/analysis\/?(runs(\/.*)?)?$/.test(location.pathname)} />
          <Icon name={n.icon} /><span className="av-sb__label">{n.label}</span>
        </Link>
      ) : (
        <NavLink key={n.to} to={n.to} end={n.end} className={`av-sb__nv tone-${n.mod}`} data-mod={n.mod} title={n.label}>
          {({ isActive }) => <><NavPill active={isActive} /><Icon name={n.icon} /><span className="av-sb__label">{n.label}</span></>}
        </NavLink>
      ))}
      <div className="av-sb__sec av-sb__label">{t("我的")}</div>
      <NavLink to="/analysis/experiences" className="av-sb__nv tone-ask" data-mod="ask" title={t("个人经验")}>
        {({ isActive }) => <><NavPill active={isActive} /><Icon name="chip" /><span className="av-sb__label">{t("个人经验")}</span></>}
      </NavLink>
      <NavLink to="/analysis/tasks" className="av-sb__nv tone-ask" data-mod="ask" title={t("定时任务")}>
        {({ isActive }) => <><NavPill active={isActive} /><Icon name="refresh" /><span className="av-sb__label">{t("定时任务")}</span>{tasks.data?.length ? <i className="av-sb__label">{tasks.data.length}</i> : null}</>}
      </NavLink>
      {collapsed ? null : <RecentConversations />}
      <span className="av-sb__spacer" />
      <NavLink to="/settings" className="av-sb__nv" title={t("设置")}>
        {({ isActive }) => <><NavPill active={isActive} /><Icon name="settings" /><span className="av-sb__label">{t("设置")}</span></>}
      </NavLink>
      <div className="av-sb__foot">
        <UserMenu />
        <NotificationBell />
      </div>
    </nav>
    </>
  );
}

function routeTitle(pathname: string, search: string): string {
  if (pathname === "/") return t("工作台");
  if (pathname.startsWith("/lineage/import")) return t("导入血缘");
  if (pathname.startsWith("/lineage")) return t("血缘图");
  if (pathname.startsWith("/catalog/metrics")) return t("指标口径");
  if (pathname.startsWith("/catalog/assets")) return t("数据资产");
  if (pathname.startsWith("/catalog/domains")) return t("业务域", { context: "list" });
  if (pathname.startsWith("/catalog/joins")) return t("关联路径");
  if (pathname.startsWith("/catalog/queries")) return t("标准查询", { context: "list" });
  if (pathname.startsWith("/catalog")) return t("目录");
  if (pathname.startsWith("/changes")) {
    return new URLSearchParams(search).get("view") === "records" ? t("变更记录") : t("变更集");
  }
  if (pathname.startsWith("/skills/mine")) return t("我的技能");
  if (pathname.startsWith("/skills/review")) return t("技能审核");
  if (pathname.startsWith("/skills")) return t("技能市场");
  if (pathname.startsWith("/analysis/experiences")) return t("个人经验");
  if (pathname.startsWith("/analysis/tasks")) return t("定时任务");
  if (pathname.startsWith("/analysis/archived")) return t("已归档对话");
  if (pathname.startsWith("/analysis") || pathname.startsWith("/ask")) return t("问数与分析");
  if (pathname.startsWith("/dashboards")) return t("看板");
  if (pathname.startsWith("/settings/datasources")) return t("数据源");
  if (pathname.startsWith("/settings/models")) return t("模型配置");
  if (pathname.startsWith("/settings/users")) return t("用户");
  if (pathname.startsWith("/settings/calendar")) return t("业务日历");
  if (pathname.startsWith("/settings/webhooks")) return t("通知订阅");
  if (pathname.startsWith("/settings/mcp")) return t("MCP 接入");
  if (pathname.startsWith("/settings/auth")) return t("认证与品牌");
  if (pathname.startsWith("/settings/audit")) return t("审计与验真");
  if (pathname.startsWith("/settings/system")) return t("系统状态");
  if (pathname.startsWith("/account/security")) return t("账号安全");
  return "Avelis";
}

export function Shell() {
  const location = useLocation();
  const me = useMe();
  const roles = useRoles();
  const [cmdOpen, setCmdOpen] = useState(false);

  useEffect(() => {
    const title = routeTitle(location.pathname, location.search);
    document.title = title === "Avelis" ? "Avelis" : `${title} · Avelis`;
  }, [location.pathname, location.search]);

  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (isImeComposing(e)) return;
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  if (me.isPending) return null;
  if (!me.data) return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  // 首次登录或密码被重置：先设置新密码
  if (me.data.must_change_password) return <Navigate to="/account/password" replace state={{ from: location.pathname }} />;
  return (
    <div className="av-root av-app">
      <a href="#av-main" className="av-skip">{t("跳到主要内容")}</a>
      <Sidebar onOpenCommand={() => setCmdOpen(true)} />
      <main id="av-main" tabIndex={-1} className="av-main">
        <div className="av-route">
          <ErrorBoundary resetKey={location.pathname + location.search} label={t("页面渲染异常")}>
            <Suspense fallback={<div className="av-page"><Skeleton rows={4} /></div>}>
              <Outlet />
            </Suspense>
          </ErrorBoundary>
        </div>
      </main>
      <Suspense fallback={null}>
        {cmdOpen ? <CommandPalette open={cmdOpen} onClose={() => setCmdOpen(false)} roles={roles} /> : null}
      </Suspense>
    </div>
  );
}

export type SettingsTabKey = "datasources" | "models" | "users" | "calendar" | "webhooks" | "mcp" | "auth" | "audit" | "system";

function settingsLabel(key: SettingsTabKey): string {
  return {
    datasources: t("数据源"), models: t("模型配置"), users: t("用户"), calendar: t("业务日历"), webhooks: t("通知订阅"),
    mcp: t("MCP 接入"), auth: t("认证与品牌"), audit: t("审计与验真"), system: t("系统状态"),
  }[key];
}

/** 设置各分区的统一页头：层级“工作台 / 设置 / 分区”、标题“设置”、分区切换；meta 跟在分区切换后，children 是右侧操作。 */
export function SettingsHeader({ current, meta, children }: { current: SettingsTabKey; meta?: ReactNode; children?: ReactNode }) {
  return (
    <PageHeader crumbs={{ back: { label: t("工作台"), to: "/" }, items: [t("设置"), settingsLabel(current)] }}
      title={t("设置")} meta={<><SettingsTabs current={current} />{meta}</>}>
      {children}
    </PageHeader>
  );
}

export function SettingsTabs({ current }: { current: SettingsTabKey }) {
  const me = useMe();
  const roles = useRoles();
  const isAdmin = roles.has("admin");
  const isSteward = isAdmin || roles.has("steward");
  const canViewUsers = isAdmin || roles.has("steward") || roles.has("reviewer");
  const items = ([
    ["datasources", t("数据源"), true],
    ["models", t("模型配置"), isSteward],
    ["users", t("用户"), canViewUsers],
    ["calendar", t("业务日历"), true],
    ["webhooks", t("通知订阅"), isAdmin],
    ["mcp", t("MCP 接入"), true],
    ["auth", t("认证与品牌"), isAdmin],
    ["audit", t("审计与验真"), isAdmin],
    ["system", t("系统状态"), isAdmin],
  ] as const).filter(([key, , allowed]) => allowed || (!me.data && key === current));
  // 窄屏下分区横向滑动：把当前分区滚进可视范围
  const navRef = useRef<HTMLElement>(null);
  useEffect(() => {
    navRef.current?.querySelector<HTMLElement>("[aria-current=page]")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [current]);
  // 设置分区是路由导航：用链接与 aria-current，而不是按钮组
  return (
    <nav ref={navRef} className="av-seg" aria-label={t("设置分区")}>
      {items.map(([key, label]) => (
        <Link key={key} to={`/settings/${key}`} aria-current={key === current ? "page" : undefined}>
          {key === current ? <motion.span layoutId="av-settings-pill" className="av-seg__pill" aria-hidden /> : null}
          <span className="av-seg__label">{label}</span></Link>
      ))}
    </nav>
  );
}
