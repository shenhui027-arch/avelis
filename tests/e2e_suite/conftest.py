"""Tri-mode E2E pytest fixtures for Avelis (external / live_pg / offline)."""

from __future__ import annotations

import importlib.util
import os
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import pytest
from helpers.client import AvelisClient
from helpers.frontend import DOCS_DIR, FRONTEND_DIR, REPO_ROOT, run_node, run_pnpm, run_vite_ssr
from helpers.pg_db import migrated_template, probe_live_pg_and_redis
from helpers.query_stub import PgQueryStub, start_pg_query_stub
from helpers.server import InitAdminResult, ServerHandle, run_bootstrap_init_admin, spawn_isolated_server
from helpers.sqlite_db import DEFAULT_ADMIN_PASSWORD, DEFAULT_ANALYST_PASSWORD, DEFAULT_STEWARD_PASSWORD


def _detect_mode() -> tuple[str, str | None, str | None]:
    external_url = os.environ.get("AVELIS_E2E_BASE_URL", "").strip()
    if external_url:
        return "external", None, None
    forced = os.environ.get("AVELIS_E2E_MODE", "").strip().lower()
    if forced in ("", "offline"):
        return "offline", None, None
    ok, db_url, redis_url = probe_live_pg_and_redis()
    if forced in ("pg", "live_pg"):
        if not ok:
            raise RuntimeError("AVELIS_E2E_MODE=pg requested, but PostgreSQL or Redis is unreachable")
        return "live_pg", db_url, redis_url
    raise ValueError(f"Unknown AVELIS_E2E_MODE {forced!r}")


@pytest.fixture(scope="session")
def e2e_mode() -> Iterator[str]:
    mode, db_url, _ = _detect_mode()
    if mode == "live_pg":
        assert db_url is not None
        with migrated_template(db_url):
            yield mode
    else:
        yield mode


@pytest.fixture(scope="module")
def e2e_server(tmp_path_factory: pytest.TempPathFactory, e2e_mode: str) -> Iterator[ServerHandle]:
    """Module-isolated Avelis HTTP server across external / live_pg / offline modes."""
    if e2e_mode == "external":
        base_url = os.environ["AVELIS_E2E_BASE_URL"].strip().rstrip("/")
        admin_user = os.environ.get("AVELIS_E2E_ADMIN_USER", "admin")
        admin_pass = os.environ.get("AVELIS_E2E_ADMIN_PASSWORD", DEFAULT_ADMIN_PASSWORD)
        steward_user = os.environ.get("AVELIS_E2E_STEWARD_USER", "steward_e2e")
        steward_pass = os.environ.get("AVELIS_E2E_STEWARD_PASSWORD", DEFAULT_STEWARD_PASSWORD)
        analyst_user = os.environ.get("AVELIS_E2E_ANALYST_USER", "analyst_e2e")
        analyst_pass = os.environ.get("AVELIS_E2E_ANALYST_PASSWORD", DEFAULT_ANALYST_PASSWORD)
        yield ServerHandle(
            base_url=base_url,
            mode="external",
            seeded_users={
                "admin": {"id": "", "username": admin_user, "password": admin_pass, "role": "admin"},
                "steward": {"id": "", "username": steward_user, "password": steward_pass, "role": "steward"},
                "analyst": {"id": "", "username": analyst_user, "password": analyst_pass, "role": "analyst"},
            },
            default_domain_id=os.environ.get("AVELIS_E2E_DOMAIN_ID", ""),
        )
        return

    _, db_url, redis_url = _detect_mode()
    mod_dir = tmp_path_factory.mktemp("e2e_server")
    with spawn_isolated_server(
        mod_dir,
        mode=e2e_mode,
        base_database_url=db_url,
        redis_url=redis_url,
    ) as handle:
        yield handle


@pytest.fixture
def base_url(e2e_server: ServerHandle) -> str:
    return e2e_server.base_url


@pytest.fixture
def seeded_users(e2e_server: ServerHandle) -> dict[str, dict[str, str]]:
    return e2e_server.seeded_users


@pytest.fixture
def http_client(base_url: str) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=base_url, timeout=15.0, trust_env=False, follow_redirects=False) as client:
        yield client


@pytest.fixture
def api_as(base_url: str) -> Iterator[Callable[..., AvelisClient]]:
    opened: list[AvelisClient] = []

    def _factory(
        username: str,
        password: str,
        *,
        cookie_only: bool = False,
        remember_me: bool | None = None,
        expect_success: bool = True,
    ) -> AvelisClient:
        client = AvelisClient(base_url, cookie_only=cookie_only)
        opened.append(client)
        resp = client.login(username, password, remember_me=remember_me)
        if expect_success:
            assert resp.status_code == 200, f"Login failed for {username}: {resp.status_code} {resp.text}"
        return client

    yield _factory
    for client in opened:
        client.close()


@pytest.fixture
def admin_client(api_as: Callable[..., AvelisClient], seeded_users: dict[str, dict[str, str]]) -> AvelisClient:
    u = seeded_users["admin"]
    return api_as(u["username"], u["password"])


@pytest.fixture
def steward_client(api_as: Callable[..., AvelisClient], seeded_users: dict[str, dict[str, str]]) -> AvelisClient:
    u = seeded_users["steward"]
    return api_as(u["username"], u["password"])


@pytest.fixture
def analyst_client(api_as: Callable[..., AvelisClient], seeded_users: dict[str, dict[str, str]]) -> AvelisClient:
    u = seeded_users["analyst"]
    return api_as(u["username"], u["password"])


@pytest.fixture
def temp_app_factory(tmp_path_factory: pytest.TempPathFactory, e2e_mode: str):
    """Spawn an isolated server with custom env/settings overrides (prod mode, OIDC, Forward Auth, white-label)."""
    if e2e_mode == "external":
        pytest.skip("temp_app_factory requires local in-process server (not external URL mode)")

    _, db_url, redis_url = _detect_mode()

    @contextmanager
    def _spawn(
        *,
        env_overrides: dict[str, str] | None = None,
        settings_overrides: dict[str, Any] | None = None,
        serve_frontend: bool = True,
    ) -> Iterator[ServerHandle]:
        run_dir = tmp_path_factory.mktemp(f"isolated_{uuid.uuid4().hex[:8]}")
        with spawn_isolated_server(
            run_dir,
            mode=e2e_mode,
            env_overrides=env_overrides,
            settings_overrides=settings_overrides,
            base_database_url=db_url,
            redis_url=redis_url,
            serve_frontend=serve_frontend,
        ) as handle:
            yield handle

    return _spawn


@pytest.fixture
def init_admin_runner(tmp_path_factory: pytest.TempPathFactory, e2e_mode: str):
    """Run `avelis.bootstrap init-admin` in an isolated unseeded DB (offline or live_pg)."""
    if e2e_mode == "external":
        pytest.skip("init_admin_runner requires local DB/server (not external URL mode)")

    _, db_url, redis_url = _detect_mode()

    @contextmanager
    def _run(
        *,
        env_overrides: dict[str, str] | None = None,
        spawn_server: bool = False,
        serve_frontend: bool = False,
    ) -> Iterator[InitAdminResult]:
        run_dir = tmp_path_factory.mktemp(f"init_admin_{uuid.uuid4().hex[:8]}")
        with run_bootstrap_init_admin(
            run_dir,
            mode=e2e_mode,
            env_overrides=env_overrides,
            base_database_url=db_url,
            redis_url=redis_url,
            spawn_server=spawn_server,
            serve_frontend=serve_frontend,
        ) as result:
            yield result

    return _run


@pytest.fixture(scope="module")
def pg_query_stub() -> Iterator[PgQueryStub]:
    with start_pg_query_stub() as stub:
        yield stub


@pytest.fixture(scope="session")
def frontend_runner():
    """Access frontend paths and pnpm/node/Vite-SSR runners."""

    class _FrontendRunner:
        repo_root = REPO_ROOT
        frontend_dir = FRONTEND_DIR
        docs_dir = DOCS_DIR

        @staticmethod
        def pnpm(*args: str, timeout: int = 120):
            return run_pnpm(*args, timeout=timeout)

        @staticmethod
        def node(script_rel: str, *args: str, timeout: int = 60):
            return run_node(script_rel, *args, timeout=timeout)

        @staticmethod
        def ssr(script_body: str, *, lang: str = "zh-CN", timeout: int = 60):
            return run_vite_ssr(script_body, lang=lang, timeout=timeout)

    return _FrontendRunner()


@pytest.fixture
def browser_page():
    """Optional Playwright browser page; skips cleanly if playwright Python package is unavailable."""
    if importlib.util.find_spec("playwright") is None:
        pytest.skip("playwright Python package is not installed")

    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = None
        launch_errors: list[str] = []
        for kwargs in (
            {"headless": True},
            {"headless": True, "channel": "msedge"},
            {"headless": True, "channel": "chrome"},
        ):
            try:
                browser = pw.chromium.launch(**kwargs)
                break
            except Exception as exc:  # noqa: BLE001
                launch_errors.append(f"{kwargs}: {exc}")
        if browser is None:
            pytest.skip(f"No usable Chromium/Edge/Chrome browser for Playwright: {'; '.join(launch_errors)}")
        context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
        page = context.new_page()
        page.set_default_timeout(30_000)
        errors = []
        page.on("pageerror", lambda error: errors.append(type(error).__name__))
        try:
            yield page
            assert not errors, f"Unhandled browser exceptions: {errors}"
        finally:
            context.close()
            browser.close()


@pytest.fixture(autouse=True)
def _skip_live_pg_in_offline(request: pytest.FixtureRequest, e2e_mode: str) -> None:
    if request.node.get_closest_marker("live_pg") and e2e_mode == "offline":
        pytest.skip("Test requires live PostgreSQL + Valkey (@pytest.mark.live_pg)")


@pytest.fixture(scope="session")
def offline_scores(tmp_path_factory):
    from helpers.gates import replay_and_rescore

    return replay_and_rescore(tmp_path_factory.mktemp("scored_replay"))


@pytest.fixture
def governed_source(e2e_server, steward_client, admin_client, analyst_client):
    from helpers.governed import published_source, source_database

    with source_database(e2e_server) as payload:
        yield published_source(e2e_server, steward_client, admin_client, analyst_client, payload)


@pytest.fixture
def analysis_ready(admin_client):
    from helpers.model import analysis_model

    with analysis_model(admin_client) as model:
        yield model
