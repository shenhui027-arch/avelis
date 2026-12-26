"""Isolated live PostgreSQL + Redis database builder for live_pg E2E mode."""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
import redis
from psycopg import sql
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from .sqlite_db import DEFAULT_ADMIN_PASSWORD, DEFAULT_ANALYST_PASSWORD, DEFAULT_STEWARD_PASSWORD


def probe_tcp(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def probe_live_pg_and_redis() -> tuple[bool, str | None, str | None]:
    """Probe whether configured PostgreSQL and Redis instances are reachable."""
    # Never probe a developer's project .env or select its databases implicitly.
    db_url = os.environ.get("AVELIS_DATABASE_URL", "")
    redis_url = os.environ.get("AVELIS_REDIS_URL", "")
    if not db_url or not redis_url:
        return False, None, None
    parsed_db = make_url(db_url)
    parsed_redis = urlsplit(redis_url)
    db_host = parsed_db.host or "127.0.0.1"
    db_port = parsed_db.port or 5432
    redis_host = parsed_redis.hostname or "127.0.0.1"
    redis_port = parsed_redis.port or 6379
    ok = probe_tcp(db_host, db_port) and probe_tcp(redis_host, redis_port)
    return ok, db_url, redis_url


@dataclass
class PgDatabase:
    db_name: str
    database_url: str = field(repr=False)
    base_database_url: str = field(repr=False)
    redis_url: str = field(repr=False)
    engine: Engine
    factory: sessionmaker[Session]
    seeded_users: dict[str, dict[str, str]] = field(repr=False)
    default_domain_id: str

    def dispose(self) -> None:
        self.engine.dispose()
        _drop_created(self.base_database_url, self.db_name)


_created: set[tuple[str, str]] = set()
_templates: dict[str, str] = {}
_next_redis_index: dict[str, int] = {}


def _admin_connection(url: str):
    base = make_url(url)
    return psycopg.connect(
        host=base.host,
        port=base.port,
        user=base.username,
        password=base.password,
        dbname="postgres",
        autocommit=True,
        connect_timeout=5,
    )


def _create_database(url: str, template: str | None = None) -> str:
    name = "avelis_e2e_" + uuid.uuid4().hex
    statement = sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name))
    if template:
        if (url, template) not in _created:
            raise RuntimeError("Unrecognized E2E template")
        statement += sql.SQL(" TEMPLATE {}").format(sql.Identifier(template))
    with _admin_connection(url) as conn:
        conn.execute(statement)
    _created.add((url, name))
    return name


def _drop_created(url: str, name: str) -> None:
    if (url, name) not in _created or not re.fullmatch(r"avelis_e2e_[0-9a-f]{32}", name):
        raise RuntimeError("Refusing to drop a database not created by this test session")
    with _admin_connection(url) as conn:
        conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
    _created.remove((url, name))


def _migrate(url: str, name: str) -> None:
    """Run the actual bootstrap before any request can hold an open transaction.

    Alembic alone misses the LangGraph checkpoint indexes. A child process also
    avoids inheriting a nested server's patched settings and connection factories.
    """
    target = make_url(url).set(database=name).render_as_string(hide_password=False)
    env = {**os.environ, "AVELIS_DATABASE_URL": target, "AVELIS_ENV_FILE": str(Path.cwd() / (name + ".absent"))}
    process = subprocess.run(
        [sys.executable, "-m", "avelis.bootstrap", "migrate"],
        env=env,
        capture_output=True,
        timeout=120,
        check=False,
    )
    if process.returncode:
        errors = re.findall(rb"(?m)^(?:[\w.]+\.)?(\w+Error|\w+Exception):", process.stderr)
        raise RuntimeError(f"E2E bootstrap migration exited {process.returncode}: {errors[-2:]}")
    with psycopg.connect(target.replace("postgresql+psycopg://", "postgresql://", 1)) as conn:
        assert conn.execute("SELECT to_regclass('avelis_agent.checkpoints') IS NOT NULL").fetchone()[0]


@contextmanager
def migrated_template(url: str):
    """Clone a fresh, unseeded schema per app. No application data is shared."""
    name = _create_database(url)
    try:
        _migrate(url, name)
        _templates[url] = name
        yield
    finally:
        _templates.pop(url, None)
        for owner, db_name in list(_created):
            if owner == url and db_name != name:
                _drop_created(owner, db_name)
        _drop_created(url, name)


def _isolated_redis(url: str) -> str:
    # Each server owns a separate empty logical DB. Do not flush another
    # application's keys, even when a parent server remains live.
    parsed = urlsplit(url)
    if "db=" in parsed.query:
        raise ValueError("Use a Redis URL with a numeric path for isolated tests")
    for index in range(_next_redis_index.get(url, 1), 4096):
        candidate = parsed._replace(path=f"/{index}").geturl()
        try:
            with redis.Redis.from_url(candidate, socket_timeout=3) as client:
                if client.dbsize() == 0 and client.set("e2e:reserved", uuid.uuid4().hex, nx=True, ex=86400):
                    _next_redis_index[url] = index + 1
                    return candidate
        except redis.ResponseError as exc:
            if "DB index is out of range" not in str(exc):
                raise
            break
    raise RuntimeError("No free test Redis database. Use a disposable Valkey instance with --databases 128.")


def create_pg_database(base_database_url: str, redis_url: str, *, seed: bool = True) -> PgDatabase:
    """Build a new metadata DB and isolated Valkey slot for one test application."""
    from avelis import security
    from avelis.models import Domain, DomainMember, User, UserRole

    template = _templates.get(base_database_url)
    db_name = _create_database(base_database_url, template)
    try:
        if template is None:
            _migrate(base_database_url, db_name)
        redis_url = _isolated_redis(redis_url)
        target_url = make_url(base_database_url).set(database=db_name).render_as_string(hide_password=False)
        engine = create_engine(target_url, pool_pre_ping=True, future=True)
    except Exception:
        _drop_created(base_database_url, db_name)
        raise
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)

    seeded_users: dict[str, dict[str, str]] = {}
    if seed:
        with factory.begin() as session:
            admin = User(
                id="e2e-admin-0001",
                username="admin",
                display_name="E2E Admin",
                password_hash=security.hash_password(DEFAULT_ADMIN_PASSWORD),
                is_active=True,
                must_change_password=False,
            )
            steward = User(
                id="e2e-steward-0001",
                username="steward_e2e",
                display_name="E2E Steward",
                password_hash=security.hash_password(DEFAULT_STEWARD_PASSWORD),
                is_active=True,
                must_change_password=False,
            )
            analyst = User(
                id="e2e-analyst-0001",
                username="analyst_e2e",
                display_name="E2E Analyst",
                password_hash=security.hash_password(DEFAULT_ANALYST_PASSWORD),
                is_active=True,
                must_change_password=False,
            )
            session.add_all([admin, steward, analyst])
            session.flush()
            session.add_all(
                [
                    UserRole(user_id=admin.id, role="admin"),
                    UserRole(user_id=steward.id, role="steward"),
                    UserRole(user_id=analyst.id, role="analyst"),
                ]
            )
            domain = Domain(
                id="e2e-domain-0001",
                code="e2e_default",
                name="E2E Default Domain",
                description="Seeded domain for E2E tests",
                owner_id=admin.id,
            )
            session.add(domain)
            session.flush()
            session.add_all(
                [
                    DomainMember(domain_id=domain.id, user_id=admin.id, role="owner"),
                    DomainMember(domain_id=domain.id, user_id=steward.id, role="maintainer"),
                    DomainMember(domain_id=domain.id, user_id=analyst.id, role="viewer"),
                ]
            )

        seeded_users = {
            "admin": {"id": "e2e-admin-0001", "username": "admin", "password": DEFAULT_ADMIN_PASSWORD, "role": "admin"},
            "steward": {
                "id": "e2e-steward-0001",
                "username": "steward_e2e",
                "password": DEFAULT_STEWARD_PASSWORD,
                "role": "steward",
            },
            "analyst": {
                "id": "e2e-analyst-0001",
                "username": "analyst_e2e",
                "password": DEFAULT_ANALYST_PASSWORD,
                "role": "analyst",
            },
        }
    return PgDatabase(
        db_name=db_name,
        database_url=target_url,
        base_database_url=base_database_url,
        redis_url=redis_url,
        engine=engine,
        factory=factory,
        seeded_users=seeded_users,
        default_domain_id="e2e-domain-0001" if seed else "",
    )
