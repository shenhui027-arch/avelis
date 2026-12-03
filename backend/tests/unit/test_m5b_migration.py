"""隔离检查可选扩展失败和中断索引重试的迁移控制流。"""

from contextlib import contextmanager
from importlib import import_module
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import ProgrammingError


@pytest.mark.parametrize("permitted", [False, True])
def test_catalog_indexes_use_autocommit_and_recover_invalid_indexes(monkeypatch, caplog, permitted):
    migration = import_module("avelis.migrations.versions.0037_catalog_scale")
    state = []
    ddl = []

    class Connection:
        @contextmanager
        def begin_nested(self):
            state.append("savepoint")
            try:
                yield
            except ProgrammingError:
                state.append("rolled back")
                raise

        def execute(self, sql):
            assert state == ["savepoint"] and str(sql) == "CREATE EXTENSION IF NOT EXISTS pg_trgm"
            if not permitted:
                raise ProgrammingError(str(sql), {}, PermissionError("extension denied"))

        def scalar(self, query, params=None):
            if "pg_extension" in str(query):  # 扩展所在 schema：建索引时用它限定运算符类
                assert "autocommit" not in state and permitted
                return "public"
            assert state[-1] == "autocommit" and "indisvalid" in str(query)
            return params["name"] == migration.ANSWER_INDEX

    @contextmanager
    def autocommit_block():
        state.append("autocommit")
        try:
            yield
        finally:
            state.pop()

    def execute(statement):
        assert state[-1] == "autocommit"
        ddl.append(statement)

    op = SimpleNamespace(
        get_bind=Connection, get_context=lambda: SimpleNamespace(autocommit_block=autocommit_block), execute=execute
    )
    monkeypatch.setattr(migration, "op", op)
    migration.upgrade()
    if not permitted:
        assert "rolled back" in state and "pg_trgm" in caplog.text
    assert ddl[-2] == f"DROP INDEX CONCURRENTLY IF EXISTS {migration.ANSWER_INDEX}"
    assert ddl[-1].endswith("ON answer USING gin (metric_version_ids jsonb_path_ops)")
    assert sum("public.gin_trgm_ops" in stmt for stmt in ddl) == (6 if permitted else 0)
    ddl.clear()
    migration.downgrade()
    assert len(ddl) == 7 and all(stmt.startswith("DROP INDEX CONCURRENTLY IF EXISTS ") for stmt in ddl)
