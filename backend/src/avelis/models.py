"""Avelis 元数据模型：四层。

身份层   稳定 ID，与名称分离：asset、asset_column、datasource、endpoint_alias
观察层   只追加：collection_run、asset_version、column_version、definition
推导层   可重算，带解析器版本：parse_result、lineage_edge、identity_link、column_fingerprint、grain
治理层   人工决定，只追加历史：domain、metric、metric_version、join_path、confirmation、
         change_set、change_event、impact、review_task、audit_event

上层只引用下层的具体版本或指纹；“当前”只是指针（current_version_id、superseded_at IS NULL）。

留底（ADR 0008）：观察层与治理层的历史表在数据库层只允许追加（触发器），并在提交时封入一条全局哈希链
（chain_seq / prev_hash / row_hash，由数据库写入，应用不赋值）。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    select,
)
from sqlalchemy import false as sa_false
from sqlalchemy import text as sa_text
from sqlalchemy import true as sa_true
from sqlalchemy.orm import Mapped, mapped_column

from avelis.db import Base, IdType, JsonType, LongText, UTCDateTime, new_id, utcnow


def pk() -> Mapped[str]:
    return mapped_column(IdType, primary_key=True, default=new_id)


def fk(target: str, nullable: bool = False, index: bool = True) -> Mapped:
    return mapped_column(IdType, ForeignKey(target), nullable=nullable, index=index)


def created() -> Mapped[datetime]:
    return mapped_column(UTCDateTime, default=utcnow, nullable=False)


class Chained:
    """在哈希链上的历史表。四列由提交时的封链触发器写入（见 avelis.history.integrity），应用只读。
    另有 inserted_xact（xid8，插入它的顶层事务号）由插入触发器写入，不映射到模型。"""

    chain_shard: Mapped[int] = mapped_column(SmallInteger, server_default="0", nullable=False)
    chain_seq: Mapped[int | None] = mapped_column(BigInteger)
    prev_hash: Mapped[str | None] = mapped_column(String(64))
    row_hash: Mapped[str | None] = mapped_column(String(64))


# --- 用户与权限 -------------------------------------------------------------------


class User(Base):
    __tablename__ = "app_user"
    __table_args__ = (UniqueConstraint("external_issuer", "external_sub", name="uq_app_user_external_identity"),)
    id: Mapped[str] = pk()
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    auth_provider: Mapped[str] = mapped_column(String(32), default="local", server_default="local", nullable=False)
    external_issuer: Mapped[str | None] = mapped_column(String(512), nullable=True)
    external_sub: Mapped[str | None] = mapped_column(String(255), nullable=True)
    totp_secret_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    totp_pending_secret_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false(), nullable=False)
    totp_enabled_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # 管理员创建或重置口令后，首次登录必须修改
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false(), nullable=False
    )
    password_changed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # 在此之前签发的访问令牌一律失效（改口令、重置口令、停用账号时更新）
    sessions_valid_after: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = created()


class SessionRevocation(Base):
    """注销或已轮换的 JWT，只记录随机编号与绝对过期时间。"""

    __tablename__ = "session_revocation"
    jti: Mapped[str] = mapped_column(String(32), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, index=True)


class PersonalAccessToken(Base):
    """个人访问令牌（PAT）：只存 SHA-256 摘要与短前缀，支持细粒度 scope 与吊销。"""

    __tablename__ = "personal_access_token"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = fk("app_user.id")
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    token_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    scopes: Mapped[list[str]] = mapped_column(JsonType, default=list, server_default="[]", nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = created()


class UserRole(Base):
    """全局角色：admin 管理员、steward 维护者、reviewer 复核者、analyst 查询者。"""

    __tablename__ = "user_role"
    __table_args__ = (UniqueConstraint("user_id", "role"),)
    id: Mapped[str] = pk()
    user_id: Mapped[str] = fk("app_user.id")
    role: Mapped[str] = mapped_column(String(32), nullable=False)


class Domain(Base):
    __tablename__ = "domain"
    id: Mapped[str] = pk()
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    owner_id: Mapped[str] = fk("app_user.id")
    # 示例问题（ADR 0010）：[{text, mode}]，mode 为 ask、analysis 或 both；由业务域负责人、维护者维护
    example_questions: Mapped[list] = mapped_column(JsonType, default=list, server_default="[]", nullable=False)
    created_at: Mapped[datetime] = created()


class DomainMember(Base):
    """业务域成员：owner 负责人、maintainer 维护者、viewer 可查询。成员才能检索和查询该域的资产与口径。"""

    __tablename__ = "domain_member"
    __table_args__ = (UniqueConstraint("domain_id", "user_id"),)
    id: Mapped[str] = pk()
    domain_id: Mapped[str] = fk("domain.id")
    user_id: Mapped[str] = fk("app_user.id")
    role: Mapped[str] = mapped_column(String(16), nullable=False)


# --- 数据源（身份层） -------------------------------------------------------------


class Datasource(Base):
    __tablename__ = "datasource"
    id: Mapped[str] = pk()
    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)  # starrocks | mysql | fake
    host: Mapped[str] = mapped_column(String(255), nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False)
    options: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    is_test_adapter: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    server_identity: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    collect_interval_minutes: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    # 探索查询开关（ADR 0009 第 6 点）：默认开启，管理员可按数据源关闭；引擎没有探索档案时开启也不可用
    allow_exploration: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true(), nullable=False)
    created_by: Mapped[str | None] = fk("app_user.id", nullable=True)
    created_at: Mapped[datetime] = created()


class DatasourceCredential(Base):
    """口令只以密文存储，接口永不回传。purpose：collect 采集、query 只读查询。"""

    __tablename__ = "datasource_credential"
    __table_args__ = (UniqueConstraint("datasource_id", "purpose"),)
    id: Mapped[str] = pk()
    datasource_id: Mapped[str] = fk("datasource.id")
    purpose: Mapped[str] = mapped_column(String(16), nullable=False)
    username: Mapped[str] = mapped_column(String(128), nullable=False)
    secret_enc: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = created()


class EndpointAlias(Base):
    """同一个数据库在不同网络位置的地址（如 StarRocks 看到 db-mysql:3306，采集器看到 127.0.0.1:13306）。"""

    __tablename__ = "endpoint_alias"
    __table_args__ = (UniqueConstraint("host", "port"),)
    id: Mapped[str] = pk()
    datasource_id: Mapped[str] = fk("datasource.id")
    host: Mapped[str] = mapped_column(String(255), nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = fk("app_user.id", nullable=True)
    created_at: Mapped[datetime] = created()


# --- 资产身份 ---------------------------------------------------------------------


class Asset(Base):
    """资产身份。名称只是当前属性；身份判定见 avelis.collect.identity。"""

    __tablename__ = "asset"
    __table_args__ = (Index("ix_asset_name", "datasource_id", "catalog_name", "db_name", "name"),)
    id: Mapped[str] = pk()
    datasource_id: Mapped[str] = fk("datasource.id", index=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    catalog_name: Mapped[str] = mapped_column(String(128), nullable=False)
    db_name: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    physical_id: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    domain_id: Mapped[str | None] = fk("domain.id", nullable=True)
    current_version_id: Mapped[str | None] = mapped_column(IdType)
    first_seen_at: Mapped[datetime] = created()
    last_seen_at: Mapped[datetime] = created()
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class AssetColumn(Base):
    """字段身份。字段消失后再出现视为新字段（新 ID），不会沿用旧确认。"""

    __tablename__ = "asset_column"
    __table_args__ = (Index("ix_asset_column_name", "asset_id", "name"),)
    id: Mapped[str] = pk()
    asset_id: Mapped[str] = fk("asset.id", index=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    first_seen_at: Mapped[datetime] = created()
    last_seen_at: Mapped[datetime] = created()
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


# --- 观察层（只追加） -------------------------------------------------------------


class CollectionRun(Base):
    __tablename__ = "collection_run"
    id: Mapped[str] = pk()
    datasource_id: Mapped[str] = fk("datasource.id")
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    started_at: Mapped[datetime] = created()
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    previous_run_id: Mapped[str | None] = mapped_column(IdType)
    snapshot_hash: Mapped[str | None] = mapped_column(String(64))
    stats: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    triggered_by: Mapped[str | None] = fk("app_user.id", nullable=True)


class AssetVersion(Chained, Base):
    """资产的一次观察结果。内容哈希不变时只更新 last_seen，不产生新版本（重复采集幂等）。"""

    __tablename__ = "asset_version"
    __table_args__ = (
        UniqueConstraint("asset_id", "version_no"),
        UniqueConstraint("chain_shard", "chain_seq", name="uq_asset_version_chain_shard_seq"),
    )
    id: Mapped[str] = pk()
    asset_id: Mapped[str] = fk("asset.id")
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    observed_run_id: Mapped[str] = fk("collection_run.id", index=False)
    last_seen_run_id: Mapped[str] = mapped_column(IdType, nullable=False)
    observed_at: Mapped[datetime] = created()
    last_seen_at: Mapped[datetime] = created()
    superseded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    catalog_name: Mapped[str] = mapped_column(String(128), nullable=False)
    db_name: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    table_model: Mapped[str | None] = mapped_column(String(32))
    key_columns: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    unique_keys: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    comment: Mapped[str | None] = mapped_column(Text)
    properties: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class ColumnVersion(Chained, Base):
    __tablename__ = "column_version"
    __table_args__ = (UniqueConstraint("chain_shard", "chain_seq", name="uq_column_version_chain_shard_seq"),)
    id: Mapped[str] = pk()
    asset_version_id: Mapped[str] = fk("asset_version.id")
    column_id: Mapped[str] = fk("asset_column.id")
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    data_type: Mapped[str] = mapped_column(String(255), nullable=False)
    nullable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    comment: Mapped[str | None] = mapped_column(Text)
    is_key: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class Definition(Chained, Base):
    """视图等对象的定义原文与规范化指纹（只改格式不改变指纹）。"""

    __tablename__ = "definition"
    __table_args__ = (UniqueConstraint("chain_shard", "chain_seq", name="uq_definition_chain_shard_seq"),)
    id: Mapped[str] = pk()
    asset_version_id: Mapped[str] = fk("asset_version.id")
    dialect: Mapped[str] = mapped_column(String(32), nullable=False)
    raw_sql: Mapped[str] = mapped_column(LongText, nullable=False)
    canonical_sql: Mapped[str | None] = mapped_column(LongText)
    canonical_hash: Mapped[str] = mapped_column(String(64), nullable=False)


# --- 推导层（可重算） -------------------------------------------------------------


class ParseResult(Base):
    __tablename__ = "parse_result"
    __table_args__ = (UniqueConstraint("definition_id", "parser_version"),)
    id: Mapped[str] = pk()
    definition_id: Mapped[str] = fk("definition.id", index=False)
    parser_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # ok | partial | unsupported | failed
    reason: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    created_at: Mapped[datetime] = created()


class LineageEdge(Chained, Base):
    """列级血缘。relation 区分取值（value_*）与影响（filter / join_key / group_by）。
    origin：parsed 数据库定义解析、manual 人工、import 导入代码解析、model_confirmed 模型候选经人工确认。
    模型候选在确认前只存在于 candidate_edge，不进入本表。导入的边是“设计时血缘”，目标可以是未采集的表
    （target_asset_id 为空，target_ref 记录写法），不参与字段推导指纹，不覆盖数据库观察到的定义。"""

    __tablename__ = "lineage_edge"
    __table_args__ = (
        Index("ix_lineage_target", "target_asset_id", "status"),
        Index("ix_lineage_source", "source_asset_id", "status"),
        UniqueConstraint("chain_shard", "chain_seq", name="uq_lineage_edge_chain_shard_seq"),
    )
    id: Mapped[str] = pk()
    origin: Mapped[str] = mapped_column(String(32), nullable=False)
    parse_result_id: Mapped[str | None] = mapped_column(IdType)
    target_asset_id: Mapped[str | None] = mapped_column(IdType)
    target_ref: Mapped[str | None] = mapped_column(String(512))
    import_job_id: Mapped[str | None] = mapped_column(IdType, index=True)
    target_asset_version_id: Mapped[str | None] = mapped_column(IdType)
    target_column: Mapped[str | None] = mapped_column(String(255))
    source_asset_id: Mapped[str | None] = mapped_column(IdType)
    source_ref: Mapped[str] = mapped_column(String(512), nullable=False)
    source_column: Mapped[str | None] = mapped_column(String(255))
    relation: Mapped[str] = mapped_column(String(32), nullable=False)
    expression: Mapped[str | None] = mapped_column(LongText)
    attributes: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_by: Mapped[str | None] = mapped_column(IdType)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created()
    superseded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class IdentityLink(Base):
    """外部表 / Catalog 表 → 他库真实表的身份映射。只按端点（含别名）+ 库表 + 列结构匹配。"""

    __tablename__ = "identity_link"
    id: Mapped[str] = pk()
    source_asset_id: Mapped[str] = fk("asset.id")
    target_asset_id: Mapped[str | None] = fk("asset.id", nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # confirmed | candidate | mismatch | unresolved
    method: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    column_match: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    created_at: Mapped[datetime] = created()
    superseded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class ColumnFingerprint(Base):
    """字段推导指纹：上游字段身份 + 表达式 + 影响条件。人工确认与指标版本都绑定它。"""

    __tablename__ = "column_fingerprint"
    __table_args__ = (Index("ix_fp_current", "asset_id", "column_name", "superseded_at"),)
    id: Mapped[str] = pk()
    asset_id: Mapped[str] = mapped_column(IdType, nullable=False)
    column_name: Mapped[str] = mapped_column(String(255), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # ok | broken | unknown
    reason: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    run_id: Mapped[str | None] = mapped_column(IdType)
    computed_at: Mapped[datetime] = created()
    superseded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Grain(Base):
    """粒度：observed 数据库观察、parsed 解析、declared 人工声明。
    声明的粒度绑定声明时的键列指纹，键列指纹变化即失效。"""

    __tablename__ = "grain"
    id: Mapped[str] = pk()
    asset_id: Mapped[str] = fk("asset.id")
    asset_version_id: Mapped[str] = mapped_column(IdType, nullable=False)
    columns: Mapped[list] = mapped_column(JsonType, nullable=False)
    origin: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="unverified", nullable=False)
    column_fingerprints: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    verify_detail: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    declared_by: Mapped[str | None] = mapped_column(IdType)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created()
    superseded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


# --- 治理层 -----------------------------------------------------------------------


class Confirmation(Base):
    """人工确认的字段业务含义，绑定字段推导指纹；指纹变化后不再生效。"""

    __tablename__ = "confirmation"
    id: Mapped[str] = pk()
    asset_id: Mapped[str] = fk("asset.id")
    column_name: Mapped[str] = mapped_column(String(255), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    meaning: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    confirmed_by: Mapped[str] = fk("app_user.id", index=False)
    created_at: Mapped[datetime] = created()
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class LineageNote(Base):
    """资产档案页的人话说明（ADR 0022）：column_name 为空串时是整张表的一句话说明，否则是该字段“怎么加工”。
    模型生成的是 draft，负责人确认或自己写的是 confirmed；basis_hash 记录写说明时字段的来源与表达式，
    读取时与当前血缘不一致即视为 stale（需要重新确认）。每个（资产，字段）只保留当前一条，改动记入审计。"""

    __tablename__ = "lineage_note"
    __table_args__ = (UniqueConstraint("asset_id", "column_name"),)
    id: Mapped[str] = pk()
    asset_id: Mapped[str] = fk("asset.id", index=False)
    column_name: Mapped[str] = mapped_column(String(255), default="", server_default="", nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # draft | confirmed
    origin: Mapped[str] = mapped_column(String(16), nullable=False)  # model | human
    basis_hash: Mapped[str | None] = mapped_column(String(64))
    model_adapter: Mapped[str | None] = mapped_column(String(64))
    created_by: Mapped[str | None] = fk("app_user.id", nullable=True, index=False)
    confirmed_by: Mapped[str | None] = fk("app_user.id", nullable=True, index=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = created()


class Metric(Base):
    __tablename__ = "metric"
    id: Mapped[str] = pk()
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    aliases: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    ai_context: Mapped[dict] = mapped_column(JsonType, default=dict, server_default="{}", nullable=False)
    domain_id: Mapped[str] = fk("domain.id")
    owner_id: Mapped[str] = fk("app_user.id")
    created_by: Mapped[str] = fk("app_user.id", index=False)
    created_at: Mapped[datetime] = created()


class MetricVersion(Base):
    """指标版本。状态：draft 草稿 → pending_review 待复核 → published 已发布 → affected 受影响
    → retired 失效；published → archived 归档；pending_review → rejected 驳回。
    dependency 记录提交时每个依赖字段的推导指纹；指纹不一致就不能按此版本问数。"""

    __tablename__ = "metric_version"
    __table_args__ = (UniqueConstraint("metric_id", "version_no"),)
    id: Mapped[str] = pk()
    metric_id: Mapped[str] = fk("metric.id")
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    # base：基于一张资产的度量；derived：由组成指标按公式计算（expression 存公式，components 锁定组成版本）
    kind: Mapped[str] = mapped_column(String(16), default="base", server_default="base", nullable=False)
    base_asset_id: Mapped[str | None] = fk("asset.id", nullable=True, index=False)
    expression: Mapped[str] = mapped_column(Text, nullable=False)
    components: Mapped[list] = mapped_column(JsonType, default=list, server_default="[]", nullable=False)
    time_column: Mapped[str] = mapped_column(String(255), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    # 时间语义默认沿用日粒度累加；编码日期键必须显式声明格式
    time_format: Mapped[str | None] = mapped_column(String(16))
    data_grain: Mapped[str] = mapped_column(String(8), default="day", server_default="day", nullable=False)
    time_aggregation: Mapped[str] = mapped_column(String(8), default="sum", server_default="sum", nullable=False)
    value_kind: Mapped[str | None] = mapped_column(String(8))
    polarity: Mapped[str | None] = mapped_column(String(8))
    filters: Mapped[str | None] = mapped_column(Text)
    dimensions: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    joins: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    grain: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    dedupe_basis: Mapped[str | None] = mapped_column(Text)
    # 单位（ADR 0009）：如 元、单、人；unit_scale 是列本身的倍数（列已是“万元”时为 10000）。缺单位的口径列入治理待补
    unit: Mapped[str | None] = mapped_column(String(16))
    unit_scale: Mapped[int] = mapped_column(BigInteger, default=1, server_default="1", nullable=False)
    # 变化显著性阈值（ADR 0009 第 7 点）：为空时用系统默认；只影响分析判断，不计入依赖指纹
    material_change_ratio: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))
    dependency: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    dependency_fingerprint: Mapped[str | None] = mapped_column(String(64))
    asset_versions: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    publish_check: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    status_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = fk("app_user.id", index=False)
    created_at: Mapped[datetime] = created()
    submitted_by: Mapped[str | None] = mapped_column(IdType)
    submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    reviewed_by: Mapped[str | None] = mapped_column(IdType)
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    review_note: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    retired_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class MetricVersionTransition(Chained, Base):
    """状态转换历史（只追加）。actor_id 为空表示系统（采集后的影响分析）。"""

    __tablename__ = "metric_version_transition"
    __table_args__ = (
        UniqueConstraint("chain_shard", "chain_seq", name="uq_metric_version_transition_chain_shard_seq"),
    )
    id: Mapped[str] = pk()
    metric_version_id: Mapped[str] = fk("metric_version.id")
    from_status: Mapped[str | None] = mapped_column(String(16))
    to_status: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(IdType)
    reason: Mapped[str | None] = mapped_column(Text)
    at: Mapped[datetime] = created()


class JoinPath(Base):
    """批准的关联路径。基数由粒度推出；跨域路径要两个域的负责人都批准。"""

    __tablename__ = "join_path"
    id: Mapped[str] = pk()
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    left_asset_id: Mapped[str] = fk("asset.id", index=False)
    left_columns: Mapped[list] = mapped_column(JsonType, nullable=False)
    right_asset_id: Mapped[str] = fk("asset.id", index=False)
    right_columns: Mapped[list] = mapped_column(JsonType, nullable=False)
    cardinality: Mapped[str] = mapped_column(String(8), nullable=False)  # n1 | 1n | 11 | nn | unknown
    cardinality_basis: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # pending | approved | rejected | affected
    dependency: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    source: Mapped[dict | None] = mapped_column(JsonType)
    created_by: Mapped[str] = fk("app_user.id", index=False)
    created_at: Mapped[datetime] = created()


class JoinPathApproval(Base):
    __tablename__ = "join_path_approval"
    __table_args__ = (UniqueConstraint("join_path_id", "domain_id"),)
    id: Mapped[str] = pk()
    join_path_id: Mapped[str] = fk("join_path.id", index=False)
    domain_id: Mapped[str] = fk("domain.id", index=False)
    user_id: Mapped[str] = fk("app_user.id", index=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    at: Mapped[datetime] = created()


class ChangeSet(Chained, Base):
    """一次采集发现的全部变化。window_start / window_end 是可确认的生效区间。"""

    __tablename__ = "change_set"
    __table_args__ = (UniqueConstraint("chain_shard", "chain_seq", name="uq_change_set_chain_shard_seq"),)
    id: Mapped[str] = pk()
    run_id: Mapped[str] = fk("collection_run.id")
    datasource_id: Mapped[str] = fk("datasource.id", index=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # open | resolved
    summary: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    window_start: Mapped[datetime | None] = mapped_column(UTCDateTime)
    window_end: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    created_at: Mapped[datetime] = created()
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class ChangeEvent(Chained, Base):
    __tablename__ = "change_event"
    __table_args__ = (UniqueConstraint("chain_shard", "chain_seq", name="uq_change_event_chain_shard_seq"),)
    id: Mapped[str] = pk()
    change_set_id: Mapped[str] = fk("change_set.id")
    asset_id: Mapped[str | None] = mapped_column(IdType)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    column_name: Mapped[str | None] = mapped_column(String(255))
    before: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    after: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    # 归因到数据库用户（插入时写定）：actor_db_user 只在 matched 时有值；attribution_status 见
    # avelis.collect.attribution；attribution 记录来源、窗口、匹配依据、候选语句与原因
    actor_db_user: Mapped[str | None] = mapped_column(String(128), index=True)
    attribution_status: Mapped[str] = mapped_column(
        String(16), default="unsupported", server_default="unsupported", nullable=False
    )
    attribution: Mapped[dict] = mapped_column(JsonType, default=dict, server_default="{}", nullable=False)
    created_at: Mapped[datetime] = created()


class Impact(Base):
    __tablename__ = "impact"
    id: Mapped[str] = pk()
    change_set_id: Mapped[str] = fk("change_set.id")
    object_type: Mapped[str] = mapped_column(String(32), nullable=False)
    object_id: Mapped[str] = mapped_column(IdType, nullable=False)
    level: Mapped[str] = mapped_column(String(24), nullable=False)  # affected | possibly_affected
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    path: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    created_at: Mapped[datetime] = created()


class ReviewTask(Base):
    """复核任务。resolution：restored 已恢复原定义、new_version 发布新口径、retired 停用、
    rebound 确认含义不变并以新版本承接。"""

    __tablename__ = "review_task"
    id: Mapped[str] = pk()
    change_set_id: Mapped[str] = fk("change_set.id")
    object_type: Mapped[str] = mapped_column(String(32), nullable=False)
    object_id: Mapped[str] = mapped_column(IdType, nullable=False)
    assignee_id: Mapped[str] = fk("app_user.id")
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # open | resolved
    resolution: Mapped[str | None] = mapped_column(String(16))
    linked_metric_version_id: Mapped[str | None] = mapped_column(IdType)
    note: Mapped[str | None] = mapped_column(Text)
    resolved_by: Mapped[str | None] = mapped_column(IdType)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = created()


# --- 运行与审计 -------------------------------------------------------------------


class Job(Base):
    """后台任务。事实来源是这张表；Redis 只用于唤醒 worker。"""

    __tablename__ = "job"
    __table_args__ = (
        Index("ix_job_status", "status", "created_at"),
        Index("ix_job_running_lease", "lease_until", postgresql_where=sa_text("status = 'running'")),
    )
    id: Mapped[str] = pk()
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # queued | running | succeeded | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    worker_id: Mapped[str | None] = mapped_column(String(128))
    lease_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    result: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(IdType)
    created_at: Mapped[datetime] = created()
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


def hold_job(*criteria):
    """业务事务核对执行权时读取并锁住 Job（FOR KEY SHARE）。

    与回收器的 FOR UPDATE 互斥：核对之后，作业在本事务结束前不会被回收或重新排队；
    但不挡续租与停机交还——它们只改租约列，取 FOR NO KEY UPDATE。采集写入、导入落库与提交时封链
    这类长事务因此不会让租约过期。事务里改了 Job 行，锁会升级为 NO KEY UPDATE，应尽快提交。
    """
    return select(Job).where(*criteria).with_for_update(read=True, key_share=True)


class AuditEvent(Chained, Base):
    """审计（只追加）。记录真实操作者。"""

    __tablename__ = "audit_event"
    __table_args__ = (
        Index("ix_audit_object", "object_type", "object_id"),
        UniqueConstraint("chain_shard", "chain_seq", name="uq_audit_event_chain_shard_seq"),
    )
    id: Mapped[str] = pk()
    at: Mapped[datetime] = created()
    actor_id: Mapped[str | None] = mapped_column(IdType)
    actor_name: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    object_type: Mapped[str] = mapped_column(String(32), nullable=False)
    object_id: Mapped[str | None] = mapped_column(IdType)
    detail: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)


class WebhookSubscription(Base):
    """管理员配置的治理事件订阅；签名密钥只存密文。"""

    __tablename__ = "webhook_subscription"
    id: Mapped[str] = pk()
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    event_types: Mapped[list[str]] = mapped_column(JsonType, default=list, server_default="[]", nullable=False)
    outcomes: Mapped[list[str] | None] = mapped_column(JsonType)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true(), nullable=False)
    # 可供定时任务选择（ADR 0024）：打开后只接收选择了它的任务的报告就绪事件
    task_selectable: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false(), nullable=False)
    secret_enc: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str | None] = fk("app_user.id", nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=sa_text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, server_default=sa_text("CURRENT_TIMESTAMP"), nullable=False
    )


class EventOutbox(Base):
    """与审计同事务写入的投递快照；不引用审计行，避免阻碍历史保留期清理。"""

    __tablename__ = "event_outbox"
    __table_args__ = (
        UniqueConstraint("subscription_id", "event_id"),
        CheckConstraint("status IN ('pending', 'delivered', 'dead')", name="status"),
        CheckConstraint("attempts >= 0", name="attempts_nonnegative"),
        Index("ix_event_outbox_due", "status", "next_attempt_at"),
    )
    id: Mapped[str] = pk()
    event_id: Mapped[str] = mapped_column(IdType, nullable=False)
    subscription_id: Mapped[str] = mapped_column(
        IdType, ForeignKey("webhook_subscription.id", ondelete="CASCADE"), index=True, nullable=False
    )
    payload: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=sa_text("CURRENT_TIMESTAMP"), nullable=False
    )
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=sa_text("CURRENT_TIMESTAMP"), nullable=False
    )
    delivered_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    dead_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class HistoryChainHead(Base):
    """每个分片一行，id 是分片号（0–15）。封链时只锁本分片的链头。"""

    __tablename__ = "history_chain_head"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    last_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class HistoryMark(Chained, Base):
    """历史行上状态列的一次合法变化（如 superseded_at 由空变为非空），由只追加触发器写入。
    old_value 是封链时的值，核验时用它还原封链内容；new_value 必须等于该列的当前值。"""

    __tablename__ = "history_mark"
    __table_args__ = (
        Index("ix_history_mark_row", "table_name", "row_id"),
        UniqueConstraint("chain_shard", "chain_seq", name="uq_history_mark_chain_shard_seq"),
    )
    id: Mapped[str] = pk()
    table_name: Mapped[str] = mapped_column(String(64), nullable=False)
    row_id: Mapped[str] = mapped_column(IdType, nullable=False)
    column_name: Mapped[str] = mapped_column(String(64), nullable=False)
    old_value: Mapped[dict | None] = mapped_column(JsonType)
    new_value: Mapped[dict | None] = mapped_column(JsonType)
    at: Mapped[datetime] = created()


class HistoryAnchor(Chained, Base):
    """清理锚点：保留期清理在链上留下的记录。gaps 登记因本次清理形成的序号空洞及两端哈希，
    剩余的链据此仍可核验。"""

    __tablename__ = "history_anchor"
    __table_args__ = (UniqueConstraint("chain_shard", "chain_seq", name="uq_history_anchor_chain_shard_seq"),)
    id: Mapped[str] = pk()
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # purge
    at: Mapped[datetime] = created()
    cutoff: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    retention_days: Mapped[int] = mapped_column(Integer, nullable=False)
    counts: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    gaps: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    actor_name: Mapped[str] = mapped_column(String(64), nullable=False)


class AskThread(Base):
    """问数会话。LangGraph 的会话状态（含追问中断）存于 avelis_agent 模式，按 thread id 关联。"""

    __tablename__ = "ask_thread"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = fk("app_user.id")
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # active | waiting | closed
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = created()


class Answer(Base):
    """一次问数的完整依据：问题、意图、计划、SQL、指标版本、资产版本、执行结果。
    可追溯 ≠ 可复现：不保存数据快照。"""

    __tablename__ = "answer"
    __table_args__ = (
        Index("ix_answer_user", "asked_by", "asked_at"),
        Index("ix_answer_origin_key", "asked_by", "origin_key"),
    )
    id: Mapped[str] = pk()
    question: Mapped[str] = mapped_column(Text, nullable=False)
    thread_id: Mapped[str | None] = mapped_column(IdType, index=True)
    asked_by: Mapped[str] = fk("app_user.id", index=False)
    asked_at: Mapped[datetime] = created()
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # answered | blocked | clarify | denied | error
    model_adapter: Mapped[str] = mapped_column(String(64), nullable=False)
    intent: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    plan: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    sql: Mapped[str | None] = mapped_column(LongText)
    metric_version_ids: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    evidence: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    result: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    message: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(String(32))
    freshness: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    executed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    cache_hit: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    recheck_status: Mapped[str | None] = mapped_column(String(32))
    steps: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    explanation: Mapped[str | None] = mapped_column(Text)
    explanation_source: Mapped[str | None] = mapped_column(String(32))
    feedback_rating: Mapped[str | None] = mapped_column(String(8), nullable=True)  # up | down
    feedback_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    feedback_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    feedback_by: Mapped[str | None] = fk("app_user.id", nullable=True, index=False)
    # ask：用户提问；mcp：MCP ask_metric（可固定到看板）；dashboard：看板卡片按读者权限取数（ADR 0025）。
    # 问数历史只列 ask
    origin: Mapped[str] = mapped_column(String(16), default="ask", server_default="ask", nullable=False)
    # 看板取数的复用键（看板、卡片、内容版本、解析后的时间窗口的摘要）；问数为空
    origin_key: Mapped[str | None] = mapped_column(String(64), nullable=True)


# --- 导入血缘（M2） ---------------------------------------------------------------


class ImportBatch(Base):
    """一次批量导入；解析进度独立提交，正式替换在同一事务中完成。"""

    __tablename__ = "import_batch"
    __table_args__ = (Index("ix_import_batch_created", "created_at"),)
    id: Mapped[str] = pk()
    datasource_id: Mapped[str] = fk("datasource.id", index=False)
    default_db: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), default="queued", nullable=False)
    progress: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    stats: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    options: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    notes: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    job_id: Mapped[str | None] = fk("job.id", nullable=True, index=False)
    created_by: Mapped[str] = fk("app_user.id", index=False)
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = created()
    error: Mapped[str | None] = mapped_column(Text)


class ImportJob(Base):
    """批次内一个文件的版本；来源键只允许一个当前版本，历史原文与决定保留。"""

    __tablename__ = "import_job"
    __table_args__ = (
        Index(
            "ix_import_job_current_source",
            "datasource_id",
            "source_key",
            unique=True,
            postgresql_where=sa_text("status <> 'superseded'"),
        ),
        Index("ix_import_job_content", "datasource_id", "content_hash"),
    )
    id: Mapped[str] = pk()
    batch_id: Mapped[str | None] = fk("import_batch.id", nullable=True)
    source_key: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    superseded_by: Mapped[str | None] = fk("import_job.id", nullable=True, index=False)
    datasource_id: Mapped[str] = fk("datasource.id", index=False)
    source_type: Mapped[str] = mapped_column(String(16), nullable=False)  # sql | python | shell | code | dbt
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    language: Mapped[str] = mapped_column(String(32), nullable=False)
    dialect: Mapped[str] = mapped_column(String(32), nullable=False)
    default_db: Mapped[str | None] = mapped_column(String(128))
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # needs_params | needs_review | done | superseded
    params: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    stats: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    model_adapter: Mapped[str | None] = mapped_column(String(64))
    model_payload: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    created_by: Mapped[str] = fk("app_user.id", index=False)
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = created()


class ImportSource(Base):
    __tablename__ = "import_source"
    id: Mapped[str] = pk()
    job_id: Mapped[str] = fk("import_job.id")
    content: Mapped[str] = mapped_column(LongText, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class ExtractedStatement(Base):
    """从导入内容中抽出的一段：SQL 语句、内嵌 SQL，或确定性解析覆盖不到的代码片段。"""

    __tablename__ = "extracted_statement"
    __table_args__ = (Index("ix_statement_job_status", "job_id", "status"),)
    id: Mapped[str] = pk()
    job_id: Mapped[str] = fk("import_job.id")
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    line_start: Mapped[int] = mapped_column(Integer, nullable=False)
    line_end: Mapped[int] = mapped_column(Integer, nullable=False)
    method: Mapped[str] = mapped_column(String(16), nullable=False)  # sql | python_ast | shell | unrecognized
    raw_text: Mapped[str] = mapped_column(LongText, nullable=False)
    text_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    writes: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    sql_text: Mapped[str | None] = mapped_column(LongText)
    statement_type: Mapped[str | None] = mapped_column(String(32))
    target_ref: Mapped[str | None] = mapped_column(String(512))
    placeholders: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)


class CandidateEdge(Base):
    """导入产生的边。origin：parsed 确定性解析（直接写入血缘，可修改）、model 模型推断（必须人工处理）。
    status：intermediate 中间段、written 已写入、pending 待处理、accepted 已接受、modified 修改后接受、
    rejected 已驳回、superseded。"""

    __tablename__ = "candidate_edge"
    __table_args__ = (Index("ix_candidate_job_status", "job_id", "status"),)
    id: Mapped[str] = pk()
    job_id: Mapped[str] = fk("import_job.id", index=False)
    statement_id: Mapped[str | None] = mapped_column(IdType)
    origin: Mapped[str] = mapped_column(String(16), nullable=False)
    source_ref: Mapped[str] = mapped_column(String(512), nullable=False)
    source_column: Mapped[str | None] = mapped_column(String(255))
    target_ref: Mapped[str] = mapped_column(String(512), nullable=False)
    target_column: Mapped[str | None] = mapped_column(String(255))
    relation: Mapped[str] = mapped_column(String(32), nullable=False)
    expression: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Float)
    evidence: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    lineage_edge_id: Mapped[str | None] = mapped_column(IdType)
    modified: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    decided_by: Mapped[str | None] = mapped_column(IdType)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created()


# --- 模型配置 ---------------------------------------------------------------------


class ModelProvider(Base):
    """模型提供方。kind：openai_compatible（含 DeepSeek、通义等兼容接口）或 anthropic。
    密钥只以密文存储，接口只返回掩码。models 为启用的模型白名单：[{id, enabled, tool_calling}]。"""

    __tablename__ = "model_provider"
    id: Mapped[str] = pk()
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    preset: Mapped[str | None] = mapped_column(String(32))
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    api_key_enc: Mapped[str | None] = mapped_column(Text)
    api_key_hint: Mapped[str | None] = mapped_column(String(16))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    models: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    last_check: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    created_by: Mapped[str] = fk("app_user.id", index=False)
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = created()


class ModelAssignment(Base):
    """按用途指定模型：ask 问数理解（需要工具调用）、explain 结果解释、import 导入血缘推断。"""

    __tablename__ = "model_assignment"
    purpose: Mapped[str] = mapped_column(String(16), primary_key=True)
    provider_id: Mapped[str] = fk("model_provider.id", index=False)
    model_id: Mapped[str] = mapped_column(String(128), nullable=False)
    # 思考强度 off / low / medium / high / max（ADR 0012）；为空时取 modelcfg.DEFAULT_EFFORT
    reasoning_effort: Mapped[str | None] = mapped_column(String(8))
    # 备选容灾模型列表：[{provider_id, model_id, reasoning_effort}]，最多 5 个
    backups: Mapped[list] = mapped_column(JsonType, default=list, server_default="[]", nullable=False)
    updated_by: Mapped[str] = fk("app_user.id", index=False)
    updated_at: Mapped[datetime] = created()


class AppSetting(Base):
    __tablename__ = "app_setting"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JsonType, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(IdType)
    updated_at: Mapped[datetime] = created()


class LlmUsageLedger(Base):
    """模型调用 Token 与预估费用账本。run_id / answer_id / domain_id 不设限制性外键，避免对话或域删除失败。"""

    __tablename__ = "llm_usage_ledger"
    __table_args__ = (
        Index("ix_llm_usage_user_created", "user_id", "created_at"),
        Index("ix_llm_usage_domain_created", "domain_id", "created_at"),
    )
    id: Mapped[str] = pk()
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False, index=True)
    user_id: Mapped[str | None] = mapped_column(IdType, ForeignKey("app_user.id", ondelete="SET NULL"), index=True)
    domain_id: Mapped[str | None] = mapped_column(IdType, index=True)
    purpose: Mapped[str] = mapped_column(String(16), nullable=False)
    phase: Mapped[str | None] = mapped_column(String(32))
    provider_id: Mapped[str | None] = mapped_column(IdType, index=True)
    provider_code: Mapped[str | None] = mapped_column(String(64))
    model_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    adapter: Mapped[str | None] = mapped_column(String(192))
    thread_id: Mapped[str | None] = mapped_column(IdType, index=True)
    answer_id: Mapped[str | None] = mapped_column(IdType, index=True)
    run_id: Mapped[str | None] = mapped_column(IdType, index=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    cache_hit_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    reasoning_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    estimated_cost: Mapped[Decimal] = mapped_column(
        Numeric(14, 6), default=Decimal("0"), server_default="0", nullable=False
    )
    currency: Mapped[str] = mapped_column(String(8), default="USD", server_default="USD", nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="ok", server_default="ok", nullable=False)
    failover_from: Mapped[str | None] = mapped_column(String(192))
    routing_tier: Mapped[str | None] = mapped_column(String(16))
    error_code: Mapped[str | None] = mapped_column(String(64))


class LlmPricing(Base):
    """模型单价覆盖表（按每百万 tokens 计价）。未配置时回退内置默认单价。"""

    __tablename__ = "llm_pricing"
    __table_args__ = (UniqueConstraint("provider_code", "model_id", name="uq_llm_pricing_provider_model"),)
    id: Mapped[str] = pk()
    provider_code: Mapped[str] = mapped_column(String(64), default="*", server_default="*", nullable=False)
    model_id: Mapped[str] = mapped_column(String(128), nullable=False)
    input_per_1m: Mapped[Decimal] = mapped_column(
        Numeric(14, 6), default=Decimal("0"), server_default="0", nullable=False
    )
    output_per_1m: Mapped[Decimal] = mapped_column(
        Numeric(14, 6), default=Decimal("0"), server_default="0", nullable=False
    )
    cache_hit_per_1m: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    currency: Mapped[str] = mapped_column(String(8), default="USD", server_default="USD", nullable=False)
    updated_by: Mapped[str | None] = mapped_column(IdType)
    updated_at: Mapped[datetime] = created()


class LlmQuota(Base):
    """模型配额与限流规则：支持 global / user / domain 三级。"""

    __tablename__ = "llm_quota"
    __table_args__ = (UniqueConstraint("scope_type", "scope_id", name="uq_llm_quota_scope"),)
    id: Mapped[str] = pk()
    scope_type: Mapped[str] = mapped_column(String(16), nullable=False)
    scope_id: Mapped[str] = mapped_column(String(64), nullable=False)
    daily_token_limit: Mapped[int | None] = mapped_column(BigInteger)
    monthly_token_limit: Mapped[int | None] = mapped_column(BigInteger)
    daily_cost_limit: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    monthly_cost_limit: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    rpm_limit: Mapped[int | None] = mapped_column(Integer)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true(), nullable=False)
    updated_by: Mapped[str | None] = mapped_column(IdType)
    updated_at: Mapped[datetime] = created()


# --- 分析智能体（M8，ADR 0007） ------------------------------------------------------


class AnalysisTask(Base):
    """保存下来的分析：问题 + 时间窗口规则，可按 cron 定时重跑。以发起人身份运行，每次重新检查权限。"""

    __tablename__ = "analysis_task"
    id: Mapped[str] = pk()
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    owner_id: Mapped[str] = fk("app_user.id")
    # {"kind": "fixed", "start", "end", "compare_start", "compare_end"}
    # 或 {"kind": "last_month"}（上个自然月对比再上个月）
    window: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    schedule_cron: Mapped[str | None] = mapped_column(String(64))
    skills: Mapped[list[str]] = mapped_column(JsonType, default=list, server_default="[]", nullable=False)
    model_choice: Mapped[dict | None] = mapped_column(JsonType, nullable=True)
    reasoning_effort: Mapped[str | None] = mapped_column(String(8), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)  # active | paused
    paused_reason: Mapped[str | None] = mapped_column(Text)
    next_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    last_run_id: Mapped[str | None] = mapped_column(IdType)
    # 报告就绪事件的投递目标（ADR 0024）：{"webhook_ids": [可供任务选择的订阅 id…]}
    delivery: Mapped[dict] = mapped_column(JsonType, default=dict, server_default="{}", nullable=False)
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = created()


class Dashboard(Base):
    """共享看板（ADR 0025）。卡片只存“怎么查”（查询意图与图表偏好），读者打开时按自己的权限取数；
    title / description / current_version 与最新的 DashboardVersion 保持一致，便于列表查询。"""

    __tablename__ = "dashboard"
    __table_args__ = (Index("ix_dashboard_owner", "owner_id"),)
    id: Mapped[str] = pk()
    owner_id: Mapped[str] = fk("app_user.id", index=False)
    origin_run_id: Mapped[str | None] = mapped_column(
        IdType, ForeignKey("analysis_run.id", ondelete="SET NULL", use_alter=True)
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    current_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", server_default="active", nullable=False)
    # 定时刷新：5 段 cron（业务时区）；创建人失去账号或被停用时清空 next_refresh_at 并写 paused_reason
    refresh_cron: Mapped[str | None] = mapped_column(String(64))
    next_refresh_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    paused_reason: Mapped[str | None] = mapped_column(Text)
    # 最近一次刷新：succeeded | partial | failed
    # refresh_state = {card_id: {status, error_code, row_count, refreshed_at}}
    refresh_status: Mapped[str | None] = mapped_column(String(16))
    refresh_state: Mapped[dict] = mapped_column(JsonType, default=dict, server_default="{}", nullable=False)
    last_refreshed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # 刷新完成事件的投递目标：{"webhook_ids": [可供选择且订阅了 dashboard.refreshed 的订阅 id…]}
    delivery: Mapped[dict] = mapped_column(JsonType, default=dict, server_default="{}", nullable=False)
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = created()


class DashboardVersion(Base):
    """看板内容的只追加版本。cards 是卡片定义列表（顺序即排版顺序），结构见 api.schemas.DashboardCardOut。"""

    __tablename__ = "dashboard_version"
    # PostgreSQL migration 0040 enforces the component layout on stored JSONB snapshots.
    __table_args__ = (UniqueConstraint("dashboard_id", "version", name="uq_dashboard_version"),)
    id: Mapped[str] = pk()
    dashboard_id: Mapped[str] = fk("dashboard.id", index=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    cards: Mapped[list] = mapped_column(JsonType, default=list, server_default="[]", nullable=False)
    restored_from: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[str] = fk("app_user.id", index=False)
    created_at: Mapped[datetime] = created()


class DashboardShare(Base):
    """看板分享：principal_type = user | domain；role = viewer | editor。业务域的全部成员按该角色访问。"""

    __tablename__ = "dashboard_share"
    __table_args__ = (
        UniqueConstraint("dashboard_id", "principal_type", "principal_id", name="uq_dashboard_share"),
        Index("ix_dashboard_share_principal", "principal_type", "principal_id"),
    )
    id: Mapped[str] = pk()
    dashboard_id: Mapped[str] = fk("dashboard.id", index=False)
    principal_type: Mapped[str] = mapped_column(String(16), nullable=False)
    principal_id: Mapped[str] = mapped_column(IdType, nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_by: Mapped[str] = fk("app_user.id", index=False)
    created_at: Mapped[datetime] = created()


class AnalysisRun(Base):
    """一次分析：计划、步骤、数据集、报告与核验结果。报告中的事实与计算类数字必须能在引用的数据集中找到。"""

    __tablename__ = "analysis_run"
    __table_args__ = (
        Index("ix_analysis_run_user", "user_id", "created_at"),
        Index(
            "uq_analysis_run_request_key",
            "user_id",
            "request_key",
            unique=True,
            postgresql_where=sa_text("request_key IS NOT NULL"),
            sqlite_where=sa_text("request_key IS NOT NULL"),
        ),
        CheckConstraint("deliverable IN ('report', 'dashboard')", name="deliverable"),
    )
    id: Mapped[str] = pk()
    task_id: Mapped[str | None] = fk("analysis_task.id", nullable=True)
    parent_run_id: Mapped[str | None] = fk("analysis_run.id", nullable=True)
    # 根运行以自身为对话；续问由创建服务显式沿用根运行 ID。
    conversation_id: Mapped[str] = mapped_column(
        IdType,
        ForeignKey("analysis_run.id"),
        nullable=False,
        index=True,
        default=lambda context: context.get_current_parameters()["id"],
    )
    display_title: Mapped[str | None] = mapped_column(String(80))
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    user_id: Mapped[str] = fk("app_user.id", index=False)
    request_key: Mapped[str | None] = mapped_column(String(128))
    request_fingerprint: Mapped[str | None] = mapped_column(String(64))
    question: Mapped[str] = mapped_column(Text, nullable=False)
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)  # manual | schedule
    deliverable: Mapped[str] = mapped_column(String(16), default="report", server_default="report", nullable=False)
    deliverable_options: Mapped[dict] = mapped_column(JsonType, default=dict, server_default="{}", nullable=False)
    dashboard_id: Mapped[str | None] = mapped_column(IdType, ForeignKey("dashboard.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(
        String(16), nullable=False
    )  # queued | running | waiting | succeeded | failed | stopped | clarify
    stop_requested: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false(), nullable=False)
    compact_requested: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    confirmation_mode: Mapped[str] = mapped_column(String(8), default="auto", server_default="auto", nullable=False)
    # 假设检查点：提议、预算与工具快照、用户反馈；JSON 整体赋值，避免遗漏原地修改
    checkpoint: Mapped[dict] = mapped_column(JsonType, default=dict, server_default="{}", nullable=False)
    window: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    plan: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    report: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    verification: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    budget: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)  # 上限与已用
    model_adapter: Mapped[str | None] = mapped_column(String(64))
    model_choice: Mapped[dict | None] = mapped_column(JsonType, nullable=True)  # 用户按次选择；空时沿用默认指派
    reasoning_effort: Mapped[str | None] = mapped_column(String(8))  # 实际生效的思考强度（ADR 0012）
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created()
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class AnalysisMessage(Base):
    """发起人在运行中的补充：下次模型调用前消费，消费步骤与原文始终保留。"""

    __tablename__ = "analysis_message"
    __table_args__ = (Index("ix_analysis_message_run_created", "run_id", "created_at"),)
    id: Mapped[str] = pk()
    run_id: Mapped[str] = fk("analysis_run.id", index=False)
    user_id: Mapped[str] = fk("app_user.id")
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = created()
    consumed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    consumed_seq: Mapped[int | None] = mapped_column(Integer)


class ClientActionReceipt(Base):
    """Current receipt for a proposed UI action. Transitions are recorded in the audit log."""

    __tablename__ = "client_action_receipt"

    run_id: Mapped[str] = mapped_column(IdType, ForeignKey("analysis_run.id", ondelete="CASCADE"), primary_key=True)
    action_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    step_seq: Mapped[int] = mapped_column(Integer, nullable=False)
    tool: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    recorded_at: Mapped[datetime] = created()


class AnalysisStep(Base):
    """分析中的一步：计划、工具调用或说明。理由来自模型，参数与产出由后端记录。"""

    __tablename__ = "analysis_step"
    __table_args__ = (UniqueConstraint("run_id", "seq"),)
    id: Mapped[str] = pk()
    run_id: Mapped[str] = fk("analysis_run.id")
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # plan | tool | note | model | user
    tool: Mapped[str | None] = mapped_column(String(64))
    args: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # ok | error | denied | blocked
    output: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    dataset_id: Mapped[str | None] = mapped_column(IdType)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = created()


class AnalysisDataset(Base):
    """分析中产生的数据集，用编号（D1、D2…）在报告中引用。
    governed：受治理查询（answer_id 指向问数依据）；calc：计算工具的产出（inputs 为输入数据集）；
    context：元数据（血缘、变更、数据健康）；ungoverned：探索查询（M8c）。"""

    __tablename__ = "analysis_dataset"
    __table_args__ = (UniqueConstraint("run_id", "seq"),)
    id: Mapped[str] = pk()
    run_id: Mapped[str] = fk("analysis_run.id")
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    answer_id: Mapped[str | None] = mapped_column(IdType)
    inputs: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    columns: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    rows: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    meta: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    created_at: Mapped[datetime] = created()


class Notification(Base):
    """站内通知（定时分析完成、失败、暂停等）。"""

    __tablename__ = "notification"
    __table_args__ = (Index("ix_notification_user", "user_id", "created_at"),)
    id: Mapped[str] = pk()
    user_id: Mapped[str] = fk("app_user.id", index=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str | None] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(String(255))
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = created()


class Experience(Base):
    """用户保存的个人经验与经审核共享的业务域经验。撤销与替代只改状态，版本正文保留。"""

    __tablename__ = "experience"
    __table_args__ = (
        Index("ix_experience_owner_status", "owner_id", "status"),
        Index("ix_experience_domain_review", "scope", "domain_id", "status", "review_status"),
    )
    id: Mapped[str] = pk()
    owner_id: Mapped[str] = fk("app_user.id", index=False)
    scope: Mapped[str] = mapped_column(String(16), default="personal", server_default="personal", nullable=False)
    domain_id: Mapped[str | None] = fk("domain.id", nullable=True, index=False)
    review_status: Mapped[str] = mapped_column(
        String(16), default="none", server_default="none", nullable=False
    )  # none | pending | approved | rejected
    submitted_by: Mapped[str | None] = fk("app_user.id", nullable=True, index=False)
    submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    reviewed_by: Mapped[str | None] = fk("app_user.id", nullable=True, index=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    current_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    # active | held（已批准，等待同组全部批准）| revoked | superseded
    status: Mapped[str] = mapped_column(String(16), default="active", server_default="active", nullable=False)
    # 裁决结果全部批准时，各自替代这里列出的原经验（ADR 0024）
    replaces: Mapped[list] = mapped_column(JsonType, default=list, server_default="[]", nullable=False)
    created_at: Mapped[datetime] = created()


class ExperienceArbitration(Base):
    """一次重复或冲突裁决（ADR 0024）：按双方经验与版本记录，已裁决的候选对不再出现。"""

    __tablename__ = "experience_arbitration"
    __table_args__ = (
        Index("ix_experience_arbitration_pair", "experience_a_id", "version_a", "experience_b_id", "version_b"),
    )
    id: Mapped[str] = pk()
    scope: Mapped[str] = mapped_column(String(16), nullable=False)  # personal | domain
    domain_id: Mapped[str | None] = fk("domain.id", nullable=True, index=False)
    category: Mapped[str] = mapped_column(String(16), nullable=False)  # duplicate | conflict
    experience_a_id: Mapped[str] = fk("experience.id", index=False)
    version_a: Mapped[int] = mapped_column(Integer, nullable=False)
    experience_b_id: Mapped[str] = fk("experience.id", index=False)
    version_b: Mapped[int] = mapped_column(Integer, nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)  # merge | keep_both | keep_a | keep_b | dismiss
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # applied | pending_review | rejected
    # 裁决后的经验状态 [{"experience_id", "version"}]：与原候选对一起决定哪些候选对不再出现
    results: Mapped[list] = mapped_column(JsonType, default=list, server_default="[]", nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by: Mapped[str] = fk("app_user.id", index=False)
    decided_at: Mapped[datetime] = created()


class VerifiedQuery(Base):
    """经审核验证的黄金查询（VQR）：只作为问数与分析的只读参考，不绕过治理编译与执行校验。"""

    __tablename__ = "verified_query"
    __table_args__ = (Index("ix_verified_query_domain_status", "domain_id", "status"),)
    id: Mapped[str] = pk()
    domain_id: Mapped[str] = fk("domain.id", index=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    question_variants: Mapped[list] = mapped_column(JsonType, default=list, server_default="[]", nullable=False)
    sql_text: Mapped[str] = mapped_column(LongText, nullable=False)
    dialect: Mapped[str] = mapped_column(String(32), default="postgres", server_default="postgres", nullable=False)
    datasource_id: Mapped[str | None] = fk("datasource.id", nullable=True, index=False)
    metric_codes: Mapped[list] = mapped_column(JsonType, default=list, server_default="[]", nullable=False)
    tags: Mapped[list] = mapped_column(JsonType, default=list, server_default="[]", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_answer_id: Mapped[str | None] = fk("answer.id", nullable=True, index=False)
    source_run_id: Mapped[str | None] = fk("analysis_run.id", nullable=True, index=False)
    status: Mapped[str] = mapped_column(
        String(16), default="draft", server_default="draft", nullable=False
    )  # draft | pending_review | approved | rejected | archived
    created_by: Mapped[str] = fk("app_user.id", index=False)
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = created()
    submitted_by: Mapped[str | None] = fk("app_user.id", nullable=True, index=False)
    submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    reviewed_by: Mapped[str | None] = fk("app_user.id", nullable=True, index=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class ExperienceVersion(Base):
    """经验正文只追加；替代时只补 superseded_by，原内容与引用保持不变。"""

    __tablename__ = "experience_version"
    __table_args__ = (UniqueConstraint("experience_id", "version"),)
    id: Mapped[str] = pk()
    experience_id: Mapped[str] = fk("experience.id")
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(
        String(16), nullable=False
    )  # join | driver | alias | rule | preference | negative
    content: Mapped[str] = mapped_column(Text, nullable=False)
    refs: Mapped[list] = mapped_column(JsonType, default=list, nullable=False)
    source: Mapped[dict] = mapped_column(JsonType, default=dict, nullable=False)
    applies_when: Mapped[str | None] = mapped_column(Text, nullable=True)  # 适用条件（ADR 0024），召回时一并给模型
    confirmed_by: Mapped[str] = fk("app_user.id", index=False)
    confirmed_at: Mapped[datetime] = created()
    superseded_by: Mapped[str | None] = fk("experience_version.id", nullable=True)


# --- MCP OAuth -------------------------------------------------------------------


class OAuthClient(Base):
    """OAuth 客户端；回调地址保留原文，凭据只存摘要。"""

    __tablename__ = "oauth_client"
    id: Mapped[str] = pk()
    client_id: Mapped[str] = mapped_column(String(2048), unique=True, nullable=False)
    source: Mapped[str] = mapped_column(String(16), default="dynamic", nullable=False)
    client_name: Mapped[str] = mapped_column(String(256), default="OAuth client", nullable=False)
    redirect_uris: Mapped[list] = mapped_column(JsonType, nullable=False)
    scope: Mapped[str] = mapped_column(String(256), nullable=False)
    grant_types: Mapped[list] = mapped_column(JsonType, nullable=False)
    response_types: Mapped[list] = mapped_column(JsonType, nullable=False)
    token_endpoint_auth_method: Mapped[str] = mapped_column(String(32), default="none", nullable=False)
    secret_hash: Mapped[str | None] = mapped_column(String(64))
    secret_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    metadata_hash: Mapped[str | None] = mapped_column(String(64))
    metadata_fetched_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    metadata_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = created()
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    disabled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    def get_client_id(self):
        return self.client_id

    def get_default_redirect_uri(self):
        return self.redirect_uris[0] if self.redirect_uris else None

    def get_allowed_scope(self, scope):
        # RFC 6749 §3.3：只授予客户端登记过的那部分，不超出登记范围；申请的范围一项都不在登记范围内才拒绝。
        # MCP 客户端按受保护资源元数据申请全部范围，服务端新增范围后，按旧范围登记的客户端仍能授权旧范围。
        if scope is None:
            return self.scope
        allowed = set(self.scope.split())
        requested = list(dict.fromkeys(scope.split()))
        granted = [item for item in requested if item in allowed]
        return None if requested and not granted else " ".join(granted)

    def check_redirect_uri(self, redirect_uri):
        return redirect_uri in self.redirect_uris

    def check_client_secret(self, client_secret):
        import hmac

        from avelis.oauth.repository import aware, credential_hash, now

        return bool(
            self.secret_hash
            and (self.secret_expires_at is None or now() < aware(self.secret_expires_at))
            and hmac.compare_digest(self.secret_hash, credential_hash(client_secret))
        )

    def check_endpoint_auth_method(self, method, endpoint):
        return method == self.token_endpoint_auth_method

    def check_response_type(self, response_type):
        return response_type in self.response_types

    def check_grant_type(self, grant_type):
        return grant_type in self.grant_types


class OAuthGrant(Base):
    __tablename__ = "oauth_grant"
    id: Mapped[str] = pk()
    client_record_id: Mapped[str] = fk("oauth_client.id")
    user_id: Mapped[str] = fk("app_user.id")
    scope: Mapped[str] = mapped_column(String(256), nullable=False)
    created_at: Mapped[datetime] = created()
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class OAuthConsentTicket(Base):
    __tablename__ = "oauth_consent_ticket"
    id: Mapped[str] = pk()
    ticket_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    client_record_id: Mapped[str] = fk("oauth_client.id")
    parameters: Mapped[list] = mapped_column(JsonType, nullable=False)
    created_at: Mapped[datetime] = created()
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class OAuthAuthorizationCode(Base):
    __tablename__ = "oauth_authorization_code"
    id: Mapped[str] = pk()
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    client_record_id: Mapped[str] = fk("oauth_client.id")
    client_id: Mapped[str] = mapped_column(String(2048), nullable=False)
    user_id: Mapped[str] = fk("app_user.id")
    grant_id: Mapped[str] = fk("oauth_grant.id")
    redirect_uri: Mapped[str] = mapped_column(String(2048), nullable=False)
    scope: Mapped[str] = mapped_column(String(256), nullable=False)
    resource: Mapped[str] = mapped_column(String(2048), nullable=False)
    code_challenge: Mapped[str] = mapped_column(String(128), nullable=False)
    code_challenge_method: Mapped[str] = mapped_column(String(8), nullable=False)
    family_id: Mapped[str] = mapped_column(IdType, nullable=False, index=True)
    issued_at: Mapped[datetime] = created()
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    def get_redirect_uri(self):
        return self.redirect_uri

    def get_scope(self):
        return self.scope


class OAuthToken(Base):
    __tablename__ = "oauth_token"
    id: Mapped[str] = pk()
    access_token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    refresh_token_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    client_record_id: Mapped[str] = fk("oauth_client.id")
    client_id: Mapped[str] = mapped_column(String(2048), nullable=False)
    user_id: Mapped[str] = fk("app_user.id")
    grant_id: Mapped[str] = fk("oauth_grant.id")
    family_id: Mapped[str] = mapped_column(IdType, nullable=False, index=True)
    parent_token_id: Mapped[str | None] = fk("oauth_token.id", nullable=True)
    scope: Mapped[str] = mapped_column(String(256), nullable=False)
    resource: Mapped[str] = mapped_column(String(2048), nullable=False)
    issued_at: Mapped[datetime] = created()
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    refresh_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    access_revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    refresh_revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    revocation_reason: Mapped[str | None] = mapped_column(String(32))

    def check_client(self, client):
        return self.client_record_id == client.id

    def get_scope(self):
        return self.scope

    def get_expires_in(self):
        from avelis.oauth.repository import aware

        return int((aware(self.expires_at) - aware(self.issued_at)).total_seconds())

    def is_expired(self):
        from avelis.oauth.repository import aware, now

        return now() >= aware(self.expires_at)

    def is_revoked(self):
        return self.access_revoked_at is not None

    def get_user(self):
        return self.user_id


# --- 技能市场 ---------------------------------------------------------------------


class Skill(Base):
    __tablename__ = "skill"

    id: Mapped[str] = pk()
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    owner_id: Mapped[str] = fk("app_user.id")
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending", nullable=False)
    published_version: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = created()


class SkillVersion(Base):
    __tablename__ = "skill_version"
    __table_args__ = (
        UniqueConstraint("skill_id", "version"),
        Index(
            "uq_skill_version_pending",
            "skill_id",
            unique=True,
            postgresql_where=sa_text("status = 'pending'"),
        ),
    )

    id: Mapped[str] = pk()
    skill_id: Mapped[str] = fk("skill.id", index=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    frontmatter: Mapped[dict] = mapped_column(JsonType, nullable=False)
    files: Mapped[list[dict]] = mapped_column(JsonType, nullable=False)
    has_scripts: Mapped[bool] = mapped_column(Boolean, nullable=False)
    line_count: Mapped[int] = mapped_column(Integer, nullable=False)
    zip_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    zip_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    uploaded_by: Mapped[str] = fk("app_user.id", index=False)
    uploaded_at: Mapped[datetime] = created()
    reviewed_by: Mapped[str | None] = fk("app_user.id", nullable=True, index=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    review_note: Mapped[str | None] = mapped_column(Text)


class SkillEnablement(Base):
    __tablename__ = "skill_enablement"

    user_id: Mapped[str] = mapped_column(IdType, ForeignKey("app_user.id"), primary_key=True)
    skill_id: Mapped[str] = mapped_column(IdType, ForeignKey("skill.id"), primary_key=True, index=True)
    created_at: Mapped[datetime] = created()


# --- M4B 列级脱敏与行级权限（RLS） ------------------------------------------------


class AssetColumnPolicy(Base):
    """资产列级敏感分类与脱敏策略。"""

    __tablename__ = "asset_column_policy"
    __table_args__ = (UniqueConstraint("asset_id", "column_name", name="uq_asset_column_policy_asset_col"),)

    id: Mapped[str] = pk()
    asset_id: Mapped[str] = mapped_column(
        IdType, ForeignKey("asset.id", ondelete="CASCADE"), nullable=False, index=True
    )
    column_name: Mapped[str] = mapped_column(String(256), nullable=False)
    classification: Mapped[str] = mapped_column(String(32), default="pii", server_default="pii", nullable=False)
    masking_strategy: Mapped[str] = mapped_column(String(16), default="mask", server_default="mask", nullable=False)
    exempt_roles: Mapped[list[str]] = mapped_column(JsonType, default=list, server_default="[]", nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_by: Mapped[str | None] = fk("app_user.id", nullable=True, index=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, server_default=sa_text("CURRENT_TIMESTAMP"), nullable=False
    )


class AssetRlsPolicy(Base):
    """资产行级权限（RLS）谓词策略：编译与探索校验阶段注入 AST WHERE/JOIN ON 条件。"""

    __tablename__ = "asset_rls_policy"
    __table_args__ = (Index("ix_asset_rls_asset_enabled", "asset_id", "enabled"),)

    id: Mapped[str] = pk()
    asset_id: Mapped[str] = mapped_column(IdType, ForeignKey("asset.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    scope_type: Mapped[str] = mapped_column(String(16), default="all", server_default="all", nullable=False)
    scope_value: Mapped[str | None] = mapped_column(String(128), nullable=True)
    predicate_sql: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true(), nullable=False)
    updated_by: Mapped[str | None] = fk("app_user.id", nullable=True, index=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, server_default=sa_text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, server_default=sa_text("CURRENT_TIMESTAMP"), nullable=False
    )
