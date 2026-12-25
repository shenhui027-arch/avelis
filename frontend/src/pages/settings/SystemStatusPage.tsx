// 系统状态（管理员）：后台执行器（worker）实例与槽位、正在执行的作业、各类作业的排队情况。每 10 秒刷新。
import { useQuery } from "@tanstack/react-query";

import { api, unwrap, type Schemas } from "../../api/client";
import { useTimeZone } from "../../api/hooks";
import { Hint, Icon } from "../../components/Icon";
import { formatTime } from "../../format";
import { t } from "../../i18n";
import { SettingsHeader, useMe } from "../../layout/Shell";
import { Badge, Button, DataState, EmptyState, KpiCard, Notice, Panel, PanelHeader, Table, TBody, Td, Th, THead, Tr } from "../../ui";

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

function WorkerRow({ worker, tz }: { worker: Worker; tz: string }) {
  const running = worker.running ?? [];
  const slots = worker.slots ?? null;
  return (
    <Tr>
      <Td>
        <div className="flex flex-col gap-0.5">
          <span className="font-code text-body-compact text-fg">
            {worker.host ? `${worker.host}${worker.pid ? `:${worker.pid}` : ""}` : worker.id}
          </span>
          {worker.version
            ? <span className="text-caption text-fg-tertiary">v{worker.version}</span>
            : <span className="text-caption text-fg-tertiary">{t("旧版本，未上报详情")}</span>}
        </div>
      </Td>
      <Td numeric>
        {slots == null ? "—" : (
          <span
            className="inline-flex items-center gap-1.5"
            aria-label={t("已用 {{used}} / 共 {{total}} 个槽位", { used: running.length, total: slots })}
          >
            <span className="inline-flex items-center gap-1" aria-hidden>
              {Array.from({ length: slots }, (_, i) => (
                <span
                  key={i}
                  className={i < running.length ? "size-2 rounded-xs bg-accent" : "size-2 rounded-xs border border-line-strong bg-line/50"}
                />
              ))}
            </span>
            <span className="font-code text-caption text-fg-secondary">{running.length}/{slots}</span>
          </span>
        )}
      </Td>
      <Td>
        {running.length ? (
          <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0">
            {running.map((job) => (
              <li key={job.job_id} className="inline-flex items-center gap-1.5">
                <Badge tone="accent" variant="soft" size="sm">{kindLabel(job.kind)}</Badge>
                <span className="font-code text-caption text-fg-tertiary" title={job.job_id}>
                  {t("开始于 {{time}}", { time: formatTime(job.started_at, tz) })}
                </span>
              </li>
            ))}
          </ul>
        ) : <span className="text-caption text-fg-tertiary">{t("空闲")}</span>}
      </Td>
      <Td mono muted>{worker.last_seen ? formatTime(worker.last_seen, tz) : "—"}</Td>
    </Tr>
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

  const dataStatus = status.isPending ? "loading" : status.isError ? "error" : "ready";

  return (
    <div className="av-fill">
      <SettingsHeader current="system">
        <div className="av-actions">
          <Button
            variant="secondary"
            size="sm"
            loading={status.isFetching}
            disabled={!isAdmin}
            iconStart={<Icon name="refresh" small />}
            onClick={() => void status.refetch()}
          >
            {t("刷新")}
          </Button>
        </div>
      </SettingsHeader>
      <div className="av-scroll">
        <div className="flex flex-col gap-4 pb-6">
          <DataState
            status={dataStatus}
            error={status.error ? String(status.error) : null}
            onRetry={() => void status.refetch()}
          >
            {status.data ? (() => {
              const s = status.data;
              const workers = s.workers ?? [];
              const totalSlots = workers.reduce((n, w) => n + (w.slots ?? 0), 0);
              const busySlots = workers.reduce((n, w) => n + (w.running?.length ?? 0), 0);
              const queued = s.queues.reduce((n, q) => n + q.queued, 0);
              const oldest = s.queues.map((q) => q.oldest_queued_at).filter((v): v is string => !!v).sort()[0];
              return (
                <>
                  {!s.redis ? (
                    <Notice tone="danger" className="border-danger/25 bg-danger-subtle">
                      {t("Redis 不可用：无法读取 worker 心跳，作业唤醒与跨副本推送退化为定时轮询。排队数据仍来自元数据库。")}
                    </Notice>
                  ) : !workers.length ? (
                    <Notice tone="danger" className="border-danger/25 bg-danger-subtle">
                      {t("没有在线的 worker：排队的作业会在 worker 启动后开始执行。")}
                    </Notice>
                  ) : s.expired_leases ? (
                    <Notice tone="warn" className="border-warn/25 bg-warn-subtle">
                      {t("执行器在线，部分作业正在等待接管。")}
                    </Notice>
                  ) : (
                    <Notice tone="ok" className="border-ok/25 bg-ok-subtle">
                      {t("执行器在线，作业队列可读取。")}
                    </Notice>
                  )}

                  <div className="grid grid-cols-1 gap-3 tablet:grid-cols-2 desktop:grid-cols-4">
                    <KpiCard
                      className="h-full"
                      title={t("在线 Worker")}
                      value={s.redis ? String(workers.length) : "—"}
                      source={s.redis && !workers.length ? <Badge tone="danger" variant="soft" size="sm">{t("异常")}</Badge> : undefined}
                    />
                    <KpiCard
                      className="h-full"
                      title={
                        <span className="inline-flex items-center gap-1">
                          {t("槽位占用")}
                          {totalSlots ? (
                            <Hint text={t("长作业最多占用每个 worker 的 {{count}} 个槽位", { count: Math.max(1, (workers[0]?.long_slots ?? 1)) })} />
                          ) : null}
                        </span>
                      }
                      value={totalSlots ? `${busySlots}/${totalSlots}` : "—"}
                    />
                    <KpiCard
                      className="h-full"
                      title={
                        <span className="inline-flex items-center gap-1">
                          {t("排队作业")}
                          {oldest ? <Hint text={t("最早排队于 {{time}}", { time: formatTime(oldest, tz) })} /> : null}
                        </span>
                      }
                      value={String(queued)}
                      source={queued && !workers.length ? <Badge tone="warn" variant="soft" size="sm">{t("等待")}</Badge> : undefined}
                    />
                    <KpiCard
                      className="h-full"
                      title={
                        <span className="inline-flex items-center gap-1">
                          {t("等待接管")}
                          <Hint text={t("执行进程已退出、租约过期的作业，下一轮扫描时重新排队或终结")} />
                        </span>
                      }
                      value={String(s.expired_leases)}
                      source={s.expired_leases ? <Badge tone="warn" variant="soft" size="sm">{t("待处理")}</Badge> : undefined}
                    />
                  </div>

                  <Panel padding="none">
                    <PanelHeader
                      title={
                        <span className="inline-flex items-center gap-1.5">
                          {t("Worker 实例")}
                          <Hint text={t("每个 worker 进程有若干槽位，可同时执行多个作业；采集、分析、导入这类长作业最多占用槽位数减一，保证短作业不被饿死。")} />
                          <Badge tone="neutral" variant="soft" size="sm" numeric>{workers.length}</Badge>
                        </span>
                      }
                    />
                    {workers.length ? (
                      <Table variant="plain" density="compact">
                        <THead>
                          <Tr>
                            <Th>{t("实例")}</Th>
                            <Th numeric>{t("槽位")}</Th>
                            <Th>{t("正在执行")}</Th>
                            <Th>{t("最近心跳")}</Th>
                          </Tr>
                        </THead>
                        <TBody>
                          {workers.map((w) => <WorkerRow key={w.id} worker={w} tz={tz} />)}
                        </TBody>
                      </Table>
                    ) : (
                      <EmptyState
                        size="sm"
                        title={s.redis ? t("没有在线的 worker") : t("Redis 不可用，无法读取 worker 心跳")}
                      />
                    )}
                  </Panel>

                  <Panel padding="none">
                    <PanelHeader
                      title={
                        <span className="inline-flex items-center gap-1.5">
                          {t("作业队列")}
                          <Badge tone="neutral" variant="soft" size="sm" numeric>{s.queues.length}</Badge>
                        </span>
                      }
                    />
                    {s.queues.length ? (
                      <Table variant="plain" density="compact">
                        <THead>
                          <Tr>
                            <Th>{t("作业类型")}</Th>
                            <Th numeric>{t("排队")}</Th>
                            <Th numeric>{t("执行中")}</Th>
                            <Th>{t("最早排队")}</Th>
                          </Tr>
                        </THead>
                        <TBody>
                          {s.queues.map((q) => (
                            <Tr key={q.kind}>
                              <Td>{kindLabel(q.kind)}</Td>
                              <Td numeric>{q.queued}</Td>
                              <Td numeric>{q.running}</Td>
                              <Td mono muted>{q.oldest_queued_at ? formatTime(q.oldest_queued_at, tz) : "—"}</Td>
                            </Tr>
                          ))}
                        </TBody>
                      </Table>
                    ) : (
                      <EmptyState size="sm" title={t("没有排队或执行中的作业")} />
                    )}
                  </Panel>
                </>
              );
            })() : null}
          </DataState>
        </div>
      </div>
    </div>
  );
}
