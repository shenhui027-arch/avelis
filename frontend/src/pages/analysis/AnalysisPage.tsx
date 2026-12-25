// 问数与分析入口（v6 瘦身版：对话主体验全面委托至模块化 pages/chat/ChatPage，零 `as never`、零 `key={runId}` 整页重挂载）：
// 保留 /analysis/tasks（定时任务）、/analysis/experiences（经验库与冲突裁决）、/analysis/archived（已归档对话）子路由与 ScheduleDrawer。
import { useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router";

import { api, apiFetch, unwrap, type Schemas } from "../../api/client";
import { errorText, useAction, useAnalysisTasks, useDomains, useExperiences, useTimeZone } from "../../api/hooks";
import { Crumbs, DateInput, Drawer, Hint, Icon, PageHeader, QueryState, Seg, Status } from "../../components/ui";
import { formatTime, lastMonths } from "../../format";
import { t } from "../../i18n";
import { ArchivedConversations } from "../../layout/Conversations";
import { useMe, useRoles } from "../../layout/Shell";
import { ConfirmDialog, EmptyState } from "../../ui";
import { ChatPage } from "../chat/ChatPage";
import { buildWindowPayload } from "../chat/ChatComposer";
import type { ChatRun } from "../chat/chatApi";
import type { FixedWindow, WindowKind } from "../chat/draftStore";
import { ExperienceList, type ExperienceScopeFilter } from "./AnalysisInteractions";
import { ChipMenu, SkillPickerTrigger, SkillTags, useSkillPicker } from "./ComposeOptions";
import { CronPicker, describeCron } from "./CronPicker";
import { ExperienceConflicts } from "./ExperienceConflicts";
import { ModelPicker, useModelChoice, type ModelChoice } from "./ModelPicker";

type Task = Schemas["AnalysisTaskOut"];

const shortDate = (iso: string) => (iso ? `${Number(iso.slice(5, 7))}/${Number(iso.slice(8, 10))}` : "…");

async function postTaskApi(path: string, method: "POST" | "PATCH", body: Record<string, unknown>) {
  const res = await apiFetch(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return res.json();
}

export function AnalysisPage() {
  const { section } = useParams();
  const view = section === "tasks" || section === "experiences" || section === "archived" ? section : "runs";

  if (view === "runs") {
    return <ChatPage basePath="/analysis" />;
  }

  return (
    <div className="av-analysis__scroll">
      {view === "tasks" ? (
        <div className="av-analysis__page w-full max-w-none">
          <Crumbs back={{ label: t("工作台"), to: "/" }} items={[t("定时任务")]} />
          <PageHead
            title={t("定时任务")}
            hint={t("按计划自动重跑分析并推送结果，可在下方管理启停与运行历史")}
          />
          <TaskList />
        </div>
      ) : view === "archived" ? (
        <div className="av-analysis__page w-full max-w-none">
          <Crumbs back={{ label: t("工作台"), to: "/" }} items={[t("已归档对话")]} />
          <PageHead
            title={t("已归档对话")}
            hint={t("归档的对话可以打开查看、恢复到左侧，或永久删除")}
          />
          <ArchivedConversations />
        </div>
      ) : (
        <ExperiencesPage />
      )}
    </div>
  );
}

function PageHead({ title, hint, children }: { title: string; hint?: string; children?: ReactNode }) {
  return (
    <PageHeader as="header" className="av-analysis__pagehd" title={title} meta={hint ? <Hint text={hint} /> : null}>
      {children}
    </PageHeader>
  );
}

function ExperiencesPage() {
  const [scope, setScope] = useState<ExperienceScopeFilter | "conflicts">("personal");
  const [all, setAll] = useState(false);
  const domains = useDomains();
  const me = useMe();
  const roles = useRoles();
  const canReviewAny =
    roles.has("admin") ||
    roles.has("steward") ||
    roles.has("reviewer") ||
    (domains.data ?? []).some(
      (d) => d.owner_id === me.data?.id || d.members.some((m) => m.user_id === me.data?.id && m.role === "maintainer"),
    );

  const scopeOptions: { value: ExperienceScopeFilter | "conflicts"; label: string }[] = [
    { value: "personal", label: t("个人") },
    { value: "domain", label: t("业务域") },
    ...(canReviewAny ? [{ value: "pending" as const, label: t("待审核") }] : []),
    { value: "conflicts", label: t("重复与冲突") },
  ];

  const expQueryParams =
    scope === "pending"
      ? { scope: "domain" as const, review_status: "pending" as const }
      : { scope: (scope === "conflicts" ? "personal" : scope) as "personal" | "domain" };
  const expQuery = useExperiences(expQueryParams, scope !== "conflicts");
  const isExpEmpty =
    scope !== "conflicts" &&
    expQuery.isSuccess &&
    !expQuery.data.some((e) => all || e.status === "active" || e.status === "held");
  const expEmptyTitle =
    scope === "pending"
      ? t("暂无待审核的业务域经验")
      : scope === "domain"
        ? t("暂无业务域共享经验")
        : t("暂无个人经验：在分析中确认或补充后保存");

  return (
    <div className="av-analysis__page w-full max-w-none">
      <Crumbs back={{ label: t("工作台"), to: "/" }} items={[t("经验库")]} />
      <PageHead
        title={t("经验库")}
        hint={t("在分析中确认、否决或补充后保存；可分享到业务域经审核后团队共用")}
      >
        <div className="flex flex-wrap items-center gap-3">
          <Seg<ExperienceScopeFilter | "conflicts">
            label={t("经验范围")}
            value={scope}
            onChange={setScope}
            options={scopeOptions}
          />
          {scope !== "conflicts" ? (
            <Seg
              label={t("显示范围")}
              value={all ? "all" : "active"}
              onChange={(v) => setAll(v === "all")}
              options={[
                { value: "active", label: t("有效") },
                { value: "all", label: t("全部") },
              ]}
            />
          ) : null}
        </div>
      </PageHead>
      {scope === "conflicts" ? (
        <ExperienceConflicts />
      ) : isExpEmpty ? (
        <EmptyState
          bordered
          icon={<Icon name="experience" />}
          title={expEmptyTitle}
          actions={<Link className="av-btn av-btn--secondary av-btn--sm" to="/analysis">{t("开始问数")}</Link>}
        />
      ) : (
        <ExperienceList all={all} scope={scope} />
      )}
    </div>
  );
}

function RunState({ run }: { run: ChatRun }) {
  if (run.status === "waiting") return <Status value="waiting" label={t("待确认")} />;
  if (run.status === "stopped") return <Status value="stopped" label={t("已停止")} />;
  if (run.status !== "succeeded") return <Status value={run.status} />;
  return run.verified ? <Status value="verified" label={t("核验通过")} /> : <Status value="unverified" label={t("有未核实")} />;
}

function parseWindowState(raw: Record<string, unknown> | null | undefined, tz: string): { kind: WindowKind; fixed: FixedWindow } {
  const def = lastMonths(tz);
  if (!raw || !raw.kind) return { kind: "none", fixed: def };
  if (raw.kind === "last_month") return { kind: "last_month", fixed: def };
  if (raw.kind === "fixed") {
    return {
      kind: "fixed",
      fixed: {
        start: String(raw.start ?? def.start),
        end: String(raw.end ?? def.end),
        cs: String(raw.compare_start ?? def.cs),
        ce: String(raw.compare_end ?? def.ce),
      },
    };
  }
  return { kind: "none", fixed: def };
}

export function ScheduleDrawer({
  body,
  task,
  onClose,
}: {
  body?: Record<string, unknown>;
  task?: Task;
  onClose: () => void;
}) {
  const navigate = useNavigate();
  const tz = useTimeZone();
  const isEdit = Boolean(task);
  const initWin = parseWindowState(task?.window as Record<string, unknown> | undefined, tz);

  const [title, setTitle] = useState(task?.title ?? "");
  const [question, setQuestion] = useState(task?.question ?? String(body?.question ?? ""));
  const [kind, setKind] = useState<WindowKind>(initWin.kind);
  const [fixed, setFixed] = useState<FixedWindow>(initWin.fixed);
  const [cron, setCron] = useState(task?.schedule_cron ?? "");
  const [error, setError] = useState<string | null>(null);

  const picker = useModelChoice(isEdit ? ((task?.model_choice as ModelChoice | null | undefined) ?? null) : undefined);
  const skillPicker = useSkillPicker(question, setQuestion, task?.skills ?? []);

  const targets = useQuery({
    queryKey: ["delivery-targets"],
    queryFn: ({ signal }) => unwrap(api.GET("/api/analysis/delivery-targets", { signal })),
  });
  const [delivery, setDelivery] = useState<string[]>(task?.delivery?.webhook_ids ?? []);
  const available = new Set((targets.data ?? []).map((d) => d.id));
  const deliveryBody = { webhook_ids: targets.isSuccess ? delivery.filter((id) => available.has(id)) : delivery };
  const staleTargets = targets.isSuccess ? delivery.filter((id) => !available.has(id)).length : 0;

  const save = useAction(async () => {
    if (isEdit && task) {
      return postTaskApi(`/api/analysis/tasks/${encodeURIComponent(task.id)}`, "PATCH", {
        title: title.trim() || question.trim().slice(0, 60),
        question: question.trim(),
        window: buildWindowPayload(kind, fixed) ?? null,
        schedule_cron: cron || null,
        skills: skillPicker.skills,
        delivery: deliveryBody,
        ...(picker.choice
          ? {
              model: { provider_id: picker.choice.provider_id, model_id: picker.choice.model_id },
              reasoning_effort: picker.choice.reasoning_effort,
            }
          : { model: null, reasoning_effort: null }),
      });
    }
    return postTaskApi("/api/analysis/tasks", "POST", {
      ...(body ?? {}),
      title: title.trim(),
      schedule_cron: cron || null,
      delivery: deliveryBody,
    });
  }, ["analysis-tasks"]);

  return (
    <Drawer
      title={isEdit ? t("编辑定时任务") : t("保存为定时任务")}
      width={520}
      onClose={onClose}
      footer={
        <div className="av-actions">
          <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={onClose}>
            {t("取消")}
          </button>
          <button
            type="button"
            className="av-btn av-btn--primary av-btn--sm"
            disabled={save.isPending || (isEdit && !question.trim())}
            onClick={() =>
              save.mutate(undefined, {
                onSuccess: () => {
                  onClose();
                  if (!isEdit) navigate("/analysis/tasks");
                },
                onError: (e) => setError(errorText(e)),
              })
            }
          >
            {t("保存")}
          </button>
        </div>
      }
    >
      {error ? <div className="av-banner av-banner--danger" role="alert">{error}</div> : null}
      <label className="av-field">
        <span className="av-label">{t("任务名称")}</span>
        <input
          className="av-input"
          value={title}
          maxLength={255}
          placeholder={question.trim().slice(0, 60) || t("默认取问题前 60 字")}
          onChange={(e) => setTitle(e.target.value)}
        />
      </label>
      {isEdit ? (
        <>
          <label className="av-field">
            <span className="av-label">{t("分析问题")}</span>
            <textarea
              className="av-textarea"
              rows={3}
              maxLength={2000}
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
            />
          </label>
          <div className="av-field">
            <span className="av-label">{t("时间范围")}</span>
            <div className="av-actions">
              <ChipMenu
                down
                icon="calendar"
                title={t("时间范围")}
                value={kind}
                onChange={setKind}
                keepOpenFor="fixed"
                display={kind === "fixed" ? `${shortDate(fixed.start)}–${shortDate(fixed.end)}` : undefined}
                options={[
                  { value: "none", label: t("按问题理解") },
                  { value: "last_month", label: t("上月对比前月") },
                  { value: "fixed", label: t("指定日期") },
                ]}
              >
                {kind === "fixed" ? (
                  <div className="av-chip__dates">
                    {([
                      ["start", t("本期起")],
                      ["end", t("本期止")],
                      ["cs", t("对比起")],
                      ["ce", t("对比止")],
                    ] as const).map(([k, label]) => (
                      <label key={k}>
                        <span>{label}</span>
                        <DateInput label={label} value={fixed[k]} clearable={false} onChange={(v) => setFixed({ ...fixed, [k]: v })} />
                      </label>
                    ))}
                  </div>
                ) : null}
              </ChipMenu>
              <ModelPicker state={picker} />
              <SkillPickerTrigger state={skillPicker} />
            </div>
            <SkillTags skills={skillPicker.skills} onRemove={skillPicker.remove} />
          </div>
        </>
      ) : null}
      <div className="av-field">
        <span className="av-label">{t("什么时候运行")}</span>
        <CronPicker value={cron} onChange={setCron} />
      </div>
      <span className="av-caption">{t("定时运行时不会停下来等你确认依据，结果在“定时任务”里查看。")}</span>
      <fieldset className="av-field av-schedule__delivery">
        <legend className="av-label">
          {t("完成后通知到")}{" "}
          <Hint
            text={t(
              "除了站内通知，还可以把“报告已就绪”推送到团队的通知渠道；只发送运行状态和链接，不含报告内容，打开链接时按访问者自己的权限查看",
            )}
          />
        </legend>
        <QueryState
          query={targets}
          rows={1}
          compact
          isEmpty={(d) => !d.length}
          emptyText={t("暂无可选的通知渠道：管理员在“设置 → 通知订阅”里开放后可选")}
        >
          {(items) => (
            <div className="av-schedule__targets">
              {items.map((d) => (
                <label key={d.id} className="av-check">
                  <input
                    type="checkbox"
                    checked={delivery.includes(d.id)}
                    onChange={(e) =>
                      setDelivery(e.target.checked ? [...delivery, d.id] : delivery.filter((id) => id !== d.id))
                    }
                  />
                  <span>{d.name}</span>
                </label>
              ))}
            </div>
          )}
        </QueryState>
        {staleTargets ? (
          <span className="av-caption">
            {t("有 {{count}} 个已选目标已被管理员停用或收回，保存时会移除", { count: staleTargets })}
          </span>
        ) : null}
      </fieldset>
    </Drawer>
  );
}

function TaskRunsDrawer({ task, onClose }: { task: Task; onClose: () => void }) {
  const tz = useTimeZone();
  const runs = useQuery({
    queryKey: ["analysis-task-runs", task.id],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/api/analysis/tasks/{task_id}/runs", {
          params: { path: { task_id: task.id } },
          signal,
        }),
      ) as Promise<ChatRun[]>,
  });
  return (
    <Drawer title={t("运行历史 · {{title}}", { title: task.title })} width={560} onClose={onClose}>
      <QueryState query={runs} rows={3} isEmpty={(list) => !list.length} emptyText={t("暂无运行记录")} compact>
        {(list) => (
          <div className="av-panel av-analysis__list">
            {list.map((r) => (
              <Link key={r.id} to={`/analysis/runs/${r.id}`} className="av-row av-taskrun" onClick={onClose}>
                <RunState run={r} />
                <span className="av-row__main">
                  <span className="av-row__title">{r.question}</span>
                  <span className="av-row__meta av-mono">
                    {formatTime(r.created_at, tz)}
                    {r.finished_at ? ` → ${formatTime(r.finished_at, tz)}` : ""}
                  </span>
                  {r.error ? <span className="av-caption av-claim__bad">{r.error}</span> : null}
                </span>
                <span className="av-row__end av-caption">{r.trigger === "schedule" ? t("定时") : t("手动")}</span>
              </Link>
            ))}
          </div>
        )}
      </QueryState>
    </Drawer>
  );
}

function TaskList() {
  const tasks = useAnalysisTasks();
  const tz = useTimeZone();
  const [error, setError] = useState<string | null>(null);
  const [runningIds, setRunningIds] = useState<Set<string>>(() => new Set());
  const [editing, setEditing] = useState<Task | null>(null);
  const [deleting, setDeleting] = useState<Task | null>(null);
  const [historyTask, setHistoryTask] = useState<Task | null>(null);

  const patch = useAction(
    (v: { id: string; status: string }) =>
      postTaskApi(`/api/analysis/tasks/${encodeURIComponent(v.id)}`, "PATCH", { status: v.status }),
    ["analysis-tasks"],
  );
  const runNow = useAction(
    (id: string) =>
      unwrap(api.POST("/api/analysis/tasks/{task_id}/run", { params: { path: { task_id: id } } })),
    ["analysis-tasks", "analysis-runs", "notifications"],
  );
  const remove = useAction(
    (id: string) =>
      unwrap(api.DELETE("/api/analysis/tasks/{task_id}", { params: { path: { task_id: id } } })),
    ["analysis-tasks"],
  );

  const runTaskRow = (taskId: string) => {
    setError(null);
    setRunningIds((prev) => new Set(prev).add(taskId));
    runNow.mutate(taskId, {
      onError: (e) => setError(errorText(e)),
      onSettled: () =>
        setRunningIds((prev) => {
          const next = new Set(prev);
          next.delete(taskId);
          return next;
        }),
    });
  };

  const isTaskEmpty = tasks.isSuccess && tasks.data.length === 0;

  return (
    <>
      {error ? <div className="av-banner av-banner--danger" role="alert">{error}</div> : null}
      {isTaskEmpty ? (
        <EmptyState
          bordered
          icon={<Icon name="schedule" />}
          title={t("暂无定时任务：新建分析时点“定时”保存")}
          actions={<Link className="av-btn av-btn--secondary av-btn--sm" to="/analysis">{t("新建提问")}</Link>}
        />
      ) : (
        <section className="av-panel av-analysis__table">
          <QueryState
            query={tasks}
            isEmpty={(list) => !list.length}
            emptyIcon="schedule"
            emptyText={t("暂无定时任务：新建分析时点“定时”保存")}
            emptyAction={<Link className="av-btn av-btn--secondary" to="/analysis">{t("新建提问")}</Link>}
            compact
            rows={3}
          >
            {(list) =>
              list.map((task: Task) => {
                const isRunning = runningIds.has(task.id);
                return (
                  <div key={task.id} className="av-row av-task">
                    <span className="av-row__main">
                      <span className="av-row__title">{task.title}</span>
                      <span className="av-row__meta">{task.question}</span>
                      <span className="av-caption" title={task.schedule_cron ?? undefined}>
                        {describeCron(task.schedule_cron)}
                        {task.next_run_at ? t(" · 下次 {{v1}}", { v1: formatTime(task.next_run_at, tz) }) : ""}
                        {(task.window as { kind?: string } | null | undefined)?.kind === "last_month"
                          ? t(" · 上月对比前月")
                          : ""}
                      </span>
                      {task.model_choice?.model_id || task.skills?.length ? (
                        <span className="av-task__tags">
                          {task.model_choice?.model_id ? (
                            <span className="av-tag av-mono">{task.model_choice.model_id}</span>
                          ) : null}
                          {(task.skills ?? []).map((sk) => (
                            <span key={sk} className="av-tag av-mono">
                              <Icon name="skill" small />
                              {sk}
                            </span>
                          ))}
                        </span>
                      ) : null}
                      {task.paused_reason ? (
                        <span className="av-caption av-claim__bad">{t("已暂停：")}{task.paused_reason}</span>
                      ) : null}
                    </span>
                    <Status
                      value={task.status === "active" ? "active" : "paused"}
                      label={task.status === "active" ? t("启用") : t("暂停")}
                    />
                    <span className="av-actions">
                      {task.last_run_id ? (
                        <Link className="av-btn av-btn--ghost av-btn--sm" to={`/analysis/runs/${task.last_run_id}`}>
                          {t("最近一次")}
                        </Link>
                      ) : null}
                      <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={() => setHistoryTask(task)}>
                        {t("运行历史")}
                      </button>
                      <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={() => setEditing(task)}>
                        {t("编辑")}
                      </button>
                      <button
                        type="button"
                        className="av-btn av-btn--secondary av-btn--sm"
                        disabled={isRunning}
                        onClick={() => runTaskRow(task.id)}
                      >
                        <Icon name="play" />
                        {isRunning ? t("运行中…") : t("立即运行")}
                      </button>
                      <button
                        type="button"
                        className="av-btn av-btn--ghost av-btn--sm"
                        onClick={() =>
                          patch.mutate(
                            { id: task.id, status: task.status === "active" ? "paused" : "active" },
                            { onError: (e) => setError(errorText(e)) },
                          )
                        }
                      >
                        {task.status === "active" ? t("暂停") : t("启用")}
                      </button>
                      <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={() => setDeleting(task)}>
                        {t("删除")}
                      </button>
                    </span>
                  </div>
                );
              })
            }
          </QueryState>
        </section>
      )}
      {editing ? <ScheduleDrawer task={editing} onClose={() => setEditing(null)} /> : null}
      {historyTask ? <TaskRunsDrawer task={historyTask} onClose={() => setHistoryTask(null)} /> : null}
      <ConfirmDialog
        open={Boolean(deleting)}
        onOpenChange={(open) => !open && setDeleting(null)}
        tone="danger"
        title={t("删除定时任务？")}
        confirmLabel={t("删除")}
        description={
          deleting
            ? t("确认删除“{{title}}”？已产生的历史分析报告会保留。", { title: deleting.title })
            : undefined
        }
        onConfirm={async () => {
          if (!deleting) return;
          await remove.mutateAsync(deleting.id);
          setDeleting(null);
        }}
      />
    </>
  );
}
