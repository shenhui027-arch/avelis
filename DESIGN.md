---
name: Avelis
description: 有出处的仪表台：受治理的问数与数据治理界面，每个数都能追到来源
colors:
  instrument-blue: "#0765ad"
  instrument-blue-hover: "#065491"
  instrument-blue-subtle: "rgba(30,157,241,0.12)"
  instrument-blue-dark: "#1d9bf0"
  instrument-blue-dark-text: "#4cb0f5"
  focus-ring: "#0e8de1"
  module-collect: "#0e8de1"
  module-ask: "#009a67"
  module-lineage: "#b17e06"
  module-catalog: "#8b5cf6"
  module-change: "#e0245e"
  status-ok: "#007a50"
  status-warn: "#8d6400"
  status-danger: "#cb1d52"
  danger-solid: "#c81e52"
  canvas: "#f2f4f5"
  base: "#f7f8f8"
  surface: "#ffffff"
  raised: "#f4f6f7"
  active: "#e8f1f9"
  line-subtle: "rgba(15,20,25,0.07)"
  line-default: "rgba(15,20,25,0.11)"
  line-strong: "rgba(15,20,25,0.2)"
  ink-primary: "#0f1419"
  ink-secondary: "#536471"
  ink-tertiary: "#5a6672"
  ink-disabled: "#aab4bd"
  on-accent: "#ffffff"
  night-base: "#050607"
  night-surface: "#16181c"
  night-raised: "#1d1f23"
  night-ink-primary: "#e7e9ea"
  night-ink-secondary: "#a3acb5"
typography:
  display:
    fontFamily: "IBM Plex Sans Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "32px"
    fontWeight: 500
    lineHeight: "40px"
  figure:
    fontFamily: "IBM Plex Sans Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "28px"
    fontWeight: 500
    lineHeight: "36px"
  title-lg:
    fontFamily: "IBM Plex Sans Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "24px"
    fontWeight: 500
    lineHeight: "32px"
  title-md:
    fontFamily: "IBM Plex Sans Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "20px"
    fontWeight: 500
    lineHeight: "28px"
  heading:
    fontFamily: "IBM Plex Sans Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "16px"
    fontWeight: 500
    lineHeight: "24px"
  title:
    fontFamily: "IBM Plex Sans Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "14px"
    fontWeight: 500
    lineHeight: "20px"
  reading:
    fontFamily: "IBM Plex Sans Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: "26px"
  body:
    fontFamily: "IBM Plex Sans Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: "22px"
  body-strong:
    fontFamily: "IBM Plex Sans Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "14px"
    fontWeight: 500
    lineHeight: "22px"
  body-compact:
    fontFamily: "IBM Plex Sans Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: "20px"
  body-compact-strong:
    fontFamily: "IBM Plex Sans Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "13px"
    fontWeight: 500
    lineHeight: "20px"
  caption:
    fontFamily: "IBM Plex Sans Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: "18px"
  caption-strong:
    fontFamily: "IBM Plex Sans Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "12px"
    fontWeight: 500
    lineHeight: "18px"
  micro:
    fontFamily: "IBM Plex Sans Variable, Noto Sans SC Variable, system-ui, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: "11px"
    fontWeight: 500
    lineHeight: "14px"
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
  num:
    fontFamily: "JetBrains Mono Variable, ui-monospace, Menlo, Consolas, monospace"
    fontSize: "13px"
    fontWeight: 500
    lineHeight: "20px"
    fontFeature: "tnum"
  mono-micro:
    fontFamily: "JetBrains Mono Variable, ui-monospace, Menlo, Consolas, monospace"
    fontSize: "11px"
    fontWeight: 500
    lineHeight: "16px"
rounded:
  xs: "6px"
  sm: "10px"
  md: "12px"
  lg: "18px"
  xl: "24px"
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
    backgroundColor: "{colors.instrument-blue}"
    textColor: "{colors.on-accent}"
    typography: "{typography.title}"
    rounded: "{rounded.full}"
    padding: "0 12px"
    height: "32px"
  button-primary-hover:
    backgroundColor: "{colors.instrument-blue-hover}"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink-primary}"
    rounded: "{rounded.full}"
    padding: "0 12px"
    height: "32px"
  button-secondary-hover:
    backgroundColor: "{colors.raised}"
  button-ghost:
    backgroundColor: "transparent"
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.full}"
    padding: "0 12px"
    height: "32px"
  button-ghost-hover:
    backgroundColor: "{colors.raised}"
    textColor: "{colors.ink-primary}"
  button-danger:
    backgroundColor: "{colors.danger-solid}"
    textColor: "{colors.on-accent}"
    rounded: "{rounded.full}"
    padding: "0 12px"
    height: "32px"
  button-icon:
    backgroundColor: "transparent"
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.sm}"
    size: "32px"
  input:
    backgroundColor: "{colors.raised}"
    textColor: "{colors.ink-primary}"
    typography: "{typography.body-compact}"
    rounded: "{rounded.sm}"
    padding: "0 10px"
    height: "32px"
  panel:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.lg}"
  pill:
    backgroundColor: "{colors.raised}"
    textColor: "{colors.ink-secondary}"
    typography: "{typography.caption-strong}"
    rounded: "{rounded.full}"
    padding: "0 8px"
    height: "22px"
  tag:
    backgroundColor: "{colors.raised}"
    textColor: "{colors.ink-secondary}"
    typography: "{typography.micro}"
    rounded: "{rounded.xs}"
    padding: "0 6px"
    height: "20px"
  citation:
    backgroundColor: "{colors.instrument-blue-subtle}"
    textColor: "{colors.instrument-blue}"
    typography: "{typography.caption-strong}"
    rounded: "{rounded.xs}"
    padding: "0 8px 0 3px"
    height: "22px"
  nav-item:
    backgroundColor: "transparent"
    textColor: "{colors.ink-secondary}"
    typography: "{typography.body}"
    rounded: "{rounded.sm}"
    padding: "0 10px"
    height: "36px"
  nav-item-active:
    backgroundColor: "{colors.active}"
    textColor: "{colors.instrument-blue}"
  composer:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.xl}"
---

# Design System: Avelis

## Overview

**Creative North Star: "有出处的仪表台"（The Cited Instrument Panel）**

Avelis 的界面是一块仪表台：治理团队在上面长时间、高密度地读数和校准，业务读者从上面拿走一个能放心引用的数。仪表的价值不在装饰，而在读数准、刻度清、每个读数旁边都标着它从哪来。所以界面的每一个视觉决定都服务于三件事：让数字好读、让来源好找、让状态一眼可辨。

色彩是“分区色 + 一种操作色”。五个模块各有一条分区色（采集、问数、血缘、目录、变更），像仪表上不同分区的色带，出现在导航图标、统计卡下沿、二级导航和模块标签上，帮人在大量页面里认路；真正可以点、正在进行、需要注意的地方，只用仪表蓝。这不是极简：颜色有表达，但每种颜色都有固定职责。

层次靠色层：画布、底板、卡面、浮起四级底色把区域分开，卡片静止时只有极淡的托影；明显的投影只属于菜单、弹层、对话框这些真正浮在上面的东西。组件精确、克制，像仪器上的读数：胶囊按钮、薄卡片、细描边，数字一律等宽对齐，状态用颜色和图标表达而不是装饰。浅色是默认主题，深色主题同等对待；两者都达到 WCAG 2.2 AA。

**Key Characteristics:**
- 一种操作色（仪表蓝）+ 五种模块分区色 + 四种状态色，各司其职
- 色层分级为主，静止卡片只有极淡托影
- 数字等宽对齐，来源角标紧贴在数字旁
- 高密度但有呼吸：控件 28/32/40px 三档，行高 44/52px
- 浅色默认，深色同等；三语（简体、繁体、英文）同等排版

## Colors

一种操作色、五种模块分区色、四种状态色，配一组偏冷的中性灰；颜色从 `frontend/design/tokens.json` 生成到 `frontend/src/styles/tokens.css`，深浅主题各一套值。

### Primary
- **仪表蓝 Instrument Blue**：唯一的操作色。主按钮、链接、当前导航项、进行中的状态、来源角标、焦点环都用它；浅色主题取深一档保证白字与正文对比度，深色主题换成更亮的一档（`instrument-blue-dark`，文字用 `instrument-blue-dark-text`）。淡底 `instrument-blue-subtle` 用于来源角标、信息提示条和选中行。

### Secondary
- **模块分区色**：采集（`module-collect`，天蓝）、问数（`module-ask`，翠绿）、血缘（`module-lineage`，琥珀）、目录（`module-catalog`，堇紫）、变更（`module-change`，玫红）。每个模块一色，各自带淡底与文字档（`--mod-*-subtle`、`--mod-*-text`）。只用于认路：导航图标、统计卡下沿 3px 色条、目录二级导航图标、模块标签。

### Tertiary
- **状态色**：成功（`status-ok`）、注意（`status-warn`）、错误（`status-danger`）、危险操作实底（`danger-solid`）。每种都有淡底，用于胶囊、提示条、进度轨。状态色只表达状态，不拿来做装饰或分区。

### Neutral
- **画布 Canvas** 与 **底板 Base**：页面最外层与主工作区底色，偏冷的极浅灰。
- **卡面 Surface**：卡片、面板、输入区，浅色主题为纯白。
- **浮起 Raised**：输入框底、标签底、悬停底。
- **选中 Active**：当前导航项、选中行、进度轨底，带一丝蓝。
- **墨色四档 Ink**：正文 `ink-primary`、次要 `ink-secondary`、说明 `ink-tertiary`、禁用 `ink-disabled`。说明档在浅色主题仍保持 ≥4.5:1。
- **描边三档 Line**：细（分隔线、卡片边）、常规（输入框、次按钮）、粗（悬停、强调边）。
- **夜间 Night**：深色主题的底板、卡面、浮起与墨色（`night-*`），以接近纯黑的底板和三级灰面构成层次。

### Named Rules
**The One Operating Color Rule.** 可点击、进行中、当前所在，只用仪表蓝。模块色和状态色永远不做主按钮或链接色。

**The Zone Color Rule.** 模块分区色只出现在认路的位置（图标、下沿色条、模块标签），不铺大面积底色，不出现在正文里。

**The Contrast Test Rule.** 任何新颜色组合在深浅两套主题下都要过 `contrast.test.mjs`：正文与说明文字 ≥4.5:1，大字 ≥3:1。

## Typography

**Body Font:** IBM Plex Sans Variable（西文与数字）+ Noto Sans SC Variable（中文），回退 system-ui、PingFang SC、Microsoft YaHei
**Label/Mono Font:** JetBrains Mono Variable（代码、表名与字段编码），回退 ui-monospace、Menlo、Consolas

字体全部为 OFL 许可、自托管（`@fontsource-variable`，按 unicode-range 分片），随镜像发布，内网离线可用。2026-12-10 在真实界面上对比四套组合后选定：IBM Plex Sans 的数字天生等宽、x 高偏紧，读数稳，契合仪表台；中文保留 Noto Sans SC，因为另一款开源候选 IBM Plex Sans SC 缺繁体常用字（門頁長齊見），鸿蒙、MiSans、阿里普惠体的许可不允许拆分或修改文件，不能打包。JetBrains Mono 的编程连字在全局关闭（`font-variant-ligatures: no-contextual`），SQL 里的 <=、-> 保持原样。

**Character:** 工程感、紧凑、读数优先。Plex 的字形带一点机械刻度感，和 Noto 中文的中性笔画搭配不抢戏；一套无衬线承担全部层级，靠字重（400/500）和字号拉开层次；等宽字只给代码与编码。

### Hierarchy
令牌名即角色名：样式里写 `font: var(--type-<角色>)`；只改字号、沿用继承的字重与字族时写 `font-size: var(--fs-<角色>)`。字重只用 400 与 500。

- **display**（500，32px / 40px）：主视觉卡读数等页面级大数字，一屏至多一处。
- **figure**（500，28px / 36px）：统计卡、指标卡的读数。
- **title-lg**（500，24px / 32px）：页面标题、报告标题，每页一个。
- **title-md**（500，20px / 28px）：对话框标题、区块读数、次级大标题。
- **heading**（500，16px / 24px）：卡片内分节标题、报告小节、详情头。
- **title**（500，14px / 20px）：卡片标题、面板标题、按钮文字。
- **reading**（400，15px / 26px）：报告导语、提问原文、输入区这类需要从容阅读的文字；报告行宽控制在约 36–40 个汉字（65–75 个西文字符）。
- **body / body-strong**（400 / 500，14px / 22px）：常规正文、表单、列表主文字。
- **body-compact / body-compact-strong**（400 / 500，13px / 20px）：紧凑列表、表格、检查器、分析过程的行、标签页。
- **caption / caption-strong**（400 / 500，12px / 18px）：说明、时间、表头；strong 用于胶囊、徽标、小按钮。
- **micro**（500，11px / 14px）：普通标签、平台标记、计数徽标。11px 是界面最小字号。
- **mono / mono-strong / mono-micro**（12px / 13px / 11px，等宽）：SQL、表名、字段编码、编码标签。
- **num**（500，13px / 20px，等宽、tnum）：需要严格对齐的数值列。

登录页与侧栏品牌字标属于品牌表达，保留自己的字号，不受上面阶梯约束。

### Named Rules
**The Tabular Reading Rule.** 所有会被比较或对齐的数字（表格数值列、统计读数、耗时、行数）一律等宽数字。IBM Plex Sans 的数字本身等宽，回退到系统字体时仍要靠 `font-variant-numeric: tabular-nums` 保证，所以数值列照样声明。

**The Token-Only Size Rule.** 字号与行高只取上面的阶梯（`--type-*` / `--fs-*`）；不在组件里写死 px 字号，也不出现 11.5、13.5 这类阶梯外的值。新角色先进 `frontend/design/tokens.json`。

**The Mono-For-Data Rule.** 等宽字只给代码、表名、字段编码与数值；普通标签、胶囊、按钮一律用无衬线。标签默认无衬线，内容是标识符时加 `.av-mono`。

## Layout

桌面优先的三栏工作台：左侧导航栏（248px）、中间主工作区、右侧检查栏（360px，可收起）。阅读型内容（报告、档案）主栏限宽 880px；抽屉两档 480 / 640px。

间距基于 4px 网格：4、8、12、16、20、24、32（`--space-1` 至 `--space-8`）。组内紧（4–8px），组间松（16–24px），标题上方的留白大于下方。控件高度三档 28 / 32 / 40px，表格行 44px、列表行 52px，保证高密度下仍可点准。

响应式只用三个主断点（`frontend/src/layout/breakpoints.ts`），CSS 一律写 max-width 的“断点减 1”：`1279px`（窄桌面：三栏收掉一栏、看板编辑面板改上下）、`1023px`（平板：导航收起为图标栏、双栏改上下堆叠、表格末尾操作列贴右）、`767px`（手机：导航移出屏幕，换成 52px 顶栏 + 抽屉，页面单列）；`639px` 只用于小表单的单列兜底。不再新增其他宽度。整屏高度写 `calc(100dvh - var(--size-topbar))`，手机下顶栏高度会自动扣除。窄屏下主操作必须始终可见，不得被横向滚动或遮挡吞掉；页头里放不下的分段导航横向滑动。登录页属于品牌页，保留自己的断点。

### Named Rules
**The Equal-Height Row Rule.** 同一行并排的卡片等高；不允许两列内容不等高留下大片空白，宁可整行一张卡。

## Elevation & Depth

层次以色层为主：画布 → 底板 → 卡面 → 浮起四级底色区分区域，卡片在静止时只带极淡的托影（浅色主题）或一道 1px 内高光（深色主题）。明显的投影只给真正浮在内容之上的东西：菜单、下拉、弹层、对话框、抽屉。焦点与选中用 1px 实环 + 4px 淡环的“光圈”表达，不用阴影抬升。

### Shadow Vocabulary
- **托影 Glass**（浅色 `0 1px 2px rgba(15,20,25,0.04), 0 6px 18px -12px rgba(15,20,25,0.12)`；深色 `inset 0 1px 0 rgba(255,255,255,0.04)`）：卡片、面板、输入区的静止状态。
- **浮层 Overlay**（浅色 `0 0 0 1px rgba(15,20,25,0.06), 0 10px 30px -8px rgba(15,20,25,0.16)`）：菜单、下拉、弹层、对话框。
- **节点 Node**（浅色 `0 1px 2px rgba(15,20,25,0.05)`）：血缘图节点。
- **光圈 Glow**（`0 0 0 1px` 仪表蓝 + `0 0 0 4px` 淡蓝）：选中、拖放目标。
- **品牌托影 Brand**（浅色 `0 4px 12px -4px rgba(10,120,203,0.35)`）：只用于主按钮与“新建”按钮。

### Named Rules
**The Flat-At-Rest Rule.** 卡片静止时不抬升；悬停只改描边或底色，不加深投影、不位移。明显投影只属于浮层。

## Shapes

圆角分六档：6px（标签、角标、键帽）、10px（输入框、图标按钮、分段控件）、12px（导航按钮、小卡）、18px（卡片、面板）、24px（输入区、对话输入框）、全圆（按钮、胶囊、开关）。描边统一 1px，分三档深浅。图标块（统计卡、空态、表格行首）是 32px 圆角方块，底色取语气淡底、图标取语气色。

### Named Rules
**The Pill-Action Rule.** 带文字的按钮一律全圆角胶囊；只有纯图标按钮用 10px 圆角方块。

## Components

### Buttons
精确、克制，像仪表上的按键。
- **Shape:** 全圆角胶囊（999px）；纯图标按钮 10px 圆角方块。
- **Primary:** 仪表蓝实底、白字、品牌托影；高 32px，左右 12px，文字 500 13px。
- **Hover / Focus:** 悬停底色向底板混 14%；焦点为 2px 焦点环、外偏 2px。禁用为 40% 不透明度。
- **Secondary:** 卡面底 + 常规描边，悬停换浮起底与粗描边。
- **Ghost:** 透明底、次要墨色，悬停出浮起底并转正文墨色。
- **Danger:** 深红实底白字，悬停加深；只用于不可撤销的操作，且必须二次确认。
- **Sizes:** 小 28px（12px 字）、中 32px、大 40px（14px 字）。

### Chips
- **Pill（胶囊）:** 22px 高，全圆角，浮起底 + 细描边；语气版本（成功、注意、错误、信息）换成语气淡底与语气色，去掉描边。用于状态。
- **Tag（标签）:** 20px 高，6px 圆角，浮起底 + 细描边，11px 字。用于编码、类别。

### Cards / Containers
- **Corner Style:** 18px。
- **Background:** 卡面色。
- **Shadow Strategy:** 托影（见 Elevation & Depth）。
- **Border:** 1px 细描边。
- **Internal Padding:** 16–20px。
- **Implementation:** 卡片一律用 `.av-panel`（描边、18px 圆角、卡面色、托影一次写好），页面样式只补布局与内边距，不再重写这四项。嵌在另一张卡片里的子面板加 `.av-panel--flat`：不投影、圆角降到 12px。
- **Module bar:** 需要标出所属模块的卡片（统计卡、资产档案卡、看板卡、MCP 模式卡）加 `.av-modbar` 和 `tone-<模块>`，在下沿画 3px 分区色条；这是唯一的写法，不用上沿条、粗上描边或侧边竖条。

### Page Header
每页顶部用 `frontend/src/components/ui.tsx` 的 `PageHeader`：可选层级导航（返回上一级 + 所在位置），下面一行是标题、紧跟标题的 meta（说明图标、状态、分区切换），最右是本页操作。设置的各分区用 `SettingsHeader`（层级、标题“设置”、分区切换固定）。看板详情与资产档案的标题区下面还带状态行或血缘带，保留各自结构，但标题行沿用 `.av-pagehd__title`。

### Inputs / Fields
- **Style:** 浮起底、1px 常规描边、10px 圆角，高 32px，13px 字。
- **Focus:** 2px 焦点环。
- **Error / Disabled:** 错误换错误色描边并在下方写明原因与恢复办法；禁用降不透明度。
- **Popups:** 下拉、日期、提示都用 `frontend/src/components/controls.tsx` 的自绘浮层（挂到 body、fixed 定位），不用浏览器原生弹出控件。

### Navigation
- **Style:** 左侧导航栏，浅色主题白底、深色主题画布底；项高 36px，14px 字，10px 圆角。
- **Icons:** 每项图标取所属模块的分区色。
- **States:** 悬停出浮起底；当前项为选中底（淡蓝）+ 仪表蓝文字、500 字重。
- **Narrow screens:** 1024px 以下默认收起为 72px 图标栏（用户手动展开的偏好会保留）；768px 以下改为顶栏（菜单、标志、当前页名、新建提问）+ 左侧抽屉，抽屉内项高 44px，换页、点遮罩或按 Esc 收回。

### Citation（来源角标）
签名组件。正文里每个数字后面紧跟一个 22px 高的淡蓝角标：左侧实底小方块写数据集编号（如 D3），右侧写“数据”，点击跳到对应证据。它是“每个数都有出处”在界面上的直接形态，任何展示分析结论的地方都要带。

### Analysis Turn（分析过程轮次）
签名组件，照 DeepSeek Harness 的对话轮次（MIT，见 `frontend/src/components/TextShimmer.tsx`）。顶部一行轮次状态：运行中为转圈 +“思考中，用时 N 秒”并带光扫，吸在报告标题栏下方；完成后为“已完成，用时 N 秒”+ 折叠箭头，下面一条细分隔线。过程行 24px 高、13px 说明墨色，“图标 · 标题 · 摘要”，悬停时图标位换成箭头；完成后连续的推理与工具调用折成一组，标题取做得最多的前三类工作。

### Composer（对话输入框）
24px 圆角、卡面底、常规描边、托影；底栏左侧附加操作，右侧模型选择与圆形发送键。

## Do's and Don'ts

### Do:
- **Do** 让主操作只用仪表蓝，一屏一个主按钮。
- **Do** 在每个分析结论的数字旁放来源角标。
- **Do** 数字一律等宽对齐（tabular-nums），字号只取 `--type-*` 阶梯。
- **Do** 用模块分区色帮人认路：导航图标、卡片下沿 3px 色条（`.av-modbar`）、模块标签。
- **Do** 下拉、日期、确认框都用 `controls.tsx` 的自绘组件。
- **Do** 每个新颜色组合在深浅两套主题下都过对比度测试（正文 ≥4.5:1）。
- **Do** 窄屏下保证主操作可见、内容不与导航重叠。

### Don't:
- **Don't** 用浏览器原生的下拉、日期、datalist 或 `confirm()`（`pnpm check:ui` 在 CI 拦截）。
- **Don't** 把模块分区色或状态色铺成大面积底色，或拿来做按钮、链接色。
- **Don't** 在圆角卡片的一侧加竖向色条，也不用上沿条或粗上描边；模块色条只在卡片下沿。
- **Don't** 在组件里写死字号、间距或颜色值；新值先进 `tokens.json`。
- **Don't** 给普通标签、胶囊、按钮用等宽字。
- **Don't** 让卡片静止时抬升或悬停时位移；明显投影只给浮层。
- **Don't** 在界面上展示哈希、校验码、内部编号这类工程产物。
