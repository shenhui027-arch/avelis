"""会话吊销。Redis 提前拒绝已知无效凭证，数据库负责跨进程一致性。"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from avelis.db import session_scope, utcnow
from avelis.models import SessionRevocation, User


def session_user(session: Session, claims: dict) -> User | None:
    """在原有的用户查询中检查凭证编号，缓存重启或不可用也不能恢复已注销的会话。"""
    revoked = select(SessionRevocation.jti).where(SessionRevocation.jti == claims["jti"]).exists()
    return session.scalar(
        select(User).where(User.id == claims["sub"], ~revoked).execution_options(populate_existing=True)
    )


def retire(session: Session, claims: dict) -> bool:
    """原子消费，同一凭证即使在不同副本同时续期也只能成功一次。"""
    insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else pg_insert
    statement = (
        insert(SessionRevocation)
        .values(jti=claims["jti"], expires_at=datetime.fromtimestamp(claims["exp"], timezone.utc))
        .on_conflict_do_nothing(index_elements=[SessionRevocation.jti])
        .returning(SessionRevocation.jti)
    )
    return session.scalar(statement) is not None


def purge_expired() -> None:
    """只删除已过期的编号，限制每轮占用的锁和事务大小。"""
    with session_scope() as session:
        expired = (
            select(SessionRevocation.jti)
            .where(SessionRevocation.expires_at <= utcnow())
            .order_by(SessionRevocation.expires_at)
            .limit(1000)
            .with_for_update(skip_locked=True)
        )
        session.execute(
            delete(SessionRevocation)
            .where(SessionRevocation.jti.in_(expired))
            .execution_options(synchronize_session=False)
        )
