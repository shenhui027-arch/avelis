// 开发期图表画廊：只在 dev 构建里挂路由（/dev/charts），生产构建不打包。用 chartFixtures 的示例规格逐一渲染，
// 每份规格并排画“宽”与“窄卡片”两种尺寸，用来目检紧凑档、明暗主题与切换形变。不调用接口，也不需要登录。
import { useState } from "react";

import { ChartPanel } from "../../components/charts/ChartPanel";
import { CHART_FIXTURES } from "../../components/charts/chartFixtures";
import type { AskResult } from "../ask/presentation";
import { ResultTable } from "../ask/AskPage";
import "./gallery.css";

// 结果表格示例：量列画单元格内条形，变化列带方向箭头，可加列给合计行
const TABLE_DEMO = {
  columns: ["member", "m1", "m2", "m1·变化", "m1·变化率"],
  rows: [["成员 A", 3840, 0.406, 160, 0.0435], ["成员 B", 2470, 0.261, 106, 0.0448], ["成员 C", 1560, 0.165, -64, -0.0394],
    ["成员 D", 960, 0.101, 29, 0.0311], ["成员 E", 420, 0.044, -23, -0.0519], ["成员 F", 210, 0.022, 0, 0]],
  row_count: 6, truncated: false,
  column_roles: { member: { role: "dimension", label: "成员" }, m1: { role: "measure" }, m2: { role: "measure" },
    "m1·变化": { role: "change" }, "m1·变化率": { role: "rate" } },
  units: { m1: { kind: "count", additive: true }, m2: { kind: "share", additive: false },
    "m1·变化": { kind: "delta", additive: true }, "m1·变化率": { kind: "rate_change" } },
  polarity: { "m1·变化": "up_good", "m1·变化率": "up_good" },
} as unknown as AskResult;

export function ChartGallery() {
  const [dark, setDark] = useState(() => document.documentElement.dataset.theme !== "light");
  const [filter, setFilter] = useState("");
  const toggle = () => {
    const next = !dark;
    document.documentElement.dataset.theme = next ? "dark" : "light";
    setDark(next);
  };
  const shown = CHART_FIXTURES.filter((f) => !filter || f.name.includes(filter) || f.spec.kind.includes(filter));
  // 切换演示：同一面板里放多份候选（各取每个图种的第一份示例），检查“更多图表”下拉、指标卡与仪表盘/雷达之间的切换
  const firstOf = (kinds: string[]) => kinds.map((k) => CHART_FIXTURES.find((f) => f.spec.kind === k)?.spec).filter((s) => s != null);
  const switching = [
    { name: "时间序列候选", charts: firstOf(["line", "area", "stacked_area", "percent_stacked_bar", "stacked_bar", "heatmap"]) },
    { name: "单行结果候选", charts: firstOf(["kpi", "gauge", "radar"]) },
  ];
  return (
    <main className="av-gallery">
      <header className="av-gallery__hd">
        <h1>图表画廊 <span className="av-caption">{shown.length} / {CHART_FIXTURES.length} 份示例</span></h1>
        <input className="av-input" placeholder="按名称或图种筛选" value={filter} onChange={(e) => setFilter(e.target.value)} />
        <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={toggle}>{dark ? "切到浅色" : "切到深色"}</button>
      </header>
      <div className="av-gallery__grid">
        <section className="av-gallery__item">
          <h2>结果表格 <code>ResultTable</code></h2>
          <ResultTable result={TABLE_DEMO} dimensions={["member"]} />
        </section>
        {switching.map((s) => (
          <section key={s.name} className="av-gallery__item">
            <h2>{s.name} <code>{s.charts.map((c) => c.kind).join(" / ")}</code></h2>
            <div className="av-gallery__sizes">
              <div className="av-gallery__wide"><ChartPanel charts={s.charts} title={s.name} /></div>
              <div className="av-gallery__card"><ChartPanel charts={s.charts} title={s.name} /></div>
            </div>
          </section>
        ))}
        {shown.map((f, i) => (
          <section key={`${f.spec.kind}-${i}`} className="av-gallery__item">
            <h2>{f.name} <code>{f.spec.kind}</code></h2>
            <div className="av-gallery__sizes">
              <div className="av-gallery__wide"><ChartPanel charts={[f.spec]} title={f.name} /></div>
              <div className="av-gallery__card"><ChartPanel charts={[f.spec]} title={f.name} /></div>
            </div>
          </section>
        ))}
      </div>
    </main>
  );
}
