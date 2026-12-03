"""刷新队列、状态、通知以及治理事件的最小投递载荷。"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta

import pytest
from sqlalchemy import select

from avelis import cache, events, jobs
from avelis.config import build_settings
from avelis.dashboards import data, refresh, service
from avelis.db import utcnow
from avelis.models import AuditEvent, Job, Notification
from tests.unit.test_dashboards import (
    VERSION,
    board_api,  # noqa: F401
    board_db,  # noqa: F401
    pin,
    saved_answer,
    share,
)
from tests.unit.test_report_delivery import REPORT_READY, db, outbox, subscribe  # noqa: F401

REFRESHED = events.EventType.DASHBOARD_REFRESHED.value


def _board(db, *, cards=2):
    dashboard = service.create_dashboard(db.session, db.owner, title="Board", description=None)
    for i in range(cards):
        pin(db.session, db.owner, dashboard, saved_answer(db.session, db.owner, question=f"Card {i}"))
    db.session.commit()
    return dashboard


def test_schedule_due_and_manual_requests_deduplicate(board_db, monkeypatch):
    db = board_db
    dashboard = _board(db, cards=0)
    refresh.update_settings(db.session, db.owner, dashboard.id, refresh_cron="*/10 * * * *", delivery=None)
    dashboard.next_refresh_at = utcnow() - timedelta(minutes=1)
    db.session.commit()
    woken = []

    @contextmanager
    def scope():
        yield db.session
        db.session.commit()

    monkeypatch.setattr(refresh, "session_scope", scope)
    monkeypatch.setattr(jobs, "_wake", woken.append)
    [job_id] = refresh.schedule_due()
    assert woken == [job_id]
    assert refresh.schedule_due() == []
    job = db.session.get(Job, job_id)
    assert job.kind == "dashboard_refresh" and job.status == "queued"
    assert {key: job.payload[key] for key in ("trigger", "dashboard_id", "version")} == {
        "trigger": "schedule",
        "dashboard_id": dashboard.id,
        "version": 1,
    }
    service.replace_shares(db.session, db.owner, dashboard.id, [share("user", "editor", "editor")])
    assert refresh.request_refresh(db.session, db.editor, dashboard.id) == job_id
    job.status = "running"
    dashboard.next_refresh_at = utcnow() - timedelta(minutes=1)
    db.session.commit()
    assert refresh.schedule_due() == []
    assert db.session.scalars(select(Job.id)).all() == [job_id]
    assert dashboard.next_refresh_at.replace(tzinfo=None) > utcnow()

    service.update_dashboard(db.session, db.owner, dashboard.id, base_version=1, title="Edited")
    dashboard.next_refresh_at = utcnow() - timedelta(minutes=1)
    db.session.commit()
    [new_id] = refresh.schedule_due()
    assert new_id != job_id and db.session.get(Job, new_id).payload["version"] == 2
    assert refresh.request_refresh(db.session, db.editor, dashboard.id) == new_id
    assert woken == [job_id, new_id]


@pytest.mark.parametrize("status", ["queued", "running"])
def test_legacy_refresh_without_version_does_not_block_current_version(board_db, status):
    db = board_db
    dashboard = _board(db, cards=0)
    legacy = jobs._enqueue(db.session, refresh.KIND, {"dashboard_id": dashboard.id, "trigger": "manual"}, db.owner.id)
    db.session.get(Job, legacy).status = status
    db.session.commit()

    current = refresh.request_refresh(db.session, db.owner, dashboard.id)
    assert current != legacy and db.session.get(Job, current).payload["version"] == 1
    assert refresh.request_refresh(db.session, db.owner, dashboard.id) == current


@pytest.mark.parametrize(
    ("statuses", "overall", "error_code"),
    [
        (("ok", "ok"), "succeeded", None),
        (("ok", "forbidden"), "partial", "DASHBOARD_REFRESH_PARTIAL"),
        (("error", "forbidden"), "failed", "DASHBOARD_REFRESH_FAILED"),
    ],
)
def test_refresh_records_card_status_event_and_notifies_only_failure(
    board_db, monkeypatch, statuses, overall, error_code
):
    db = board_db
    dashboard = _board(db)
    cards = service._current(db.session, dashboard).cards
    invalidated = []
    monkeypatch.setattr(cache, "invalidate_tag", invalidated.append)
    inputs = dict(zip((card["id"] for card in cards), statuses, strict=True))

    def query(session, user, dashboard_id, card_id, *, force):
        assert user.id == db.owner.id and force and dashboard_id == dashboard.id
        assert f"metric_version:{VERSION}" in invalidated
        status = inputs[card_id]
        return {
            "status": status,
            "error_code": "query_error" if status == "error" else None,
            "row_count": int(status == "ok"),
        }

    monkeypatch.setattr(data, "card_data", query)
    subscribe(db.session, "all", types=(REFRESHED,))
    returned = refresh.run_refresh(db.session, dashboard.id, trigger="manual", job_id="refresh-job")
    failed = sum(status != "ok" for status in statuses)
    assert returned == {"status": overall, "cards_total": 2, "cards_failed": failed}
    assert dashboard.refresh_status == overall and dashboard.last_refreshed_at is not None
    for card_id, status in inputs.items():
        state = dashboard.refresh_state[card_id]
        assert state["status"] == status and state["row_count"] == (1 if status == "ok" else 0)
        assert state["error_code"] == ("query_error" if status == "error" else None)
        assert state["refreshed_at"]
    [audit] = db.session.scalars(select(AuditEvent).where(AuditEvent.action == REFRESHED)).all()
    expected_outcome = "failure" if failed else "success"
    assert audit.detail["_governance"]["outcome"] == expected_outcome
    event = events.event_from_audit(audit)
    assert (event.error.code if event.error else None) == error_code
    detail = {
        **returned,
        "trigger": "manual",
        "dashboard_id": dashboard.id,
        "job_id": "refresh-job",
        "link": f"/dashboards/{dashboard.id}",
    }
    assert event.detail == detail
    [(subscriber, payload)] = outbox(db.session)
    assert subscriber == "all" and payload["detail"] == detail and payload["outcome"] == expected_outcome
    notices = db.session.scalars(select(Notification)).all()
    assert [notice.user_id for notice in notices] == ([db.owner.id] if failed else [])


def test_manual_refresh_route_and_worker_commit_terminal_result(board_api, monkeypatch):
    monkeypatch.setattr(jobs, "get_settings", lambda: build_settings({"AVELIS_SECRET": "offline-job-settings"}))
    db = board_api.db
    dashboard = _board(db, cards=0)
    calls = []
    monkeypatch.setattr(jobs, "_wake", calls.append)

    @contextmanager
    def scope():
        try:
            yield db.session
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise

    monkeypatch.setattr(jobs, "session_scope", scope)
    path = f"/api/dashboards/{dashboard.id}/refresh"
    response = board_api.http.post(path)
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    assert board_api.http.post(path).json()["job_id"] == job_id
    assert calls == [job_id, job_id]
    jobs.run_job(job_id)
    jobs.run_job(job_id)
    job = db.session.get(Job, job_id)
    assert job.status == "succeeded" and job.attempts == 1
    assert job.result == {"status": "succeeded", "cards_total": 0, "cards_failed": 0}
    assert dashboard.refresh_status == "succeeded"
    assert len(db.session.scalars(select(AuditEvent).where(AuditEvent.action == REFRESHED)).all()) == 1


def test_disabled_owner_pauses_schedule_without_refreshing(board_db, monkeypatch):
    db = board_db
    dashboard = _board(db)
    dashboard.refresh_cron = "* * * * *"
    dashboard.next_refresh_at = utcnow()
    db.owner.is_active = False
    db.session.flush()

    def unexpected(*args, **kwargs):
        pytest.fail("A disabled owner must not query")

    monkeypatch.setattr(data, "card_data", unexpected)
    assert refresh.run_refresh(db.session, dashboard.id, trigger="schedule", job_id="job")["status"] == "paused"
    assert dashboard.next_refresh_at is None and dashboard.paused_reason
    assert dashboard.refresh_state == {}
    assert db.session.scalars(select(AuditEvent).where(AuditEvent.action == REFRESHED)).all() == []


def test_selectable_subscriptions_only_get_dashboards_that_selected_them(board_db):
    db = board_db
    selected = _board(db, cards=0)
    unselected = _board(db, cards=0)
    subscribe(db.session, "archive", types=(REFRESHED,))
    subscribe(db.session, "selected", types=(REFRESHED, REPORT_READY), selectable=True)
    subscribe(db.session, "other", types=(REFRESHED,), selectable=True)
    refresh.update_settings(
        db.session, db.owner, selected.id, refresh_cron=None, delivery={"webhook_ids": ["selected"]}
    )
    for board in (selected, unselected):
        refresh.run_refresh(db.session, board.id, trigger="schedule", job_id=f"job-{board.id}")
    deliveries = {}
    for subscription, payload in outbox(db.session):
        deliveries.setdefault(subscription, set()).add(payload["detail"]["dashboard_id"])
    assert deliveries == {"archive": {selected.id, unselected.id}, "selected": {selected.id}}


def test_delivery_targets_filter_by_event_and_validate_dashboard_settings(board_api):
    http, db = board_api.http, board_api.db
    dashboard = _board(db, cards=0)
    subscribe(db.session, "report", selectable=True)
    subscribe(db.session, "dashboard", types=(REFRESHED,), selectable=True, name="Dashboard")
    subscribe(db.session, "disabled", types=(REFRESHED,), selectable=True, enabled=False)
    subscribe(db.session, "archive", types=(REFRESHED,))
    path = "/api/analysis/delivery-targets"
    assert [item["id"] for item in http.get(path).json()] == ["report"]
    assert http.get(path, params={"event": REFRESHED}).json() == [{"id": "dashboard", "name": "Dashboard"}]
    assert http.get(path, params={"event": "not-supported"}).status_code == 422

    settings = f"/api/dashboards/{dashboard.id}/refresh-settings"
    assert http.put(settings, json={"delivery": {"webhook_ids": ["report"]}}).status_code == 422
    assert http.put(settings, json={"refresh_cron": "invalid"}).status_code == 422
    configured = http.put(settings, json={"refresh_cron": "0 9 * * *", "delivery": {"webhook_ids": ["dashboard"]}})
    assert configured.status_code == 200 and configured.json()["refresh"]["next_refresh_at"]
    assert (
        http.post(
            "/api/analysis/tasks", json={"question": "Test", "delivery": {"webhook_ids": ["dashboard"]}}
        ).status_code
        == 422
    )


def test_subscription_selectable_accepts_dashboard_event_and_rejects_neither(board_api):
    board_api.actors["user"] = board_api.db.admin
    http = board_api.http
    path = "/api/webhook-subscriptions"
    fields = {"name": "Dashboards", "url": "https://93.184.216.34/hooks", "task_selectable": True}
    bad = http.post(path, json={**fields, "event_types": ["metric_version.published"]})
    assert bad.status_code == 422
    assert bad.json()["detail"] == "可供定时任务与看板选择的订阅必须订阅报告就绪或看板刷新完成事件"
    created = http.post(path, json={**fields, "event_types": [REFRESHED]})
    assert created.status_code == 201 and created.json()["task_selectable"]
    target = f"{path}/{created.json()['id']}"
    assert http.patch(target, json={"event_types": ["metric_version.published"]}).status_code == 422
    assert http.patch(target, json={"event_types": [REPORT_READY]}).status_code == 200
