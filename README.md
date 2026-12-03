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
[![version](https://img.shields.io/badge/version-v1.8.1-2EA44F?style=flat)](https://github.com/shenhui027-arch/avelis/releases/tag/v1.8.1)

[功能亮点](#功能亮点) · [最近更新](#最近更新) · [截图](#截图) · [支持的数据库](#支持的数据库) · [快速开始](#快速开始) · [文档](#文档) · [路线图](#路线图) · [参与贡献](CONTRIBUTING.md) · [安全](SECURITY.md) · [更新日志](CHANGELOG.md)

</div>

Avelis 用自然语言回答关于业务数据的问题，并说清每个数从哪来：每个答案都带来源表、口径、版本和权限依据。上游表或视图变化后，Avelis 知道哪些口径和答案受影响，并由后端阻止受影响的口径继续被使用，直到有人复核。

![分析会话：结论优先的报告、原因排序、证据栏与模型栏](docs/images/analysis.png)

> [!NOTE]
> Avelis v1.3.0 已发布，变更见[更新日志](CHANGELOG.md)。界面与文档都提供简体中文、繁体中文与英文。

## 写在前面

Avelis 以 [Apache License 2.0](LICENSE) 开源。你可以放心地把它用在商业项目里，也可以随意修改、二次开发，不用问我，也不用付费，只需按协议保留版权和许可声明。

如果它真的帮到了你，我不需要任何回报。要是你想表达一点谢意，可以在支付宝公益里，为山区和困难家庭的孩子捐一份营养午餐。

AI 让我们这些开发者先尝到了技术进步的甜头。我希望这份红利能换一种方式，传到那些还接触不到 AI 的普通孩子身边。

## 功能亮点

- **血缘来自数据库本身**：用只读账号采集元数据，按物理 ID 识别同一对象；解析视图、外部表与导入的 SQL / Python / Shell 代码与 dbt `manifest.json`，得到表级与字段级血缘；解析不了的片段由模型提出候选，人工确认。
- **资产档案**：每张表一页，集中展示上下游流向、在用口径、近期提问、结构变化与字段级来源；字段的加工说明由模型起草、负责人确认，来源变化后自动标记为待重新确认。
- **口径治理**：指标与版本状态机、发布检查、复核与跨域批准；关联路径与粒度校验，防止关联放大。
- **变更管理**：上游结构变化 → 影响分析 → 复核；变更归因到执行它的数据库用户；历史只追加并封入哈希链，可检索、可导出。
- **有依据的问数**：LangGraph 智能体理解问题并多轮追问；模型只提交结构化意图，SQL 由已发布口径确定性生成、校验，执行前核对来源结构，再用只读账号执行。回答附带不依赖模型的要点（合计、变化、最高最低、集中度）与模型解读，自动出图并可切换 23 种图（含面积、柱线双轴、帕累托、瀑布、热力、散点、百分比堆叠、漏斗、矩形树图、桑基图、哑铃图、雷达图、仪表盘、日历热力图），图表随卡片大小自适应，结果表格带单元格条形、涨跌标记与合计行；问“为什么”时同一入口转为多步分析。
- **分析智能体**：多步分析“为什么变了、什么关系、该怎么做”；取数只走受治理查询，报告中的数字逐个核验，结论分事实、计算、推断、建议；报告可导出 PDF / HTML / Markdown，分析可保存为定时任务。分析过程按时间线逐条展示推理与工具调用，运行中实时显示模型的推理文字。
- **对话确认与经验学习**：模型发现的疑问与用户确认，沉淀为受治理的经验，供后续问数与分析使用。
- **技能市场**：按公开的 [Agent Skills](https://agentskills.io) 规范上传技能包，管理员审核后上架，每个用户自行启用；问数与分析按问题自动选用已启用的技能，也可以在输入框用“+”或“/”显式引用。技能包里的脚本只保存，不执行。
- **模型可替换**：在页面配置 DeepSeek、OpenAI、Anthropic、通义千问或任意 OpenAI 兼容接口，按用途指定模型；未配置时使用规则匹配的演示模型，并在答案中标明。
- **安全与合规**：OIDC 单点登录、双因素认证与个人访问令牌，登录防暴力破解；数据源 TLS、字段脱敏与行级权限；审计日志记录来源与导出并可验真哈希链；结构化日志与 Prometheus 指标。

## 最近更新

| 版本 | 新增 |
|---|---|
| **v1.8.1** | 修复：采集接管遇锁不再直接失败；MCP 委派可用请求键重试而不重复分析；业务域“各自保留”两条都批准后才一起生效；看板刷新绑定内容版本，探索卡片不再读到刷新前的旧缓存；两层树图导出画出全部子项 |
| **v1.8.0** | 万表规模与多副本高可用：历史哈希链分为 16 个分片，核验与保留期清理改为流式、分批执行；采集只写有变化的资产，校验码与身份映射只重算受影响的部分，目录检索走 trigram 索引；后台作业带租约，worker 多槽执行，进程退出后由其他 worker 接管；分析进度跨副本实时推送；技能包可存放在 S3 兼容对象存储；新增系统状态页与 Kubernetes Helm Chart |
| **v1.7.0** | 图表、表格与看板升级：新增百分比堆叠、堆叠面积、漏斗、矩形树图、桑基图、哑铃图、雷达图、仪表盘、日历热力图与带走势的关键数字，图表随卡片尺寸自适应，结果表格加条件格式与合计行；看板画布四边缩放、栏位参考线与版面组件；AI 按目标生成看板并直接保存、按计划刷新；探索查询可固定为卡片，每位读者以本人权限重放；刷新设最小间隔，打开着的看板自动更新 |
| **v1.6.0** | 共享看板：问数回答或分析中受治理的数据集可固定为看板卡片（图表、关键数字、表格、文字），在 12 栏画布上拖动、调整大小自由排版，版本历史与恢复、复制；分享给用户或业务域，每位读者按自己的权限取数，看不到口径的卡片只显示占位；按计划或手动刷新，刷新完成事件可投递到通知订阅；MCP 新增看板工具 |
| **v1.5.0** | 经验重复与冲突裁决：经验库找出重复或说法不同的经验，由人合并、各自保留并写明适用条件、保留一条或不处理，业务域经验的裁决经另一位维护人批准后生效；经验新增适用条件，分析召回时一并提供给模型；定时报告投递：定时任务可选择管理员开放的通知订阅，运行完成、失败或暂停时投递只含状态与链接的报告就绪事件，站内通知不再包含报告摘要 |
| **v1.4.0** | MCP 双模式：外部 AI 工具可检索资产、标准查询与业务经验，并在治理校验下执行只读探索查询（上下文模式），或把整次分析交给 Avelis、查询进度、回答确认并取回报告（委派模式）；管理员可分别开关两种模式；修复探索查询在 PostgreSQL 以外的数据源上带 `IS NOT NULL` 被拒 |
| **v1.3.0** | 分析依据可查：确认分析依据时可查看每项引用的表或口径、所在数据源与找到它的方式；分析过程记录装配进上下文的内容，查询步骤直接显示返回行数与是否截断；标准查询支持 CSV 批量导入为草稿、复核后上架；修复回答澄清后分析依据未等待确认 |
| **v1.2.2** | 修复：模型提交的报告参数格式有误、自动修复把结构拆错时，不再接受修坏的结果（此前问数报告标题可能被截断），改为回传出错位置并让模型重新提交 |
| **v1.2.1** | 修复：Trino 视图按建视图时的默认模式解析未写模式的表，确定不了时不解析并给出警告；Trino 带连字符等字符的表名可通过执行前核对；TiDB 采集检查内存上限策略；“加入采集范围并采集”范围与任务同一事务提交；血缘表格“选中路径”只列实际走过的字段关系；徽章预览保证每种至少一条。部署指南新增离线升级的镜像检查 |
| **v1.2.0** | 新增 TiDB、Trino、Spark SQL 数据源（采集元数据、视图列级血缘、只读问数与执行前核对），Hive 支持只读问数与探索查询；问数与探索查询统一拒绝读写服务器文件或执行代码的写法；免口令认证的数据源查询账号可不填；没有已发布口径时问数可直接探索查询 |
| **v1.1.1** | 血缘增强：连线按计算、聚合、过滤、关联键、分组显示类型徽章；导入血缘支持 dbt `manifest.json`，未匹配的来源表可一键加入采集范围；新增血缘体检（规则检查与 AI 复核）。采集与测试连接失败时先显示翻译后的说明，再附驱动原文 |
| **v1.1.0** | 安全与企业能力：Cookie 登录、OIDC 单点登录、双因素认证、个人访问令牌、防暴力破解与重新设计的登录页；问数与分析支持多个模型提供方、实时推送、费用统计与配额，新增已核验查询库与业务域共享经验；数据源 TLS、字段脱敏、行级权限、审计验真与 Prometheus 指标；血缘页新增追溯工具条（方向、深度、只看两端）与表格视图（导出 CSV）|
| **v1.0.11** | 技能市场：按 Agent Skills 规范上传技能包，管理员审核上架，个人自行启用；取数问答与归因分析自动选用技能，输入框可用“+”或“/”引用。分析过程改为逐条时间线：运行中显示转圈与实时推理文字，每段推理、每次工具调用都可单独展开 |
| **v1.0.10** | 界面审计修复：深色主题对比度、窄屏布局与可访问性；分页条与折叠面板统一为同一套组件；改写按钮统一为“编辑”，新建与添加按对象区分；加载与出错状态补齐重试 |
| **v1.0.9** | 界面表达调整：资产档案页的标题、按钮与说明状态改为书面表达，复制表名改为表名后的图标；工作台“最近变更”拆为独立卡片；模型上下文窗口可带 k、M 单位填写；全站空状态与分析报告文案统一 |
| **v1.0.8** | 资产档案页：每张表一页，集中展示上下游流向、在用口径、近期提问、结构变化、字段来源与产出方式；字段说明由模型起草、负责人确认。问数回答新增要点与模型解读，问数入口统一到分析页；新增面积、柱线双轴、帕累托、瀑布、热力、散点六种图表。设计系统 v5 与新登录页；“指纹”更名为“校验码”，数据库引擎显示全称 |
| **v1.0.7** | 登录页修正：页头与主体收进居中的内容宽度，宽屏上标题、产品示意与登录卡成为一组，不再被拉到屏幕两端 |
| **v1.0.6** | 界面重新设计：柔光工作台（浅色为主、深色同等），去掉渐变、辉光与冗余说明文字，补充说明收进 ⓘ 提示；引入 Motion，选中块滑动、页面切换与浮层开合有过渡；问数首页与工作台重新排版；字体随镜像打包，运行期不再下载 |
| **v1.0.5** | 筛选取值对齐：用户说的“华东区”这类取值，确定性地对到维度成员或业务维表（别名由业务方在自己的维表里维护、经关联路径登记），对不上时追问候选、可直接点选；资产搜索支持组合关键词与加载更多；修复并发投递在轮尾误计重试 |
| **v1.0.4** | 用对话改图：续问里说“画成饼图”“标出最高点”“突出华东”即可改图，不重新取数；图上标注极值点、平均线与高亮，导出同步；Webhook 并发投递，发件箱按保留期清理；资产选择与目录检索按需查询，大目录不再整表加载 |
| **v1.0.3** | 图表能力升级：问数回答自动出图（趋势、排名、构成、对比、指标卡、分图），可切换候选图与表格、下载 PNG；分析报告正文插图，PDF / HTML 导出按同一份图表规格绘图；数值按量纲显示（百分比、万 / 亿、单位）；模型可通过 chart 工具选图并给出结论式图题 |
| **v1.0.2** | MCP 服务：Claude、Cursor 等 AI 工具经 OAuth 授权后，按受治理的口径与血缘查数；治理事件与 Webhook：口径发布、采集失败、结构变化等 14 种事件推送到订阅地址；口径与 Apache Ossie 语义模型双向互通；口径语义提示（适用说明、同义词、示例问法）；部署开箱即用，默认管理员 admin / 123456，登录页可直接改密 |
| **v1.0.1** | MySQL 完整引擎（视图列级血缘、只读问数）；MySQL、SQL Server、Oracle、StarRocks 的 DDL 变更归因到数据库用户 |
| **v1.0.0** | 首个公开版本：元数据采集与列级血缘、口径治理与变更管理、有依据的智能问数、分析智能体 |

完整变更见[更新日志](CHANGELOG.md)，下载见 [Releases](https://github.com/shenhui027-arch/avelis/releases)。

## 截图

| 数据集主视图 | 工作台 |
|---|---|
| ![数据集在主区域打开：图表、明细、换时间重跑](docs/images/analysis-dataset.png) | ![工作台：采集、血缘、变更、口径、问数概况](docs/images/workbench.png) |
| **血缘** | **目录** |
| ![血缘：选中表与检查器](docs/images/lineage.png) | ![指标详情：版本、表达式、维度与发布检查](docs/images/catalog.png) |
| **问数回答** | **深色主题** |
| ![问数回答：确定性要点、模型解读与热力图](docs/images/ask-answer.png) | ![深色主题的分析会话](docs/images/analysis-dark.png) |
| **资产档案** | **字段血缘** |
| ![资产档案：从哪些表来、这张表、被谁用，以及活跃口径、近期提问、结构变化](docs/images/asset-dossier.png) | ![每个字段的来源、加工类型与一句说明，模型起草、负责人确认，表达式收起](docs/images/asset-dossier-fields.png) |
| **技能市场** | **分析过程** |
| ![技能市场：技能卡片、启用开关与上传入口](docs/images/skills.png) | ![分析过程时间线：每段推理、每次工具调用各占一行，可单独展开](docs/images/analysis-process.png) |

更多页面（问数首页、引用技能、报告的“待查明”、导出、个人经验、设置、登录页）见[界面导览](docs/product-tour.md)。

## 支持的数据库

每种数据库是一个引擎适配器。版本是本地演示环境中实际测试过的版本。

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

StarRocks 还能把外部表与 JDBC Catalog 追溯到背后的 MySQL 表。MySQL 支持视图列级血缘、只读问数与执行前核对；变更归因需绑定 DDL 审计表，例如已开启表输出的 `mysql.general_log`。实测该日志也记录执行失败的 DDL，只作候选证据，需与采集到的结构变化相互印证。MySQL 与 StarRocks 未绑定审计表时，归因状态均为 `unsupported`，原因明确提示“未绑定审计表”。

2026-11-01 的 DDL 实机验证仍有边界：SQL Server 演示实例时区偏移为 0，本地时间换 UTC 与跨夏令时未实机验证；Oracle 使用自建统一审计策略（CREATE / ALTER / DROP TABLE、CREATE / DROP VIEW、COMMENT、RENAME、TRUNCATE TABLE）与 `AUDIT_VIEWER`，无记录且无策略的 `not_enabled` 分支未实机验证；StarRocks FE 时区为 UTC，非 UTC 换算未实机验证，AuditLoader 刚安装后的几十秒内可能未记录语句，此时归因为未匹配。TiDB 借用 MySQL 方言；TiDB 的只读事务只有空实现，问数的只读依赖 SQL 校验与只读账号；DDL 作业记录不含执行用户，暂不支持变更归因。Hive 没有只读会话，问数的只读依赖 SQL 校验与只有 SELECT 权限的查询账号；超时由 Avelis 到期取消。Spark SQL 经 Spark Thrift Server 接入，视图定义按建视图时的当前库补全库名。Trino 一个数据源对应一个 Catalog，跨 Catalog 引用的表记为未采集来源。只接入 [SQLGlot](https://github.com/tobymao/sqlglot) 支持的引擎，或协议与 SQL 兼容已支持引擎的数据库，详情见[引擎核验记录](docs/engines/README.md)与 [ADR 0004](docs/decisions/0004-engine-adapters.md)。

## 快速开始

前置条件：Docker Engine 24+ 与 Compose v2.24+（或 Docker Desktop）。

```bash
git clone https://github.com/shenhui027-arch/avelis.git
cd avelis/deploy/docker
cp avelis.example.toml avelis.toml
```

编辑 `avelis.toml`，填写三个必填项：`[security] secret`、`[database] password`、`[redis] password`。初始管理员口令可留空。然后启动：

```bash
docker compose up -d --build
docker compose ps
```

等 `app` 显示 `healthy` 后，浏览器打开 `http://<服务器 IP>:8080`。初始口令未配置或留空时，用默认 `admin` / `123456` 登录，不强制改密，请登录后在界面修改口令；显式配置了初始口令时，用该口令登录并按提示改密。

这套编排包含应用（接口 + 前端）、worker、PostgreSQL 与 Redis（Valkey），数据保存在 Docker 数据卷。接下来在 **设置 → 数据源** 添加数据源，在 **设置 → 模型配置** 配置模型。使用外部数据库、反向代理与 HTTPS、不用 Docker 部署、升级与备份，见[部署指南](docs/deployment.md)。

## 架构

```mermaid
flowchart LR
  UI[浏览器] -->|同一端口| APP
  subgraph Avelis
    APP[app：FastAPI 接口 /api<br/>+ 前端 React SPA]
    W[worker：采集、定时任务]
  end
  APP --> PG[(PostgreSQL 元数据库)]
  W --> PG
  APP --> RD[(Redis / Valkey)]
  W --> RD
  APP -->|只读账号| DB[(被治理的数据库)]
  W -->|采集账号| DB
  APP -->|问题、元数据与查询结果（可关闭）| LLM[[模型服务]]
```

- **后端** `backend/`：Python 3.12、FastAPI、SQLAlchemy + Alembic、SQLGlot、LangGraph。
- **前端** `frontend/`：React、Vite、TypeScript，只通过 `/api` 访问后端，类型由 OpenAPI 生成。
- **存储**：元数据库只支持 PostgreSQL；Redis 用于任务唤醒、缓存、锁与令牌吊销。
- **部署**：生产模式下后端同时托管构建好的前端，一个端口即可访问；worker 用同一镜像的独立进程运行。

详见[架构与治理说明](docs/architecture.md)与[架构决策记录](docs/decisions/)。

## 配置

部署使用一份带中文注释的 TOML 配置文件 [`deploy/docker/avelis.example.toml`](deploy/docker/avelis.example.toml)（复制为 `avelis.toml`）。必填项：

| 配置 | 说明 |
|---|---|
| `[security] secret` | 主密钥（至少 16 个字符），加密数据源口令与模型密钥、签发登录令牌；上线后不要更换 |
| `[database] password` | PostgreSQL 元数据库口令；使用外部库时同时填 host、port、name、user |
| `[redis] password` | Redis 口令 |

`[bootstrap] initial_admin_password` 可选，留空使用默认口令 `123456`，不校验强度、不强制改密，请登录后在界面修改。显式填写时须为 12–128 个字符、不包含用户名、至少 4 种不同字符，首次登录强制改密。用户名默认 `admin`，可通过 `initial_admin_username` 修改；已有启用的管理员时跳过，不修改已有账号。

自动迁移与首个管理员初始化默认开启，即使未写 `[bootstrap]` 段也会执行。MCP 同样默认开启，可直接使用 **设置 → MCP 接入**；未配置 `AVELIS_PUBLIC_URL` 时按本次请求的 scheme、Host 与 ASGI `root_path` 推导对外地址。反向代理后请正确设置 `AVELIS_FORWARDED_ALLOW_IPS` 并保留 Host，或直接配置 `AVELIS_PUBLIC_URL`；不需要 MCP 时可设 `AVELIS_MCP_ENABLED=false`。分析的元数据图证据发现与证据解释也默认开启（仍属实验特性），没有模型或元数据图时跳过额外证据；可分别用 `AVELIS_ANALYSIS_RETRIEVAL=false`、`AVELIS_ANALYSIS_INVESTIGATION=false` 关闭。

优先级：环境变量 `AVELIS_*` > `.env` 文件 > 配置文件 > 内置默认值；口令也可以从文件读取（`password_file` / `AVELIS_*_FILE`）。启动时校验配置，出错会指出哪一项、怎么改。全部配置项见[配置参考](docs/configuration.md)。

## 开发

```bash
# 后端：http://127.0.0.1:8000，接口文档 /api/docs
cd backend
uv sync
uv run python -m avelis.bootstrap migrate
uv run uvicorn avelis.api.app:app --port 8000
uv run python -m avelis.jobs          # worker，另开一个终端

# 前端：http://127.0.0.1:5173，/api 代理到 8000
cd frontend
pnpm install
pnpm dev
```

本地演示环境（StarRocks、MySQL、PostgreSQL、Valkey 与合成数据）、演示账号、单元测试与一条命令复现验收，见[开发指南](docs/development.md)。

## 文档

| 读者 | 文档 |
|---|---|
| 用户 | [界面导览](docs/product-tour.md) |
| 运维 | [部署指南](docs/deployment.md) · [配置参考](docs/configuration.md) |
| 开发者 | [开发指南](docs/development.md) · [架构与治理说明](docs/architecture.md) · [开发路线图](docs/roadmap.md) · [文档规范](docs/documentation-guide.md) |
| 设计决策 | [架构决策记录](docs/decisions/) |

完整索引见 [docs/README.md](docs/README.md)。

## 路线图

认证安全、界面与无障碍、智能体能力、数据合规与可观测性四个阶段已随 v1.1.0 发布。接下来计划的方向（不承诺日期），详情与边界约束见[开发路线图](docs/roadmap.md)：

- **M5 前的产品阶段**（按顺序）：v1.3 证据发现与冷启动（依据链路、历史 SQL 批量导入已核验查询库、复杂试点数仓上的一轮评测）→ v1.4 MCP 双模式（上下文检索与受治理只读查询、整次分析委派）→ v1.5 经验去重与冲突裁决、定时报告经通用 Webhook 投递 → v1.6 共享看板（卡片、分享、复制、版本与定时刷新）。
- **大规模扩展与高可用（M5，最后）**：分片哈希链与流式清理、万表级增量采集与全文索引、多副本并发 worker 与跨副本 SSE、对象存储与 Helm 部署。
- **持续方向**：更多引擎的外部 Catalog 与物化视图；问数表达能力（派生指标嵌套、按周 / 月时间粒度、占比）。

版本变化见[更新日志](CHANGELOG.md)。

## 参与贡献

欢迎参与。请先阅读[贡献指南](CONTRIBUTING.md)并遵守[行为准则](CODE_OF_CONDUCT.md)。安全漏洞请按[安全策略](SECURITY.md)私下报告，不要开公开 issue。

## 许可

Avelis 采用 [Apache License 2.0](LICENSE) 开源许可。
