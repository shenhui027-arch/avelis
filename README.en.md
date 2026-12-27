<div align="center">

<img src="frontend/public/favicon.svg" alt="" width="72" height="72">

# Avelis

English | [简体中文](README.md) | [繁體中文](README.zh-TW.md)

**Grounded data Q&A and analysis, built on lineage, governed metrics and change management.**

[![CI](https://github.com/shenhui027-arch/avelis/actions/workflows/ci.yml/badge.svg)](https://github.com/shenhui027-arch/avelis/actions/workflows/ci.yml)
[![license](https://img.shields.io/badge/license-Apache--2.0-0A7BBB?style=flat)](LICENSE)
[![backend](https://img.shields.io/badge/backend-Python%203.12%20%C2%B7%20FastAPI-3776AB?style=flat&logo=python&logoColor=white)](backend/pyproject.toml)
[![frontend](https://img.shields.io/badge/frontend-React%2019%20%C2%B7%20TypeScript-2F74C0?style=flat&logo=react&logoColor=white)](frontend/package.json)
[![agent](https://img.shields.io/badge/agent-LangGraph-1C3C3C?style=flat&logo=langchain&logoColor=white)](docs/architecture.en.md)
[![SQL](https://img.shields.io/badge/SQL-SQLGlot%20%C2%B7%2011%20engines-6E56CF?style=flat)](#supported-databases)
[![deploy](https://img.shields.io/badge/deploy-Docker%20%C2%B7%20Compose%20%C2%B7%20Helm-2496ED?style=flat&logo=docker&logoColor=white)](docs/deployment.en.md)
[![version](https://img.shields.io/badge/version-v1.13.0-2EA44F?style=flat)](https://github.com/shenhui027-arch/avelis/releases/tag/v1.13.0)

[Quick start](#quick-start) · [Features](#features) · [Screenshots](#screenshots) · [Databases](#supported-databases) · [Architecture](#architecture) · [Development](#development) · [Docs](#documentation) · [Releases](#releases) · [Roadmap](#roadmap)

</div>

Avelis answers business questions in natural language. Governed answers link to the source tables, SQL, metric version and access checks behind the query. The analysis assistant uses Google A2UI to display interactive results that can be pinned to a shared dashboard. When an upstream schema changes, Avelis traces the affected metrics and flags them for review.

![November sales dashboard with revenue, paid orders, shares for six regions and the daily trend](docs/images/en/sales.jpg)

> [!NOTE]
> **[v1.13.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.13.0)** · 2026-12-27
> Preview results as they arrive, drill into a chart selection, or export a result. New local accounts must change their password on first sign-in. Revocations now persist across cache outages. Read the [upgrade guide](docs/deployment.en.md#8-upgrade) before migrating. [Changelog](CHANGELOG.md)

## A note from the author

Avelis is open source under the [Apache License 2.0](LICENSE). You are welcome to use it in commercial products, modify it and build on it. There is no need to ask me and nothing to pay; just keep the copyright and license notices the license requires.

If it helps you, I don't want anything in return. If you would still like to say thanks, please consider donating a nutritious school lunch to children in rural or low-income areas, for example through Alipay's charity platform.

AI has let developers like us be among the first to taste the rewards of this wave of progress. I hope some of that good fortune can find another way to reach ordinary children who don't yet have access to AI.

## Features

### Governance foundation

- **Lineage from the database itself.** Collect metadata with a read-only account, identify objects by physical ID, and parse views, external tables and imported SQL / Python / Shell and dbt `manifest.json` into table- and column-level lineage. Fragments the parser cannot handle become model-suggested candidates that a person confirms.
- **Asset dossier.** One page per table showing upstream and downstream flow, the metrics built on it, recent questions, schema changes and column-level sources. Column notes are drafted by the model, confirmed by the owner, and flagged for re-confirmation when the source changes.
- **Governed metrics.** Metrics have versions, a publishing state machine, pre-publish checks, review and cross-domain approval. Join paths and grain are checked so joins cannot silently inflate totals.
- **Change management.** Upstream schema change → impact analysis → review. Changes are attributed to the database user who made them, and history is append-only, sealed in a hash chain, searchable and exportable.

### Q&A and analysis

- **Grounded Q&A.** A LangGraph agent understands the question and asks follow-ups. The model only submits a structured intent; SQL is generated deterministically from published metrics, validated, and run with a read-only account after checking that the source schema still matches. Each answer includes model-independent highlights, the model's reading and a choice of charts suited to the result. Avelis supports 29 chart and KPI views, including pie, donut and histogram charts. Answers also include a result table with conditional formatting and a totals row; “why” questions in the same box turn into a multi-step analysis.
- **Analysis agent.** Investigate why a metric changed and how it relates to other data. The agent prioritizes governed metrics and labels exploratory queries, which run with the current user’s permissions. Reports verify figures, link to evidence and record tool calls. Export a report as PDF, HTML or Markdown, or schedule the analysis.
- **Generative UI.** With `show_ui`, the model can select charts, rankings, row comparisons, tables or KPIs for an existing dataset. The official Google A2UI React renderer supports switching charts, sorting, comparing rows and inspecting evidence.
- **Experience and arbitration.** Questions the model raises are confirmed with the user and stored as governed experience that later questions and analyses reuse. Experiences that repeat each other or disagree are merged, kept both with stated conditions, or reduced to one by a person; business-domain experience takes effect after another maintainer approves.
- **Skill marketplace.** Upload skill packages in the open [Agent Skills](https://agentskills.io) format; an admin reviews them before they are listed, and each user decides which ones to enable. Q&A and analysis pick relevant enabled skills automatically, or you can reference them explicitly with “+” or “/” in the input box. Scripts in a package are stored, never executed.

### Collaboration and integration

- **Shared dashboards.** Start with a sales or manufacturing template and link cards by date and dimension value. Jump from a change set to affected cards or check the review status from a card. Pin query results that can be fetched again. Each component of a `show_ui` result becomes its own card, with independent settings, position and size. Mix cards from multiple queries, restore earlier versions, schedule refreshes or generate a dashboard with AI. Readers query shared data using their own permissions.
- **MCP dual mode.** After OAuth authorization, AI tools such as Claude and Cursor can search assets, metrics and experience and run governed read-only queries, or delegate a whole analysis to Avelis, follow its progress, answer confirmations and retrieve the report.
- **Events and delivery.** Governance events such as metric publishing, collection failures, schema changes, dashboard refreshes and scheduled reports are pushed to webhook subscriptions, delivered concurrently per subscription with retries.
- **Pluggable models.** Configure DeepSeek, OpenAI, Anthropic, Qwen or any OpenAI-compatible endpoint in the UI and assign models per purpose, with cost tracking and quotas. Without a model, a rule-based demo model is used and labelled as such.

### Security and scale

- **Security and compliance.** OIDC single sign-on, two-factor auth and personal access tokens, with brute-force protection at sign-in; TLS for data sources, column masking and row-level security; audit logs that record origin and exports, with hash-chain verification; structured logs and Prometheus metrics.
- **10k-table scale and high availability.** Collection writes only changed assets, catalog search uses trigram indexes, and the history hash chain is sharded with streaming verification. Background jobs carry leases, several workers run concurrently and take over when a process exits, and analysis progress streams across replicas. A Kubernetes Helm chart is included, and skill packages can live in S3-compatible object storage.

## Screenshots

These screenshots show Avelis v1.13.0 with demo data. The analysis examples replay saved queries and tool calls. [Explore all 38 views](docs/product-tour.en.md)

### From question to dashboard

**Which region accounted for the largest share of sales from December 1 to 3?** South led with CNY 150 of the CNY 365 total, or 41.1%. Open D1 in the [report](docs/images/en/analysis.png) to check the [query results](docs/images/en/analysis-dataset.png) for all three regions.

| Regional sales | Pinned results |
| --- | --- |
| ![Pie chart and ranking for South, East and North](docs/images/en/show-ui-composition.jpg) | ![Four dashboard cards showing shares, ranking, a comparison and individual rows](docs/images/en/show-ui-dashboard.jpg) |
| Compare the [daily trend](docs/images/en/ask-answer.png) or inspect the [arguments passed to `show_ui`](docs/images/en/show-ui-tool-call.jpg). | Pin the results as four cards, then [edit their layout](docs/images/en/show-ui-dashboard-edit.jpg) or [sort the table by revenue](docs/images/en/show-ui-dashboard-detail.jpg). |

### Operations and data governance

| Manufacturing | Linked sales charts |
| --- | --- |
| ![Output by production line, daily output and overall yield](docs/images/en/manufacturing.jpg) | ![Selecting East in the donut chart updates the revenue and trend cards](docs/images/en/dashboard.png) |
| Output reached its monthly low on November 21. Select a line to inspect its daily output. | Select East to see its revenue and trend. The table keeps all six regions in view for comparison. |
| **Metric definition** | **Column lineage** |
| ![Revenue version, source table, expression and time column](docs/images/en/metric-detail.png) | ![Table and column connections from orders to downstream views](docs/images/en/lineage.png) |
| Check how revenue is calculated and which dimensions you can use. | Trace the orders table to its [four final destinations](docs/images/en/lineage-trace.png). |
| **Business calendar** | **Home** |
| ![Weekend settings, a holiday picker and make-up working days](docs/images/en/calendar.png) | ![Home showing collection status, lineage, tasks and assigned metrics](docs/images/en/workbench.png) |
| Pick individual holidays or [enter dates in bulk](docs/images/en/settings-calendar.png). | Check the latest collection run and see which metrics need attention. |

**On mobile** · [Choose comparison periods](docs/images/en/analysis-time-mobile.jpg) · [Check shares and rankings](docs/images/en/show-ui-mobile.jpg) · [Start a new question when a conversation is unavailable](docs/images/en/conversation-recovery-mobile.jpg)

## Supported databases

The table lists source engine versions verified in the local demo environment. Avelis uses PostgreSQL for its own metadata database.

| Database | Tested version | Metadata | View lineage | Q&A queries | Pre-query schema check | DDL attribution |
|---|---|:---:|:---:|:---:|:---:|:---:|
| StarRocks | 3.5.14 + AuditLoader 4.2.2 | ✓ | ✓ | ✓ | ✓ | [✓ (live-verified 2026-11-01; audit table required)](docs/engines/starrocks.md#ddl-变更归因auditloader) |
| PostgreSQL | 18 | ✓ | ✓ | ✓ | ✓ | ✓ |
| ClickHouse | 26.8 | ✓ | ✓ | ✓ | ✓ | ✓ |
| SQL Server | 2022 | ✓ | ✓ | ✓ | ✓ | ✓ (live-verified 2026-11-01; default trace required) |
| Oracle | 23ai Free | ✓ | ✓ | ✓ | ✓ | ✓ (live-verified 2026-11-01; unified audit policy required) |
| Apache Doris | 4.1 | ✓ | ✓ | ✓ | ✓ | ✓ |
| Apache Hive | 4.1 + Tez | ✓ | ✓ | ✓ | ✓ | |
| MySQL | 8.4.10 | ✓ | ✓ | ✓ | ✓ | ✓ (live-verified 2026-11-01; audit table required) |
| TiDB | 8.5.4 | ✓ | ✓ | ✓ | ✓ | |
| Trino | 482 | ✓ | ✓ | ✓ | ✓ | |
| Spark SQL | 4.0.1 | ✓ | ✓ | ✓ | ✓ | |

Only engines supported by [SQLGlot](https://github.com/tobymao/sqlglot), or databases whose protocol and SQL are compatible with a supported engine, are added; see the [engine validation records](docs/engines/README.md) and [ADR 0004](docs/decisions/0004-engine-adapters.md) (Simplified Chinese).

<details>
<summary>Engine notes and validation limits</summary>

StarRocks also resolves external tables and JDBC catalogs to the MySQL tables behind them. MySQL supports column-level view lineage, read-only Q&A queries and pre-query schema checks. DDL attribution requires a bound audit table, such as `mysql.general_log` with table output enabled. Live testing confirmed that this log also records failed DDL, so its records are candidate evidence and must agree with collected schema changes. For both MySQL and StarRocks, leaving the audit table unbound produces `unsupported` attribution with a reason stating that no audit table is bound.

The DDL validation on 2026-11-01 has these limits: the SQL Server demo instance had a time zone offset of 0, so local-time conversion to UTC and daylight-saving transitions were not live-tested. Oracle used a custom unified audit policy covering CREATE / ALTER / DROP TABLE, CREATE / DROP VIEW, COMMENT, RENAME and TRUNCATE TABLE, with `AUDIT_VIEWER`; the `not_enabled` branch for no records and no policy was not live-tested. The StarRocks FE used UTC, so non-UTC conversion was not live-tested. Statements executed within the first few tens of seconds after AuditLoader installation may be absent from the audit table and remain unmatched.

TiDB borrows the MySQL dialect; its read-only transactions are a no-op, so read-only Ask relies on SQL validation and a read-only account, and DDL attribution is not supported yet because TiDB's DDL job records do not include the executing user. Hive has no read-only session, so read-only Ask relies on SQL validation and a query account with only SELECT; Avelis cancels Hive queries at the deadline. Spark SQL connects through Spark Thrift Server, and view definitions are completed with the current database at view creation. Each Trino data source maps to one catalog; tables referenced from other catalogs are recorded as uncollected sources.

</details>

## Quick start

Use Docker Engine 24+ with Compose v2.24+, or Docker Desktop. These commands use the default `main` branch. To install the latest stable release, run `git checkout v1.13.0` before copying the configuration.

```bash
git clone https://github.com/shenhui027-arch/avelis.git
cd avelis/deploy/docker
cp avelis.example.toml avelis.toml
```

Set `[security] secret`, `[database] password` and `[redis] password` in `avelis.toml`. For a deployment, set `[bootstrap] initial_admin_password`, then start the stack.

```bash
docker compose up -d --build
docker compose ps
```

When `app` shows `healthy`, open `http://localhost:8080` or substitute your server address. Sign in as `admin` with the initial password you chose and change it when prompted. For a local demo with a blank initial password, sign in as `admin` with `123456`, then change it in the UI.

The stack runs the app (API + web UI), a worker, PostgreSQL and Redis (Valkey), with data in Docker volumes. Next steps: add a data source under **设置 → 数据源** (Settings → Data sources) and configure a model under **设置 → 模型配置** (Settings → Models). For external databases, reverse proxy and HTTPS, running without Docker, upgrades and backups, see the [deployment guide](docs/deployment.en.md); for a multi-replica deployment on Kubernetes, see the [Helm chart guide](docs/deploy-kubernetes.md) (Simplified Chinese).

## Architecture

```mermaid
flowchart LR
  UI[Browser · React and A2UI] -->|one port| APP
  MCP[AI tools] -->|MCP · OAuth| APP
  subgraph Avelis
    APP[app × N: FastAPI /api and MCP<br/>+ React SPA]
    W[worker × N: collection, refresh, schedules]
  end
  APP --> PG[(PostgreSQL metadata DB)]
  W --> PG
  APP --> RD[(Redis / Valkey)]
  W --> RD
  APP -.->|skill packages, optional| S3[(S3-compatible object storage)]
  APP -->|read-only account| DB[(Governed databases)]
  W -->|collector account| DB
  APP -->|questions, metadata, results (can be turned off)| LLM[[Model provider]]
```

- **Backend** (`backend/`): Python 3.12, FastAPI, SQLAlchemy + Alembic, SQLGlot, LangGraph.
- **Frontend** (`frontend/`) uses React, Vite and TypeScript. It calls `/api` with types generated from OpenAPI. Google A2UI renders the results in the browser. Avelis handles queries, refreshes and permissions.
- **Dashboard contract.** Each card stores its component and settings in `presentation`. Migrations `0040` and `0041` convert saved layouts and split grouped cards. Migration `0042` fills in historical grid coordinates and converts saved AI dashboard drafts. [Shared dashboard architecture, in Simplified Chinese](docs/decisions/0025-shared-dashboards.md)
- **Storage**: PostgreSQL is the only supported metadata database. Redis is used for job wake-ups, caching, locks and token revocation. Skill packages are stored on a local volume by default, or in S3-compatible object storage.
- **Deployment**: in production the backend also serves the built frontend, so a single port is enough. The worker is a separate process from the same image, and both the app and the worker can run as multiple replicas.

See the [architecture overview](docs/architecture.en.md) and the [architecture decision records](docs/decisions/) (Simplified Chinese).

## Configuration

A deployment is configured by one commented TOML file, [`deploy/docker/avelis.example.toml`](deploy/docker/avelis.example.toml), copied to `avelis.toml`. Required values:

| Setting | Description |
|---|---|
| `[security] secret` | Master key (at least 16 characters). Encrypts data source passwords and model keys and signs sign-in tokens. Do not change it after going live. |
| `[database] password` | Password of the PostgreSQL metadata database. For an external database, also set host, port, name and user. |
| `[redis] password` | Redis password. |

`[bootstrap] initial_admin_password` is optional. Leave it empty to use the default password `123456`. All new local accounts require a password change at first sign-in. An explicitly supplied password must be 12–128 characters, must not contain the username, and must have at least 4 distinct characters. The default username is `admin`; use `initial_admin_username` to change it. If an enabled administrator already exists, initialization is skipped without changing any account.

Automatic migration and first-administrator initialization are enabled by default, even with no `[bootstrap]` section. MCP is also enabled by default, with **Settings → MCP access** ready to use. Without `AVELIS_PUBLIC_URL`, public addresses are derived from the current request's scheme, Host, and ASGI `root_path`. Behind a reverse proxy, configure `AVELIS_FORWARDED_ALLOW_IPS` correctly and preserve Host, or set `AVELIS_PUBLIC_URL` directly. Set `AVELIS_MCP_ENABLED=false` to disable MCP. Metadata graph evidence discovery and evidence interpretation for analysis are also enabled by default (still experimental); extra evidence is skipped when no model or metadata graph is available. Disable them individually with `AVELIS_ANALYSIS_RETRIEVAL=false` and `AVELIS_ANALYSIS_INVESTIGATION=false`.

Precedence: `AVELIS_*` environment variables > `.env` file > configuration file > built-in defaults. Passwords can also be read from files (`password_file` / `AVELIS_*_FILE`). The configuration is validated at startup and errors name the setting to fix. All settings are listed in the [configuration reference](docs/configuration.en.md).

## Development

Install uv, Python 3.12, Node.js 24 and pnpm 11, then configure PostgreSQL and Valkey as described in the development guide. Open three terminals from the repository root.

```bash
# Terminal 1: backend API on port 8000
cd backend
uv sync --frozen
uv run python -m avelis.bootstrap migrate
uv run uvicorn avelis.api.app:app --port 8000

# Terminal 2: background worker
cd backend
uv run python -m avelis.jobs

# Terminal 3: frontend on port 5173, proxies /api to port 8000
cd frontend
pnpm install --frozen-lockfile
pnpm dev
```

The [development guide](docs/development.en.md) covers the local demo environment (StarRocks, MySQL, PostgreSQL, Valkey and synthetic data), demo accounts, unit tests and the one-command acceptance run.

## Documentation

| For | Documents |
|---|---|
| Users | [Product tour](docs/product-tour.en.md) |
| Operators | [Deployment guide](docs/deployment.en.md) · [Kubernetes deployment](docs/deploy-kubernetes.md) (Simplified Chinese) · [Configuration reference](docs/configuration.en.md) · [Observability](docs/observability.en.md) |
| Integrators | [Governance events and webhooks](docs/events.en.md) · [MCP access](docs/product-tour.en.md#mcp-access) · [Shared dashboards, in Simplified Chinese](docs/decisions/0025-shared-dashboards.md) |
| Developers | [Development guide](docs/development.en.md) · [Architecture overview](docs/architecture.en.md) · [Development roadmap](docs/roadmap.en.md) · [Documentation guide](docs/documentation-guide.en.md) |
| Design decisions | [Architecture decision records](docs/decisions/) |

The full index is in [docs/README.en.md](docs/README.en.md). Design decision records (ADRs) are in Simplified Chinese only.

## Releases

Version links open the stable release notes. Builds from `main` also include unreleased changes listed in the [changelog](CHANGELOG.md).

| Series | Theme | Versions |
|---|---|---|
| 1.13 | Streaming previews, selection drill-down, separate action receipts, first-login password changes, persistent session revocations and four-engine integration tests | [v1.13.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.13.0) |
| 1.12 | AG-UI bidirectional host bridge, MCP Apps UI distribution, single-source 26-component Catalog with SpecStream, two-stage on-demand Skill routing, 5-platform IM cards and unified HTML report renderer | [v1.12.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.12.0) |
| 1.11 | Graphite Cobalt v6 UI library, unified AI chat, 23 governed Intelligent-UI components and three-layer governance center | [v1.11.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.11.0) |
| 1.10 | Sales and manufacturing dashboards, linked filters, daily drill-down and change tracking | [v1.10.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.10.0) |
| 1.9 | Richer queries, Google A2UI, independent dashboard cards and mobile improvements | [v1.9.1](https://github.com/shenhui027-arch/avelis/releases/tag/v1.9.1) · [v1.9.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.9.0) |
| 1.8 | 10k-table scale and multi-replica HA | [v1.8.3](https://github.com/shenhui027-arch/avelis/releases/tag/v1.8.3) · [v1.8.2](https://github.com/shenhui027-arch/avelis/releases/tag/v1.8.2) · [v1.8.1](https://github.com/shenhui027-arch/avelis/releases/tag/v1.8.1) · [v1.8.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.8.0) |
| 1.7 | Chart, table and dashboard upgrade | [v1.7.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.7.0) |
| 1.6 | Shared dashboards | [v1.6.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.6.0) |
| 1.5 | Experience arbitration and report delivery | [v1.5.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.5.0) |
| 1.4 | MCP dual mode | [v1.4.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.4.0) |
| 1.3 | Checkable analysis basis | [v1.3.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.3.0) |
| 1.2 | TiDB, Trino and Spark SQL | [v1.2.2](https://github.com/shenhui027-arch/avelis/releases/tag/v1.2.2) · [v1.2.1](https://github.com/shenhui027-arch/avelis/releases/tag/v1.2.1) · [v1.2.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.2.0) |
| 1.1 | Security, enterprise features and lineage | [v1.1.1](https://github.com/shenhui027-arch/avelis/releases/tag/v1.1.1) · [v1.1.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.1.0) |
| 1.0 | First public release and refinements | [v1.0.11](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.11) · [v1.0.10](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.10) · [v1.0.9](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.9) · [v1.0.8](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.8) · [v1.0.7](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.7) · [v1.0.6](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.6) · [v1.0.5](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.5) · [v1.0.4](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.4) · [v1.0.3](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.3) · [v1.0.2](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.2) · [v1.0.1](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.1) · [v1.0.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.0) |

## Roadmap

Phases M1–M5 covered authentication, accessibility, agent capabilities, data compliance and high availability. v1.9.0 expanded time grouping, shares and derived metrics. v1.9.1 added Google A2UI and independently editable dashboard cards. v1.10.0 links change sets to affected dashboard cards and adds daily drill-down to query results. v1.11.0 upgrades the design system and component library, unifies AI chat with a global assistant drawer, expands governed Intelligent-UI to 23 components, and introduces a three-layer data governance center. v1.12.0 adds AG-UI bidirectional host context and 6 allowlisted client tools, MCP Apps cross-host UI distribution, a single-source 26-component Catalog with SpecStream delta streaming, two-stage on-demand Skill routing, and a 5-platform IM interactive card compiler. Version 1.13.0 adds streaming previews, selection drill-down and result export. The metadata database now stores action receipts and session revocations. [Development roadmap](docs/roadmap.en.md)

- **External catalogs and materialized views for more engines**: broader metadata collection and lineage for cross-engine external tables and materialized views.

## Contributing

Contributions are welcome. Please read the [contributing guide](CONTRIBUTING.md) and follow the [code of conduct](CODE_OF_CONDUCT.md). To report a security vulnerability, see the [security policy](SECURITY.md) instead of opening a public issue.

## License

Avelis is licensed under the [Apache License 2.0](LICENSE).
