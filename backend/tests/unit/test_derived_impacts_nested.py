"""基础版本变化时，复核任务沿锁定版本传播，每个派生版本只记一次影响。"""

from sqlalchemy import select

from avelis.db import utcnow
from avelis.governance import changes
from avelis.models import ChangeSet, Impact, Metric, MetricVersion, ReviewTask
from tests.unit.test_governance_event_business import metric_version, seed_asset, state  # noqa: F401


def test_nested_impacts_record_all_direct_components(state):
    session = state.session
    seed_asset(state, "source_a")
    base = metric_version(state)
    base.status = "published"
    base.dependency = [{"asset_id": "source_a", "column": "id", "qualified": "c.s.source_a", "fingerprint": "old"}]

    def pin(code, version_id):
        return {"metric_code": code, "metric_name": code, "version_id": version_id, "version_no": 1}

    def add_derived(code, components):
        session.add(Metric(id=code, code=code, name=code, domain_id="domain", owner_id="actor", created_by="actor"))
        version = MetricVersion(
            id=code + "_v1",
            metric_id=code,
            version_no=1,
            status="published",
            kind="derived",
            description=code,
            expression=" + ".join(c["metric_code"] for c in components),
            components=components,
            time_column="at",
            timezone="UTC",
            created_by="actor",
        )
        session.add(version)
        return version

    # 外层先入库，同时直接引用基础版本，确保原因不依赖扫描顺序。
    outer = add_derived("outer_a", [pin("inner_a", "inner_a_v1"), pin("METRIC", base.id)])
    inner = add_derived("inner_a", [pin("METRIC", base.id)])
    root = add_derived("root_a", [pin("outer_a", outer.id)])
    change = ChangeSet(run_id="run", datasource_id="ds", status="open", summary={}, window_end=utcnow())
    session.add(change)
    session.flush()
    changes.analyze_change_set(session, change, [{"asset_id": "source_a", "column": "id", "after": {"status": "ok"}}])

    ids = {base.id, inner.id, outer.id, root.id}
    assert all(v.status == "affected" for v in (base, inner, outer, root))
    tasks = session.scalars(select(ReviewTask).where(ReviewTask.change_set_id == change.id)).all()
    assert len(tasks) == len(ids) and {t.object_id for t in tasks if t.status == "open"} == ids
    impacts = session.scalars(
        select(Impact).where(Impact.change_set_id == change.id, Impact.object_type == "metric_version")
    ).all()
    assert len(impacts) == len(ids)
    paths = {i.object_id: i.path for i in impacts}
    assert paths[inner.id] == [{"component": "METRIC", "version_id": base.id}]
    assert paths[outer.id] == [
        {"component": "inner_a", "version_id": inner.id},
        {"component": "METRIC", "version_id": base.id},
    ]
    assert paths[root.id] == [{"component": "outer_a", "version_id": outer.id}]
