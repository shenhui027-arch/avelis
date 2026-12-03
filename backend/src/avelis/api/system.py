"""管理员查看后台作业与 worker。"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from avelis import cache, jobs
from avelis.api.deps import current_user, get_session
from avelis.api.schemas import SystemStatusOut
from avelis.governance import access
from avelis.models import Job, User

router = APIRouter(prefix="/api/system", tags=["系统状态"])


@router.get("/status", response_model=SystemStatusOut, response_model_exclude_unset=True)
def status(user: User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    access.require_role(session, user, "admin")
    queued = Job.status == "queued"
    running = Job.status == "running"
    statement = (
        select(
            Job.kind,
            func.count().filter(queued).label("queued"),
            func.count().filter(running).label("running"),
            func.min(Job.created_at).filter(queued).label("oldest_queued_at"),
        )
        .where(Job.status.in_(("queued", "running")))
        .group_by(Job.kind)
        .order_by(Job.kind)
    )
    queues = session.execute(statement).mappings().all()
    expired = session.scalar(select(func.count(Job.id)).where(running, Job.lease_until < jobs.lease_clock(session)))
    try:
        workers = cache.active_workers(datetime.now(timezone.utc))
        redis = True
    except Exception:
        workers, redis = [], False
    return {"workers": workers, "queues": queues, "expired_leases": expired, "redis": redis}
