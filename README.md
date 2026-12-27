<div align="center">

<img src="frontend/public/favicon.svg" alt="" width="72" height="72">

# Avelis

[English](README.en.md) | 简体中文 | [繁體中文](README.zh-TW.md)

**有依据的智能问数与分析，建立在血缘、口径治理与变更管理之上。**

[![CI](https://github.com/shenhui027-arch/avelis/actions/workflows/ci.yml/badge.svg)](https://github.com/shenhui027-arch/avelis/actions/workflows/ci.yml)
[![license](https://img.shields.io/badge/license-Apache--2.0-0A7BBB?style=flat)](LICENSE)
[![backend](https://img.shields.io/badge/backend-Python%203.12%20%C2%B7%20FastAPI-3776AB?style=flat&logo=python&logoColor=white)](backend/pyproject.toml)
[![frontend](https://img.shields.io/badge/frontend-React%2019%20%C2%B7%20TypeScript-2F74C0?style=flat&logo=react&logoColor=white)](frontend/package.json)
[![agent](https://img.shields.io/badge/agent-LangGraph-1C3C3C?style=flat&logo=langchain&logoColor=white)](docs/architecture.md)
[![SQL](https://img.shields.io/badge/SQL-SQLGlot%20%C2%B7%2011%20engines-6E56CF?style=flat)](#%E6%94%AF%E6%8C%81%E7%9A%84%E6%95%B0%E6%8D%AE%E5%BA%93)
[![deploy](https://img.shields.io/badge/deploy-Docker%20%C2%B7%20Compose%20%C2%B7%20Helm-2496ED?style=flat&logo=docker&logoColor=white)](docs/deployment.md)
[![version](https://img.shields.io/badge/version-v1.13.0-2EA44F?style=flat)](https://github.com/shenhui027-arch/avelis/releases/tag/v1.13.0)

[快速开始](#快速开始) · [功能](#功能) · [截图](#截图) · [数据库](#支持的数据库) · [架构](#架构) · [开发](#开发) · [文档](#文档) · [版本](#版本) · [路线图](#路线图)

</div>

Avelis 用自然语言查询和分析业务数据。受治理的回答可追溯到来源表、SQL、指标版本和查询时的权限依据。分析助手通过 Google A2UI 展示交互结果，可将重新取数的组件固定到共享看板。上游结构变化时，Avelis 会追踪受影响的指标并发起复核。

![销售经营看板展示 11 月销售额、支付订单数、六个地区的占比和每日走势](docs/images/sales.jpg)

> [!NOTE]
> **[v1.13.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.13.0)** · 2026-12-27
> 分析结果可在生成时预览，选中图表数据后可继续下钻或导出当前结果。新建本地账号首次登录须改密，退出或续期后旧会话的吊销记录持久化。升级前请阅读[迁移说明](docs/deployment.md#8-升级)。 [更新日志](CHANGELOG.md)

## 写在前面

Avelis 以 [Apache License 2.0](LICENSE) 开源。你可以放心地把它用在商业项目里，也可以随意修改、二次开发，不用问我，也不用付费，只需按协议保留版权和许可声明。

如果它真的帮到了你，我不需要任何回报。要是你想表达一点谢意，可以在支付宝公益里，为山区和困难家庭的孩子捐一份营养午餐。

AI 让我们这些开发者先尝到了技术进步的甜头。我希望这份红利能换一种方式，传到那些还接触不到 AI 的普通孩子身边。

## 功能

### 治理底座

- **血缘来自数据库本身**：用只读账号采集元数据，按物理 ID 识别同一对象；解析视图、外部表与导入的 SQL / Python / Shell 代码与 dbt `manifest.json`，得到表级与字段级血缘；解析不了的片段由模型提出候选，人工确认。
- **资产档案**：每张表一页，集中展示上下游流向、在用口径、近期提问、结构变化与字段级来源；字段的加工说明由模型起草、负责人确认，来源变化后自动标记为待重新确认。
- **口径治理**：指标与版本状态机、发布检查、复核与跨域批准；关联路径与粒度校验，防止关联放大。
- **变更管理**：上游结构变化 → 影响分析 → 复核；变更归因到执行它的数据库用户；历史只追加并封入哈希链，可检索、可导出。

### 问数与分析

- **有依据的问数**：LangGraph 智能体理解问题并多轮追问；模型只提交结构化意图，SQL 由已发布口径确定性生成、校验，执行前核对来源结构，再用只读账号执行。回答附带不依赖模型的要点与模型解读，按结果推荐合适的图表。支持 29 种图表与指标视图，包括饼图、环图和直方图，结果表格带条件格式与合计行；问“为什么”时同一入口转为多步分析。
- **分析智能体**。针对“为什么变了、有哪些关系”进行多步分析。优先使用受治理指标，探索查询按当前用户权限执行并标注依据。报告逐项核验数字，提供来源和工具调用记录，可导出 PDF、HTML 或 Markdown，也可保存为定时任务。
- **生成式界面**。模型可以调用 `show_ui`，从已有数据集中选择图表、排名、两行对比、明细表或关键数字。页面使用 Google A2UI 官方 React 渲染器，支持切换图种、排序、比较和查看数据依据。
- **经验学习与裁决**：模型发现的疑问经用户确认，沉淀为受治理的经验，供后续问数与分析使用；重复或说法不一的经验由人合并、各自保留并写明适用条件，或保留一条，业务域经验经另一位维护人批准后生效。
- **技能市场**：按公开的 [Agent Skills](https://agentskills.io) 规范上传技能包，管理员审核后上架，每个用户自行启用；问数与分析按问题自动选用已启用的技能，也可以在输入框用“+”或“/”显式引用。技能包里的脚本只保存，不执行。

### 协作与集成

- **共享看板**。从销售经营或制造生产模板起步，按日期和成员联动查询。变更集可定位受影响的卡片，读者也能从卡片回查复核进度。从问数或分析固定可重查的数据。一次固定 `show_ui` 结果会生成多张独立卡片，可以分别设置、拖动、缩放或与其他查询混排。看板支持版本恢复、定时刷新和 AI 生成，可分享给用户或业务域，每位读者按自己的权限取数。
- **MCP 双模式**：Claude、Cursor 等 AI 工具经 OAuth 授权后，可检索资产、口径与经验并执行受治理的只读查询，也可以把整次分析委派给 Avelis，查询进度、回答确认并取回报告。
- **事件与投递**：口径发布、采集失败、结构变化、看板刷新、定时报告就绪等治理事件推送到 Webhook 订阅，按订阅并发投递、失败重试。
- **模型可替换**：在页面配置 DeepSeek、OpenAI、Anthropic、通义千问或任意 OpenAI 兼容接口，按用途指定模型，带费用统计与配额；未配置时使用规则匹配的演示模型，并在答案中标明。

### 安全与规模

- **安全与合规**：OIDC 单点登录、双因素认证与个人访问令牌，登录防暴力破解；数据源 TLS、字段脱敏与行级权限；审计日志记录来源与导出并可验真哈希链；结构化日志与 Prometheus 指标。
- **万表规模与高可用**：采集只写有变化的资产，目录检索走 trigram 索引，历史哈希链分片存储、流式核验；后台作业带租约，多个 worker 并发执行、进程退出后互相接管，分析进度跨副本实时推送；提供 Kubernetes Helm Chart，技能包可存放在 S3 兼容对象存储。

## 截图

以下画面来自 Avelis v1.13.0，使用演示数据。分析示例回放已保存的查询和工具调用。[查看全部 38 个场景](docs/product-tour.md)

### 从提问到看板

**12 月 1 日至 3 日，哪个地区的销售额占比最高？** 三个地区的销售额合计 365 元。华南以 150 元居首，占 41.1%。在[分析报告](docs/images/analysis.png)中打开 D1，可核对这三个地区的[原始查询结果](docs/images/analysis-dataset.png)。

| 地区销售占比 | 固定到看板 |
| --- | --- |
| ![饼图与排名显示华南、华东、华北的销售额和占比](docs/images/show-ui-composition.jpg) | ![地区销售看板上的饼图、排名、行间对比和明细表](docs/images/show-ui-dashboard.jpg) |
| 对照[每日走势](docs/images/ask-answer.png)，或查看生成图表时传给 `show_ui` 的[参数](docs/images/show-ui-tool-call.jpg)。 | 将结果固定为四张卡片，分别[调整布局](docs/images/show-ui-dashboard-edit.jpg)或[按销售额排序](docs/images/show-ui-dashboard-detail.jpg)。 |

### 日常经营与数据治理

| 制造生产 | 销售联动 |
| --- | --- |
| ![六条产线的产量排名、每日总产量与综合良率](docs/images/manufacturing.jpg) | ![在环形图中选中华东后，销售额和趋势两张卡片同步更新](docs/images/dashboard.png) |
| 11 月 21 日产量降至当月最低。选中一条产线，查看它的每日走势。 | 选中华东后，对照该地区的销售额和趋势。明细表保留六个地区，方便比较。 |
| **指标定义** | **字段血缘** |
| ![销售额指标的版本、来源表、计算表达式与时间字段](docs/images/metric-detail.png) | ![从订单表到下游视图的表和字段连接](docs/images/lineage.png) |
| 查看销售额的计算方式和允许的维度。 | 从订单表出发，追踪[四个最终去向](docs/images/lineage-trace.png)。 |
| **业务日历** | **工作台** |
| ![业务日历中的周末、节假日选择器和调休工作日](docs/images/calendar.png) | ![工作台中的采集进度、血缘、待办和负责的指标](docs/images/workbench.png) |
| 逐日选择节假日，也可[批量录入日期](docs/images/settings-calendar.png)。 | 检查数据源最近一次采集，查看哪些指标需要处理。 |

**手机端** · [选择对比时段](docs/images/analysis-time-mobile.jpg) · [查看占比和排名](docs/images/show-ui-mobile.jpg) · [对话失效后重新提问](docs/images/conversation-recovery-mobile.jpg)

## 支持的数据库

表中列出各业务数据源引擎在本地演示环境验证过的版本。Avelis 自身的元数据库使用 PostgreSQL。

| 数据库 | 测试版本 | 采集元数据 | 视图血缘 | 问数查询 | 执行前核对 | 变更归因到用户 |
|---|---|:---:|:---:|:---:|:---:|:---:|
| StarRocks | 3.5.14 + AuditLoader 4.2.2 | ✓ | ✓ | ✓ | ✓ | [✓（2026-11-01 实机验证，需绑定审计表）](docs/engines/starrocks.md#ddl-变更归因auditloader) |
| PostgreSQL | 18 | ✓ | ✓ | ✓ | ✓ | ✓ |
| ClickHouse | 26.8 | ✓ | ✓ | ✓ | ✓ | ✓ |
| SQL Server | 2022 | ✓ | ✓ | ✓ | ✓ | ✓（2026-11-01 实机验证，需启用默认跟踪） |
| Oracle | 23ai Free | ✓ | ✓ | ✓ | ✓ | ✓（2026-11-01 实机验证，需启用统一审计策略） |
| Apache Doris | 4.1 | ✓ | ✓ | ✓ | ✓ | ✓ |
| Apache Hive | 4.1 + Tez | ✓ | ✓ | ✓ | ✓ | |
| MySQL | 8.4.10 | ✓ | ✓ | ✓ | ✓ | ✓（2026-11-01 实机验证，需绑定审计表） |
| TiDB | 8.5.4 | ✓ | ✓ | ✓ | ✓ | |
| Trino | 482 | ✓ | ✓ | ✓ | ✓ | |
| Spark SQL | 4.0.1 | ✓ | ✓ | ✓ | ✓ | |

只接入 [SQLGlot](https://github.com/tobymao/sqlglot) 支持的引擎，或协议与 SQL 兼容已支持引擎的数据库，详情见[引擎核验记录](docs/engines/README.md)与 [ADR 0004](docs/decisions/0004-engine-adapters.md)。

<details>
<summary>各引擎的说明与验证边界</summary>

StarRocks 还能把外部表与 JDBC Catalog 追溯到背后的 MySQL 表。MySQL 支持视图列级血缘、只读问数与执行前核对；变更归因需绑定 DDL 审计表，例如已开启表输出的 `mysql.general_log`。实测该日志也记录执行失败的 DDL，只作候选证据，需与采集到的结构变化相互印证。MySQL 与 StarRocks 未绑定审计表时，归因状态均为 `unsupported`，原因明确提示“未绑定审计表”。

2026-11-01 的 DDL 实机验证仍有边界：SQL Server 演示实例时区偏移为 0，本地时间换 UTC 与跨夏令时未实机验证；Oracle 使用自建统一审计策略（CREATE / ALTER / DROP TABLE、CREATE / DROP VIEW、COMMENT、RENAME、TRUNCATE TABLE）与 `AUDIT_VIEWER`，无记录且无策略的 `not_enabled` 分支未实机验证；StarRocks FE 时区为 UTC，非 UTC 换算未实机验证，AuditLoader 刚安装后的几十秒内可能未记录语句，此时归因为未匹配。

TiDB 借用 MySQL 方言；TiDB 的只读事务只有空实现，问数的只读依赖 SQL 校验与只读账号；DDL 作业记录不含执行用户，暂不支持变更归因。Hive 没有只读会话，问数的只读依赖 SQL 校验与只有 SELECT 权限的查询账号；超时由 Avelis 到期取消。Spark SQL 经 Spark Thrift Server 接入，视图定义按建视图时的当前库补全库名。Trino 一个数据源对应一个 Catalog，跨 Catalog 引用的表记为未采集来源。

</details>

## 快速开始

需要 Docker Engine 24+ 与 Compose v2.24+，也可以使用 Docker Desktop。以下命令使用默认分支 `main`。如果要安装最新正式版，在复制配置前运行 `git checkout v1.13.0`。

```bash
git clone https://github.com/shenhui027-arch/avelis.git
cd avelis/deploy/docker
cp avelis.example.toml avelis.toml
```

编辑 `avelis.toml`，填写 `[security] secret`、`[database] password` 和 `[redis] password`。部署时在 `[bootstrap] initial_admin_password` 设置初始管理员口令，然后启动。

```bash
docker compose up -d --build
docker compose ps
```

等 `app` 显示 `healthy` 后，在本机打开 `http://localhost:8080`，或把 `localhost` 换成服务器地址。用 `admin` 和你设置的初始口令登录，并按提示改密。本机演示若未设置初始口令，可用 `admin` / `123456` 登录，随后在界面修改口令。

这套编排包含应用（接口 + 前端）、worker、PostgreSQL 与 Redis（Valkey），数据保存在 Docker 数据卷。接下来在 **设置 → 数据源** 添加数据源，在 **设置 → 模型配置** 配置模型。使用外部数据库、反向代理与 HTTPS、不用 Docker 部署、升级与备份，见[部署指南](docs/deployment.md)；在 Kubernetes 上多副本部署见 [Helm Chart 说明](docs/deploy-kubernetes.md)。

## 架构

```mermaid
flowchart LR
  UI[浏览器 · React 与 A2UI] -->|同一端口| APP
  MCP[AI 工具] -->|MCP · OAuth| APP
  subgraph Avelis
    APP[app × N：FastAPI 接口 /api 与 MCP<br/>+ 前端 React SPA]
    W[worker × N：采集、刷新、定时任务]
  end
  APP --> PG[(PostgreSQL 元数据库)]
  W --> PG
  APP --> RD[(Redis / Valkey)]
  W --> RD
  APP -.->|技能包，可选| S3[(S3 兼容对象存储)]
  APP -->|只读账号| DB[(被治理的数据库)]
  W -->|采集账号| DB
  APP -->|问题、元数据与查询结果（可关闭）| LLM[[模型服务]]
```

- **后端** `backend/`：Python 3.12、FastAPI、SQLAlchemy + Alembic、SQLGlot、LangGraph。
- **前端** `frontend/` 使用 React、Vite 和 TypeScript，通过 `/api` 访问后端，类型由 OpenAPI 生成。Google A2UI 在浏览器内渲染结果，Avelis 负责查询、刷新与权限。
- **看板契约**。每张卡片通过 `presentation` 保存组件及设置。迁移 `0040`、`0041` 转换历史展示定义和组合卡片。迁移 `0042` 补齐历史网格坐标并转换已保存的 AI 看板草稿。 [共享看板架构记录](docs/decisions/0025-shared-dashboards.md)
- **存储**：元数据库只支持 PostgreSQL；Redis 用于任务唤醒、缓存、锁与令牌吊销；技能包默认存本地卷，也可存 S3 兼容对象存储。
- **部署**：生产模式下后端同时托管构建好的前端，一个端口即可访问；worker 用同一镜像的独立进程运行，app 与 worker 都可以多副本运行。

详见[架构与治理说明](docs/architecture.md)与[架构决策记录](docs/decisions/)。

## 配置

部署使用一份带中文注释的 TOML 配置文件 [`deploy/docker/avelis.example.toml`](deploy/docker/avelis.example.toml)（复制为 `avelis.toml`）。必填项：

| 配置 | 说明 |
|---|---|
| `[security] secret` | 主密钥（至少 16 个字符），加密数据源口令与模型密钥、签发登录令牌；上线后不要更换 |
| `[database] password` | PostgreSQL 元数据库口令；使用外部库时同时填 host、port、name、user |
| `[redis] password` | Redis 口令 |

`[bootstrap] initial_admin_password` 可选，留空使用默认口令 `123456`。新建的本地账号首次登录必须修改密码。显式填写时须为 12–128 个字符、不包含用户名、至少 4 种不同字符。用户名默认 `admin`，可通过 `initial_admin_username` 修改；已有启用的管理员时跳过，不修改已有账号。

自动迁移与首个管理员初始化默认开启，即使未写 `[bootstrap]` 段也会执行。MCP 同样默认开启，可直接使用 **设置 → MCP 接入**；未配置 `AVELIS_PUBLIC_URL` 时按本次请求的 scheme、Host 与 ASGI `root_path` 推导对外地址。反向代理后请正确设置 `AVELIS_FORWARDED_ALLOW_IPS` 并保留 Host，或直接配置 `AVELIS_PUBLIC_URL`；不需要 MCP 时可设 `AVELIS_MCP_ENABLED=false`。分析的元数据图证据发现与证据解释也默认开启（仍属实验特性），没有模型或元数据图时跳过额外证据；可分别用 `AVELIS_ANALYSIS_RETRIEVAL=false`、`AVELIS_ANALYSIS_INVESTIGATION=false` 关闭。

优先级：环境变量 `AVELIS_*` > `.env` 文件 > 配置文件 > 内置默认值；口令也可以从文件读取（`password_file` / `AVELIS_*_FILE`）。启动时校验配置，出错会指出哪一项、怎么改。全部配置项见[配置参考](docs/configuration.md)。

## 开发

需要 uv、Python 3.12、Node.js 24、pnpm 11，以及已配置的 PostgreSQL 和 Valkey。先按开发指南配置本地环境，再从仓库根目录分别打开三个终端。

```bash
# 终端 1：后端 API，端口 8000
cd backend
uv sync --frozen
uv run python -m avelis.bootstrap migrate
uv run uvicorn avelis.api.app:app --port 8000

# 终端 2：后台 worker
cd backend
uv run python -m avelis.jobs

# 终端 3：前端，端口 5173，/api 代理到 8000
cd frontend
pnpm install --frozen-lockfile
pnpm dev
```

本地演示环境（StarRocks、MySQL、PostgreSQL、Valkey 与合成数据）、演示账号、单元测试与一条命令复现验收，见[开发指南](docs/development.md)。

## 文档

| 读者 | 文档 |
|---|---|
| 用户 | [界面导览](docs/product-tour.md) |
| 运维 | [部署指南](docs/deployment.md) · [Kubernetes 部署](docs/deploy-kubernetes.md) · [配置参考](docs/configuration.md) · [可观测性](docs/observability.md) |
| 集成 | [治理事件与 Webhook](docs/events.md) · [MCP 接入](docs/product-tour.md#mcp-接入) · [共享看板](docs/decisions/0025-shared-dashboards.md) |
| 开发者 | [开发指南](docs/development.md) · [架构与治理说明](docs/architecture.md) · [开发路线图](docs/roadmap.md) · [文档规范](docs/documentation-guide.md) |
| 设计决策 | [架构决策记录](docs/decisions/) |

完整索引见 [docs/README.md](docs/README.md)。

## 版本

版本号链接到正式发布说明。从 `main` 构建时也会包含尚未发布的改动，详情见[更新日志](CHANGELOG.md)。

| 系列 | 主题 | 版本 |
|---|---|---|
| 1.13 | 流式分析预览与选区下钻、独立操作回执、新账号首次改密、会话吊销持久化、四引擎联调 | [v1.13.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.13.0) |
| 1.12 | AG-UI 双向宿主协同、MCP Apps 跨宿主分发、26 组件单源 Catalog 与 SpecStream、两级按需 Skill 路由、5 平台 IM 卡片与统一 HTML 报告 | [v1.12.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.12.0) |
| 1.11 | 石墨·钴靛 v6 组件库、统一 AI 对话、23 组件受治理智能界面与三层数据治理中心 | [v1.11.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.11.0) |
| 1.10 | 销售与制造看板、筛选联动、按日下钻和变更追溯 | [v1.10.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.10.0) |
| 1.9 | 问数表达能力、Google A2UI、独立看板卡片与移动端改进 | [v1.9.1](https://github.com/shenhui027-arch/avelis/releases/tag/v1.9.1) · [v1.9.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.9.0) |
| 1.8 | 万表规模与多副本高可用 | [v1.8.3](https://github.com/shenhui027-arch/avelis/releases/tag/v1.8.3) · [v1.8.2](https://github.com/shenhui027-arch/avelis/releases/tag/v1.8.2) · [v1.8.1](https://github.com/shenhui027-arch/avelis/releases/tag/v1.8.1) · [v1.8.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.8.0) |
| 1.7 | 图表、表格与看板升级 | [v1.7.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.7.0) |
| 1.6 | 共享看板 | [v1.6.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.6.0) |
| 1.5 | 经验裁决与报告投递 | [v1.5.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.5.0) |
| 1.4 | MCP 双模式 | [v1.4.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.4.0) |
| 1.3 | 分析依据可查 | [v1.3.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.3.0) |
| 1.2 | TiDB、Trino、Spark SQL | [v1.2.2](https://github.com/shenhui027-arch/avelis/releases/tag/v1.2.2) · [v1.2.1](https://github.com/shenhui027-arch/avelis/releases/tag/v1.2.1) · [v1.2.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.2.0) |
| 1.1 | 安全与企业能力、血缘增强 | [v1.1.1](https://github.com/shenhui027-arch/avelis/releases/tag/v1.1.1) · [v1.1.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.1.0) |
| 1.0 | 首个公开版本及后续完善 | [v1.0.11](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.11) · [v1.0.10](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.10) · [v1.0.9](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.9) · [v1.0.8](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.8) · [v1.0.7](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.7) · [v1.0.6](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.6) · [v1.0.5](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.5) · [v1.0.4](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.4) · [v1.0.3](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.3) · [v1.0.2](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.2) · [v1.0.1](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.1) · [v1.0.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.0) |

## 路线图

M1–M5 已完成，覆盖认证安全、界面与无障碍、智能体、数据合规和高可用。v1.9.0 扩展了问数的时间分组、占比与派生指标能力，v1.9.1 加入 Google A2UI 和可独立编排的看板组件。v1.10.0 支持从变更集定位看板卡片，也能从问数结果按日下钻。v1.11.0 完成商业级设计系统与组件库升级、统一 AI 对话与全局助手抽屉、23 组件受治理智能界面和三层数据治理中心。v1.12.0 引入 AG-UI 双向宿主上下文与 6 个白名单前端工具、MCP Apps 跨宿主交互分发、单源 26 组件 Catalog 与 SpecStream 增量协议、两级按需 Skill 路由加载及 5 平台 IM 交互卡片编译器。v1.13.0 补齐流式预览、选区下钻和结果导出，并将操作回执与会话吊销记录写入元数据库。 [开发路线图](docs/roadmap.md)

- **更多引擎的外部 Catalog 与物化视图**：持续扩展跨引擎外部表与物化视图的元数据采集和血缘解析。

## 参与贡献

欢迎参与。请先阅读[贡献指南](CONTRIBUTING.md)并遵守[行为准则](CODE_OF_CONDUCT.md)。安全漏洞请按[安全策略](SECURITY.md)私下报告，不要开公开 issue。

## 许可

Avelis 采用 [Apache License 2.0](LICENSE) 开源许可。
