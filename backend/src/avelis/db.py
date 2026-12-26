"""元数据库（PostgreSQL 18）连接与公共类型。

- 主键由应用生成（32 位十六进制字符串）；
- JSON 用 JSONB；
- 时间统一存 UTC、不带时区；
- 状态值存短字符串，由应用校验，不用数据库原生枚举。
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any
from weakref import WeakSet

from sqlalchemy import DateTime, MetaData, String, Text, create_engine, text
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.types import TypeDecorator, UserDefinedType

from avelis.cache import LockBusy
from avelis.config import get_settings
from avelis.lifecycle import register_shutdown

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


class Xid8(UserDefinedType):
    """历史表触发器写入的 PostgreSQL 完整事务号，保留原生类型和比较语义。"""

    cache_ok = True

    def get_col_spec(self, **kw: Any) -> str:
        return "xid8"


def register_history_types(engine: Engine) -> None:
    """仅补齐当前元数据库引擎的反射映射，优先使用方言自带的实现。"""
    dialect = engine.dialect
    if dialect.name == "postgresql" and "xid8" not in dialect.ischema_names:
        # 默认映射由同一方言的所有引擎共享，不能原地修改。
        dialect.ischema_names = {**dialect.ischema_names, "xid8": Xid8}


def new_id() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class UTCDateTime(TypeDecorator):
    """存储为不带时区的 UTC 时间；读出时补上 UTC 时区。"""

    impl = DateTime(timezone=False)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc)


LongText = Text()
JsonType = JSONB()
IdType = String(32)

# lru_cache 不公开缓存项。弱引用也能找到被 LRU 淘汰、仍由会话工厂持有的引擎。
_engines: WeakSet[Engine] = WeakSet()


def close_engines() -> None:
    engines = list(_engines)
    _session_factory.cache_clear()
    _engine.cache_clear()
    _engines.clear()
    for engine in engines:
        try:
            engine.dispose()
        except Exception:
            logging.getLogger(__name__).exception("关闭数据库引擎失败")


register_shutdown("database", close_engines)


@lru_cache(maxsize=4)
def _engine(url: str, pool_size: int = 5, max_overflow: int = 10, pool_recycle_seconds: int = 1800) -> Engine:
    engine = create_engine(
        url,
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_recycle=pool_recycle_seconds,
        future=True,
    )
    register_history_types(engine)
    _engines.add(engine)
    register_shutdown("database", close_engines)
    return engine


def get_engine() -> Engine:
    settings = get_settings()
    return _engine(
        settings.database_url, settings.db_pool_size, settings.db_max_overflow, settings.db_pool_recycle_seconds
    )


LOCK_POLL_SECONDS = 1.0


@contextmanager
def advisory_lock(key: str, wait_seconds: float = 0) -> Iterator[None]:
    """独占连接持有会话锁，直到采集退出；连接断开时 PostgreSQL 自动释放。

    wait_seconds > 0 时每隔 LOCK_POLL_SECONDS 再试一次，到期仍拿不到才报 LockBusy。
    """
    with get_engine().connect() as connection:
        connection = connection.execution_options(isolation_level="AUTOCOMMIT")
        deadline = time.monotonic() + wait_seconds
        while not connection.scalar(text("SELECT pg_try_advisory_lock(hashtextextended(:key, 0))"), {"key": key}):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise LockBusy(key)
            time.sleep(min(LOCK_POLL_SECONDS, remaining))
        try:
            yield
        finally:
            try:
                connection.scalar(text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"), {"key": key})
            except BaseException:
                # 不把可能仍持锁的连接交还连接池。
                connection.invalidate()
                raise


@lru_cache(maxsize=4)
def _session_factory(
    url: str, pool_size: int = 5, max_overflow: int = 10, pool_recycle_seconds: int = 1800
) -> sessionmaker[Session]:
    return sessionmaker(
        bind=_engine(url, pool_size, max_overflow, pool_recycle_seconds), expire_on_commit=False, future=True
    )


def session_factory() -> sessionmaker[Session]:
    settings = get_settings()
    return _session_factory(
        settings.database_url, settings.db_pool_size, settings.db_max_overflow, settings.db_pool_recycle_seconds
    )


@contextmanager
def session_scope() -> Iterator[Session]:
    session = session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def table_exists(session: Any, table_name: str) -> bool:
    """检查当前会话中目标表是否存在（PostgreSQL 生产走零开销快速路径，SQLite 测试按活跃连接探测）。"""
    if not isinstance(session, Session):
        return False
    bind = session.get_bind()
    if bind is None:
        return False
    if bind.dialect.name != "sqlite":
        return True
    return bool(sa_inspect(session.connection()).has_table(table_name))
