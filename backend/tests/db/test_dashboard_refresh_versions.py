"""跨事务编辑看板时，刷新作业只对取数时的内容版本负责。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Event

import pytest
from sqlalchemy import select

from avelis import jobs
from avelis.dashboards import data, refresh, service
from avelis.db import session_scope
from avelis.events import EventType
from avelis.models import (
    Answer,
    Asset,
    AuditEvent,
    Dashboard,
    Datasource,
    Job,
    Metric,
    MetricVersion,
    Notification,
    User,
)

pytestmark = pytest.mark.db


@pytest.fixture
def board_v1(factory, monkeypatch):
    monkeypatch.setattr(refresh.cache, "invalidate_tag", lambda tag: 0)
    owner_id, editor_id = factory.user(), factory.user()
    code = factory.metric(owner_id, owner_id)
    with session_scope() as session:
        owner = session.get(User, owner_id)
        metric = session.scalar(select(Metric).where(Metric.code == code))
        datasource = Datasource(name=f"source-{owner_id}", kind="postgres", host="unused", port=1)
        session.add(datasource)
        session.flush()
        asset = Asset(
            datasource_id=datasource.id,
            domain_id=metric.domain_id,
            catalog_name="main",
            db_name="public",
            name="orders",
            kind="table",
        )
        session.add(asset)
        session.flush()
        session.add(
            MetricVersion(
                metric_id=metric.id,
                version_no=1,
                status="published",
                base_asset_id=asset.id,
                description="Orders",
                expression="SUM(b.value)",
                time_column="b.day",
                timezone="UTC",
                created_by=owner_id,
            )
        )
        answer = Answer(
            asked_by=owner_id,
            question="Orders",
            status="answered",
            model_adapter="test",
            intent={"metric_code": code},
        )
        session.add(answer)
        session.flush()
        source = {"type": "answer", "answer_id": answer.id}
        card = service.build_data_card(session, owner, source=source, title="A")
        board = service._create(session, owner, "Board", None, [{**card, "y": 0}])
        service.replace_shares(
            session, owner, board.id, [{"principal_type": "user", "principal_id": editor_id, "role": "editor"}]
        )
        return board.id, owner_id, editor_id, source, card["id"]


def _request(board_id, editor_id):
    with session_scope() as session:
        return refresh.request_refresh(session, session.get(User, editor_id), board_id)


def _refresh_audits(session, board_id):
    return session.scalars(
        select(AuditEvent).where(
            AuditEvent.action == EventType.DASHBOARD_REFRESHED.value, AuditEvent.object_id == board_id
        )
    ).all()


@pytest.mark.parametrize(
    ("trigger", "request_v2"),
    [("manual", False), ("schedule", False), ("manual", True)],
    ids=["manual-followup", "scheduled-followup", "two-manual-requests"],
)
def test_changed_version_skips_old_job_and_runs_one_new_job(board_v1, monkeypatch, trigger, request_v2):
    board_id, owner_id, editor_id, source, card_a = board_v1
    previous_time = datetime(2026, 1, 1, tzinfo=timezone.utc)
    previous_state = {card_a: {"status": "error", "error_code": "previous_failure"}}
    with session_scope() as session:
        board = session.get(Dashboard, board_id)
        board.refresh_status, board.refresh_state = "failed", previous_state
        board.last_refreshed_at, board.paused_reason = previous_time, "previous pause"
        if trigger == "schedule":
            job_v1 = refresh._enqueue(session, board, trigger, owner_id)
        else:
            job_v1 = refresh.request_refresh(session, session.get(User, editor_id), board_id)
    started, release = Event(), Event()
    queried, woken = [], []

    def query(session, user, dashboard_id, card_id, *, force):
        assert user.id == owner_id and dashboard_id == board_id and force
        queried.append(card_id)
        if len(queried) == 1:
            started.set()
            assert release.wait(10)
            if request_v2:
                return {"status": "error", "error_code": "query_error"}
        return {"status": "ok", "row_count": 1}

    def wake(job_id):
        # 从另一连接检查唤醒时两个作业的状态都已提交。
        with session_scope() as session:
            woken.append((job_id, session.get(Job, job_id).status, session.get(Job, job_v1).status))

    monkeypatch.setattr(data, "card_data", query)
    monkeypatch.setattr(jobs, "_wake", wake)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(jobs.run_job, job_v1)
        try:
            assert started.wait(5)
            with session_scope() as session:
                job = session.get(Job, job_v1)
                assert job.status == "running" and job.payload["version"] == 1
                board = service.pin_card(session, session.get(User, owner_id), board_id, source=source, title="B")
                assert board.current_version == 2
                card_b = service._current(session, board).cards[-1]["id"]
            if request_v2:
                requested = _request(board_id, editor_id)
                assert requested != job_v1 and _request(board_id, editor_id) == requested
        finally:
            release.set()
        future.result(timeout=10)

    with session_scope() as session:
        board = session.get(Dashboard, board_id)
        assert board.current_version == 2 and queried == [card_a]
        assert (board.refresh_status, board.refresh_state) == ("failed", previous_state)
        assert (board.last_refreshed_at, board.paused_reason) == (previous_time, "previous pause")
        assert _refresh_audits(session, board_id) == []
        assert session.scalar(select(Notification.id).where(Notification.user_id == owner_id)) is None
        old = session.get(Job, job_v1)
        assert old.status == "skipped" and old.finished_at and old.error is None
        assert old.result == {
            "status": "skipped",
            "reason": "version_changed",
            "cards_total": 1,
            "cards_failed": int(request_v2),
        }
        [new] = session.scalars(
            select(Job).where(
                Job.kind == refresh.KIND, Job.payload["dashboard_id"].as_string() == board_id, Job.id != job_v1
            )
        ).all()
        job_v2 = new.id
        assert new.status == "queued" and new.payload["version"] == 2 and new.payload["trigger"] == trigger
        if request_v2:
            assert job_v2 == requested and new.created_by == editor_id and not woken
        else:
            assert new.created_by == owner_id and woken == [(job_v2, "queued", "skipped")]

    jobs.run_job(job_v2)
    with session_scope() as session:
        board = session.get(Dashboard, board_id)
        assert queried == [card_a, card_a, card_b]
        assert session.get(Job, job_v2).status == board.refresh_status == "succeeded"
        assert {key: state["status"] for key, state in board.refresh_state.items()} == {card_a: "ok", card_b: "ok"}
        assert board.last_refreshed_at > previous_time and board.paused_reason is None
        [event] = _refresh_audits(session, board_id)
        assert event.detail["job_id"] == job_v2 and event.detail["cards_total"] == 2


def test_stable_version_merges_requests_and_records_success(board_v1, monkeypatch):
    board_id, owner_id, editor_id, _, card_a = board_v1
    queried = []

    def query(session, user, dashboard_id, card_id, *, force):
        assert force and dashboard_id == board_id and user.id == owner_id
        queried.append(card_id)
        return {"status": "ok", "row_count": 1}

    monkeypatch.setattr(data, "card_data", query)
    job_id = _request(board_id, editor_id)
    assert _request(board_id, editor_id) == job_id
    jobs.run_job(job_id)
    with session_scope() as session:
        board = session.get(Dashboard, board_id)
        assert queried == [card_a] and board.current_version == 1
        assert session.get(Job, job_id).status == board.refresh_status == "succeeded"
        assert board.last_refreshed_at and board.refresh_state[card_a]["row_count"] == 1
        [event] = _refresh_audits(session, board_id)
        assert event.detail["job_id"] == job_id and event.detail["cards_total"] == 1
