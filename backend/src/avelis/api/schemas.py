"""接口响应模型：给前端生成类型用。关键字段带类型，其余字段允许扩展（extra="allow"），
视图函数仍返回 dict，由 FastAPI 按这些模型校验与序列化。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

from avelis.analysis.selections import AvelisSelectionRef, PageContextIn
from avelis.api.dashboard_templates import TemplateSourceOut
from avelis.charts import MAX_PANELS
from avelis.i18n import gettext

Json = dict[str, Any]


class Out(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)


# --- 技能市场 ---------------------------------------------------------------------


class UserRefOut(Out):
    id: str
    display_name: str


class SkillSummaryOut(Out):
    market: int
    enabled: int
    mine: int
    review: int | None


_SkillStatus = Literal["pending", "listed", "delisted"]
_SkillVersionStatus = Literal["pending", "approved", "rejected", "superseded", "withdrawn"]
_SkillFileKind = Literal["skill_md", "script", "reference", "asset", "other"]


class SkillOut(Out):
    id: str
    name: str
    description: str
    status: _SkillStatus
    owner: UserRefOut
    version: int | None
    latest_version: int
    latest_status: _SkillVersionStatus
    latest_version_id: str
    latest_note: str | None
    latest_uploaded_by: UserRefOut
    latest_has_scripts: bool
    review_note: str | None
    enabled: bool
    enabled_users: int
    has_scripts: bool
    file_count: int
    can_manage: bool
    updated_at: str


class SkillFileOut(Out):
    path: str
    size: int
    kind: _SkillFileKind


class SkillVersionOut(Out):
    id: str
    skill_id: str
    name: str
    version: int
    status: _SkillVersionStatus
    description: str
    frontmatter: Json
    note: str | None
    files: list[SkillFileOut]
    has_scripts: bool
    line_count: int
    zip_bytes: int
    uploaded_by: UserRefOut
    uploaded_at: str
    reviewed_by: UserRefOut | None
    reviewed_at: str | None
    review_note: str | None


class SkillDetailOut(SkillOut):
    versions: list[SkillVersionOut]
    shown_version: SkillVersionOut
    body: str


class SkillFileContentOut(SkillFileOut):
    content: str | None
    truncated: bool
    binary: bool


class SkillCheck(Out):
    level: Literal["ok", "warn", "error"]
    message: str


class SkillConflictOut(Out):
    skill_id: str
    name: str
    version: int | None
    status: str
    owner: UserRefOut
    enabled_users: int
    can_overwrite: bool
    has_pending: bool


class SkillValidationOut(Out):
    ok: bool
    name: str | None
    description: str | None
    files: list[SkillFileOut]
    has_scripts: bool
    line_count: int | None
    zip_bytes: int
    checks: list[SkillCheck]
    conflict: SkillConflictOut | None
    next_version: int


class SkillEnabledIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(strict=True)


class SkillRejectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=500)


class SkillVersionRefOut(Out):
    id: str
    name: str
    version: int
    version_id: str
    source: Literal["explicit", "auto", "tool"] = "tool"


# --- 系统设置 ---------------------------------------------------------------------

BusinessCalendarWeekday = Annotated[int, Field(strict=True, ge=0, le=6)]
BusinessCalendarDate = Annotated[
    str, Field(strict=True, pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$", json_schema_extra={"format": "date"})
]


class BusinessCalendarIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    weekend_days: list[BusinessCalendarWeekday] = Field(default_factory=lambda: [5, 6], max_length=2000)
    holidays: list[BusinessCalendarDate] = Field(default_factory=list, max_length=2000)
    workdays: list[BusinessCalendarDate] = Field(default_factory=list, max_length=2000)

    @field_validator("weekend_days")
    @classmethod
    def normalize_weekdays(cls, values: list[int]) -> list[int]:
        return sorted(set(values))

    @field_validator("holidays", "workdays")
    @classmethod
    def normalize_dates(cls, values: list[str]) -> list[str]:
        for value in values:
            try:
                date.fromisoformat(value)
            except ValueError:
                raise ValueError(gettext("日期必须是合法的 YYYY-MM-DD")) from None
        return sorted(set(values))

    @model_validator(mode="after")
    def disjoint_dates(self) -> "BusinessCalendarIn":
        if set(self.holidays) & set(self.workdays):
            raise ValueError(gettext("同一天不能既是节假日又是调休上班日"))
        return self


class BusinessCalendarOut(BusinessCalendarIn):
    configured: bool


class ScopeAddIn(BaseModel):
    """要加入采集范围的库 / 模式名（1–20 个）。"""

    names: list[str] = Field(min_length=1, max_length=20)


class ScopeAddOut(Out):
    added: list[str]
    job_id: str | None = None


class WorkerHealthOut(Out):
    alive: bool
    last_seen: str | None = None


class WorkerJobOut(Out):
    job_id: str
    kind: str
    started_at: datetime


class WorkerStatusOut(Out):
    id: str
    last_seen: datetime
    host: str | None = None
    pid: int | None = None
    slots: int | None = None
    long_slots: int | None = None
    version: str | None = None
    running: list[WorkerJobOut] | None = None


class JobQueueOut(Out):
    kind: str
    queued: int
    running: int
    oldest_queued_at: datetime | None


class SystemStatusOut(Out):
    workers: list[WorkerStatusOut]
    queues: list[JobQueueOut]
    expired_leases: int
    redis: bool


# --- 数据源 -----------------------------------------------------------------------


class RunOut(Out):
    id: str
    status: str
    trigger: str
    started_at: str
    finished_at: str | None = None
    stats: Json = Field(default_factory=dict)
    error: str | None = None
    error_kind: str | None = None
    error_message: str | None = None
    snapshot_hash: str | None = None


class CollectOut(Out):
    id: str | None = None
    job_id: str | None = None
    status: str
    stats: Json | None = None
    error: str | None = None
    error_kind: str | None = None
    error_message: str | None = None


class CredentialOut(Out):
    purpose: str
    username: str
    password: str
    updated_at: str


class AliasOut(Out):
    id: str
    host: str
    port: int
    note: str | None = None


class EngineOptionOut(Out):
    key: str
    label: str
    type: str
    required: bool
    hint: str
    choices: list[str] = []
    default: str = ""


class CredentialFreeOut(Out):
    option: str
    values: list[str]


class EngineOut(Out):
    kind: str
    label: str
    dialect: str
    default_catalog: str
    name_levels: list[str]
    capabilities: list[str]
    default_port: int | None = None
    is_test_adapter: bool
    note: str
    options: list[EngineOptionOut] = []
    credential_free: CredentialFreeOut | None = None


class DatasourceOut(Out):
    id: str
    name: str
    kind: str
    host: str
    port: int
    options: Json
    is_test_adapter: bool
    source_label: str
    status: str
    server_identity: Json
    collect_interval_minutes: int
    allow_exploration: bool = True
    exploration_supported: bool = False
    credentials: list[CredentialOut]
    last_run: RunOut | None = None
    aliases: list[AliasOut]
    engine: EngineOut


class TestConnectionOut(Out):
    ok: bool
    latency_ms: int
    server_identity: Json | None = None
    error: str | None = None
    error_kind: str | None = None
    error_message: str | None = None


class JobOut(Out):
    id: str
    kind: str
    status: str
    payload: Json
    result: Json
    error: str | None = None
    created_at: str
    finished_at: str | None = None


# --- 目录、血缘 --------------------------------------------------------------------


class CatalogCountsOut(Out):
    metrics: int
    assets: int
    domains: int
    join_paths: int


class MemberOut(Out):
    user_id: str
    role: str
    username: str
    display_name: str


class ExampleQuestion(Out):
    text: str
    mode: str = "both"


class DomainOut(Out):
    id: str
    code: str
    name: str
    description: str | None = None
    owner_id: str
    members: list[MemberOut]
    example_questions: list[ExampleQuestion] = []


class ExamplePresentation(Out):
    kind: Literal["ranking", "period_change", "attribution", "relationship"]
    metric: str
    related_metric: str | None = None
    dimension: str | None = None
    dimension_is_code: bool = False
    period: str


class ExampleQuestionOut(Out):
    text: str
    domain: str | None = None
    source: str
    presentation: ExamplePresentation | None = None


class ExampleQuestionsOut(Out):
    questions: list[ExampleQuestionOut]


class DatasourceRef(Out):
    id: str
    name: str
    kind: str
    is_test_adapter: bool


class GrainOut(Out):
    columns: list[str]
    origin: str
    status: str
    grain_id: str | None = None
    note: str | None = None


class AssetOut(Out):
    id: str
    qualified: str
    kind: str
    status: str
    domain_id: str | None = None
    datasource: DatasourceRef
    physical_id: str | None = None
    current_version_id: str | None = None
    last_seen_at: str
    deleted_at: str | None = None


class ConfirmationOut(Out):
    id: str
    meaning: str
    confirmed_by: str
    created_at: str
    valid: bool
    note: str | None = None


class ColumnDocOut(Out):
    """字段含义的数据库注释状态（governance/column_docs.py）。"""

    asset_id: str
    asset: str
    column: str
    comment: str | None = None
    status: Literal["ok", "linked", "inherited", "missing"]
    source: str | None = None


class CommentGapOut(ColumnDocOut):
    kind: str
    datasource_id: str
    suggestion: str | None = None


class CommentCoverageOut(Out):
    datasource_id: str
    name: str | None = None
    ok: int
    linked: int
    inherited: int
    missing: int
    total: int
    gaps: int
    completeness: float | None = None


class CommentGapsOut(Out):
    datasources: list[CommentCoverageOut]
    items: list[CommentGapOut]


class ColumnOut(Out):
    name: str
    data_type: str
    nullable: bool
    comment: str | None = None
    is_key: bool
    column_id: str
    fingerprint: str | None = None
    fingerprint_status: str | None = None
    fingerprint_reason: str | None = None
    doc: ColumnDocOut | None = None
    confirmations: list[ConfirmationOut]


class AssetVersionOut(Out):
    id: str
    version_no: int
    observed_at: str
    last_seen_at: str
    superseded_at: str | None = None
    name: str
    kind: str
    table_model: str | None = None
    key_columns: list[str]
    unique_keys: list[list[str]]
    comment: str | None = None
    properties: Json
    content_hash: str


class LinkTarget(Out):
    id: str
    qualified: str
    datasource_id: str


class LinkOut(Out):
    id: str
    status: str
    method: str
    evidence: Json
    column_match: Json
    source: str
    target: LinkTarget | None = None
    created_at: str


class DefinitionOut(Out):
    raw_sql: str
    canonical_sql: str | None = None
    canonical_hash: str


class ParseOut(Out):
    status: str
    reason: str | None = None
    parser_version: str
    details: Json


class AssetDetailOut(AssetOut):
    version: AssetVersionOut | None = None
    columns: list[ColumnOut]
    definition: DefinitionOut | None = None
    parse: ParseOut | None = None
    grains: list[GrainOut]
    identity_link: LinkOut | None = None
    linked_from: list[LinkOut]
    versions: list[AssetVersionOut]


class GraphNodeOut(Out):
    id: str
    qualified: str
    kind: str
    status: str
    grains: list[GrainOut]
    in_scope: bool
    domain_id: str | None = None
    datasource: DatasourceRef | None = None
    note: str | None = None
    metric_count: int = 0
    affected_metric_count: int = 0


class ColumnEdgeOut(Out):
    source_column: str | None = None
    target_column: str | None = None
    relation: str
    expression: str | None = None
    origin: str
    attributes: Json


class GraphEdgeOut(Out):
    source: str
    source_ref: str
    target: str
    columns: list[ColumnEdgeOut]
    relations: list[str]
    origins: list[str]
    column_edge_count: int = 0
    relation_counts: dict[str, int] = Field(default_factory=dict)


class GraphJoinOut(Out):
    id: str
    code: str
    left_asset_id: str
    left_columns: list[str]
    right_asset_id: str
    right_columns: list[str]
    cardinality: str
    status: Literal["approved", "pending"]


class HealthFindingOut(Out):
    code: Literal["missing_column", "uncollected_source", "definition_unparsed", "pending_candidates", "low_confidence"]
    severity: Literal["danger", "warn", "info"]
    asset_id: str | None = None
    subject: str
    detail: Json


class LineageHealthOut(Out):
    scope: Literal["asset", "all"]
    findings: list[HealthFindingOut]
    summary: dict[str, int]
    truncated: bool = False


class LineageHealthReviewIn(BaseModel):
    asset_id: str


class HealthReviewItemOut(Out):
    code: str
    subject: str
    note: str


class LineageHealthReviewOut(Out):
    """模型复核结论；skipped 不为空时（policy：策略不允许发送代码；no_model：没有可用模型）其余字段为空。"""

    verdict: Literal["ok", "suspect", "unknown"] | None = None
    summary: str | None = None
    items: list[HealthReviewItemOut] = Field(default_factory=list)
    findings: LineageHealthOut | None = None
    skipped: Literal["policy", "no_model"] | None = None


class GraphStatsOut(Out):
    node_count: int
    edge_count: int
    column_edge_count: int
    design_time_count: int
    join_count: int
    metric_id: str | None = None


class GraphOut(Out):
    nodes: list[GraphNodeOut]
    edges: list[GraphEdgeOut]
    identity_links: list[LinkOut]
    joins: list[GraphJoinOut] = Field(default_factory=list)
    stats: GraphStatsOut | None = None


# --- 口径、变更 --------------------------------------------------------------------


class OwnerRef(Out):
    id: str
    display_name: str


class VersionBrief(Out):
    id: str
    version_no: int
    status: str
    status_reason: str | None = None
    unit: str | None = None
    published_at: str | None = None


class MetricAIContextOut(BaseModel):
    instructions: str | None
    synonyms: list[str]
    examples: list[str]


class MetricOut(Out):
    id: str
    code: str
    name: str
    aliases: list[str]
    ai_context: MetricAIContextOut
    domain_id: str
    owner: OwnerRef
    versions: list[VersionBrief]


class TransitionOut(Out):
    from_: str | None = Field(default=None, alias="from")
    to: str
    actor_id: str | None = None
    reason: str | None = None
    at: str


class ImpactOut(Out):
    id: str
    change_set_id: str
    object_type: str
    object_id: str
    level: str
    reason: str
    path: list[Any]
    created_at: str


class MetricVersionOut(Out):
    id: str
    kind: str = "base"
    components: list[Json] = []
    metric_id: str
    metric_code: str
    metric_name: str
    version_no: int
    status: str
    status_reason: str | None = None
    description: str
    expression: str
    base_asset: Json | None = None
    time_column: str
    timezone: str
    time_format: Literal["yyyymmdd", "yyyy-mm-dd", "yyyymm"] | None = None
    data_grain: Literal["day", "week", "month", "quarter", "year"] = "day"
    time_aggregation: Literal["sum", "last", "avg"] = "sum"
    value_kind: Literal["level", "ratio", "count"] | None = None
    polarity: Literal["up_good", "down_good"] | None = None
    filters: str | None = None
    dimensions: list[Json]
    joins: list[Json]
    grain: list[str]
    dedupe_basis: str | None = None
    unit: str | None = None
    unit_scale: int = 1
    material_change_ratio: float | None = None
    dependency: list[Json]
    dependency_fingerprint: str | None = None
    asset_versions: Json
    publish_check: Json
    created_by: str
    submitted_by: str | None = None
    reviewed_by: str | None = None
    review_note: str | None = None
    published_at: str | None = None
    created_at: str | None = None
    owner_id: str
    domain_id: str
    transitions: list[TransitionOut] = Field(default_factory=list)
    impacts: list[ImpactOut] = Field(default_factory=list)
    drift: list[Json] = Field(default_factory=list)


class PublishCheckOut(Out):
    ok: bool
    blockers: list[str]
    warnings: list[str]
    joins: list[Json]
    base_grains: list[Json]
    dependency: list[Json]
    checked_at: str


class JoinPathOut(Out):
    id: str
    code: str
    name: str
    status: str
    left: Json
    right: Json
    cardinality: str
    cardinality_basis: Json
    required_domains: list[str]
    approvals: list[Json]
    source: Json | None = None
    created_by: str | None = None


class TaskOut(Out):
    id: str
    change_set_id: str
    target: Json
    assignee_id: str
    status: str
    resolution: str | None = None
    note: str | None = None
    resolved_by: str | None = None
    linked_metric_version_id: str | None = None
    created_at: str
    resolved_at: str | None = None


class ChangeEventOut(Out):
    id: str
    kind: str
    asset_id: str | None = None
    asset: str | None = None
    column: str | None = None
    before: Json
    after: Json
    actor_db_user: str | None = None
    attribution_status: str | None = None
    attribution: Json = Field(default_factory=dict)


class CardImpactPathOut(BaseModel):
    role: Literal["value", "filter", "join", "unknown"]
    steps: list[str]


CardImpactState = Literal["blocked", "pending_refresh", "refreshed", "error", "retired"]


class CardImpactOut(BaseModel):
    dashboard_id: str
    dashboard_title: str
    card_id: str
    card_title: str
    owner_name: str
    metric_code: str
    metric_name: str
    metric_version_id: str
    version_no: int
    pinned_no: int | None
    task_id: str | None
    state: CardImpactState
    level: Literal["affected", "possibly_affected"]
    paths: list[CardImpactPathOut]


class CardChangeOut(BaseModel):
    change_set_id: str
    state: CardImpactState


class ChangeSetOut(Out):
    id: str
    run_id: str
    datasource_id: str
    status: str
    summary: Json
    created_at: str
    effective_window: Json
    events: list[ChangeEventOut] | None = None
    impacts: list[ImpactOut] | None = None
    tasks: list[TaskOut] | None = None
    cards: list[CardImpactOut] | None = None


class ChangeRecordOut(ChangeEventOut):
    change_set_id: str
    datasource_id: str
    datasource: str
    detected_at: str
    window: Json
    chain_shard: int
    chain_seq: int | None = None
    row_hash: str | None = None


class ChangeEventPage(Out):
    total: int
    limit: int
    offset: int
    items: list[ChangeRecordOut]
    actors: list[str]


class ChainIssueOut(Out):
    kind: str
    shard: int | None = None
    seq: int | None = None
    table: str
    row_id: str | None = None
    detail: str


class HistoryVerifyOut(Out):
    ok: bool
    verified_at: str
    checked_rows: int
    tables: dict[str, int]
    head: Json | None = None
    shards: list[Json] = []
    first_break: ChainIssueOut | None = None
    issue_count: int
    issues: list[ChainIssueOut]
    anchors: int


class HistoryStatusOut(Out):
    retention_days: int
    purge_interval_hours: int
    export_max_rows: int
    chain_head: Json | None = None
    chained_rows: int | None = None
    last_purge: Json | None = None
    anchors: list[Json]


# --- 问数、审计 --------------------------------------------------------------------


class FilterAlignmentOut(Out):
    dimension: str
    original: str
    value: str
    method: Literal["exact", "normalized", "dimension_table", "confirmed"]
    asset_id: str | None = None
    table: str | None = None
    column: str | None = None


class AnswerOut(Out):
    id: str
    question: str
    asked_by: str
    asked_at: str
    status: str
    message: str | None = None
    error_code: str | None = None
    model_adapter: str
    intent: Json
    plan: Json
    sql: str | None = None
    metric_version_ids: list[str]
    result: Json
    evidence: Json
    a2ui: list[Json] | None = Field(default=None, exclude_if=lambda value: value is None)
    filter_alignment: list[FilterAlignmentOut] = Field(default_factory=list)
    freshness: Json
    executed_at: str | None = None
    duration_ms: int | None = None
    cache_hit: bool
    recheck_status: str | None = None
    thread_id: str | None = None
    steps: list[Json] = Field(default_factory=list)
    explanation: str | None = None
    explanation_source: str | None = None
    feedback_rating: Literal["up", "down"] | None = None
    feedback_note: str | None = None
    feedback_at: str | None = None


class AnswerFeedbackIn(BaseModel):
    rating: Literal["up", "down"] | None = None
    note: str | None = Field(default=None, max_length=1000)


class ThreadOut(Out):
    id: str
    title: str
    status: str
    created_at: str | None = None
    updated_at: str | None = None


class ThreadDetailOut(Out):
    id: str
    title: str
    status: str
    answers: list[AnswerOut]
    compacted_summary: str | None = None
    compacted_at: str | None = None


class ThreadCompactOut(Out):
    thread_id: str
    compacted: bool
    before_messages: int
    after_messages: int
    before_tokens: int
    after_tokens: int
    compacted_summary: str | None = None
    compacted_at: str | None = None


class AuditOut(Out):
    id: str
    at: str
    actor_id: str | None = None
    actor: str
    action: str
    object_type: str
    object_id: str | None = None
    detail: Json
    client_ip: str | None = None
    user_agent: str | None = None
    request_id: str | None = None
    trace_id: str | None = None
    outcome: Literal["success", "failure"] = "success"
    event_type: str | None = None
    error: Json | None = None


# --- 导入血缘 ---------------------------------------------------------------------


class StatementOut(Out):
    id: str
    file_id: str | None = None
    seq: int
    lines: list[int]
    method: str
    statement_type: str | None = None
    target: str | None = None
    status: str
    reason: str | None = None
    placeholders: list[str]
    raw_text: str
    sql_text: str | None = None
    text_hash: str | None = None
    writes: list[Json] = Field(default_factory=list)


class CandidateOut(Out):
    id: str
    file_id: str | None = None
    statement_id: str | None = None
    origin: str
    status: str
    source: str
    target: str
    source_ref: str
    source_column: str | None = None
    target_ref: str
    target_column: str | None = None
    relation: str
    expression: str | None = None
    confidence: float | None = None
    evidence: Json
    lineage_edge_id: str | None = None
    modified: Json
    reason: str | None = None
    decided_by: str | None = None
    attributes: Json = Field(default_factory=dict)
    via: list[str] = Field(default_factory=list)
    hops: list[Json] = Field(default_factory=list)


class ImportJobOut(Out):
    id: str
    filename: str
    language: str
    source_type: str | None = None
    datasource_id: str | None = None
    default_db: str | None = None
    status: str
    params: Json = Field(default_factory=dict)
    stats: Json
    model_adapter: str | None = None
    model_payload: list[Json] = Field(default_factory=list)
    content_hash: str | None = None
    created_at: str
    statements: list[StatementOut] = Field(default_factory=list)
    candidates: list[CandidateOut] = Field(default_factory=list)
    duplicate: bool | None = None
    content: str | None = None


class ImportFileOut(Out):
    id: str
    filename: str
    source_key: str
    revision: int
    supersedes: str | None = None
    superseded_by: str | None = None
    language: str
    source_type: str | None = None
    status: str
    statement_count: int = 0
    stats: Json = Field(default_factory=dict)


class ImportBatchBrief(Out):
    id: str
    status: str
    file_count: int
    statement_count: int
    progress: Json
    created_at: str
    filename: str | None = None


class ImportBatchOut(Out):
    id: str
    datasource_id: str
    default_db: str | None = None
    status: str
    progress: Json = Field(default_factory=dict)
    stats: Json = Field(default_factory=dict)
    options: Json = Field(default_factory=dict)
    params: Json = Field(default_factory=dict)
    files: list[ImportFileOut] = Field(default_factory=list)
    unmatched_tables: list[Json] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    job_id: str | None = None
    created_at: str
    updated_at: str | None = None
    error: str | None = None
    duplicate: bool | None = None


class ImportStatementPage(Out):
    items: list[StatementOut]
    total: int
    counts: dict[str, int]
    offset: int
    limit: int


class ImportCandidatePage(Out):
    items: list[CandidateOut]
    total: int
    offset: int
    limit: int


class ImportContentOut(Out):
    file_id: str
    filename: str
    content: str


class ImportSqlFunctionsOut(Out):
    datasource_id: str
    sql_functions: list[str]


class ImportDecisionsOut(Out):
    ids: list[str]
    decision: str
    processed: int


# --- 工作台 -----------------------------------------------------------------------


class StageOut(Out):
    key: str
    label: str
    value: str
    unit: str
    status: str
    note: str


class TodoOut(Out):
    kind: str
    status: str
    title: str
    meta: str
    ref: str
    link: str
    at: str


class WorkbenchOut(Out):
    stages: list[StageOut]
    todos: list[TodoOut]
    my_metrics: list[Json]
    blocked_answers: list[AnswerOut]
    datasources: list[Json]
    cadence: list[Json]
    recent_changes: list[Json]


# --- 分析智能体（M8） ---------------------------------------------------------------


class AnalysisProposalItem(Out):
    id: str
    kind: Literal["asset", "join", "hypothesis"]
    content: str
    source: Literal["upstream", "experience", "inferred", "user"]
    refs: list[Json] = Field(default_factory=list)
    experience_id: str | None = None
    experience_version: int | None = None
    join: Json | None = None


class AnalysisProposalOut(Out):
    items: list[AnalysisProposalItem] = Field(default_factory=list)


class AnalysisDecisionIn(BaseModel):
    item_id: str = Field(min_length=1, max_length=64)
    decision: Literal["confirmed", "rejected"]


class AnalysisAlignmentAnswerIn(BaseModel):
    dimension: str = Field(min_length=1, max_length=200)
    original: str = Field(min_length=1, max_length=2000)
    value: str = Field(min_length=1, max_length=2000)


class AnalysisResumeIn(BaseModel):
    answer: (
        Annotated[str, Field(max_length=2000)]
        | Annotated[list[AnalysisAlignmentAnswerIn], Field(min_length=1, max_length=100)]
    ) = Field(
        default="",
        description=(
            "澄清回答；筛选候选可按 pending.items 提交 [{dimension, original, value}]，"
            "允许部分回答；字符串兼容自由文本及首项候选。"
        ),
    )
    decisions: list[AnalysisDecisionIn] = Field(default_factory=list, max_length=100)
    supplement: str = Field(default="", max_length=4000)


class AnalysisModelIn(BaseModel):
    provider_id: str
    model_id: str


class AnalysisModelChoice(AnalysisModelIn):
    reasoning_effort: str


class AnalysisEffortOut(BaseModel):
    value: str
    label: str


class AnalysisModelOut(AnalysisModelIn):
    provider_name: str
    efforts: list[AnalysisEffortOut]
    context_window: int | None = None
    context_window_source: Literal["configured", "default"] | None = None


class AnalysisModelsOut(BaseModel):
    models: list[AnalysisModelOut]
    default: AnalysisModelChoice | None = None


class AnalysisFollowupIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000, pattern=r"\S")
    skills: list[str] | None = None
    confirmation_mode: Literal["auto", "always"] = "auto"
    model: AnalysisModelIn | None = None
    reasoning_effort: str | None = None
    selections: list[AvelisSelectionRef] | None = None
    context: PageContextIn | None = None


class AnalysisMessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000, pattern=r"\S")


class AnalysisMessageOut(Out):
    id: str
    text: str
    created_at: str
    consumed_at: str | None = None


class AnalysisSteerOut(Out):
    id: str
    run_id: str
    text: str
    accepted: bool = True
    created_at: str
    consumed_at: str | None = None


class AnalysisStepThinkingOut(Out):
    run_id: str
    step_id: str
    seq: int
    thinking: str | None = None
    restricted: bool = False


class AnalysisFeedbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rating: Literal["up", "down"] | None = None
    note: str | None = Field(default=None, max_length=1000)


class AnalysisA2uiActionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal[
        "clarify_select",
        "rerun_window",
        "drill_member",
        "apply_filter",
        "confirm_proposal",
        "pin_to_dashboard",
    ]
    component_id: str = Field(min_length=1, max_length=64)
    surface_id: str | None = Field(default=None, max_length=128)
    payload: Json = Field(default_factory=dict)


class AnalysisA2uiActionOut(Out):
    action: str
    status: str
    run: Json | None = None
    answer: Json | None = None
    dataset_ref: str | None = None
    row_count: int | None = None
    pinnable_source: Json | None = None


class AnalysisConvertIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: Literal["report", "dashboard", "schedule"]
    title: str | None = Field(default=None, max_length=200)
    schedule_cron: str | None = Field(default=None, max_length=64)


class AnalysisConvertOut(Out):
    target: Literal["report", "dashboard", "schedule"]
    run_id: str | None = None
    title: str | None = None
    export_urls: dict[str, str] | None = None
    sources: list[Json] | None = None
    task: Json | None = None


class AnalysisUsagePartsOut(Out):
    system: int = 0
    tools: int = 0
    history: int = 0
    tool_results: int = 0


class AnalysisUsageOut(Out):
    input_tokens: int = 0
    output_tokens: int = 0
    context_window: int | None = None
    parts: AnalysisUsagePartsOut = Field(default_factory=AnalysisUsagePartsOut)


class ExperienceRef(BaseModel):
    object_type: Literal["asset", "metric", "metric_version"]
    object_id: str = Field(min_length=1, max_length=64)
    version: int | None = Field(default=None, ge=1, strict=True)


class ExperienceSource(BaseModel):
    run_id: str = Field(min_length=1, max_length=64)
    checkpoint: str = Field(min_length=1, max_length=80, pattern=r"\S")
    user_text: str = Field(default="", max_length=4000)


class ExperienceCandidate(BaseModel):
    kind: Literal["join", "driver", "alias", "rule", "preference", "negative"]
    content: str = Field(min_length=1, max_length=4000, pattern=r"\S")
    refs: list[ExperienceRef] = Field(default_factory=list)
    source: ExperienceSource


class ExperienceRevokeIn(BaseModel):
    reason: str = Field(default="", max_length=1000)


class ExperienceSubmitIn(BaseModel):
    domain_id: str = Field(min_length=1, max_length=64)


class ExperienceApproveIn(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class ExperienceRejectIn(BaseModel):
    note: str = Field(min_length=1, max_length=1000, pattern=r"\S")


class ExperienceSourceOut(Out):
    run_id: str
    checkpoint: str
    user_text: str = ""
    arbitration_id: str | None = None  # 裁决生成的版本记下裁决编号（ADR 0024）


ExperienceKind = Literal["join", "driver", "alias", "rule", "preference", "negative"]
ExperienceDecision = Literal["merge", "keep_both", "keep_a", "keep_b", "dismiss"]


class ExperienceOut(Out):
    id: str
    owner_id: str
    scope: Literal["personal", "domain"]
    domain_id: str | None = None
    review_status: Literal["none", "pending", "approved", "rejected"] = "none"
    submitted_by: str | None = None
    submitted_at: str | None = None
    reviewed_by: str | None = None
    reviewed_at: str | None = None
    review_note: str | None = None
    current_version: int
    status: Literal["active", "held", "revoked", "superseded"]
    created_at: str
    version_id: str
    version: int
    kind: ExperienceKind
    content: str
    refs: list[ExperienceRef]
    source: ExperienceSourceOut
    confirmed_by: str
    confirmed_at: str
    superseded_by: str | None = None
    applies_when: str | None = None
    replaces: list[str] = Field(default_factory=list)


# --- 经验重复与冲突裁决（ADR 0024） ------------------------------------------------


class ExperienceConflictOut(Out):
    category: Literal["duplicate", "conflict"]
    similarity: float
    scope: Literal["personal", "domain"]
    domain_id: str | None = None
    shared_refs: list[ExperienceRef] = Field(default_factory=list)
    a: ExperienceOut
    b: ExperienceOut
    decisions: list[ExperienceDecision]


class ExperienceConflictsOut(Out):
    items: list[ExperienceConflictOut]
    truncated: bool = False


class ExperienceArbitrateIn(BaseModel):
    scope: Literal["personal", "domain"]
    domain_id: str | None = Field(default=None, max_length=64)
    experience_a_id: str = Field(min_length=1, max_length=64)
    version_a: int = Field(ge=1)
    experience_b_id: str = Field(min_length=1, max_length=64)
    version_b: int = Field(ge=1)
    decision: ExperienceDecision
    kind: ExperienceKind | None = None
    content: str | None = Field(default=None, max_length=4000)
    applies_when: str | None = Field(default=None, max_length=300)
    applies_when_a: str | None = Field(default=None, max_length=300)
    applies_when_b: str | None = Field(default=None, max_length=300)
    note: str | None = Field(default=None, max_length=1000)


class ExperienceArbitrationResultOut(Out):
    experience_id: str
    version: int


class ExperienceArbitrationOut(Out):
    id: str
    scope: Literal["personal", "domain"]
    domain_id: str | None = None
    category: Literal["duplicate", "conflict"]
    decision: ExperienceDecision
    status: Literal["applied", "pending_review", "rejected"]
    experience_a_id: str
    version_a: int
    experience_b_id: str
    version_b: int
    results: list[ExperienceArbitrationResultOut] = Field(default_factory=list)
    note: str | None = None
    decided_by: str
    decided_at: str | None = None
    experiences: list[ExperienceOut] = Field(default_factory=list)


class AnalysisStepOut(Out):
    id: str = Field(default="", exclude_if=lambda value: value == "")
    seq: int
    kind: str
    tool: str | None = None
    status: str
    reason: str | None = None
    dataset: str | None = None
    args: Json = Field(default_factory=dict)
    output: Json = Field(default_factory=dict)

    @field_validator("id", mode="before")
    @classmethod
    def _none_id_to_empty(cls, value: Any) -> Any:
        return "" if value is None else value


class AnalysisLiveOut(Out):
    """运行中的实时过程：思考中的推理文字与正文，或正在执行的工具（不是事实来源，完成后以步骤记录为准）。"""

    phase: Literal["model", "tool"]
    after_seq: int = Field(description="写入时已有的最后一个步骤序号；出现更大序号的步骤后这条实时状态即已过时")
    started_at: str
    thinking: str | None = None
    text: str | None = None
    tool: str | None = None
    args: Json = Field(default_factory=dict)
    ui_preview: Json | None = None
    notices: list[Json] = Field(default_factory=list)
    elapsed_ms: int | None = Field(default=None, description="读取时距开始的毫秒数（按服务器时钟计算）")
    restricted: bool = Field(
        default=False, description="有来源当前不可读：推理文字与正文不返回，工具参数只保留结构字段"
    )


class ColumnRole(Out):
    role: Literal["time", "dimension", "measure", "change", "rate"]
    label: str
    grain: str | None = None
    additive: bool | None = None


class ChartX(Out):
    column: str
    label: str
    role: Literal["time", "dimension"]
    grain: str | None


class ChartSeries(Out):
    name: str
    column: str
    label: str
    axis: int = Field(ge=0, le=MAX_PANELS - 1)
    mark: Literal["bar", "line"]
    other: bool = False
    unit: Json
    polarity: Literal["up_good", "down_good"] | None
    values: list[float | None]


class ChartTrend(Out):
    categories: list[Any]
    values: list[float | None]


class ChartKpi(Out):
    label: str
    column: str
    unit: Json
    polarity: Literal["up_good", "down_good"] | None
    value: float | None
    previous: float | None
    change: float | None
    rate: float | None
    previous_label: str | None
    trend: ChartTrend | None = Field(default=None, exclude_if=lambda value: value is None)


class ChartOthers(Out):
    count: int
    category_count: int | None = Field(
        default=None,
        ge=1,
        exclude_if=lambda value: value is None,
        description="二维堆叠图中归入“其他”类目的原始类目数，已包含在 count 中，其余为拆分成员数。",
    )


class ChartOmittedCategories(Out):
    count: int = Field(ge=1, description="未展示且未合并进 others 的原始类目数")
    reason: Literal["display_limit", "top_n"]


class ChartMark(Out):
    type: Literal["max", "min", "average"]
    series: str = Field(description="系列对应的稳定列名")
    series_index: int = Field(ge=0, description="对应当前规格 series 的下标，区分同列透视出的多个系列")
    x: Any = Field(description="已显示的类目或时间值；average 为 null")
    value: float = Field(description="原始量纲的标注值；average 是该系列所示非空值的算术平均")


class ChartWaterfallEndpoint(Out):
    label: str
    value: float | None


class ChartWaterfall(Out):
    start: ChartWaterfallEndpoint
    end: ChartWaterfallEndpoint


class ChartHeatmapY(Out):
    column: str
    label: str


class ChartHeatmap(Out):
    y: ChartHeatmapY
    y_categories: list[Any]
    cells: list[tuple[int, int, float | None]]
    min: float | None
    max: float | None


class ChartPoint(Out):
    name: str
    x: float | None
    y: float | None
    size: float | None


class ChartTreeLeaf(Out):
    name: str
    value: float = Field(ge=0)


class ChartTreeNode(ChartTreeLeaf):
    children: list[ChartTreeLeaf] | None = Field(default=None, exclude_if=lambda value: value is None)


class ChartFlowNode(Out):
    name: str
    depth: Literal[0, 1]


class ChartFlowLink(Out):
    source: str
    target: str
    value: float = Field(ge=0)


class ChartFlow(Out):
    nodes: list[ChartFlowNode]
    links: list[ChartFlowLink]


class ChartRadarIndicator(Out):
    name: str
    max: float = Field(gt=0)
    unit: Json


class ChartRadarSeries(Out):
    name: str
    values: list[float]


class ChartRadar(Out):
    indicators: list[ChartRadarIndicator]
    series: list[ChartRadarSeries]


class ChartGauge(Out):
    value: float
    min: float
    max: float
    label: str
    unit: Json


class ChartCalendar(Out):
    range: tuple[str, str]
    cells: list[tuple[str, float | None]]
    min: float
    max: float


ChartFraction = Annotated[float, Field(ge=0, le=1)]


class ChartSpec(Out):
    kind: Literal[
        "kpi",
        "line",
        "bar",
        "grouped_bar",
        "stacked_bar",
        "diverging_bar",
        "donut",
        "pie",
        "column",
        "dot_plot",
        "step_line",
        "histogram",
        "sunburst",
        "multiples",
        "area",
        "combo",
        "pareto",
        "waterfall",
        "heatmap",
        "scatter",
        "percent_stacked_bar",
        "stacked_area",
        "funnel",
        "treemap",
        "sankey",
        "dumbbell",
        "radar",
        "gauge",
        "calendar",
    ]
    title: str | None = None
    orientation: Literal["vertical", "horizontal"]
    reason: Literal[
        "kpi",
        "time_series",
        "time_by_dimension",
        "ranking",
        "composition",
        "comparison",
        "change",
        "multi_measure",
        "distribution",
    ]
    x: ChartX | None
    categories: list[Any]
    series: list[ChartSeries]
    kpis: list[ChartKpi]
    others: ChartOthers | None
    omitted_categories: ChartOmittedCategories | None = Field(
        default=None,
        description=(
            "类目省略信息；非空时 categories/series 仅含展示数据，完整表格须从原数据集读取。与 others 不重复计数。"
        ),
    )
    dropped_series: int
    marks: list[ChartMark] | None = Field(default=None, description="按最终显示数据计算的极值点与平均线")
    highlight: list[str] | None = Field(default=None, description="要突出的显示类目名，其余类目应弱化")
    cumulative: list[Annotated[float, Field(ge=0, le=1)]] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    waterfall: ChartWaterfall | None = Field(default=None, exclude_if=lambda value: value is None)
    heatmap: ChartHeatmap | None = Field(default=None, exclude_if=lambda value: value is None)
    points: list[ChartPoint] | None = Field(default=None, exclude_if=lambda value: value is None)
    total: float | None = Field(default=None, exclude_if=lambda value: value is None)
    totals: list[float | None] | None = Field(default=None, exclude_if=lambda value: value is None)
    shares: list[list[ChartFraction | None]] | None = Field(
        default=None,
        description="与 series 和 categories 对齐的占比。环形图以整图合计为分母，堆叠图以所属类目合计为分母。",
        exclude_if=lambda value: value is None,
    )
    conversion: list[ChartFraction | None] | None = Field(default=None, exclude_if=lambda value: value is None)
    of_first: list[ChartFraction | None] | None = Field(default=None, exclude_if=lambda value: value is None)
    tree: list[ChartTreeNode] | None = Field(default=None, exclude_if=lambda value: value is None)
    flow: ChartFlow | None = Field(default=None, exclude_if=lambda value: value is None)
    radar: ChartRadar | None = Field(default=None, exclude_if=lambda value: value is None)
    gauge: ChartGauge | None = Field(default=None, exclude_if=lambda value: value is None)
    calendar: ChartCalendar | None = Field(default=None, exclude_if=lambda value: value is None)


class ReportFigure(Out):
    ref: str
    title: str | None = None
    chart: ChartSpec


class AnalysisDatasetOut(Out):
    ref: str
    seq: int
    kind: str
    title: str
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool = False
    restricted: bool = False
    inputs: list[str] = Field(default_factory=list)
    sql: str | None = None
    summary: Any = None
    metric_version_ids: list[str] = Field(default_factory=list)
    time_column: str | None = None  # 按时间分组时的时间段列（据此画趋势图）
    window: Json | None = None
    compare: str | None = None
    time_grain: str | None = None  # 受治理查询的时间分组（ADR 0032）
    share_by: list[str] = Field(default_factory=list)  # 受治理查询的占比维度（ADR 0032）
    units: Json = Field(default_factory=dict)
    polarity: dict[str, Literal["up_good", "down_good"]] = Field(default_factory=dict)
    column_roles: dict[str, ColumnRole] = Field(default_factory=dict)
    charts: list[ChartSpec] = Field(default_factory=list)


class AnalysisDatasetLegacyOut(Out):
    """数字序号 GET 的原有完整数据集结构。"""

    ref: str
    kind: str
    title: str
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool
    meta: Json
    inputs: list[str]
    answer_id: str | None
    column_roles: dict[str, ColumnRole] = Field(default_factory=dict)


class AnalysisDatasetSource(Out):
    run_id: str
    ref: str


class AnalysisDatasetDetailOut(Out):
    ref: str
    kind: str
    title: str
    columns: list[str]
    row_count: int
    truncated: bool
    inputs: list[str]
    sql: str | None
    metric_version_ids: list[str]
    metric_codes: list[str]
    window: Json
    time_column: str | None
    units: Json
    polarity: dict[str, Literal["up_good", "down_good"]] = Field(default_factory=dict)
    column_roles: dict[str, ColumnRole] = Field(default_factory=dict)
    charts: list[ChartSpec] = Field(default_factory=list)
    summary_units: Json
    purpose: str | None
    answer_id: str | None
    created_at: str
    explore: bool
    assumption: bool
    partial: bool
    rerunnable: bool
    source: AnalysisDatasetSource | None
    meta: Json
    offset: int
    limit: int
    rows: list[list[Any]]
    total: int = Field(description="已保存的行数；truncated=true 时不代表来源数据全集")


class AnalysisDatasetRerunWindow(BaseModel):
    start: date
    end: date
    compare_start: date | None = None
    compare_end: date | None = None

    @model_validator(mode="after")
    def valid_range(self) -> "AnalysisDatasetRerunWindow":
        if self.start > self.end:
            raise ValueError(gettext("时间窗口的开始日期晚于结束日期"))
        if bool(self.compare_start) != bool(self.compare_end):
            raise ValueError(gettext("对比窗口需要同时提供 compare_start 与 compare_end"))
        if self.compare_start and self.compare_end and self.compare_start > self.compare_end:
            raise ValueError(gettext("对比窗口的开始日期晚于结束日期"))
        return self


class AnalysisDatasetRerunIn(BaseModel):
    window: AnalysisDatasetRerunWindow


class AnalysisReportOut(Out):
    skill_versions: list[SkillVersionRefOut] | None = Field(default=None, exclude_if=lambda value: value is None)


class SelectionOut(Out):
    kind: Literal["rows", "time_range", "members", "cells", "dataset", "message"]
    run_id: str = Field(default="", exclude_if=lambda value: value == "")
    answer_id: str = Field(default="", exclude_if=lambda value: value == "")
    dataset_ref: str = Field(default="", exclude_if=lambda value: value == "")
    component_id: str = Field(default="", exclude_if=lambda value: value == "")
    rows: list[int] = Field(default_factory=list, exclude_if=lambda value: not value)
    dimension: str = Field(default="", exclude_if=lambda value: value == "")
    members: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)
    time_from: str = Field(default="", exclude_if=lambda value: value == "")
    time_to: str = Field(default="", exclude_if=lambda value: value == "")
    quote: str = Field(default="", exclude_if=lambda value: value == "")
    label: str = Field(default="", exclude_if=lambda value: value == "")

    @model_validator(mode="before")
    @classmethod
    def _strip_none_fields(cls, raw: Any) -> Any:
        if isinstance(raw, dict):
            return {k: v for k, v in raw.items() if v is not None}
        return raw


class AnalysisRunOut(Out):
    id: str
    conversation_id: str
    turn: int
    question: str
    skills: list[str] = Field(default_factory=list)
    status: str
    trigger: str
    deliverable: Literal["report", "dashboard"] = "report"
    deliverable_options: Json | None = None  # 产出看板时：refresh_cron、max_cards
    dashboard_id: str | None = None
    dashboard: Json | None = None
    title: str | None = None
    verified: bool | None = None
    window: Json = Field(default_factory=dict)
    budget: Json = Field(default_factory=dict)
    usage: AnalysisUsageOut | None = None
    feedback_rating: Literal["up", "down"] | None = None
    feedback_note: str | None = None
    feedback_at: str | None = None
    selections: list[SelectionOut] = Field(default_factory=list)
    page_context: Json | None = None
    model_adapter: str | None = None
    model_choice: AnalysisModelChoice | None = None
    reasoning_effort: str | None = None
    error: str | None = None
    created_at: str
    finished_at: str | None = None
    task_id: str | None = None
    plan: Json | None = None
    report: AnalysisReportOut | None = None
    figures: list[ReportFigure] = Field(default_factory=list)
    answer: Json | None = None
    filter_alignment: list[FilterAlignmentOut] = Field(default_factory=list)
    verification: Json | None = None
    steps: list[AnalysisStepOut] | None = None
    live: AnalysisLiveOut | None = Field(
        default=None, description="运行中的实时过程（推理文字或正在执行的工具），只在运行中的完整详情里返回"
    )
    datasets: list[AnalysisDatasetOut] | None = None
    messages: list[AnalysisMessageOut] = Field(default_factory=list)
    parent_run_id: str | None = None
    confirmation_mode: Literal["auto", "always"] = "auto"
    proposal: AnalysisProposalOut | None = None
    pending: Json | None = Field(
        default=None,
        description=(
            "待确认内容；筛选澄清含完整 items:[{dimension, original, options:[str]}]，"
            "旧顶层 dimension/options 仅兼容首项；恢复时 answer 可提交 [{dimension, original, value}]。"
        ),
    )
    experience_candidates: list[ExperienceCandidate] = Field(default_factory=list)
    join_candidates: list[Json] = Field(default_factory=list)
    checkpoint_warnings: list[str] = Field(default_factory=list)
    confirmed_scope: Json = Field(default_factory=dict)
    confirmed_items: list[AnalysisProposalItem] = Field(default_factory=list)


class AnalysisConversationOut(Out):
    id: str
    title: str
    display_title: str | None = None
    question: str
    trigger: str = "manual"
    latest_run_id: str
    status: str
    turn_count: int
    archived_at: str | None = None
    created_at: str
    updated_at: str
    started_at: str | None = None
    finished_at: str | None = None


class AnalysisConversationDetailOut(AnalysisConversationOut):
    runs: list[AnalysisRunOut]


class CronPreviewOut(Out):
    expr: str
    timezone: str
    runs: list[str]
    error: str | None = None


class TaskDeliveryIn(BaseModel):
    """定时任务的报告就绪投递目标（ADR 0024）：只能选管理员标为可供任务选择的订阅。"""

    webhook_ids: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(default_factory=list, max_length=10)

    @field_validator("webhook_ids")
    @classmethod
    def distinct_targets(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))


class TaskDeliveryOut(Out):
    webhook_ids: list[str] = Field(default_factory=list)


class DeliveryTargetOut(BaseModel):
    """任务所有者只看到订阅名称，看不到地址与密钥（不放行额外字段）。"""

    id: str
    name: str


class AnalysisTaskOut(Out):
    id: str
    title: str
    question: str
    status: str
    schedule_cron: str | None = None
    paused_reason: str | None = None
    next_run_at: str | None = None
    last_run_id: str | None = None
    window: Json = Field(default_factory=dict)
    skills: list[str] = Field(default_factory=list)
    model_choice: AnalysisModelChoice | None = None
    reasoning_effort: str | None = None
    delivery: TaskDeliveryOut = Field(default_factory=TaskDeliveryOut)


class NotificationOut(Out):
    id: str
    kind: str
    title: str
    body: str | None = None
    link: str | None = None
    read_at: str | None = None
    created_at: str


# --- 资产档案页（ADR 0022） ---------------------------------------------------------


class DossierPersonOut(Out):
    id: str
    display_name: str


class LineageNoteOut(Out):
    """一句人话说明。column 为空是整张表的说明；stale 表示写说明之后字段的来源或表达式变了。"""

    id: str
    column: str | None = None
    text: str
    status: Literal["draft", "confirmed", "stale"]
    origin: Literal["model", "human"]
    confirmed_by: DossierPersonOut | None = None
    confirmed_at: str | None = None
    updated_at: str


class DossierSummaryOut(Out):
    """一句话说明：数据库表注释优先（source=comment）；没有注释时用说明（source=note，可能是待确认的草稿）。"""

    text: str | None = None
    source: Literal["comment", "note"] | None = None
    note: LineageNoteOut | None = None


class DossierTableRefOut(Out):
    """上游或下游的一张表。asset_id 为空：未采集，或当前用户无权查看（此时只给写法，不给注释）。"""

    asset_id: str | None = None
    ref: str
    comment: str | None = None
    datasource_kind: str | None = None
    columns: int = 0


class DossierMetricOut(Out):
    id: str
    code: str
    name: str
    version_id: str
    version_no: int
    status: str
    description: str | None = None
    role: Literal["base", "dependency", "join"]


class DossierAskerOut(Out):
    user: DossierPersonOut
    count: int
    last_asked_at: str
    # 问题原文只给本人与管理员
    last_question: str | None = None


class DossierAskedOut(Out):
    days: int = 30
    total: int = 0
    people: list[DossierAskerOut] = Field(default_factory=list)


class DossierSourceColumnOut(Out):
    asset_id: str | None = None
    ref: str
    column: str | None = None


class DossierFieldOut(Out):
    """本表一个字段的来历：来源字段、加工类型、表达式，以及（可能有的）人话说明。"""

    column: str
    comment: str | None = None
    relation: Literal["value_direct", "value_computed", "value_aggregated"] | None = None
    sources: list[DossierSourceColumnOut] = Field(default_factory=list)
    expression: str | None = None
    origin: str | None = None
    # 来历版本：来源字段与表达式的摘要。确认说明时原样带回，后端据此判断确认的是不是用户看到的那一版
    basis_hash: str | None = None
    note: LineageNoteOut | None = None


class DossierScriptOut(Out):
    """写入这张表的一段导入脚本。sql 只给能维护这张表的人（见 can_edit_notes），其他人为空。"""

    job_id: str
    batch_id: str | None = None
    filename: str
    statement_type: str | None = None
    line_start: int
    line_end: int
    sql: str | None = None
    imported_at: str


class DossierProducedOut(Out):
    """这张表是怎么产出的。kind=view 时定义在资产详情的 definition 里；write_mode 推断不出来就是空。"""

    kind: Literal["view", "script"]
    write_mode: Literal["overwrite", "append", "create"] | None = None
    scripts: list[DossierScriptOut] = Field(default_factory=list)


class AssetDossierOut(Out):
    asset: AssetOut
    comment: str | None = None
    domain: Json | None = None
    owner: DossierPersonOut | None = None
    summary: DossierSummaryOut
    column_count: int = 0
    upstream: list[DossierTableRefOut] = Field(default_factory=list)
    downstream: list[DossierTableRefOut] = Field(default_factory=list)
    metrics: list[DossierMetricOut] = Field(default_factory=list)
    asked: DossierAskedOut
    produced: DossierProducedOut | None = None
    fields: list[DossierFieldOut] = Field(default_factory=list)
    can_edit_notes: bool = False
    model_available: bool = False


class LineageNoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 空或不传：整张表的一句话说明
    column: str | None = Field(default=None, max_length=255)
    text: str = Field(min_length=1, max_length=500)
    # 用户确认时页面上显示的来历版本（DossierFieldOut.basis_hash）；与当前不一致返回 409，要求刷新核对
    expected_basis_hash: str | None = Field(default=None, max_length=128)
    # 用户看到的说明修订（LineageNoteOut.updated_at）；显式传 null 表示当时还没有说明。不传则不校验
    expected_updated_at: str | None = Field(default=None, max_length=64)


class LineageNoteGenerateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 不传：所有还没有已确认说明的字段
    columns: list[str] | None = Field(default=None, max_length=500)
    summary: bool = True


class LineageNoteGenerateOut(Out):
    notes: list[LineageNoteOut] = Field(default_factory=list)
    # 没有生成时的原因：no_model（没有可用模型）、policy（已关闭向模型发送代码片段）、nothing（没有需要写的字段）
    skipped: Literal["no_model", "policy", "nothing"] | None = None


# --- 认证扩展、白标、OIDC、TOTP 2FA 与个人访问令牌 --------------------------------


class AuthOkOut(Out):
    ok: bool = True


class PublicOidcOut(Out):
    enabled: bool
    provider_name: str
    authorize_url: str


class BrandingSettings(BaseModel):
    brand_name: str = Field(default="Avelis", min_length=1, max_length=80)
    brand_logo_url: str | None = Field(default=None, max_length=512)
    login_subtitle: str | None = Field(default=None, max_length=200)
    terms_url: str | None = Field(default=None, max_length=512)
    privacy_url: str | None = Field(default=None, max_length=512)


class PublicAuthConfigOut(Out):
    local_login_enabled: bool
    forward_auth_enabled: bool = False
    oidc: PublicOidcOut | None = None
    branding: BrandingSettings


class AdminOidcSettingsOut(Out):
    enabled: bool
    provider_name: str
    issuer_url: str
    client_id: str
    has_client_secret: bool
    client_secret_hint: str | None = None
    scopes: str
    auto_create_user: bool
    default_role: str


class AdminOidcSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    provider_name: str = Field(default="SSO", max_length=64)
    issuer_url: str = Field(default="", max_length=512)
    client_id: str = Field(default="", max_length=255)
    client_secret: str | None = Field(default=None, max_length=512, repr=False)
    clear_client_secret: bool = False
    scopes: str = Field(default="openid profile email", max_length=255)
    auto_create_user: bool = True
    default_role: str = Field(default="analyst", max_length=32)


class AdminAuthSettingsOut(Out):
    local_login_enabled: bool
    forward_auth_enabled: bool
    forward_auth_header: str
    forward_auth_auto_create: bool
    has_forward_auth_secret: bool
    forward_auth_secret_hint: str | None = None
    oidc: AdminOidcSettingsOut
    branding: BrandingSettings


class AdminAuthSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    local_login_enabled: bool = True
    forward_auth_enabled: bool = False
    forward_auth_header: str = Field(default="X-Forwarded-User", min_length=1, max_length=64)
    forward_auth_auto_create: bool = True
    forward_auth_secret: str | None = Field(default=None, max_length=512, repr=False)
    clear_forward_auth_secret: bool = False
    oidc: AdminOidcSettingsIn = Field(default_factory=AdminOidcSettingsIn)
    branding: BrandingSettings = Field(default_factory=BrandingSettings)


class TotpStatusOut(Out):
    enabled: bool
    enabled_at: str | None = None


class TotpEnrollOut(Out):
    secret: str
    otpauth_uri: str


class TotpCodeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=6, max_length=16)


class TotpDisableIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str | None = Field(default=None, max_length=128, repr=False)
    code: str | None = Field(default=None, max_length=16)


class TotpChallengeVerifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    challenge_token: str = Field(min_length=1, max_length=2048, repr=False)
    code: str = Field(min_length=6, max_length=16)


class PatOut(Out):
    id: str
    name: str
    prefix: str
    scopes: list[str]
    expires_at: str | None = None
    last_used_at: str | None = None
    revoked_at: str | None = None
    created_at: str


class PatCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=128)
    scopes: list[Literal["read", "write"]] = Field(default_factory=lambda: ["read"], min_length=1, max_length=4)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class PatCreatedOut(PatOut):
    token: str = Field(repr=False)


class VerifiedQueryCreateIn(BaseModel):
    domain_id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=200, pattern=r"\S")
    question: str = Field(min_length=1, max_length=4000, pattern=r"\S")
    sql_text: str = Field(min_length=1, max_length=20000, pattern=r"\S")
    dialect: str = Field(default="postgres", min_length=1, max_length=32)
    question_variants: list[str] = Field(default_factory=list, max_length=20)
    datasource_id: str | None = Field(default=None, max_length=64)
    metric_codes: list[str] = Field(default_factory=list, max_length=20)
    tags: list[str] = Field(default_factory=list, max_length=20)
    notes: str | None = Field(default=None, max_length=2000)
    source_answer_id: str | None = Field(default=None, max_length=64)
    source_run_id: str | None = Field(default=None, max_length=64)


class VerifiedQueryImportIn(BaseModel):
    domain_id: str = Field(min_length=1, max_length=64)
    csv_text: str = Field(max_length=2_000_000)
    dialect: str = Field(default="postgres", min_length=1, max_length=32)
    datasource_id: str | None = Field(default=None, max_length=64)
    dry_run: bool = True


class VerifiedQueryImportRowOut(Out):
    index: int
    status: Literal["would_create", "created", "duplicate", "invalid"]
    reason: str | None = None
    vqr_id: str | None = None
    duplicate_of: str | None = None
    title: str | None = None
    question: str | None = None


class VerifiedQueryImportSummaryOut(Out):
    total: int
    created: int
    would_create: int
    duplicate: int
    invalid: int


class VerifiedQueryImportOut(Out):
    dry_run: bool
    summary: VerifiedQueryImportSummaryOut
    rows: list[VerifiedQueryImportRowOut]


class VerifiedQueryUpdateIn(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200, pattern=r"\S")
    question: str | None = Field(default=None, min_length=1, max_length=4000, pattern=r"\S")
    sql_text: str | None = Field(default=None, min_length=1, max_length=20000, pattern=r"\S")
    dialect: str | None = Field(default=None, min_length=1, max_length=32)
    question_variants: list[str] | None = Field(default=None, max_length=20)
    datasource_id: str | None = Field(default=None, max_length=64)
    metric_codes: list[str] | None = Field(default=None, max_length=20)
    tags: list[str] | None = Field(default=None, max_length=20)
    notes: str | None = Field(default=None, max_length=2000)


class VerifiedQueryRejectIn(BaseModel):
    note: str = Field(min_length=1, max_length=1000, pattern=r"\S")


class VerifiedQueryOut(Out):
    id: str
    domain_id: str
    title: str
    question: str
    question_variants: list[str]
    sql_text: str
    dialect: str
    datasource_id: str | None = None
    metric_codes: list[str]
    tags: list[str]
    notes: str | None = None
    source_answer_id: str | None = None
    source_run_id: str | None = None
    status: Literal["draft", "pending_review", "approved", "rejected", "archived"]
    created_by: str
    created_at: str
    updated_at: str
    submitted_by: str | None = None
    submitted_at: str | None = None
    reviewed_by: str | None = None
    reviewed_at: str | None = None
    review_note: str | None = None
    approved_at: str | None = None


# --- MCP 模式（ADR 0023）--------------------------------------------------------------


class McpModesOut(BaseModel):
    context: bool
    delegation: bool


class McpToolOut(BaseModel):
    name: str
    mode: Literal["context", "delegation"]
    scope: str
    read_only: bool
    enabled: bool


class McpSettingsOut(BaseModel):
    service_enabled: bool
    modes: McpModesOut
    can_edit: bool
    tools: list[McpToolOut]


class McpSettingsIn(BaseModel):
    context: StrictBool | None = None
    delegation: StrictBool | None = None


# --- 共享看板（ADR 0025） -----------------------------------------------------------

DashboardRole = Literal["owner", "editor", "viewer", "admin"]
DashboardComponent = Literal["chart", "ranking", "compare", "table", "kpi", "text"]


class DashboardCardWindow(BaseModel):
    """fixed：用固定时的区间；rolling：保持区间长度，结束日与固定当天的间隔（lag_days）不变，对比区间同步平移。"""

    mode: Literal["fixed", "rolling"] = "fixed"
    span_days: int | None = Field(default=None, ge=1, le=3660)
    lag_days: int | None = Field(default=None, ge=0, le=3660)


class DashboardCardSource(BaseModel):
    """固定来源：问数回答，或分析运行里的受治理、探索数据集（序号 = D1、D2… 的数字）。"""

    type: Literal["answer", "dataset", "explore"]
    answer_id: str | None = Field(default=None, max_length=64)
    run_id: str | None = Field(default=None, max_length=64)
    dataset_seq: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def complete(self) -> DashboardCardSource:
        if self.type == "answer" and not self.answer_id:
            raise ValueError("answer source needs answer_id")
        if self.type in ("dataset", "explore") and not (self.run_id and self.dataset_seq):
            raise ValueError("dataset source needs run_id and dataset_seq")
        return self


class DashboardCardQueryOut(Out):
    datasource_id: str
    datasource: str | None = None
    engine: str | None = None
    sql: str


class DashboardRankingSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    measure: str | None = Field(default=None, max_length=255)
    order: Literal["asc", "desc"] | None = None
    limit: Literal[5, 10, 20] | None = None


class DashboardCompareSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    measure: str | None = Field(default=None, max_length=255)
    order: Literal["first_two", "highest_lowest"] | None = None


class DashboardPresentation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    components: list[DashboardComponent] = Field(min_length=1, max_length=5)
    chart_kind: str | None = Field(default=None, max_length=64)
    preference: Json | None = None
    ranking: DashboardRankingSettings | None = None
    compare: DashboardCompareSettings | None = None

    @model_validator(mode="after")
    def validate_components(self):
        if len(set(self.components)) != len(self.components) or (
            "text" in self.components and len(self.components) > 1
        ):
            raise ValueError("卡片组件不能重复，文字卡片不能绑定数据组件")
        if self.chart_kind and "chart" not in self.components:
            raise ValueError("指定图种时需要图表组件")
        if (self.ranking is not None and "ranking" not in self.components) or (
            self.compare is not None and "compare" not in self.components
        ):
            raise ValueError("设置需要对应的排名或对比组件")
        return self


class DashboardCardPresentation(DashboardPresentation):
    components: list[DashboardComponent] = Field(min_length=1, max_length=1)


class DashboardCardOut(Out):
    """卡片定义。无权读取时只公开编号、标题、访问状态和网格位置。"""

    model_config = ConfigDict(extra="ignore")

    id: str
    presentation: DashboardCardPresentation | None = None
    a2ui: list[Json] = Field(default_factory=list)
    title: str
    access: Literal["ok", "forbidden"] = "ok"
    x: int = 0
    y: int = 0
    width: int = Field(default=6, ge=1, le=12)
    height: int = Field(default=6, ge=1, le=24)
    note: str | None = None
    text: str | None = None  # 文字卡片
    source: DashboardCardSource | TemplateSourceOut | None = None
    query: DashboardCardQueryOut | None = None
    intent: Json | None = None
    metric_codes: list[str] = Field(default_factory=list)
    pinned_versions: dict[str, str] = Field(default_factory=dict)  # 口径代码 → 固定时的版本编号
    window: DashboardCardWindow | None = None
    date_linkable: bool | None = None
    date_linked: bool | None = None
    link_candidates: dict[str, list[str]] | None = None
    link_dimension: str | None = None
    link_targets: list[str] | None = None


class DashboardCardIn(BaseModel):
    """已有卡片按 id 合并。占位卡只可调整布局，可见卡还可编辑标题、说明及对应种类的内容。

    卡片的呈现方式和设置由 presentation 指定，来源、查询意图与口径由“固定到看板”设定。
    新建文字卡片使用 presentation.components = ["text"]。坐标和宽高均以网格为单位。
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    presentation: DashboardCardPresentation | None = None
    title: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=1000)
    x: int | None = Field(default=None, ge=0, le=11)
    y: int | None = Field(default=None, ge=0, le=999)
    width: int | None = Field(default=None, ge=1, le=12)
    height: int | None = Field(default=None, ge=1, le=24)
    text: str | None = Field(default=None, max_length=4000)
    window_mode: Literal["fixed", "rolling"] | None = None
    date_linked: StrictBool | None = None
    link_dimension: str | None = Field(default=None, min_length=1, max_length=255)
    link_targets: list[Annotated[str, Field(min_length=1, max_length=64)]] | None = Field(default=None, max_length=100)


class DashboardFiltersIn(BaseModel):
    """当前阅读会话的选择。仅按已保存的关联取数，不写入看板。"""

    model_config = ConfigDict(extra="forbid")

    start_date: date | None = None
    end_date: date | None = None
    source_card_id: str | None = Field(default=None, min_length=1, max_length=64)
    dimension: str | None = Field(default=None, min_length=1, max_length=255)
    value: str | None = Field(default=None, min_length=1, max_length=1024)


class DashboardShareIn(BaseModel):
    principal_type: Literal["user", "domain"]
    principal_id: str = Field(min_length=1, max_length=64)
    role: Literal["viewer", "editor"] = "viewer"


class DashboardShareOut(Out):
    principal_type: Literal["user", "domain"]
    principal_id: str
    principal_name: str
    role: Literal["viewer", "editor"]


class DashboardSharesIn(BaseModel):
    shares: list[DashboardShareIn] = Field(default_factory=list, max_length=100)


class DashboardDeliveryIn(BaseModel):
    webhook_ids: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(default_factory=list, max_length=10)

    @field_validator("webhook_ids")
    @classmethod
    def distinct_targets(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))


class DashboardRefreshSettingsIn(BaseModel):
    # 5 段 cron（业务时区）；为空表示只手动刷新
    refresh_cron: str | None = Field(default=None, max_length=64)
    delivery: DashboardDeliveryIn | None = None


class DashboardRefreshOut(Out):
    refresh_cron: str | None = None
    next_refresh_at: str | None = None
    paused_reason: str | None = None
    status: Literal["succeeded", "partial", "failed"] | None = None
    last_refreshed_at: str | None = None
    # card_id → {status: ok | forbidden | error, error_code, row_count, refreshed_at}
    cards: dict[str, Json] = Field(default_factory=dict)


class DashboardSummaryOut(Out):
    id: str
    title: str
    description: str | None = None
    owner: UserRefOut
    origin_run_id: str | None = None
    role: DashboardRole
    current_version: int
    card_count: int
    shared: bool = False
    refresh_cron: str | None = None
    refresh_status: Literal["succeeded", "partial", "failed"] | None = None
    last_refreshed_at: str | None = None
    updated_at: str | None = None


class DashboardOut(DashboardSummaryOut):
    cards: list[DashboardCardOut] = Field(default_factory=list)
    refresh: DashboardRefreshOut = Field(default_factory=DashboardRefreshOut)
    # 只有创建人能看到分享名单与投递目标
    shares: list[DashboardShareOut] | None = None
    delivery: TaskDeliveryOut | None = None
    created_at: str | None = None


class DashboardCreateIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)


class DashboardUpdateIn(BaseModel):
    base_version: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    cards: list[DashboardCardIn] = Field(default_factory=list)


class DashboardPinIn(BaseModel):
    """固定自己的问数回答、受治理数据集或已执行的探索查询，追加到画布底部。"""

    model_config = ConfigDict(extra="forbid")

    source: DashboardCardSource
    show_ui_step: int | None = Field(default=None, ge=1)
    presentation: DashboardPresentation | None = None
    title: str | None = Field(default=None, max_length=200)
    window_mode: Literal["fixed", "rolling"] = "fixed"
    width: int | None = Field(default=None, ge=1, le=12)
    height: int | None = Field(default=None, ge=1, le=24)


class DashboardRestoreIn(BaseModel):
    base_version: int = Field(ge=1)


class DashboardVersionOut(Out):
    version: int
    title: str
    card_count: int
    created_by: UserRefOut
    created_at: str | None = None
    restored_from: int | None = None


class DashboardCopyOut(Out):
    dashboard: DashboardOut
    skipped: int = 0  # 因读者无权查看而没有复制的卡片数


class DashboardCardDataOut(Out):
    """读者本人按自己的权限查到的卡片数据。status = forbidden 时不返回任何数据与查询意图。"""

    card_id: str
    selectable_dimension: str | None = None
    a2ui: list[Json] = Field(default_factory=list)
    status: Literal["ok", "forbidden", "error"]
    error_code: str | None = None
    message: str | None = None
    answer_id: str | None = None  # 本次取数生成或复用的问数回答，读者可打开查看依据
    explore: Json | None = None
    columns: list[str] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    units: Json = Field(default_factory=dict)
    polarity: dict[str, Literal["up_good", "down_good"]] = Field(default_factory=dict)
    column_roles: dict[str, ColumnRole] = Field(default_factory=dict)
    charts: list[ChartSpec] = Field(default_factory=list)
    freshness: Json = Field(default_factory=dict)
    sources: list[Json] = Field(default_factory=list)
    window: Json | None = None  # 解析后的 {start, end, compare_start?, compare_end?}
    # 口径代码 → {pinned, current}（版本编号）；version_changed = 任一口径当前版本与固定时不同
    metric_versions: dict[str, Json] = Field(default_factory=dict)
    version_changed: bool = False
    cache_hit: bool = False


class DashboardShareCandidateOut(Out):
    principal_type: Literal["user", "domain"]
    principal_id: str
    name: str


class DashboardRefreshJobOut(Out):
    job_id: str
