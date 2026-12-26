"""AG-UI 双向宿主上下文（host_state）与白名单前端工具（client_tools）单元测试。"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from avelis.analysis import client_tools
from avelis.analysis.selections import MAX_HOST_STATE_BYTES, PageContextIn, format_selections_for_prompt
from avelis.governance.errors import Forbidden, Invalid
from avelis.models import AnalysisRun, AnalysisStep, AuditEvent, ClientActionReceipt, User
from tests.unit.test_dashboards import board_api, board_db  # noqa: F401
from tests.unit.test_report_delivery import db  # noqa: F401


def test_page_context_accepts_four_structured_host_states():
    cases = [
        {
            "kind": "dashboard",
            "id": "dash-1",
            "name": "Board A",
            "host_state": {
                "page": "dashboard",
                "dashboard_id": "dash-1",
                "title": "Board A",
                "version": 3,
                "date_from": "2026-01-01",
                "date_to": "2026-01-31",
                "member_filter": {"dimension": "region_code", "value": "A1", "source_card_id": "c-1"},
                "card_ids": ["c-1", "c-2"],
            },
        },
        {
            "kind": "lineage_node",
            "id": "asset-1",
            "host_state": {
                "page": "lineage",
                "view": "graph",
                "selected_asset_id": "asset-1",
                "selected_column": "amount",
                "direction": "both",
                "depth": 2,
                "domain_ids": ["dom-1"],
            },
        },
        {
            "kind": "metric",
            "id": "metric-1",
            "host_state": {
                "page": "catalog",
                "section": "metrics",
                "entity_id": "metric-1",
                "search": "metric_alpha",
                "status_filter": "published",
                "selected_metric_ids": ["metric-1", "metric-2"],
            },
        },
        {
            "kind": "change_set",
            "id": "cs-1",
            "host_state": {
                "page": "changes",
                "view": "sets",
                "status_filter": "open",
                "active_change_set_id": "cs-1",
                "selected_change_set_ids": ["cs-1", "cs-2"],
            },
        },
    ]
    for raw in cases:
        parsed = PageContextIn.model_validate(raw)
        dumped = parsed.model_dump(exclude_none=True)
        assert dumped["host_state"]["page"] == raw["host_state"]["page"]
        prompt = format_selections_for_prompt([], dumped)
        assert raw["host_state"]["page"] in prompt


def test_page_context_rejects_oversized_host_state_raw_sql_and_secrets():
    with pytest.raises(ValidationError):
        PageContextIn.model_validate(
            {
                "kind": "dashboard",
                "id": "dash-1",
                "host_state": {
                    "page": "dashboard",
                    "dashboard_id": "dash-1",
                    "title": "SELECT * FROM analytics_table",
                },
            }
        )

    with pytest.raises(ValidationError):
        PageContextIn.model_validate(
            {
                "kind": "catalog",
                "id": "metric-1",
                "host_state": {
                    "page": "catalog",
                    "section": "metrics",
                    "search": "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
                },
            }
        )

    with pytest.raises(ValidationError):
        PageContextIn.model_validate(
            {
                "kind": "catalog",
                "id": "metric-1",
                "host_state": {
                    "page": "catalog",
                    "section": "metrics",
                    "api_key": "secret-value",
                },
            }
        )

    # Oversized payload (> 8KB) must fail validation
    huge_ids = [f"m-{i:02d}-" + ("x" * 180) for i in range(50)]
    assert len(json.dumps({"page": "catalog", "selected_metric_ids": huge_ids}).encode()) > MAX_HOST_STATE_BYTES
    with pytest.raises(ValidationError):
        PageContextIn.model_validate(
            {
                "kind": "metric",
                "id": "metric-1",
                "host_state": {
                    "page": "catalog",
                    "section": "metrics",
                    "selected_metric_ids": huge_ids,
                },
            }
        )


def test_client_tools_whitelist_and_confirmation_rules():
    assert set(client_tools.CLIENT_TOOL_NAMES) == {
        "navigate_to",
        "set_dashboard_filter",
        "focus_lineage_node",
        "open_version_diff",
        "draft_dashboard_card",
        "stage_batch_review",
    }

    # Read-only tools default to requires_confirmation=False
    nav = client_tools.validate_client_action("navigate_to", {"path": "/dashboards/d-1?tab=overview"})
    assert nav.read_only is True and nav.requires_confirmation is False

    flt = client_tools.validate_client_action(
        "set_dashboard_filter",
        {"dashboard_id": "d-1", "start_date": "2026-01-01", "end_date": "2026-01-31"},
    )
    assert flt.read_only is True and flt.requires_confirmation is False

    lin = client_tools.validate_client_action(
        "focus_lineage_node",
        {"asset_id": "a-1", "column": "col_a", "direction": "upstream", "depth": 3},
    )
    assert lin.read_only is True and lin.requires_confirmation is False

    diff = client_tools.validate_client_action(
        "open_version_diff",
        {"entity_type": "metric", "entity_id": "m-1", "from_version": 1, "to_version": 2},
    )
    assert diff.read_only is True and diff.requires_confirmation is False

    # Write tools MUST ALWAYS enforce requires_confirmation=True
    draft = client_tools.validate_client_action(
        "draft_dashboard_card",
        {"dashboard_id": "d-1", "title": "Summary Card", "component": "chart", "dataset_ref": "D1"},
    )
    assert draft.read_only is False and draft.requires_confirmation is True

    review = client_tools.validate_client_action(
        "stage_batch_review",
        {"target_type": "change_set", "target_ids": ["cs-1", "cs-2"], "action": "acknowledge"},
    )
    assert review.read_only is False and review.requires_confirmation is True

    # Schema & prompt helpers
    schema = client_tools.propose_ui_action_tool_schema()
    assert schema["name"] == "propose_ui_action"
    assert set(schema["parameters"]["properties"]["tool"]["enum"]) == set(client_tools.CLIENT_TOOL_NAMES)
    prompt = client_tools.render_client_tools_prompt()
    for name in client_tools.CLIENT_TOOL_NAMES:
        assert name in prompt


@pytest.mark.parametrize(
    "bad_path",
    [
        "https://evil.example/steal",
        "//evil.example/path",
        "javascript:alert(1)",
        "/dashboards/../../etc/passwd",
        "/unknown-route",
        "/settings/no-such-page",
        "/analysis\n/evil",
    ],
)
def test_navigate_to_blocks_non_whitelisted_or_external_routes(bad_path):
    assert not client_tools.is_allowed_app_route(bad_path)
    with pytest.raises(Invalid):
        client_tools.validate_client_action("navigate_to", {"path": bad_path})


def test_client_tool_validation_rejects_bad_args_and_unknown_tools():
    with pytest.raises(Invalid):
        client_tools.validate_client_action("eval_js", {"code": "alert(1)"})
    with pytest.raises(Invalid):
        client_tools.validate_client_action(
            "set_dashboard_filter",
            {"dashboard_id": "d-1", "start_date": "2026-02-01", "end_date": "2026-01-01"},
        )
    with pytest.raises(Invalid):
        client_tools.validate_client_action(
            "draft_dashboard_card",
            {"dashboard_id": "d-1", "title": "Unbound card", "component": "kpi"},
        )


def test_client_action_result_endpoint_enforces_ownership_and_audits(board_api):
    session = board_api.db.session
    owner = board_api.db.owner
    reader = board_api.db.reader

    run = AnalysisRun(user_id=owner.id, question="Check host bridge", trigger="manual", status="succeeded")
    session.add(run)
    session.flush()
    action = client_tools.validate_client_action(
        "navigate_to",
        {"path": "/lineage?asset=a-1"},
        action_id="act_test_001",
    )
    step = AnalysisStep(
        run_id=run.id,
        seq=1,
        kind="tool",
        tool="propose_ui_action",
        args={"tool": "navigate_to", "args": {"path": "/lineage?asset=a-1"}},
        status="ok",
        output={"client_action": action.model_dump(exclude_none=True)},
    )
    session.add(step)
    session.commit()

    # Non-owner cannot submit receipt (invisible / forbidden)
    board_api.actors["user"] = reader
    forbidden = board_api.http.post(
        f"/api/analysis/runs/{run.id}/client-action-result",
        json={"action_id": "act_test_001", "tool": "navigate_to", "status": "applied"},
    )
    assert forbidden.status_code in (403, 404)

    # A receipt identifies the proposal but never takes the next worker sequence.
    board_api.actors["user"] = owner
    ok = board_api.http.post(
        f"/api/analysis/runs/{run.id}/client-action-result",
        json={
            "action_id": "act_test_001",
            "tool": "navigate_to",
            "status": "applied",
            "message": "Navigated to lineage",
            "metadata": {"from_path": "/dashboards/d-1"},
        },
    )
    assert ok.status_code == 200, ok.text
    payload = ok.json()
    assert payload["run_id"] == run.id
    assert payload["action_id"] == "act_test_001"
    assert payload["status"] == "applied"
    assert payload["step_seq"] == 1
    saved = session.get(ClientActionReceipt, (run.id, action.action_id))
    assert saved.tool == "navigate_to" and saved.status == "applied"
    url = f"/api/analysis/runs/{run.id}/client-action-result"
    result = {"action_id": action.action_id, "tool": action.tool, "status": "applied"}
    assert board_api.http.post(url, json=result).json() == payload
    for invalid in ({"action_id": "missing"}, {"tool": "focus_lineage_node"}):
        assert board_api.http.post(url, json={**result, **invalid}).status_code == 422
    assert board_api.http.post(url, json={**result, "status": "rejected"}).status_code == 409

    # Reproduce the executor interleaving that previously violated UNIQUE(run_id, seq).
    session.add(AnalysisStep(run_id=run.id, seq=2, kind="tool", tool="list_metrics", status="ok"))
    session.commit()
    view = board_api.http.get(f"/api/analysis/runs/{run.id}").json()
    assert view["steps"][0]["output"]["client_action"]["status"] == "applied"
    assert [row["seq"] for row in view["steps"]] == [1, 2]
    assert (
        len(
            list(
                session.scalars(
                    select(AuditEvent).where(
                        AuditEvent.action == "analysis.client_action", AuditEvent.object_id == run.id
                    )
                )
            )
        )
        == 1
    )
    undo = {**result, "status": "undone"}
    first = board_api.http.post(url, json=undo)
    assert first.status_code == 200
    assert board_api.http.post(url, json=undo).json() == first.json()
    assert board_api.http.post(url, json=result).status_code == 409
    view = board_api.http.get(f"/api/analysis/runs/{run.id}").json()
    assert view["steps"][0]["output"]["client_action"]["status"] == "undone"

    audit_row = session.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "analysis.client_action",
            AuditEvent.object_id == run.id,
        )
    )
    assert audit_row is not None
    assert audit_row.detail["action_id"] == "act_test_001"
    assert audit_row.detail["tool"] == "navigate_to"

    # Admin who is not run owner is still forbidden from submitting receipt via record_client_action_result
    admin_user = session.get(User, board_api.db.admin.id)
    assert admin_user is not None
    with pytest.raises(Forbidden):
        client_tools.record_client_action_result(
            session,
            admin_user,
            run.id,
            client_tools.ClientActionResultIn(action_id="act_test_001", tool="navigate_to", status="applied"),
        )


def test_sse_v2_forwards_client_action_events(board_api):
    session = board_api.db.session
    owner = board_api.db.owner

    run = AnalysisRun(user_id=owner.id, question="Stream client action", trigger="manual", status="succeeded")
    session.add(run)
    session.flush()
    action = client_tools.validate_client_action(
        "focus_lineage_node",
        {"asset_id": "asset-42", "direction": "upstream", "depth": 2},
        action_id="act_sse_001",
        title="Focus upstream lineage",
    )
    session.add(
        AnalysisStep(
            run_id=run.id,
            seq=1,
            kind="tool",
            tool="propose_ui_action",
            args={"tool": "focus_lineage_node", "args": {"asset_id": "asset-42"}},
            status="ok",
            output={"client_action": action.model_dump(exclude_none=True)},
        )
    )
    session.commit()

    board_api.actors["user"] = owner
    resp = board_api.http.get(f"/api/analysis/runs/{run.id}/stream?protocol=v2")
    assert resp.status_code == 200
    body = resp.text
    assert "event: client_action" in body
    assert '"action_id": "act_sse_001"' in body or '"action_id":"act_sse_001"' in body
    assert '"tool": "focus_lineage_node"' in body or '"tool":"focus_lineage_node"' in body


def test_running_receipt_replays_legacy_steps_and_rejects_premature_undo(board_api):
    session = board_api.db.session
    owner = board_api.db.owner
    board_api.actors["user"] = owner
    run = AnalysisRun(user_id=owner.id, question="Run", trigger="manual", status="running")
    session.add(run)
    session.flush()
    action = client_tools.validate_client_action("navigate_to", {"path": "/lineage"})
    session.add(
        AnalysisStep(
            run_id=run.id,
            seq=1,
            kind="tool",
            tool="propose_ui_action",
            status="ok",
            output={"client_action": action.model_dump()},
        )
    )
    session.commit()
    result = {"action_id": action.action_id, "tool": action.tool, "status": "undone"}
    url = f"/api/analysis/runs/{run.id}/client-action-result"
    assert board_api.http.post(url, json=result).status_code == 409
    session.add(
        AnalysisStep(
            run_id=run.id,
            seq=2,
            kind="user",
            tool="client_action_result",
            status="ok",
            output={**result, "status": "applied"},
        )
    )
    session.commit()
    assert board_api.http.post(url, json=result).status_code == 200
    assert session.get(ClientActionReceipt, (run.id, action.action_id)).status == "undone"
    assert len(list(session.scalars(select(AnalysisStep).where(AnalysisStep.run_id == run.id)))) == 2
    assert (
        client_tools.extract_client_action_from_step(
            {
                "tool": "propose_ui_action",
                "status": "ok",
                "seq": 1,
                "output": {"client_action": {**action.model_dump(), "status": "undone"}},
            }
        )["status"]
        == "undone"
    )


@pytest.mark.parametrize(
    ("page", "field"), [("catalog", "selected_metric_ids"), ("changes", "selected_change_set_ids")]
)
def test_host_selection_budget_explains_partial_context(page, field):
    ids = [str(i) for i in range(50)]
    data = {"kind": "metric", "id": "m", "host_state": {"page": page, field: ids, "omitted_selection_count": 1}}
    parsed = PageContextIn.model_validate(data)
    prompt = format_selections_for_prompt([], parsed.model_dump(exclude_none=True))
    assert "页面选区已截断" in prompt
    assert '"omitted_selection_count": 1' in prompt
    ids.append("overflow")
    with pytest.raises(ValueError):
        PageContextIn.model_validate(data)


def test_revoked_worker_cannot_flush_a_step_or_consume_its_sequence(board_api):
    from avelis.analysis.step_writer import append_analysis_step

    session = board_api.db.session
    run = AnalysisRun(user_id=board_api.db.owner.id, question="Takeover", trigger="manual", status="running")
    session.add(run)
    session.flush()
    saved = AnalysisStep(run_id=run.id, seq=1, kind="tool", tool="show_ui", args={}, output={}, status="ok")
    session.add(saved)
    session.commit()
    stale = AnalysisStep(run_id=run.id, seq=1, kind="tool", tool="show_ui", args={}, output={}, status="ok")
    locks = []

    def has_lease(*, lock):
        locks.append(lock)
        return False

    assert not append_analysis_step(session, stale, owns_run=has_lease)
    assert locks == [True]
    assert stale not in session
    assert session.get(AnalysisStep, saved.id) is not None
