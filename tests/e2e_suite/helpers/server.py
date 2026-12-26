"""Isolated TCP uvicorn server and runtime patching helpers for tri-mode E2E execution."""

from __future__ import annotations

import contextlib
import io
import logging
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import redis
import uvicorn

from .memory_redis import InMemoryRedis
from .pg_db import PgDatabase, create_pg_database
from .sqlite_db import SqliteDatabase, create_sqlite_database

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"


@dataclass
class ServerProcess:
    base_url: str
    logs: str = field(default="", repr=False)


def _wait_for_live_server(proc: subprocess.Popen, port: int, base_url: str) -> None:
    # Match the image startup period for cold Python imports. Once the port
    # opens, the health endpoint still has its own 15-second deadline.
    def check_child() -> None:
        if proc.poll() is not None:
            raise AssertionError(f"avelis.server exited before becoming healthy (exit {proc.returncode})")

    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        check_child()
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                break
        except OSError:
            time.sleep(0.1)
    else:
        raise AssertionError("avelis.server did not start listening within 60 seconds")

    deadline = time.monotonic() + 15
    with httpx.Client(base_url=base_url, trust_env=False, timeout=1.0) as client:
        while time.monotonic() < deadline:
            check_child()
            try:
                response = client.get("/api/health")
                if response.status_code == 200 and response.json().get("status") == "ok":
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
    raise AssertionError("avelis.server was listening but failed its health check within 15 seconds")


@contextmanager
def server_process(env: dict[str, str]) -> Iterator[ServerProcess]:
    """Launch the real server and drain both streams without echoing credentials on failure."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = ServerProcess(f"http://127.0.0.1:{port}")
    run_env = {
        **env,
        "AVELIS_HOST": "127.0.0.1",
        "AVELIS_PORT": str(port),
        "AVELIS_AUTO_MIGRATE": "false",
        "AVELIS_AUTO_INIT_ADMIN": "false",
        "PYTHONIOENCODING": "utf-8",
    }
    with (
        subprocess.Popen(
            [sys.executable, "-m", "avelis.server"],
            cwd=REPO_ROOT / "backend",
            env=run_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
        ) as proc,
        ThreadPoolExecutor(max_workers=1) as reader,
    ):
        assert proc.stdout is not None
        output = reader.submit(proc.stdout.read)
        try:
            _wait_for_live_server(proc, port, server.base_url)
            yield server
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            server.logs = output.result(timeout=5)


@contextmanager
def tcp_server(
    app_factory: Callable[[str], object],
    *,
    tls: tuple[Path, Path] | None = None,
) -> Iterator[tuple[str, object]]:
    """Bind an ephemeral 127.0.0.1:0 port, start uvicorn in a daemon thread, and shut down cleanly."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    host, port = sock.getsockname()
    base_url = f"{'https' if tls else 'http'}://{host}:{port}"
    try:
        app = app_factory(base_url)
        config = uvicorn.Config(
            app,
            log_level="error",
            lifespan="on",
            # This thread serves TCP only. On Windows a peer reset during Proactor's
            # shutdown() can prevent socket.close(). Selector closes in a finally block.
            loop="asyncio:SelectorEventLoop" if sys.platform == "win32" else "auto",
            timeout_graceful_shutdown=3,
            proxy_headers=False,  # Match avelis.server. The app alone interprets trusted proxy headers.
            ssl_certfile=str(tls[0]) if tls else None,
            ssl_keyfile=str(tls[1]) if tls else None,
        )
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started:
                if not thread.is_alive() or time.monotonic() >= deadline:
                    raise RuntimeError("Local E2E uvicorn server failed to start")
                time.sleep(0.01)
            yield base_url, app
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            if thread.is_alive():
                server.force_exit = True
                thread.join(timeout=3)
    finally:
        sock.close()


@contextmanager
def patch_avelis_runtime(
    settings_fn: Callable[[], Any],
    *,
    session_factory_fn: Callable[[], Any] | None = None,
    engine_fn: Callable[[], Any] | None = None,
    redis_client_fn: Callable[[], Any] | None = None,
    extra_env: dict[str, str] | None = None,
) -> Iterator[None]:
    """Patch avelis config/db/cache singletons and module-level imported aliases, then restore cleanly."""
    from avelis import cache, config, db

    saved_env: dict[str, str | None] = {}
    if extra_env:
        for k, v in extra_env.items():
            saved_env[k] = os.environ.get(k)
            os.environ[k] = v

    @contextmanager
    def _session_scope_override():
        assert session_factory_fn is not None
        session = session_factory_fn()()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    patches: list[tuple[object, str, Any]] = []

    def _set(obj: object, attr: str, value: Any) -> None:
        patches.append((obj, attr, getattr(obj, attr)))
        setattr(obj, attr, value)

    def _clear_caches() -> None:
        # A nested app or a CLI invocation can replace a pool before ASGI shutdown.
        # Dispose it while the LRU still owns it, including on failed startup.
        db.close_engines()
        cache.close_clients()
        if hasattr(config.get_settings, "cache_clear"):
            config.get_settings.cache_clear()

    try:
        _clear_caches()

        orig_get_settings = config.get_settings
        orig_session_factory = db.session_factory
        orig_session_scope = db.session_scope
        orig_get_engine = db.get_engine
        orig_cache_client = cache.client

        replacement_map: list[tuple[tuple[str, ...], Any, Any]] = [
            (("get_settings",), settings_fn, orig_get_settings),
        ]
        if session_factory_fn is not None:
            replacement_map.append((("session_factory",), session_factory_fn, orig_session_factory))
            replacement_map.append((("session_scope",), _session_scope_override, orig_session_scope))
        if engine_fn is not None:
            replacement_map.append((("get_engine",), engine_fn, orig_get_engine))
        if redis_client_fn is not None:
            replacement_map.append((("client", "cache_client"), redis_client_fn, orig_cache_client))

        for mod in list(sys.modules.values()):
            mod_name = getattr(mod, "__name__", "")
            if not mod_name.startswith("avelis"):
                continue
            if getattr(mod, "get_settings", None) is orig_get_settings:
                _set(mod, "get_settings", settings_fn)
            if session_factory_fn is not None:
                if getattr(mod, "session_factory", None) is orig_session_factory:
                    _set(mod, "session_factory", session_factory_fn)
                if getattr(mod, "session_scope", None) is orig_session_scope:
                    _set(mod, "session_scope", _session_scope_override)
            if engine_fn is not None and getattr(mod, "get_engine", None) is orig_get_engine:
                _set(mod, "get_engine", engine_fn)
            if redis_client_fn is not None:
                if getattr(mod, "client", None) is orig_cache_client:
                    _set(mod, "client", redis_client_fn)
                if getattr(mod, "cache_client", None) is orig_cache_client:
                    _set(mod, "cache_client", redis_client_fn)

        yield
    finally:
        for obj, attr, old_val in reversed(patches):
            setattr(obj, attr, old_val)
        for mod in list(sys.modules.values()):
            mod_name = getattr(mod, "__name__", "")
            if not mod_name.startswith("avelis"):
                continue
            for attrs, repl_fn, orig_fn in replacement_map:
                for attr in attrs:
                    if getattr(mod, attr, None) is repl_fn:
                        setattr(mod, attr, orig_fn)
        for k, old_v in saved_env.items():
            if old_v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old_v
        _clear_caches()


@dataclass
class ServerHandle:
    base_url: str
    mode: str
    seeded_users: dict[str, dict[str, str]] = field(repr=False)
    default_domain_id: str
    redis_store: InMemoryRedis | redis.Redis | None = None
    db_handle: SqliteDatabase | PgDatabase | None = None
    settings: Any = field(default=None, repr=False)
    app: Any = None
    after_server_exit: list[Callable[[], None]] = field(default_factory=list)
    lifespan_disposed_engine: bool = False
    lifespan_closed_redis: bool = False

    @contextmanager
    def redis_outage(self):
        """Break commands on this server only, leaving other app instances intact."""
        if isinstance(self.redis_store, InMemoryRedis):
            with self.redis_store.inject_failure():
                yield
        else:
            from avelis import cache

            # A nested lifespan can replace the pool. Redis-py embeds per-pool
            # callbacks in connection_kwargs, so dictionary equality is not an
            # endpoint check. Verify the full URL and its live cached client.
            assert isinstance(self.redis_store, redis.Redis)
            current = cache.client()
            if cache.get_settings().redis_url != self.settings.redis_url or current is not cache._client(
                self.settings.redis_url
            ):
                raise RuntimeError("Active Redis pool belongs to another server")
            with patch.object(
                current.connection_pool,
                "get_connection",
                side_effect=redis.ConnectionError("isolated test outage"),
            ) as failing:
                yield
                assert failing.called

    @property
    def admin_creds(self) -> tuple[str, str]:
        u = self.seeded_users["admin"]
        return u["username"], u["password"]


@contextmanager
def spawn_isolated_server(
    tmp_path: Path,
    *,
    mode: str = "offline",
    env_overrides: dict[str, str] | None = None,
    settings_overrides: dict[str, Any] | None = None,
    base_database_url: str | None = None,
    redis_url: str | None = None,
    serve_frontend: bool = True,
) -> Iterator[ServerHandle]:
    """Start an isolated Avelis server in either 'offline' (SQLite+InMemoryRedis) or 'live_pg' mode."""
    from avelis import config
    from avelis.api.app import create_app

    secret = "e2e-harness-secret-key-0123456789abcdef"
    env_map: dict[str, str] = {
        "AVELIS_SECRET": secret,
        "AVELIS_ENV_FILE": str(tmp_path / "nonexistent.env"),
        "AVELIS_SKILLS_DIR": str(tmp_path / "skills"),
        "AVELIS_MCP_ENABLED": "true",
        "AVELIS_METRICS_ENABLED": "true",
        "AVELIS_METRICS_TOKEN": secrets.token_hex(32),
    }
    if serve_frontend and (DEFAULT_FRONTEND_DIST / "index.html").is_file():
        env_map["AVELIS_FRONTEND_DIR"] = str(DEFAULT_FRONTEND_DIST)

    db_handle: SqliteDatabase | PgDatabase
    redis_store: InMemoryRedis | redis.Redis | None = None

    if mode == "live_pg":
        assert base_database_url and redis_url
        db_handle = create_pg_database(base_database_url, redis_url)
        env_map["AVELIS_DATABASE_URL"] = db_handle.database_url
        env_map["AVELIS_REDIS_URL"] = db_handle.redis_url
    else:
        db_handle = create_sqlite_database(tmp_path / "e2e.sqlite")
        redis_store = InMemoryRedis()
        env_map["AVELIS_DATABASE_URL"] = "postgresql+psycopg://avelis:offline@127.0.0.1:15432/avelis"
        env_map["AVELIS_REDIS_URL"] = "redis://127.0.0.1:16379/0"

    if env_overrides:
        env_map.update(env_overrides)

    with contextlib.ExitStack() as stack:
        stack.callback(db_handle.dispose)
        settings = config.build_settings(env_map)
        if settings_overrides:
            valid = {k: v for k, v in settings_overrides.items() if hasattr(settings, k)}
            if valid:
                settings = replace(settings, **valid)

        def _app_factory(bound_url: str):
            nonlocal settings
            if not settings.public_url:
                settings = replace(settings, public_url=bound_url)
            return create_app(settings=settings)

        stack.enter_context(
            patch_avelis_runtime(
                lambda: settings,
                session_factory_fn=(lambda: db_handle.factory) if mode == "offline" else None,
                engine_fn=(lambda: db_handle.engine) if mode == "offline" else None,
                redis_client_fn=(lambda: redis_store) if redis_store is not None else None,
                extra_env=env_overrides,
            )
        )

        if mode == "live_pg":
            # Exercise production engine / connection pool creation and shutdown.
            from avelis import cache, db

            db_handle.engine.dispose()
            db_handle.engine = db.get_engine()
            db_handle.factory = db.session_factory()
            redis_store = cache.client()
        if mode == "offline":
            from langgraph.checkpoint.memory import MemorySaver

            from avelis.analysis import service as analysis_service
            from avelis.ask import agent as ask_agent

            class _NoopPool:
                def close(self) -> None:
                    return None

            ask_agent.reset_state_cache()
            pg_url = ask_agent._pg_url()
            mem_saver = MemorySaver()
            compiled_ask = ask_agent.build_graph(mem_saver)
            ask_agent._SAVERS[pg_url] = mem_saver
            ask_agent._STATE[pg_url] = (_NoopPool(), compiled_ask)
            analysis_service.reset_graph_cache()

            orig_checkpointer = ask_agent.checkpointer
            orig_graph = ask_agent.graph
            ask_agent.checkpointer = lambda: mem_saver
            ask_agent.graph = lambda: compiled_ask

            def _restore_ask_agent() -> None:
                ask_agent.checkpointer = orig_checkpointer
                ask_agent.graph = orig_graph
                ask_agent.reset_state_cache()

            stack.callback(_restore_ask_agent)

        handle = ServerHandle(
            base_url="",
            mode=mode,
            seeded_users=db_handle.seeded_users,
            default_domain_id=db_handle.default_domain_id,
            redis_store=redis_store,
            db_handle=db_handle,
            settings=settings,
            app=None,
        )

        orig_engine_dispose = db_handle.engine.dispose
        disposed_by_lifespan = False

        def _tracked_engine_dispose(*args: Any, **kwargs: Any) -> Any:
            nonlocal disposed_by_lifespan
            disposed_by_lifespan = True
            return orig_engine_dispose(*args, **kwargs)

        db_handle.engine.dispose = _tracked_engine_dispose  # type: ignore[method-assign]

        def _restore_engine_dispose() -> None:
            db_handle.engine.dispose = orig_engine_dispose  # type: ignore[method-assign]

        stack.callback(_restore_engine_dispose)

        closed_redis_by_lifespan = False
        if redis_store is not None:
            orig_redis_close = redis_store.close
            orig_redis_aclose = getattr(redis_store, "aclose", None)

            def _tracked_redis_close(*args: Any, **kwargs: Any) -> Any:
                nonlocal closed_redis_by_lifespan
                closed_redis_by_lifespan = True
                return orig_redis_close(*args, **kwargs)

            async def _tracked_redis_aclose(*args: Any, **kwargs: Any) -> Any:
                nonlocal closed_redis_by_lifespan
                closed_redis_by_lifespan = True
                return await orig_redis_aclose(*args, **kwargs)

            redis_store.close = _tracked_redis_close  # type: ignore[method-assign]
            if orig_redis_aclose is not None:
                redis_store.aclose = _tracked_redis_aclose  # type: ignore[method-assign]

            def _restore_redis_close() -> None:
                redis_store.close = orig_redis_close  # type: ignore[method-assign]
                if orig_redis_aclose is not None:
                    redis_store.aclose = orig_redis_aclose  # type: ignore[method-assign]

            stack.callback(_restore_redis_close)

        def _on_server_exit() -> None:
            handle.lifespan_disposed_engine = disposed_by_lifespan
            handle.lifespan_closed_redis = closed_redis_by_lifespan or bool(getattr(redis_store, "closed", False))
            for cb in handle.after_server_exit:
                cb()

        stack.callback(_on_server_exit)

        base_url, app = stack.enter_context(tcp_server(_app_factory))
        handle.base_url = base_url
        handle.settings = settings
        handle.app = app
        yield handle


class _ReconfigurableStringIO(io.StringIO):
    """StringIO supporting sys.stdout.reconfigure() called by avelis.bootstrap.main()."""

    @property
    def encoding(self) -> str:
        return "utf-8"

    def reconfigure(self, *_args: Any, **_kwargs: Any) -> None:
        return None


@dataclass
class InitAdminResult:
    exit_code: int
    stdout: str
    stderr: str
    logs: list[str]
    server: ServerHandle | None = None


@contextmanager
def run_bootstrap_init_admin(
    tmp_path: Path,
    *,
    mode: str = "offline",
    env_overrides: dict[str, str] | None = None,
    base_database_url: str | None = None,
    redis_url: str | None = None,
    spawn_server: bool = False,
    serve_frontend: bool = False,
) -> Iterator[InitAdminResult]:
    """Execute `avelis.bootstrap init-admin` in an isolated DB/Redis runtime and optionally spawn an HTTP server."""
    from avelis import bootstrap, config
    from avelis.api.app import create_app

    env_map: dict[str, str] = {
        "AVELIS_SECRET": "init-admin-test-secret-0123456789",
        "AVELIS_ENV_FILE": str(tmp_path / "nonexistent.env"),
    }
    if serve_frontend and (DEFAULT_FRONTEND_DIST / "index.html").is_file():
        env_map["AVELIS_FRONTEND_DIR"] = str(DEFAULT_FRONTEND_DIST)

    db_handle: SqliteDatabase | PgDatabase
    redis_store: InMemoryRedis | redis.Redis | None = None
    if mode == "live_pg":
        assert base_database_url and redis_url
        db_handle = create_pg_database(base_database_url, redis_url, seed=False)
        env_map["AVELIS_DATABASE_URL"] = db_handle.database_url
        env_map["AVELIS_REDIS_URL"] = db_handle.redis_url
    else:
        db_handle = create_sqlite_database(tmp_path / "init_admin.sqlite", seed=False)
        redis_store = InMemoryRedis()
        env_map["AVELIS_DATABASE_URL"] = "postgresql+psycopg://avelis:offline@127.0.0.1:15432/avelis"
        env_map["AVELIS_REDIS_URL"] = "redis://127.0.0.1:16379/0"

    if env_overrides:
        env_map.update(env_overrides)

    with contextlib.ExitStack() as stack:
        stack.callback(db_handle.dispose)
        settings = config.build_settings(env_map)
        stack.enter_context(
            patch_avelis_runtime(
                lambda: settings,
                session_factory_fn=(lambda: db_handle.factory) if mode == "offline" else None,
                engine_fn=(lambda: db_handle.engine) if mode == "offline" else None,
                redis_client_fn=(lambda: redis_store) if redis_store is not None else None,
                extra_env=env_overrides,
            )
        )

        captured_logs: list[str] = []
        bootstrap_logger = logging.getLogger("avelis.bootstrap")
        prev_level = bootstrap_logger.level

        class _CaptureHandler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                captured_logs.append(record.getMessage())

        handler = _CaptureHandler()
        handler.setLevel(logging.INFO)
        bootstrap_logger.addHandler(handler)
        if prev_level == logging.NOTSET or prev_level > logging.INFO:
            bootstrap_logger.setLevel(logging.INFO)

        def _restore_logger() -> None:
            bootstrap_logger.removeHandler(handler)
            bootstrap_logger.setLevel(prev_level)

        stack.callback(_restore_logger)

        out_buf = _ReconfigurableStringIO()
        err_buf = _ReconfigurableStringIO()
        exit_code = 0
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            try:
                bootstrap.main(["init-admin"])
            except SystemExit as exc:
                if exc.code is None:
                    exit_code = 0
                elif isinstance(exc.code, int):
                    exit_code = exc.code
                else:
                    exit_code = 1
                    err_buf.write(f"{exc.code}\n")

        server_handle: ServerHandle | None = None
        if spawn_server and exit_code == 0:

            def _app_factory(bound_url: str):
                nonlocal settings
                if not settings.public_url:
                    settings = replace(settings, public_url=bound_url)
                return create_app(settings=settings)

            base_url, app = stack.enter_context(tcp_server(_app_factory))
            server_handle = ServerHandle(
                base_url=base_url,
                mode=mode,
                seeded_users={},
                default_domain_id="",
                redis_store=redis_store,
                db_handle=db_handle,
                settings=settings,
                app=app,
            )

        yield InitAdminResult(
            exit_code=exit_code,
            stdout=out_buf.getvalue(),
            stderr=err_buf.getvalue(),
            logs=captured_logs,
            server=server_handle,
        )
