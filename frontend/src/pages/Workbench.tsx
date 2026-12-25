// 工作台：按角色差异化首页（治理视角 admin/steward、复核视角 reviewer、分析视角 analyst），支持轻量化视图切换。
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";

import { api, unwrap } from "../api/client";
import {
  useAnalysisRuns, useExampleQuestions, useMetrics, useTasks, useTimeZone, useWorkbench,
} from "../api/hooks";
import { RunStrip } from "../components/RunStrip";
import { Icon, Plat, QueryState, Status, statusOf } from "../components/ui";
import { formatClock, formatRelative } from "../format";
import { t } from "../i18n";
import { useRoles, useMe } from "../layout/Shell";
import { useDashboards } from "./dashboards/dashboardApi";
import {
  Badge, Button, buttonClass, EmptyState, KpiCard, PageHeader, Panel, PanelBody, PanelFooter, PanelHeader,
  Segmented, StatusDot, Table, TBody, Td, Th, THead, Tooltip, Tr,
} from "../ui";

function cleanBlockedQuestion(q: string): string {
  return q.replace(/^\[(?:分析|Analysis)\s+[0-9a-f]{32}\]\s*/i, "");
}

type RoleView = "governance" | "reviewer" | "analyst";

const STAGE_LINK: Record<string, string> = {
  collect: "/settings/datasources",
  lineage: "/lineage",
  change: "/changes",
  metric: "/catalog/metrics",
  ask: "/analysis",
};
const TODO_STATUS: Record<string, string> = {
  review: t("已阻止"),
  approve: t("待批准"),
  join_path: t("待批准"),
  import: t("待确认"),
};
const STATUS_TONE: Record<string, "ok" | "warn" | "danger" | "neutral" | "accent"> = {
  ok: "ok",
  good: "ok",
  warn: "warn",
  warning: "warn",
  danger: "danger",
  bad: "danger",
  blocked: "danger",
  info: "accent",
};

function defaultRoleView(roles: Set<string>): RoleView {
  if (roles.has("admin") || roles.has("steward")) return "governance";
  if (roles.has("reviewer")) return "reviewer";
  return "analyst";
}

function statusTone(status: string): "ok" | "warn" | "danger" | "neutral" | "accent" {
  const [tone] = statusOf(status);
  return STATUS_TONE[tone] ?? "neutral";
}

function availableRoleViews(roles: Set<string>): RoleView[] {
  if (roles.has("admin") || roles.has("steward")) return ["governance", "reviewer", "analyst"];
  if (roles.has("reviewer")) return ["reviewer", "analyst"];
  return ["analyst"];
}

function viewStorageKey(userId?: string): string {
  return `avelis.workbench.view.${userId ?? "anon"}`;
}

function readStoredView(userId?: string): RoleView | null {
  try {
    const raw = localStorage.getItem(viewStorageKey(userId));
    return raw === "governance" || raw === "reviewer" || raw === "analyst" ? raw : null;
  } catch {
    return null;
  }
}

export function Workbench() {
  const me = useMe();
  const roles = useRoles();
  const autoView = defaultRoleView(roles);
  const allowed = availableRoleViews(roles);
  const [chosenView, setChosenView] = useState<RoleView | null>(() => readStoredView(me.data?.id));
  const userId = me.data?.id;
  const effectiveStored = chosenView ?? readStoredView(userId);
  const view: RoleView = effectiveStored && allowed.includes(effectiveStored) ? effectiveStored : autoView;
  const canCreate = roles.has("steward") || roles.has("admin");

  const handleViewChange = (next: RoleView) => {
    setChosenView(next);
    try {
      localStorage.setItem(viewStorageKey(userId), next);
    } catch { /* ignore */ }
  };

  const viewLabels: Record<RoleView, string> = {
    governance: t("治理"),
    reviewer: t("复核"),
    analyst: t("分析"),
  };
  const viewOptions = allowed.map((value) => ({ value, label: viewLabels[value] }));

  return (
    <div className="av-fill flex h-full min-h-0 flex-col overflow-y-auto px-6 py-4">
      <PageHeader
        title={t("工作台")}
        meta={
          allowed.length > 1 ? (
            <Segmented<RoleView>
              value={view}
              onValueChange={handleViewChange}
              options={viewOptions}
              size="sm"
              aria-label={t("工作台视图")}
            />
          ) : undefined
        }
        actions={
          <div className="flex items-center gap-2">
            {view === "governance" ? (
              <>
                <Link to="/catalog/overview" className={buttonClass({ variant: "secondary", size: "sm" })}>
                  <Icon name="gauge" small />{t("治理总览")}
                </Link>
                <Link to="/lineage/import" className={buttonClass({ variant: "secondary", size: "sm" })}>
                  {t("导入血缘")}
                </Link>
                {canCreate ? (
                  <Link to="/catalog/metrics?create=1" className={`${buttonClass({ variant: "primary", size: "sm" })} av-btn--primary motion-reduce:transition-none motion-reduce:duration-0`}>
                    <Icon name="plus" small />{t("新建指标")}
                  </Link>
                ) : (
                  <Link to="/analysis" className={`${buttonClass({ variant: "primary", size: "sm" })} av-btn--primary motion-reduce:transition-none motion-reduce:duration-0`}>
                    <Icon name="ask" small />{t("问数")}
                  </Link>
                )}
              </>
            ) : view === "reviewer" ? (
              <>
                <Link to="/changes" className={buttonClass({ variant: "secondary", size: "sm" })}>
                  {t("查看变更")}
                </Link>
                <Link to="/analysis/experiences" className={buttonClass({ variant: "primary", size: "sm" })}>
                  {t("经验库")}
                </Link>
              </>
            ) : (
              <>
                <Link to="/dashboards" className={buttonClass({ variant: "secondary", size: "sm" })}>
                  <Icon name="dashboard" small />{t("看板")}
                </Link>
                <Link to="/analysis" className={`${buttonClass({ variant: "secondary", size: "sm" })} hidden min-[640px]:inline-flex`}>
                  <Icon name="sparkle" small />{t("开始问数")}
                </Link>
              </>
            )}
          </div>
        }
      />

      <div key={view} className="avu-view-enter mt-3 flex flex-1 flex-col gap-3">
        {view === "governance" ? <GovernanceWorkbench canCreate={canCreate} />
          : view === "reviewer" ? <ReviewerWorkbench />
          : <AnalystWorkbench />}
      </div>
    </div>
  );
}

/* --- 管理员 / 维护者：治理视角 ------------------------------------------------------------------ */

function GovernanceWorkbench({ canCreate }: { canCreate: boolean }) {
  const wb = useWorkbench();
  const navigate = useNavigate();
  const tz = useTimeZone();
  const [scope, setScope] = useState<"todo" | "blocked">("todo");
  const [dismissedGuide, setDismissedGuide] = useState(() => {
    try { return localStorage.getItem("avelis.onboarding.dismissed") === "1"; } catch { return false; }
  });
  const [metricRows, setMetricRows] = useState(7);
  const workspaceRef = useRef<HTMLElement | null>(null);
  const topRowRef = useRef<HTMLDivElement | null>(null);
  const metricsPanelRef = useRef<HTMLElement | null>(null);
  const dsPanelRef = useRef<HTMLElement | null>(null);
  const cadenceInnerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const compute = () => {
      const ws = workspaceRef.current;
      const topRow = topRowRef.current;
      const dsPanel = dsPanelRef.current;
      const cadenceInner = cadenceInnerRef.current;
      if (!ws || !topRow || !dsPanel || !cadenceInner) return;
      // 仅桌面双栏（>=1280px）按右栏与视口剩余高度精确贴合行数，避免留白且不触发外层滚动
      if (ws.clientWidth < 1000) {
        setMetricRows(7);
        return;
      }
      const gap = 12;
      const rightNaturalH = dsPanel.offsetHeight + gap + cadenceInner.offsetHeight + 24;
      const viewportAvailH = window.innerHeight - ws.getBoundingClientRect().top - 16;
      const targetColH = Math.max(rightNaturalH, viewportAvailH);
      const availPanelH = targetColH - topRow.offsetHeight - gap;
      const panelEl = metricsPanelRef.current;
      const headerH = panelEl?.querySelector("header")?.getBoundingClientRect().height ?? 47;
      const footerH = panelEl?.querySelector("footer")?.getBoundingClientRect().height ?? 37;
      const theadH = panelEl?.querySelector("thead")?.getBoundingClientRect().height ?? 34;
      const firstRowH = panelEl?.querySelector("tbody tr")?.getBoundingClientRect().height ?? 38;
      const bodyAvail = availPanelH - headerH - footerH - theadH;
      const fit = Math.max(5, Math.min(20, Math.floor((bodyAvail + 2) / Math.max(32, firstRowH))));
      setMetricRows((prev) => (prev === fit ? prev : fit));
    };

    compute();
    const ro = new ResizeObserver(compute);
    if (workspaceRef.current) ro.observe(workspaceRef.current);
    if (topRowRef.current) ro.observe(topRowRef.current);
    if (dsPanelRef.current) ro.observe(dsPanelRef.current);
    if (cadenceInnerRef.current) ro.observe(cadenceInnerRef.current);
    window.addEventListener("resize", compute);
    return () => {
      ro.disconnect();
      window.removeEventListener("resize", compute);
    };
  }, [wb.isSuccess, dismissedGuide]);
  const dismissGuide = () => {
    setDismissedGuide(true);
    try { localStorage.setItem("avelis.onboarding.dismissed", "1"); } catch { /* ignore */ }
  };

  return (
    <QueryState query={wb}>
      {(d) => {
        const maxRuns = Math.max(1, ...d.cadence.map((c) => Number(c.runs) || 0));
        const todayRuns = d.cadence.reduce((sum, c) => sum + (Number(c.runs) || 0), 0);
        const changedHours = d.cadence.filter((c) => c.changed).length;

        const hasDatasources = d.datasources.length > 0;
        const hasLineage = d.datasources.some((s) => !!s.last_run_at) || Number(d.stages.find((s) => s.key === "lineage")?.value ?? 0) > 0;
        const hasMetrics = Number(d.stages.find((s) => s.key === "metric")?.value ?? 0) > 0 || d.my_metrics.length > 0;
        const hasAsk = Number(d.stages.find((s) => s.key === "ask")?.value ?? 0) > 0;
        const isColdStart = !hasDatasources || (!hasLineage && !hasMetrics);
        const guideSteps = [
          { key: "ds", done: hasDatasources, title: t("1. 接入数据源"), desc: t("登记仓库连接并配置只读采集账号"), to: "/settings/datasources", cta: t("前往接入") },
          { key: "lineage", done: hasLineage, title: t("2. 采集元数据或导入血缘"), desc: t("采集库表结构或上传 SQL / 脚本解析血缘"), to: "/lineage/import", cta: t("导入血缘") },
          { key: "metric", done: hasMetrics, title: t("3. 定义指标口径"), desc: t("发布业务口径与维度规则，保障问数一致"), to: canCreate ? "/catalog/metrics?create=1" : "/catalog/metrics", cta: canCreate ? t("新建指标") : t("浏览指标") },
          { key: "ask", done: hasAsk, title: t("4. 开始问数与分析"), desc: t("围绕已发布口径发起提问或归因分析"), to: "/analysis", cta: t("开始问数") },
        ];
        const doneCount = guideSteps.filter((s) => s.done).length;
        const visibleMetrics = d.my_metrics.slice(0, metricRows);
        const metricNameCounts = new Map<string, number>();
        for (const m of visibleMetrics) {
          const name = String(m.name);
          metricNameCounts.set(name, (metricNameCounts.get(name) ?? 0) + 1);
        }

        return (
          <>
            {isColdStart && !dismissedGuide ? (
              <section className="av-onboarding rounded-lg border border-line-subtle bg-surface p-4" aria-label={t("快速开始")}>
                <div className="mb-3 flex items-start justify-between gap-3">
                  <div>
                    <h2 className="m-0 flex items-center gap-2 text-heading text-fg">
                      {t("快速开始")}
                      <Badge tone="accent" variant="soft" size="sm" numeric>{doneCount} / {guideSteps.length}</Badge>
                    </h2>
                    <p className="m-0 mt-1 text-caption text-fg-tertiary">{t("按以下四步完成初始配置，即可开始可信问数与归因分析。")}</p>
                  </div>
                  <Button variant="ghost" size="xs" aria-label={t("收起引导")} iconStart={<Icon name="close" small />} onClick={dismissGuide}>
                    {t("收起")}
                  </Button>
                </div>
                <ol className="m-0 grid list-none grid-cols-1 gap-3 p-0 tablet:grid-cols-2 wide:grid-cols-4">
                  {guideSteps.map((step) => (
                    <li
                      key={step.key}
                      className="av-onboarding__step flex flex-col justify-between gap-3 rounded-md border border-line-subtle bg-raised/40 p-3"
                    >
                      <div className="flex flex-col gap-1">
                        <div className="flex items-center gap-2">
                          <StatusDot tone={step.done ? "ok" : "neutral"} size="sm" />
                          <strong className="text-body-compact-strong text-fg">{step.title}</strong>
                        </div>
                        <p className="m-0 text-caption text-fg-tertiary">{step.desc}</p>
                      </div>
                      <div>
                        <Link to={step.to} className={buttonClass({ variant: step.done ? "ghost" : "secondary", size: "xs" })}>
                          {step.done ? t("已完成") : step.cta}
                        </Link>
                      </div>
                    </li>
                  ))}
                </ol>
              </section>
            ) : null}

            {/* 顶部 5 阶段商业 KPI 卡：去彩虹底边，统一 Graphite·Cobalt 层次 */}
            <nav className="grid grid-cols-2 gap-3 tablet:grid-cols-3 wide:grid-cols-5" aria-label={t("治理闭环")}>
              {d.stages.map((s) => {
                const tone = statusTone(s.status);
                return (
                  <Link
                    key={s.key}
                    to={STAGE_LINK[s.key] ?? "/"}
                    className="block rounded-lg no-underline transition-colors hover:border-line-strong focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
                  >
                    <KpiCard
                      className="h-full !p-3.5 hover:border-line-strong"
                      title={s.label}
                      value={String(s.value)}
                      unit={s.unit}
                      source={<StatusDot tone={tone} size="sm" />}
                      footer={
                        <span className={`inline-flex items-center gap-1.5 text-caption ${tone === "danger" ? "text-danger" : tone === "warn" ? "text-warn" : tone === "ok" ? "text-ok" : "text-fg-tertiary"}`}>
                          {s.note}
                        </span>
                      }
                    />
                  </Link>
                );
              })}
            </nav>

            {/* 主工作区：左列（待办+变更 + 我负责的指标），右列（数据源 + 采集节奏），首屏完整铺开无小滚动 */}
            <section ref={workspaceRef} aria-label={t("工作区")} className="grid flex-1 grid-cols-1 gap-3 desktop:grid-cols-[minmax(0,1fr)_320px]">
              <div className="flex min-w-0 flex-col gap-3">
                <div ref={topRowRef} className="grid grid-cols-1 gap-3 wide:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
                  <Panel padding="none" className="flex flex-col">
                    <PanelHeader
                      title={
                        <span className="inline-flex items-center gap-2">
                          {scope === "todo" ? t("待办") : t("被拦截的提问")}
                          <Badge tone={scope === "todo" && d.todos.length ? "warn" : "neutral"} variant="soft" size="sm" numeric>
                            {scope === "todo" ? d.todos.length : d.blocked_answers.length}
                          </Badge>
                        </span>
                      }
                      actions={
                        <Segmented<"todo" | "blocked">
                          value={scope}
                          onValueChange={setScope}
                          size="sm"
                          options={[
                            { value: "todo", label: t("待我处理") },
                            {
                              value: "blocked",
                              label: d.blocked_answers.length > 0 ? (
                                <span className="inline-flex items-center gap-1.5">
                                  {t("被拦截的提问")}
                                  <Badge tone="danger" variant="soft" size="sm" numeric>{d.blocked_answers.length}</Badge>
                                </span>
                              ) : t("被拦截的提问"),
                            },
                          ]}
                        />
                      }
                    />
                    <div className="flex flex-1 flex-col overflow-y-auto px-2 pb-2">
                      {scope === "todo" ? (
                        d.todos.length ? (
                          <div className="flex flex-col divide-y divide-line-subtle">
                            {d.todos.map((todo, i) => (
                              <Link
                                key={i}
                                to={todo.link}
                                className="flex items-center gap-3 rounded-md px-2 py-2.5 text-fg no-underline transition-colors hover:bg-raised"
                              >
                                <Badge tone={todo.status === "danger" ? "danger" : todo.status === "warn" ? "warn" : "neutral"} variant="soft" size="sm">
                                  {TODO_STATUS[todo.kind] ?? todo.kind}
                                </Badge>
                                <div className="min-w-0 flex-1">
                                  <div className="truncate text-body-compact-strong text-fg">{todo.title}</div>
                                  <div className="truncate text-caption text-fg-tertiary">{todo.meta}</div>
                                </div>
                                <span className="hidden shrink-0 font-code text-caption text-fg-tertiary tablet:inline">{todo.ref}</span>
                                <span className="shrink-0 font-code text-caption text-fg-tertiary">{formatClock(todo.at, tz)}</span>
                                {todo.kind === "review" ? (
                                  <span className={buttonClass({ variant: "primary", size: "xs" })}>{t("处理")}</span>
                                ) : null}
                              </Link>
                            ))}
                          </div>
                        ) : (
                          <EmptyState
                            size="sm"
                            className="my-auto py-5"
                            icon={<Icon name="check" />}
                            title={t("没有待办")}
                          />
                        )
                      ) : d.blocked_answers.length ? (
                        <div className="flex flex-col divide-y divide-line-subtle">
                          {d.blocked_answers.map((a) => (
                            <Link
                              key={a.id}
                              to={a.thread_id ? `/ask/${a.thread_id}` : "/analysis"}
                              className="flex items-center gap-3 rounded-md px-2 py-2.5 text-fg no-underline transition-colors hover:bg-raised"
                            >
                              <Status value={a.status} />
                              <div className="min-w-0 flex-1">
                                <div className="truncate text-body-compact-strong text-fg">{cleanBlockedQuestion(a.question)}</div>
                                <div className="truncate text-caption text-fg-tertiary">{a.message}</div>
                              </div>
                              <span className="shrink-0 font-code text-caption text-fg-tertiary">{formatClock(a.asked_at, tz)}</span>
                            </Link>
                          ))}
                        </div>
                      ) : (
                        <EmptyState
                          size="sm"
                          className="my-auto py-8"
                          title={t("没有被拦截的提问")}
                          actions={<Link to="/analysis" className={buttonClass({ variant: "secondary", size: "xs" })}>{t("开始问数")}</Link>}
                        />
                      )}
                    </div>
                  </Panel>

                  <Panel padding="none" className="flex flex-col">
                    <PanelHeader
                      title={t("最近变更")}
                      actions={
                        <Link to="/changes" className={buttonClass({ variant: "ghost", size: "xs" })}>{t("全部")}</Link>
                      }
                    />
                    <div className="flex-1 overflow-y-auto px-3 py-1.5">
                      {d.recent_changes.length ? (
                        <ol className="m-0 flex list-none flex-col gap-0.5 p-0">
                          {d.recent_changes.slice(0, 5).map((c) => {
                            const impacts = Number(c.impacts);
                            return (
                              <li key={String(c.id)}>
                                <Link
                                  to={`/changes/${String(c.id)}`}
                                  className="flex items-start gap-2.5 rounded-md px-2 py-1.5 text-fg no-underline transition-colors hover:bg-raised"
                                >
                                  <span className="mt-1.5 shrink-0">
                                    <StatusDot tone={impacts ? "danger" : c.status === "resolved" ? "ok" : "neutral"} size="sm" />
                                  </span>
                                  <div className="min-w-0 flex-1">
                                    <Tooltip content={String(c.asset)}>
                                      <div className="truncate font-code text-body-compact text-fg">{String(c.asset)}</div>
                                    </Tooltip>
                                    <div className="truncate text-caption text-fg-tertiary">
                                      {String(c.kind)} · {impacts ? t("{{count}} 项影响", { count: impacts }) : t("不影响口径")} · {formatClock(c.at as string, tz)}
                                    </div>
                                  </div>
                                </Link>
                              </li>
                            );
                          })}
                        </ol>
                      ) : (
                        <EmptyState
                          size="sm"
                          title={t("暂无最近变更")}
                          actions={<Link to="/changes" className={buttonClass({ variant: "secondary", size: "xs" })}>{t("查看变更")}</Link>}
                        />
                      )}
                    </div>
                  </Panel>
                </div>

                {/* 我负责的指标：按右栏与视口高度动态填满，底栏贴底零留白、首屏零小滚动 */}
                <Panel ref={metricsPanelRef} padding="none" className="flex-1">
                  <PanelHeader
                    title={
                      <span className="inline-flex flex-wrap items-center gap-2">
                        {t("我负责的指标")}
                        <Badge tone="neutral" variant="soft" size="sm" numeric>{d.my_metrics.length}</Badge>
                      </span>
                    }
                    actions={<Link to="/catalog/metrics" className={buttonClass({ variant: "ghost", size: "xs" })}>{t("全部")}</Link>}
                  />
                  {d.my_metrics.length ? (
                    <>
                      <PanelBody padding="none">
                        <Table variant="plain" density="compact">
                        <THead>
                          <Tr>
                            <Th>{t("指标")}</Th>
                            <Th width={64}>{t("版本")}</Th>
                            <Th width={96}>{t("状态")}</Th>
                            <Th>{t("粒度")}</Th>
                            <Th numeric width={88}>{t("本周问数")}</Th>
                          </Tr>
                        </THead>
                        <TBody>
                          {visibleMetrics.map((m) => {
                            const grainText = (m.grain as string[]).join(" × ");
                            const nameStr = String(m.name);
                            const codeStr = typeof (m as { code?: unknown }).code === "string" ? (m as { code: string }).code : "";
                            const showCode = (metricNameCounts.get(nameStr) ?? 0) > 1 && Boolean(codeStr);
                            return (
                              <Tr
                                key={String(m.id)}
                                interactive
                                tabIndex={0}
                                className="focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-focus"
                                onClick={(e) => {
                                  if (!(e.target as Element).closest("a")) navigate(`/catalog/metrics/${String(m.id)}`);
                                }}
                                onKeyDown={(e) => {
                                  if (e.key === "Enter" || e.key === " ") {
                                    if ((e.target as Element).closest("a")) return;
                                    e.preventDefault();
                                    navigate(`/catalog/metrics/${String(m.id)}`);
                                  }
                                }}
                              >
                                <Td>
                                  <Link
                                    to={`/catalog/metrics/${String(m.id)}`}
                                    className="inline-flex max-w-[260px] items-baseline gap-1.5 text-body-compact-strong text-fg no-underline hover:text-accent-text"
                                  >
                                    <span className="truncate">{nameStr}</span>
                                    {showCode ? (
                                      <span className="shrink-0 font-code text-caption text-fg-tertiary">{codeStr}</span>
                                    ) : null}
                                  </Link>
                                </Td>
                                <Td>{m.version_no ? <Badge tone="neutral" variant="outline" size="sm" className="font-code">V{String(m.version_no)}</Badge> : "—"}</Td>
                                <Td><Status value={String(m.status)} /></Td>
                                <Td>
                                  {grainText ? (
                                    <Tooltip content={grainText}>
                                      <span className="block max-w-full truncate font-code text-caption text-fg-tertiary">{grainText}</span>
                                    </Tooltip>
                                  ) : <span className="text-caption text-fg-tertiary">—</span>}
                                </Td>
                                <Td numeric>{String(m.asks_week)}</Td>
                              </Tr>
                            );
                          })}
                        </TBody>
                      </Table>
                      </PanelBody>
                      {d.my_metrics.length > visibleMetrics.length ? (
                        <PanelFooter>
                          <span className="tabular-nums">{visibleMetrics.length} / {d.my_metrics.length}</span>
                          <Link to="/catalog/metrics" className="text-caption-strong text-accent-text no-underline hover:underline">
                            {t("查看全部")} →
                          </Link>
                        </PanelFooter>
                      ) : null}
                    </>
                  ) : (
                    <EmptyState
                      size="sm"
                      icon={<Icon name="chart" />}
                      title={t("暂无你负责的指标")}
                      actions={
                        <div className="flex items-center gap-2">
                          <Link to="/catalog/metrics" className={buttonClass({ variant: "secondary", size: "xs" })}>{t("浏览指标")}</Link>
                          {canCreate ? <Link to="/catalog/metrics?create=1" className={buttonClass({ variant: "primary", size: "xs" })}>{t("新建指标")}</Link> : null}
                        </div>
                      }
                    />
                  )}
                </Panel>
              </div>

              {/* 右侧 rail：数据源 + 采集节奏 */}
              <div className="flex min-w-0 flex-col gap-3">
                <Panel ref={dsPanelRef} padding="none" className="flex flex-col">
                  <PanelHeader
                    title={
                      <span className="inline-flex items-center gap-2">
                        {t("数据源")}
                        <Badge tone="neutral" variant="soft" size="sm" numeric>{d.datasources.length}</Badge>
                      </span>
                    }
                    actions={<Link to="/settings/datasources" className={buttonClass({ variant: "ghost", size: "xs" })}>{t("管理")}</Link>}
                  />
                  <div className="flex flex-col divide-y divide-line-subtle px-2 pb-1.5">
                    {d.datasources.length ? d.datasources.map((s) => (
                      <Link
                        key={String(s.id)}
                        to={`/settings/datasources/${String(s.id)}`}
                        className="av-workbench__source flex items-start gap-2.5 rounded-md px-2 py-2 text-fg no-underline transition-colors hover:bg-raised"
                      >
                        <span className="inline-flex w-16 shrink-0 items-center">
                          <Plat kind={String(s.kind)} />
                        </span>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center justify-between gap-2">
                            <span className="truncate text-body-compact-strong text-fg">{String(s.name)}</span>
                            <StatusDot tone={String(s.status) === "ok" ? "ok" : "danger"} size="sm" />
                          </div>
                          <div className="truncate text-caption text-fg-tertiary">
                            {t("每 {{count}} 分钟", { count: Number(s.interval_minutes) })} · {s.last_run_at ? formatClock(s.last_run_at as string, tz) : t("尚未采集")}
                          </div>
                          <div className="mt-1">
                            <RunStrip id={String(s.id)} count={20} tz={tz} />
                          </div>
                        </div>
                      </Link>
                    )) : (
                      <EmptyState
                        size="sm"
                        title={t("尚未配置数据源")}
                        actions={<Link to="/settings/datasources" className={buttonClass({ variant: "secondary", size: "xs" })}>{t("查看数据源")}</Link>}
                      />
                    )}
                  </div>
                </Panel>

                <Panel padding="sm" className="flex-1 justify-between">
                  <div ref={cadenceInnerRef} className="flex flex-col">
                  <div className="mb-1.5 flex items-center justify-between">
                    <span className="text-caption-strong text-fg-secondary">{t("采集节奏")}</span>
                    <Badge tone="neutral" variant="soft" size="sm">{t("今日")}</Badge>
                  </div>
                  <div className="flex items-baseline gap-1.5">
                    <span className="text-figure tabular-nums text-fg">{todayRuns}</span>
                    <span className="text-caption text-fg-tertiary">{t("次采集")}</span>
                  </div>
                  <p className="m-0 mt-0.5 text-caption text-fg-tertiary">
                    {changedHours ? t("{{count}} 个小时发现变化", { count: changedHours }) : t("今日没有发现变化")}
                  </p>
                  <div className="mt-3 flex items-center gap-0.5" role="img" aria-label={t("今日每小时的采集")}>
                    {d.cadence.map((c) => {
                      const runs = Number(c.runs) || 0;
                      const level = c.future || !runs ? 0 : Math.max(1, Math.ceil((runs / maxRuns) * 4));
                      const barCls = c.changed
                        ? "bg-warn"
                        : level === 0
                          ? "bg-raised"
                          : level === 1
                            ? "bg-accent/25"
                            : level === 2
                              ? "bg-accent/45"
                              : level === 3
                                ? "bg-accent/70"
                                : "bg-accent";
                      return (
                        <Tooltip
                          key={Number(c.hour)}
                          content={t("{{hour}} 点：{{runs}} 次采集", { hour: String(c.hour), runs: String(runs) }) + (c.changed ? t("，发现变化") : "")}
                        >
                          <span className={`h-2.5 flex-1 rounded-xs ${barCls}`} />
                        </Tooltip>
                      );
                    })}
                  </div>
                  <div className="mt-1 flex justify-between font-code text-micro text-fg-tertiary">
                    <span>00</span><span>06</span><span>12</span><span>18</span><span>24</span>
                  </div>
                  </div>
                </Panel>
              </div>
            </section>
          </>
        );
      }}
    </QueryState>
  );
}

/* --- 复核者：复核优先队列视图 ------------------------------------------------------------------- */

function ReviewerWorkbench() {
  const wb = useWorkbench();
  const tasks = useTasks(true);
  const tz = useTimeZone();
  const conflicts = useQuery({
    queryKey: ["workbench-conflicts"],
    queryFn: ({ signal }) => unwrap(api.GET("/api/analysis/experiences/conflicts", { params: { query: { scope: "personal" } }, signal })),
  });

  return (
    <QueryState query={wb}>
      {(d) => {
        const pendingTasks = (tasks.data ?? []).filter((task) => task.status === "open" || task.status === "pending");
        const reviewTodos = d.todos.filter((item) => item.kind === "review" || item.kind === "approve" || item.kind === "join_path");
        const conflictCount = conflicts.data?.items?.length ?? 0;

        return (
          <>
            <div className="grid grid-cols-2 gap-3 wide:grid-cols-4">
              <Link
                to="/changes?view=tasks"
                className="block rounded-lg no-underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
              >
                <KpiCard
                  className="h-full hover:border-line-strong"
                  title={t("待我复核任务")}
                  value={String(pendingTasks.length)}
                  source={pendingTasks.length ? <Badge tone="warn" variant="soft" size="sm">{t("待处理")}</Badge> : <StatusDot tone="ok" size="sm" />}
                  footer={
                    <span className={`inline-flex items-center gap-1.5 text-caption ${pendingTasks.length ? "text-warn" : "text-ok"}`}>
                      {pendingTasks.length ? t("待处理") : t("无待处理项")}
                    </span>
                  }
                />
              </Link>
              <Link
                to="/changes"
                className="block rounded-lg no-underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
              >
                <KpiCard
                  className="h-full hover:border-line-strong"
                  title={t("待批准与待复核变更")}
                  value={String(reviewTodos.length)}
                  source={reviewTodos.length ? <Badge tone="danger" variant="soft" size="sm">{t("优先")}</Badge> : <StatusDot tone="ok" size="sm" />}
                  footer={
                    <span className={`inline-flex items-center gap-1.5 text-caption ${reviewTodos.length ? "text-danger" : "text-ok"}`}>
                      {reviewTodos.length ? t("待处理") : t("已全部处理")}
                    </span>
                  }
                />
              </Link>
              <Link
                to="/analysis"
                className="block rounded-lg no-underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
              >
                <KpiCard
                  className="h-full hover:border-line-strong"
                  title={t("被拦截的提问")}
                  value={String(d.blocked_answers.length)}
                  source={d.blocked_answers.length ? <Badge tone="danger" variant="soft" size="sm">{t("已阻止")}</Badge> : <StatusDot tone="ok" size="sm" />}
                  footer={
                    <span className={`inline-flex items-center gap-1.5 text-caption ${d.blocked_answers.length ? "text-danger" : "text-ok"}`}>
                      {d.blocked_answers.length ? t("已阻止") : t("无待处理项")}
                    </span>
                  }
                />
              </Link>
              <Link
                to="/analysis/experiences"
                className="block rounded-lg no-underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
              >
                <KpiCard
                  className="h-full hover:border-line-strong"
                  title={t("经验冲突候选")}
                  value={conflicts.isSuccess ? String(conflictCount) : "—"}
                  source={conflictCount ? <Badge tone="warn" variant="soft" size="sm">{t("需裁决")}</Badge> : conflicts.isSuccess ? <StatusDot tone="ok" size="sm" /> : undefined}
                  footer={
                    conflicts.isSuccess ? (
                      <span className={`inline-flex items-center gap-1.5 text-caption ${conflictCount ? "text-warn" : "text-ok"}`}>
                        {conflictCount ? t("需裁决") : t("已全部处理")}
                      </span>
                    ) : undefined
                  }
                />
              </Link>
            </div>

            <div className="grid grid-cols-1 gap-4 desktop:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
              <Panel padding="none">
                <PanelHeader
                  title={
                    <span className="inline-flex items-center gap-2">
                      {t("优先复核队列")}
                      <Badge tone={reviewTodos.length ? "warn" : "neutral"} variant="soft" size="sm" numeric>{reviewTodos.length}</Badge>
                    </span>
                  }
                  actions={<Link to="/changes" className={buttonClass({ variant: "ghost", size: "xs" })}>{t("全部变更")}</Link>}
                />
                {reviewTodos.length ? (
                  <div className="flex flex-col divide-y divide-line-subtle px-2 pb-2">
                    {reviewTodos.map((todo, i) => (
                      <Link
                        key={i}
                        to={todo.link}
                        className="flex items-center gap-3 rounded-md px-2 py-3 text-fg no-underline transition-colors hover:bg-raised"
                      >
                        <Badge tone={todo.status === "danger" ? "danger" : "warn"} variant="soft" size="sm">
                          {TODO_STATUS[todo.kind] ?? todo.kind}
                        </Badge>
                        <div className="min-w-0 flex-1">
                          <div className="truncate text-body-compact-strong text-fg">{todo.title}</div>
                          <div className="truncate text-caption text-fg-tertiary">{todo.meta}</div>
                        </div>
                        <span className="shrink-0 font-code text-caption text-fg-tertiary">{formatClock(todo.at, tz)}</span>
                        <span className={buttonClass({ variant: "primary", size: "xs" })}>{t("处理")}</span>
                      </Link>
                    ))}
                  </div>
                ) : (
                  <EmptyState
                    size="sm"
                    icon={<Icon name="check" />}
                    title={t("暂无待复核项")}
                    description={t("所有变更与口径发布申请已处理完成。")}
                  />
                )}
              </Panel>

              <div className="flex flex-col gap-4">
                <Panel padding="none">
                  <PanelHeader
                    title={t("被拦截的提问")}
                    actions={<Link to="/analysis" className={buttonClass({ variant: "ghost", size: "xs" })}>{t("分析页")}</Link>}
                  />
                  {d.blocked_answers.length ? (
                    <div className="flex flex-col divide-y divide-line-subtle px-2 pb-2">
                      {d.blocked_answers.slice(0, 6).map((a) => (
                        <Link
                          key={a.id}
                          to={a.thread_id ? `/ask/${a.thread_id}` : "/analysis"}
                          className="flex items-center gap-3 rounded-md px-2 py-2.5 text-fg no-underline transition-colors hover:bg-raised"
                        >
                          <Status value={a.status} />
                          <div className="min-w-0 flex-1">
                            <div className="truncate text-body-compact text-fg">{cleanBlockedQuestion(a.question)}</div>
                            <div className="truncate text-caption text-fg-tertiary">{a.message}</div>
                          </div>
                          <span className="shrink-0 font-code text-caption text-fg-tertiary">{formatClock(a.asked_at, tz)}</span>
                        </Link>
                      ))}
                    </div>
                  ) : (
                    <EmptyState size="sm" title={t("没有被拦截的提问")} />
                  )}
                </Panel>

                <Panel padding="md" className="flex-row items-center justify-between gap-3">
                  <div>
                    <h3 className="m-0 text-title text-fg">{t("经验冲突裁决")}</h3>
                    <p className="m-0 mt-0.5 text-caption text-fg-tertiary">
                      {conflictCount
                        ? t("当前有 {{count}} 组重复或冲突候选等待确认", { count: conflictCount })
                        : t("当前没有待裁决的经验冲突")}
                    </p>
                  </div>
                  <Link to="/analysis/experiences" className={buttonClass({ variant: conflictCount ? "primary" : "secondary", size: "sm" })}>
                    {t("前往查看")}
                  </Link>
                </Panel>
              </div>
            </div>
          </>
        );
      }}
    </QueryState>
  );
}

/* --- 业务人员 / 分析师：问数与看板视图 ----------------------------------------------------------- */

function AnalystWorkbench() {
  const navigate = useNavigate();
  const tz = useTimeZone();
  const [question, setQuestion] = useState("");
  const examples = useExampleQuestions("analysis");
  const dashboards = useDashboards("all");
  const runs = useAnalysisRuns();
  const metrics = useMetrics();

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const q = question.trim();
    if (!q) {
      navigate("/analysis");
      return;
    }
    navigate(`/analysis?q=${encodeURIComponent(q)}`);
  };

  const publishedMetrics = (metrics.data ?? [])
    .map((m) => {
      const pub = [...(m.versions ?? [])]
        .filter((v) => v.status === "published")
        .sort((a, b) => b.version_no - a.version_no)[0];
      return pub ? { metric: m, version: pub } : null;
    })
    .filter((entry): entry is NonNullable<typeof entry> => entry !== null)
    .slice(0, 5);
  const recentRuns = (runs.data ?? []).slice(0, 5);
  const boardList = (dashboards.data ?? []).slice(0, 4);
  const promptItems = (examples.data?.questions ?? []).slice(0, 4);

  return (
    <div className="flex flex-col gap-3.5">
      {/* 直接问数入口 */}
      <Panel padding="md">
        <div className="flex flex-col gap-3">
          <div>
            <h2 className="m-0 text-title-md text-fg">{t("直接问数与归因分析")}</h2>
            <p className="m-0 mt-1 text-body-compact text-fg-tertiary">{t("每个回答都绑定已发布口径、来源表与当前权限依据。")}</p>
          </div>
          <form onSubmit={submit} className="flex flex-col gap-2 tablet:flex-row tablet:items-center">
            <div className="relative flex-1">
              <input
                type="text"
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder={t("输入你想了解的业务问题…")}
                className="h-10 w-full rounded-md border border-line-input bg-field px-3.5 text-body text-fg placeholder:text-fg-tertiary focus:border-accent focus:outline-none focus:ring-2 focus:ring-focus/30"
              />
            </div>
            <Button type="submit" variant="primary" size="lg" iconStart={<Icon name="sparkle" small />}>
              {t("发起提问")}
            </Button>
          </form>
          {promptItems.length ? (
            <div className="flex flex-col gap-2">
              <span className="text-caption text-fg-tertiary">{t("示例提问")}</span>
              <div className="grid grid-cols-1 gap-2 tablet:grid-cols-2">
                {promptItems.map((item, idx) => {
                  const display = /[\u4e00-\u9fff]/.test(item.text) ? item.text.replace(/\?/g, "？") : item.text;
                  return (
                    <button
                      key={idx}
                      type="button"
                      onClick={() => navigate(`/analysis?q=${encodeURIComponent(item.text)}`)}
                      className="avu-reset flex min-w-0 cursor-pointer items-start gap-2 rounded-md border border-line-subtle bg-raised/60 px-3 py-2 text-left text-caption text-fg-secondary transition-colors hover:border-line-strong hover:bg-raised hover:text-fg"
                    >
                      <Icon name="sparkle" small className="mt-0.5 shrink-0 text-fg-tertiary" />
                      <span className="line-clamp-2 min-w-0 flex-1">{display}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          ) : null}
        </div>
      </Panel>

      {/* 常用共享看板 */}
      <Panel padding="none">
        <PanelHeader
          title={t("常用共享看板")}
          actions={<Link to="/dashboards" className={buttonClass({ variant: "ghost", size: "xs" })}>{t("全部看板")}</Link>}
        />
        {boardList.length ? (
          <div className="grid grid-cols-1 gap-3 p-3 tablet:grid-cols-2 wide:grid-cols-4">
            {boardList.map((b) => (
              <Link
                key={b.id}
                to={`/dashboards/${b.id}`}
                className="flex flex-col justify-between gap-3 rounded-lg border border-line-subtle bg-surface p-4 text-fg no-underline transition-colors hover:border-line-strong"
              >
                <div className="flex flex-col gap-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-title text-fg">{b.title}</span>
                    <StatusDot
                      tone={b.refresh_status === "succeeded" ? "ok" : b.refresh_status === "partial" ? "warn" : b.refresh_status === "failed" ? "danger" : "neutral"}
                      size="sm"
                    />
                  </div>
                  {b.description ? <p className="m-0 line-clamp-2 text-caption text-fg-tertiary">{b.description}</p> : null}
                </div>
                <div className="flex items-center justify-between border-t border-line-subtle pt-2 text-caption text-fg-tertiary">
                  <span>{t("{{count}} 张卡片", { count: b.card_count })}</span>
                  <span>{b.last_refreshed_at ? formatRelative(b.last_refreshed_at, tz) : t("尚未刷新")}</span>
                </div>
              </Link>
            ))}
          </div>
        ) : (
          <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-caption text-fg-tertiary">
            <span className="inline-flex items-center gap-2">
              <Icon name="dashboard" small className="shrink-0" />
              <span>{t("暂无共享看板")}</span>
            </span>
            <Link to="/dashboards" className={buttonClass({ variant: "secondary", size: "xs" })}>{t("前往看板")}</Link>
          </div>
        )}
      </Panel>

      {/* 最近分析对话 + 已发布常用指标 */}
      <div className="grid grid-cols-1 gap-4 desktop:grid-cols-2">
        <Panel padding="none">
          <PanelHeader
            title={t("最近分析对话")}
            actions={<Link to="/analysis" className={buttonClass({ variant: "ghost", size: "xs" })}>{t("全部")}</Link>}
          />
          {recentRuns.length ? (
            <div className="flex flex-col divide-y divide-line-subtle px-2 pb-2">
              {recentRuns.map((run) => (
                <Link
                  key={run.id}
                  to={`/analysis/runs/${run.id}`}
                  className="flex items-center gap-3 rounded-md px-2 py-2.5 text-fg no-underline transition-colors hover:bg-raised"
                >
                  <StatusDot
                    tone={run.status === "succeeded" ? "ok" : run.status === "failed" ? "danger" : run.status === "running" || run.status === "queued" ? "accent" : "neutral"}
                    pulse={run.status === "running"}
                    size="sm"
                  />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-body-compact-strong text-fg">{run.title || run.question}</div>
                    <div className="truncate text-caption text-fg-tertiary">{run.created_at ? formatRelative(run.created_at, tz) : ""}</div>
                  </div>
                  <Icon name="chevronRight" small className="text-fg-tertiary" />
                </Link>
              ))}
            </div>
          ) : (
            <EmptyState size="sm" title={t("还没有分析对话")} />
          )}
        </Panel>

        <Panel padding="none">
          <PanelHeader
            title={t("已发布指标")}
            actions={<Link to="/catalog/metrics" className={buttonClass({ variant: "ghost", size: "xs" })}>{t("浏览目录")}</Link>}
          />
          {publishedMetrics.length ? (
            <Table variant="plain" density="compact">
              <THead>
                <Tr>
                  <Th>{t("指标")}</Th>
                  <Th width={64}>{t("版本")}</Th>
                  <Th width={88}>{t("状态")}</Th>
                  <Th width={72} align="right">{t("操作")}</Th>
                </Tr>
              </THead>
              <TBody>
                {publishedMetrics.map(({ metric: m, version: pub }) => (
                  <Tr key={m.id}>
                    <Td>
                      <Link
                        to={`/catalog/metrics/${m.id}`}
                        className="block max-w-[200px] truncate text-body-compact-strong text-fg no-underline hover:text-accent-text"
                      >
                        {m.name}
                      </Link>
                    </Td>
                    <Td>
                      <Badge tone="neutral" variant="outline" size="sm" className="font-code">V{pub.version_no}</Badge>
                    </Td>
                    <Td><Status value={pub.status} /></Td>
                    <Td align="right">
                      <Link
                        to={`/analysis?metric_id=${encodeURIComponent(m.id)}&version_id=${encodeURIComponent(pub.id)}`}
                        className={buttonClass({ variant: "secondary", size: "xs" })}
                      >
                        {t("问数")}
                      </Link>
                    </Td>
                  </Tr>
                ))}
              </TBody>
            </Table>
          ) : (
            <EmptyState size="sm" title={t("暂无已发布指标")} />
          )}
        </Panel>
      </div>
    </div>
  );
}
