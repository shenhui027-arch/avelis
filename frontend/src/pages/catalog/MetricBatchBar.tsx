import { useState, type Dispatch, type SetStateAction } from "react";
import { useQueryClient } from "@tanstack/react-query";

import type { Domain, Metric } from "../../api/hooks";
import { Banner, useMessage } from "../../components/ui";
import { t } from "../../i18n";
import { Button, ConfirmDialog, Select } from "../../ui";
import { batchMetricsAction } from "./governanceApi";

import { targets, visibleSelection, type Action, type Plan } from "./metricSelection";

export function MetricBatchBar({ visible, selected, setSelected, domains }: {
  visible: Metric[];
  selected: Set<string>;
  setSelected: Dispatch<SetStateAction<Set<string>>>;
  domains: Domain[];
}) {
  const qc = useQueryClient();
  const [domainId, setDomainId] = useState("");
  const [plan, setPlan] = useState<Plan | null>(null);
  const [message, setMessage] = useMessage();
  const [errors, setErrors] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const { current, hidden } = visibleSelection(visible, selected);
  const prepare = (action: Action) => {
    setMessage(null);
    setErrors([]);
    setPlan({ action, rows: targets(current, action), domainId, hidden });
  };
  const eligible = plan?.rows.filter(row => row.targetId) ?? [];
  const stale = plan && JSON.stringify(plan.rows) !== JSON.stringify(targets(current, plan.action));
  const label = plan?.action === "archive" ? t("批量归档")
    : plan?.action === "submit" ? t("批量提交复核") : t("调整业务域");
  const skipped = plan?.action === "archive" ? t("无已发布版本，跳过") : t("无草稿，跳过");

  const execute = async () => {
    if (!plan || stale || busy || !eligible.length || eligible.length > 100) return;
    setBusy(true);
    const ids = eligible.map(row => row.targetId!);
    try {
      const response = await batchMetricsAction(plan.action === "assign_domain"
        ? { action: plan.action, metric_ids: ids, domain_id: plan.domainId }
        : { action: plan.action, version_ids: ids, reason: plan.action === "archive" ? t("批量归档") : undefined });
      const results = new Map(response.results.map(r => [r.id, r]));
      const done = new Set<string>();
      const issues: string[] = [];
      for (const row of plan.rows) {
        const result = row.targetId ? results.get(row.targetId) : null;
        if (result?.ok) done.add(row.id);
        else issues.push(row.name + " · " + (!row.targetId ? skipped : result?.error || t("未收到操作结果")));
      }
      setSelected(prev => new Set([...prev].filter(id => !done.has(id))));
      setErrors(issues);
      setMessage({ ok: !issues.length, text: t("批量操作完成：成功 {{ok}}，失败 {{fail}}", {
        ok: done.size, fail: eligible.length - done.size,
      }) });
      for (const key of ["metrics", "governance-overview", "catalog-counts"]) {
        void qc.invalidateQueries({ queryKey: [key] });
      }
    } catch (e) {
      setMessage({ ok: false, text: e instanceof Error ? e.message : t("操作失败") });
    } finally {
      setBusy(false);
    }
  };

  return <>
    <Banner message={message} />
    {errors.length > 0 && (
      <ul className="mx-6 max-h-40 overflow-auto text-caption text-danger" aria-live="polite">
        {errors.map((error, index) => <li key={index}>{error}</li>)}
      </ul>
    )}
    {selected.size > 0 && (
      <div className="av-gov-batch-bar mx-3 my-2 tablet:mx-6 tablet:my-3">
        <div className="text-caption-strong text-fg" role="status">
          {t("已选 {{count}} 项", { count: selected.size })}
          {hidden > 0 && <span className="ml-2 text-fg-secondary">{t("筛选外 {{n}} 项不参与操作", { n: hidden })}</span>}
          <div className="mt-1 text-caption text-fg-secondary">
            {t("可提交草稿 {{drafts}} · 可归档发布版 {{published}}", {
              drafts: targets(current, "submit").filter(row => row.targetId).length,
              published: targets(current, "archive").filter(row => row.targetId).length,
            })}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="secondary" disabled={busy || !current.length} onClick={() => prepare("submit")}>
            {t("批量提交复核")}
          </Button>
          <Button size="sm" variant="secondary" disabled={busy || !current.length} onClick={() => prepare("archive")}>
            {t("批量归档")}
          </Button>
          <Select size="sm" aria-label={t("目标业务域")} value={domainId} onValueChange={setDomainId}
            placeholder={t("移至业务域")} options={domains.map(d => ({ value: d.id, label: d.name }))} />
          <Button size="sm" variant="primary" disabled={busy || !domainId || !current.length} onClick={() => prepare("assign_domain")}>
            {t("调整业务域")}
          </Button>
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => setSelected(new Set())}>{t("取消")}</Button>
        </div>
      </div>
    )}
    {plan && (
      <ConfirmDialog
        open
        onOpenChange={open => { if (!open) setPlan(null); }}
        title={label}
        description={t("仅处理下列可操作项，共 {{n}} 项", { n: eligible.length })}
        confirmLabel={label}
        tone={plan.action === "archive" ? "danger" : "default"}
        confirmDisabled={!!stale || !eligible.length || eligible.length > 100}
        onConfirm={execute}
      >
        {!!plan.hidden && <p>{t("筛选外 {{n}} 项不参与操作", { n: plan.hidden })}</p>}
        {plan.action === "assign_domain" && <p>{t("目标业务域")} · {domains.find(d => d.id === plan.domainId)?.name}</p>}
        {stale && <p role="alert">{t("选择或版本已变化，请重新确认")}</p>}
        {eligible.length > 100 && <p role="alert">{t("单次最多处理 100 项，请缩小选择范围")}</p>}
        <ul className="max-h-64 overflow-auto divide-y divide-line-subtle text-body-compact">
          {plan.rows.map(row => (
            <li key={row.id} className="flex items-baseline justify-between gap-3 py-2">
              <span className="min-w-0 [overflow-wrap:anywhere]">{row.name}</span>
              <span className="max-w-1/2 shrink-0 text-right text-fg-secondary">
                {row.targetId ? row.version != null ? "V" + row.version : null : skipped}
              </span>
            </li>
          ))}
        </ul>
      </ConfirmDialog>
    )}
  </>;
}
