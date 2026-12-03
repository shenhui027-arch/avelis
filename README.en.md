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
[![version](https://img.shields.io/badge/version-v1.8.1-2EA44F?style=flat)](https://github.com/shenhui027-arch/avelis/releases/tag/v1.8.1)

[Highlights](#highlights) · [What's new](#whats-new) · [Screenshots](#screenshots) · [Databases](#supported-databases) · [Quick start](#quick-start) · [Docs](#documentation) · [Roadmap](#roadmap) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md)

</div>

Avelis answers business questions about your databases and shows where every number comes from. Each answer carries its source tables, metric definition, version and the permission it was checked against. When an upstream table or view changes, Avelis knows which metrics and answers are affected and blocks the affected metrics in the backend until someone reviews them.

![Analysis session: conclusion-first report, ranked causes, evidence panel and model bar](docs/images/en/analysis.png)

> [!NOTE]
> Avelis v1.3.0 is released; see the [changelog](CHANGELOG.md). The user interface and the documentation are available in English, Simplified Chinese and Traditional Chinese.

## A note from the author

Avelis is open source under the [Apache License 2.0](LICENSE). You are welcome to use it in commercial products, modify it and build on it. There is no need to ask me and nothing to pay; just keep the copyright and license notices the license requires.

If it helps you, I don't want anything in return. If you would still like to say thanks, please consider donating a nutritious school lunch to children in rural or low-income areas, for example through Alipay's charity platform.

AI has let developers like us be among the first to taste the rewards of this wave of progress. I hope some of that good fortune can find another way to reach ordinary children who don't yet have access to AI.

## Highlights

- **Lineage from the database itself.** Collect metadata with a read-only account, identify objects by physical ID, and parse views, external tables and imported SQL / Python / Shell and dbt `manifest.json` into table- and column-level lineage. Fragments the parser cannot handle become model-suggested candidates that a person confirms.
- **Asset dossier.** One page per table showing upstream and downstream flow, the metrics built on it, recent questions, schema changes and column-level sources. Column notes are drafted by the model, confirmed by the owner, and flagged for re-confirmation when the source changes.
- **Governed metrics.** Metrics have versions, a publishing state machine, pre-publish checks, review and cross-domain approval. Join paths and grain are checked so joins cannot silently inflate totals.
- **Change management.** Upstream schema change → impact analysis → review. Changes are attributed to the database user who made them, and history is append-only, sealed in a hash chain, searchable and exportable.
- **Grounded Q&A.** A LangGraph agent understands the question and asks follow-ups. The model only submits a structured intent; SQL is generated deterministically from published metrics, validated, and run with a read-only account after checking that the source schema still matches. Each answer carries model-independent highlights (total, change, highest and lowest, concentration) and the model's reading, gets a chart you can switch among 23 kinds (including area, bar + line, Pareto, waterfall, heatmap, scatter, 100% stacked, funnel, treemap, Sankey, dumbbell, radar, gauge and calendar heatmap) that adapts to card size, and a result table with in-cell bars, up/down markers and a totals row; “why” questions in the same box turn into a multi-step analysis.
- **Analysis agent.** Multi-step analysis of "why did this change, what is related, what should we do". Data is fetched only through governed queries, every number in the report is verified, and conclusions are labelled as fact, calculation, inference or recommendation. Reports export to PDF, HTML or Markdown; analyses can be scheduled. The analysis process is shown as a timeline of reasoning passages and tool calls, with the model's reasoning text streaming in while it runs.
- **Learns from confirmation.** Questions the model raises are confirmed with the user and stored as governed experience that later questions and analyses reuse.
- **Skill marketplace.** Upload skill packages in the open [Agent Skills](https://agentskills.io) format; an admin reviews them before they are listed, and each user decides which ones to enable. Q&A and analysis pick relevant enabled skills automatically, or you can reference them explicitly with “+” or “/” in the input box. Scripts in a package are stored, never executed.
- **Pluggable models.** Configure DeepSeek, OpenAI, Anthropic, Qwen or any OpenAI-compatible endpoint in the UI and assign models per purpose. Without a model, a rule-based demo model is used and labelled as such.
- **Security and compliance.** OIDC single sign-on, two-factor auth and personal access tokens, with brute-force protection at sign-in; TLS for data sources, column masking and row-level security; audit logs that record origin and exports, with hash-chain verification; structured logs and Prometheus metrics.

## What's new

| Version | Added |
|---|---|
| **v1.8.1** | Fixes: collection takeovers wait for the lock instead of failing; MCP delegation retries with a request key no longer start a second analysis; domain keep-both results take effect only when both are approved; dashboard refreshes are tied to the saved version and exploration cards no longer serve pre-refresh cache; two-level treemap exports show every child |
| **v1.8.0** | 10k-table scale and multi-replica HA: the history hash chain is split into 16 shards, with streaming verification and batched retention purges; collection writes only changed assets, recomputes fingerprints and identity links only where affected, and catalog search uses trigram indexes; background jobs carry leases, workers run several slots and another worker takes over when a process exits; analysis progress streams across replicas; skill packages can live in S3-compatible object storage; adds a system status page and a Kubernetes Helm chart |
| **v1.7.0** | Chart, table and dashboard upgrade: percent-stacked bars, stacked areas, funnels, treemaps, Sankey, dumbbell, radar, gauge, calendar heatmaps and key figures with trends, charts that adapt to card size, and result tables with conditional formatting and totals; dashboard canvas with edge resizing, column guides and layout blocks; AI generates a dashboard from a goal, saves it directly and refreshes it on schedule; exploratory queries can be pinned as cards that rerun under each reader's own permissions; a minimum refresh interval and live-updating open dashboards |
| **v1.6.0** | Shared dashboards: pin answers or governed analysis datasets as dashboard cards (chart, key figures, table, text) on a 12-column canvas where cards are dragged and resized freely, with version history, restore and copy; share with users or business domains while every reader queries under their own permissions and sees only a placeholder for definitions they cannot access; scheduled or manual refresh with a refresh-finished event for notification subscriptions; new MCP dashboard tools |
| **v1.5.0** | Experience duplicate and conflict arbitration: the experience library finds experiences that repeat each other or disagree, and a person merges them, keeps both with conditions, keeps one or dismisses the pair; arbitration on business-domain experiences takes effect after another maintainer approves; experiences gain an optional condition that analysis passes to the model. Scheduled report delivery: scheduled tasks can choose notification subscriptions opened by administrators and deliver a report-ready event with only status and a link when a run finishes, fails or pauses; in-app notifications no longer include the report summary |
| **v1.4.0** | MCP dual mode: AI tools can search assets, verified queries and business experiences and run governed read-only exploration queries (context mode), or hand a whole analysis to Avelis, poll its progress, answer confirmations and retrieve the report (delegation mode); administrators can switch each mode on or off; fix: exploration queries with `IS NOT NULL` were rejected on data sources other than PostgreSQL |
| **v1.3.0** | Checkable analysis basis: when confirming the analysis basis you can see, for each item, the referenced tables or metric definitions, their data source and how they were found; the analysis process records what was assembled into the context, and query steps show the number of returned rows and whether results were truncated; verified queries can be bulk-imported from CSV as drafts and published after review; fix: after a clarification was answered, the analysis basis no longer skipped confirmation |
| **v1.2.2** | Fix: when the model submits malformed report arguments and automatic repair breaks their structure, the broken result is no longer accepted (previously the Ask report title could be truncated); the error position is returned and the model resubmits |
| **v1.2.1** | Fixes: Trino views resolve tables without a schema against the default schema at view creation, and are left unparsed with a warning when it cannot be determined; Trino table names with hyphens and similar characters pass pre-execution checks; TiDB collection checks the memory-limit policy; "Add to collection scope and collect" commits the scope and the job in one transaction; the lineage table's selected path lists only traversed column relations; badge previews show at least one line per badge. The deployment guide adds image checks for offline upgrades |
| **v1.2.0** | New TiDB, Trino and Spark SQL data sources (metadata collection, column-level view lineage, read-only Ask and pre-execution checks), and read-only Ask and exploratory queries for Hive; Ask and exploratory queries reject constructs that read or write server files or run code; the query account can be left empty for data sources without password authentication; Ask can explore directly when no published metric matches |
| **v1.1.1** | Lineage improvements: edges show type badges for computed, aggregated, filter, join-key and group-by mappings; lineage import accepts dbt `manifest.json`, and unmatched source tables can be added to the collection scope in one click; a new lineage health check (rule checks plus AI review). Collection and connection-test failures show a translated explanation first, followed by the original driver message |
| **v1.1.0** | Security and enterprise features: Cookie sessions, OIDC single sign-on, two-factor auth, personal access tokens, brute-force protection and a redesigned sign-in page; Q&A and analysis support multiple model providers, live progress, cost tracking and quotas, plus a verified query repository and domain-shared experience; TLS for data sources, column masking, row-level security, audit verification and Prometheus metrics; the lineage page gains a trace bar (direction, depth, ends only) and a table view with CSV export |
| **v1.0.11** | Skill marketplace: upload packages in the Agent Skills format, admin review before listing, each user enables their own; quick answers and root-cause analysis pick skills automatically, and “+” or “/” in the input box references them. The analysis process becomes a step-by-step timeline: a spinner and live reasoning text while running, with each reasoning passage and tool call expandable on its own |
| **v1.0.10** | UI audit fixes: dark-theme contrast, narrow-screen layout and accessibility; one shared pagination bar and two collapsible-section styles across the app; “Edit” for rewriting existing content, “New” vs. “Add” by object type; loading and error states with retry |
| **v1.0.9** | Interface wording: clearer titles, buttons and note states on the asset dossier, with a copy icon next to the table name; “Recent changes” is its own card on the workbench; the model context window accepts k and M units; empty states and analysis report wording are unified |
| **v1.0.8** | Asset dossier: one page per table with upstream and downstream flow, metrics in use, recent questions, schema changes, column sources and how the table is produced; column notes are drafted by the model and confirmed by the owner. Answers gain highlights and a model reading, with a single Ask entry on the analysis page; six new charts (area, bar + line, Pareto, waterfall, heatmap, scatter). Design system v5 and a new sign-in page; “fingerprint” renamed “checksum”, database engines shown by full name |
| **v1.0.7** | Login page fix: the header and content now share one centered width, so on wide screens the headline, product preview and sign-in card stay together instead of drifting to opposite edges |
| **v1.0.6** | Interface redesign: a soft workbench look (light first, dark just as finished) without gradients, glows or redundant helper text, with extra context behind ⓘ tooltips; Motion animations for sliding selections, page changes and popovers opening and closing; reworked Ask home and workbench; fonts bundled with the image instead of downloaded at runtime |
| **v1.0.5** | Filter value alignment: values such as “East Region” are matched deterministically to dimension members or to the business's own dimension tables (aliases are kept in those tables and registered through join paths); when nothing matches, Avelis asks with clickable candidates. Asset search supports combined keywords and “Load more”; concurrent webhook delivery no longer miscounts retries at the end of a round |
| **v1.0.4** | Edit charts in conversation: say "make it a pie chart", "mark the highest point" or "highlight East" in a follow-up to redraw the chart without querying again; charts mark extremes, averages and highlights, and exports follow; webhooks are delivered concurrently and the outbox is cleaned up on a retention schedule; asset pickers and catalog search query on demand, so large catalogs are no longer loaded in full |
| **v1.0.3** | Chart upgrade: answers to questions now come with charts (trend, ranking, composition, comparison, KPI cards, small multiples), with alternative charts, a table view and PNG download; analysis reports embed charts in the text, and PDF / HTML exports draw from the same chart spec; numbers are formatted by measure type (percentages, thousands / millions, units); the model can pick a chart through the chart tool and give it a takeaway title |
| **v1.0.2** | MCP server: AI tools such as Claude and Cursor query governed metrics and lineage after OAuth authorization; governance events and webhooks: 14 event types such as metric publishing, collection failures and schema changes are pushed to subscribed endpoints; two-way exchange of metrics with Apache Ossie semantic models; metric hints for models (when to use, synonyms, example questions); works out of the box, with a default administrator admin / 123456 and password change on the sign-in page |
| **v1.0.1** | Full MySQL engine (view column lineage, read-only queries); DDL changes on MySQL, SQL Server, Oracle and StarRocks attributed to the database user |
| **v1.0.0** | First public release: metadata collection and column-level lineage, metric governance and change management, grounded natural-language queries, analysis agent |

See the [changelog](CHANGELOG.md) for every change and [Releases](https://github.com/shenhui027-arch/avelis/releases) for downloads.

## Screenshots

| Dataset view | Workbench |
|---|---|
| ![Dataset opened in the main area: chart, rows, rerun with a different time window](docs/images/en/analysis-dataset.png) | ![Workbench: collection, lineage, changes, metrics and Q&A at a glance](docs/images/en/workbench.png) |
| **Lineage** | **Catalog** |
| ![Lineage graph with a selected table and the inspector](docs/images/en/lineage.png) | ![Metric detail: versions, expression, dimensions and pre-publish checks](docs/images/en/catalog.png) |
| **Ask answer** | **Dark theme** |
| ![Ask answer: deterministic highlights, the model’s reading and a heatmap](docs/images/en/ask-answer.png) | ![Analysis session in the dark theme](docs/images/en/analysis-dark.png) |
| **Asset dossier** | **Column lineage** |
| ![Asset dossier: where it comes from, the table, who uses it, plus metrics in use, recent askers and schema changes](docs/images/en/asset-dossier.png) | ![Source columns, derivation type and a plain sentence per column, drafted by the model and confirmed by the owner, expression collapsed](docs/images/en/asset-dossier-fields.png) |
| **Skill marketplace** | **Analysis process** |
| ![Skill marketplace: skill cards, enable switches and the upload button](docs/images/en/skills.png) | ![Analysis process timeline: one row per reasoning passage or tool call, each expandable](docs/images/en/analysis-process.png) |

More pages (Q&A home, referencing skills, report follow-ups, export, personal experience, settings, sign-in page) are in the [product tour](docs/product-tour.en.md).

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

StarRocks also resolves external tables and JDBC catalogs to the MySQL tables behind them. MySQL supports column-level view lineage, read-only Q&A queries and pre-query schema checks. DDL attribution requires a bound audit table, such as `mysql.general_log` with table output enabled. Live testing confirmed that this log also records failed DDL, so its records are candidate evidence and must agree with collected schema changes. For both MySQL and StarRocks, leaving the audit table unbound produces `unsupported` attribution with a reason stating that no audit table is bound.

The DDL validation on 2026-11-01 has these limits: the SQL Server demo instance had a time zone offset of 0, so local-time conversion to UTC and daylight-saving transitions were not live-tested. Oracle used a custom unified audit policy covering CREATE / ALTER / DROP TABLE, CREATE / DROP VIEW, COMMENT, RENAME and TRUNCATE TABLE, with `AUDIT_VIEWER`; the `not_enabled` branch for no records and no policy was not live-tested. The StarRocks FE used UTC, so non-UTC conversion was not live-tested. Statements executed within the first few tens of seconds after AuditLoader installation may be absent from the audit table and remain unmatched. TiDB borrows the MySQL dialect; its read-only transactions are a no-op, so read-only Ask relies on SQL validation and a read-only account, and DDL attribution is not supported yet because TiDB's DDL job records do not include the executing user. Hive has no read-only session, so read-only Ask relies on SQL validation and a query account with only SELECT; Avelis cancels Hive queries at the deadline. Spark SQL connects through Spark Thrift Server, and view definitions are completed with the current database at view creation. Each Trino data source maps to one catalog; tables referenced from other catalogs are recorded as uncollected sources. Only engines supported by [SQLGlot](https://github.com/tobymao/sqlglot), or databases whose protocol and SQL are compatible with a supported engine, are added; see the [engine validation records](docs/engines/README.md) and [ADR 0004](docs/decisions/0004-engine-adapters.md) (Simplified Chinese).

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

The stack runs the app (API + web UI), a worker, PostgreSQL and Redis (Valkey), with data in Docker volumes. Next steps: add a data source under **设置 → 数据源** (Settings → Data sources) and configure a model under **设置 → 模型配置** (Settings → Models). For external databases, reverse proxy and HTTPS, running without Docker, upgrades and backups, see the [deployment guide](docs/deployment.en.md).

## Architecture

```mermaid
flowchart LR
  UI[Browser] -->|one port| APP
  subgraph Avelis
    APP[app: FastAPI /api<br/>+ React SPA]
    W[worker: collection, schedules]
  end
  APP --> PG[(PostgreSQL metadata DB)]
  W --> PG
  APP --> RD[(Redis / Valkey)]
  W --> RD
  APP -->|read-only account| DB[(Governed databases)]
  W -->|collector account| DB
  APP -->|questions, metadata, results (can be turned off)| LLM[[Model provider]]
```

- **Backend** (`backend/`): Python 3.12, FastAPI, SQLAlchemy + Alembic, SQLGlot, LangGraph.
- **Frontend** (`frontend/`): React, Vite and TypeScript. It talks to the backend only through `/api`, with types generated from OpenAPI.
- **Storage**: PostgreSQL is the only supported metadata database. Redis is used for job wake-ups, caching, locks and token revocation.
- **Deployment**: in production the backend also serves the built frontend, so a single port is enough. The worker is a separate process from the same image.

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
| Operators | [Deployment guide](docs/deployment.en.md) · [Configuration reference](docs/configuration.en.md) |
| Developers | [Development guide](docs/development.en.md) · [Architecture overview](docs/architecture.en.md) · [Development roadmap](docs/roadmap.en.md) · [Documentation guide](docs/documentation-guide.en.md) |
| Design decisions | [Architecture decision records](docs/decisions/) |

The full index is in [docs/README.en.md](docs/README.en.md). Design decision records (ADRs) are in Simplified Chinese only.

## Roadmap

The four phases for authentication security, interface and accessibility, agent capabilities, and data compliance and observability shipped in v1.1.0. Planned next (without dates); see the [development roadmap](docs/roadmap.en.md) for scope and boundaries:

- **Product phases before M5** (in order): v1.3 evidence discovery and cold start (evidence path, bulk import of historical SQL into the verified query library, one evaluation on a complex pilot warehouse) → v1.4 MCP dual mode (context search and governed read-only queries, whole-analysis delegation) → v1.5 experience deduplication and conflict arbitration, scheduled report delivery through generic webhooks → v1.6 shared dashboards (cards, sharing, copies, versions and scheduled refresh).
- **Large-scale catalog and high availability (M5, last)**: sharded hash chains with streaming purge, incremental 10k-table collection and search indexes, multi-slot workers with cross-replica SSE, object storage and Helm deployment.
- **Ongoing directions**: external catalogs and materialized views for more engines; richer Ask expressions (nested derived metrics, week and month grains, share of total).

Changes are recorded in the [changelog](CHANGELOG.md).

## Contributing

Contributions are welcome. Please read the [contributing guide](CONTRIBUTING.md) and follow the [code of conduct](CODE_OF_CONDUCT.md). To report a security vulnerability, see the [security policy](SECURITY.md) instead of opening a public issue.

## License

Avelis is licensed under the [Apache License 2.0](LICENSE).
