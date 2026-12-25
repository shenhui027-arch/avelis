// 开发期组件画廊：只在 dev 构建里挂路由（/dev/ui），生产构建不打包。
// 覆盖 src/ui 与 src/ui/chart 全套组件，支持实时切换浅/深主题与舒适/紧凑密度，不调用接口、不需要登录。
import { useMemo, useState } from "react";

import { Icon } from "../../components/Icon";
import { CATALOG_V2, SelectionProvider, SurfaceV2 } from "../../genui";
import type { AskResult } from "../ask/presentation";
import {
  Badge,
  Button,
  ChartFrame,
  Checkbox,
  ConfirmDialog,
  CopyButton,
  DataState,
  DateRange,
  Dialog,
  DiffCode,
  Disclosure,
  Drawer,
  DropdownMenu,
  EmptyState,
  Field,
  FilterBar,
  HoverCard,
  IconButton,
  Input,
  Kbd,
  KpiCard,
  Notice,
  PageHeader,
  Panel,
  PanelBody,
  PanelFooter,
  PanelHeader,
  Popover,
  Segmented,
  Select,
  Skeleton,
  SourceChip,
  Sparkline,
  Spinner,
  SqlBlock,
  StatusDot,
  Switch,
  Table,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  TBody,
  Td,
  Textarea,
  Th,
  THead,
  Tooltip,
  Tr,
  nextSort,
  useToast,
  type DataStateStatus,
  type DateRangeValue,
  type SortDirection,
} from "../../ui";

const SWATCHES: { name: string; cls: string; border?: boolean }[] = [
  { name: "canvas", cls: "bg-canvas", border: true },
  { name: "sidebar", cls: "bg-sidebar", border: true },
  { name: "base", cls: "bg-base", border: true },
  { name: "surface", cls: "bg-surface", border: true },
  { name: "raised", cls: "bg-raised", border: true },
  { name: "overlay", cls: "bg-overlay", border: true },
  { name: "active", cls: "bg-active", border: true },
  { name: "accent-solid", cls: "bg-accent-solid" },
  { name: "accent", cls: "bg-accent" },
  { name: "ok", cls: "bg-ok" },
  { name: "warn", cls: "bg-warn" },
  { name: "danger", cls: "bg-danger" },
];

const VIZ_CATS = ["bg-viz-1", "bg-viz-2", "bg-viz-3", "bg-viz-4", "bg-viz-5", "bg-viz-6", "bg-viz-7", "bg-viz-8"];
const VIZ_SEQ = ["bg-viz-seq-1", "bg-viz-seq-2", "bg-viz-seq-3", "bg-viz-seq-4", "bg-viz-seq-5", "bg-viz-seq-6"];

const TABLE_ROWS = [
  { id: "m1", name: "日活主体数", code: "active_entities_daily", domain: "核心域", version: "V3", queries: 1284, latencyMs: 142, status: "ok" as const },
  { id: "m2", name: "采集成功率", code: "collect_success_rate", domain: "治理域", version: "V2", queries: 640, latencyMs: 98, status: "ok" as const },
  { id: "m3", name: "字段注释覆盖率", code: "column_doc_coverage", domain: "元数据域", version: "V1", queries: 312, latencyMs: 215, status: "warn" as const },
  { id: "m4", name: "受影响口径占比", code: "affected_metric_ratio", domain: "治理域", version: "V4", queries: 89, latencyMs: 410, status: "danger" as const },
];

function isoDayOffset(days: number): string {
  const d = new Date();
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

const DEMO_RANGE = {
  from: isoDayOffset(-29),
  mid: isoDayOffset(-15),
  to: isoDayOffset(0),
};

const SAMPLE_SQL = `-- 受治理口径确定性生成（只读执行）
SELECT
  event_date,
  domain_code,
  COUNT(DISTINCT entity_id) AS active_entities
FROM analytics.summary_entity_activity
WHERE event_date BETWEEN :start_date AND :end_date
GROUP BY event_date, domain_code
ORDER BY event_date DESC;`;

const DIFF_BEFORE = `SELECT
  event_date,
  COUNT(entity_id) AS active_entities
FROM analytics.entity_events
WHERE status = 'active'
GROUP BY event_date`;

const DIFF_AFTER = `SELECT
  event_date,
  domain_code,
  COUNT(DISTINCT entity_id) AS active_entities
FROM analytics.summary_entity_activity
WHERE status = 'active' AND is_test = 0
GROUP BY event_date, domain_code`;

const TREND_UP = [42, 46, 44, 51, 55, 53, 60, 64, 62, 71, 75, 79];
const TREND_DOWN = [380, 360, 355, 320, 310, 295, 280, 265, 250, 238, 224, 210];
const TREND_WARN = [2, 1, 2, 3, 2, 4, 3, 5, 4, 6, 5, 7];

function Section({ title, desc, children }: { title: string; desc?: string; children: React.ReactNode }) {
  return (
    <section className="flex flex-col gap-3">
      <div className="flex flex-wrap items-baseline gap-2">
        <h2 className="m-0 text-heading text-fg">{title}</h2>
        {desc ? <span className="text-caption text-fg-tertiary">{desc}</span> : null}
      </div>
      {children}
    </section>
  );
}

const GENUI_DEMO_DATASETS: Record<string, AskResult> = {
  D1: {
    columns: ["segment", "metric_total", "metric_delta", "component_a", "component_b"],
    rows: [
      ["分组甲", 4200, 680, 2600, 1600],
      ["分组乙", 3150, -240, 1950, 1200],
      ["分组丙", 2480, 390, 1480, 1000],
      ["分组丁", 1820, -110, 1120, 700],
    ],
    row_count: 4,
    truncated: false,
    column_roles: {
      segment: { role: "dimension", label: "分组" },
      metric_total: { role: "measure", label: "核心指标" },
      metric_delta: { role: "change", label: "较上期变动" },
      component_a: { role: "measure", label: "构成项甲" },
      component_b: { role: "measure", label: "构成项乙" },
    },
    units: {
      metric_total: { kind: "count" },
      metric_delta: { kind: "delta" },
      component_a: { kind: "count" },
      component_b: { kind: "count" },
    },
  },
};

const GENUI_DEMO_MESSAGES = [
  {
    version: "1.0",
    createSurface: {
      surfaceId: "gallery-genui-v2",
      catalogId: CATALOG_V2,
      components: [
        { id: "root", component: "Grid", children: ["flt", "ftree", "cflow", "gdiag", "ops"] },
        {
          id: "flt",
          component: "FilterBar",
          title: "本地零往返筛选（驱动下方探索表与结构图）",
          bind_path: "/filter/segment",
          options: [
            { label: "分组甲", value: "分组甲" },
            { label: "分组乙", value: "分组乙" },
            { label: "分组丙", value: "分组丙" },
            { label: "分组丁", value: "分组丁" },
          ],
        },
        {
          id: "ftree",
          component: "FormulaTree",
          dataset: "D1",
          title: "派生指标拆解树",
          subtitle: "节点数值均源自受治理数据集 D1",
          formula_nodes: [
            { id: "root", label: "核心指标", column: "metric_total", operator: "=", tone: "accent", children: ["a", "b"] },
            { id: "a", label: "构成项甲", column: "component_a", operator: "+", tone: "ok" },
            { id: "b", label: "构成项乙", column: "component_b", operator: "+", tone: "neutral" },
          ],
        },
        {
          id: "cflow",
          component: "CausalFlow",
          dataset: "D1",
          title: "归因因果流",
          subtitle: "悬停驱动项可双向高亮下方探索表行",
          dimension: "segment",
          measure: "metric_delta",
          directives: { $filter: { column: "segment", bind_path: "/filter/segment", op: "in" } },
        },
        {
          id: "gdiag",
          component: "GovernedDiagram",
          dataset: "D1",
          title: "受治理阶段流转图",
          diagram_spec: {
            kind: "stage",
            direction: "LR",
            nodes: [
              { id: "n1", label: "分组甲", role: "阶段 1", metric_column: "metric_total", row_index: 0, tone: "accent" },
              { id: "n2", label: "分组乙", role: "阶段 2", metric_column: "metric_total", row_index: 1, tone: "warn" },
              { id: "n3", label: "分组丙", role: "阶段 3", metric_column: "metric_total", row_index: 2, tone: "ok" },
            ],
            edges: [
              { source: "n1", target: "n2", label: "流转" },
              { source: "n2", target: "n3", label: "转化" },
            ],
          },
        },
        {
          id: "ops",
          component: "OperationView",
          dataset: "D1",
          title: "响应式派生探索表",
          measure: "metric_total",
          dimension: "segment",
          operation: { sort_by: "metric_total", order: "desc", limit: 10, derived_mode: "share" },
          directives: { $filter: { column: "segment", bind_path: "/filter/segment", op: "in" } },
        },
      ],
    },
  },
  {
    version: "1.0",
    updateDataModel: {
      surfaceId: "gallery-genui-v2",
      value: {
        provenance: {
          ftree: { dataset_ref: "D1", metric_version_ids: ["mv-demo-1"], kind: "governed", truncated: false, denominator_ok: true, row_count: 4 },
          cflow: { dataset_ref: "D1", metric_version_ids: ["mv-demo-1"], kind: "governed", truncated: false, denominator_ok: true, row_count: 4 },
          gdiag: { dataset_ref: "D1", metric_version_ids: ["mv-demo-1"], kind: "governed", truncated: false, denominator_ok: true, row_count: 4 },
          ops: { dataset_ref: "D1", metric_version_ids: ["mv-demo-1"], kind: "governed", truncated: false, denominator_ok: true, row_count: 4 },
        },
      },
    },
  },
];

export function UiGallery() {
  const toast = useToast();
  const [theme, setTheme] = useState<"light" | "dark">(() => (document.documentElement.dataset.theme === "light" ? "light" : "dark"));
  const [density, setDensity] = useState<"comfortable" | "compact">(() =>
    document.documentElement.dataset.density === "compact" ? "compact" : "comfortable",
  );
  const [selectVal, setSelectVal] = useState("all");
  const [dateRange, setDateRange] = useState<DateRangeValue | null>({ from: DEMO_RANGE.from, to: DEMO_RANGE.to });
  const [checked, setChecked] = useState(true);
  const [switched, setSwitched] = useState(true);
  const [seg, setSeg] = useState<"day" | "week" | "month">("day");
  const [tab, setTab] = useState("overview");
  const [dataStatus, setDataStatus] = useState<DataStateStatus>("ready");
  const [dialogOpen, setDialogOpen] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<{ key: "queries" | "latencyMs"; dir: SortDirection } | null>({ key: "queries", dir: "desc" });
  const [chartType, setChartType] = useState("line");

  const applyTheme = (next: "light" | "dark") => {
    document.documentElement.dataset.theme = next;
    setTheme(next);
  };
  const applyDensity = (next: "comfortable" | "compact") => {
    if (next === "compact") document.documentElement.dataset.density = "compact";
    else delete document.documentElement.dataset.density;
    setDensity(next);
  };

  const rows = useMemo(() => {
    const filtered = TABLE_ROWS.filter((r) => !search || r.name.includes(search) || r.code.includes(search) || r.domain.includes(search));
    if (!sort || !sort.dir) return filtered;
    const mul = sort.dir === "asc" ? 1 : -1;
    return [...filtered].sort((a, b) => (a[sort.key] - b[sort.key]) * mul);
  }, [search, sort]);

  const onSort = (col: "queries" | "latencyMs") => {
    setSort((cur) => nextSort(cur, col));
  };

  return (
    <div className="av-root min-h-dvh bg-base text-fg">
      <div className="mx-auto flex max-w-6xl flex-col gap-8 px-6 py-6">
        <PageHeader
          crumbs={[{ label: "Avelis", href: "/" }, { label: "Dev" }, { label: "UI Gallery" }]}
          title="Avelis UI v6 · 石墨·钴靛组件画廊"
          badge={<Badge tone="accent">Graphite Cobalt</Badge>}
          description="覆盖 src/ui 与 src/ui/chart 全量商业组件，支持浅/深双主题与舒适/紧凑双密度实时目检。"
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <Segmented
                size="sm"
                value={theme}
                onValueChange={applyTheme}
                options={[
                  { value: "light", label: "浅色", icon: <Icon name="sun" small /> },
                  { value: "dark", label: "深色", icon: <Icon name="moon" small /> },
                ]}
              />
              <Segmented
                size="sm"
                value={density}
                onValueChange={applyDensity}
                options={[
                  { value: "comfortable", label: "舒适" },
                  { value: "compact", label: "紧凑" },
                ]}
              />
            </div>
          }
        />

        {/* 1. 配色与排版 */}
        <Section title="1. 色彩令牌与图表色阶" desc="所有颜色来自 design/tokens.json → tw-theme.css">
          <Panel>
            <PanelBody className="flex flex-col gap-4">
              <div className="grid grid-cols-3 gap-2 tablet:grid-cols-6">
                {SWATCHES.map((s) => (
                  <div key={s.name} className="flex flex-col gap-1">
                    <div className={`h-10 rounded-md ${s.cls} ${s.border ? "border border-line" : ""}`} />
                    <span className="font-code text-mono-micro text-fg-secondary">{s.name}</span>
                  </div>
                ))}
              </div>
              <div className="flex flex-col gap-2">
                <div className="text-caption-strong text-fg-secondary">分类色（8 色色盲友好顺序）与 6 档顺序色阶</div>
                <div className="grid grid-cols-8 gap-1.5">
                  {VIZ_CATS.map((cls, i) => (
                    <div key={cls} className={`flex h-7 items-center justify-center rounded-xs ${cls} font-code text-mono-micro text-on-accent`}>
                      {i + 1}
                    </div>
                  ))}
                </div>
                <div className="grid grid-cols-6 gap-1.5">
                  {VIZ_SEQ.map((cls, i) => (
                    <div key={cls} className={`h-6 rounded-xs border border-line-subtle ${cls}`} title={`viz-seq-${i + 1}`} />
                  ))}
                </div>
              </div>
            </PanelBody>
          </Panel>
        </Section>

        {/* 2. 按钮、徽标与状态 */}
        <Section title="2. 按钮、图标按钮、徽标与溯源角标" desc="矩形小圆角按钮（rounded-sm），胶囊仅用于状态徽标与溯源角标">
          <Panel>
            <PanelBody className="flex flex-col gap-4">
              <div className="flex flex-wrap items-center gap-2">
                <Button variant="primary" iconStart={<Icon name="plus" small />}>主操作</Button>
                <Button variant="secondary" iconStart={<Icon name="refresh" small />}>次要操作</Button>
                <Button variant="subtle">柔和底</Button>
                <Button variant="ghost">幽灵按钮</Button>
                <Button variant="danger" iconStart={<Icon name="trash" small />}>危险操作</Button>
                <Button variant="link">文字链接</Button>
                <Button variant="primary" loading>处理中</Button>
                <Button variant="secondary" disabled>已禁用</Button>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Button size="xs">XS</Button>
                <Button size="sm">SM</Button>
                <Button size="md">MD</Button>
                <Button size="lg">LG</Button>
                <IconButton label="刷新" icon={<Icon name="refresh" small />} />
                <IconButton label="筛选" variant="secondary" icon={<Icon name="filter" small />} />
                <IconButton label="删除" variant="danger" icon={<Icon name="trash" small />} />
                <Kbd keys={["⌘", "K"]} />
                <Kbd keys={["Ctrl", "I"]} />
                <Spinner size="sm" />
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone="neutral">中性</Badge>
                <Badge tone="accent" dot>进行中</Badge>
                <Badge tone="ok" dot>已发布</Badge>
                <Badge tone="warn" dot>受影响</Badge>
                <Badge tone="danger" dot>已拦截</Badge>
                <Badge tone="accent" variant="solid">SOLID</Badge>
                <Badge tone="ok" variant="outline">OUTLINE</Badge>
                <StatusDot tone="ok" label="在线" />
                <StatusDot tone="accent" pulse label="采集中" />
                <SourceChip
                  index={1}
                  label="活跃指标"
                  dataset="analytics.summary_entity_activity"
                  definition="COUNT(DISTINCT entity_id) · V3"
                  timeRange={`${DEMO_RANGE.from} ~ ${DEMO_RANGE.to}`}
                />
                <SourceChip
                  index={2}
                  active
                  label="治理校验"
                  dataset="gov.metric_publish_checks"
                  definition="受治理口径只读执行"
                />
              </div>
            </PanelBody>
          </Panel>
        </Section>

        {/* 3. 表单控件 */}
        <Section title="3. 表单控件、日期区间与标签页" desc="全部为 Radix / 自绘浮层，零原生弹出控件">
          <Panel>
            <PanelBody className="grid grid-cols-1 gap-4 desktop:grid-cols-2">
              <Field label="指标名称" hint="业务可见名称，支持三语检索" required>
                <Input placeholder="输入指标名称…" prefix={<Icon name="metric" small />} />
              </Field>
              <Field label="编码校验失败示例" error="编码只能包含小写字母、数字和下划线">
                <Input invalid defaultValue="Bad Code!" />
              </Field>
              <Field label="业务域筛选（Radix Select）">
                <Select
                  value={selectVal}
                  onValueChange={setSelectVal}
                  options={[
                    { value: "all", label: "全部业务域" },
                    { value: "core", label: "核心域", description: "基础实体与日活口径" },
                    { value: "gov", label: "治理域", description: "采集、血缘与变更指标" },
                  ]}
                />
              </Field>
              <Field label="日期区间（内置近 7 天 / 近 30 天 / 本月 / 上个月）">
                <DateRange value={dateRange} onChange={setDateRange} />
              </Field>
              <Field label="口径说明">
                <Textarea rows={2} placeholder="描述计算边界与排除条件…" />
              </Field>
              <div className="flex flex-col justify-center gap-3">
                <Checkbox checked={checked} onCheckedChange={(v) => setChecked(v === true)} label="发布前强制执行粒度唯一性校验" description="开启后校验不通过将阻止发布" />
                <Switch checked={switched} onCheckedChange={setSwitched} label="上游结构变更时自动拦截受影响口径" />
                <Segmented
                  value={seg}
                  onValueChange={setSeg}
                  options={[
                    { value: "day", label: "按日" },
                    { value: "week", label: "按周" },
                    { value: "month", label: "按月" },
                  ]}
                />
              </div>
            </PanelBody>
            <PanelFooter className="justify-between">
              <Tabs value={tab} onValueChange={setTab} variant="line">
                <TabsList>
                  <TabsTrigger value="overview" icon={<Icon name="view" small />}>概览</TabsTrigger>
                  <TabsTrigger value="lineage" icon={<Icon name="lineage" small />} count={12}>血缘</TabsTrigger>
                  <TabsTrigger value="history" icon={<Icon name="history" small />} count={4}>版本</TabsTrigger>
                </TabsList>
                <TabsContent value="overview" className="pt-2 text-caption text-fg-secondary">概览页签内容：已发布版本 V3，全部检查通过。</TabsContent>
                <TabsContent value="lineage" className="pt-2 text-caption text-fg-secondary">血缘页签内容：关联 12 条上游列级血缘边。</TabsContent>
                <TabsContent value="history" className="pt-2 text-caption text-fg-secondary">版本页签内容：共 4 个历史版本，支持结构化 Diff。</TabsContent>
              </Tabs>
            </PanelFooter>
          </Panel>
        </Section>

        {/* 4. 商业图表与 KPI 卡片 */}
        <Section title="4. 商业图表基础件（src/ui/chart）" desc="KpiCard（含同比/环比 Δ + 极性着色 + Sparkline）与 ChartFrame">
          <div className="grid grid-cols-1 gap-3 tablet:grid-cols-3">
            <KpiCard
              title="日活主体数"
              value="48,920"
              unit="人"
              polarity="up-good"
              delta={[{ value: 12.4, text: "+12.4%", label: "环比" }, { value: 28.1, text: "+28.1%", label: "同比" }]}
              trend={TREND_UP}
              target={{ value: 70, label: "目标 45,000" }}
              source={<SourceChip index={1} size="sm" noCard />}
            />
            <KpiCard
              title="平均查询耗时"
              value="210"
              unit="ms"
              polarity="down-good"
              delta={{ value: -18.5, text: "-18.5%", label: "环比" }}
              trend={TREND_DOWN}
              trendTone="ok"
              source={<SourceChip index={2} size="sm" noCard />}
            />
            <KpiCard
              title="待复核变更"
              value="7"
              unit="项"
              polarity="down-good"
              delta={{ value: 40, text: "+2", label: "较昨日" }}
              trend={TREND_WARN}
              trendTone="warn"
              footer="涉及 2 个已发布口径"
            />
          </div>
          <ChartFrame
            title="指标趋势容器（ChartFrame）"
            meta={`${DEMO_RANGE.from} ~ ${DEMO_RANGE.to} · 按日粒度`}
            types={[
              { value: "line", label: "折线" },
              { value: "area", label: "面积" },
              { value: "bar", label: "柱状" },
            ]}
            type={chartType}
            onTypeChange={setChartType}
            onDownload={() => toast.info("已触发图表导出示例")}
            fullscreen
            footer={<span>图种：{chartType} · 支持原生全屏、下载与自定义操作槽</span>}
          >
            <div className="flex flex-col gap-3 py-2">
              <Sparkline values={TREND_UP} area={chartType === "area"} height={64} target={68} tone="accent" label="示例趋势线" />
              <div className="flex items-center justify-between text-caption text-fg-tertiary">
                <span>{DEMO_RANGE.from}</span>
                <span>{DEMO_RANGE.mid}</span>
                <span>{DEMO_RANGE.to}</span>
              </div>
            </div>
          </ChartFrame>
        </Section>

        {/* 5. 反馈、浮层与四态 */}
        <Section title="5. 提示、Toast、浮层与 DataState 四态" desc="全部浮层已桥接旧 Esc 栈">
          <div className="grid grid-cols-1 gap-3 desktop:grid-cols-2">
            <Panel>
              <PanelHeader title="页内提示与 Toast" />
              <PanelBody className="flex flex-col gap-2.5">
                <Notice tone="info" title="受治理口径提示">查询已按当前用户所属业务域自动注入行级权限条件。</Notice>
                <Notice tone="ok">全部 39 个已发布口径校验通过。</Notice>
                <Notice tone="warn">检测到 2 个上游列注释缺失，建议补充后再发布。</Notice>
                <Notice tone="danger">上游表字段被删除，受影响口径已自动拦截。</Notice>
                <div className="flex flex-wrap gap-2 pt-1">
                  <Button size="sm" onClick={() => toast.success("操作已保存", { description: "口径版本 V4 已提交复核" })}>成功 Toast</Button>
                  <Button size="sm" onClick={() => toast.warn("检测到变更影响", { description: "有 1 个口径等待复核" })}>警告 Toast</Button>
                  <Button size="sm" onClick={() => toast.error("执行失败", { description: "连接超时，请稍后重试" })}>错误 Toast</Button>
                </div>
              </PanelBody>
            </Panel>

            <Panel>
              <PanelHeader title="浮层组件" />
              <PanelBody className="flex flex-wrap items-center gap-2">
                <Button onClick={() => setDialogOpen(true)}>打开 Dialog</Button>
                <Button variant="danger" onClick={() => setConfirmOpen(true)}>打开 ConfirmDialog</Button>
                <Button variant="secondary" onClick={() => setDrawerOpen(true)}>打开 Drawer</Button>
                <Popover trigger={<Button variant="secondary">Popover</Button>}>
                  <div className="w-56 text-body-compact text-fg-secondary">支持定位防溢出与旧浮层栈协同。</div>
                </Popover>
                <HoverCard trigger={<Button variant="ghost">悬停 HoverCard</Button>}>
                  <div className="w-60 text-body-compact text-fg-secondary">适合展示溯源预览、字段血缘摘要。</div>
                </HoverCard>
                <DropdownMenu
                  trigger={<Button variant="secondary" iconEnd={<Icon name="chevron" small />}>操作菜单</Button>}
                  items={[
                    { key: "edit", label: "编辑口径", icon: <Icon name="edit" small />, onSelect: () => toast.info("点击了编辑") },
                    { key: "copy", label: "复制编码", icon: <Icon name="copy" small />, shortcut: "⌘C", onSelect: () => toast.info("已复制") },
                    "separator",
                    { key: "archive", label: "归档版本", icon: <Icon name="archive" small />, tone: "danger", onSelect: () => setConfirmOpen(true) },
                  ]}
                />
                <Tooltip content="带延迟防抖的无障碍提示">
                  <Button variant="ghost">悬停 Tooltip</Button>
                </Tooltip>
              </PanelBody>
            </Panel>
          </div>

          <Panel>
            <PanelHeader
              title="DataState 四态与 EmptyState / Skeleton"
              actions={
                <Segmented
                  size="sm"
                  value={dataStatus}
                  onValueChange={setDataStatus}
                  options={[
                    { value: "ready", label: "Ready" },
                    { value: "loading", label: "Loading" },
                    { value: "empty", label: "Empty" },
                    { value: "error", label: "Error" },
                    { value: "forbidden", label: "Forbidden" },
                  ]}
                />
              }
            />
            <PanelBody>
              <DataState
                status={dataStatus}
                skeleton
                error="上游数据源连接超时（504）"
                onRetry={() => toast.info("已触发重试")}
              >
                <div className="grid grid-cols-1 gap-4 tablet:grid-cols-2">
                  <EmptyState size="sm" bordered title="自定义空态卡片" description="说明为什么为空以及下一步可以做什么。" actions={<Button size="sm" variant="primary">新建记录</Button>} />
                  <div className="flex flex-col gap-2 rounded-lg border border-line-subtle p-4">
                    <span className="text-caption-strong text-fg-secondary">Skeleton 占位</span>
                    <Skeleton lines={3} />
                  </div>
                </div>
              </DataState>
            </PanelBody>
          </Panel>
        </Section>

        {/* 6. 表格、筛选栏、SQL 与 Diff */}
        <Section title="6. 数据表格、筛选条、折叠面板与代码对比" desc="支持密度联动、排序表头、等宽数字对齐、LCS 行级 Diff">
          <FilterBar
            search={{ value: search, onChange: setSearch, placeholder: "搜索名称、编码或业务域…" }}
            activeCount={search ? 1 : 0}
            onReset={() => setSearch("")}
            actions={<CopyButton text="active_entities_daily" label="复制示例编码" />}
          />
          <Table density={density} stickyHeader maxHeight={260}>
            <THead>
              <Tr>
                <Th>指标名称</Th>
                <Th>编码</Th>
                <Th>业务域</Th>
                <Th>版本</Th>
                <Th numeric sortable sort={sort?.key === "queries" ? sort.dir : null} onSort={() => onSort("queries")}>近 7 天查询</Th>
                <Th numeric sortable sort={sort?.key === "latencyMs" ? sort.dir : null} onSort={() => onSort("latencyMs")}>平均耗时 (ms)</Th>
                <Th>状态</Th>
              </Tr>
            </THead>
            <TBody>
              {rows.map((r) => (
                <Tr key={r.id} interactive>
                  <Td className="font-medium text-fg">{r.name}</Td>
                  <Td mono muted>{r.code}</Td>
                  <Td>{r.domain}</Td>
                  <Td><Badge size="sm">{r.version}</Badge></Td>
                  <Td numeric>{r.queries.toLocaleString()}</Td>
                  <Td numeric>{r.latencyMs}</Td>
                  <Td>
                    <Badge tone={r.status} dot>
                      {r.status === "ok" ? "正常" : r.status === "warn" ? "待关注" : "已拦截"}
                    </Badge>
                  </Td>
                </Tr>
              ))}
            </TBody>
          </Table>

          <Disclosure variant="card" title="展开查看受治理 SQL 与版本 Diff 示例" summary="SqlBlock + DiffCode" defaultOpen>
            <div className="flex flex-col gap-3">
              <SqlBlock title="生成 SQL（只读）" sql={SAMPLE_SQL} lineNumbers />
              <DiffCode title="口径版本对比（V2 → V3）" before={DIFF_BEFORE} after={DIFF_AFTER} language="sql" />
            </div>
          </Disclosure>
        </Section>

        {/* 9. GenUI v2（26 组件画布、响应式指令、结构图与 DevTools） */}
        <Section
          title="9. GenUI v2 响应式画布与运行时 DevTools"
          desc="支持 FilterBar 零后端往返本地筛选（$filter）、FormulaTree / CausalFlow / GovernedDiagram 结构图与实时状态/SpecStream 检视器"
        >
          <SelectionProvider>
            <SurfaceV2
              messages={GENUI_DEMO_MESSAGES}
              datasets={GENUI_DEMO_DATASETS}
              surfaceId="gallery-genui-v2"
              showDevtools
            />
          </SelectionProvider>
        </Section>
      </div>

      <Dialog
        open={dialogOpen}
        onOpenChange={setDialogOpen}
        title="对话框示例"
        description="使用 Radix Dialog + shadow-modal + rounded-xl，并接入旧 Esc 栈。"
        footer={
          <>
            <Button variant="ghost" onClick={() => setDialogOpen(false)}>取消</Button>
            <Button variant="primary" onClick={() => setDialogOpen(false)}>保存</Button>
          </>
        }
      >
        <Field label="备注说明">
          <Input placeholder="填写变更原因…" />
        </Field>
      </Dialog>

      <ConfirmDialog
        open={confirmOpen}
        onOpenChange={setConfirmOpen}
        tone="danger"
        title="确认归档该版本？"
        description="归档后历史引用仍可追溯，但不再参与新查询路由。"
        confirmLabel="确认归档"
        onConfirm={() => {
          toast.success("已归档示例版本");
        }}
      />

      <Drawer
        open={drawerOpen}
        onOpenChange={setDrawerOpen}
        title="抽屉示例（480px）"
        description="从右侧滑入，适用于详情检查与编辑表单。"
        footer={<Button variant="primary" onClick={() => setDrawerOpen(false)}>完成</Button>}
      >
        <div className="flex flex-col gap-3 text-body-compact text-fg-secondary">
          <p className="m-0">抽屉默认支持 480px（md）与 640px（lg）两档宽度，读取 `--size-drawer-*` 令牌。</p>
          <Notice tone="info">按 Esc 或点击遮罩可安全关闭。</Notice>
        </div>
      </Drawer>
    </div>
  );
}
