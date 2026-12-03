// 系统状态（管理员）：后台执行器（worker）实例与槽位、正在执行的作业、各类作业的排队情况。每 10 秒刷新。
import { useQuery } from "@tanstack/react-query";

import { api, unwrap, type Schemas } from "../../api/client";
import { useTimeZone } from "../../api/hooks";
import { Banner, Crumbs, Empty, Hint, Icon, PaneHeader, Pill, QueryState } from "../../components/ui";
import { formatTime } from "../../format";
import { t } from "../../i18n";
import { SettingsTabs, useMe } from "../../layout/Shell";

type SystemStatus = Schemas["SystemStatusOut"];
type Worker = SystemStatus["workers"][number];

const KIND_LABEL: Record<string, string> = {
  collect: t("元数据采集"),
  analysis: t("定时分析"),
  analysis_run: t("分析"),
  import: t("导入"),
  dashboard_refresh: t("看板刷新"),
};

export function kindLabel(kind: string): string {
  return KIND_LABEL[kind] ?? kind;
}

function Kpi({ label, value, note, tone }: { label: string; value: string; note?: string; tone?: "warn" | "danger" }) {
  return (
    <div className="av-kpi">
      <span className="av-kpi__label">{label}</span>
      <span className={`av-kpi__value${tone ? ` av-system__value--${tone}` : ""}`}>{value}</span>
      {note ? <span className="av-kpi__delta">{note}</span> : null}
    </div>
  );
}

function WorkerRow({ worker, tz }: { worker: Worker; tz: string }) {
  const running = worker.running ?? [];
  const slots = worker.slots ?? null;
  return (
    <tr>
      <td>
        <div className="av-system__worker">
          <span className="av-mono">{worker.host ? `${worker.host}${worker.pid ? `:${worker.pid}` : ""}` : worker.id}</span>
          {worker.version ? <span className="av-caption">v{worker.version}</span> : <span className="av-caption">{t("旧版本，未上报详情")}</span>}
        </div>
      </td>
      <td className="av-num">
        {slots == null ? "—" : (
          <span className="av-system__slots" aria-label={t("已用 {{used}} / 共 {{total}} 个槽位", { used: running.length, total: slots })}>
            {Array.from({ length: slots }, (_, i) => <i key={i} className={i < running.length ? "is-busy" : ""} />)}
            <span>{running.length}/{slots}</span>
          </span>
        )}
      </td>
      <td>
        {running.length ? (
          <ul className="av-system__jobs">
            {running.map((job) => (
              <li key={job.job_id}>
                <Pill tone="info">{kindLabel(job.kind)}</Pill>
                <span className="av-caption av-mono" title={job.job_id}>{t("开始于 {{time}}", { time: formatTime(job.started_at, tz) })}</span>
              </li>
            ))}
          </ul>
        ) : <span className="av-caption">{t("空闲")}</span>}
      </td>
      <td className="av-mono">{worker.last_seen ? formatTime(worker.last_seen, tz) : "—"}</td>
    </tr>
  );
}

export function SystemStatusPage() {
  const me = useMe();
  const tz = useTimeZone();
  const isAdmin = !!me.data?.roles.includes("admin");
  const status = useQuery({
    queryKey: ["system-status"],
    enabled: isAdmin,
    refetchInterval: 10_000,
    queryFn: ({ signal }) => unwrap(api.GET("/api/system/status", { signal })),
  });

  return (
    <div className="av-fill">
      <Crumbs back={{ label: t("工作台"), to: "/" }} items={[t("设置"), t("系统状态")]} />
      <div className="av-pagehd">
        <div className="av-pagehd__title">
          <h1>{t("设置")}</h1>
          <SettingsTabs current="system" />
        </div>
        <div className="av-actions">
          <button type="button" className="av-btn av-btn--secondary" disabled={!isAdmin || status.isFetching}
            aria-busy={status.isFetching} onClick={() => void status.refetch()}>
            <Icon name="refresh" small />{t("刷新")}
          </button>
        </div>
      </div>
      <div className="av-scroll">
        <div className="av-system">
          <QueryState query={status} rows={4}>
            {(s) => {
              const workers = s.workers ?? [];
              const totalSlots = workers.reduce((n, w) => n + (w.slots ?? 0), 0);
              const busySlots = workers.reduce((n, w) => n + (w.running?.length ?? 0), 0);
              const queued = s.queues.reduce((n, q) => n + q.queued, 0);
              const oldest = s.queues.map((q) => q.oldest_queued_at).filter((v): v is string => !!v).sort()[0];
              return (
                <>
                  {!s.redis ? <Banner message={{ ok: false, text: t("Redis 不可用：无法读取 worker 心跳，作业唤醒与跨副本推送退化为定时轮询。排队数据仍来自元数据库。") }} /> : null}
                  {s.redis && !workers.length ? <Banner message={{ ok: false, text: t("没有在线的 worker：排队的作业会在 worker 启动后开始执行。") }} /> : null}
                  <div className="av-kpis">
                    <Kpi label={t("在线 worker")} value={String(workers.length)} tone={s.redis && !workers.length ? "danger" : undefined} />
                    <Kpi label={t("槽位占用")} value={totalSlots ? `${busySlots}/${totalSlots}` : "—"}
                      note={totalSlots ? t("长作业最多占用每个 worker 的 {{count}} 个槽位", { count: Math.max(1, (workers[0]?.long_slots ?? 1)) }) : undefined} />
                    <Kpi label={t("排队作业")} value={String(queued)} tone={queued && !workers.length ? "warn" : undefined}
                      note={oldest ? t("最早排队于 {{time}}", { time: formatTime(oldest, tz) }) : undefined} />
                    <Kpi label={t("等待接管")} value={String(s.expired_leases)} tone={s.expired_leases ? "warn" : undefined}
                      note={t("执行进程已退出、租约过期的作业，下一轮扫描时重新排队或终结")} />
                  </div>

                  <section className="av-pane">
                    <PaneHeader title={<>{t("Worker 实例")} <Hint text={t("每个 worker 进程有若干槽位，可同时执行多个作业；采集、分析、导入这类长作业最多占用槽位数减一，保证短作业不被饿死。")} /></>} count={workers.length} />
                    {workers.length ? (
                      <div className="av-table-wrap"><table className="av-table">
                        <thead><tr><th>{t("实例")}</th><th className="av-num">{t("槽位")}</th><th>{t("正在执行")}</th><th>{t("最近心跳")}</th></tr></thead>
                        <tbody>{workers.map((w) => <WorkerRow key={w.id} worker={w} tz={tz} />)}</tbody>
                      </table></div>
                    ) : <Empty compact text={s.redis ? t("没有在线的 worker") : t("Redis 不可用，无法读取 worker 心跳")} />}
                  </section>

                  <section className="av-pane">
                    <PaneHeader title={t("作业队列")} count={s.queues.length} />
                    {s.queues.length ? (
                      <div className="av-table-wrap"><table className="av-table">
                        <thead><tr><th>{t("作业类型")}</th><th className="av-num">{t("排队")}</th><th className="av-num">{t("执行中")}</th><th>{t("最早排队")}</th></tr></thead>
                        <tbody>{s.queues.map((q) => (
                          <tr key={q.kind}>
                            <td>{kindLabel(q.kind)}</td>
                            <td className="av-num">{q.queued}</td>
                            <td className="av-num">{q.running}</td>
                            <td className="av-mono">{q.oldest_queued_at ? formatTime(q.oldest_queued_at, tz) : "—"}</td>
                          </tr>
                        ))}</tbody>
                      </table></div>
                    ) : <Empty compact text={t("没有排队或执行中的作业")} />}
                  </section>
                </>
              );
            }}
          </QueryState>
        </div>
      </div>
    </div>
  );
}
