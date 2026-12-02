"""v1.3：历史 SQL 批量导入已核验查询库（VQR）草稿。

一个业务域把可信报表背后的“问题 + SQL + 来源”整理成 CSV，批量导入为草稿：逐行给出结果（新建 / 重复 / 非法），
预览模式不写库，重复导入不重复建草稿；导入只产生草稿，复核与召回沿用现有流程（问数与分析只引用已批准的条目）。
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from avelis.api import governance as governance_api
from avelis.api.deps import current_user, get_session
from avelis.governance import vqr
from avelis.governance.errors import Forbidden, GovernanceError, Invalid
from avelis.models import AuditEvent, VerifiedQuery
from tests.unit.test_m3a_vqr_and_experiences import gov_state  # noqa: F401 - pytest 夹具

CSV_TEXT = (
    "﻿question,sql,source,title,dialect,tags\n"
    '各门店上月销售额,"SELECT store_id, SUM(amount) AS sales FROM dw.orders GROUP BY store_id",'
    "月度经营报表 第 3 页,门店销售额,,经营;门店\n"
    '门店销售额（同一 SQL，写法不同）,"select store_id ,  sum(amount) as sales from dw.orders group by store_id",'
    "月度经营报表 附录,,,\n"
    "删除测试,DELETE FROM dw.orders,运维脚本,,,\n"
    '没有来源的问题,"SELECT COUNT(*) FROM dw.orders",,,,\n'
    ",SELECT 1,问题为空,,,\n"
    "按月订单数,\"SELECT DATE_TRUNC('month', created_at) AS m, COUNT(*) FROM dw.orders GROUP BY 1\","
    "周报 SQL 仓库 q12,,postgres,\n"
)


def _statuses(result):
    return [(row["index"], row["status"]) for row in result["rows"]]


def _vqrs(session):
    return [row for (cls, _), row in session.store.items() if cls is VerifiedQuery]


def test_dry_run_reports_every_row_and_writes_nothing(gov_state):  # noqa: F811
    s, creator, *_ = gov_state
    result = vqr.import_vqr(s, creator, domain_id="domain-a", csv_text=CSV_TEXT, dialect="postgres", dry_run=True)
    assert result["dry_run"] is True
    assert _statuses(result) == [
        (1, "would_create"),
        (2, "duplicate"),
        (3, "invalid"),
        (4, "invalid"),
        (5, "invalid"),
        (6, "would_create"),
    ]
    rows = {row["index"]: row for row in result["rows"]}
    assert rows[2]["duplicate_of"] == "row 1"  # 同一文件内：规范化后的 SQL 相同
    assert "禁止" in rows[3]["reason"] or "SELECT" in rows[3]["reason"]
    assert "来源" in rows[4]["reason"]
    assert "问题" in rows[5]["reason"]
    assert rows[1]["title"] == "门店销售额" and rows[6]["title"] == "按月订单数"  # 没写标题时取问题
    assert result["summary"] == {"total": 6, "created": 0, "would_create": 2, "duplicate": 1, "invalid": 3}
    assert _vqrs(s) == []


def test_commit_creates_drafts_once_and_reimport_is_idempotent(gov_state):  # noqa: F811
    s, creator, *_ = gov_state
    first = vqr.import_vqr(s, creator, domain_id="domain-a", csv_text=CSV_TEXT, dry_run=False)
    assert first["summary"]["created"] == 2 and first["summary"]["would_create"] == 0
    created = [row for row in first["rows"] if row["status"] == "created"]
    assert all(row["vqr_id"] for row in created)
    drafts = _vqrs(s)
    assert len(drafts) == 2 and {d.status for d in drafts} == {"draft"}
    store = next(d for d in drafts if d.question == "各门店上月销售额")
    assert store.created_by == creator.id and store.domain_id == "domain-a"
    assert "来源：月度经营报表 第 3 页" in (store.notes or "")
    assert {"经营", "门店", "导入"} <= set(store.tags)
    imports = [e for (cls, _), e in s.store.items() if cls is AuditEvent and e.action == "vqr.import"]
    assert len(imports) == 1 and imports[0].detail["created"] == 2

    again = vqr.import_vqr(s, creator, domain_id="domain-a", csv_text=CSV_TEXT, dry_run=False)
    assert again["summary"]["created"] == 0
    dup = {row["index"]: row for row in again["rows"] if row["status"] == "duplicate"}
    assert dup[1]["duplicate_of"] == store.id  # 跨批次：同域内已有的未归档条目
    assert len(_vqrs(s)) == 2


def test_archived_entries_do_not_block_reimport(gov_state):  # noqa: F811
    s, creator, *_ = gov_state
    vqr.import_vqr(s, creator, domain_id="domain-a", csv_text=CSV_TEXT, dry_run=False)
    for draft in _vqrs(s):
        draft.status = "archived"
    again = vqr.import_vqr(s, creator, domain_id="domain-a", csv_text=CSV_TEXT, dry_run=True)
    assert [row["status"] for row in again["rows"]][:2] == ["would_create", "duplicate"]


def test_permissions_match_single_create(gov_state):  # noqa: F811
    s, creator, reviewer, viewer, outsider = gov_state
    with pytest.raises(Forbidden):
        vqr.import_vqr(s, viewer, domain_id="domain-a", csv_text=CSV_TEXT, dry_run=True)  # 只有 analyst 角色
    with pytest.raises(Forbidden):
        vqr.import_vqr(s, outsider, domain_id="domain-a", csv_text=CSV_TEXT, dry_run=True)  # 不在该业务域


@pytest.mark.parametrize(
    ("csv_text", "message"),
    [
        ("title,source\nx,y\n", "question"),  # 缺必需列
        ("question,sql,source\n" + "q,SELECT 1,s\n" * 501, "500"),  # 超过行数上限
        ("", "CSV"),
    ],
)
def test_malformed_files_are_rejected_as_a_whole(gov_state, csv_text, message):  # noqa: F811
    s, creator, *_ = gov_state
    with pytest.raises(Invalid) as caught:
        vqr.import_vqr(s, creator, domain_id="domain-a", csv_text=csv_text, dry_run=True)
    assert message in str(caught.value)


def test_chinese_headers_and_row_dialect_override(gov_state):  # noqa: F811
    s, creator, *_ = gov_state
    text = "问题,SQL,来源,方言\n按月订单数,SELECT TOP 5 id FROM dw.orders,BI 报表,tsql\n"
    result = vqr.import_vqr(s, creator, domain_id="domain-a", csv_text=text, dialect="postgres", dry_run=False)
    assert _statuses(result) == [(1, "created")]
    (draft,) = _vqrs(s)
    assert draft.dialect == "tsql"


def test_import_api(gov_state):  # noqa: F811
    s, creator, *_ = gov_state
    app = FastAPI()

    @app.exception_handler(GovernanceError)
    async def governance_error(_request, exc: GovernanceError):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message, **exc.detail})

    app.include_router(governance_api.router)
    app.dependency_overrides[current_user] = lambda: creator
    app.dependency_overrides[get_session] = lambda: s
    with TestClient(app) as client:
        preview = client.post(
            "/api/verified-queries/import",
            json={"domain_id": "domain-a", "csv_text": CSV_TEXT, "dialect": "postgres", "dry_run": True},
        )
        assert preview.status_code == 200, preview.text
        assert preview.json()["summary"]["would_create"] == 2 and _vqrs(s) == []
        commit = client.post(
            "/api/verified-queries/import", json={"domain_id": "domain-a", "csv_text": CSV_TEXT, "dry_run": False}
        )
        assert commit.status_code == 200 and commit.json()["summary"]["created"] == 2
        too_big = client.post(
            "/api/verified-queries/import", json={"domain_id": "domain-a", "csv_text": "x" * 2_000_001, "dry_run": True}
        )
        assert too_big.status_code == 422


def test_unquoted_commas_make_the_row_invalid_instead_of_guessing(gov_state):  # noqa: F811
    """字段里有逗号却没加双引号时，列数和表头对不上：整行判为不导入并说明原因，不猜哪些逗号属于哪一列。"""
    s, creator, *_ = gov_state
    text = "question,sql,source\n按门店汇总,SELECT store_id, SUM(amount) FROM dw.orders GROUP BY store_id,报表\n"
    result = vqr.import_vqr(s, creator, domain_id="domain-a", csv_text=text, dry_run=True)
    (row,) = result["rows"]
    assert row["status"] == "invalid" and "引号" in row["reason"]


def test_rows_exceeding_editor_limits_are_rejected(gov_state):  # noqa: F811
    """导入的草稿必须能在编辑器里继续保存：超出编辑器字段上限的行判为不导入（#192 评审）。"""
    s, creator, *_ = gov_state
    long_question = "问" * 4001
    long_sql = "SELECT '" + "x" * 20001 + "' AS v"
    many_tags = ";".join(f"t{i}" for i in range(20))  # 加上自动的“导入”标签共 21 个
    text = (
        "question,sql,source,tags\n"
        f"{long_question},SELECT 1,报表,\n"
        f'长 SQL,"{long_sql}",报表,\n'
        f"标签太多,SELECT 2,报表,{many_tags}\n"
        "正常,SELECT 3,报表,a;b\n"
    )
    result = vqr.import_vqr(s, creator, domain_id="domain-a", csv_text=text, dry_run=True)
    assert [row["status"] for row in result["rows"]] == ["invalid", "invalid", "invalid", "would_create"]
    reasons = [row["reason"] for row in result["rows"][:3]]
    assert "4000" in reasons[0] and "20000" in reasons[1] and "20" in reasons[2]


def test_row_reasons_follow_the_request_language(gov_state):  # noqa: F811
    from avelis.i18n import locale_context

    s, creator, *_ = gov_state
    with locale_context("en"):
        result = vqr.import_vqr(
            s, creator, domain_id="domain-a", csv_text="question,sql,source\nq,SELECT 1,\n", dry_run=True
        )
    assert result["rows"][0]["reason"] == "The source must not be empty"


def test_committing_imports_lock_the_domain_row_first(gov_state):  # noqa: F811
    """同一业务域的正式导入串行执行：读取已有条目前先锁住业务域行，并发重试不会各建一份草稿。预览不加锁。"""
    from avelis.models import Domain

    s, creator, *_ = gov_state
    vqr.import_vqr(s, creator, domain_id="domain-a", csv_text=CSV_TEXT, dry_run=True)
    assert (Domain, "domain-a") not in s.locks
    vqr.import_vqr(s, creator, domain_id="domain-a", csv_text=CSV_TEXT, dry_run=False)
    assert (Domain, "domain-a") in s.locks


def test_source_must_fit_the_generated_notes(gov_state):  # noqa: F811
    """备注写成“来源：<来源>”，整体不能超过编辑器的 2000 字上限（#192 评审）。"""
    s, creator, *_ = gov_state
    text = f"question,sql,source\nq1,SELECT 1,{'源' * 1998}\nq2,SELECT 2,{'源' * 1997}\n"
    result = vqr.import_vqr(s, creator, domain_id="domain-a", csv_text=text, dry_run=True)
    assert [row["status"] for row in result["rows"]] == ["invalid", "would_create"]
    assert "2000" in result["rows"][0]["reason"]


def test_fingerprint_respects_identifier_case_rules_of_each_dialect(gov_state):  # noqa: F811
    """去重按方言的标识符规则规范化：大小写敏感的引擎里 A 与 a 是不同的列，大小写不敏感的仍算重复（#192 评审）。"""
    s, creator, *_ = gov_state
    ch = "question,sql,source,dialect\nq1,SELECT A FROM t,报表,clickhouse\nq2,SELECT a FROM t,报表,clickhouse\n"
    result = vqr.import_vqr(s, creator, domain_id="domain-a", csv_text=ch, dry_run=True)
    assert [row["status"] for row in result["rows"]] == ["would_create", "would_create"]
    pg = "question,sql,source,dialect\nq1,SELECT A FROM t,报表,postgres\nq2,select a from t,报表,postgres\n"
    result = vqr.import_vqr(s, creator, domain_id="domain-a", csv_text=pg, dry_run=True)
    assert [row["status"] for row in result["rows"]] == ["would_create", "duplicate"]


def test_same_sql_in_different_engines_is_not_a_duplicate(gov_state):  # noqa: F811
    """同样的 SQL 在不同引擎里含义可能不同（如 LENGTH 按字符还是按字节），去重带上引擎。

    同一引擎的别名仍算重复（#192 评审）。
    """
    s, creator, *_ = gov_state
    text = (
        "question,sql,source,dialect\n"
        "q1,SELECT LENGTH(name) FROM t,报表,postgres\n"
        "q2,SELECT LENGTH(name) FROM t,报表,mysql\n"
        "q3,SELECT LENGTH(name) FROM t,报表,starrocks\n"
        "q4,SELECT LENGTH(name) FROM t,报表,postgresql\n"
    )
    result = vqr.import_vqr(s, creator, domain_id="domain-a", csv_text=text, dry_run=True)
    assert [row["status"] for row in result["rows"]] == ["would_create", "would_create", "would_create", "duplicate"]
