import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";

import { api, unwrap, type Schemas } from "../../api/client";
import { errorText, useAction, useTimeZone } from "../../api/hooks";
import { SearchSelect } from "../../components/controls";
import { DateInput, Drawer, Hint, QueryState, Seg, Select } from "../../components/ui";
import { dayKey } from "../../format";
import { currentLanguage, t } from "../../i18n";
import { loadDashboardTemplates, TemplatePicker, type DashboardTemplate } from "./TemplatePicker";
import "./templateDashboard.css";

type Metric = Schemas["DashboardTemplateMetricOut"];
const GRAIN_LABEL: Record<string, string> = {
  day: t("按日"), week: t("按周"), month: t("按月"), quarter: t("按季"), year: t("按年"),
};

function MetricField({ label, metrics, value, onChange, suggestion, optional }: {
  label: string; metrics: Metric[]; value: string; onChange: (code: string) => void; suggestion: string; optional?: boolean;
}) {
  const [term, setTerm] = useState("");
  const keyword = term.trim().toLowerCase();
  const results = metrics.filter((m) => [m.name, m.code].some((v) => v.toLowerCase().includes(keyword)));
  return (
    <div className="av-field">
      <span className="av-label">{label}</span>
      <SearchSelect label={label} value={value} selected={metrics.find((m) => m.code === value)?.name}
        options={results.map((m) => ({ value: m.code, label: m.name, hint: m.code }))}
        placeholder={t("例如 {{name}}", { name: suggestion })} clearLabel={optional ? t("不添加") : undefined}
        onChange={onChange} onSearch={setTerm} />
    </div>
  );
}

export function TemplateDashboardDrawer({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate();
  const templates = useQuery({
    queryKey: ["dashboard-templates", currentLanguage()],
    queryFn: async () => {
      try { return await loadDashboardTemplates(); }
      catch { throw new Error(t("看板模板加载失败")); }
    },
  });
  const metrics = useQuery({
    queryKey: ["dashboard-template-metrics"],
    queryFn: ({ signal }) => unwrap(api.GET("/api/dashboard-templates/metrics", { signal })),
  });
  const [layout, setLayout] = useState<DashboardTemplate["layout"]>("ranking");
  const template = templates.data?.find((item) => item.layout === layout);
  const [customTitle, setCustomTitle] = useState<string>();
  const title = customTitle ?? template?.title ?? "";
  const [code, setCode] = useState("");
  const [secondary, setSecondary] = useState("");
  const [chosenDimension, setDimension] = useState("");
  const primary = metrics.data?.find((m) => m.code === code);
  // 展示名可以变化，绑定始终使用发布时的维度键。
  const dimension = primary?.dimensions.includes(chosenDimension) ? chosenDimension : primary?.dimensions[0] ?? "";
  const today = dayKey(new Date().toISOString(), useTimeZone());
  const [startOverride, setStart] = useState<string>();
  const [endOverride, setEnd] = useState<string>();
  const start = startOverride ?? new Date(Date.parse(today) - 29 * 86400000).toISOString().slice(0, 10);
  const end = endOverride ?? today;
  const [mode, setMode] = useState<"fixed" | "rolling">("fixed");
  const invalidDates = start && end && (
    start > end ? t("开始日期不能晚于结束日期") :
    (Date.parse(end) - Date.parse(start)) / 86400000 >= 3660 ? t("时间窗口最多为 3660 天") :
    mode === "rolling" && end > today ? t("滚动窗口的结束日期不能晚于今天") : ""
  );
  const create = useAction(() => unwrap(api.POST("/api/dashboards/from-template", { body: {
    title: title.trim(), layout, metric_code: code, secondary_metric_code: secondary || null,
    dimension, start_date: start, end_date: end, rolling: mode === "rolling",
  } })), ["dashboards"]);
  const ready = template && title.trim() && primary?.dimensions.includes(dimension) && start && end && !invalidDates
    && (!secondary || metrics.data?.some((m) => m.code === secondary && m.code !== code));

  return (
    <Drawer title={t("从模板创建")} width={620} onClose={() => { if (!create.isPending) onClose(); }} footer={<div className="av-actions">
      {primary ? <span className="av-caption" aria-live="polite">{t("{{count}} 张卡片", { count: secondary ? 5 : 4 })}</span> : null}
      <span className="av-compose__spacer" />
      <button type="button" className="av-btn av-btn--ghost av-btn--sm" disabled={create.isPending} onClick={onClose}>{t("取消")}</button>
      <button type="button" className="av-btn av-btn--primary av-btn--sm" disabled={!ready || create.isPending}
        onClick={() => create.mutate(undefined, { onSuccess: (d) => { onClose(); navigate(`/dashboards/${d.id}`); } })}>
        {create.isPending ? t("创建中…") : t("创建")}</button>
    </div>}>
      <QueryState query={templates} rows={2}>{(items) => template && <>
        <TemplatePicker templates={items} value={template} withSecondary={!!secondary} onChange={(item) => setLayout(item.layout)} />
        <label className="av-field"><span className="av-label">{t("看板名称")}</span>
          <input className="av-input" value={title} maxLength={200} onChange={(e) => setCustomTitle(e.target.value)} /></label>
        <QueryState query={metrics} rows={3} isEmpty={(items) => !items.some((m) => m.dimensions.length)}
          emptyText={t("没有可用的主指标。请先发布带有分组维度的指标，并确认你有权访问其数据来源。")}>
          {(items) => <>
            <div className="av-template-fields">
              <MetricField label={t("主指标")} metrics={items.filter((m) => m.dimensions.length)} value={code}
                suggestion={template.primary} onChange={(next) => {
                  setCode(next);
                  setDimension("");
                  if (next === secondary) setSecondary("");
                }} />
              <MetricField label={t("辅助指标（可选）")} optional metrics={items.filter((m) => m.code !== code)}
                value={secondary} suggestion={template.secondary} onChange={setSecondary} />
            </div>
            <div className="av-field"><span className="av-label">{t("分组维度")}</span>
              <Select label={t("分组维度")} value={dimension} onChange={setDimension} disabled={!primary}>
                {!primary ? <option value="">{t("例如 {{name}}", { name: template.dimension })}</option> : null}
                {primary?.dimensions.map((name) => <option key={name} value={name}>
                  {primary.dimension_labels && Object.hasOwn(primary.dimension_labels, name)
                    ? primary.dimension_labels[name].trim() || name : name}
                </option>)}
              </Select>
            </div>
            <div className="av-field"><span className="av-label">{t("时间窗口")} <Hint text={t("随日期滚动：保持区间长度，结束日与今天的间隔不变，对比期同步平移；固定区间：始终查这段时间")} /></span>
              <Seg<"fixed" | "rolling"> label={t("时间窗口")} value={mode} onChange={setMode}
                options={[{ value: "fixed", label: t("固定区间") }, { value: "rolling", label: t("随日期滚动") }]} />
            </div>
            <div className="av-template-fields">
              <div className="av-field"><span className="av-label">{t("开始日期")}</span>
                <DateInput label={t("开始日期")} value={start} onChange={setStart} /></div>
              <div className="av-field"><span className="av-label">{t("结束日期")}</span>
                <DateInput label={t("结束日期")} value={end} onChange={setEnd} invalid={!!invalidDates} /></div>
            </div>
            {primary && GRAIN_LABEL[primary.data_grain] ? <span className="av-caption">
              {t("数据粒度")} · {GRAIN_LABEL[primary.data_grain]}
            </span> : null}
            {invalidDates ? <div className="av-banner av-banner--warn" role="alert">{invalidDates}</div> : null}
            {create.isError ? <div className="av-banner av-banner--danger" role="alert">{errorText(create.error)}</div> : null}
          </>}
        </QueryState>
      </>}</QueryState>
    </Drawer>
  );
}
