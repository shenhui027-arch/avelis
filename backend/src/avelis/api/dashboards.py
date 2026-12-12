"""共享看板 API（ADR 0025）。"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from avelis import jobs
from avelis.api import schemas as S
from avelis.api.dashboard_templates import DashboardTemplateIn, DashboardTemplateMetricOut
from avelis.api.deps import current_user, get_session
from avelis.dashboards import data, refresh, service, templates
from avelis.models import User

router = APIRouter(prefix="/api", tags=["Dashboards"])


@router.get("/dashboards", response_model=list[S.DashboardSummaryOut])
def list_dashboards(
    scope: Literal["mine", "shared", "all"] = "all",
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> list[dict]:
    return service.list_dashboards(session, user, scope=scope)


@router.post("/dashboards", response_model=S.DashboardOut, status_code=201, response_model_exclude_unset=True)
def create_dashboard(
    body: S.DashboardCreateIn, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    dashboard = service.create_dashboard(session, user, **body.model_dump())
    result = service.dashboard_view(session, user, dashboard, "owner")
    session.commit()
    return result


@router.get("/dashboards/share-candidates", response_model=list[S.DashboardShareCandidateOut])
def share_candidates(
    keyword: str = "", user: User = Depends(current_user), session: Session = Depends(get_session)
) -> list[dict]:
    return service.share_candidates(session, user, keyword=keyword)


@router.get("/dashboards/{dashboard_id}", response_model=S.DashboardOut, response_model_exclude_unset=True)
def get_dashboard(
    dashboard_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    dashboard, role = service.get_dashboard(session, user, dashboard_id)
    return service.dashboard_view(session, user, dashboard, role)


@router.put("/dashboards/{dashboard_id}", response_model=S.DashboardOut, response_model_exclude_unset=True)
def update_dashboard(
    dashboard_id: str,
    body: S.DashboardUpdateIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    dashboard = service.update_dashboard(
        session,
        user,
        dashboard_id,
        base_version=body.base_version,
        title=body.title,
        description=body.description,
        cards=[card.model_dump(exclude_unset=True) for card in body.cards],
    )
    result = service.dashboard_view(session, user, dashboard, service.role_of(session, user, dashboard))
    session.commit()
    return result


@router.delete("/dashboards/{dashboard_id}", status_code=204)
def delete_dashboard(
    dashboard_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> Response:
    service.delete_dashboard(session, user, dashboard_id)
    session.commit()
    return Response(status_code=204)


@router.post("/dashboards/{dashboard_id}/cards", response_model=S.DashboardOut, response_model_exclude_unset=True)
def pin_card(
    dashboard_id: str,
    body: S.DashboardPinIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    dashboard = service.pin_card(session, user, dashboard_id, **body.model_dump())
    result = service.dashboard_view(session, user, dashboard, service.role_of(session, user, dashboard))
    session.commit()
    return result


@router.get(
    "/dashboards/{dashboard_id}/cards/{card_id}/data",
    response_model=S.DashboardCardDataOut,
    response_model_exclude_unset=True,
)
def card_data(
    dashboard_id: str,
    card_id: str,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    result = data.card_data(session, user, dashboard_id, card_id)
    session.commit()
    return result


@router.post(
    "/dashboards/{dashboard_id}/cards/{card_id}/data",
    response_model=S.DashboardCardDataOut,
    response_model_exclude_unset=True,
)
def filtered_card_data(
    dashboard_id: str,
    card_id: str,
    body: S.DashboardFiltersIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    result = data.card_data(session, user, dashboard_id, card_id, **body.model_dump())
    session.commit()
    return result


@router.get("/dashboards/{dashboard_id}/versions", response_model=list[S.DashboardVersionOut])
def list_versions(
    dashboard_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> list[dict]:
    return service.list_versions(session, user, dashboard_id)


@router.post(
    "/dashboards/{dashboard_id}/versions/{version}/restore",
    response_model=S.DashboardOut,
    response_model_exclude_unset=True,
)
def restore_version(
    dashboard_id: str,
    version: int,
    body: S.DashboardRestoreIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    dashboard = service.restore_version(session, user, dashboard_id, version, base_version=body.base_version)
    result = service.dashboard_view(session, user, dashboard, service.role_of(session, user, dashboard))
    session.commit()
    return result


@router.post(
    "/dashboards/{dashboard_id}/copy",
    response_model=S.DashboardCopyOut,
    status_code=201,
    response_model_exclude_unset=True,
)
def copy_dashboard(
    dashboard_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    dashboard, skipped = service.copy_dashboard(session, user, dashboard_id)
    result = {"dashboard": service.dashboard_view(session, user, dashboard, "owner"), "skipped": skipped}
    session.commit()
    return result


@router.put("/dashboards/{dashboard_id}/shares", response_model=list[S.DashboardShareOut])
def replace_shares(
    dashboard_id: str,
    body: S.DashboardSharesIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> list[dict]:
    result = service.replace_shares(session, user, dashboard_id, [share.model_dump() for share in body.shares])
    session.commit()
    return result


@router.put(
    "/dashboards/{dashboard_id}/refresh-settings", response_model=S.DashboardOut, response_model_exclude_unset=True
)
def update_refresh_settings(
    dashboard_id: str,
    body: S.DashboardRefreshSettingsIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    refresh.update_settings(session, user, dashboard_id, **body.model_dump())
    dashboard, role = service.get_dashboard(session, user, dashboard_id, need="owner")
    result = service.dashboard_view(session, user, dashboard, role)
    session.commit()
    return result


@router.post("/dashboards/{dashboard_id}/refresh", response_model=S.DashboardRefreshJobOut, status_code=202)
def request_refresh(
    dashboard_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    job_id = refresh.request_refresh(session, user, dashboard_id)
    session.commit()
    jobs._wake(job_id)
    return {"job_id": job_id}


@router.get("/dashboard-templates/metrics", response_model=list[DashboardTemplateMetricOut])
def dashboard_template_metrics(
    user: User = Depends(current_user), session: Session = Depends(get_session)
) -> list[dict]:
    return templates.list_metrics(session, user)


@router.post(
    "/dashboards/from-template", response_model=S.DashboardOut, status_code=201, response_model_exclude_unset=True
)
def create_dashboard_from_template(
    body: DashboardTemplateIn, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    dashboard = templates.create_from_template(session, user, **body.model_dump())
    result = service.dashboard_view(session, user, dashboard, "owner")
    session.commit()
    return result
