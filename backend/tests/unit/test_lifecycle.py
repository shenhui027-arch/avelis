from unittest.mock import MagicMock, Mock
from weakref import WeakSet

import pytest
from sqlalchemy import create_engine

from avelis import cache, db, lifecycle
from avelis.ask import agent


@pytest.fixture(autouse=True)
def isolated_registry(monkeypatch):
    monkeypatch.setattr(lifecycle, "_callbacks", {})


def test_shutdown_runs_in_reverse_even_on_failure_and_only_once(caplog):
    calls = []

    def broken():
        calls.append("second")
        raise RuntimeError("close failed")

    lifecycle.register_shutdown("first", lambda: calls.append("first"))
    lifecycle.register_shutdown("second", broken)
    lifecycle.register_shutdown("third", lambda: calls.append("third"))
    lifecycle.shutdown()
    lifecycle.shutdown()
    assert calls == ["third", "second", "first"]
    assert "second" in caplog.text


def test_database_shutdown_disposes_engines_and_invalidates_both_caches(monkeypatch):
    monkeypatch.setattr(db, "_engines", WeakSet())
    monkeypatch.setattr(db, "create_engine", lambda *args, **kwargs: Mock())
    monkeypatch.setattr(db, "sessionmaker", lambda **kwargs: Mock())
    engines = [db._engine(url, 5, 10, 1800) for url in ("one", "two")]
    factory = db._session_factory("one", 5, 10, 1800)
    try:
        lifecycle.shutdown()
        for engine in engines:
            engine.dispose.assert_called_once_with()
        assert db._engine.cache_info().currsize == db._session_factory.cache_info().currsize == 0
        assert db._engine("one", 5, 10, 1800) is not engines[0]
        assert db._session_factory("one", 5, 10, 1800) is not factory
    finally:
        db.close_engines()


def test_history_type_registration_is_local_to_the_metadata_engine(monkeypatch):
    monkeypatch.setattr(db, "_engines", WeakSet())
    url = "postgresql+psycopg://localhost/never_connected"
    other = create_engine(url)
    original = other.dialect.ischema_names.copy()
    try:
        engine = db._engine(url)
        mapping = engine.dialect.ischema_names
        assert str(mapping["xid8"]().compile(dialect=engine.dialect)).lower() == "xid8"
        assert other.dialect.ischema_names == original
        db.register_history_types(engine)
        assert engine.dialect.ischema_names is mapping
    finally:
        other.dispose()
        db.close_engines()


def test_redis_shutdown_disconnects_all_pools_and_allows_reuse(monkeypatch):
    monkeypatch.setattr(cache, "_clients", WeakSet())
    clients = [cache._client(f"redis://localhost/{i}") for i in (8, 9)]
    for client in clients:
        monkeypatch.setattr(client.connection_pool, "disconnect", Mock())
    try:
        lifecycle.shutdown()
        assert cache._client.cache_info().currsize == 0
        for client in clients:
            client.connection_pool.disconnect.assert_called_once()
        assert cache._client("redis://localhost/8") is not clients[0]
    finally:
        cache.close_clients()


def test_langgraph_shutdown_releases_pool_and_recreates_checkpointer(monkeypatch):
    from avelis.analysis import service

    monkeypatch.setattr(agent, "_STATE", {})
    monkeypatch.setattr(agent, "_SAVERS", {})
    monkeypatch.setattr(service, "_GRAPH", {})
    monkeypatch.setattr(agent, "_pg_url", lambda: "offline")
    monkeypatch.setattr(agent.psycopg, "connect", MagicMock())
    pools = [Mock(), Mock()]
    monkeypatch.setattr(agent, "ConnectionPool", Mock(side_effect=pools))
    monkeypatch.setattr(agent, "PostgresSaver", Mock(side_effect=[Mock(), Mock()]))
    monkeypatch.setattr(agent, "build_graph", Mock(side_effect=[Mock(), Mock()]))
    first = agent.checkpointer()
    lifecycle.shutdown()
    assert not agent._STATE and not agent._SAVERS
    pools[0].close.assert_called_once_with()
    assert agent.checkpointer() is not first
    lifecycle.shutdown()
    pools[1].close.assert_called_once_with()
