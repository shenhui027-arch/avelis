// AI 生成看板（ADR 0027）：用户写目标、选刷新计划与卡片数量，发起一次“产出看板”的分析运行；
// 进度与确认沿用分析时间线，运行成功后看板已直接保存，分析页显示生成结果。
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { api, unwrap } from "../../api/client";
import { errorText, useAction } from "../../api/hooks";
import { Drawer, Hint, Icon, Seg, Tile } from "../../components/ui";
import { t } from "../../i18n";
import { CronPicker, describeCron } from "../analysis/CronPicker";
import { ModelPicker, useModelChoice } from "../analysis/ModelPicker";

const SIZES = [
  { value: "6", label: t("精简"), hint: t("最多 6 张卡片") },
  { value: "12", label: t("标准"), hint: t("最多 12 张卡片") },
  { value: "20", label: t("详细"), hint: t("最多 20 张卡片") },
];

export function GenerateDashboardDrawer({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate();
  const picker = useModelChoice();
  const [goal, setGoal] = useState("");
  const [cron, setCron] = useState("0 8 * * *");
  const [size, setSize] = useState("12");
  const [error, setError] = useState<string | null>(null);
  const [touched, setTouched] = useState(false);
  const short = goal.trim().length < 2;
  const start = useAction(() => unwrap(api.POST("/api/analysis/runs", {
    body: {
      question: goal.trim(), deliverable: "dashboard",
      dashboard: { refresh_cron: cron || null, max_cards: Number(size) }, ...picker.body,
    },
  })), ["analysis-runs", "analysis-conversations"]);
  const submit = () => {
    setTouched(true);
    if (short) return;
    setError(null);
    start.mutate(undefined, {
      onSuccess: (run) => { onClose(); navigate(`/analysis/runs/${run.id}`); },
      onError: (e) => setError(errorText(e)),
    });
  };
  return (
    <Drawer title={t("AI 生成看板")} width={560} onClose={onClose} footer={<div className="av-actions">
      <ModelPicker state={picker} />
      <span className="av-compose__spacer" />
      <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={onClose}>{t("取消")}</button>
      <button type="button" className="av-btn av-btn--primary av-btn--sm" disabled={start.isPending} onClick={submit}>
        <Icon name="sparkle" small />{start.isPending ? t("正在发起…") : t("开始生成")}</button>
    </div>}>
      {error ? <div className="av-banner av-banner--danger" role="alert">{error}</div> : null}
      <label className="av-field"><span className="av-label">{t("想在看板上看什么")}</span>
        <textarea className="av-textarea" rows={4} maxLength={2000} value={goal} autoFocus aria-invalid={touched && short}
          placeholder={t("例如：每天看主要指标的走势和构成，按周对比，找出变化最大的部分")}
          onChange={(e) => { setGoal(e.target.value); if (touched) setTouched(false); }} />
        {touched && short ? <span className="av-dash-generate__error">{t("先写下想看什么")}</span> : null}
      </label>
      <p className="av-caption">{t("AI 只用你有权限的口径与数据表，先用登记过的口径，没有口径覆盖的才用探索查询。每张卡片都可以打开取数依据；生成后直接保存为你的看板，可以继续拖拽编辑。")}</p>
      <div className="av-field"><span className="av-label">{t("卡片数量")}</span>
        <Seg<string> label={t("卡片数量")} value={size} onChange={setSize} options={SIZES} /></div>
      <div className="av-field"><span className="av-label">{t("刷新计划")} <Hint text={t("看板生成后按这个计划在后台以你的身份重查全部卡片；之后可在看板的“刷新计划”里修改")} /></span>
        <CronPicker value={cron} onChange={setCron} noneHint={t("只在有人点“立即刷新”时刷新。")} /></div>
    </Drawer>
  );
}

export type GeneratedDashboard = {
  id?: string | null; title?: string; card_count?: number; refresh_cron?: string | null; deleted?: boolean;
  skipped?: { dataset?: string; title?: string; reason?: string }[];
};

/** 分析页里“产出看板”的一轮的结果：看板已保存，给出入口与没能放进看板的卡片。 */
export function GeneratedDashboardResult({ result }: { result: GeneratedDashboard }) {
  const skipped = result.skipped ?? [];
  return (
    <section className="av-dash-generated" aria-label={t("生成的看板")}>
      <div className="av-dash-generated__main">
        <Tile icon="chart" tone="ask" />
        <div className="av-dash-generated__text">
          <strong>{result.title}</strong>
          <span className="av-caption">
            {t("{{count}} 张卡片", { count: result.card_count ?? 0 })}
            {" · "}{result.refresh_cron ? describeCron(result.refresh_cron) : t("手动刷新")}
          </span>
        </div>
        {result.deleted || !result.id ? <span className="av-caption">{t("这张看板已被删除")}</span>
          : <Link to={`/dashboards/${result.id}`} className="av-btn av-btn--primary av-btn--sm"><Icon name="chart" small />{t("打开看板")}</Link>}
      </div>
      {skipped.length ? <details className="av-fold">
        <summary>{t("没有放进看板的结果")} <span className="av-count">{skipped.length}</span></summary>
        <ul className="av-dash-generated__skipped">{skipped.map((s, i) => (
          <li key={i}><span className="av-tag av-mono">{s.dataset}</span>{s.title ? <span>{s.title}</span> : null}
            <span className="av-caption">{s.reason}</span></li>))}</ul>
      </details> : null}
    </section>
  );
}
