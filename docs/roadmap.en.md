# Roadmap

English | [简体中文](roadmap.md) | [繁體中文](roadmap.zh-TW.md)

This roadmap is for Avelis developers and contributors. It records the five-phase development roadmap (`M1` through `M5`) built on the `v1.0.11` baseline, together with its strict execution order, engineering boundaries and acceptance criteria. **As of `v1.8.0`, all five phases `M1` through `M5` are Completed and merged into `main`**; see [Architecture and governance](architecture.en.md), [Observability guide](observability.en.md) and the [Development guide](development.en.md) for system internals.

> **Adjusted on 2026-12-02**: after `v1.2.2`, informed by comparable products and pilot needs, four product phases `v1.3 → v1.4 → v1.5 → v1.6` will be completed before `M5`, which moves to the end. See "Product phases before M5" below.

## Execution order and hard boundaries

### Strict execution order

The five phases follow the strict sequence `M1 → M2 → M3 → M4 → M5`. **`M5` starts only after `M1` through `M4` are completed and verified**:

1. **M1 (Auth security baseline and commercial login redesign, Completed)**: Closed authentication, session and authorization vulnerabilities, and rebuilt the sign-in, password-change and admin user-operations UI (including PR `#156` fixes for `#149`–`#155` and `0032_username_ci_unique`).
2. **M2 (UI/UX, motion, accessibility and frontend performance, Completed)**: Built on the hardened auth shell to fix broken navigation and retry flows, complete CRUD loops, meet WCAG AA contrast and keyboard accessibility, and split routes and locales.
3. **M3 (Agent intelligence, evaluation and MCP / Skills, Completed)**: Layered hybrid retrieval, domain-shared experiences, Verified Query Repository (VQR), multi-provider SSE streaming with a cost ledger, analysis sandbox and MCP / Skill security on top of the complete UI.
4. **M4 (Data security compliance, observability and CI, Completed)**: Added transport security and read-only session controls across all eight connectors, dual-key rotation, PII masking, row-level security, audit verification UI, structured observability and database-backed CI.
5. **M5 (10k-table scale and multi-replica HA, Completed)**: Sharded hash chain with streaming verification and batched purges, 10k-table collection that writes only changes plus search indexes, job leases and multi-slot workers, cross-replica live updates, object storage for skills and a Helm chart, released in `v1.8.0`.

**Order after the 2026-12-02 adjustment**: `M1`–`M4` (Completed) → `v1.3` Evidence discovery and cold start → `v1.4` MCP dual mode → `v1.5` Experience governance and report delivery → `v1.6` Shared dashboards → `v1.7` Chart, table and dashboard upgrade (inserted on 2026-12-03) → `M5` (Completed, v1.8.0). Each phase ships as its own release and follows "merge → verify in a real environment → release → remove the verification environment". DingTalk, Feishu and WeCom private SDKs are still out of scope; report delivery uses generic webhooks only.

### Hard boundaries and compliance constraints

| Constraint | Requirement |
|---|---|
| Original implementation and license hygiene | Never copy source code lines from existing open-source projects; keep implementations original. Parsing or design ideas may be referenced, and commercially permissive prebuilt libraries or frameworks (MIT, Apache-2.0, BSD, ISC, etc.) may be used with zero commercial licensing risk |
| Explicit non-goals | Do not integrate DingTalk, Feishu or WeCom private SDKs; do not implement SAML 2.0, direct LDAP / AD bind, SCIM 2.0, self-hosted SMTP password-reset emails, or public-cloud self-registration and billing |
| Baseline vs. planned separation | Current `v1.0.11` behavior (for example, `admin / 123456` fallback when no initial password is set, a hard-locked MCP protocol version, the global `history_chain_head` lock, local skill storage and Docker Compose deployment) is replaced incrementally by each planned phase rather than confused with shipped behavior |

## Phase overview

| Phase | Focus | Status | Dependencies | Core scope |
|---|---|---|---|---|
| M1 | Auth security baseline and commercial login redesign | Completed | `v1.0.11` baseline | Fix auth and IDOR vulnerabilities, migrate to Cookie auth, deliver standard OIDC / optional Forward Auth / local TOTP 2FA / PAT, redesign light/dark sign-in and password-change pages, and complete admin user ops (`#149`–`#155` hardened) |
| M2 | UI/UX, motion, accessibility and frontend performance | Completed | M1 | Fix cross-page parameter loss, retry loops and scheduled-task / data-source CRUD, bring all semantic tokens to WCAG AA, fix overlay/keyboard A11y, streamline motion and cut main bundle size by ≥ 50% |
| M3 | Agent intelligence, evaluation and MCP / Skills | Completed | M2 | Deliver hybrid retrieval, domain-reviewed experiences and VQR, decouple model providers for SSE streaming and cost quotas, harden the sandbox, MCP negotiation and Skill review (live LLM `scripts/eval_analysis.py` run on demand) |
| M4 | Data security compliance, observability and CI | Completed | M3 | Add TLS / CA and read-only sessions across all 8 connectors, `MultiFernet` key rotation, PII masking, RLS, audit & hash-chain UI, JSON logs, `/metrics`, Postgres + Valkey CI and `sqlglot` convergence |
| v1.3 | Evidence discovery and cold start | Completed (v1.3.0) | M4 | Connect "find evidence → user confirms → check the report", bulk-import historical SQL into the verified query library, and run one E2 evaluation on a complex pilot warehouse |
| v1.4 | MCP dual mode | Completed (v1.4.0) | v1.3 | Add context-mode search and governed read-only queries to the existing tools, plus whole-analysis delegation (submit, check status, answer confirmations, cancel) |
| v1.5 | Experience governance and report delivery | Completed (v1.5.0) | v1.4 | Detect duplicate and conflicting experiences for human arbitration; deliver report-ready events from scheduled analyses through generic webhooks and in-app notifications |
| v1.6 | Shared dashboards | Completed (v1.6.0) | v1.5 | Pin analysis results as dashboard cards with layout, sharing to users or business domains, copying, version restore and scheduled refresh; readers see data under their own permissions |
| v1.7 | Chart, table and dashboard upgrade | Completed (v1.7.0) | v1.6 | Add percent-stacked bars, stacked areas, funnels, treemaps, Sankey, dumbbell, radar, gauge, calendar heatmaps and key figures with trends; charts adapt to card size; result tables gain in-cell bars, up/down markers and a totals row; dashboard canvas upgrade, AI-generated dashboards and exploratory-query cards |
| M5 | 10k-table scale and multi-replica HA | Completed (v1.8.0) | v1.3–v1.7 | 16-shard hash chain with streaming verification and batched purges; incremental collection that writes only changes, local recomputation and `pg_trgm` / GIN indexes; job leases, multi-slot workers and cross-replica SSE Pub/Sub; object storage for skills and a Helm chart |

## M1: Auth security baseline and commercial login redesign (Completed)

In the `v1.0.11` baseline, leaving `initial_admin_password` unset falls back to `admin / 123456` without forcing a password change, and some endpoints lack state or ownership checks. `M1` plans the following work:

### Frontend sign-in, password-change and admin user operations (Planned)

- **Visual redesign of sign-in and password-change pages**: Rebuild `frontend/src/pages/Login.tsx`, `frontend/src/styles/login.css` and `frontend/src/pages/account/ChangePassword.tsx`. Give the left stage stronger architectural depth and data storytelling with an interactive linked preview (“lineage → metric check → attribution”) tuned for both light and dark themes; refine form layout and focus micro-interactions on the right, fix low contrast on the empty-state primary submit button, and unify the design language across sign-in and password change.
- **Commercial sign-in capabilities**: Dynamic single-slot enterprise OIDC button (clean local-only form when unconfigured, optional toggle to disable local sign-in); light white-label branding (`brand_name`, `brand_logo_url`, `login_subtitle`, `terms_url`, `privacy_url`); 7-day “Remember me”; unified password visibility toggles; a live password-rule checklist; and clear error and lockout countdown feedback.
- **Admin user operations**: Add user search, one-time copyable temporary password reset modal, force-logout and `create.isPending` double-submit protection in `frontend/src/pages/settings/UsersPage.tsx`; add a remove-member button in `frontend/src/pages/catalog/DomainDetail.tsx`; hide unauthorized settings tabs by role in `frontend/src/layout/Shell.tsx`.

### Backend security hardening and lightweight standard SSO (Planned)

- **Password-change enforcement and IDOR fixes**: Enforce `user.must_change_password` in `backend/src/avelis/api/deps.py` (allowlisting only `/api/me`, `/api/me/password` and `/api/auth/logout`), closing the `/oauth/consent` bypass; eliminate silent `admin / 123456` in `backend/src/avelis/bootstrap.py` (require password change on first sign-in or log a generated one-time random password at startup); fix the `GET /api/jobs/{job_id}` IDOR in `backend/src/avelis/api/datasources.py`; add `DELETE /api/domains/{domain_id}/members/{user_id}` in `backend/src/avelis/api/catalog.py`.
- **HTTP security headers and production API docs toggle**: Add HTTP security headers middleware (CSP, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, conditional `HSTS`) in `backend/src/avelis/api/app.py`, and disable `/api/docs` and `/api/openapi.json` by default in production.
- **Anti-brute-force, Redis resilience and Cookie auth**: Add atomic Redis `MULTI/EXEC` counters, dual account and IP lockout, constant-time Argon2 timing-attack defense, lowercase username normalization and `/api/me/password` rate limiting in `backend/src/avelis/api/auth.py` and `backend/src/avelis/cache.py`; catch `RedisError` on auth paths to prevent site-wide 500 errors. Migrate auth transport to `HttpOnly + Secure + SameSite=Lax` cookies (`frontend/src/api/client.ts` and backend auth endpoints) while keeping Bearer compatibility.
- **Lightweight standard auth extensions**: Implement 1 generic standard OIDC flow (Authorization Code + PKCE + JIT provisioning reusing `authlib`, `pyjwt` and `httpx` already in `backend/pyproject.toml`), plus optional ~20-line reverse-proxy Forward Auth trusted headers, optional local TOTP two-factor auth and Personal Access Tokens (PAT).

### M1 acceptance focus (Planned)

- Backend security tests cover and pass all vulnerability fixes, anti-brute-force controls, `RedisError` tolerance, Cookie/Bearer auth, OIDC / Forward Auth / TOTP / PAT and admin user-management endpoints.
- An independent review agent scores Playwright desktop and mobile screenshots of the sign-in and password-change pages in both light and dark themes against an explicit visual and interaction rubric.

## M2: UI/UX, motion, accessibility and frontend performance (Completed)

`M2` closes broken UX loops, completes governance CRUD workflows, brings all semantic color tokens to WCAG AA, fixes keyboard and overlay accessibility, and reduces bundle size and layout thrashing.

### Navigation, retry and CRUD closures (Planned)

- **Cross-page parameters, retries and exports**: Fix parameter loss when `frontend/src/pages/catalog/MetricDetail.tsx` navigates to `/ask?metric_id=...` and load the preset context in `/analysis`; unify and converge legacy `/ask/:threadId` and `/analysis` routes; add one-click retry and edit-resend for `failed` and `stopped` states in `frontend/src/pages/analysis/AnalysisPage.tsx`, and add export, Copy SQL and deep-analysis entry points to `LookupAnswer` in the same file.
- **Global components and client resilience**: Add one-click Copy SQL to the global `Code` component in `frontend/src/components/ui.tsx`; unify Ask and follow-up submit shortcuts; wrap `logout()` in `try/finally` inside `frontend/src/api/client.ts`, consolidate 5 naked `fetch()` calls, forward React Query `AbortSignal`, add local `ErrorBoundary` wrappers and fix `RouteError`.
- **Navigation and workbench onboarding**: Add a `⌘K / Ctrl+K` global command palette; add a cold-start onboarding wizard in `frontend/src/pages/Workbench.tsx`; add route-level `document.title`, breadcrumbs and a multi-data-source error summary in the sidebar.
- **CRUD completeness, details and i18n**: Complete edit, delete, run-history, preserved model/skills and per-row loading for scheduled tasks, and edit, delete and test-connection for data sources; show all `definition_changed` diffs in `frontend/src/pages/changes/ChangesPage.tsx`; add filter reset and URL sync in `frontend/src/pages/changes/ChangeRecords.tsx`; distinguish `D3–D8` evidence dimension labels, prevent lineage edge label overlap (`frontend/src/pages/lineage/LineagePage.tsx`), add sidebar recent-chat fade and “view all”, and use human-readable skill card titles; fix `frontend/src/numbers.ts` emitting Simplified Chinese units in English/Traditional Chinese and `frontend/src/pages/ask/presentation.ts` matching Chinese-only headers.

### Design tokens, accessibility, motion and frontend performance (Planned)

- **Design system and WCAG AA contrast**: Fix light and dark semantic tokens in `frontend/design/tokens.json` (`--ok` on `--ok-subtle`, `--warn`, `--accent-text`, `--danger`, `--text-tertiary`, etc.) and expand `frontend/src/styles/contrast.test.mjs` to check every semantic token.
- **Keyboard and screen-reader accessibility (A11y)**: Introduce a unified overlay stack so `Esc` closes only the top-most layer when `Drawer` is stacked with `ConfirmDialog` or `Select`; focus Cancel by default on dangerous `ConfirmDialog` actions and add `aria-describedby`; fix the `DateInput` Tab trap, implement ARIA grid semantics and add year/month quick-pick or input; support arrow-key navigation and focus restoration in menus; add `role="alert"` / `role="status"` on `Banner`; add a Skip Link and global `:focus-visible`.
- **Motion cleanup and frontend performance**: Resolve the `@keyframes av-shimmer` name collision between `frontend/src/styles/app.css` and `frontend/src/styles/pages.css`; replace animations that repaint `width`, `flex-grow` or `background-position`; throttle `useReveal` in `frontend/src/pages/analysis/RunTranscript.tsx` to stop 60fps reflow; remove triple-stacked redundant motion on the workbench; fix `Tooltip` first-frame direction and `prefers-reduced-motion` gaps; add route-level `React.lazy` splitting and on-demand locale loading in `frontend/src/main.tsx` (cutting the ~1.21 MB main bundle by ≥ 50%); decouple `dagre.layout` from selection state in `LineagePage.tsx`; stop global polling of archived conversations in the sidebar; fix narrow-screen `.av-fill` clipping and switch `100vh` to `100dvh`.

### M2 acceptance focus (Planned)

- Expanded `contrast.test.mjs` covers all light and dark semantic tokens and passes WCAG AA checks.
- Frontend unit tests and Playwright E2E verify all navigation, retry, CRUD, i18n and keyboard A11y requirements; `vite build` main bundle size shrinks by ≥ 50%.

## M3: Agent intelligence, evaluation and MCP / Skills (Completed)

`M3` upgrades Ask and analysis retrieval accuracy, multi-provider streaming, cost governance, evaluation scores, read-only execution and MCP / Skill safety.

### Hybrid retrieval and organizational knowledge flywheel (Planned)

- **Hybrid retrieval and Verified Query Repository (VQR)**: Combine semantic vector search with lexical fallback in `backend/src/avelis/ask/service.py`, `backend/src/avelis/analysis/tools.py` and `backend/src/avelis/analysis/retrieval.py`; add a Golden SQL / Verified Query Repository (VQR).
- **Domain-reviewed experiences and Ask feedback**: Upgrade personal experiences in `backend/src/avelis/governance/experiences.py` to support team and business-domain review and sharing (blocking self-approval); add thumbs up/down feedback, long-thread compaction, numeric grounding verification for explanations and optional semantic caching to Ask.

### Multi-provider streaming and cost ledger (Planned)

- **Provider-agnostic streaming and failover**: Decouple `backend/src/avelis/modelcfg.py` and `backend/src/avelis/llm_protocol.py` from DeepSeek-only bindings to unify OpenAI, Anthropic and compatible streaming with thinking/reasoning effort controls; add primary/backup failover and complexity-based routing.
- **SSE streaming and cost quotas**: Implement backend and frontend SSE real-time streaming for both Ask and Analysis; complete the token and cost ledger, pricing configuration and per-user / per-domain quotas and rate limits.

### Analysis depth, evaluation target and MCP / Skills hardening (Planned)

- **Evaluation uplift to ≥ 70%**: Use `scripts/eval_analysis.py` to raise overall pass rate to ≥ 70%—specifically addressing exploratory (`12.5%` baseline) and negative (`25.0%` baseline) questions—and add an Ask evaluation suite with numeric grounding tests.
- **Read-only sandbox and multi-engine exploration**: Extend `query_sql` in `backend/src/avelis/analysis/explore.py` across all supported query engines (beyond the partial baseline) with window-function support; add a controlled read-only Python / DuckDB sandbox for computation and enable parallel execution of read-only tools in `backend/src/avelis/analysis/agent.py`.
- **MCP negotiation and Skill security**: Replace the hard-locked single `Mcp-Protocol-Version` check in `backend/src/avelis/mcp/auth.py` with backward-compatible version negotiation; enhance `ask_metric` in `backend/src/avelis/mcp/tools.py` with multi-metric, `order` and `align_filters` support; in `backend/src/avelis/skills/`, block admins from approving their own uploaded skills, add upload rate limiting and run prompt-injection / sensitive-word pre-checks.

## M4: Data security compliance, observability and CI (Completed)

`M4` adds enterprise transport security, PII masking, compliance auditing, structured observability and container-backed database CI.

### Connector hardening, key rotation and data masking (Planned)

- **TLS and read-only sessions across all 8 connectors**: Add TLS/SSL and CA certificate configuration across all 8 connectors in `backend/src/avelis/connectors/` (StarRocks, Doris, MySQL, PostgreSQL, ClickHouse, SQL Server, Oracle, Hive), and add session-level read-only enforcement for StarRocks, Doris and ClickHouse.
- **Dual-key rotation, PII masking and RLS**: Implement a genuine `MultiFernet` dual-key rotation CLI in `backend/src/avelis/security.py` and `backend/src/avelis/bootstrap.py`; add column-level PII tagging and masking (in UI display and before outbound model calls); align the `send_results` safe default policy; add basic Row-Level Security (RLS) expression injection.

### Audit extensions, hash-chain verification and retention (Planned)

- **Audit context and export tracking**: Populate `client_ip`, `user_agent` and `request_id` on `AuditEvent`; log answer views and CSV / PDF / HTML exports; expand security webhook events; build an admin audit-log query and hash-chain verification page in the UI.
- **Retention purge and user anonymization**: Implement `Answer` and `AnalysisDataset` retention cleanup and departed-user anonymization in `backend/src/avelis/history/retention.py`.

### Observability, CI pipeline and dependency convergence (Planned)

- **Logs, metrics and tracing**: Add structured JSON logging, a Prometheus `/metrics` endpoint and optional OpenTelemetry integration.
- **Full integration CI and `sqlglot` convergence**: Extend `.github/workflows/ci.yml` with PostgreSQL and Valkey service containers to run `backend/tests/db` and `backend/tests/metadb`, Docker smoke tests, security vulnerability scans and Playwright E2E; converge the personal `sqlglot` fork in `backend/pyproject.toml`.

## Product phases before M5 (Planned, decided on 2026-12-02)

The four phases run in order, each shipped as its own release. All of them build on the existing metrics, permissions, run records and event mechanisms instead of adding a second semantic or permission system.

### First pilot warehouse

The pilot uses the TPC-DS multi-channel retail model: sales and returns fact tables for the store, catalog and web channels, an inventory snapshot, and a snowflake of 17 dimension tables (24 tables, about 425 columns), loaded into the demo StarRocks. A layer of detail, summary and application views is built on top to produce multi-level lineage and change impact, and the complex queries shipped with TPC-DS serve as historical SQL for the cold start. Data and queries are generated with DuckDB's TPC-DS extension when the pilot is set up and are not stored in the repository; results are not presented as TPC-DS benchmark results. Pilot scripts and question sets live only in `scripts/` and the evaluation directories, never in `src` (ADR 0010).

### v1.3: Evidence discovery and cold start (Completed, v1.3.0)

- **Evidence path**: when confirming assumptions, users can see the source and match reason of each candidate asset, join and reference query; conclusions, causes and charts in a report link straight to their dataset, SQL and metric version; analysis step summaries show returned rows and truncation. Run records distinguish "not found", "found but not put into context" and "shown".
- **Bulk import of historical SQL**: the verified query library imports a CSV as drafts with per-row preview and feedback (valid, duplicate, invalid, unclear source); re-importing does not create duplicate drafts. Entries are used by Ask and analysis only after review, and actual queries still go through the governed query pipeline.
- **One E2 evaluation**: freeze the question set, ground truth, model and grader on the pilot warehouse and run once, within 20 RMB in total. Record evidence hits, first answers, follow-up questions, refusals, time and cost; unmet targets go into known limitations. Run on 2026-12-03: 10 questions, 2 runs each; 13 correct answers, 19 evidence hits, 4 runs without a report, about 2.9 RMB in total. See [`pilot_e2.md`](../backend/tests/eval/pilot_e2.md) (Simplified Chinese only); unmet targets are listed under known limitations in the v1.3.0 changelog.

### v1.4: MCP dual mode (Completed, v1.4.0)

- **Context mode**: on top of the existing `search_metrics`, `get_metric`, `ask_metric`, `lineage_neighbors` and `list_changes`, add asset and dossier search, verified query and experience search, and governed read-only exploratory queries (reusing SQL validation, source-closure checks and row-level security, with row and timeout limits).
- **Whole-analysis delegation**: an external client can submit a full analysis, check progress and results, answer confirmation questions raised during the analysis, and cancel the run. Runs reuse the existing asynchronous analysis, model selection, budget and step records and can be reviewed on the web. Permissions follow the user the token represents, and costs are charged to that user.
- The MCP settings page can enable the two modes separately and shows the tools actually exposed.

### v1.5: Experience governance and report delivery (Completed, v1.5.0)

- **Experience deduplication and conflict arbitration**: detect duplicate or conflicting experiences by asset, metric and scope, show the original wording, source and conditions side by side, and let a person merge, keep different scopes or reject. Merging creates a traceable new version; conflicts are never overwritten automatically before arbitration; sharing to a business domain still requires review by someone else.
- **Weekly report delivery**: scheduled analyses emit a report-ready event when they succeed, fail or pause, delivered through generic webhooks (signed, retried, redeliverable) and in-app notifications. Messages carry only the status and a link; they contain no result rows, SQL or attachments, and opening the link checks the visitor's own permissions.

### v1.6: Shared dashboards (Completed, v1.6.0)

- **Dashboard objects**: pin charts, key figures and tables from analysis results as cards with layout, titles and notes. Cards keep their metric version, query intent and dataset source so the evidence can be opened directly.
- **Sharing and collaboration**: share with specific users or business domains; readers see data under their own permissions, and cards they cannot access show no data. Dashboards can be copied as a personal copy and have version history with restore.
- **Scheduled refresh**: re-query card data on a schedule against the current structure and metrics, with visible results and refresh status; a finished refresh can reuse the v1.5 report delivery. MCP context mode gains tools to create and update dashboards.

### v1.7: Chart, table and dashboard upgrade (Completed, v1.7.0)

- **Chart kinds**: extend the existing chart-preference contract with percent-stacked bars, stacked areas, funnels, treemaps, Sankey, dumbbell, radar, gauge and calendar heatmaps, plus key figures with trends. The backend decides candidates from the result shape and unit metadata, and pages and report exports share one spec.
- **Styling**: charts switch to a compact layout by container size, with line end labels, ranking tracks, donut center totals and a consistent tooltip; dashboard cards can choose a chart kind.
- **Tables**: in-cell bars for magnitudes, up/down markers for changes and a totals row for additive columns.
- **Dashboard canvas**: edge resizing, column guides, layout blocks such as section headings and dividers, and an expanded view.
- **AI-generated dashboards**: describe a goal and the analysis agent picks metrics, queries and submits cards by section; the system lays them out deterministically, saves a private dashboard and refreshes it on schedule (ADR 0027). Dashboards themselves stay generic and are not tied to any business.
- **Exploratory-query cards**: executed exploratory queries can be pinned as cards that rerun validation, row-level policies and masking as each reader; scheduled refreshes get a minimum interval and open dashboards pick up new data automatically.

## M5: 10k-table scale and multi-replica HA (Completed, v1.8.0)

> **Gate requirement**: `M5` was implemented after `M1`–`M4` and `v1.3`–`v1.7` were all completed, and shipped in `v1.8.0`.

The `v1.0.11` baseline used a single global `history_chain_head` row lock, `LOCK TABLE` purges, full-graph fingerprint recomputation and local filesystem skill storage. `M5` refactored these bottlenecks for 10k-table metadata scale and multi-replica deployments; the designs are in ADRs 0028–0031:

### Hash chain and history retention scalability (Completed)

- **Sharded hash chain**: The ten history tables gain a shard number and the chain head grows to 16 shards. Each commit picks a shard by its top-level transaction ID and locks only that shard's head; existing history rows stay in shard 0 with their row hashes unchanged (migration `0036_history_shards`).
- **Streaming verification and batched purges**: Verification streams each shard. Retention purges delete at most 2,000 main rows per batch with a purge anchor, take a short table lock only for the eligibility check (2-second wait limit) and retry conflicting batches.

### 10k-table catalog collection and search indexes (Completed)

- **Write only changes, recompute locally**: Collection writes new versions only for assets whose content changed, in bulk, and recomputes identity links and field fingerprints only for the data source and its downstream.
- **Search indexes**: `pg_trgm` catalog search indexes and a GIN index on metric versions cited by answers are built with `CREATE INDEX CONCURRENTLY` (migration `0037_catalog_scale`); Hive and Spark Thrift read table structures with bounded concurrency.

### Multi-replica HA and cloud-native deployment (Completed)

- **Job leases, multi-slot workers and cross-replica updates**: Jobs carry leases that keep renewing during long transactions, and another worker takes over when a process exits (migration `0038_job_leases`). Workers run several slots and reserve one for short jobs; recollection is queued; analysis progress is pushed across replicas through Redis Pub/Sub; a system status page is added.
- **Object storage and Kubernetes deployment**: Skill packages can live in S3-compatible object storage. A Helm chart runs migrations as pre-install and pre-upgrade hooks, readiness compares migration versions, and processes release database, Redis and agent connection pools on exit.
- **Not included in this phase**: exports are still generated on request and downloaded directly rather than stored in object storage, and Hive connections are not yet reused when running queries.

## Ongoing directions (Planned)

Alongside the five sequential phases above, the following published directions remain active without target dates:

- **External catalogs and materialized views for more engines**: Continue expanding metadata collection and lineage parsing across engines.
- **Richer Ask expressions (shipped in v1.9.0)**: Day, week, month, quarter and year grouping can be combined with period-over-period and year-over-year comparison, period by period. Shares show a member's share of the whole or of its parent group; the denominator is a separate governed query, and shares work together with comparisons. Derived metrics can be nested (up to 3 levels and 8 base metrics). Encoded date keys can be grouped by week, quarter and year. See [ADR 0032](decisions/0032-ask-period-share-nested-derived.md) (Simplified Chinese).

## Verification and references

| Resource or reference | Purpose |
|---|---|
| [`frontend/design/tokens.json`](../frontend/design/tokens.json) and [`contrast.test.mjs`](../frontend/src/styles/contrast.test.mjs) | Light and dark semantic token WCAG AA contrast verification |
| [`scripts/eval_analysis.py`](../scripts/eval_analysis.py) | Analysis agent evaluation script (`M3` ≥ 70% pass-rate gate) |
| [`backend/tests/db`](../backend/tests/db) and [`backend/tests/metadb`](../backend/tests/metadb) | PostgreSQL and metadata database test suites (`M4` container CI target) |
| [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) | Repository lint, unit, build and planned integration / security / E2E pipeline |
| [Architecture and governance](architecture.en.md) and [ADR 0001–0022](decisions/) (Simplified Chinese) | Current `v1.0.11` baseline architecture and historical decision context |
