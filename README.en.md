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
[![version](https://img.shields.io/badge/version-v1.9.1-2EA44F?style=flat)](https://github.com/shenhui027-arch/avelis/releases/tag/v1.9.1)

[Features](#features) · [Screenshots](#screenshots) · [Databases](#supported-databases) · [Quick start](#quick-start) · [Docs](#documentation) · [Releases](#releases) · [Roadmap](#roadmap) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

</div>

Avelis answers business questions about your databases and shows where every number comes from. Each answer carries its source tables, metric definition, version and the permission it was checked against. When an upstream table or view changes, Avelis knows which metrics and answers are affected and blocks the affected metrics in the backend until someone reviews them.

![In-depth analysis in dark mode with a report, chart and evidence panel](docs/images/v1.9.1/en/analysis.png)

> [!NOTE]
> The latest release, **v1.9.1** (2026-12-10), integrates Google A2UI. The analysis assistant can use `show_ui` to present query results as charts, rankings and comparison cards. Ask and analysis answers link to the SQL, metric definition and access checks behind a result. The interface and documentation are available in English, Simplified Chinese and Traditional Chinese. [Release notes](https://github.com/shenhui027-arch/avelis/releases/tag/v1.9.1) · [Past releases](#releases)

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
- **Analysis agent.** Multi-step analysis of "why did this change, what is related, what should we do". Data is fetched only through governed queries, every number in the report is verified, and conclusions are labelled as fact, calculation, inference or recommendation; every piece of evidence shows where it came from and how it was found. The process is shown as a timeline of reasoning passages and tool calls; reports export to PDF, HTML or Markdown, and analyses can be scheduled.
- **Experience and arbitration.** Questions the model raises are confirmed with the user and stored as governed experience that later questions and analyses reuse. Experiences that repeat each other or disagree are merged, kept both with stated conditions, or reduced to one by a person; business-domain experience takes effect after another maintainer approves.
- **Skill marketplace.** Upload skill packages in the open [Agent Skills](https://agentskills.io) format; an admin reviews them before they are listed, and each user decides which ones to enable. Q&A and analysis pick relevant enabled skills automatically, or you can reference them explicitly with “+” or “/” in the input box. Scripts in a package are stored, never executed.

### Collaboration and integration

- **Shared dashboards.** Pin governed datasets from answers or analyses as chart, key-figure or table cards and arrange them freely on a 12-column canvas with version history. Share with users or business domains; every reader queries under their own permissions. Dashboards refresh on a schedule, and AI can build a whole dashboard from a goal.
- **MCP dual mode.** After OAuth authorization, AI tools such as Claude and Cursor can search assets, metrics and experience and run governed read-only queries, or delegate a whole analysis to Avelis, follow its progress, answer confirmations and retrieve the report.
- **Events and delivery.** Governance events such as metric publishing, collection failures, schema changes, dashboard refreshes and scheduled reports are pushed to webhook subscriptions, delivered concurrently per subscription with retries.
- **Pluggable models.** Configure DeepSeek, OpenAI, Anthropic, Qwen or any OpenAI-compatible endpoint in the UI and assign models per purpose, with cost tracking and quotas. Without a model, a rule-based demo model is used and labelled as such.

### Security and scale

- **Security and compliance.** OIDC single sign-on, two-factor auth and personal access tokens, with brute-force protection at sign-in; TLS for data sources, column masking and row-level security; audit logs that record origin and exports, with hash-chain verification; structured logs and Prometheus metrics.
- **10k-table scale and high availability.** Collection writes only changed assets, catalog search uses trigram indexes, and the history hash chain is sharded with streaming verification. Background jobs carry leases, several workers run concurrently and take over when a process exits, and analysis progress streams across replicas. A Kubernetes Helm chart is included, and skill packages can live in S3-compatible object storage.

## Screenshots

These screenshots use demo data.

The analysis assistant can call `show_ui` to compose charts, rankings, row comparisons, tables and KPI cards from an authorized dataset. Try asking “What share does each channel contribute? Show a pie chart and rank the channels.” You can change the chart, sort the ranking and select which rows to compare in the answer. If the source can be queried again, choose **Pin to dashboard** once to add each chart, ranking or table as its own card. Drag and resize each card or place it next to a card from another query. When you share the dashboard, each reader sees results allowed by their own permissions.

![Pie chart and ranking generated by show_ui in the analysis assistant (Simplified Chinese interface)](docs/images/show-ui-composition.jpg)

[Mobile view](docs/images/show-ui-mobile.jpg) · [Live model tool call](docs/images/show-ui-tool-call.jpg) · [Answer with query evidence](docs/images/v1.9.1/en/ask-answer.png)

### Shared dashboard

The regional sales example brings together a KPI, a daily trend, regional shares, a ranking, a comparison and a detailed table. Each card is independently configurable. Shared dashboards query data with the reader’s permissions. The dashboard API on `main` uses `presentation` to read and write components and their settings.

![Shared dashboard showing total sales, the daily trend, regional shares and ranking in the Simplified Chinese interface](docs/images/show-ui-dashboard.jpg)

[Regional comparison, sorted detail and sales distribution](docs/images/show-ui-dashboard-detail.jpg) · [Independent card editing](docs/images/show-ui-dashboard-edit.jpg)

| Metric catalog | Lineage graph |
|---|---|
| ![Metric details with its version, definition and catalog navigation](docs/images/v1.9.1/en/metric-detail.png) | ![Upstream and downstream data lineage](docs/images/v1.9.1/en/lineage.png) |
| **Business calendar** | **Workbench** |
| ![Business calendar with individual date selection and bulk entry](docs/images/v1.9.1/en/calendar.png) | ![Workbench showing collection, lineage and governance tasks](docs/images/v1.9.1/en/workbench.png) |

On mobile, see the [full time range](docs/images/analysis-time-mobile.jpg) and the [recovery action for an unavailable conversation](docs/images/conversation-recovery-mobile.jpg). The recovery screenshot is in Simplified Chinese.

More pages (Q&A home, analysis process, referencing skills, export, column lineage, metric catalog, skill marketplace, settings, sign-in page) are in the [product tour](docs/product-tour.en.md).

## Supported databases

Each database is an engine adapter. Versions are the ones Avelis has been tested against in the local demo environment.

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

Requirements: Docker Engine 24+ with Compose v2.24+ (or Docker Desktop).

```bash
git clone https://github.com/shenhui027-arch/avelis.git
cd avelis/deploy/docker
cp avelis.example.toml avelis.toml
```

Edit `avelis.toml` and fill in the three required values: `[security] secret`, `[database] password` and `[redis] password`. The initial administrator password can be left empty. Then start the stack:

```bash
docker compose up -d --build
docker compose ps
```

When `app` shows `healthy`, open `http://<server-ip>:8080`. If the initial password is unset or empty, sign in with the default `admin` / `123456`. A password change is not forced; change it in the UI after signing in. If an initial password was explicitly configured, sign in with it and change it when prompted.

The stack runs the app (API + web UI), a worker, PostgreSQL and Redis (Valkey), with data in Docker volumes. Next steps: add a data source under **设置 → 数据源** (Settings → Data sources) and configure a model under **设置 → 模型配置** (Settings → Models). For external databases, reverse proxy and HTTPS, running without Docker, upgrades and backups, see the [deployment guide](docs/deployment.en.md); for a multi-replica deployment on Kubernetes, see the [Helm chart guide](docs/deploy-kubernetes.md) (Simplified Chinese).

## Architecture

```mermaid
flowchart LR
  UI[Browser] -->|one port| APP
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
- **Frontend** (`frontend/`): React, Vite and TypeScript. It talks to the backend only through `/api`, with types generated from OpenAPI.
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

`[bootstrap] initial_admin_password` is optional. Leave it empty to use the default password `123456`, without a strength check or forced password change; change it in the UI after signing in. An explicitly supplied password must be 12–128 characters, must not contain the username, and must have at least 4 distinct characters; it must be changed on first sign-in. The default username is `admin`; use `initial_admin_username` to change it. If an enabled administrator already exists, initialization is skipped without changing any account.

Automatic migration and first-administrator initialization are enabled by default, even with no `[bootstrap]` section. MCP is also enabled by default, with **Settings → MCP access** ready to use. Without `AVELIS_PUBLIC_URL`, public addresses are derived from the current request's scheme, Host, and ASGI `root_path`. Behind a reverse proxy, configure `AVELIS_FORWARDED_ALLOW_IPS` correctly and preserve Host, or set `AVELIS_PUBLIC_URL` directly. Set `AVELIS_MCP_ENABLED=false` to disable MCP. Metadata graph evidence discovery and evidence interpretation for analysis are also enabled by default (still experimental); extra evidence is skipped when no model or metadata graph is available. Disable them individually with `AVELIS_ANALYSIS_RETRIEVAL=false` and `AVELIS_ANALYSIS_INVESTIGATION=false`.

Precedence: `AVELIS_*` environment variables > `.env` file > configuration file > built-in defaults. Passwords can also be read from files (`password_file` / `AVELIS_*_FILE`). The configuration is validated at startup and errors name the setting to fix. All settings are listed in the [configuration reference](docs/configuration.en.md).

## Development

```bash
# Backend: http://127.0.0.1:8000, API docs at /api/docs
cd backend
uv sync
uv run python -m avelis.bootstrap migrate
uv run uvicorn avelis.api.app:app --port 8000
uv run python -m avelis.jobs          # worker, in another terminal

# Frontend: http://127.0.0.1:5173, proxies /api to port 8000
cd frontend
pnpm install
pnpm dev
```

The [development guide](docs/development.en.md) covers the local demo environment (StarRocks, MySQL, PostgreSQL, Valkey and synthetic data), demo accounts, unit tests and the one-command acceptance run.

## Documentation

| For | Documents |
|---|---|
| Users | [Product tour](docs/product-tour.en.md) |
| Operators | [Deployment guide](docs/deployment.en.md) · [Kubernetes deployment](docs/deploy-kubernetes.md) (Simplified Chinese) · [Configuration reference](docs/configuration.en.md) · [Observability](docs/observability.en.md) |
| Integrators | [Governance events and webhooks](docs/events.en.md) · MCP access in the [product tour](docs/product-tour.en.md#mcp-access) |
| Developers | [Development guide](docs/development.en.md) · [Architecture overview](docs/architecture.en.md) · [Development roadmap](docs/roadmap.en.md) · [Documentation guide](docs/documentation-guide.en.md) |
| Design decisions | [Architecture decision records](docs/decisions/) |

The full index is in [docs/README.en.md](docs/README.en.md). Design decision records (ADRs) are in Simplified Chinese only.

## Releases

Select a version to read its release notes; every change is recorded in the [changelog](CHANGELOG.md).

| Series | Theme | Versions |
|---|---|---|
| 1.9 | Interactive analysis cards, answer evidence and mobile improvements | [v1.9.1](https://github.com/shenhui027-arch/avelis/releases/tag/v1.9.1) |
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

All five phases, M1–M5, are complete: authentication security, interface and accessibility, agent capabilities, and data compliance and observability shipped in v1.1.0; the analysis basis, MCP dual mode, experience arbitration and report delivery, shared dashboards and the chart upgrade shipped in v1.3–v1.7; 10k-table scale and multi-replica high availability shipped in v1.8.0. Richer Ask expressions (nested derived metrics, period-by-period comparisons by week, month and other grains, shares) shipped in v1.9.0. Planned next (without dates); see the [development roadmap](docs/roadmap.en.md) for scope and boundaries:

- **External catalogs and materialized views for more engines**: broader metadata collection and lineage for cross-engine external tables and materialized views.

## Contributing

Contributions are welcome. Please read the [contributing guide](CONTRIBUTING.md) and follow the [code of conduct](CODE_OF_CONDUCT.md). To report a security vulnerability, see the [security policy](SECURITY.md) instead of opening a public issue.

## License

Avelis is licensed under the [Apache License 2.0](LICENSE).
