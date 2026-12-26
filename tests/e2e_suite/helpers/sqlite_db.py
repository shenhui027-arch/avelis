"""Isolated file-backed SQLite database builder for offline E2E mode."""

from __future__ import annotations

import zlib
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import JSON, MetaData, create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

DEFAULT_ADMIN_PASSWORD = "Admin-e2e-password-2026!"
DEFAULT_STEWARD_PASSWORD = "Steward-e2e-password-2026!"
DEFAULT_ANALYST_PASSWORD = "Analyst-e2e-password-2026!"


@dataclass
class SqliteDatabase:
    db_path: Path
    engine: Engine
    factory: sessionmaker[Session]
    seeded_users: dict[str, dict[str, str]]
    default_domain_id: str

    def dispose(self) -> None:
        self.engine.dispose()


def _install_sqlite_compat(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()
        dbapi_connection.create_function(
            "hashtextextended", 2, lambda key, seed: zlib.crc32(str(key).encode()) ^ int(seed)
        )
        dbapi_connection.create_function("pg_advisory_lock", 1, lambda _key: 1)
        dbapi_connection.create_function("pg_try_advisory_lock", 1, lambda _key: 1)
        dbapi_connection.create_function("pg_advisory_unlock", 1, lambda _key: 1)
        dbapi_connection.create_function("pg_advisory_xact_lock", 1, lambda _key: 1)


def create_sqlite_database(db_path: Path, *, seed: bool = True) -> SqliteDatabase:
    """Create a fresh SQLite schema copying Avelis ORM tables (JSONB -> JSON) and optionally seed E2E actors."""
    from avelis import db, security
    from avelis.models import Domain, DomainMember, User, UserRole

    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
        future=True,
    )
    _install_sqlite_compat(engine)

    metadata = MetaData()
    for table in db.Base.metadata.tables.values():
        copied = table.to_metadata(metadata)
        for column in copied.columns:
            if isinstance(column.type, JSONB):
                column.type = JSON()
    metadata.create_all(engine)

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
    return SqliteDatabase(
        db_path=db_path,
        engine=engine,
        factory=factory,
        seeded_users=seeded_users,
        default_domain_id="e2e-domain-0001" if seed else "",
    )
