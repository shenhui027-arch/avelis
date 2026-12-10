"""从已完成取数的分析运行一次写入私有看板及其首个版本。"""

from __future__ import annotations

from sqlalchemy.orm import Session

from avelis import audit
from avelis.dashboards import service
from avelis.dashboards.layout import layout_sections
from avelis.dashboards.presentation import card_component
from avelis.db import new_id
from avelis.governance.errors import Forbidden, Invalid, NotFound
from avelis.i18n import gettext, translate
from avelis.models import AnalysisDataset, AnalysisRun, Dashboard, User


def create_from_run(
    session: Session, user: User, run: AnalysisRun, spec: dict, datasets: dict[str, AnalysisDataset]
) -> tuple[Dashboard, list[dict]]:
    """创建发起人的私有看板，返回看板和逐卡跳过原因，由调用方提交。"""
    from avelis.dashboards.refresh import refresh_schedule

    if run.user_id != user.id:
        raise NotFound("分析运行不存在或不属于当前用户")
    skipped = list(spec.get("skipped") or [])
    sections = []
    for section in spec.get("sections", []):
        built = []
        for item in section["cards"]:
            ref, title = item["dataset"], item["title"]
            dataset = datasets.get(ref)
            try:
                if dataset is None or dataset.run_id != run.id:
                    raise NotFound("数据集不存在")
                source_type = "explore" if dataset.kind == "explore" else "dataset"
                card = service.build_data_card(
                    session,
                    user,
                    source={"type": source_type, "run_id": run.id, "dataset_seq": dataset.seq},
                    presentation=item["presentation"],
                    title=title,
                    note=item.get("note"),
                )
            except (Invalid, NotFound, Forbidden) as exc:
                skipped.append({"dataset": ref, "title": title, "reason": translate(exc.message)})
                continue
            built.append({**card, "size": item.get("size", "medium"), "row_count": len(dataset.rows or [])})
        sections.append({**section, "cards": built})

    cards = layout_sections(sections)
    if not cards:
        raise Invalid("没有可以放进看板的结果", skipped=skipped)
    kept = {card["id"] for card in cards if card_component(card) != "text"}
    for section in reversed(sections):
        for card in reversed(section["cards"]):
            if card["id"] not in kept:
                skipped.append(
                    {
                        "dataset": f"D{card['source']['dataset_seq']}",
                        "title": card["title"],
                        "reason": gettext("每张看板最多包含 {limit} 张卡片", limit=service.MAX_CARDS),
                    }
                )
    for card in cards:
        if card_component(card) == "text":
            card["id"] = new_id()

    cron, first_refresh = refresh_schedule((run.deliverable_options or {}).get("refresh_cron"))
    dashboard = service._create(session, user, spec["title"], spec.get("description"), cards, origin_run_id=run.id)
    dashboard.refresh_cron, dashboard.next_refresh_at = cron, first_refresh
    audit.record(
        session,
        user,
        "dashboard.create",
        "dashboard",
        dashboard.id,
        version=1,
        origin_run_id=run.id,
        card_count=len(cards),
    )
    session.flush()
    return dashboard, skipped
