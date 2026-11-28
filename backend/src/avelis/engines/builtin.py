"""内置引擎适配器。只登记在真实环境联调过的引擎与能力。

已登记：StarRocks 3.5、MySQL 8、PostgreSQL 18、ClickHouse 26.8、SQL Server 2022、Oracle 23ai、Doris 4.1、
Hive 4.1（元数据与视图血缘）、TiDB 8.5。只考虑 SQLGlot 支持的方言（ADR 0004）；没有独立方言、
协议与 SQL 兼容某个已支持引擎的数据库（如 TiDB 兼容 MySQL）借用该方言：
每个按同样的形状提供连接器、SQLGlot 方言与能力声明，联调通过后再登记。
"""

from __future__ import annotations

from avelis.connectors.clickhouse import CATALOG as CLICKHOUSE_CATALOG
from avelis.connectors.clickhouse import ClickHouseConnector
from avelis.connectors.doris import INTERNAL_CATALOG as DORIS_CATALOG
from avelis.connectors.doris import DorisConnector
from avelis.connectors.fake import FakeConnector
from avelis.connectors.hive import AUTH_MODES as HIVE_AUTH_MODES
from avelis.connectors.hive import CATALOG as HIVE_CATALOG
from avelis.connectors.hive import HiveConnector
from avelis.connectors.mysql import MySQLMetaConnector
from avelis.connectors.oracle import OracleConnector
from avelis.connectors.postgres import PostgresConnector
from avelis.connectors.spark import CATALOG as SPARK_CATALOG
from avelis.connectors.spark import SparkConnector
from avelis.connectors.sqlserver import SqlServerConnector
from avelis.connectors.starrocks import INTERNAL_CATALOG, StarRocksConnector
from avelis.connectors.tidb import TiDBConnector
from avelis.connectors.tls import TLS_MODES
from avelis.connectors.trino import AUTH_MODES as TRINO_AUTH_MODES
from avelis.connectors.trino import TrinoConnector
from avelis.engines.base import (
    DDL_AUDIT,
    EXTERNAL_TABLES,
    IDENTITY_TARGET,
    LIVE_CHECK,
    METADATA,
    QUERY,
    VIEW_LINEAGE,
    Engine,
    OptionField,
)
from avelis.lineage.sql import SqlDialect, fold_identifiers, strip_alias_prefixes

TLS_OPTIONS: tuple[OptionField, ...] = (
    OptionField(
        "tls_mode",
        "TLS 模式",
        type="choice",
        choices=TLS_MODES,
        default="prefer",
        hint="prefer 优先 TLS；require 强制加密不校验证书；verify-ca / verify-full 校验 CA 与主机名",
    ),
    OptionField(
        "tls_ca_cert",
        "CA 证书路径",
        type="text",
        required=False,
        hint="可选 .pem / .crt / .cer 证书路径；启用 AVELIS_TLS_CA_DIR 时须位于允许目录内",
    ),
)

STARROCKS = Engine(
    kind="starrocks",
    label="StarRocks",
    script_separators=("DELIMITER",),
    # StarRocks 存储的视图定义把别名列写成 `db`.`alias`.`col`，解析前规整
    sql=SqlDialect(name="starrocks", default_catalog=INTERNAL_CATALOG, normalize=strip_alias_prefixes),
    name_levels=("catalog", "database", "table"),
    capabilities=frozenset({METADATA, VIEW_LINEAGE, QUERY, EXTERNAL_TABLES, LIVE_CHECK, DDL_AUDIT}),
    collector=StarRocksConnector,
    querier=StarRocksConnector,
    default_port=9030,
    options=(
        OptionField("databases", "采集的库", required=True),
        OptionField("catalogs", "Catalog", hint="只接 JDBC MySQL Catalog"),
        OptionField(
            "ddl_audit_table",
            "DDL 审计表",
            type="text",
            required=False,
            hint="库.表，默认表名 starrocks_audit_db__.starrocks_audit_tbl__；"
            "需要安装 AuditLoader 插件并授权采集账号 SELECT；留空表示未绑定审计表",
        ),
        *TLS_OPTIONS,
    ),
    note="2026-11-01 已实机验证 StarRocks 3.5.14 + AuditLoader 4.2.2；"
    "DDL 归因需绑定审计表并授予 SELECT，未绑定时不支持归因；"
    "FE 时区为 UTC，非 UTC 换算未实机验证；插件刚安装后的几十秒内可能未记录语句，此时归因为未匹配",
)

MYSQL = Engine(
    kind="mysql",
    label="MySQL",
    script_separators=("DELIMITER",),
    # information_schema 中的 Catalog 恒为 def；MySQL 查询只写 库.表
    sql=SqlDialect(name="mysql", default_catalog="def", catalog_in_sql=False),
    name_levels=("database", "table"),
    capabilities=frozenset({METADATA, IDENTITY_TARGET, VIEW_LINEAGE, QUERY, LIVE_CHECK, DDL_AUDIT}),
    collector=MySQLMetaConnector,
    querier=MySQLMetaConnector,
    default_port=3306,
    options=(
        OptionField("databases", "采集的库", required=True),
        OptionField(
            "ddl_audit_table",
            "DDL 审计表",
            type="text",
            required=False,
            hint="可选绑定库.表，如 mysql.general_log；通用日志需 general_log=ON 且 log_output 含 TABLE，"
            "采集账号需 SELECT；兼容审计表需 event_time（TIMESTAMP）、user_host、command_type、argument",
        ),
        *TLS_OPTIONS,
    ),
    note="采集账号需元数据可见性与 SHOW VIEW；问数使用专用只读账号（SELECT 与 SHOW VIEW）；server_uuid 确认实例身份；"
    "不报告数据新鲜度；2026-11-01 已实机验证 MySQL 8.4.10；DDL 归因需绑定审计表，未绑定时不支持归因；"
    "general_log 实测也记录执行失败的 DDL，只作候选证据，与结构变化交叉核对；审计时间统一按 UTC 读取",
)

POSTGRES = Engine(
    kind="postgres",
    label="PostgreSQL",
    sql=SqlDialect(name="postgres", default_catalog="postgres"),
    name_levels=("database", "schema", "table"),
    catalog_option="database",
    capabilities=frozenset({METADATA, VIEW_LINEAGE, QUERY, LIVE_CHECK, DDL_AUDIT}),
    collector=PostgresConnector,
    querier=PostgresConnector,
    default_port=5432,
    options=(
        OptionField("database", "库", type="text", required=True),
        OptionField("schemas", "采集的模式", required=True),
        *TLS_OPTIONS,
    ),
    note="采集账号只读系统目录；物理身份用 pg_class.oid；不报告数据新鲜度；"
    "DDL 归因需在库中部署事件触发器（avelis_audit.ddl_event），采集账号可读该表",
)

CLICKHOUSE = Engine(
    kind="clickhouse",
    label="ClickHouse",
    # 库.表 两级；资产名补固定 Catalog 段，生成的 SQL 不写 Catalog 段
    sql=SqlDialect(name="clickhouse", default_catalog=CLICKHOUSE_CATALOG, catalog_in_sql=False),
    name_levels=("database", "table"),
    capabilities=frozenset({METADATA, VIEW_LINEAGE, QUERY, LIVE_CHECK, DDL_AUDIT}),
    collector=ClickHouseConnector,
    querier=ClickHouseConnector,
    default_port=8123,
    options=(OptionField("databases", "采集的库", required=True), *TLS_OPTIONS),
    note="HTTP 接口；排序键不保证唯一，不作为粒度依据；查询账号需 readonly=2；"
    "DDL 归因读 system.query_log（采集账号需其 SELECT）",
)

SQLSERVER = Engine(
    kind="sqlserver",
    label="SQL Server",
    script_separators=("GO",),
    sql=SqlDialect(name="tsql", default_catalog="master", national_strings=True),
    name_levels=("database", "schema", "table"),
    catalog_option="database",
    capabilities=frozenset({METADATA, VIEW_LINEAGE, QUERY, LIVE_CHECK, DDL_AUDIT}),
    collector=SqlServerConnector,
    querier=SqlServerConnector,
    default_port=1433,
    options=(
        OptionField("database", "库", type="text", required=True),
        OptionField("schemas", "采集的模式", required=True),
        *TLS_OPTIONS,
    ),
    note="采集账号需模式上的 VIEW DEFINITION；查询账号需 SELECT 与 VIEW DEFINITION；"
    "object_id 作物理身份；不报告数据新鲜度；"
    "2026-11-01 已实机验证 SQL Server 2022 的 DDL 归因；需启用默认跟踪，"
    "并授予 ALTER TRACE（相关读取若需 VIEW SERVER STATE 也须授权）；"
    "默认跟踪异步写盘：实机 DDL 后约 2 秒内可能缺记录、6 秒后稳定；采集后最多等待 10 秒再读取默认跟踪，"
    "以本次快照读取开始时间加 10 秒为等待截止，等待不是落盘保证；"
    "只采用已提交的对象级事件；当前目录恢复的模式仅作候选，无法确证历史模式或点名列时不确定归因；"
    "StartTime 按服务器本地时间换算 UTC，使用服务器当前偏移；演示实例偏移为 0，"
    "本地时间换 UTC 与跨夏令时未实机验证，跨夏令时可能不准确",
)

ORACLE = Engine(
    kind="oracle",
    label="Oracle",
    script_separators=("/",),
    # 服务名作 catalog 段，查询中不写；DATE 带时间部分，按日期过滤用区间
    sql=SqlDialect(
        name="oracle",
        default_catalog="FREEPDB1",
        normalize=fold_identifiers("oracle"),
        catalog_in_sql=False,
        date_has_time=True,
    ),
    name_levels=("service", "schema", "table"),
    catalog_option="service",
    capabilities=frozenset({METADATA, VIEW_LINEAGE, QUERY, LIVE_CHECK, DDL_AUDIT}),
    collector=OracleConnector,
    querier=OracleConnector,
    default_port=1521,
    options=(
        OptionField("service", "服务名", type="text", required=True, hint="如 FREEPDB1"),
        OptionField("schemas", "采集的模式", required=True, hint="模式名按大写保存"),
        *TLS_OPTIONS,
    ),
    note="采集账号需 SELECT_CATALOG_ROLE；OBJECT_ID 作物理身份；标识符按大写保存；不报告数据新鲜度；"
    "2026-11-01 已实机验证 Oracle 23ai Free 的 DDL 归因，使用自建统一审计策略"
    "（CREATE / ALTER / DROP TABLE、CREATE / DROP VIEW、COMMENT、RENAME、TRUNCATE TABLE）与 AUDIT_VIEWER；"
    "只采用 RETURN_CODE = 0 的成功记录；优先 EVENT_TIMESTAMP_UTC，旧版 EVENT_TIMESTAMP 在 UTC 审计会话中读取；"
    "无记录且无策略的 not_enabled 分支未实机验证",
)

DORIS = Engine(
    kind="doris",
    label="Doris",
    script_separators=("DELIMITER",),
    # 视图定义的存储写法与 StarRocks 相同（`internal`.`db`.`alias`.`col`），复用别名前缀规整
    sql=SqlDialect(name="doris", default_catalog=DORIS_CATALOG, normalize=strip_alias_prefixes),
    name_levels=("catalog", "database", "table"),
    capabilities=frozenset({METADATA, VIEW_LINEAGE, QUERY, LIVE_CHECK, DDL_AUDIT}),
    collector=DorisConnector,
    querier=DorisConnector,
    default_port=9030,
    options=(OptionField("databases", "采集的库", required=True), *TLS_OPTIONS),
    note="采集账号只需 SHOW_VIEW_PRIV；查询账号需 SELECT_PRIV 与 SHOW_VIEW_PRIV；TABLE_ID 作物理身份（视图也有）；"
    "外部 Catalog 尚未联调；DDL 归因读 __internal_schema.audit_log（采集账号需其 SELECT_PRIV）",
)

HIVE = Engine(
    kind="hive",
    label="Hive",
    # 库.表 两级；资产名补固定 Catalog 段 hive，生成的 SQL 不写 Catalog 段
    sql=SqlDialect(name="hive", default_catalog=HIVE_CATALOG, catalog_in_sql=False),
    name_levels=("database", "table"),
    capabilities=frozenset({METADATA, VIEW_LINEAGE, QUERY, LIVE_CHECK}),
    collector=HiveConnector,
    querier=HiveConnector,
    default_port=10000,
    options=(
        OptionField("databases", "采集的库", required=True),
        OptionField(
            "auth",
            "认证方式",
            type="choice",
            choices=HIVE_AUTH_MODES,
            default="NONE",
            hint="NONE 不校验口令，账号可不填；LDAP 需账号与口令；Kerberos 未支持",
        ),
        *TLS_OPTIONS,
    ),
    credential_free=("auth", ("NONE", "NOSASL")),
    note="经 HiveServer2（binary 传输）采集元数据；视图定义取 Hive 保存的展开文本解析血缘；"
    "问数用专用查询账号，HiveServer2 没有只读会话，只读依赖 SQL 校验与 Hive 授权中只有 SELECT 权限的账号；"
    "超时由 Avelis 到期取消，没有每查询内存上限；数据新鲜度取最新分区的写入时间；"
    "HiveServer2 不暴露表 ID，表与视图按名称对应；主键约束不校验，不作粒度依据；2026-11-28 已实机验证 Hive 4.1 + Tez",
)

TIDB = Engine(
    kind="tidb",
    label="TiDB",
    script_separators=("DELIMITER",),
    # MySQL 协议与 SQL：借用 MySQL 方言；information_schema 中的 Catalog 恒为 def，查询只写 库.表
    sql=SqlDialect(name="mysql", default_catalog="def", catalog_in_sql=False),
    name_levels=("database", "table"),
    capabilities=frozenset({METADATA, VIEW_LINEAGE, QUERY, LIVE_CHECK}),
    collector=TiDBConnector,
    querier=TiDBConnector,
    default_port=4000,
    options=(OptionField("databases", "采集的库", required=True), *TLS_OPTIONS),
    note="采集账号需元数据可见性与 SHOW VIEW；问数使用专用只读账号（只授予 SELECT 与 SHOW VIEW），"
    "TiDB 的只读事务只有空实现，只读依赖 SQL 校验与账号权限；单条查询内存上限映射到 tidb_mem_quota_query，"
    "超出后是否中止取决于全局 tidb_mem_oom_action（LOG 只记日志），采集时会检查并提示；"
    "TiDB 没有可读的集群 ID，不做实例变化检测；TIDB_TABLE_ID 在 TRUNCATE 后会变，表与视图按名称对应；"
    "DDL 作业记录不含执行用户，暂不支持 DDL 归因；2026-11-28 已实机验证 TiDB v8.5.4",
)

TRINO = Engine(
    kind="trino",
    label="Trino",
    # Catalog.模式.表 三段；一个数据源对应一个 Catalog（与 PostgreSQL 的库相同，按 catalog 选项补 Catalog 段）
    sql=SqlDialect(name="trino", default_catalog="system"),
    name_levels=("catalog", "schema", "table"),
    catalog_option="catalog",
    capabilities=frozenset({METADATA, VIEW_LINEAGE, QUERY, LIVE_CHECK}),
    collector=TrinoConnector,
    querier=TrinoConnector,
    default_port=8080,
    options=(
        OptionField("catalog", "Catalog", type="text", required=True),
        OptionField("schemas", "采集的模式", required=True),
        OptionField(
            "auth",
            "认证方式",
            type="choice",
            choices=TRINO_AUTH_MODES,
            default="NONE",
            hint="NONE 只传账号名（服务端未开启认证时）；PASSWORD 需账号与口令，且必须走 HTTPS",
        ),
        *TLS_OPTIONS,
    ),
    credential_free=("auth", ("NONE",)),
    note="一个数据源对应一个 Catalog；采集只读元数据，视图定义取 information_schema.views 的规范化文本解析血缘，"
    "未写模式的表按 EXPLAIN (TYPE IO) 确定的建视图默认模式解析（采集账号需能对视图执行 EXPLAIN），"
    "确定不了时不解析该视图，"
    "引用其他 Catalog 的表记为未采集来源；问数用专用查询账号，Trino 没有只读会话，"
    "只读依赖 SQL 校验与访问控制中只有 SELECT 的账号；"
    "超时与内存上限映射到会话属性 query_max_run_time、query_max_memory；不暴露主键与表 ID，表与视图按名称对应；"
    "物化视图未联调，按普通表采集；不报告数据新鲜度；2026-11-28 已实机验证 Trino 482",
)

SPARK = Engine(
    kind="spark",
    label="Spark SQL",
    # 库.表 两级；资产名补固定 Catalog 段 spark_catalog，生成的 SQL 不写 Catalog 段
    # Spark 不区分大小写、元数据存为小写：解析前按 Spark 规则折叠未加引号的标识符，视图里写的 SALES 才能对上 sales
    sql=SqlDialect(
        name="spark", default_catalog=SPARK_CATALOG, catalog_in_sql=False, normalize=fold_identifiers("spark")
    ),
    name_levels=("database", "table"),
    capabilities=frozenset({METADATA, VIEW_LINEAGE, QUERY, LIVE_CHECK}),
    collector=SparkConnector,
    querier=SparkConnector,
    default_port=10000,
    options=(
        OptionField("databases", "采集的库", required=True),
        OptionField(
            "auth",
            "认证方式",
            type="choice",
            choices=HIVE_AUTH_MODES,
            default="NONE",
            hint="NONE 不校验口令，账号可不填；LDAP 需账号与口令；Kerberos 未支持",
        ),
        *TLS_OPTIONS,
    ),
    credential_free=("auth", ("NONE", "NOSASL")),
    note="经 Spark Thrift Server（HiveServer2 协议，binary 传输）采集元数据；视图定义取 Spark 保存的原文，"
    "按建视图时的当前库补全库名后解析；问数用专用查询账号，Spark 没有只读会话，"
    "只读依赖 SQL 校验与只有 SELECT 权限的账号；"
    "超时由 Avelis 到期取消（最多晚约 5 秒），没有每查询内存上限；数据新鲜度取最新分区的写入时间；"
    "不暴露表 ID，表与视图按名称对应；2026-11-28 已实机验证 Spark 4.0.1",
)

FAKE = Engine(
    kind="fake",
    label="测试适配器",
    script_separators=("DELIMITER",),
    sql=SqlDialect(name="starrocks", default_catalog=INTERNAL_CATALOG, normalize=strip_alias_prefixes),
    name_levels=("catalog", "database", "table"),
    capabilities=frozenset({METADATA, VIEW_LINEAGE}),
    collector=lambda host, port, user, password, options: FakeConnector(options),
    is_test_adapter=True,
    needs_credentials=False,
    note="仅用于单元测试，结果会标记为测试数据",
)

BUILTIN = (STARROCKS, MYSQL, POSTGRES, CLICKHOUSE, SQLSERVER, ORACLE, DORIS, HIVE, TIDB, TRINO, SPARK, FAKE)
