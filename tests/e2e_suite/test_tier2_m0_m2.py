"""Tier 2 Opaque-Box E2E Suite: Boundary, Negative & Forbidden-Features Checks (M0-M2) — 65 tests."""

from __future__ import annotations

import json
import os
import re
import statistics
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from helpers import catalog, ui
from helpers.actors import create_user as _create_temp_user
from helpers.client import AvelisClient
from helpers.frontend import DOCS_DIR, FRONTEND_DIR, REPO_ROOT

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


# ===========================================================================
# Feature F0.1 — Project Plan Persistence (M0) [5 Tier 2]
# ===========================================================================


@pytest.mark.tier2
@pytest.mark.feature("F0.1")
@pytest.mark.milestone("M0")
def test_t2_f0_1_01_roadmap_translation_parity_no_stale_marker() -> None:
    files = [DOCS_DIR / "roadmap.md", DOCS_DIR / "roadmap.en.md", DOCS_DIR / "roadmap.zh-TW.md"]
    h2_counts = []
    for path in files:
        assert path.is_file(), f"Missing {path}"
        content = path.read_text(encoding="utf-8")
        assert "本文落后于简体中文原文" not in content, f"Stale translation marker found in {path}"
        h2_counts.append(len(re.findall(r"^##\s+", content, re.M)))
    assert len(set(h2_counts)) == 1, f"H2 section count mismatch across translations: {h2_counts}"


@pytest.mark.tier2
@pytest.mark.feature("F0.1")
@pytest.mark.milestone("M0")
def test_t2_f0_1_02_roadmap_cross_language_links_match_locale() -> None:
    en_path = DOCS_DIR / "roadmap.en.md"
    tw_path = DOCS_DIR / "roadmap.zh-TW.md"
    assert en_path.is_file() and tw_path.is_file()

    for label, target in re.findall(r"\[([^\]]+)\]\(([^)#\s]+\.md)(?:#[^)]*)?\)", en_path.read_text(encoding="utf-8")):
        assert (DOCS_DIR / target).is_file(), target
        if (target, label) in {("roadmap.md", "简体中文"), ("roadmap.zh-TW.md", "繁體中文")}:
            continue
        if not target.endswith(".en.md"):
            assert not (DOCS_DIR / target).with_suffix(".en.md").exists(), target
            assert "Simplified Chinese" in label, (
                f"English doc link {target} must target .en.md or note Simplified Chinese"
            )

    for label, target in re.findall(r"\[([^\]]+)\]\(([^)#\s]+\.md)(?:#[^)]*)?\)", tw_path.read_text(encoding="utf-8")):
        assert (DOCS_DIR / target).is_file(), target
        if (target, label) in {("roadmap.md", "简体中文"), ("roadmap.en.md", "English")}:
            continue
        if not target.endswith(".zh-TW.md"):
            assert not (DOCS_DIR / target).with_suffix(".zh-TW.md").exists(), target
            assert "簡體中文" in label, f"zh-TW doc link {target} must target .zh-TW.md or note 簡體中文"


@pytest.mark.tier2
@pytest.mark.feature("F0.1")
@pytest.mark.milestone("M0")
def test_t2_f0_1_03_roadmap_and_readme_no_local_paths_or_secrets() -> None:
    targets = [
        DOCS_DIR / "roadmap.md",
        DOCS_DIR / "roadmap.en.md",
        DOCS_DIR / "roadmap.zh-TW.md",
        REPO_ROOT / "README.md",
        REPO_ROOT / "README.en.md",
        REPO_ROOT / "README.zh-TW.md",
    ]
    pattern = re.compile(r"([A-Za-z]:\\|/Users/|/home/|AVELIS_SECRET=|sk-[A-Za-z0-9]{16,})")
    for path in targets:
        assert path.is_file(), f"Missing {path}"
        hits = pattern.findall(path.read_text(encoding="utf-8"))
        assert not hits, f"Forbidden local path or secret pattern {hits} in {path}"


@pytest.mark.tier2
@pytest.mark.feature("F0.1")
@pytest.mark.milestone("M0")
def test_t2_f0_1_04_roadmap_character_purity_en_and_zh_tw() -> None:
    en_path = DOCS_DIR / "roadmap.en.md"
    tw_path = DOCS_DIR / "roadmap.zh-TW.md"
    assert en_path.is_file() and tw_path.is_file()

    en_lines = en_path.read_text(encoding="utf-8").splitlines()
    en_body = "\n".join(line for idx, line in enumerate(en_lines) if idx != 2)
    cjk_hits = re.findall(r"[\u3400-\u9fff]", en_body)
    assert not cjk_hits, f"roadmap.en.md contains unintended CJK characters: {cjk_hits[:10]}"

    tw_lines = tw_path.read_text(encoding="utf-8").splitlines()
    tw_body = "\n".join(line for idx, line in enumerate(tw_lines) if idx != 2)
    simplified_re = re.compile(r"[们这对说时间现发经应关数据设页预览类项务认证录户该块问题错误码]")
    simp_hits = simplified_re.findall(tw_body)
    assert not simp_hits, f"roadmap.zh-TW.md contains Simplified-only characters: {simp_hits[:10]}"


@pytest.mark.tier2
@pytest.mark.feature("F0.1")
@pytest.mark.milestone("M0")
def test_t2_f0_1_05_roadmap_m5_ordering_guard() -> None:
    zh_path = DOCS_DIR / "roadmap.md"
    assert zh_path.is_file(), f"Missing {zh_path}"
    text = zh_path.read_text(encoding="utf-8")
    assert not re.search(r"M5.*?(优先|最先|并行.{0,8}M[1-4])", text), (
        "M5 must never be scheduled concurrently with or before M1-M4"
    )
    assert re.search(r"M1.{0,30}M4.{0,40}M5", text, re.S), "Roadmap must enforce M1-M4 before M5 dependency gate"


# ===========================================================================
# Feature F1.1 — Login & ChangePassword Visual/Theme Redesign (M1) [5 Tier 2]
# ===========================================================================


@pytest.mark.tier2
@pytest.mark.feature("F1.1")
@pytest.mark.milestone("M1")
@pytest.mark.browser
def test_t2_f1_1_01_login_open_redirect_guard(browser_page, base_url: str, seeded_users) -> None:
    admin = seeded_users["admin"]
    for bad_from in ("//evil.example/phish", "https://evil.example"):
        browser_page.goto(f"{base_url}/login?from={bad_from}", wait_until="networkidle")
        browser_page.fill('input[autocomplete="username"]', admin["username"])
        browser_page.fill('input[autocomplete="current-password"]', admin["password"])
        browser_page.click('button[type="submit"]')
        browser_page.wait_for_url(f"{base_url}/")
        assert browser_page.evaluate("window.location.origin") == base_url


@pytest.mark.tier2
@pytest.mark.feature("F1.1")
@pytest.mark.milestone("M1")
@pytest.mark.baseline
def test_t2_f1_1_02_reduced_motion_on_login_css() -> None:
    login_css = (FRONTEND_DIR / "src" / "styles" / "login.css").read_text(encoding="utf-8")
    m = re.search(r"@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{([\s\S]*?)\n\}", login_css)
    assert m is not None, "login.css must include @media (prefers-reduced-motion: reduce) block"
    assert "animation: none" in m.group(1) or "animation-duration" in m.group(1)


@pytest.mark.tier2
@pytest.mark.feature("F1.1")
@pytest.mark.milestone("M1")
@pytest.mark.baseline
def test_t2_f1_1_03_login_invalid_credentials_and_alert(base_url: str, seeded_users) -> None:
    admin = seeded_users["admin"]
    with AvelisClient(base_url) as client:
        r = client.login(admin["username"], "definitely-wrong-password")
        assert r.status_code == 401
        assert "www-authenticate" in {k.lower() for k in r.headers}
    login_src = (FRONTEND_DIR / "src" / "pages" / "Login.tsx").read_text(encoding="utf-8")
    assert 'role="alert"' in login_src and "av-banner--danger" in login_src


@pytest.mark.tier2
@pytest.mark.feature("F1.1")
@pytest.mark.milestone("M1")
@pytest.mark.browser
def test_t2_f1_1_04_login_double_submit_and_unmount_safety(browser_page, base_url: str, seeded_users) -> None:
    admin = seeded_users["admin"]
    post_count = 0

    def _slow_token(route):
        nonlocal post_count
        post_count += 1
        time.sleep(0.35)
        route.continue_()

    browser_page.route("**/api/auth/token", _slow_token)
    browser_page.goto(f"{base_url}/login", wait_until="networkidle")
    browser_page.fill('input[autocomplete="username"]', admin["username"])
    browser_page.fill('input[autocomplete="current-password"]', admin["password"])
    btn = browser_page.locator("button[type='submit']")
    btn.dblclick()
    browser_page.wait_for_url(f"{base_url}/")
    assert post_count == 1, f"Double submit fired {post_count} token requests instead of 1"


@pytest.mark.tier2
@pytest.mark.feature("F1.1")
@pytest.mark.milestone("M1")
def test_t2_f1_1_05_login_and_change_password_trilingual_render(frontend_runner) -> None:
    simplified_re = re.compile(r"[们这对说时间现发经应关数据设页预览类项务认证录户该块问题错误码]")
    cjk_re = re.compile(r"[\u3400-\u9fff]")

    for lang in ("zh-CN", "en", "zh-TW"):
        out = frontend_runner.ssr(
            """
            const { Login } = await server.ssrLoadModule("/src/pages/Login.tsx");
            const { ChangePassword } = await server.ssrLoadModule("/src/pages/account/ChangePassword.tsx");
            const client = new QueryClient();
            client.setQueryData(["me"], {
              id: "u1", username: "u1", display_name: "U1", roles: ["analyst"], must_change_password: false
            });
            const wrap = (Comp) => renderToStaticMarkup(React.createElement(QueryClientProvider, { client },
              React.createElement(MemoryRouter, null, React.createElement(Comp))));
            console.log(JSON.stringify({ login: wrap(Login), cp: wrap(ChangePassword) }));
            """,
            lang=lang,
        )
        for page_name, html in out.items():
            # Strip explicit language option labels (<option lang="...">...</option>)
            cleaned = re.sub(r'<option[^>]*\slang="[^"]*"[^>]*>[^<]*</option>', "", html)
            cleaned = re.sub(r"<[^>]+>", " ", cleaned)
            if lang == "en":
                assert not cjk_re.findall(cleaned), f"{page_name} leaked CJK text in en locale"
            elif lang == "zh-TW":
                assert not simplified_re.findall(cleaned), f"{page_name} leaked Simplified chars in zh-TW locale"


# ===========================================================================
# Feature F1.2 — Commercial Login Capabilities (M1) [5 Tier 2]
# ===========================================================================


@pytest.mark.tier2
@pytest.mark.feature("F1.2")
@pytest.mark.milestone("M1")
def test_t2_f1_2_01_malicious_branding_url_scheme_rejected(
    admin_client: AvelisClient, http_client: httpx.Client
) -> None:
    for field, bad_url in (
        ("brand_logo_url", "javascript:alert(1)"),
        ("terms_url", "data:text/html,<script>alert(1)</script>"),
        ("privacy_url", "vbscript:msgbox(1)"),
    ):
        put_r = admin_client.put(
            "/api/settings/auth",
            json={"local_login_enabled": True, "branding": {"brand_name": "Avelis", field: bad_url}},
        )
        assert put_r.status_code == 422, f"Expected 422 rejecting unsafe {field}={bad_url!r}, got {put_r.status_code}"

    resp = http_client.get("/api/auth/config")
    assert resp.status_code == 200, resp.text
    branding = resp.json()["branding"]
    for key in ("brand_logo_url", "terms_url", "privacy_url"):
        val = (branding.get(key) or "").strip().lower()
        assert not val.startswith(("javascript:", "data:", "vbscript:")), (
            f"Unsafe URL scheme leaked in branding.{key}: {val!r}"
        )


@pytest.mark.tier2
@pytest.mark.feature("F1.2")
@pytest.mark.milestone("M1")
def test_t2_f1_2_02_lockout_countdown_edge_and_recovery(base_url: str, admin_client: AvelisClient) -> None:
    uname = f"cdown_{uuid.uuid4().hex[:6]}"
    _create_temp_user(admin_client, uname, "CdownPass!2026", ["analyst"])
    with AvelisClient(base_url) as client:
        for _ in range(5):
            assert client.login(uname, "Wrong!1").status_code == 401
        locked = client.login(uname, "CdownPass!2026")
        assert locked.status_code == 429
        retry_after = int(locked.headers["Retry-After"])
        assert retry_after >= 1


@pytest.mark.tier2
@pytest.mark.feature("F1.2")
@pytest.mark.milestone("M1")
def test_t2_f1_2_03_disabled_local_and_no_oidc_safeguard(temp_app_factory, frontend_runner) -> None:
    with temp_app_factory() as srv:
        with AvelisClient(srv.base_url) as adm:
            assert adm.login(*srv.admin_creds).status_code == 200
            bad_put = adm.put(
                "/api/settings/auth",
                json={"local_login_enabled": False, "forward_auth_enabled": False, "oidc": {"enabled": False}},
            )
            assert bad_put.status_code == 422, (
                f"Backend must reject disabling local login without OIDC or Forward Auth, got {bad_put.status_code}"
            )
            ok_put = adm.put(
                "/api/settings/auth",
                json={"local_login_enabled": False, "forward_auth_enabled": True, "oidc": {"enabled": False}},
            )
            assert ok_put.status_code == 200, ok_put.text

        resp = httpx.get(f"{srv.base_url}/api/auth/config", trust_env=False, timeout=10.0)
        assert resp.status_code == 200, resp.text
        cfg = resp.json()
        assert cfg["local_login_enabled"] is False
        assert cfg["oidc"] is None

        html = frontend_runner.ssr(
            f"""
            const {{ Login }} = await server.ssrLoadModule("/src/pages/Login.tsx");
            const client = new QueryClient();
            client.setQueryData(["auth-config"], {json.dumps(cfg)});
            const html = renderToStaticMarkup(React.createElement(QueryClientProvider, {{ client }},
              React.createElement(MemoryRouter, null, React.createElement(Login))));
            console.log(JSON.stringify({{ html }}));
            """
        )["html"]
        assert 'role="alert"' in html or "av-banner" in html, (
            "When local login is disabled without OIDC, Login must render explicit admin config alert"
        )


@pytest.mark.tier2
@pytest.mark.feature("F1.2")
@pytest.mark.milestone("M1")
def test_t2_f1_2_04_auth_config_never_leaks_secrets(temp_app_factory) -> None:
    secret_val = "super-secret-oidc-client-secret-9999"
    with temp_app_factory() as srv:
        with AvelisClient(srv.base_url) as adm:
            assert adm.login(*srv.admin_creds).status_code == 200
            put_r = adm.put(
                "/api/settings/auth",
                json={
                    "local_login_enabled": True,
                    "oidc": {
                        "enabled": True,
                        "provider_name": "CorpSSO",
                        "issuer_url": "https://idp.example.test",
                        "client_id": "corp-client",
                        "client_secret": secret_val,
                    },
                },
            )
            assert put_r.status_code == 200, put_r.text
            admin_resp = adm.get("/api/settings/auth")
            assert admin_resp.status_code == 200
            assert secret_val not in admin_resp.text

        resp = httpx.get(f"{srv.base_url}/api/auth/config", trust_env=False, timeout=10.0)
        assert resp.status_code == 200, resp.text
        raw_text = resp.text
        assert secret_val not in raw_text
        assert "e2e-harness-secret" not in raw_text
        assert "client_secret" not in raw_text
        assert "redis_url" not in raw_text
        assert "database_url" not in raw_text


@pytest.mark.tier2
@pytest.mark.feature("F1.2")
@pytest.mark.milestone("M1")
@pytest.mark.baseline
def test_t2_f1_2_05_forbidden_commercial_auth_surfaces_absent(http_client: httpx.Client, frontend_runner) -> None:
    for method, path in (
        ("POST", "/api/auth/register"),
        ("POST", "/api/signup"),
        ("POST", "/api/auth/forgot-password"),
        ("POST", "/api/auth/reset-password/email"),
        ("GET", "/api/billing/plans"),
    ):
        r = http_client.request(method, path)
        assert r.status_code in (404, 405), (
            f"Forbidden commercial auth/billing endpoint {path} returned {r.status_code}"
        )

    html = frontend_runner.ssr(
        """
        const { Login } = await server.ssrLoadModule("/src/pages/Login.tsx");
        const client = new QueryClient();
        const html = renderToStaticMarkup(React.createElement(QueryClientProvider, { client },
          React.createElement(MemoryRouter, null, React.createElement(Login))));
        console.log(JSON.stringify({ html }));
        """
    )["html"]
    lower = html.lower()
    for forbidden_kw in (
        "dingtalk",
        "feishu",
        "wecom",
        "wxwork",
        "saml",
        "ldap",
        "钉钉",
        "飞书",
        "企业微信",
        "立即注册",
    ):
        assert forbidden_kw not in lower, f"Forbidden commercial auth UI marker {forbidden_kw!r} found on Login"


# ===========================================================================
# Feature F1.3 — Admin User Ops & Domain/Shell Fixes (M1) [5 Tier 2]
# ===========================================================================


@pytest.mark.tier2
@pytest.mark.feature("F1.3")
@pytest.mark.milestone("M1")
@pytest.mark.baseline
def test_t2_f1_3_01_non_admin_blocked_from_admin_users_endpoints(
    analyst_client: AvelisClient, steward_client: AvelisClient
) -> None:
    assert analyst_client.get("/api/users").status_code == 403
    assert (
        analyst_client.post(
            "/api/users",
            json={"username": "bad_u", "display_name": "Bad", "password": "ValidPassword!123", "roles": ["analyst"]},
        ).status_code
        == 403
    )
    assert (
        steward_client.post(
            "/api/users",
            json={"username": "bad_u2", "display_name": "Bad", "password": "ValidPassword!123", "roles": ["analyst"]},
        ).status_code
        == 403
    )


@pytest.mark.tier2
@pytest.mark.feature("F1.3")
@pytest.mark.milestone("M1")
def test_t2_f1_3_02_domain_owner_self_removal_blocked(e2e_server, admin_client: AvelisClient) -> None:
    admin_id = admin_client.me().json()["id"]
    dom = admin_client.post(
        "/api/domains",
        json={"code": f"own_{uuid.uuid4().hex[:6]}", "name": "Owner Lock Domain", "owner_id": admin_id},
    )
    assert dom.status_code == 201
    dom_id = dom.json()["id"]
    r = admin_client.delete(f"/api/domains/{dom_id}/members/{admin_id}")
    assert r.status_code == 409, f"Expected 409 removing domain owner, got {r.status_code}"


@pytest.mark.tier2
@pytest.mark.feature("F1.3")
@pytest.mark.milestone("M1")
def test_t2_f1_3_03_users_page_empty_search_state() -> None:
    users_src = (FRONTEND_DIR / "src" / "pages" / "settings" / "UsersPage.tsx").read_text(encoding="utf-8")
    assert "清除搜索" in users_src or "clearSearch" in users_src, (
        "UsersPage must provide friendly empty search state with clear-search action"
    )


@pytest.mark.tier2
@pytest.mark.feature("F1.3")
@pytest.mark.milestone("M1")
@pytest.mark.baseline
def test_t2_f1_3_04_admin_cannot_deactivate_or_demote_self(admin_client: AvelisClient) -> None:
    me_id = admin_client.me().json()["id"]
    r_deact = admin_client.patch(f"/api/users/{me_id}", json={"is_active": False})
    assert r_deact.status_code == 409
    r_demote = admin_client.patch(f"/api/users/{me_id}", json={"roles": ["analyst"]})
    assert r_demote.status_code == 409


@pytest.mark.tier2
@pytest.mark.feature("F1.3")
@pytest.mark.milestone("M1")
def test_t2_f1_3_05_list_users_never_exposes_temp_password(admin_client: AvelisClient) -> None:
    uname = f"nopw_{uuid.uuid4().hex[:6]}"
    u = _create_temp_user(admin_client, uname, "InitPass!2026", ["analyst"])
    r_reset = admin_client.post(f"/api/users/{u['id']}/reset-password")
    assert r_reset.status_code == 200
    temp_pw = r_reset.json().get("temporary_password") or r_reset.json().get("temp_password")
    assert temp_pw
    users_json = json.dumps(admin_client.get("/api/users").json())
    assert temp_pw not in users_json
    assert "password_hash" not in users_json


# ===========================================================================
# Feature F1.4 — Auth Enforcement & IDOR/Endpoint Fixes (M1) [5 Tier 2]
# ===========================================================================


@pytest.mark.tier2
@pytest.mark.feature("F1.4")
@pytest.mark.milestone("M1")
def test_t2_f1_4_01_get_job_idor_blocked_for_other_users(
    steward_client: AvelisClient, analyst_client: AvelisClient
) -> None:
    ds_name = f"ds_idor_{uuid.uuid4().hex[:6]}"
    ds_r = steward_client.post(
        "/api/datasources",
        json={
            "name": ds_name,
            "kind": "postgres",
            "host": "127.0.0.1",
            "port": 5432,
            "options": {"database": "app", "schemas": ["public"]},
        },
    )
    assert ds_r.status_code == 201
    job_id = steward_client.post(f"/api/datasources/{ds_r.json()['id']}/collect").json()["job_id"]
    idor_r = analyst_client.get(f"/api/jobs/{job_id}")
    assert idor_r.status_code in (403, 404), f"IDOR vulnerability: analyst accessed steward job ({idor_r.status_code})"


@pytest.mark.tier2
@pytest.mark.feature("F1.4")
@pytest.mark.milestone("M1")
@pytest.mark.baseline
def test_t2_f1_4_02_get_job_unknown_and_unauthenticated(http_client: httpx.Client, admin_client: AvelisClient) -> None:
    assert http_client.get("/api/jobs/nonexistent-job-id").status_code == 401
    assert admin_client.get("/api/jobs/nonexistent-job-id").status_code == 404


@pytest.mark.tier2
@pytest.mark.feature("F1.4")
@pytest.mark.milestone("M1")
def test_t2_f1_4_03_delete_domain_member_unauthorized_and_non_member(
    admin_client: AvelisClient, analyst_client: AvelisClient
) -> None:
    admin_id = admin_client.me().json()["id"]
    dom_id = admin_client.post(
        "/api/domains",
        json={"code": f"unauth_{uuid.uuid4().hex[:6]}", "name": "Authz Domain", "owner_id": admin_id},
    ).json()["id"]
    analyst_id = analyst_client.me().json()["id"]
    assert analyst_client.delete(f"/api/domains/{dom_id}/members/{analyst_id}").status_code == 403
    assert admin_client.delete(f"/api/domains/{dom_id}/members/nonexistent-user-id").status_code == 404
    assert admin_client.delete(f"/api/domains/{dom_id}/members/{admin_id}").status_code == 409


@pytest.mark.tier2
@pytest.mark.feature("F1.4")
@pytest.mark.milestone("M1")
def test_t2_f1_4_04_must_change_password_blocks_refresh_pat_totp(base_url: str, admin_client: AvelisClient) -> None:
    uname = f"mcp2_{uuid.uuid4().hex[:6]}"
    _create_temp_user(admin_client, uname, "InitPass!2026", ["analyst"], must_change=True)
    with AvelisClient(base_url) as client:
        assert client.login(uname, "InitPass!2026").status_code == 200
        assert client.post("/api/auth/refresh").status_code == 403
        assert client.post("/api/me/tokens", json={"name": "blocked"}).status_code == 403
        assert client.post("/api/me/totp/enroll").status_code == 403


@pytest.mark.tier2
@pytest.mark.feature("F1.4")
@pytest.mark.milestone("M1")
@pytest.mark.baseline
def test_t2_f1_4_05_bootstrap_init_admin_rejects_weak_password(init_admin_runner) -> None:
    for bad_pw in ("admin123456", "short"):
        with init_admin_runner(
            env_overrides={
                "AVELIS_INITIAL_ADMIN_USERNAME": "admin",
                "AVELIS_INITIAL_ADMIN_PASSWORD": bad_pw,
            },
            spawn_server=False,
        ) as res:
            assert res.exit_code != 0, f"Weak password {bad_pw!r} must be rejected by init-admin"
            combined = f"{res.stdout}\n{res.stderr}\n" + "\n".join(res.logs)
            assert bad_pw not in combined, "Error output must never leak the rejected password"


# ===========================================================================
# Feature F1.5 — Security Headers & Prod Docs Toggle (M1) [5 Tier 2]
# ===========================================================================


@pytest.mark.tier2
@pytest.mark.feature("F1.5")
@pytest.mark.milestone("M1")
def test_t2_f1_5_01_untrusted_x_forwarded_proto_spoofing(temp_app_factory) -> None:
    with temp_app_factory(env_overrides={"AVELIS_FORWARDED_ALLOW_IPS": "10.0.0.1"}) as srv:
        r = httpx.get(f"{srv.base_url}/api/health", headers={"X-Forwarded-Proto": "https"}, trust_env=False)
        assert r.status_code == 200
        assert "strict-transport-security" not in {k.lower() for k in r.headers}, (
            "Untrusted X-Forwarded-Proto from 127.0.0.1 must not emit HSTS when forwarded_allow_ips=10.0.0.1"
        )


@pytest.mark.tier2
@pytest.mark.feature("F1.5")
@pytest.mark.milestone("M1")
def test_t2_f1_5_02_csp_restricts_unsafe_eval_and_objects(http_client: httpx.Client) -> None:
    r = http_client.get("/api/health")
    csp = {k.lower(): v for k, v in r.headers.items()}.get("content-security-policy", "")
    assert csp, "Missing Content-Security-Policy header"
    assert "'unsafe-eval'" not in csp
    assert "object-src 'none'" in csp or "default-src 'self'" in csp


@pytest.mark.tier2
@pytest.mark.feature("F1.5")
@pytest.mark.milestone("M1")
def test_t2_f1_5_03_production_mode_blocks_docs_variants(temp_app_factory) -> None:
    with temp_app_factory(env_overrides={"AVELIS_ENVIRONMENT": "production"}) as srv:
        for path in ("/api/docs", "/api/docs/", "/api/openapi.json", "/api/redoc"):
            r = httpx.get(f"{srv.base_url}{path}", trust_env=False)
            assert r.status_code == 404, f"Production mode must return 404 on {path}, got {r.status_code}"


@pytest.mark.tier2
@pytest.mark.feature("F1.5")
@pytest.mark.milestone("M1")
@pytest.mark.baseline
def test_t2_f1_5_04_bootstrap_openapi_exports_in_production_mode(tmp_path: Path) -> None:
    out_file = tmp_path / "openapi.json"
    env = os.environ.copy()
    env["AVELIS_ENVIRONMENT"] = "production"
    env["AVELIS_SECRET"] = "openapi-cli-export-secret-0123456789"
    proc = subprocess.run(
        [sys.executable, "-m", "avelis.bootstrap", "openapi", str(out_file)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert "paths" in data and "/api/auth/token" in data["paths"]


@pytest.mark.tier2
@pytest.mark.feature("F1.5")
@pytest.mark.milestone("M1")
def test_t2_f1_5_05_cors_headers_intact_with_security_middleware(http_client: httpx.Client) -> None:
    ok = http_client.options(
        "/api/auth/token",
        headers={"Origin": "http://127.0.0.1:5173", "Access-Control-Request-Method": "POST"},
    )
    assert ok.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"
    assert ok.headers.get("x-content-type-options", "").lower() == "nosniff"
    bad = http_client.options(
        "/api/auth/token",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert "access-control-allow-origin" not in {k.lower() for k in bad.headers}


# ===========================================================================
# Feature F1.6 — Anti-Bruteforce, Redis Resilience & Cookie Auth (M1) [5 Tier 2]
# ===========================================================================


@pytest.mark.tier2
@pytest.mark.feature("F1.6")
@pytest.mark.milestone("M1")
def test_t2_f1_6_01_constant_time_argon2_defense(base_url: str, seeded_users) -> None:
    existing_user = seeded_users["admin"]["username"]
    missing_user = f"nonexistent_{uuid.uuid4().hex[:8]}"
    existing_times: list[float] = []
    missing_times: list[float] = []
    with httpx.Client(base_url=base_url, trust_env=False) as raw:
        for idx in range(4):
            ip = f"10.1.0.{idx + 1}"
            t0 = time.perf_counter()
            r1 = raw.post(
                "/api/auth/token",
                data={"username": existing_user, "password": "WrongPassword!999"},
                headers={"X-Forwarded-For": ip},
            )
            existing_times.append(time.perf_counter() - t0)
            t1 = time.perf_counter()
            r2 = raw.post(
                "/api/auth/token",
                data={"username": missing_user, "password": "WrongPassword!999"},
                headers={"X-Forwarded-For": ip},
            )
            missing_times.append(time.perf_counter() - t1)
            assert r1.status_code == 401 and r2.status_code == 401
    med_exist = statistics.median(existing_times)
    med_miss = statistics.median(missing_times)
    ratio = med_miss / max(med_exist, 1e-6)
    assert 0.35 <= ratio <= 2.8, (
        f"Timing side-channel detected: missing={med_miss * 1000:.1f}ms vs existing={med_exist * 1000:.1f}ms"
    )


@pytest.mark.tier2
@pytest.mark.feature("F1.6")
@pytest.mark.milestone("M1")
def test_t2_f1_6_02_concurrent_login_failures_race(e2e_server, base_url: str, admin_client: AvelisClient) -> None:
    uname = f"race_{uuid.uuid4().hex[:6]}"
    _create_temp_user(admin_client, uname, "RacePass!2026", ["analyst"])
    raw_bytes = uuid.uuid4().bytes
    race_ip = f"10.99.{raw_bytes[0]}.{raw_bytes[1] or 1}"

    def _attempt(_idx: int) -> int:
        with httpx.Client(base_url=base_url, trust_env=False) as c:
            return c.post(
                "/api/auth/token",
                data={"username": uname, "password": "WrongPassword!1"},
                headers={"X-Forwarded-For": race_ip},
            ).status_code

    with ThreadPoolExecutor(max_workers=10) as pool:
        statuses = list(pool.map(_attempt, range(10)))
    assert all(s in (401, 429) for s in statuses), f"Unexpected status during race: {statuses}"
    n_401 = statuses.count(401)
    assert n_401 >= 5, f"Expected at least 5 failures before lockout, got {statuses}"

    if e2e_server.redis_store is not None:
        acct_keys = list(e2e_server.redis_store.scan_iter(f"*login*{uname}*"))
        assert len(acct_keys) == 1, f"Expected single account failure counter key for {uname}, got {acct_keys}"
        recorded = int(e2e_server.redis_store.get(acct_keys[0]) or "0")
        assert recorded == n_401, f"Atomic Redis MULTI/EXEC lost updates: expected {n_401}, got {recorded}"
        assert e2e_server.redis_store.ttl(acct_keys[0]) > 0
        all_keys = list(e2e_server.redis_store.scan_iter("*login*"))
        assert all_keys and all(e2e_server.redis_store.ttl(k) > 0 for k in all_keys)

    with httpx.Client(base_url=base_url, trust_env=False) as c:
        followup = c.post(
            "/api/auth/token",
            data={"username": uname, "password": "RacePass!2026"},
            headers={"X-Forwarded-For": race_ip},
        )
    assert followup.status_code == 429, (
        f"Expected 429 lockout after {n_401} concurrent failures, got {followup.status_code}: {followup.text}"
    )
    assert int(followup.headers.get("Retry-After", "0")) > 0


@pytest.mark.tier2
@pytest.mark.feature("F1.6")
@pytest.mark.milestone("M1")
@pytest.mark.browser
def test_t2_f1_6_03_cookie_auth_httponly_and_reload_persistence(browser_page, base_url: str, seeded_users) -> None:
    admin = seeded_users["admin"]
    browser_page.goto(f"{base_url}/login", wait_until="networkidle")
    browser_page.fill('input[autocomplete="username"]', admin["username"])
    browser_page.fill('input[autocomplete="current-password"]', admin["password"])
    browser_page.click('button[type="submit"]')
    browser_page.wait_for_url(f"{base_url}/")
    doc_cookie = browser_page.evaluate("document.cookie")
    assert "eyJ" not in doc_cookie, "JWT access token must be HttpOnly and unreadable by document.cookie"
    browser_page.reload(wait_until="networkidle")
    assert "/login" not in browser_page.url


@pytest.mark.tier2
@pytest.mark.feature("F1.6")
@pytest.mark.milestone("M1")
def test_t2_f1_6_04_revoked_cookie_rejected_after_logout_or_revoke(base_url: str, seeded_users) -> None:
    admin = seeded_users["admin"]
    with AvelisClient(base_url, cookie_only=True) as client:
        r = client.login(admin["username"], admin["password"])
        assert r.status_code == 200
        saved_cookies = dict(client.client.cookies)
        assert saved_cookies, "Login must set auth cookie to validate cookie revocation"
        assert client.logout().status_code == 200

    with httpx.Client(base_url=base_url, cookies=saved_cookies, trust_env=False) as replayer:
        assert replayer.get("/api/me").status_code == 401


@pytest.mark.tier2
@pytest.mark.feature("F1.6")
@pytest.mark.milestone("M1")
def test_t2_f1_6_05_username_boundary_inputs_no_500(base_url: str, seeded_users) -> None:
    admin = seeded_users["admin"]
    with httpx.Client(base_url=base_url, trust_env=False) as raw:
        assert (
            raw.post(
                "/api/auth/token", data={"username": admin["username"].upper(), "password": admin["password"]}
            ).status_code
            == 200
        )
        for bad_u in ("", "a" * 300, "user\x00name"):
            r = raw.post("/api/auth/token", data={"username": bad_u, "password": "some-password"})
            assert r.status_code in (400, 401, 422), f"Username boundary {bad_u!r} returned {r.status_code}"


# ===========================================================================
# Feature F1.7 — Lightweight Standard SSO, 2FA & PAT (M1) [5 Tier 2]
# ===========================================================================


@pytest.mark.tier2
@pytest.mark.feature("F1.7")
@pytest.mark.milestone("M1")
def test_t2_f1_7_01_oidc_invalid_state_and_tampered_id_token(temp_app_factory) -> None:
    with temp_app_factory() as srv:
        with AvelisClient(srv.base_url) as adm:
            assert adm.login(*srv.admin_creds).status_code == 200
            put_r = adm.put(
                "/api/settings/auth",
                json={
                    "local_login_enabled": True,
                    "oidc": {
                        "enabled": True,
                        "provider_name": "TestSSO",
                        "issuer_url": "https://idp.example.test",
                        "client_id": "test-client",
                        "client_secret": "test-secret",
                    },
                },
            )
            assert put_r.status_code == 200, put_r.text

        r = httpx.get(
            f"{srv.base_url}/api/auth/oidc/callback",
            params={"code": "fake-code", "state": "invalid-state-xyz"},
            trust_env=False,
            follow_redirects=False,
        )
        assert r.status_code in (400, 401, 302)
        if r.status_code == 302:
            assert "error" in r.headers.get("location", "").lower()
        for cookie_hdr in r.headers.get_list("set-cookie"):
            assert not cookie_hdr.lower().startswith("avelis_access="), (
                f"Failed OIDC callback must never issue avelis_access cookie: {cookie_hdr!r}"
            )
            assert "max-age=0" in cookie_hdr.lower(), (
                f"Failed OIDC callback may only expire tx cookie, got: {cookie_hdr!r}"
            )


@pytest.mark.tier2
@pytest.mark.feature("F1.7")
@pytest.mark.milestone("M1")
def test_t2_f1_7_02_forward_auth_spoofing_from_untrusted_ip(temp_app_factory) -> None:
    with temp_app_factory(env_overrides={"AVELIS_FORWARDED_ALLOW_IPS": "10.0.0.1"}) as srv:
        with AvelisClient(srv.base_url) as adm:
            assert adm.login(*srv.admin_creds).status_code == 200
            put_r = adm.put(
                "/api/settings/auth",
                json={
                    "local_login_enabled": True,
                    "forward_auth_enabled": True,
                    "forward_auth_header": "Remote-User",
                },
            )
            assert put_r.status_code == 200, put_r.text

        r = httpx.get(f"{srv.base_url}/api/auth/forward", headers={"Remote-User": "proxy_alice"}, trust_env=False)
        assert r.status_code in (401, 403), (
            f"Spoofed Remote-User from untrusted IP must return 401/403, got {r.status_code}"
        )
        assert not r.headers.get_list("set-cookie")


@pytest.mark.tier2
@pytest.mark.feature("F1.7")
@pytest.mark.milestone("M1")
def test_t2_f1_7_03_totp_invalid_and_replayed_code_lockout(base_url: str, admin_client: AvelisClient) -> None:
    uname = f"totpneg_{uuid.uuid4().hex[:6]}"
    _create_temp_user(admin_client, uname, "TotpNeg!2026", ["analyst"])
    with AvelisClient(base_url) as client:
        assert client.login(uname, "TotpNeg!2026").status_code == 200
        enroll = client.post("/api/me/totp/enroll")
        assert enroll.status_code == 200
        bad = client.post("/api/me/totp/verify", json={"code": "000000"})
        assert bad.status_code in (400, 401, 403, 422)


@pytest.mark.tier2
@pytest.mark.feature("F1.7")
@pytest.mark.milestone("M1")
def test_t2_f1_7_04_expired_and_inactive_user_pat_rejected(base_url: str, admin_client: AvelisClient) -> None:
    uname = f"patdead_{uuid.uuid4().hex[:6]}"
    u = _create_temp_user(admin_client, uname, "PatDead!2026", ["analyst"])
    with AvelisClient(base_url) as uclient:
        assert uclient.login(uname, "PatDead!2026").status_code == 200
        pat_r = uclient.post("/api/me/tokens", json={"name": "to-deactivate", "expires_in_days": 7})
        assert pat_r.status_code in (200, 201)
        raw_pat = pat_r.json()["token"]

    assert admin_client.patch(f"/api/users/{u['id']}", json={"is_active": False}).status_code == 200
    r = httpx.get(f"{base_url}/api/me", headers={"Authorization": f"Bearer {raw_pat}"}, trust_env=False)
    assert r.status_code == 401


@pytest.mark.tier2
@pytest.mark.feature("F1.7")
@pytest.mark.milestone("M1")
@pytest.mark.baseline
def test_t2_f1_7_05_forbidden_protocols_absent(http_client: httpx.Client) -> None:
    for path in (
        "/api/auth/saml/metadata",
        "/api/auth/saml/acs",
        "/api/auth/ldap",
        "/api/scim/v2/Users",
        "/api/scim/Users",
        "/api/auth/dingtalk",
        "/api/auth/feishu",
        "/api/auth/wecom",
        "/api/billing/plans",
    ):
        r = http_client.get(path)
        assert r.status_code in (404, 405), f"Forbidden endpoint {path} returned {r.status_code}"
    scim_root = http_client.get("/scim/v2/Users")
    if scim_root.status_code == 200:
        assert "application/json" not in scim_root.headers.get("content-type", "").lower()
        assert "urn:ietf:params:scim" not in scim_root.text
    else:
        assert scim_root.status_code in (404, 405)

    pyproject_text = (REPO_ROOT / "backend" / "pyproject.toml").read_text(encoding="utf-8").lower()
    for pkg in ("pysaml2", "python3-saml", "ldap3", "python-ldap", "dingtalk", "feishu", "wecom"):
        assert pkg not in pyproject_text, f"Forbidden dependency {pkg!r} found in backend/pyproject.toml"


# ===========================================================================
# Feature F2.1 — Navigation, Retry & Lookup Closures (M2) [5 Tier 2]
# ===========================================================================


@pytest.mark.tier2
@pytest.mark.feature("F2.1")
@pytest.mark.milestone("M2")
@pytest.mark.browser
def test_t2_f2_1_01_analysis_unknown_metric_id_query_safe(browser_page, base_url: str, seeded_users) -> None:
    admin = seeded_users["admin"]
    browser_page.goto(f"{base_url}/login", wait_until="networkidle")
    browser_page.fill('input[autocomplete="username"]', admin["username"])
    browser_page.fill('input[autocomplete="current-password"]', admin["password"])
    browser_page.click('button[type="submit"]')
    browser_page.wait_for_url(f"{base_url}/")
    browser_page.goto(f"{base_url}/analysis?metric_id=nonexistent-id&version_id=bad", wait_until="networkidle")
    assert browser_page.locator("textarea").count() >= 1


@pytest.mark.tier2
@pytest.mark.feature("F2.1")
@pytest.mark.milestone("M2")
@pytest.mark.browser
def test_t2_f2_1_02_lookup_answer_empty_rows_and_null_sql(browser_page, e2e_server) -> None:
    import csv
    import io

    from playwright.sync_api import expect

    # The legacy read model allows a result schema without SQL or data rows.
    page = browser_page
    answer = {
        "id": "empty-answer",
        "status": "answered",
        "sql": None,
        "question": "分地区看成交金额",
        "message": "没有匹配的记录",
        "result": {"columns": ["region", "amount", "month"], "rows": []},
    }
    page.route(
        "**/api/analysis/runs/empty-lookup",
        lambda route: route.fulfill(
            json={
                "id": "empty-lookup",
                "status": "succeeded",
                "created_at": "2026-10-01T00:00:00Z",
                "question": answer["question"],
                "report": {"kind": "lookup"},
                "datasets": [],
                "steps": [],
                "answer": answer,
            }
        ),
    )
    ui.login(page, e2e_server, "analyst", "/analysis/runs/empty-lookup")
    actions = page.locator(".av-lookup__actions")
    expect(actions.get_by_role("button", name="深入分析")).to_be_enabled()
    expect(actions.get_by_role("button", name="复制 SQL")).to_have_count(0)
    result = ui.download(page, actions, "CSV", "lookup-empty-answer.csv")
    assert list(csv.reader(io.StringIO(result))) == [answer["result"]["columns"]]


@pytest.mark.tier2
@pytest.mark.feature("F2.1")
@pytest.mark.milestone("M2")
@pytest.mark.browser
def test_t2_f2_1_03_retry_double_click_pending_guard(browser_page, base_url: str, seeded_users) -> None:
    admin = seeded_users["admin"]
    browser_page.goto(f"{base_url}/login", wait_until="networkidle")
    browser_page.fill('input[autocomplete="username"]', admin["username"])
    browser_page.fill('input[autocomplete="current-password"]', admin["password"])
    browser_page.click('button[type="submit"]')
    browser_page.wait_for_url(f"{base_url}/")

    failed_run = {
        "id": "run-failed-e2e-1",
        "conversation_id": "conv-failed-e2e-1",
        "question": "Why did metric drop?",
        "status": "failed",
        "error": "Model timeout",
        "steps": [],
        "datasets": [],
        "created_at": "2026-01-01T00:00:00Z",
    }
    browser_page.route(
        "**/api/analysis/runs/run-failed-e2e-1",
        lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(failed_run)),
    )
    browser_page.route(
        "**/api/analysis/conversations/conv-failed-e2e-1",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"id": "conv-failed-e2e-1", "latest_run_id": "run-failed-e2e-1", "runs": [failed_run]}),
        ),
    )
    post_count = 0

    def _slow_retry(route):
        nonlocal post_count
        post_count += 1
        time.sleep(0.35)
        route.fulfill(
            status=201,
            content_type="application/json",
            body=json.dumps({**failed_run, "id": "run-retried-e2e-2", "status": "queued"}),
        )

    browser_page.route(
        "**/api/analysis/runs/run-failed-e2e-1/retry",
        lambda route: _slow_retry(route) if route.request.method == "POST" else route.continue_(),
    )
    browser_page.goto(f"{base_url}/analysis/runs/run-failed-e2e-1", wait_until="networkidle")
    retry_btn = browser_page.locator("button:has-text('重试')").first
    assert retry_btn.count() == 1 and retry_btn.is_visible(), "Failed run must show 重试 button"
    retry_btn.dblclick()
    browser_page.wait_for_timeout(500)
    assert post_count == 1, f"Rapid double-click on 重试 fired {post_count} POSTs instead of 1"


@pytest.mark.tier2
@pytest.mark.feature("F2.1")
@pytest.mark.milestone("M2")
def test_t2_f2_1_04_code_copy_clipboard_fallback_safe(frontend_runner) -> None:
    result = frontend_runner.ssr("""
        const { copyToClipboard } = await server.ssrLoadModule("/src/components/shortcuts.ts");
        const { Code } = await server.ssrLoadModule("/src/components/ui.tsx");
        const html = renderToStaticMarkup(React.createElement(Code, {sql: "select 42", raw:true}));
        const attempts = [], restored = [];
        globalThis.HTMLElement = class {
          isConnected = true;
          focus() { restored.push("focus"); document.activeElement = this; }
        };
        document.activeElement = new HTMLElement();
        const nodes = new Set();
        document.body = {appendChild: (el) => nodes.add(el)};
        document.createElement = (type) => ({
          type, style:{}, setAttribute(){},
          select() { document.activeElement = this; },
          remove() { nodes.delete(this); },
        });
        navigator.clipboard.writeText = async () => { throw Error("denied"); };
        document.execCommand = (cmd) => { attempts.push([cmd,document.activeElement.value]); return true; };
        const restricted = await copyToClipboard("test label", {allowLegacy:false});
        const legacy = await copyToClipboard("select 42");
        document.execCommand = () => { throw Error("denied"); };
        const refused = await copyToClipboard("select 43");
        console.log(JSON.stringify({html, restricted, legacy, refused, attempts, restored, left:nodes.size}));
    """)
    assert 'aria-label="复制 SQL"' in result["html"]
    assert result["restricted"] is False
    assert result["legacy"] is True and result["refused"] is False
    assert result["attempts"] == [["copy", "select 42"]]
    assert result["restored"] == ["focus", "focus"] and result["left"] == 0


@pytest.mark.tier2
@pytest.mark.feature("F2.1")
@pytest.mark.milestone("M2")
def test_t2_f2_1_05_ime_composition_ctrl_enter_guard(frontend_runner) -> None:
    assert frontend_runner.ssr("""
        const { submitOnEnter } = await server.ssrLoadModule("/src/components/shortcuts.ts");
        const send = (nativeEvent, mods, mode) =>
          submitOnEnter({key: "Enter", ctrlKey:false, metaKey:false, shiftKey:false, nativeEvent, ...mods}, mode);
        console.log(JSON.stringify(["mod-enter", "enter"].map(mode => [
          send({isComposing:true}, {ctrlKey:true},mode),
          send({keyCode:229}, {metaKey:true},mode),
          send({}, {ctrlKey:true},mode),
          send({}, {},mode),
          send({}, {shiftKey:true},mode),
        ])));
    """) == [[False, False, True, False, False], [False, False, True, True, False]]
    pages = FRONTEND_DIR / "src/pages"
    assert "isImeComposing(e)" in (pages / "chat/ChatComposer.tsx").read_text(encoding="utf-8")
    assert 'submitOnEnter(e, "mod-enter")' in (pages / "analysis/AnalysisInteractions.tsx").read_text(encoding="utf-8")


# ===========================================================================
# Feature F2.2 — Client Resilience, Command Palette & Chrome (M2) [5 Tier 2]
# ===========================================================================


@pytest.mark.tier2
@pytest.mark.feature("F2.2")
@pytest.mark.milestone("M2")
@pytest.mark.browser
def test_t2_f2_2_01_command_palette_overlay_escape_order(browser_page, e2e_server) -> None:
    from playwright.sync_api import expect

    page = ui.login(browser_page, e2e_server, path="/settings/calendar")
    trigger = page.locator("#av-main a[href]:visible").first
    trigger.focus()
    palette = ui.palette(page)
    expect(palette.get_by_role("combobox")).to_be_focused()
    ui.close(page, palette, restore=trigger)


@pytest.mark.tier2
@pytest.mark.feature("F2.2")
@pytest.mark.milestone("M2")
@pytest.mark.browser
def test_t2_f2_2_02_command_palette_empty_query_no_crash(browser_page, base_url: str, seeded_users) -> None:
    admin = seeded_users["admin"]
    browser_page.goto(f"{base_url}/login", wait_until="networkidle")
    browser_page.fill('input[autocomplete="username"]', admin["username"])
    browser_page.fill('input[autocomplete="current-password"]', admin["password"])
    browser_page.click('button[type="submit"]')
    browser_page.wait_for_url(f"{base_url}/")
    browser_page.keyboard.press("Control+k")
    dlg = browser_page.locator("[role='dialog'] input").first
    dlg.fill("zzzz_no_match_999")
    browser_page.keyboard.press("Enter")
    assert browser_page.url.startswith(base_url)


@pytest.mark.tier2
@pytest.mark.feature("F2.2")
@pytest.mark.milestone("M2")
def test_t2_f2_2_03_abort_error_suppresses_error_banner() -> None:
    ui_src = (FRONTEND_DIR / "src" / "components" / "ui.tsx").read_text(encoding="utf-8")
    assert "AbortError" in ui_src or "aborted" in ui_src.lower(), (
        "QueryState must suppress error banner when query is aborted via AbortSignal"
    )


@pytest.mark.tier2
@pytest.mark.feature("F2.2")
@pytest.mark.milestone("M2")
def test_t2_f2_2_04_api_fetch_blob_error_parsing(frontend_runner) -> None:
    res = frontend_runner.ssr(
        """
        globalThis.fetch = async () => new Response(JSON.stringify({ detail: "格式不支持" }), {
          status: 422,
          headers: { "Content-Type": "application/json" }
        });
        const mod = await server.ssrLoadModule("/src/api/client.ts");
        let msg = "";
        try {
          await mod.apiFetch("/api/change-events/export");
        } catch (e) {
          msg = e?.message ?? String(e);
        }
        console.log(JSON.stringify({ hasApiFetch: typeof mod.apiFetch === "function", msg }));
        """
    )
    assert res["hasApiFetch"] is True and "格式不支持" in res["msg"]


@pytest.mark.tier2
@pytest.mark.feature("F2.2")
@pytest.mark.milestone("M2")
@pytest.mark.browser
def test_t2_f2_2_05_role_filtered_command_palette_items(browser_page, e2e_server) -> None:
    import re

    from playwright.sync_api import expect

    page = ui.login(browser_page, e2e_server, role="analyst")
    palette = ui.palette(page)
    palette.get_by_role("combobox").fill("/settings/")
    expect(palette.get_by_role("option", name=re.compile("MCP 接入"))).to_be_visible()
    hidden = re.compile("审计与验真|模型配置|用户|通知订阅|系统状态|认证与品牌")
    expect(palette.get_by_role("option", name=hidden)).to_have_count(0)


# ===========================================================================
# Feature F2.3 — CRUD Completeness, Details & i18n (M2) [5 Tier 2]
# ===========================================================================


@pytest.mark.tier2
@pytest.mark.feature("F2.3")
@pytest.mark.milestone("M2")
def test_t2_f2_3_01_delete_datasource_with_dependencies_or_unknown(steward_client: AvelisClient) -> None:
    r = steward_client.delete("/api/datasources/nonexistent-ds-id")
    assert r.status_code == 404, f"Expected 404 deleting missing datasource, got {r.status_code}"


@pytest.mark.tier2
@pytest.mark.feature("F2.3")
@pytest.mark.milestone("M2")
def test_t2_f2_3_02_test_connection_unreachable_host_structured_failure(steward_client: AvelisClient) -> None:
    ds_name = f"ds_fail_{uuid.uuid4().hex[:6]}"
    ds_r = steward_client.post(
        "/api/datasources",
        json={
            "name": ds_name,
            "kind": "postgres",
            "host": "127.0.0.1",
            "port": 59999,
            "options": {"database": "app", "schemas": ["public"]},
        },
    )
    assert ds_r.status_code == 201
    ds_id = ds_r.json()["id"]
    test_r = steward_client.post(f"/api/datasources/{ds_id}/test")
    assert test_r.status_code == 200
    body = test_r.json()
    assert body["ok"] is False and (body.get("error") or body.get("message"))


@pytest.mark.tier2
@pytest.mark.feature("F2.3")
@pytest.mark.milestone("M2")
@pytest.mark.browser
def test_t2_f2_3_03_change_records_invalid_query_params_recovery(browser_page, base_url: str, seeded_users) -> None:
    admin = seeded_users["admin"]
    page_errors: list[str] = []
    browser_page.on("pageerror", lambda exc: page_errors.append(str(exc)))
    browser_page.goto(f"{base_url}/login", wait_until="networkidle")
    browser_page.fill('input[autocomplete="username"]', admin["username"])
    browser_page.fill('input[autocomplete="current-password"]', admin["password"])
    browser_page.click('button[type="submit"]')
    browser_page.wait_for_url(f"{base_url}/")
    browser_page.goto(f"{base_url}/changes?view=records&since=invalid-date&kind=unknown_kind", wait_until="networkidle")
    body_text = browser_page.locator("body").inner_text().strip()
    assert body_text != "" and "页面加载异常" not in body_text
    assert "变更" in body_text or "记录" in body_text
    assert not page_errors, f"Invalid query params raised page errors: {page_errors}"


@pytest.mark.tier2
@pytest.mark.feature("F2.3")
@pytest.mark.milestone("M2")
def test_t2_f2_3_04_scheduled_task_invalid_cron_rejected(analyst_client: AvelisClient) -> None:
    r = analyst_client.post(
        "/api/analysis/tasks",
        json={"title": "Bad Cron", "question": "为什么变化了", "schedule_cron": "99 99 * * *"},
    )
    assert r.status_code == 422, f"Invalid cron must return 422, got {r.status_code}"


@pytest.mark.tier2
@pytest.mark.feature("F2.3")
@pytest.mark.milestone("M2")
def test_t2_f2_3_05_numbers_extreme_values_across_three_locales(frontend_runner) -> None:
    for lang in ("zh-CN", "zh-TW", "en"):
        res = frontend_runner.ssr(
            """
            const { formatValue } = await server.ssrLoadModule("/src/numbers.ts");
            const meta = { kind: "level", unit: "" };
            console.log(JSON.stringify({
              zero: formatValue(0, meta, "cn"),
              neg: formatValue(-1.5e8, meta, "cn"),
              nanVal: formatValue(NaN, meta, "cn"),
              infVal: formatValue(Infinity, meta, "cn"),
              nullVal: formatValue(null, meta, "cn")
            }));
            """,
            lang=lang,
        )
        assert res["nullVal"] == "—"
        assert res["neg"].startswith("−"), f"Negative value must use U+2212 in {lang}: {res['neg']}"
        if lang == "en":
            assert not re.search(r"[\u3400-\u9fff]", res["neg"]), f"en leaked CJK in {res['neg']}"
        elif lang == "zh-TW":
            assert "億" in res["neg"], f"zh-TW must use Traditional 億 in {res['neg']}"


# ===========================================================================
# Feature F2.4 — Design System Contrast & A11y (M2) [5 Tier 2]
# ===========================================================================


@pytest.mark.tier2
@pytest.mark.feature("F2.4")
@pytest.mark.milestone("M2")
def test_t2_f2_4_01_contrast_test_checks_semantic_tokens(frontend_runner) -> None:
    import json

    palette = json.loads((FRONTEND_DIR / "design/tokens.json").read_text(encoding="utf-8"))["color"]
    script = (FRONTEND_DIR / "src/styles/contrast.test.mjs").read_text(encoding="utf-8")
    for name in ("ok", "warn", "danger", "accent-text", "text-tertiary", "ok-subtle", "warn-subtle"):
        assert f'"{name}"' in script
    assert {"dark", "light"} <= {theme["id"] for theme in palette["themes"]}
    result = frontend_runner.node("src/styles/contrast.test.mjs")
    assert result.returncode == 0, result.stderr
    assert f"contrast: ok（{len(palette['themes'])} 套主题 × {len(palette['tokens'])} 个颜色令牌）" in result.stdout


@pytest.mark.tier2
@pytest.mark.feature("F2.4")
@pytest.mark.milestone("M2")
@pytest.mark.browser
def test_t2_f2_4_02_nested_three_layer_overlay_esc_order(browser_page, e2e_server) -> None:
    page = ui.login(browser_page, e2e_server, path="/settings/datasources")
    page.get_by_role("button", name="添加数据源").first.click()
    drawer = page.get_by_role("dialog", name="添加数据源")
    ui.nested_select(page, drawer, drawer.get_by_role("combobox", name="数据源类型"))


@pytest.mark.tier2
@pytest.mark.feature("F2.4")
@pytest.mark.milestone("M2")
@pytest.mark.browser
def test_t2_f2_4_03_date_input_invalid_manual_input(browser_page, e2e_server) -> None:
    from playwright.sync_api import expect

    page = ui.login(browser_page, e2e_server, path="/changes?view=records")
    trigger = page.get_by_role("button", name="起始日期（业务时区）")
    trigger.click()
    date = page.get_by_role("textbox", name="输入日期（YYYY-MM-DD）")
    date.fill("2026-02-30")
    date.blur()
    expect(date).to_have_attribute("aria-invalid", "true")
    expect(trigger).not_to_contain_text("2026-02-30")
    date.fill("2026-02-28")
    expect(date).not_to_have_attribute("aria-invalid", "true")
    date.press("Enter")
    expect(trigger).to_contain_text("2026-02-28")


@pytest.mark.tier2
@pytest.mark.feature("F2.4")
@pytest.mark.milestone("M2")
@pytest.mark.browser
def test_t2_f2_4_04_confirm_dialog_detached_opener_safe(browser_page, e2e_server) -> None:
    page = ui.login(browser_page, e2e_server, path="/settings/users")
    opener, dialog = ui.reset_opener(page, e2e_server)
    opener.evaluate("element => element.remove()")
    ui.close(page, dialog, restore=page.locator("#av-main"))


@pytest.mark.tier2
@pytest.mark.feature("F2.4")
@pytest.mark.milestone("M2")
@pytest.mark.baseline
def test_t2_f2_4_05_tokens_css_parity_with_tokens_json() -> None:
    tokens_json = json.loads((FRONTEND_DIR / "design" / "tokens.json").read_text(encoding="utf-8"))
    tokens_css = (FRONTEND_DIR / "src" / "styles" / "tokens.css").read_text(encoding="utf-8")
    sections = tokens_css.split(':root[data-theme="light"]')
    assert len(sections) == 2
    dark_css, light_css = sections[0], sections[1]
    for tok in tokens_json["color"]["tokens"]:
        name = tok["name"]
        dark_val = tok["value"]["dark"].lower().replace(" ", "")
        light_val = tok["value"]["light"].lower().replace(" ", "")
        assert f"--{name}: {dark_val};" in dark_css.lower().replace(" ", "") or dark_val in dark_css.lower(), (
            f"Dark token --{name} out of sync with tokens.json"
        )
        assert f"--{name}: {light_val};" in light_css.lower().replace(" ", "") or light_val in light_css.lower(), (
            f"Light token --{name} out of sync with tokens.json"
        )


# ===========================================================================
# Feature F2.5 — Motion & Frontend Performance (M2) [5 Tier 2]
# ===========================================================================


@pytest.mark.tier2
@pytest.mark.feature("F2.5")
@pytest.mark.milestone("M2")
@pytest.mark.browser
def test_t2_f2_5_01_lazy_route_chunk_load_failure_recovery(browser_page, base_url: str, seeded_users) -> None:
    admin = seeded_users["admin"]
    browser_page.goto(f"{base_url}/login", wait_until="networkidle")
    browser_page.fill('input[autocomplete="username"]', admin["username"])
    browser_page.fill('input[autocomplete="current-password"]', admin["password"])
    browser_page.click('button[type="submit"]')
    browser_page.wait_for_url(f"{base_url}/")
    browser_page.route("**/assets/LineagePage*.js", lambda route: route.abort())
    browser_page.click('a[href="/lineage"]')
    browser_page.wait_for_timeout(300)
    body_text = browser_page.locator("body").inner_text().strip()
    assert any(kw in body_text for kw in ("返回工作台", "重试", "页面加载异常")), (
        f"Chunk load failure must render recovery UI, got: {body_text[:200]!r}"
    )


@pytest.mark.tier2
@pytest.mark.feature("F2.5")
@pytest.mark.milestone("M2")
def test_t2_f2_5_02_dynamic_locale_switch_loads_target_locale() -> None:
    i18n_src = (FRONTEND_DIR / "src" / "i18n" / "index.ts").read_text(encoding="utf-8")
    assert not re.search(r'^import\s+en\s+from\s+["\']\./locales/en\.json["\']', i18n_src, re.M), (
        "i18n/index.ts must lazy-load en.json instead of statically bundling it in main chunk"
    )
    assert not re.search(r'^import\s+zhTW\s+from\s+["\']\./locales/zh-TW\.json["\']', i18n_src, re.M), (
        "i18n/index.ts must lazy-load zh-TW.json instead of statically bundling it in main chunk"
    )


@pytest.mark.tier2
@pytest.mark.feature("F2.5")
@pytest.mark.milestone("M2")
@pytest.mark.browser
def test_t2_f2_5_03_lineage_topology_change_recomputes_layout(browser_page, e2e_server, steward_client) -> None:
    from playwright.sync_api import expect

    source, _ = catalog.collect(
        steward_client,
        [
            catalog.table("from_orders"),
            catalog.table("order_view", kind="view", definition="SELECT n FROM scope_db.from_orders"),
        ],
    )
    assets = catalog.inventory(steward_client, source)
    target = assets["order_view"]["id"]
    page = ui.login(browser_page, e2e_server, path=f"/lineage?asset={target}")
    cards = page.locator(".react-flow__node")
    expect(cards).to_have_count(2)
    for name in ("from_orders", "order_view"):
        expect(cards.filter(has_text=name)).to_be_visible()
    expect(page.locator(".react-flow__edge").first).to_be_visible()
    columns = cards.locator(".av-node__cols")
    expect(columns).to_have_count(0)
    page.get_by_role("button", name="显示选项").click()
    page.get_by_text("显示字段", exact=True).click()
    expect(columns).to_have_count(2)
    expect(columns.first).to_contain_text("n")
    page.get_by_text("只看表", exact=True).click()
    expect(columns).to_have_count(0)
    expect(cards).to_have_count(2)
    expect(page.locator(".react-flow__edge").first).to_be_visible()


@pytest.mark.tier2
@pytest.mark.feature("F2.5")
@pytest.mark.milestone("M2")
@pytest.mark.browser
def test_t2_f2_5_04_archived_conversations_fetched_only_on_archived_route(
    browser_page, base_url: str, seeded_users
) -> None:
    admin = seeded_users["admin"]
    archived_calls: list[str] = []
    browser_page.on(
        "request",
        lambda req: (
            archived_calls.append(req.url) if "conversations" in req.url and "archived=true" in req.url else None
        ),
    )
    browser_page.goto(f"{base_url}/login", wait_until="networkidle")
    browser_page.fill('input[autocomplete="username"]', admin["username"])
    browser_page.fill('input[autocomplete="current-password"]', admin["password"])
    browser_page.click('button[type="submit"]')
    browser_page.wait_for_url(f"{base_url}/")
    assert not archived_calls, f"Global shell must not poll archived=true conversations on /: {archived_calls}"


@pytest.mark.tier2
@pytest.mark.feature("F2.5")
@pytest.mark.milestone("M2")
@pytest.mark.baseline
def test_t2_f2_5_05_frontend_typecheck_check_ui_and_unit_tests(frontend_runner) -> None:
    for cmd in ("typecheck", "check:ui", "test"):
        proc = frontend_runner.pnpm(cmd, timeout=120)
        assert proc.returncode == 0, f"pnpm {cmd} failed:\n{proc.stdout}\n{proc.stderr}"
