"""定时报告就绪事件与投递目标（ADR 0024）：SQLite 验证审计、发件箱与接口，不连接数据库服务或模型。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import JSON, MetaData, create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from avelis import audit, events, security
from avelis.analysis import service
from avelis.api import analysis as analysis_api
from avelis.api import events as events_api
from avelis.api.deps import current_user, get_session
from avelis.config import build_settings
from avelis.db import Base
from avelis.events import EventType, delivery
from avelis.governance.errors import GovernanceError, Invalid
from avelis.models import (
    AnalysisRun,
    AnalysisTask,
    AuditEvent,
    EventOutbox,
    Notification,
    User,
    UserRole,
    WebhookSubscription,
)

SUMMARY = "报告摘要：私密结论与数值 12345"
REPORT_READY = EventType.ANALYSIS_REPORT_READY.value


@pytest.fixture
def db(monkeypatch):
    settings = build_settings({"AVELIS_SECRET": "test-secret-report-delivery"})
    monkeypatch.setattr(security, "get_settings", lambda: settings)
    monkeypatch.setattr(delivery, "get_settings", lambda: settings)
    monkeypatch.setattr(service, "get_settings", lambda: SimpleNamespace(public_url=""))
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    metadata = MetaData()
    for source in Base.metadata.sorted_tables:
        table = source.to_metadata(metadata)
        for column in table.columns:
            if isinstance(column.type, JSONB):
                column.type = JSON()
    metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        admin = User(id="admin", username="admin", display_name="管理员", password_hash="unused")
        owner = User(id="owner", username="owner", display_name="任务所有者", password_hash="unused")
        session.add_all(
            [admin, owner, UserRole(user_id=admin.id, role="admin"), UserRole(user_id=owner.id, role="analyst")]
        )
        session.commit()
        yield SimpleNamespace(session=session, admin=admin, owner=owner)
    engine.dispose()


def subscribe(session, identifier, *, types=(REPORT_READY,), selectable=False, enabled=True, name=None):
    row = WebhookSubscription(
        id=identifier,
        name=name or identifier,
        url="https://93.184.216.34/hooks",
        secret_enc="unused",
        event_types=list(types),
        enabled=enabled,
        task_selectable=selectable,
    )
    session.add(row)
    session.commit()
    return row


def task_with_run(session, identifier="task", *, status="succeeded", delivery_ids=(), **run_fields):
    task = AnalysisTask(
        id=identifier,
        title="每周复盘",
        question="分析近 30 天的变化",
        owner_id="owner",
        status="active",
        schedule_cron="0 9 * * 1",
        delivery={"webhook_ids": list(delivery_ids)} if delivery_ids else {},
    )
    run = AnalysisRun(
        id=f"run-{identifier}",
        task_id=task.id,
        user_id="owner",
        question=task.question,
        trigger="schedule",
        status=status,
        report={"summary": SUMMARY, **run_fields.pop("report", {})},
        verification=run_fields.pop("verification", {"ok": True}),
        error=run_fields.pop("error", None),
    )
    session.add_all([task, run])
    session.commit()
    return task, run


def report_events(session):
    session.flush()
    return [
        (row, events.event_from_audit(row))
        for row in session.scalars(select(AuditEvent).where(AuditEvent.action == "analysis.report_ready"))
    ]


def outbox(session):
    session.flush()
    return [(item.subscription_id, item.payload) for item in session.scalars(select(EventOutbox))]


@pytest.mark.parametrize(
    ("status", "fields", "expected", "outcome", "code"),
    [
        ("succeeded", {"verification": {"ok": True}}, "succeeded", "success", None),
        ("succeeded", {"verification": {"ok": False, "unverified": 2}}, "unverified", "success", None),
        ("failed", {"error": "执行失败：SELECT secret_col FROM private_table"}, "failed", "failure", "ANALYSIS_FAILED"),
        ("clarify", {}, "paused", "failure", "ANALYSIS_PAUSED"),
        ("succeeded", {"report": {"permission": {"lost": "无权访问口径甲"}}}, "paused", "failure", "ANALYSIS_PAUSED"),
    ],
)
def test_finish_task_emits_report_ready_with_minimal_payload(db, status, fields, expected, outcome, code):
    session = db.session
    subscribe(session, "archive")
    task, run = task_with_run(session, status=status, **fields)
    service._finish_task(session, task.id, run)
    [(row, event)] = report_events(session)
    assert row.object_type == "analysis_task" and row.object_id == task.id and row.actor_id is None
    assert event.type == EventType.ANALYSIS_REPORT_READY and event.outcome == outcome
    assert (event.error.code if event.error else None) == code
    if event.error:
        assert event.error.reason in ("分析运行失败", "分析任务已暂停")
    assert event.detail == {
        "run_id": run.id,
        "task_id": task.id,
        "status": expected,
        "trigger": "schedule",
        "link": f"/analysis/runs/{run.id}",
    }
    [(subscription_id, payload)] = outbox(session)
    assert subscription_id == "archive" and set(payload["detail"]) == {"run_id", "task_id", "status", "trigger", "link"}
    serialized = json.dumps(payload, ensure_ascii=False)
    for private in (SUMMARY, "12345", "SELECT", "private_table", "无权访问口径甲", "每周复盘"):
        assert private not in serialized
    # 站内通知仍发给任务所有者；完成时正文只写状态，不放报告摘要（澄清暂停时 summary 是待澄清的问题，照常写入原因）
    [notice] = session.scalars(select(Notification)).all()
    assert notice.user_id == "owner"
    if expected != "paused":
        assert SUMMARY not in (notice.body or "") and SUMMARY not in notice.title
        assert notice.link == f"/analysis/runs/{run.id}"
    if expected in ("succeeded", "unverified"):
        assert notice.body.startswith("报告已生成")


def test_report_ready_link_is_absolute_when_public_url_is_configured(db, monkeypatch):
    monkeypatch.setattr(service, "get_settings", lambda: SimpleNamespace(public_url="https://avelis.example.test/"))
    task, run = task_with_run(db.session)
    service._finish_task(db.session, task.id, run)
    [(_, event)] = report_events(db.session)
    assert event.detail["link"] == f"https://avelis.example.test/analysis/runs/{run.id}"


def test_pause_without_a_run_links_to_tasks_and_keeps_the_reason_internal(db):
    session = db.session
    subscribe(session, "archive")
    task, _ = task_with_run(session)
    service._pause(session, task, "账号已停用：私密原因", trigger="schedule")
    [(row, event)] = report_events(session)
    assert event.outcome == "failure" and event.error.code == "ANALYSIS_PAUSED"
    assert event.detail["status"] == "paused" and event.detail["link"] == "/analysis/tasks"
    assert event.detail.get("run_id") is None
    [(_, payload)] = outbox(session)
    assert "私密原因" not in json.dumps(payload, ensure_ascii=False)
    assert task.status == "paused" and row.detail["delivery_targets"] == []


def test_task_selectable_subscriptions_only_receive_the_tasks_that_chose_them(db):
    session = db.session
    subscribe(session, "archive")  # 普通订阅：收全部任务的报告就绪事件
    subscribe(session, "team-a", selectable=True)
    subscribe(session, "team-b", types=(REPORT_READY, EventType.METRIC_VERSION_PUBLISHED.value), selectable=True)
    chosen, chosen_run = task_with_run(session, "chosen", delivery_ids=["team-a"])
    other, other_run = task_with_run(session, "other")
    service._finish_task(session, chosen.id, chosen_run)
    service._finish_task(session, other.id, other_run)
    delivered = {}
    for subscription_id, payload in outbox(session):
        delivered.setdefault(subscription_id, set()).add(payload["detail"]["task_id"])
    assert delivered == {"archive": {"chosen", "other"}, "team-a": {"chosen"}}
    # 只过滤报告就绪事件：可供任务选择的订阅照常接收它订阅的其他事件
    audit.record(session, db.admin, "metric_version.approve", "metric_version", "version-1")
    assert [sid for sid, payload in outbox(session) if payload["type"] == "metric_version.published"] == ["team-b"]
    # 投递目标只在内部审计元数据里，不进外部载荷
    assert all("delivery_targets" not in payload["detail"] for _, payload in outbox(session))


@pytest.fixture
def client(db):
    app = FastAPI()
    app.include_router(analysis_api.router)
    app.include_router(events_api.router)

    @app.exception_handler(GovernanceError)
    async def governance_error(_, exc):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

    def request_session():
        try:
            yield db.session
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise

    actor = {"user": db.owner}
    app.dependency_overrides[get_session] = request_session
    app.dependency_overrides[current_user] = lambda: actor["user"]
    with TestClient(app) as test_client:
        yield SimpleNamespace(http=test_client, actor=actor, db=db)


def test_delivery_targets_list_only_selectable_subscriptions_with_id_and_name(client):
    session = client.db.session
    subscribe(session, "a-target", selectable=True, name="团队频道 B")
    subscribe(session, "z-target", selectable=True, name="团队频道 A")
    subscribe(session, "disabled", selectable=True, enabled=False)
    subscribe(session, "archive")  # 不可供任务选择
    subscribe(session, "no-event", types=(EventType.METRIC_VERSION_PUBLISHED.value,), selectable=True)
    response = client.http.get("/api/analysis/delivery-targets")
    assert response.status_code == 200, response.text
    # 按名称排序，只给编号与名称（不含地址、密钥、事件类型）
    assert response.json() == [{"id": "z-target", "name": "团队频道 A"}, {"id": "a-target", "name": "团队频道 B"}]


def test_task_delivery_accepts_only_selectable_targets(client):
    session = client.db.session
    subscribe(session, "team-a", selectable=True)
    subscribe(session, "archive")
    subscribe(session, "disabled", selectable=True, enabled=False)
    for bad in (["archive"], ["missing"], ["disabled"], ["team-a", "archive"]):
        rejected = client.http.post(
            "/api/analysis/tasks", json={"question": "分析近 30 天的变化", "delivery": {"webhook_ids": bad}}
        )
        assert rejected.status_code == 422, rejected.text
    assert session.scalars(select(AnalysisTask)).all() == []
    too_many = {"question": "分析近 30 天的变化", "delivery": {"webhook_ids": [f"t{n}" for n in range(11)]}}
    assert client.http.post("/api/analysis/tasks", json=too_many).status_code == 422
    created = client.http.post(
        "/api/analysis/tasks",
        json={"question": "分析近 30 天的变化", "delivery": {"webhook_ids": ["team-a", "team-a"]}},
    )
    assert created.status_code == 201, created.text
    task = created.json()
    assert task["delivery"] == {"webhook_ids": ["team-a"]}
    path = f"/api/analysis/tasks/{task['id']}"
    assert client.http.patch(path, json={"delivery": {"webhook_ids": ["archive"]}}).status_code == 422
    assert session.get(AnalysisTask, task["id"]).delivery == {"webhook_ids": ["team-a"]}
    cleared = client.http.patch(path, json={"delivery": None})
    assert cleared.status_code == 200 and cleared.json()["delivery"] == {"webhook_ids": []}
    assert session.get(AnalysisTask, task["id"]).delivery == {}
    update = session.scalars(select(AuditEvent).where(AuditEvent.action == "analysis_task.update")).all()
    assert [row.detail["delivery"] for row in update] == [[]]
    with pytest.raises(Invalid):
        service._validate_delivery(session, ["archive"])
    assert service._validate_delivery(session, []) == {} and service._validate_delivery(session, None) == {}


def test_task_selectable_subscription_requires_a_supported_delivery_event(client):
    client.actor["user"] = client.db.admin
    body = {"name": "团队频道", "url": "https://93.184.216.34/hooks", "event_types": ["metric_version.published"]}
    rejected = client.http.post("/api/webhook-subscriptions", json={**body, "task_selectable": True})
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["detail"] == "可供定时任务与看板选择的订阅必须订阅报告就绪或看板刷新完成事件"
    assert client.db.session.scalars(select(WebhookSubscription)).all() == []
    plain = client.http.post("/api/webhook-subscriptions", json=body)
    assert plain.status_code == 201 and plain.json()["task_selectable"] is False
    path = f"/api/webhook-subscriptions/{plain.json()['id']}"
    assert client.http.patch(path, json={"task_selectable": True}).status_code == 422
    assert client.http.patch(path, json={"task_selectable": None}).status_code == 422
    selectable = client.http.patch(path, json={"task_selectable": True, "event_types": [REPORT_READY]})
    assert selectable.status_code == 200 and selectable.json()["task_selectable"] is True
    # 按更新后的结果检查：去掉报告就绪事件也被拒，订阅不变
    assert client.http.patch(path, json={"event_types": ["metric_version.published"]}).status_code == 422
    stored = client.db.session.get(WebhookSubscription, plain.json()["id"])
    assert stored.task_selectable is True and stored.event_types == [REPORT_READY]
    listed = client.http.get("/api/webhook-subscriptions").json()
    assert listed[0]["task_selectable"] is True
