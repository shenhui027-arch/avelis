// 审计与防篡改验真（管理员）：历史哈希链状态、按需全链验真、携带请求链路上下文的安全审计检索。
import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { api, unwrap, type Schemas } from "../../api/client";
import { errorText, useTimeZone } from "../../api/hooks";
import { Banner, Empty, Hint, PaneHeader, QueryState, Status } from "../../components/ui";
import { formatTime } from "../../format";
import { t } from "../../i18n";
import { SettingsHeader, useMe } from "../../layout/Shell";

type AuditRow = Schemas["AuditOut"];
type VerifyOut = Schemas["HistoryVerifyOut"];

export function AuditCompliancePage() {
  const me = useMe();
  const tz = useTimeZone();
  const isAdmin = !!me.data?.roles.includes("admin");

  const [actionFilter, setActionFilter] = useState("");
  const [actorFilter, setActorFilter] = useState("");
  const [requestIdFilter, setRequestIdFilter] = useState("");
  const [ipFilter, setIpFilter] = useState("");
  const [verifyReport, setVerifyReport] = useState<VerifyOut | null>(null);
  const [verifyError, setVerifyError] = useState<string | null>(null);

  const historyStatus = useQuery({
    queryKey: ["history-status"],
    enabled: isAdmin,
    queryFn: ({ signal }) => unwrap(api.GET("/api/history/status", { signal })),
  });

  const auditList = useQuery({
    queryKey: ["audit-events", actionFilter, actorFilter, requestIdFilter, ipFilter],
    enabled: isAdmin,
    queryFn: ({ signal }) => unwrap(
      api.GET("/api/audit", {
        params: {
          query: {
            action: actionFilter.trim() || undefined,
            actor_name: actorFilter.trim() || undefined,
            request_id: requestIdFilter.trim() || undefined,
            client_ip: ipFilter.trim() || undefined,
            limit: 200,
          },
        },
        signal,
      }),
    ),
  });

  const verifyMutation = useMutation({
    mutationFn: () => unwrap(api.GET("/api/history/verify")),
    onSuccess: (report) => {
      setVerifyError(null);
      setVerifyReport(report);
    },
    onError: (err) => {
      setVerifyError(errorText(err));
    },
  });

  const hasFilters = Boolean(actionFilter || actorFilter || requestIdFilter || ipFilter);
  const resetFilters = () => {
    setActionFilter("");
    setActorFilter("");
    setRequestIdFilter("");
    setIpFilter("");
  };

  return (
    <div className="av-fill">
      <SettingsHeader current="audit">
        <div className="av-actions">
          <button
            type="button"
            className="av-btn av-btn--secondary"
            disabled={!isAdmin || verifyMutation.isPending}
            onClick={() => verifyMutation.mutate()}
          >
            {verifyMutation.isPending ? t("验真中…") : t("验证历史记录")}
          </button>
        </div>
      </SettingsHeader>

      <div className="av-workspace">
        <section className="av-pane">
          <PaneHeader title={<>{t("历史记录完整性")} <Hint text={t("检查元数据和治理审计记录是否被改动。验证不会修改历史记录。")} /></>} />
          <div className="av-panel__bd av-asset-stack py-3">
            <QueryState query={historyStatus}>
              {(st) => (
                <dl className="av-kv gap-y-1.5">
                  <dt>{t("累计入链记录")}</dt>
                  <dd className="av-mono">{st.chained_rows ?? 0}</dd>
                  <dt>{t("历史保留期")}</dt>
                  <dd>{st.retention_days > 0 ? t("{{days}} 天", { days: st.retention_days }) : t("永久保留")}</dd>
                  <dt>{t("最近清理")}</dt>
                  <dd className="av-mono">
                    {st.last_purge && typeof st.last_purge.at === "string" ? formatTime(st.last_purge.at, tz) : t("暂无")}
                  </dd>
                </dl>
              )}
            </QueryState>

            {verifyError ? <Banner message={{ ok: false, text: verifyError }} /> : null}
            {verifyReport ? (
              <div className={`av-banner ${verifyReport.ok ? "av-banner--ok" : "av-banner--danger"}`} role="status">
                <strong>{verifyReport.ok ? t("全链验真通过") : t("发现哈希链异常")}</strong>
                <span>
                  {t("已核验 {{count}} 条记录，问题数：{{issues}}", {
                    count: verifyReport.checked_rows ?? 0,
                    issues: verifyReport.issue_count,
                  })}
                </span>
                {verifyReport.first_break ? (
                  <span>
                    {verifyReport.first_break.detail}
                  </span>
                ) : null}
              </div>
            ) : null}
          </div>

          <PaneHeader title={t("安全与治理审计日志")} count={auditList.isSuccess ? auditList.data.length : undefined}>
            {hasFilters ? (
              <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={resetFilters}>
                {t("重置筛选")}
              </button>
            ) : null}
          </PaneHeader>
          <div className="av-panel__bd av-audit-filters border-b border-line-subtle py-2.5">
            <input
              className="av-input"
              aria-label={t("按动作筛选")}
              placeholder={t("动作（如 answer.view）")}
              value={actionFilter}
              onChange={(e) => setActionFilter(e.target.value)}
            />
            <input
              className="av-input"
              aria-label={t("按账号筛选")}
              placeholder={t("操作人账号")}
              value={actorFilter}
              onChange={(e) => setActorFilter(e.target.value)}
            />
            <input
              className="av-input av-mono"
              aria-label={t("按来源 IP 筛选")}
              placeholder={t("来源 IP")}
              value={ipFilter}
              onChange={(e) => setIpFilter(e.target.value)}
            />
            <input
              className="av-input av-mono"
              aria-label={t("按请求号筛选")}
              placeholder={t("请求追踪号")}
              value={requestIdFilter}
              onChange={(e) => setRequestIdFilter(e.target.value)}
            />
          </div>

          <div className="av-scroll">
            <QueryState
              query={auditList}
              isEmpty={(rows) => !rows.length}
              emptyText={t("没有符合条件的审计记录")}
            >
              {(rows: AuditRow[]) => (
                <table className="av-table">
                  <thead>
                    <tr>
                      <th>{t("时间")}</th>
                      <th>{t("操作人")}</th>
                      <th>{t("动作")}</th>
                      <th>{t("对象")}</th>
                      <th>{t("来源 IP")}</th>
                      <th>{t("请求追踪号")}</th>
                      <th>{t("结果")}</th>
                      <th>{t("详情摘要")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row) => (
                      <tr key={row.id}>
                        <td className="av-mono">{formatTime(row.at, tz)}</td>
                        <td className="av-mono">{row.actor}</td>
                        <td><button type="button" className="av-btn av-btn--ghost av-btn--sm -ml-2" title={row.action}
                          onClick={() => setActionFilter(row.action)}>{actionLabel(row.action)}</button></td>
                        <td>{OBJECT_LABEL[row.object_type] ?? row.object_type}</td>
                        <td className="av-mono">{row.client_ip ?? "—"}</td>
                        <td className="av-mono" title={row.user_agent ?? undefined}>
                          {row.request_id ? row.request_id.slice(0, 12) : "—"}
                        </td>
                        <td>
                          <Status value={row.outcome === "failure" ? "failed" : "active"} label={row.outcome === "failure" ? t("失败") : t("成功")} />
                        </td>
                        <td className="av-caption">{summarizeDetail(row.detail)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </QueryState>
            {!isAdmin ? <Empty compact text={t("仅管理员可查看审计与全链验真")} /> : null}
          </div>
        </section>
      </div>
    </div>
  );
}

const OBJECT_LABEL: Record<string, string> = {
  user: t("用户"), datasource: t("数据源"), asset: t("数据资产"), answer: t("回答"),
  analysis_run: t("深度分析"), analysis_task: t("定时任务"), ask_thread: t("对话"),
  metric: t("指标口径"), metric_version: t("指标版本"), dashboard: t("看板"),
  domain: t("业务域"), experience: t("经验"), join_path: t("关联路径"), verified_query: t("标准查询"),
  import_batch: t("导入批次"), import_job: t("血缘导入"), history: t("历史记录"),
  model_provider: t("模型提供方"), model_settings: t("模型配置"), app_setting: t("设置"),
  webhook_subscription: t("通知订阅"), personal_access_token: t("个人令牌"), skill: t("技能"), skill_version: t("技能版本"),
};

const ACTION_LABEL: Record<string, string> = {
  "auth.login": t("登录"), "auth.logout": t("退出登录"), "auth.refresh": t("刷新会话"),
  "auth.login_failed": t("登录失败"), "auth.login_locked": t("登录触发锁定"),
  "auth.login_failure_threshold": t("登录失败超过阈值"), "auth.password_changed": t("修改密码"),
  "auth.totp_enabled": t("启用双因素认证"), "auth.totp_disabled": t("停用双因素认证"),
  "user.password_reset": t("重置密码"), "user.revoke_sessions": t("强制下线"),
  "user.anonymized": t("用户匿名化注销"), "answer.view": t("查看回答"), "answer.feedback": t("反馈"),
  "datasource.test": t("测试连接"), "history.verify": t("验证历史记录"), ask: t("问数"), collect: t("采集"),
};

const ACTION_VERB: Record<string, string> = {
  create: t("创建"), update: t("更新"), delete: t("删除"), approve: t("批准"), reject: t("驳回"),
  submit: t("提交"), archive: t("归档"), export: t("导出"), import: t("导入"), revoke: t("吊销"),
};

function actionLabel(action: string): string {
  return ACTION_LABEL[action] ?? ACTION_VERB[action.split(".").pop() ?? ""] ?? action;
}

const DETAIL_FIELDS: Record<string, string> = {
  username: t("账号"), name: t("名称"), title: t("标题"), version: t("版本"), version_no: t("版本"),
  row_count: t("行数"), failures: t("失败次数"), issue_count: t("问题数"), format: t("格式"),
  column: t("列名"), reason: t("原因"), note: t("备注"), summary: t("摘要"),
};

function summarizeDetail(detail: AuditRow["detail"]): string {
  if (!detail) return "—";
  const methods: Record<string, string> = { totp: t("双因素认证"), oidc: "OIDC", forward_auth: t("反向代理认证") };
  const summary = Object.entries(DETAIL_FIELDS).flatMap(([key, label]) => {
    const value = detail[key];
    return typeof value === "number" || (typeof value === "string" && value.length)
      ? [t("{{label}}：{{value}}", { label, value })] : [];
  });
  if (typeof detail.via === "string") summary.push(methods[detail.via] ?? detail.via);
  return summary.join(" · ") || "—";
}
