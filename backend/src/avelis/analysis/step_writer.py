"""Transactional boundary for the worker-owned analysis step sequence."""

from collections.abc import Callable

from sqlalchemy.orm import Session

from avelis.analysis import live
from avelis.models import AnalysisStep


def append_analysis_step(session: Session, step: AnalysisStep, *, owns_run: Callable[..., bool] | None) -> bool:
    """Lock and verify ownership before a stale executor can insert the same sequence.

    With no executor the calling transaction controls commit, as in synchronous
    analysis. Browser receipts use a different table and cannot claim this sequence.
    """
    if owns_run is not None and not owns_run(lock=True):
        session.rollback()
        return False
    run_id = step.run_id
    session.add(step)
    session.flush()
    if owns_run is not None:
        session.commit()
        live.notify(run_id)
    return True
