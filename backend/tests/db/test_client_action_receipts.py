"""真实 PG 上的并行回执、分析步骤与旧版本升级。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from alembic import command
from sqlalchemy import delete, inspect, select
from sqlalchemy.orm import Session

from avelis.analysis import client_tools
from avelis.analysis.step_writer import append_analysis_step
from avelis.db import get_engine
from avelis.devtools import alembic_config
from avelis.models import AnalysisRun, AnalysisStep, AuditEvent, ClientActionReceipt, User

pytestmark = pytest.mark.db


def make_running_proposal(engine, user_id):
    with Session(engine) as session, session.begin():
        run = AnalysisRun(user_id=user_id, question="Check dashboard context", trigger="manual", status="running")
        session.add(run)
        session.flush()
        proposal = client_tools.validate_client_action("navigate_to", {"path": "/lineage"}, action_id="act_open")
        session.add(
            AnalysisStep(
                run_id=run.id,
                seq=1,
                kind="tool",
                tool="propose_ui_action",
                args={},
                status="ok",
                output={"client_action": proposal.model_dump(exclude_none=True)},
            )
        )
        return run.id


def test_duplicate_receipts_race_with_running_executor(factory):
    user_id = factory.user()
    engine = get_engine()
    run_id = make_running_proposal(engine, user_id)
    gate = Barrier(3, timeout=15)

    def acknowledge(status):
        with Session(engine) as session, session.begin():
            user = session.get(User, user_id)
            gate.wait()
            return client_tools.record_client_action_result(
                session,
                user,
                run_id,
                client_tools.ClientActionResultIn(action_id="act_open", tool="navigate_to", status=status),
            )

    def advance():
        with Session(engine) as session:

            def owns_run(*, lock):
                assert lock
                run = session.get(AnalysisRun, run_id, with_for_update=True)
                return run.status == "running"

            gate.wait()
            return append_analysis_step(
                session,
                AnalysisStep(run_id=run_id, seq=2, kind="tool", tool="next", status="ok", args={}, output={}),
                owns_run=owns_run,
            )

    with ThreadPoolExecutor(max_workers=3) as pool:
        left, right = (pool.submit(acknowledge, "applied") for _ in range(2))
        worker = pool.submit(advance)
        assert worker.result(timeout=20)
        assert left.result(timeout=20) == right.result(timeout=20)
        assert left.result()["step_seq"] == 1
        gate = Barrier(2, timeout=15)
        undos = [pool.submit(acknowledge, "undone") for _ in range(2)]
        assert undos[0].result(timeout=20) == undos[1].result(timeout=20)

    with Session(engine) as session, session.begin():
        seqs = session.scalars(select(AnalysisStep.seq).where(AnalysisStep.run_id == run_id).order_by(AnalysisStep.seq))
        assert list(seqs) == [1, 2]
        receipt = session.get(ClientActionReceipt, (run_id, "act_open"))
        assert receipt.step_seq == 1 and receipt.status == "undone"
        audit = session.scalars(
            select(AuditEvent).where(AuditEvent.object_id == run_id, AuditEvent.action == "analysis.client_action")
        )
        assert sorted(event.detail["status"] for event in audit) == ["applied", "undone"]
        session.execute(delete(AnalysisStep).where(AnalysisStep.run_id == run_id))
        session.execute(delete(AnalysisRun).where(AnalysisRun.id == run_id))
        assert session.scalar(select(ClientActionReceipt).where(ClientActionReceipt.run_id == run_id)) is None


def test_receipt_upgrade_downgrade_upgrade_preserves_existing_steps(history_schema, factory):
    cfg = alembic_config()
    old, new = "0042_dashboard_presentation", "0043_client_action_receipts"
    command.downgrade(cfg, old)
    user_id = factory.user()
    run_id = make_running_proposal(history_schema, user_id)
    for target in (new, old, new):
        if target == new:
            command.upgrade(cfg, target)
        else:
            command.downgrade(cfg, target)
        assert inspect(history_schema).has_table("client_action_receipt") == (target == new)
        with Session(history_schema) as session:
            step = session.scalar(select(AnalysisStep).where(AnalysisStep.run_id == run_id))
            assert step.seq == 1 and step.output["client_action"]["action_id"] == "act_open"
            assert session.get(AnalysisRun, run_id).status == "running"
