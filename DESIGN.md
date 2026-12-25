---
name: Avelis
description: 有出处的商业数据治理与问数工作台（v6 石墨·钴靛 Graphite Cobalt）：受治理的问数、血缘与口径治理界面，每个数都能追到来源
colors:
  cobalt-solid: "#3a4fd0"
  cobalt-solid-hover: "#2f41b0"
  cobalt-dark-solid: "#4558d8"
  cobalt-dark-solid-hover: "#4c5fe0"
  cobalt-dark-text: "#93a4ff"
  cobalt-subtle-light: "rgba(58,79,208,0.09)"
  cobalt-subtle-dark: "rgba(124,141,255,0.14)"
  focus-ring-light: "#3a4fd0"
  focus-ring-dark: "#93a4ff"
  status-ok-light: "#1a7650"
  status-ok-dark: "#4cc38a"
  status-warn-light: "#8a5800"
  status-warn-dark: "#efb357"
  status-danger-light: "#c0283f"
  status-danger-dark: "#ff8088"
  danger-solid: "#c0283f"
  danger-solid-hover: "#a3223a"
  canvas-light: "#f5f5f5"
  sidebar-light: "#fafafa"
  base-light: "#ffffff"
  surface-light: "#ffffff"
  raised-light: "#f4f4f5"
  active-light: "#eaedfb"
  field-light: "#ffffff"
  line-subtle-light: "#e8eaee"
  line-default-light: "#dcdfe5"
  line-strong-light: "#c5c9d1"
  line-input-light: "#8a909b"
  ink-primary-light: "#15171c"
  ink-secondary-light: "#4b5160"
  ink-tertiary-light: "#5b6270"
  ink-disabled-light: "#a0a6b0"
  on-primary: "#ffffff"
  night-canvas: "#0a0b0d"
  night-sidebar: "#0e0f12"
  night-base: "#0e0f12"
  night-surface: "#15171b"
  night-raised: "#1c1f24"
  night-overlay: "#202329"
  night-active: "#1e2340"
  night-field: "#111316"
  night-ink-primary: "#eceef2"
  night-ink-secondary: "#b4bac5"
  night-ink-tertiary: "#9ea6b3"
typography:
  display:
    fontFamily: "Inter Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "32px"
    fontWeight: 600
    lineHeight: "40px"
  figure:
    fontFamily: "Inter Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "28px"
    fontWeight: 600
    lineHeight: "36px"
  title-lg:
    fontFamily: "Inter Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "22px"
    fontWeight: 600
    lineHeight: "30px"
  title-md:
    fontFamily: "Inter Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "18px"
    fontWeight: 600
    lineHeight: "26px"
  heading:
    fontFamily: "Inter Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "15px"
    fontWeight: 600
    lineHeight: "22px"
  title:
    fontFamily: "Inter Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "14px"
    fontWeight: 600
    lineHeight: "20px"
  reading:
    fontFamily: "Inter Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: "26px"
  body:
    fontFamily: "Inter Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: "22px"
  body-strong:
    fontFamily: "Inter Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "14px"
    fontWeight: 500
    lineHeight: "22px"
  body-compact:
    fontFamily: "Inter Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: "20px"
  body-compact-strong:
    fontFamily: "Inter Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "13px"
    fontWeight: 500
    lineHeight: "20px"
  caption:
    fontFamily: "Inter Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: "18px"
  caption-strong:
    fontFamily: "Inter Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "12px"
    fontWeight: 500
    lineHeight: "18px"
  micro:
    fontFamily: "Inter Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "11px"
    fontWeight: 500
    lineHeight: "14px"
  num:
    fontFamily: "Inter Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "13px"
    fontWeight: 500
    lineHeight: "20px"
    fontFeature: "tnum"
  mono:
    fontFamily: "JetBrains Mono Variable, ui-monospace, Menlo, Consolas, monospace"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: "18px"
  mono-strong:
    fontFamily: "JetBrains Mono Variable, ui-monospace, Menlo, Consolas, monospace"
    fontSize: "13px"
    fontWeight: 500
    lineHeight: "18px"
  mono-micro:
    fontFamily: "JetBrains Mono Variable, ui-monospace, Menlo, Consolas, monospace"
    fontSize: "11px"
    fontWeight: 500
    lineHeight: "16px"
rounded:
  xs: "4px"
  sm: "6px"
  md: "8px"
  lg: "8px"
  xl: "12px"
  full: "999px"
spacing:
  "1": "4px"
  "2": "8px"
  "3": "12px"
  "4": "16px"
  "5": "20px"
  "6": "24px"
  "8": "32px"
components:
  button-primary:
    backgroundColor: "{colors.cobalt-solid}"
    textColor: "{colors.on-primary}"
    typography: "{typography.body-compact-strong}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "32px"
  button-secondary:
    backgroundColor: "{colors.surface-light}"
    textColor: "{colors.ink-primary-light}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "32px"
  button-ghost:
    backgroundColor: "transparent"
    textColor: "{colors.ink-secondary-light}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "32px"
  button-danger:
    backgroundColor: "{colors.danger-solid}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "32px"
  input:
    backgroundColor: "{colors.field-light}"
    textColor: "{colors.ink-primary-light}"
    typography: "{typography.body-compact}"
    rounded: "{rounded.sm}"
    padding: "0 10px"
    height: "32px"
  panel:
    backgroundColor: "{colors.surface-light}"
    rounded: "{rounded.lg}"
  badge:
    backgroundColor: "{colors.raised-light}"
    textColor: "{colors.ink-secondary-light}"
    typography: "{typography.caption-strong}"
    rounded: "{rounded.full}"
    padding: "0 8px"
    height: "20px"
  source-chip:
    backgroundColor: "{colors.raised-light}"
    textColor: "{colors.cobalt-solid}"
    typography: "{typography.caption}"
    rounded: "{rounded.full}"
    height: "20px"
  nav-item:
    backgroundColor: "transparent"
    textColor: "{colors.ink-secondary-light}"
    typography: "{typography.body}"
    rounded: "{rounded.sm}"
    padding: "0 10px"
    height: "34px"
  nav-item-active:
    backgroundColor: "{colors.active-light}"
    textColor: "{colors.cobalt-solid}"
---

# Design System: Avelis (v6 · Graphite Cobalt)

## Overview

**Creative North Star: "有出处的商业级数据工作台"（The Cited Commercial Data Workbench）**

Avelis v6 从 v5 的“Twitter 蓝 + 彩虹模块条 + 胶囊按钮”全面升级为面向企业级数据治理与商业智能问数的 **石墨·钴靛（Graphite Cobalt）** 设计系统：

- **色彩克制、语义唯一**：石墨中性灰阶搭建结构骨架，**钴靛蓝（Cobalt）** 是唯一交互与品牌强调色；状态色（绿/琥珀/红）只表达健康与风险；多色只出现在数据图表与血缘节点语义中，**彻底退出导航框架与卡片装饰**（不再使用彩虹 `.av-modbar` 底边、目录 `nth-child` 彩色图标或饱和蓝渐变 Hero 卡）。
- **表面层级清晰**：浅色主题采用纯白工作区与无投影平铺语言——“画布 `#f5f5f5` / 浮起 `#f4f4f5` → 侧栏 `#fafafa` → 纯白主工作区与卡面 `#ffffff`”，统一通过 1px 细线描边（`#e8eaee` / `#dcdfe5`）建立轻盈边界（仅输入框聚焦光晕、合成器与菜单/对话框/抽屉保留层级阴影）；深色主题禁用纯黑 `#000`，采用“画布 `#0a0b0d` → 工作区/侧栏 `#0e0f12` → 卡面 `#15171b` → 浮起 `#1c1f24` → 浮层 `#202329`”五档石墨灰阶，并拆出深色实底主按钮 `#4558d8` 配纯白字。
- **精准克制的商业形态**：圆角收敛为 `4 / 6 / 8 / 12px`；所有带文字的按钮一律矩形小圆角（`6px`），全圆胶囊仅保留给状态 `Badge`、溯源角标 `SourceChip`、头像与开关。
- **双主题与三语同等**：所有 90 个颜色令牌在浅色与深色主题下均通过 `frontend/src/styles/contrast.test.mjs` 的 WCAG 2.2 AA 全矩阵与红绿色弱（CVD）校验；简体中文、繁体中文（自托管 `Noto Sans TC` 字形）、英文同等排版；支持舒适/紧凑两档界面密度（`<html data-density="compact">`）。

## Architecture & Tech Stack

前端采用 **演进式 Tailwind CSS v4 + Radix UI + Lucide Icons** 架构，全部样式经由 `frontend/src/styles/index.css` 按显式 `@layer` 组织（**不启用 Tailwind Preflight**，避免破坏存量布局）：

```css
@layer theme, tokens, vendor, legacy, components, utilities;
```

- **单一令牌源**：`frontend/design/tokens.json`（v6）→ 运行 `pnpm gen:tokens` 同步生成：
  1. `frontend/src/styles/tokens.css`（全量 CSS 变量 + `:lang(zh-TW)` 繁体字体栈 + `[data-density="compact"]` 密度覆写）
  2. `frontend/src/styles/tw-theme.css`（Tailwind v4 `@theme inline`，显式清空默认色板 `--color-*: initial` 与默认字号 `--text-*: initial`，只暴露 Avelis 语义令牌）
- **组件库入口**：`frontend/src/ui/index.ts`（商业原语与布局/治理组件）与 `frontend/src/ui/chart/index.ts`（轻量商业图表基础件）；旧 `frontend/src/components/ui.tsx` 与 `frontend/src/components/controls.tsx` 作为向后兼容适配层；`frontend/src/ui/overlayBridge.tsx` 将 Radix 浮层接入旧 `overlayStack` 实现新旧浮层共存下 Esc 只关顶层。
- **自动化门禁**：
  - `pnpm check:ui`：拦截原生 `<select>` / `datalist` / 原生日期输入 / `confirm|alert|prompt`、Tailwind 默认色板类名（`bg-blue-500` 等）、任意值颜色与任意值字号（`text-[13px]`）、源码裸写 hex/rgb、页面直引 `@radix-ui/*` 或 `lucide-react`、未分层 CSS。
  - `pnpm test`（含 `frontend/src/styles/contrast.test.mjs`）：纯 `frontend/design/tokens.json` 驱动校验，覆盖全部表面×文字（≥4.5:1）、非文字 UI 与 `line-input`（≥3:1）、淡底叠色、实底白字、三级墨色阶差、表面 L* 级差、8 色图表分类相邻 OKLab ΔE 及红绿色弱模拟（Machado 2009）、6 档顺序色阶单调性。

## Colors (Graphite Cobalt)

| 语义角色 | 浅色 (`light`) | 深色 (`dark`) | 用途 |
|---|---|---|---|
| `bg-canvas` / `bg-base` | `#f5f5f5` / `#ffffff` | `#0a0b0d` / `#0e0f12` | 代码块与画布衬底 / 纯白主工作区底（深色严禁纯黑） |
| `bg-sidebar` / `bg-surface` | `#fafafa` / `#ffffff` | `#0e0f12` / `#15171b` | 左侧导航栏 / 卡片与面板（浅色靠 1px 细线描边界定，去冗余投影） |
| `bg-raised` / `bg-overlay` | `#f4f4f5` / `#ffffff` | `#1c1f24` / `#202329` | 表头、悬停、轨道 / 菜单、弹层、对话框 |
| `bg-field` / `bg-active` | `#ffffff` / `#eaedfb` | `#111316` / `#1e2340` | 输入框底 / 选中行与当前导航项 |
| `line-subtle` / `line-default` / `line-strong` | `#e8eaee` / `#dcdfe5` / `#c5c9d1` | `#1f2227` / `#2a2e35` / `#3b4049` | 分隔线与卡片描边 / 控件描边 / 悬停强调 |
| `line-input` | `#8a909b` | `#636a76` | 输入框与选择框轮廓（对比度 ≥3:1，WCAG 1.4.11） |
| `text-primary` / `secondary` / `tertiary` | `#15171c` / `#4b5160` / `#5b6270` | `#eceef2` / `#b4bac5` / `#9ea6b3` | 三级墨色明确拉开（≥12 / ≥6 / 4.5–7.5） |
| `accent` / `accent-text` / `focus-ring` | `#3a4fd0` | `#93a4ff` | 链接、选中项文字、图标、焦点环 |
| `accent-solid` / `hover` + `text-on-primary` | `#3a4fd0` / `#2f41b0` + `#ffffff` | `#4558d8` / `#4c5fe0` + `#ffffff` | 主按钮、开关开启态、选中日期（深浅均配白字 ≥4.5:1） |
| `ok` / `warn` / `danger` | `#1a7650` / `#8a5800` / `#c0283f` | `#4cc38a` / `#efb357` / `#ff8088` | 状态点、提示条、合规/风险语义 |
| 图表分类色 `--viz-1..8` | `#3a4fd0` `#b26b00` `#0f8282` `#c2512b` `#a1457f` `#5f7f1f` `#6f55c8` `#6b7280` | `#93a4ff` `#f0b45a` `#4fcfc7` `#ff9a6b` `#e596cc` `#a9c96a` `#b4a6ff` `#8b93a1` | 按蓝/黄交替排列，相邻两色色弱友好 |
| 顺序色阶 `--viz-seq-1..6` | `#eef1fd` → `#26338f` | `#1a2040` → `#d4dbff` | 矩形树图、热力图、日历热力 |
| 发散色阶 `--viz-div-*` | `#c2512b` ↔ `#e5e7eb` ↔ `#3a4fd0` | `#ff9a6b` ↔ `#2a2e35` ↔ `#93a4ff` | 正负对比与瀑布图（朱↔钴蓝，避免红绿冲突） |

## Typography & Icons

- **正文与数字**：`Inter Variable`（西文与等宽数字 `tabular-nums`）+ `Noto Sans SC Variable`（简体）；`:lang(zh-TW)` 与 `:lang(zh-Hant)` 自动切至 `Noto Sans TC Variable` 确保繁体字形规范。全部自托管，内网离线可用。
- **字重三档**：`400`（正文）、`500`（强正文/标签/控件）、`600`（页面标题 `title-lg 22px`、KPI 读数 `figure 28px` / `display 32px`、卡片标题 `title 14px`、当前导航项）。
- **等宽字约束**：`JetBrains Mono Variable`（关闭编程连字）**仅用于 SQL、代码块、表名与字段编码**；表格数值列、计数徽标、时间与图表标签一律使用无衬线 `Inter` + `tabular-nums`。
- **图标系统**：`frontend/src/components/Icon.tsx` 通过显式命名导入封装 `lucide-react`（16px 默认 / 14px 小号，`strokeWidth=2`），业务页面一律使用 `<Icon name="..." />`（DEV 模式对未登记名显式报错，不再静默回退）。

## Layout, Density & Navigation

- **三栏桌面壳层（`frontend/src/layout/Shell.tsx`）**：左侧导航栏（`240px`，可收起为 `72px` 图标栏）｜中间主工作区｜右侧可停靠全局 AI 助手抽屉 `AskDrawer`（`Ctrl/⌘+I`，`>=1280px` 挤占第 3 列，`<1280px` 浮层覆盖，经 `frontend/src/layout/askDock.ts` 总线常驻挂载不断流）。
- **侧栏分组**：顶部品牌、主数据源状态、新建提问、快速跳转（`⌘K`/`Ctrl+K`）与「问 Avelis（`⌘I`/`Ctrl+I`）」；导航清晰分为 **工作区（工作台、问数与分析、看板、技能市场）｜治理（血缘图、目录、变更集）｜我的（经验库、定时任务）** 三组 + 最近对话 + 底部设置/用户菜单/通知。全部图标单色，当前项用 `bg-active` + `text-accent-text` + `600`。
- **双档密度**：用户菜单支持「舒适 / 紧凑」实时切换并持久化至 `localStorage("avelis.density")`；紧凑档控件高度由 `28/32/40px` 收紧至 `24/28/36px`，表格行高由 `40px` 收紧至 `36px`。
- **响应式断点**：`tablet: 768px`、`desktop: 1024px`、`wide: 1280px`。

## Component Library (`frontend/src/ui` & `frontend/src/ui/chart`)

所有新页面与改版页面统一从 `frontend/src/ui` 引入商业级组件（详见开发画廊 `/dev/ui`）：

- **基础操作**：`Button`（`primary|secondary|ghost|subtle|danger|link`，`xs|sm|md|lg`，`loading`）、`IconButton`（`label` 必填自带 `Tooltip`）、`Spinner`、`Kbd`
- **表单与选择**：`Field`（自动接好 `id`/`aria-describedby`/`aria-invalid`）、`Input`、`Textarea`、`Select`（Radix）、`DateRange`（自绘双月/单月日历 + 近 7 天/近 30 天/本月/上个月预设）、`Checkbox`、`Switch`、`Segmented`、`Tabs`（`line|contained`）
- **反馈与状态**：`Badge`（`neutral|accent|ok|warn|danger` × `soft|solid|outline`）、`StatusDot`、`Notice`、`ToastProvider` + `useToast()`、`Skeleton`、`EmptyState`、`DataState`（`loading|empty|error|forbidden|ready` 四态统一）
- **浮层（全部桥接旧 Esc 栈）**：`Dialog`、`ConfirmDialog`、`Drawer`（`480/640px`）、`Popover`、`HoverCard`、`DropdownMenu`、`Tooltip`
- **数据、布局与治理签名件**：`Table`（可排序 `Th`、吸顶表头、舒适/紧凑密度、等宽数字列）、`FilterBar`、`Panel`（`card|flat`）、`PageHeader`、`Disclosure`、`SourceChip`（D1/D2 溯源角标 + `HoverCard` 口径预览）、`SqlBlock`、`DiffCode`（LCS 行级 Diff）、`CopyButton`
- **商业图表体系**：
  - `frontend/src/ui/chart`：`KpiCard`（读数 + 同比/环比 Δ + 极性着色 `up-good|down-good|neutral` + `Sparkline` + 目标线 + 来源槽）、`Sparkline`、`ChartFrame`
  - `frontend/src/components/charts/EChart.tsx` & `frontend/src/components/charts/chartOption.ts`：注册 `avelis-light` / `avelis-dark` 主题；2px 线宽、面积渐变 16%→0、3px 柱圆角、虚线网格、6 档顺序色阶、无衬线标签、浮层 Tooltip；支持 `brush`/`onBrush` 区间框选与 `events`（上游变更/口径发布）事件虚线标注。

## Governed GenUI v2 (v1.12.0 Single-Source 26 Components) & MCP Apps

- **单一真源目录**：`shared/genui/catalog.v2.json`（26 个受治理组件，含新增 `FormulaTree`、`CausalFlow`、`GovernedDiagram` 三类结构图原语）经 `scripts/gen_genui_catalog.py` 幂等生成 `backend/src/avelis/analysis/genui_catalog_generated.py` 与 `frontend/src/genui/catalog.generated.ts`（`--check` 防漂移）。
- **运行时与检视器**：`frontend/src/genui/SurfaceV2` 采用路径订阅式响应式状态容器（`stateStore.ts`）与零 `eval` 指令（`directives.ts`），支持 JSONL 增量 `specStream.ts` 预览；开发画廊 `/dev/ui` 内置 `SurfaceDevtools`（`frontend/src/genui/Devtools.tsx`）实时检视节点 DAG、`dataModel` 变更日志、`ProvenanceBinding` 与 SpecStream 字符节省率。
- **跨宿主 MCP Apps**：`frontend/src/mcp-app/` 经 `vite.mcp-app.config.ts`（`pnpm build:mcp-app`）构建为零外链自包含单文件 `backend/src/avelis/mcp/static/mcp-app.html`，复用 `SurfaceV2` 与 `tokens.css`，在受支持宿主内严格按 CSP 与 OAuth Scope 渲染只读指标答案、分析画布与血缘拓扑。

## Do's and Don'ts

### Do
- **Do** 全部颜色、字号、圆角、阴影只取 `frontend/src/styles/tw-theme.css` / `frontend/src/styles/tokens.css` 语义令牌。
- **Do** 新建或改造页面直接使用 `frontend/src/ui` 与 `frontend/src/ui/chart` 组件，图标统一通过 `<Icon name="..." />`。
- **Do** 每个受治理数字旁展示服务端投影的 `SourceChip`（D1/D2）来源角标，表格数值列开启 `tabular-nums`。
- **Do** 任何新令牌修改先改 `frontend/design/tokens.json`，再跑 `pnpm gen:tokens` 与 `pnpm test` 验证全量对比度与色弱门禁。

### Don't
- **Don't** 使用浏览器原生 `<select>`、`datalist`、原生日期/时间输入或 `confirm/alert/prompt`（`pnpm check:ui` 拦截）。
- **Don't** 在页面代码里写死 hex/rgb、Tailwind 默认色板（如 `bg-blue-500`）或任意值字号（如 `text-[13px]`）。
- **Don't** 在页面直接 import `@radix-ui/*`、`lucide-react` 或未包入 `@layer legacy|components` 的 CSS 文件。
- **Don't** 恢复彩虹模块条、饱和蓝渐变卡、全胶囊文字按钮或纯黑 `#000` 暗色表面。
- **Don't** 在文案或示例中引入具体行业业务词（遵守 ADR 0010 业务中立原则）。
