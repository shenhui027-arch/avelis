"""Aggregate the governance overview without loading task targets one by one."""

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from avelis.governance import access
from avelis.models import (
    Answer,
    Asset,
    DomainMember,
    Experience,
    JoinPath,
    MetricVersion,
    ReviewTask,
    User,
    VerifiedQuery,
)


def _maintained_domains(user: User):
    return select(DomainMember.domain_id).where(
        DomainMember.user_id == user.id, DomainMember.role.in_(("owner", "maintainer"))
    )


def _verified_query_scope(user: User, domains: set[str], roles: set[str]):
    scope = VerifiedQuery.domain_id.in_(domains)
    if roles & {"admin", "reviewer"}:
        return scope
    return and_(
        scope,
        or_(
            VerifiedQuery.status == "approved",
            VerifiedQuery.created_by == user.id,
            VerifiedQuery.domain_id.in_(_maintained_domains(user)),
        ),
    )


def verified_query_counts(session: Session, user: User, domains: set[str], roles: set[str]) -> tuple[int, int]:
    if not domains:
        return 0, 0
    return tuple(
        session.execute(
            select(
                func.count(VerifiedQuery.id),
                func.count(case((VerifiedQuery.status == "pending_review", 1))),
            ).where(_verified_query_scope(user, domains, roles))
        ).one()
    )


def review_summary(
    session: Session,
    user: User,
    allowed: set[str],
    roles: set[str],
    *,
    domain_id: str | None,
    asset_ids: list[str],
    metric_ids: list[str],
) -> tuple[int, int, list[ReviewTask]]:
    """Match can_see_object including personal experiences, assignees and two-sided links.

    Domain membership of a task and permission to read its target are different tests.
    An assignment grants visibility, but never adds a task to another domain.
    """
    t = ReviewTask
    mine = t.assignee_id == user.id
    metric = and_(t.object_type == "metric", t.object_id.in_(metric_ids))
    version = and_(
        t.object_type == "metric_version",
        t.object_id.in_(select(MetricVersion.id).where(MetricVersion.metric_id.in_(metric_ids))),
    )
    links = select(JoinPath.id)
    conditions = [t.status == "open"]
    if domain_id:
        links = links.where(or_(JoinPath.left_asset_id.in_(asset_ids), JoinPath.right_asset_id.in_(asset_ids)))
        conditions.append(
            or_(
                metric,
                version,
                and_(t.object_type == "asset", t.object_id.in_(asset_ids)),
                and_(t.object_type == "join_path", t.object_id.in_(links)),
            )
        )

    if "admin" in roles:
        # Even administrators cannot read someone else's personal experiences.
        experiences = select(Experience.id).where(
            or_(
                Experience.scope == "domain",
                and_(Experience.scope == "personal", Experience.owner_id == user.id),
            )
        )
        conditions.append(or_(mine, t.object_type != "experience", t.object_id.in_(experiences)))
        conditions.append(or_(mine, t.object_type != "verified_query", t.object_id.in_(select(VerifiedQuery.id))))
    else:
        assets = select(Asset.id).where(access.asset_visibility_clause(session, user))
        readable_links = links.where(JoinPath.left_asset_id.in_(assets), JoinPath.right_asset_id.in_(assets))
        visible = [
            mine,
            metric,
            version,
            and_(t.object_type == "asset", t.object_id.in_(assets)),
            and_(t.object_type == "join_path", t.object_id.in_(readable_links)),
        ]
        if not domain_id:
            experiences = select(Experience.id).where(
                or_(
                    and_(Experience.scope.in_(("personal", "domain")), Experience.owner_id == user.id),
                    and_(
                        Experience.scope == "domain",
                        Experience.domain_id.in_(allowed),
                        or_(
                            Experience.review_status == "approved", Experience.domain_id.in_(_maintained_domains(user))
                        ),
                    ),
                )
            )
            queries = select(VerifiedQuery.id).where(_verified_query_scope(user, allowed, roles))
            visible.extend(
                [
                    and_(t.object_type == "verified_query", t.object_id.in_(queries)),
                    and_(t.object_type == "experience", t.object_id.in_(experiences)),
                    and_(
                        t.object_type == "answer", t.object_id.in_(select(Answer.id).where(Answer.asked_by == user.id))
                    ),
                    and_(t.object_type == "user", t.object_id == user.id),
                ]
            )
        conditions.append(or_(*visible))
    total, assigned = session.execute(select(func.count(t.id), func.count(case((mine, 1)))).where(*conditions)).one()
    latest = (
        list(session.scalars(select(t).where(*conditions).order_by(t.created_at.desc(), t.id).limit(3)))
        if total
        else []
    )
    return total, assigned, latest
