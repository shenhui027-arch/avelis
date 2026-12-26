"""通过真实 Job 验证看板、分析运行及其终态在同一事务里保存。"""

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from avelis import audit, jobs
from avelis.analysis import service as analysis
from avelis.dashboards import service as dashboards
from avelis.db import session_scope
from avelis.models import AnalysisRun, Asset, Dashboard, Datasource, Job, User

pytestmark = pytest.mark.db


@pytest.fixture
def enqueue_dashboard(factory, monkeypatch):
    owner_id = factory.user(("admin",))
    monkeypatch.setattr(analysis, "_resolve_analysis_model", lambda *a, **kw: SimpleNamespace(adapter="test"))
    monkeypatch.setattr(analysis, "warm_up", lambda: None)
    monkeypatch.setattr(analysis.live, "clear", lambda run_id: None)
    with session_scope() as session:
        source = Datasource(name=f"source-{owner_id}", kind="postgres", host="unused", port=1)
        session.add(source)
        session.flush()
        asset = Asset(datasource_id=source.id, catalog_name="db", db_name="public", name="items", kind="table")
        session.add(asset)
        session.flush()
        meta = {
            "standard_sql": "SELECT value FROM public.items",
            "datasource_id": source.id,
            "tables": [{"asset_id": asset.id, "name": "db.public.items"}],
        }

    def enqueue(dataset_ref="D1"):
        with session_scope() as session:
            run = analysis.create_run(session, session.get(User, owner_id), "结果", None, deliverable="dashboard")
            job_id = jobs._enqueue(session, "analysis_run", {"run_id": run.id}, owner_id)
            run_id = run.id

        def submit(state, config):
            toolbox = config["configurable"]["toolbox"]
            dataset = toolbox._dataset("explore", "数值", ["value"], [[1]], meta=meta)
            toolbox._step("tool", "query_sql", {}, "ok", {"dataset": "D1"}, dataset=dataset)
            toolbox.submit_dashboard(
                "结果",
                [
                    {
                        "title": "概览",
                        "cards": [
                            {"dataset": dataset_ref, "title": "数值", "presentation": {"components": ["kpi"]}},
                        ],
                    }
                ],
                "说明",
            )
            return {}

        graph = SimpleNamespace(invoke=submit, get_state=lambda config: SimpleNamespace(values={"notes": []}))
        monkeypatch.setattr(analysis, "_graph", lambda: graph)
        return run_id, job_id

    return enqueue


def test_job_saves_dashboard_snapshot_and_soft_delete_preserves_it(enqueue_dashboard):
    run_id, job_id = enqueue_dashboard()
    with session_scope() as session:
        assert session.get(AnalysisRun, run_id).status == "queued"
        assert session.scalar(select(Dashboard.id).where(Dashboard.origin_run_id == run_id)) is None

    jobs.run_job(job_id)

    with session_scope() as session:
        run = session.get(AnalysisRun, run_id)
        assert run.status == session.get(Job, job_id).status == "succeeded"
        owner = session.get(User, run.user_id)
        snapshot = {
            "id": run.dashboard_id,
            "title": "结果",
            "card_count": 2,
            "skipped": [],
            "refresh_cron": None,
        }
        assert session.get(Dashboard, run.dashboard_id).origin_run_id == run_id
        view = analysis.run_view(session, run, full=False, user=owner)
        assert run.report["dashboard"] == view["dashboard"] == snapshot
        assert run.report["summary"] == ["说明"]
        dashboards.delete_dashboard(session, owner, run.dashboard_id)

    with session_scope() as session:
        run = session.get(AnalysisRun, run_id)
        view = analysis.run_view(session, run, user=session.get(User, run.user_id))
        assert run.status == "succeeded"
        assert run.dashboard_id is view["dashboard_id"] is None
        assert view["dashboard"] == {**snapshot, "deleted": True}
        assert session.get(Dashboard, snapshot["id"]).status == "deleted"


def test_all_cards_skipped_fails_run_and_job(enqueue_dashboard):
    run_id, job_id = enqueue_dashboard(dataset_ref="D2")
    jobs.run_job(job_id)
    with session_scope() as session:
        run = session.get(AnalysisRun, run_id)
        job = session.get(Job, job_id)
        assert run.status == job.status == "failed"
        assert run.error == job.error == "没有可以放进看板的结果"
        assert [(item["dataset"], item["title"]) for item in run.report["skipped"]] == [("D2", "数值")]
        assert run.report["skipped"][0]["reason"]
        assert run.dashboard_id is None
        assert session.scalar(select(Dashboard.id).where(Dashboard.origin_run_id == run_id)) is None


def test_pending_stop_prevents_dashboard_creation(enqueue_dashboard):
    run_id, job_id = enqueue_dashboard()
    with session_scope() as session:
        run = session.get(AnalysisRun, run_id)
        analysis.stop_run(session, session.get(User, run.user_id), run_id)
    jobs.run_job(job_id)
    with session_scope() as session:
        run = session.get(AnalysisRun, run_id)
        assert run.status == "stopped"
        job = session.get(Job, job_id)
        assert job.status == "skipped" and job.error is None
        assert job.result["run_status"] == "stopped" and job.result["reason"] == run.error
        assert run.dashboard_id is None
        assert session.scalar(select(Dashboard.id).where(Dashboard.origin_run_id == run_id)) is None


def test_failure_before_terminal_commit_rolls_back_generated_dashboard(enqueue_dashboard, monkeypatch):
    run_id, job_id = enqueue_dashboard()
    record = audit.record
    staged = []

    def fail_at_finish(session, actor, action, object_type, object_id=None, **detail):
        if action == "analysis.finish" and object_id == run_id:
            staged.append(session.scalar(select(Dashboard.id).where(Dashboard.origin_run_id == run_id)))
            raise RuntimeError("terminal write interrupted")
        return record(session, actor, action, object_type, object_id, **detail)

    monkeypatch.setattr(audit, "record", fail_at_finish)
    jobs.run_job(job_id)
    assert len(staged) == 1 and staged[0] is not None
    with session_scope() as session:
        run = session.get(AnalysisRun, run_id)
        assert run.status == session.get(Job, job_id).status == "failed"
        assert run.dashboard_id is None
        assert session.get(Dashboard, staged[0]) is None
