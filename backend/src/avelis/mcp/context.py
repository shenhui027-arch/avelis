"""MCP 上下文模式新增工具（ADR 0023 §2）：资产、标准查询、经验检索与受治理的只读探索查询。

全部按令牌所代表用户的现有权限执行，和页面、分析智能体看到的范围一致；只组装既有服务，不新写权限判断。
ToolService 通过多重继承获得这些方法；self.session / self.user / self.settings 由 ToolService 提供。
"""

from __future__ import annotations

from typing import Any

QUERY_MAX_ROWS = 200  # query_data 单次最多返回的行数，同时不超过 settings.query_max_rows
QUERY_TIMEOUT_SECONDS = 60  # 与分析智能体探索查询的单条超时一致
TEXT_LIMIT = 300  # 注释、说明类自由文本截断长度


class ContextTools:
    session: Any
    user: Any
    settings: Any

    def search_assets(self, keyword: str = "", domain_id: str | None = None, limit: int = 20) -> list[dict]:
        """检索当前用户可读的资产。

        - limit 1–50，越界抛 Invalid。domain_id 给定但不可见时返回空列表（不区分不存在与无权）。
        - 只含 status=active、kind != "catalog_table"、access.can_read_asset 为真的资产。
        - keyword 为空时按限定名排序返回前 limit 个；非空时匹配限定名、表注释、字段名与字段注释，
          复用分析智能体 search_assets 的同一套匹配与 hybrid_rank 排序（把 AnalysisToolbox.search_assets 的检索
          抽成 analysis/retrieval.py 里的公共函数供两边调用，不复制一份）。
        - 每项：{"id", "qualified", "kind", "datasource": {"name", "engine"}, "domain": {"id", "name"} | None,
          "comment": 截断到 TEXT_LIMIT 的表注释或 None, "matched_columns": 至多 10 个命中的字段名}。
        """
        raise NotImplementedError  # TODO(codex)

    def get_asset(self, asset: str) -> dict:
        """读取一张可读资产：asset 可以是资产 id，也可以是限定名 catalog.db.name（大小写按库内原值精确匹配）。

        不存在或不可读一律抛 NotFound("资产不存在或无权访问")。复用 governance.dossier 的 build/neighbors/
        metrics_using/field_lineage，返回：
        {"id", "qualified", "kind", "datasource": {"name", "engine"}, "domain": {"id", "name"} | None,
         "comment": 表注释或整表说明（TEXT_LIMIT 截断）,
         "columns": [{"name", "type", "comment", "note"}]  # note=负责人确认的字段说明文本或 None；最多 500 列，
         "columns_truncated": bool,
         "upstream": [限定名…], "downstream": [限定名…],  # 只含可读资产
         "metrics": [{"code", "name"}]}  # 使用该资产的可见口径
        不返回 field_lineage 的 expression、produced 的 SQL、asked 统计、可编辑标记等页面专用字段。
        """
        raise NotImplementedError  # TODO(codex)

    def search_verified_queries(
        self, keyword: str = "", domain_id: str | None = None, metric: str | None = None, limit: int = 10
    ) -> list[dict]:
        """检索已批准的标准查询（VQR）。

        - limit 1–50。只返回 status=approved、所在业务域可见、metric_codes 中每个口径都 visible_metric 可见的条目
          （与 governance.vqr.recall_vqr 的可见性规则相同；复用 list_vqr / _vqr_doc / hybrid_rank，不新写排序）。
        - metric 给定时只保留 metric_codes 含该编码的条目。keyword 与 metric 都为空时按更新时间倒序。
        - 每项：{"id", "question", "sql", "dialect", "domain": {"id", "name"}, "metric_codes", "source",
          "approved_at"}；不返回复核人、备注、导入指纹等管理字段。
        """
        raise NotImplementedError  # TODO(codex)

    def search_experiences(
        self, keyword: str = "", metric: str | None = None, asset: str | None = None, limit: int = 10
    ) -> list[dict]:
        """检索本人有效的个人经验与所属业务域已批准的经验（与 governance.experiences.recall 的范围一致）。

        - limit 1–50。metric（口径编码）或 asset（限定名）给定时走 experiences.recall 的结构化召回；
          只有 keyword 时在同一可见范围内按 hybrid_rank 排序；三者都空时按创建时间倒序。
        - 引用了当前用户不可见对象的经验整条不返回。
        - 每项：{"id", "kind", "content", "scope": "personal" | "domain", "domain": {"id", "name"} | None,
          "version_no", "refs": [{"object_type", "label"}]}；不返回原始对话、来源运行 id 等。
        """
        raise NotImplementedError  # TODO(codex)

    def query_data(self, sql: str, purpose: str, max_rows: int = QUERY_MAX_ROWS) -> dict:
        """受治理的只读探索查询：与分析智能体 AnalysisToolbox._explore 同一条管线（ADR 0023 §2）。

        顺序：参数检查 → exploration.route → exploration.validate（max_rows）→ 数据外发关闭时到此为止 →
        query_connector + exploration.live_check → exploration.recheck_access → connector.execute_explore
        （timeout=QUERY_TIMEOUT_SECONDS，mem_limit 同 AnalysisToolbox.EXPLORE_MEM_LIMIT，业务时区）→
        交付前 recheck_access + 列名核对 → 脱敏（data_policy.apply_pii_masking，for_llm=True：结果交给外部模型）。
        把 _explore 里“校验到执行、脱敏”的公共部分抽到 analysis/exploration.py 的函数里，两边共用；
        不复制一份管线，也不改变分析智能体现有行为（预算计数、数据集保存仍只在工具箱里做）。

        参数：sql 1–20000 字符、purpose 1–500 字符、max_rows 1–min(QUERY_MAX_ROWS, settings.query_max_rows)，
        越界抛 Invalid。数据源未开启探索或引擎无探索档案时按 route 的拒绝原样返回。

        返回（不抛异常的业务结果）：
        - 校验拒绝：{"status": "rejected", "stage", "code", "message", "hints", "sent_to_database": False}
        - 执行后被拦（撤权、列不一致）：{"status": "withheld", ..., "sent_to_database": True}
        - 执行失败：{"status": "failed", "code", "message", "sent_to_database": True}
        - 数据外发关闭：{"status": "validated", "sql": 校验后的目标方言 SQL, "datasource", "engine",
          "data_returned": False, "note"}
        - 成功：{"status": "ok", "sql", "datasource", "engine", "columns": [名…], "rows": [[…]…],
          "row_count", "truncated", "data_returned": True, "masked_columns": [列名…],
          "note": "探索查询（未经口径审核）……"}
        每次（含拒绝）都调用 exploration.record 写审计，run_id=None、channel="mcp"。
        """
        raise NotImplementedError  # TODO(codex)
