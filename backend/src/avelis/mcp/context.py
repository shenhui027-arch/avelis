"""MCP 上下文模式新增工具（ADR 0023 §2）：资产、标准查询、经验检索与受治理的只读探索查询。

全部按令牌所代表用户的现有权限执行，和页面、分析智能体看到的范围一致；只组装既有服务，不新写权限判断。
ToolService 通过多重继承获得这些方法；self.session / self.user / self.settings 由 ToolService 提供。
"""

from __future__ import annotations

from sys import maxsize

from pymysql.err import MySQLError
from sqlalchemy import select
from sqlalchemy.orm import Session

from avelis import modelcfg
from avelis.analysis import evidence, exploration
from avelis.analysis.retrieval import qualified, search_readable_assets
from avelis.analysis.tools import AnalysisToolbox
from avelis.ask.service import visible_metric
from avelis.config import Settings
from avelis.connectors.base import QueryError, QueryResult
from avelis.engines import CapabilityMissing, CredentialMissing, UnsupportedEngine
from avelis.governance import access, data_policy, dossier, experiences, lineage_notes, vqr
from avelis.governance.errors import GovernanceError, Invalid, NotFound
from avelis.i18n import Msg, gettext, translate
from avelis.models import Answer, Asset, AssetVersion, Datasource, Domain, User
from avelis.retrieval_hybrid import SearchDocument, hybrid_rank

QUERY_MAX_ROWS = 200  # query_data 单次最多返回的行数，同时不超过 settings.query_max_rows
QUERY_TIMEOUT_SECONDS = 60  # 与分析智能体探索查询的单条超时一致
TEXT_LIMIT = 300  # 注释、说明类自由文本截断长度


def _check_limit(limit: int) -> None:
    if not 1 <= limit <= 50:
        raise Invalid("limit 须为 1 到 50")


def _domain_view(session: Session, domain_id: str | None) -> dict | None:
    domain = session.get(Domain, domain_id) if domain_id is not None else None
    return {"id": domain.id, "name": domain.name} if domain is not None else None


def _datasource_view(session: Session, datasource_id: str) -> dict:
    datasource = session.get(Datasource, datasource_id)
    return {
        "name": datasource.name if datasource is not None else None,
        "engine": datasource.kind if datasource is not None else None,
    }


class ContextTools:
    session: Session
    user: User
    settings: Settings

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
        _check_limit(limit)
        hits, _ = search_readable_assets(self.session, self.user, keyword, domain_id=domain_id, limit=limit)
        return [
            {
                **{key: hit[key] for key in ("id", "qualified", "kind", "matched_columns")},
                "datasource": _datasource_view(self.session, hit["datasource_id"]),
                "domain": _domain_view(self.session, hit["domain_id"]),
                "comment": (hit["comment"] or "")[:TEXT_LIMIT] or None,
            }
            for hit in hits
        ]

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
        allowed = access.domain_ids(self.session, self.user)
        found = self.session.get(Asset, asset)
        if found is None and len(parts := asset.split(".")) == 3:
            catalog, db, name = parts
            candidates = self.session.scalars(
                select(Asset)
                .where(Asset.catalog_name == catalog, Asset.db_name == db, Asset.name == name)
                .order_by((Asset.status == "active").desc(), Asset.id)
            )
            found = next((a for a in candidates if access.can_read_asset(self.session, self.user, a, allowed)), None)
        if found is None or not access.can_read_asset(self.session, self.user, found, allowed):
            raise NotFound("资产不存在或无权访问")

        fields = dossier.field_lineage(self.session, found)
        notes = lineage_notes.notes_for(self.session, found, {f["column"]: f["basis_hash"] for f in fields})
        confirmed = {column: note["text"] for column, note in notes.items() if note["status"] == "confirmed"}
        version = self.session.get(AssetVersion, found.current_version_id) if found.current_version_id else None
        comment = (version.comment or "").strip() if version else ""
        columns = dossier._columns(self.session, found)
        upstream, downstream = dossier.neighbors(self.session, self.user, found)
        return {
            "id": found.id,
            "qualified": qualified(found),
            "kind": found.kind,
            "datasource": _datasource_view(self.session, found.datasource_id),
            "domain": _domain_view(self.session, found.domain_id),
            "comment": (comment or confirmed.get("", ""))[:TEXT_LIMIT] or None,
            "columns": [
                {
                    "name": column.name,
                    "type": column.data_type,
                    "comment": (column.comment or "")[:TEXT_LIMIT] or None,
                    "note": (confirmed.get(column.name) or "")[:TEXT_LIMIT] or None,
                }
                for column in columns[:500]
            ],
            "columns_truncated": len(columns) > 500,
            "upstream": [item["ref"] for item in upstream if item["asset_id"]],
            "downstream": [item["ref"] for item in downstream if item["asset_id"]],
            "metrics": [
                {"code": item["code"], "name": item["name"]}
                for item in dossier.metrics_using(self.session, self.user, found)
            ],
        }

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
        _check_limit(limit)
        allowed = access.domain_ids(self.session, self.user)
        if domain_id is not None and domain_id not in allowed:
            return []

        # 口径权限过滤后再截断，避免不可见条目挤掉可见结果。
        candidates = vqr.list_vqr(
            self.session, self.user, domain_id=domain_id, status="approved", q=keyword, limit=maxsize
        )
        checked: dict[str, bool] = {}
        results = []
        for item in candidates:
            codes = item["metric_codes"]
            if metric and metric not in codes:
                continue
            for code in codes:
                if code not in checked:
                    checked[code] = visible_metric(self.session, code, allowed)[1] is not None
            if not all(checked[code] for code in codes):
                continue
            domain = _domain_view(self.session, item["domain_id"])
            if domain is None:
                continue
            results.append(
                {
                    "id": item["id"],
                    "question": item["question"],
                    "sql": item["sql_text"],
                    "dialect": item["dialect"],
                    "domain": domain,
                    "metric_codes": codes,
                    "source": self._vqr_source(item),
                    "approved_at": item["approved_at"],
                }
            )
            if len(results) == limit:
                break
        return results

    def _vqr_source(self, item: dict) -> dict:
        from avelis.analysis.service import visible_run

        answer_id, run_id = item["source_answer_id"], item["source_run_id"]
        answer = self.session.get(Answer, answer_id) if answer_id else None
        if run_id:
            try:
                visible_run(self.session, self.user, run_id)
            except NotFound:
                run_id = None
        return {
            "answer_id": answer_id if answer is not None and answer.asked_by == self.user.id else None,
            "run_id": run_id,
        }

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
        _check_limit(limit)
        allowed = access.domain_ids(self.session, self.user)
        structured = bool(metric or asset)
        keyword = keyword.strip()
        if structured:
            candidates = experiences.recall(
                self.session,
                self.user,
                metric_codes=[metric] if metric else [],
                asset_keys=[asset] if asset else [],
                question=keyword,
                k=experiences.RECALL_SCAN,
                char_limit=maxsize,
            )
        else:
            candidates = [
                *experiences.list_experiences(self.session, self.user),
                *experiences.list_experiences(self.session, self.user, scope="domain", review_status="approved"),
            ]
            candidates.sort(key=lambda item: item["created_at"], reverse=True)

        results = {}
        documents = []
        for item in candidates:
            if item["status"] != "active" or (
                item["scope"] == "domain" and (item["review_status"] != "approved" or item["domain_id"] not in allowed)
            ):
                continue
            try:
                _, metrics, assets = experiences._resolve_refs(self.session, self.user, item["refs"], allowed=allowed)
            except GovernanceError:
                continue
            refs = evidence.describe_refs(self.session, self.user, item["refs"])
            if any(not ref["visible"] for ref in refs):
                continue
            results[item["id"]] = {
                **{key: item[key] for key in ("id", "kind", "content", "scope")},
                "domain": _domain_view(self.session, item["domain_id"]) if item["scope"] == "domain" else None,
                "version_no": item["version"],
                "refs": [{"object_type": ref["object_type"], "label": ref["label"]} for ref in refs],
            }
            if keyword and not structured:
                labels = " ".join(sorted(metrics | assets | {ref["label"] for ref in refs}))
                documents.append(
                    SearchDocument(
                        key=item["id"],
                        fields=[(3.0, item["content"]), (1.5, labels)],
                        semantic_text=f"{item['content']} {labels}",
                    )
                )
            elif len(results) == limit:
                break
        if keyword and not structured:
            return [results[key] for key, score in hybrid_rank(keyword, documents) if score > 0.0][:limit]
        return list(results.values())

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
        cap = min(QUERY_MAX_ROWS, self.settings.query_max_rows)
        invalid = None
        if not 1 <= len(sql) <= 20000:
            invalid = Invalid("sql 须为 1 到 20000 个字符")
        elif not 1 <= len(purpose) <= 500:
            invalid = Invalid("purpose 须为 1 到 500 个字符")
        elif not 1 <= max_rows <= cap:
            invalid = Invalid(Msg("max_rows 须为 1 到 {limit}", limit=cap))
        if invalid is not None:
            exploration.record(
                self.session,
                self.user,
                None,
                channel="mcp",
                source=None,
                purpose="",
                outcome="rejected",
                error=exploration.ExploreRejected("parameters", "invalid_arguments", translate(invalid.message)),
            )
            # 参数错误随后会由 MCP 入口回滚；此时只有拒绝审计需要保留。
            self.session.commit()
            raise invalid

        attempt = exploration.ExploreAttempt()
        limits = {"max_rows": max_rows, "mem_limit_bytes": AnalysisToolbox.EXPLORE_MEM_LIMIT}

        def record(
            outcome: str,
            *,
            error: exploration.ExploreRejected | QueryError | None = None,
            result: QueryResult | None = None,
            identity: str | None = None,
        ) -> None:
            exploration.record(
                self.session,
                self.user,
                None,
                channel="mcp",
                source=attempt.source,
                validated=attempt.validated,
                purpose=purpose,
                outcome=outcome,
                error=error,
                result=result,
                limits=limits,
                identity=identity,
            )

        def rejected(error: exploration.ExploreRejected) -> dict:
            outcome = "withheld" if attempt.sent else "rejected"
            record(outcome, error=error)
            return {
                "status": outcome,
                "stage": error.stage,
                "code": error.code,
                "message": error.message,
                "hints": error.hints,
                "sent_to_database": attempt.sent,
            }

        try:
            execution = exploration.execute_query(
                self.session,
                self.user,
                sql,
                attempt,
                limits=limits,
                timezone_for=lambda: self.settings.business_timezone,
                timeout_for=lambda: QUERY_TIMEOUT_SECONDS,
                may_execute=lambda: modelcfg.policy(self.session)["send_results"],
            )
        except exploration.ExploreRejected as exc:
            return rejected(exc)
        except (QueryError, CapabilityMissing, CredentialMissing, UnsupportedEngine, MySQLError, OSError) as exc:
            # 数据库报错可能含未授权的对象名或字段值。
            if not attempt.sent:
                code = exc.code if isinstance(exc, QueryError) else "source_unavailable"
                return rejected(exploration.ExploreRejected("binding", code, gettext("无法核对探索查询的数据源")))
            message = gettext("探索查询执行失败")
            failure = exc if isinstance(exc, QueryError) else QueryError("other", None, message)
            record("failed", error=failure)
            return {"status": "failed", "code": failure.code, "message": message, "sent_to_database": True}

        source, validated = attempt.source, attempt.validated
        assert source is not None and validated is not None
        query = {"sql": validated.sql, "datasource": source.datasource.name, "engine": source.datasource.kind}
        if execution is None:
            record("validated")
            return {
                "status": "validated",
                **query,
                "data_returned": False,
                "note": gettext("数据外发已关闭，探索查询仅完成校验"),
            }

        result, specs = execution
        columns = list(result.columns)
        rows, masking = data_policy.apply_pii_masking(columns, result.rows, specs, user_roles=set(), for_llm=True)
        record("ok", result=result, identity=exploration.execution_identity(self.session, source.datasource))
        return {
            "status": "ok",
            **query,
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "truncated": result.truncated,
            "data_returned": True,
            "masked_columns": [entry["column"] for entry in masking],
            "note": gettext("探索查询（未经口径审核）：结果仅供探索分析参考"),
        }
