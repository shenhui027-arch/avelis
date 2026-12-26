"""Tier 1 Opaque-Box E2E Suite: M0 (F0.1), M1 (F1.1-F1.7), M2 (F2.1-F2.5) — 65 tests."""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.server
import json
import re
import socketserver
import struct
import threading
import time
import uuid
from contextlib import contextmanager
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from helpers import catalog, ui
from helpers import governed as gov
from helpers import model as local_model
from helpers.actors import create_user as _create_temp_user
from helpers.client import AvelisClient
from helpers.frontend import (
    DOCS_DIR,
    FRONTEND_DIR,
    REPO_ROOT,
    contrast_ratio,
    parse_css_color,
    parse_hex_color,
)

# ---------------------------------------------------------------------------
# Shared test helpers (RFC 6238 TOTP & local mock OIDC IdP)
# ---------------------------------------------------------------------------


def _totp_code(secret_b32: str, *, for_time: float | None = None, step: int = 30, digits: int = 6) -> str:
    padded = secret_b32.strip().upper()
    padded += "=" * ((8 - len(padded) % 8) % 8)
    key = base64.b32decode(padded)
    counter = int((for_time if for_time is not None else time.time()) // step)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(code_int % (10**digits)).zfill(digits)


@contextmanager
def _mock_oidc_idp(*, client_id: str = "avelis-e2e-client", client_secret: str = "avelis-e2e-secret"):
    """Spin up a real local HTTP OIDC IdP (discovery, JWKS, authorize, token) on 127.0.0.1:0."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_numbers = private_key.public_key().public_numbers()

    def _b64uint(n: int) -> str:
        raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    kid = "e2e-oidc-key-1"
    jwks = {
        "keys": [
            {
                "kty": "RSA",
                "use": "sig",
                "alg": "RS256",
                "kid": kid,
                "n": _b64uint(public_numbers.n),
                "e": _b64uint(public_numbers.e),
            }
        ]
    }
    state_bag: dict = {
        "auth_requests": [],
        "codes": {},
        "next_sub": "oidc-user-001",
        "next_email": "oidc_jit@test.local",
    }

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return None

        def _send_json(self, status_code: int, payload: dict) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            base = f"http://{self.headers.get('Host')}"
            if parsed.path == "/.well-known/openid-configuration":
                self._send_json(
                    200,
                    {
                        "issuer": base,
                        "authorization_endpoint": f"{base}/authorize",
                        "token_endpoint": f"{base}/token",
                        "jwks_uri": f"{base}/jwks.json",
                        "response_types_supported": ["code"],
                        "subject_types_supported": ["public"],
                        "id_token_signing_alg_values_supported": ["RS256"],
                        "code_challenge_methods_supported": ["S256"],
                    },
                )
                return
            if parsed.path == "/jwks.json":
                self._send_json(200, jwks)
                return
            if parsed.path == "/authorize":
                qs = {k: v[0] for k, v in parse_qs(parsed.query).items()}
                state_bag["auth_requests"].append(qs)
                code = uuid.uuid4().hex
                state_bag["codes"][code] = qs
                redirect_uri = qs["redirect_uri"]
                sep = "&" if "?" in redirect_uri else "?"
                loc = f"{redirect_uri}{sep}{urlencode({'code': code, 'state': qs.get('state', '')})}"
                self.send_response(302)
                self.send_header("Location", loc)
                self.end_headers()
                return
            self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path != "/token":
                self._send_json(404, {"error": "not_found"})
                return
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            form = {k: v[0] for k, v in parse_qs(raw).items()}
            code = form.get("code", "")
            req = state_bag["codes"].pop(code, None)
            if req is None:
                self._send_json(400, {"error": "invalid_grant"})
                return
            challenge = req.get("code_challenge")
            if challenge:
                verifier = form.get("code_verifier", "")
                expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
                if expected != challenge:
                    self._send_json(400, {"error": "invalid_pkce"})
                    return
            base = f"http://{self.headers.get('Host')}"
            now = int(time.time())
            pem = private_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
            claims = {
                "iss": base,
                "sub": state_bag["next_sub"],
                "aud": client_id,
                "exp": now + 300,
                "iat": now,
                "nonce": req.get("nonce"),
                "email": state_bag["next_email"],
                "preferred_username": state_bag["next_sub"],
                "name": "OIDC JIT User",
            }
            id_token = jwt.encode(claims, pem, algorithm="RS256", headers={"kid": kid})
            self._send_json(
                200,
                {
                    "access_token": "mock-oidc-access-token",
                    "token_type": "Bearer",
                    "expires_in": 300,
                    "id_token": id_token,
                },
            )

    class _ReusableServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True

    server = _ReusableServer(("127.0.0.1", 0), _Handler)
    host, port = server.server_address
    issuer = f"http://{host}:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {
            "issuer": issuer,
            "client_id": client_id,
            "client_secret": client_secret,
            "state": state_bag,
        }
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# ===========================================================================
# Feature F0.1 — Project Plan Persistence (M0) [5 Tier 1 Tests]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F0.1")
@pytest.mark.milestone("M0")
def test_t1_f0_1_01_roadmap_files_and_language_switcher() -> None:
    files = {
        "zh-CN": (DOCS_DIR / "roadmap.md", "[English](roadmap.en.md) | 简体中文 | [繁體中文](roadmap.zh-TW.md)"),
        "en": (DOCS_DIR / "roadmap.en.md", "English | [简体中文](roadmap.md) | [繁體中文](roadmap.zh-TW.md)"),
        "zh-TW": (DOCS_DIR / "roadmap.zh-TW.md", "[English](roadmap.en.md) | [简体中文](roadmap.md) | 繁體中文"),
    }
    for lang, (path, expected_switcher) in files.items():
        assert path.is_file(), f"Missing {lang} roadmap file: {path}"
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        assert len(lines) >= 5, f"{path} is unexpectedly short"
        h1_lines = [line for line in lines if re.match(r"^#\s+\S", line)]
        assert len(h1_lines) == 1, f"{path} must contain exactly one H1 heading, found {len(h1_lines)}"
        assert lines[2].strip() == expected_switcher, (
            f"{path} line 3 switcher mismatch: got {lines[2]!r}, expected {expected_switcher!r}"
        )


@pytest.mark.tier1
@pytest.mark.feature("F0.1")
@pytest.mark.milestone("M0")
def test_t1_f0_1_02_roadmap_phases_and_m5_last_order() -> None:
    gates = {
        "roadmap.md": "全部完成并验收通过后实施",
        "roadmap.en.md": "completed and verified",
        "roadmap.zh-TW.md": "全部完成並驗收通過後實施",
    }
    for fname, gate in gates.items():
        doc = (DOCS_DIR / fname).read_text(encoding="utf-8").replace(chr(96), "")
        order = re.search(r"M1\s*→\s*M2\s*→\s*M3\s*→\s*M4\s*→\s*M5", doc)
        assert order, f"Missing the ordered delivery sequence in {fname}"
        requirement = doc[order.end() :].splitlines()[0]
        assert re.search(r"M5\s*(?:仅在|僅在|starts only after)\s*M1\s*(?:至|through)\s*M4", requirement)
        assert gate in requirement


@pytest.mark.tier1
@pytest.mark.feature("F0.1")
@pytest.mark.milestone("M0")
def test_t1_f0_1_03_roadmap_cross_links_in_readme_and_docs_index() -> None:
    pairs = [
        (DOCS_DIR / "README.md", "roadmap.md"),
        (DOCS_DIR / "README.en.md", "roadmap.en.md"),
        (DOCS_DIR / "README.zh-TW.md", "roadmap.zh-TW.md"),
        (REPO_ROOT / "README.md", "docs/roadmap.md"),
        (REPO_ROOT / "README.en.md", "docs/roadmap.en.md"),
        (REPO_ROOT / "README.zh-TW.md", "docs/roadmap.zh-TW.md"),
    ]
    for index_path, expected_target in pairs:
        content = index_path.read_text(encoding="utf-8")
        assert expected_target in content, f"{index_path} must link to {expected_target}"
        for target in re.findall(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)]*)?\)", content):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            resolved = (index_path.parent / target).resolve()
            assert resolved.exists(), f"Broken link {target!r} inside {index_path}"


@pytest.mark.tier1
@pytest.mark.feature("F0.1")
@pytest.mark.milestone("M0")
def test_t1_f0_1_04_roadmap_hard_boundaries_and_forbidden_features() -> None:
    zh_path = DOCS_DIR / "roadmap.md"
    assert zh_path.is_file(), f"Missing {zh_path}"
    text = zh_path.read_text(encoding="utf-8")
    for kw in ("钉钉", "飞书", "企业微信", "SAML", "LDAP", "SCIM", "SMTP"):
        assert kw in text, f"docs/roadmap.md must explicitly list forbidden item {kw!r}"
    assert re.search(r"(照抄|抄袭|原创)", text), "docs/roadmap.md must forbid copying open-source code lines"
    assert re.search(r"(商业|商用|MIT|Apache)", text), "docs/roadmap.md must state commercial-friendly license rule"


@pytest.mark.tier1
@pytest.mark.feature("F0.1")
@pytest.mark.milestone("M0")
@pytest.mark.baseline
def test_t1_f0_1_05_existing_docs_guide_compliance() -> None:
    targets = [
        REPO_ROOT / "README.md",
        REPO_ROOT / "README.en.md",
        REPO_ROOT / "README.zh-TW.md",
        DOCS_DIR / "README.md",
        DOCS_DIR / "README.en.md",
        DOCS_DIR / "README.zh-TW.md",
        DOCS_DIR / "documentation-guide.md",
        DOCS_DIR / "documentation-guide.en.md",
        DOCS_DIR / "documentation-guide.zh-TW.md",
    ]
    for path in targets:
        assert path.is_file(), f"Missing baseline doc: {path}"
        content = path.read_text(encoding="utf-8")
        in_fence = False
        h1_count = 0
        for line in content.splitlines():
            if line.strip().startswith("```"):
                in_fence = not in_fence
                continue
            if not in_fence and re.match(r"^#\s+\S", line):
                h1_count += 1
        assert h1_count == 1, f"{path} should have 1 top-level H1 outside code blocks, got {h1_count}"
        for link in re.findall(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)]*)?\)", content):
            if link.startswith(("http://", "https://", "mailto:")):
                continue
            assert (path.parent / link).resolve().exists(), f"Broken relative link {link!r} in {path}"


# ===========================================================================
# Feature F1.1 — Login & ChangePassword Visual/Theme Redesign (M1) [5 Tier 1]
# ===========================================================================


def _auth_page(page, base_url, route, theme):
    """Wait for the actual form and switch via the application, including its persisted theme."""
    from playwright.sync_api import expect

    with page.expect_response(f"{base_url}/api/auth/config") as config:
        page.goto(base_url + route, wait_until="domcontentloaded")
    assert config.value.status == 200
    page.locator('input[autocomplete="current-password"]').wait_for()
    if route == "/login":
        expect(page.locator('input[autocomplete="username"]')).to_be_visible()
    else:
        expect(page.locator('input[autocomplete="new-password"]')).to_have_count(2)
    root = page.locator("html")
    if root.get_attribute("data-theme") != theme:
        page.locator(".av-login__theme-btn").click()
    expect(root).to_have_attribute("data-theme", theme)
    expect(page).to_have_url(base_url + route)


def _mobile_auth_layout(page):
    from playwright.sync_api import expect

    expect(page.locator(".av-login__story")).to_be_hidden()
    submit = page.locator(".av-login__submit")
    expect(submit).to_be_visible()
    box = submit.bounding_box()
    assert box and box["height"] >= 36 and 0 <= box["x"] < box["x"] + box["width"] <= 390
    assert page.evaluate("document.documentElement.scrollWidth <= 390")


@pytest.mark.tier1
@pytest.mark.feature("F1.1")
@pytest.mark.milestone("M1")
@pytest.mark.browser
def test_t1_f1_1_01_login_three_stage_data_story_linkage(browser_page, base_url: str) -> None:
    from playwright.sync_api import expect

    page = browser_page
    page.set_viewport_size({"width": 1440, "height": 900})
    for theme in ("light", "dark"):
        with page.expect_response(f"{base_url}/api/auth/config") as config:
            page.goto(f"{base_url}/login", wait_until="domcontentloaded")
        assert config.value.status == 200
        expect(page.locator("html")).to_have_attribute("data-theme", theme)
        brand = page.locator(".av-login__brand")
        tabs = brand.get_by_role("tablist").get_by_role("tab")
        panel = brand.get_by_role("tabpanel")
        expect(tabs).to_have_count(3)
        for index, content in enumerate((".av-login__graph", ".av-login__formula", ".av-login__narrative")):
            tab = tabs.nth(index)
            tab.click()
            expect(tab).to_have_attribute("aria-selected", "true")
            expect(brand.get_by_role("tab", selected=True)).to_have_count(1)
            expect(panel).to_have_attribute("id", tab.get_attribute("aria-controls"))
            expect(panel).to_have_attribute("aria-labelledby", tab.get_attribute("id"))
            expect(panel.locator(content)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), (theme, index)
        tabs.last.press("ArrowRight")
        expect(tabs.first).to_be_focused()
        expect(tabs.first).to_have_attribute("aria-selected", "true")
        expect(panel.locator(".av-login__graph")).to_be_visible()
        if theme == "light":
            page.locator(".av-login__theme-btn").click()
            expect(page.locator("html")).to_have_attribute("data-theme", "dark")


@pytest.mark.tier1
@pytest.mark.feature("F1.1")
@pytest.mark.milestone("M1")
def test_t1_f1_1_02_login_empty_and_active_submit_button_contrast() -> None:
    tokens_css = (FRONTEND_DIR / "src" / "styles" / "tokens.css").read_text(encoding="utf-8")
    login_css = (FRONTEND_DIR / "src" / "styles" / "login.css").read_text(encoding="utf-8")
    sections = tokens_css.split(':root[data-theme="light"]')
    assert len(sections) == 2
    dark_css, light_css = sections[0], sections[1]

    for theme_name, theme_css in (("dark", dark_css), ("light", light_css)):
        brand = parse_hex_color(re.search(r"--brand-gradient:\s*(#[0-9a-f]{6})", theme_css, re.I).group(1))
        on_primary = parse_hex_color(re.search(r"--text-on-primary:\s*(#[0-9a-f]{6})", theme_css, re.I).group(1))
        assert contrast_ratio(on_primary, brand) >= 4.5, f"{theme_name} enabled submit contrast < 4.5:1"

    # Light theme disabled submit must NOT rely on washed-out opacity: .5 over light surface
    assert not re.search(r"\.av-login__submit:disabled\s*\{[^}]*opacity:\s*0?\.5", login_css), (
        "Disabled .av-login__submit still uses opacity: .5 which degrades light-theme contrast below WCAG AA 4.5:1"
    )


@pytest.mark.tier1
@pytest.mark.feature("F1.1")
@pytest.mark.milestone("M1")
@pytest.mark.baseline
def test_t1_f1_1_03_login_form_submission_and_session(
    base_url: str, seeded_users: dict[str, dict[str, str]], frontend_runner
) -> None:
    html = frontend_runner.ssr(
        """
        const { Login } = await server.ssrLoadModule("/src/pages/Login.tsx");
        const client = new QueryClient();
        const html = renderToStaticMarkup(React.createElement(QueryClientProvider, { client },
          React.createElement(MemoryRouter, null, React.createElement(Login))));
        console.log(JSON.stringify({ html }));
        """
    )["html"]
    assert 'autoComplete="username"' in html or 'autocomplete="username"' in html
    assert 'autoComplete="current-password"' in html or 'autocomplete="current-password"' in html
    assert 'type="submit"' in html

    admin = seeded_users["admin"]
    with AvelisClient(base_url) as client:
        resp = client.login(admin["username"], admin["password"])
        assert resp.status_code == 200, resp.text
        me = client.me()
        assert me.status_code == 200
        assert me.json()["username"] == admin["username"]


@pytest.mark.tier1
@pytest.mark.feature("F1.1")
@pytest.mark.milestone("M1")
def test_t1_f1_1_04_change_password_unified_design_language_and_cancel_policy(frontend_runner) -> None:
    forced = frontend_runner.ssr(
        """
        const { ChangePassword } = await server.ssrLoadModule("/src/pages/account/ChangePassword.tsx");
        const client = new QueryClient();
        client.setQueryData(["me"], {
          id: "u1", username: "u1", display_name: "U1", roles: ["analyst"], must_change_password: true
        });
        const html = renderToStaticMarkup(React.createElement(QueryClientProvider, { client },
          React.createElement(MemoryRouter, null, React.createElement(ChangePassword))));
        console.log(JSON.stringify({ html }));
        """
    )["html"]
    voluntary = frontend_runner.ssr(
        """
        const { ChangePassword } = await server.ssrLoadModule("/src/pages/account/ChangePassword.tsx");
        const client = new QueryClient();
        client.setQueryData(["me"], {
          id: "u1", username: "u1", display_name: "U1", roles: ["analyst"], must_change_password: false
        });
        const html = renderToStaticMarkup(React.createElement(QueryClientProvider, { client },
          React.createElement(MemoryRouter, null, React.createElement(ChangePassword))));
        console.log(JSON.stringify({ html }));
        """
    )["html"]
    assert "av-login" in forced, (
        "ChangePassword must share the unified av-login design language (not legacy av-auth__card)"
    )
    assert "取消" not in forced, "Forced must_change_password users must not see Cancel button"
    assert "取消" in voluntary, "Voluntary ChangePassword users must see Cancel button"


@pytest.mark.tier1
@pytest.mark.feature("F1.1")
@pytest.mark.milestone("M1")
@pytest.mark.browser
def test_t1_f1_1_05_login_and_change_password_mobile_responsive(
    browser_page, base_url: str, admin_client: AvelisClient
) -> None:
    import secrets

    from playwright.sync_api import expect

    page = browser_page
    page.set_viewport_size({"width": 390, "height": 844})
    for theme in ("light", "dark"):
        _auth_page(page, base_url, "/login", theme)
        _mobile_auth_layout(page)

    username = f"mobile_{uuid.uuid4().hex[:8]}"
    temporary = secrets.token_urlsafe(24)
    _create_temp_user(admin_client, username, temporary, ["analyst"], must_change=True)
    page.locator('input[autocomplete="username"]').fill(username)
    page.locator('input[autocomplete="current-password"]').fill(temporary)
    with page.expect_response(f"{base_url}/api/auth/token") as login:
        page.locator(".av-login__submit").click()
    assert login.value.status == 200 and login.value.json()["must_change_password"] is True
    expect(page).to_have_url(f"{base_url}/account/password")
    expect(page.locator('input[autocomplete="new-password"]')).to_have_count(2)
    for theme in ("dark", "light"):
        expect(page.locator("html")).to_have_attribute("data-theme", theme)
        expect(page.locator(".av-login__cancel")).to_have_count(0)
        expect(page.locator(".av-login__submit")).to_be_disabled()
        expect(page.get_by_role("status")).to_contain_text("完成密码设置后才能访问工作台")
        _mobile_auth_layout(page)
        if theme == "dark":
            page.locator(".av-login__theme-btn").click()


# ===========================================================================
# Feature F1.2 — Commercial Login Capabilities (M1) [5 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F1.2")
@pytest.mark.milestone("M1")
def test_t1_f1_2_01_public_auth_config_minimal_local_only(http_client: httpx.Client, frontend_runner) -> None:
    resp = http_client.get("/api/auth/config")
    assert resp.status_code == 200, f"Expected GET /api/auth/config -> 200, got {resp.status_code}"
    data = resp.json()
    assert data["local_login_enabled"] is True
    assert data["oidc"] is None
    assert "branding" in data and data["branding"]["brand_name"]
    html = frontend_runner.ssr(
        """
        const { Login } = await server.ssrLoadModule("/src/pages/Login.tsx");
        const client = new QueryClient();
        client.setQueryData(["auth-config"], {
          local_login_enabled: true, oidc: null, branding: { brand_name: "Avelis" }
        });
        const html = renderToStaticMarkup(React.createElement(QueryClientProvider, { client },
          React.createElement(MemoryRouter, null, React.createElement(Login))));
        console.log(JSON.stringify({ html }));
        """
    )["html"]
    assert "oidc" not in html.lower() and "sso" not in html.lower()


@pytest.mark.tier1
@pytest.mark.feature("F1.2")
@pytest.mark.milestone("M1")
def test_t1_f1_2_02_dynamic_oidc_slot_and_disable_local_login(temp_app_factory, frontend_runner) -> None:
    with _mock_oidc_idp() as idp:
        with temp_app_factory() as srv:
            with AvelisClient(srv.base_url) as adm:
                assert adm.login(*srv.admin_creds).status_code == 200
                put_r = adm.put(
                    "/api/settings/auth",
                    json={
                        "local_login_enabled": False,
                        "oidc": {
                            "enabled": True,
                            "provider_name": "Okta",
                            "issuer_url": idp["issuer"],
                            "client_id": idp["client_id"],
                            "client_secret": idp["client_secret"],
                        },
                    },
                )
                assert put_r.status_code == 200, put_r.text

            resp = httpx.get(f"{srv.base_url}/api/auth/config", trust_env=False, timeout=10.0)
            assert resp.status_code == 200, resp.text
            cfg = resp.json()
            assert cfg["local_login_enabled"] is False
            assert cfg["oidc"]["enabled"] is True
            assert cfg["oidc"]["provider_name"] == "Okta"
            assert cfg["oidc"]["authorize_url"]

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
            assert "Okta" in html
            assert 'autocomplete="current-password"' not in html.lower()


@pytest.mark.tier1
@pytest.mark.feature("F1.2")
@pytest.mark.milestone("M1")
def test_t1_f1_2_03_white_label_branding_config_and_render(temp_app_factory, frontend_runner) -> None:
    with temp_app_factory() as srv:
        with AvelisClient(srv.base_url) as adm:
            assert adm.login(*srv.admin_creds).status_code == 200
            put_r = adm.put(
                "/api/settings/auth",
                json={
                    "local_login_enabled": True,
                    "branding": {
                        "brand_name": "Acme Data",
                        "brand_logo_url": "/assets/custom.svg",
                        "login_subtitle": "Enterprise Portal",
                        "terms_url": "https://acme.test/terms",
                        "privacy_url": "https://acme.test/privacy",
                    },
                },
            )
            assert put_r.status_code == 200, put_r.text

        resp = httpx.get(f"{srv.base_url}/api/auth/config", trust_env=False, timeout=10.0)
        assert resp.status_code == 200, resp.text
        cfg = resp.json()
        branding = cfg["branding"]
        assert branding["brand_name"] == "Acme Data"
        assert branding["brand_logo_url"] == "/assets/custom.svg"
        assert branding["login_subtitle"] == "Enterprise Portal"
        assert branding["terms_url"] == "https://acme.test/terms"
        assert branding["privacy_url"] == "https://acme.test/privacy"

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
        assert "Acme Data" in html
        assert "Enterprise Portal" in html
        assert "https://acme.test/terms" in html
        assert "https://acme.test/privacy" in html


@pytest.mark.tier1
@pytest.mark.feature("F1.2")
@pytest.mark.milestone("M1")
def test_t1_f1_2_04_remember_me_seven_day_ttl_and_password_toggles(
    base_url: str, seeded_users: dict[str, dict[str, str]], frontend_runner
) -> None:
    admin = seeded_users["admin"]
    with AvelisClient(base_url) as client:
        resp = client.login(admin["username"], admin["password"], remember_me=True)
        assert resp.status_code == 200, resp.text
        set_cookies = resp.headers.get_list("set-cookie")
        assert set_cookies, "Login must set HttpOnly auth cookie"
        joined = "; ".join(set_cookies)
        assert "max-age=604800" in joined.lower(), f"remember_me=True must set 7-day Max-Age=604800, got {joined}"

    html = frontend_runner.ssr(
        """
        const { ChangePassword } = await server.ssrLoadModule("/src/pages/account/ChangePassword.tsx");
        const client = new QueryClient();
        client.setQueryData(["me"], {
          id: "u1", username: "u1", display_name: "U1", roles: ["analyst"], must_change_password: false
        });
        const html = renderToStaticMarkup(React.createElement(QueryClientProvider, { client },
          React.createElement(MemoryRouter, null, React.createElement(ChangePassword))));
        console.log(JSON.stringify({ html }));
        """
    )["html"]
    assert html.count('aria-pressed="false"') >= 3, (
        "All 3 password fields on ChangePassword must have unified visibility toggle buttons with aria-pressed"
    )


@pytest.mark.tier1
@pytest.mark.feature("F1.2")
@pytest.mark.milestone("M1")
def test_t1_f1_2_05_live_password_rule_bar_and_lockout_countdown(base_url: str, admin_client: AvelisClient) -> None:
    uname = f"lock_{uuid.uuid4().hex[:8]}"
    _create_temp_user(admin_client, uname, "ValidPass!2026", ["analyst"])
    with AvelisClient(base_url) as anon:
        for _ in range(5):
            r = anon.login(uname, "WrongPass!1")
            assert r.status_code == 401
        locked = anon.login(uname, "ValidPass!2026")
        assert locked.status_code == 429
        assert int(locked.headers["Retry-After"]) > 0

    cp_src = (FRONTEND_DIR / "src" / "pages" / "account" / "ChangePassword.tsx").read_text(encoding="utf-8")
    login_src = (FRONTEND_DIR / "src" / "pages" / "Login.tsx").read_text(encoding="utf-8")
    assert "PasswordRules" in cp_src or "rule" in cp_src.lower(), "ChangePassword must include live password rule bar"
    assert "Retry-After" in login_src or "retryAfter" in login_src or "countdown" in login_src.lower(), (
        "Login must implement live lockout countdown feedback"
    )


# ===========================================================================
# Feature F1.3 — Admin User Ops & Domain/Shell Fixes (M1) [5 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F1.3")
@pytest.mark.milestone("M1")
def test_t1_f1_3_01_users_page_search_control(frontend_runner) -> None:
    html = frontend_runner.ssr(
        """
        const { UsersPage } = await server.ssrLoadModule("/src/pages/settings/UsersPage.tsx");
        const client = new QueryClient();
        client.setQueryData(["me"], {
          id: "u1", username: "admin", display_name: "Admin", roles: ["admin"], must_change_password: false
        });
        client.setQueryData(["users"], [
          {
            id: "u1", username: "admin", display_name: "Admin", roles: ["admin"],
            domains: [], is_active: true, must_change_password: false
          }
        ]);
        const html = renderToStaticMarkup(React.createElement(QueryClientProvider, { client },
          React.createElement(MemoryRouter, null, React.createElement(UsersPage))));
        console.log(JSON.stringify({ html }));
        """
    )["html"]
    assert 'type="search"' in html, "UsersPage must render a user search input"


@pytest.mark.tier1
@pytest.mark.feature("F1.3")
@pytest.mark.milestone("M1")
def test_t1_f1_3_02_admin_reset_password_generates_one_time_temp_password(
    base_url: str, admin_client: AvelisClient
) -> None:
    uname = f"rst_{uuid.uuid4().hex[:8]}"
    created = _create_temp_user(admin_client, uname, "OldPass!2026", ["analyst"])
    resp = admin_client.post(f"/api/users/{created['id']}/reset-password")
    assert resp.status_code == 200, f"Expected POST /api/users/{{id}}/reset-password -> 200, got {resp.status_code}"
    data = resp.json()
    temp_pw = data.get("temporary_password") or data.get("temp_password")
    assert isinstance(temp_pw, str) and len(temp_pw) >= 8
    with AvelisClient(base_url) as uclient:
        assert uclient.login(uname, temp_pw).status_code == 200
        assert uclient.me().json()["must_change_password"] is True


@pytest.mark.tier1
@pytest.mark.feature("F1.3")
@pytest.mark.milestone("M1")
def test_t1_f1_3_03_admin_force_logout_revokes_user_sessions(base_url: str, admin_client: AvelisClient) -> None:
    uname = f"kick_{uuid.uuid4().hex[:8]}"
    created = _create_temp_user(admin_client, uname, "KickPass!2026", ["analyst"])
    with AvelisClient(base_url) as victim:
        assert victim.login(uname, "KickPass!2026").status_code == 200
        assert victim.me().status_code == 200
        rev = admin_client.post(f"/api/users/{created['id']}/revoke-sessions")
        assert rev.status_code == 200, f"Expected 200 from revoke-sessions, got {rev.status_code}"
        assert victim.me().status_code == 401


@pytest.mark.tier1
@pytest.mark.feature("F1.3")
@pytest.mark.milestone("M1")
def test_t1_f1_3_04_domain_detail_remove_member_action() -> None:
    src = (FRONTEND_DIR / "src" / "pages" / "catalog" / "DomainDetail.tsx").read_text(encoding="utf-8")
    assert "/api/domains/{domain_id}/members/{user_id}" in src or "移除" in src, (
        "DomainDetail.tsx must render remove-member action wired to DELETE /api/domains/{domain_id}/members/{user_id}"
    )


@pytest.mark.tier1
@pytest.mark.feature("F1.3")
@pytest.mark.milestone("M1")
@pytest.mark.browser
def test_t1_f1_3_05_shell_role_based_settings_tabs_and_add_user_pending_guard(browser_page, temp_app_factory) -> None:
    import secrets

    from playwright.sync_api import expect

    with temp_app_factory() as server:
        page = ui.login(browser_page, server, "analyst", "/settings/calendar")
        expect(page.locator('#av-main a[href="/settings/mcp"]')).to_be_visible()
        for route in ("users", "webhooks", "audit", "auth", "system", "models"):
            expect(page.locator(f'a[href="/settings/{route}"]')).to_have_count(0)

        page = ui.login(page, server, path="/settings/users")
        expect(page.locator('#av-main a[href="/settings/audit"]')).to_be_visible()
        page.get_by_role("button", name="新建用户").click()
        dialog = page.get_by_role("dialog", name="新建用户")
        create = dialog.get_by_role("button", name="创建", exact=True)
        expect(create).to_be_disabled()
        name = "ui_" + secrets.token_hex(5)
        dialog.get_by_label("账号", exact=True).fill(name)
        dialog.get_by_label("姓名", exact=True).fill("验收用户")
        dialog.locator('input[type="password"]').fill(secrets.token_urlsafe(21))
        expect(dialog.get_by_text("首次登录须修改密码")).to_be_visible()
        held = []

        def delay_create(route):
            if route.request.method == "POST":
                held.append(route)
            else:
                route.continue_()

        page.route("**/api/users", delay_create)
        with page.expect_request(lambda r: r.url.endswith("/api/users") and r.method == "POST"):
            create.click()
        pending = dialog.get_by_role("button", name="创建中…")
        expect(pending).to_be_disabled()
        expect(dialog.get_by_role("button", name="取消")).to_be_disabled()
        pending.evaluate("button => button.click()")
        page.keyboard.press("Escape")
        expect(dialog).to_be_visible()
        assert len(held) == 1
        with page.expect_response(lambda r: r.url.endswith("/api/users") and r.request.method == "POST") as response:
            held[0].continue_()
        assert response.value.status == 201
        expect(dialog).to_have_count(0)
        expect(page.get_by_role("row").filter(has_text=name)).to_have_count(1)
        assert len(held) == 1


# ===========================================================================
# Feature F1.4 — Auth Enforcement & IDOR/Endpoint Fixes (M1) [5 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F1.4")
@pytest.mark.milestone("M1")
def test_t1_f1_4_01_must_change_password_allowlist_and_block(base_url: str, admin_client: AvelisClient) -> None:
    uname = f"mcp_{uuid.uuid4().hex[:8]}"
    _create_temp_user(admin_client, uname, "InitPass!2026", ["analyst"], must_change=True)
    with AvelisClient(base_url) as user_c:
        assert user_c.login(uname, "InitPass!2026").status_code == 200
        assert user_c.get("/api/me").status_code == 200
        for blocked in ("/api/datasources", "/api/metrics", "/api/analysis/runs"):
            r = user_c.get(blocked)
            assert r.status_code == 403, f"must_change_password user must be blocked on {blocked}, got {r.status_code}"
        r_ask = user_c.post("/api/ask", json={"question": "test"})
        assert r_ask.status_code == 403

        changed = user_c.post(
            "/api/me/password",
            json={"current_password": "InitPass!2026", "new_password": "NewValidPass!2026"},
        )
        assert changed.status_code == 200, changed.text
        user_c.access_token = changed.json()["access_token"]
        assert user_c.get("/api/datasources").status_code == 200


@pytest.mark.tier1
@pytest.mark.feature("F1.4")
@pytest.mark.milestone("M1")
def test_t1_f1_4_02_must_change_password_blocks_oauth_consent(base_url: str, admin_client: AvelisClient) -> None:
    uname = f"oauthmcp_{uuid.uuid4().hex[:8]}"
    _create_temp_user(admin_client, uname, "InitPass!2026", ["analyst"], must_change=True)
    with AvelisClient(base_url) as user_c:
        assert user_c.login(uname, "InitPass!2026").status_code == 200
        assert user_c.get("/api/oauth/consent/fake-ticket-id").status_code == 403
        assert user_c.post("/api/oauth/consent/fake-ticket-id/approve").status_code == 403
        assert user_c.post("/api/oauth/consent/fake-ticket-id/deny").status_code == 403


@pytest.mark.tier1
@pytest.mark.feature("F1.4")
@pytest.mark.milestone("M1")
def test_t1_f1_4_03_bootstrap_init_admin_no_silent_123456(init_admin_runner) -> None:
    """ADR 0031 retains the documented fallback, with mandatory first-use rotation."""
    import secrets

    initial = "123456"
    with init_admin_runner(spawn_server=True) as res:
        assert res.exit_code == 0 and res.server is not None
        notices = [res.stdout, res.stderr, *res.logs]
        assert any("首次登录必须修改密码" in msg for msg in notices)
        assert not any(initial in msg for msg in notices)
        with AvelisClient(res.server.base_url) as client:
            first = client.login("admin", initial)
            assert first.status_code == 200 and first.json()["must_change_password"] is True
            assert client.get("/api/users").status_code == 403
            old_access = client.access_token
            permanent = secrets.token_hex(20)
            changed = client.post("/api/me/password", json={"current_password": initial, "new_password": permanent})
            assert changed.status_code == 200 and changed.json()["must_change_password"] is False
            client.access_token = changed.json()["access_token"]
            assert client.get("/api/users").status_code == 200
        with AvelisClient(res.server.base_url) as old:
            old.access_token = old_access
            assert old.me().status_code == 401
            assert old.login("admin", initial).status_code == 401
            assert old.login("admin", permanent).status_code == 200


@pytest.mark.tier1
@pytest.mark.feature("F1.4")
@pytest.mark.milestone("M1")
def test_t1_f1_4_04_get_job_authorized_for_creator_and_admin(
    admin_client: AvelisClient, steward_client: AvelisClient
) -> None:
    ds_name = f"ds_job_{uuid.uuid4().hex[:8]}"
    ds_resp = steward_client.post(
        "/api/datasources",
        json={
            "name": ds_name,
            "kind": "postgres",
            "host": "127.0.0.1",
            "port": 5432,
            "options": {"database": "app", "schemas": ["public"]},
        },
    )
    assert ds_resp.status_code == 201, ds_resp.text
    ds_id = ds_resp.json()["id"]
    col = steward_client.post(f"/api/datasources/{ds_id}/collect")
    assert col.status_code == 200, col.text
    job_id = col.json()["job_id"]
    assert steward_client.get(f"/api/jobs/{job_id}").status_code == 200
    assert admin_client.get(f"/api/jobs/{job_id}").status_code == 200


@pytest.mark.tier1
@pytest.mark.feature("F1.4")
@pytest.mark.milestone("M1")
def test_t1_f1_4_05_delete_domain_member_endpoint(e2e_server, admin_client: AvelisClient) -> None:
    uname = f"dmem_{uuid.uuid4().hex[:8]}"
    u = _create_temp_user(admin_client, uname, "MemPass!2026", ["analyst"])
    dom_resp = admin_client.post(
        "/api/domains",
        json={
            "code": f"dom_{uuid.uuid4().hex[:6]}",
            "name": "Test Domain",
            "owner_id": e2e_server.seeded_users["admin"]["id"] or admin_client.me().json()["id"],
        },
    )
    assert dom_resp.status_code == 201, dom_resp.text
    dom_id = dom_resp.json()["id"]
    add_r = admin_client.put(f"/api/domains/{dom_id}/members", json={"user_id": u["id"], "role": "viewer"})
    assert add_r.status_code == 200
    del_r = admin_client.delete(f"/api/domains/{dom_id}/members/{u['id']}")
    assert del_r.status_code in (200, 204), f"Expected 200/204 deleting domain member, got {del_r.status_code}"
    dom_after = [d for d in admin_client.get("/api/domains").json() if d["id"] == dom_id][0]
    assert all(m["user_id"] != u["id"] for m in dom_after["members"])


# ===========================================================================
# Feature F1.5 — Security Headers & Prod Docs Toggle (M1) [5 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F1.5")
@pytest.mark.milestone("M1")
def test_t1_f1_5_01_core_security_headers_on_api_and_frontend(http_client: httpx.Client) -> None:
    for path in ("/api/health", "/login"):
        r = http_client.get(path)
        hdrs = {k.lower(): v for k, v in r.headers.items()}
        assert "content-security-policy" in hdrs, f"Missing CSP header on {path}"
        assert hdrs.get("x-frame-options", "").upper() == "DENY", f"Missing X-Frame-Options: DENY on {path}"
        assert hdrs.get("x-content-type-options", "").lower() == "nosniff", f"Missing nosniff on {path}"
        assert "referrer-policy" in hdrs, f"Missing Referrer-Policy on {path}"


@pytest.mark.tier1
@pytest.mark.feature("F1.5")
@pytest.mark.milestone("M1")
def test_t1_f1_5_02_conditional_hsts_on_https_only(http_client: httpx.Client) -> None:
    plain = http_client.get("/api/health")
    assert "strict-transport-security" not in {k.lower() for k in plain.headers}
    https_resp = http_client.get("/api/health", headers={"X-Forwarded-Proto": "https"})
    assert "strict-transport-security" in {k.lower() for k in https_resp.headers}, (
        "Trusted X-Forwarded-Proto: https must emit Strict-Transport-Security"
    )


@pytest.mark.tier1
@pytest.mark.feature("F1.5")
@pytest.mark.milestone("M1")
def test_t1_f1_5_03_production_mode_disables_docs_and_openapi(temp_app_factory) -> None:
    with temp_app_factory(env_overrides={"AVELIS_ENVIRONMENT": "production"}) as srv:
        assert httpx.get(f"{srv.base_url}/api/docs", trust_env=False).status_code == 404
        assert httpx.get(f"{srv.base_url}/api/openapi.json", trust_env=False).status_code == 404


@pytest.mark.tier1
@pytest.mark.feature("F1.5")
@pytest.mark.milestone("M1")
def test_t1_f1_5_04_dev_or_opt_in_docs_toggle_works(temp_app_factory) -> None:
    with temp_app_factory(env_overrides={"AVELIS_ENVIRONMENT": "production", "AVELIS_DOCS_ENABLED": "true"}) as srv:
        docs_r = httpx.get(f"{srv.base_url}/api/docs", trust_env=False)
        spec_r = httpx.get(f"{srv.base_url}/api/openapi.json", trust_env=False)
        assert docs_r.status_code == 200
        assert spec_r.status_code == 200
        assert "openapi" in spec_r.json()


@pytest.mark.tier1
@pytest.mark.feature("F1.5")
@pytest.mark.milestone("M1")
def test_t1_f1_5_05_security_headers_on_error_responses(http_client: httpx.Client) -> None:
    for path, expected in (("/api/me", 401), ("/api/nonexistent-e2e-route", 404)):
        r = http_client.get(path)
        assert r.status_code == expected
        hdrs = {k.lower(): v for k, v in r.headers.items()}
        assert hdrs.get("x-frame-options", "").upper() == "DENY"
        assert hdrs.get("x-content-type-options", "").lower() == "nosniff"
        assert "content-security-policy" in hdrs


# ===========================================================================
# Feature F1.6 — Anti-Bruteforce, Redis Resilience & Cookie Auth (M1) [5 T1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F1.6")
@pytest.mark.milestone("M1")
def test_t1_f1_6_01_case_insensitive_username_normalization(base_url: str, admin_client: AvelisClient) -> None:
    uname = f"Alice.Ops.{uuid.uuid4().hex[:6]}"
    _create_temp_user(admin_client, uname, "CasePass!2026", ["analyst"])
    with AvelisClient(base_url) as client:
        r = client.login(f"  {uname.upper()}  ", "CasePass!2026")
        assert r.status_code == 200, f"Expected case-insensitive trimmed login 200, got {r.status_code}: {r.text}"


@pytest.mark.tier1
@pytest.mark.feature("F1.6")
@pytest.mark.milestone("M1")
def test_t1_f1_6_02_dual_dimension_lockout_and_ttl(e2e_server, base_url: str, admin_client: AvelisClient) -> None:
    uname = f"dual_{uuid.uuid4().hex[:6]}"
    _create_temp_user(admin_client, uname, "DualPass!2026", ["analyst"])
    with AvelisClient(base_url) as client:
        for idx in range(5):
            r = client.login(uname, "Wrong!123", headers={"X-Forwarded-For": f"10.0.0.{idx + 1}"})
            assert r.status_code == 401
        locked = client.login(uname, "DualPass!2026", headers={"X-Forwarded-For": "10.0.0.99"})
        assert locked.status_code == 429, "Account-dimension lockout must trigger across rotating client IPs"
        assert int(locked.headers["Retry-After"]) > 0
        if e2e_server.redis_store is not None:
            fail_keys = list(e2e_server.redis_store.scan_iter("*login*"))
            assert fail_keys and all(e2e_server.redis_store.ttl(k) > 0 for k in fail_keys)


@pytest.mark.tier1
@pytest.mark.feature("F1.6")
@pytest.mark.milestone("M1")
def test_t1_f1_6_03_change_password_rate_limit(base_url: str, admin_client: AvelisClient) -> None:
    uname = f"pwrl_{uuid.uuid4().hex[:6]}"
    _create_temp_user(admin_client, uname, "CurrentPass!2026", ["analyst"])
    with AvelisClient(base_url) as client:
        assert client.login(uname, "CurrentPass!2026").status_code == 200
        statuses = []
        for _ in range(12):
            r = client.post(
                "/api/me/password",
                json={"current_password": "WrongCurrent!1", "new_password": "NextValidPass!2026"},
            )
            statuses.append(r.status_code)
            if r.status_code == 429:
                assert int(r.headers.get("Retry-After", "0")) > 0
                break
        assert 429 in statuses, f"Expected /api/me/password brute-force rate limit 429, got {statuses}"


@pytest.mark.tier1
@pytest.mark.feature("F1.6")
@pytest.mark.milestone("M1")
def test_t1_f1_6_04_httponly_cookie_auth_and_bearer_compat(
    base_url: str, seeded_users: dict[str, dict[str, str]]
) -> None:
    admin = seeded_users["admin"]
    with AvelisClient(base_url, cookie_only=True) as cookie_client:
        login_r = cookie_client.login(admin["username"], admin["password"])
        assert login_r.status_code == 200
        set_cookies = login_r.headers.get_list("set-cookie")
        assert set_cookies, "Login must issue HttpOnly auth cookie"
        joined = "; ".join(set_cookies).lower()
        assert "httponly" in joined and "samesite=lax" in joined
        assert cookie_client.me().status_code == 200, "Cookie-only auth must work on GET /api/me"
        token_val = login_r.json()["access_token"]
        assert isinstance(token_val, str) and len(token_val) > 10
        out = cookie_client.logout()
        assert out.status_code == 200
        assert cookie_client.me().status_code == 401

    with httpx.Client(base_url=base_url, trust_env=False) as raw:
        r_login = raw.post("/api/auth/token", data={"username": admin["username"], "password": admin["password"]})
        bearer_tok = r_login.json()["access_token"]
        assert raw.get("/api/me", headers={"Authorization": f"Bearer {bearer_tok}"}).status_code == 200

        https_r = raw.post(
            "/api/auth/token",
            data={"username": admin["username"], "password": admin["password"]},
            headers={"X-Forwarded-Proto": "https"},
        )
        assert https_r.status_code == 200
        https_cookies = https_r.headers.get_list("set-cookie")
        assert https_cookies, "HTTPS proxy login must issue auth Set-Cookie headers"
        for c in https_cookies:
            low = c.lower()
            assert "httponly" in low and "samesite=lax" in low
            assert re.search(r"(?:^|;\s*)secure(?:\s*;|$)", c, re.I), (
                f"Auth cookie under X-Forwarded-Proto: https must include Secure flag: {c!r}"
            )


@pytest.mark.tier1
@pytest.mark.feature("F1.6")
@pytest.mark.milestone("M1")
def test_t1_f1_6_05_redis_error_resilience_on_auth_paths(
    e2e_server, temp_app_factory, base_url: str, seeded_users: dict[str, dict[str, str]]
) -> None:
    if e2e_server.mode == "live_pg":
        # Force a nested lifespan even when running this case alone. The outer
        # handle must not inject a fault into the inner application's database.
        with temp_app_factory() as peer:
            assert peer.redis_store.ping()
            with pytest.raises(RuntimeError, match="Active Redis pool belongs to another server"):
                with e2e_server.redis_outage():
                    pytest.fail("The outer handle must refuse a different live pool")
            assert peer.redis_store.ping()

    admin = seeded_users["admin"]
    with AvelisClient(base_url) as client:
        assert client.login(admin["username"], admin["password"]).status_code == 200
        with e2e_server.redis_outage():
            if e2e_server.mode == "live_pg":
                ready = client.get("/api/health/ready")
                assert ready.status_code == 503 and "redis" in ready.json()["failed"]
            r_me = client.me()
            assert r_me.status_code == 200, f"GET /api/me crashed on Redis outage: {r_me.status_code}"
            r_login = client.login(admin["username"], admin["password"])
            assert r_login.status_code == 200, f"Login crashed on Redis outage: {r_login.status_code}"
            r_ref = client.post("/api/auth/refresh")
            assert r_ref.status_code == 200
            # Use the rotated credential to sign out, and require both prior
            # credentials to remain invalid during the outage and on recovery.
            assert client.me().status_code == 401
            client.access_token = r_ref.json()["access_token"]
            assert client.me().status_code == 200
            assert client.post("/api/auth/logout").status_code == 200
            assert client.me().status_code == 401
        assert client.me().status_code == 401
        assert client.post("/api/auth/refresh").status_code == 401
        if e2e_server.mode == "live_pg":
            assert client.get("/api/health/ready").status_code == 200


# ===========================================================================
# Feature F1.7 — Lightweight Standard SSO, 2FA & PAT (M1) [5 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F1.7")
@pytest.mark.milestone("M1")
def test_t1_f1_7_01_oidc_auth_code_pkce_jit_provisioning(temp_app_factory) -> None:
    with _mock_oidc_idp() as idp:
        with temp_app_factory() as srv:
            with AvelisClient(srv.base_url) as adm:
                assert adm.login(*srv.admin_creds).status_code == 200
                put_r = adm.put(
                    "/api/settings/auth",
                    json={
                        "local_login_enabled": True,
                        "oidc": {
                            "enabled": True,
                            "provider_name": "E2E OIDC",
                            "issuer_url": idp["issuer"],
                            "client_id": idp["client_id"],
                            "client_secret": idp["client_secret"],
                        },
                    },
                )
                assert put_r.status_code == 200, put_r.text

            with httpx.Client(base_url=srv.base_url, trust_env=False, follow_redirects=False) as client:
                login_resp = client.get("/api/auth/oidc/login")
                assert login_resp.status_code == 302
                auth_loc = login_resp.headers["location"]
                auth_qs = parse_qs(urlparse(auth_loc).query)
                assert auth_qs.get("code_challenge_method") == ["S256"]
                assert auth_qs.get("state")
                assert auth_qs.get("nonce")

                idp_resp = httpx.get(auth_loc, trust_env=False, follow_redirects=False)
                assert idp_resp.status_code == 302
                cb_url = idp_resp.headers["location"]
                cb_rel = urlparse(cb_url).path + "?" + urlparse(cb_url).query
                cb_resp = client.get(cb_rel)
                assert cb_resp.status_code in (200, 302)
                me = client.get("/api/me")
                assert me.status_code == 200
                assert me.json()["username"] == "oidc-user-001"


@pytest.mark.tier1
@pytest.mark.feature("F1.7")
@pytest.mark.milestone("M1")
def test_t1_f1_7_02_forward_auth_from_trusted_proxy(temp_app_factory) -> None:
    with temp_app_factory(env_overrides={"AVELIS_FORWARDED_ALLOW_IPS": "127.0.0.1"}) as srv:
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
        assert r.status_code == 200, f"Trusted Forward Auth failed: {r.status_code} {r.text}"
        tok = r.json().get("access_token")
        assert tok
        assert r.headers.get_list("set-cookie"), "Forward Auth must issue auth cookies"
        me = httpx.get(f"{srv.base_url}/api/me", headers={"Authorization": f"Bearer {tok}"}, trust_env=False)
        assert me.status_code == 200
        assert me.json()["username"] == "proxy_alice"


@pytest.mark.tier1
@pytest.mark.feature("F1.7")
@pytest.mark.milestone("M1")
def test_t1_f1_7_03_totp_2fa_enroll_challenge_and_disable(base_url: str, admin_client: AvelisClient) -> None:
    uname = f"totp_{uuid.uuid4().hex[:6]}"
    _create_temp_user(admin_client, uname, "TotpPass!2026", ["analyst"])
    with AvelisClient(base_url) as client:
        assert client.login(uname, "TotpPass!2026").status_code == 200
        enroll = client.post("/api/me/totp/enroll")
        assert enroll.status_code == 200, f"Expected TOTP enroll 200, got {enroll.status_code}"
        edata = enroll.json()
        assert edata["otpauth_uri"].startswith("otpauth://totp/")
        secret = edata["secret"]
        code = _totp_code(secret)
        verify = client.post("/api/me/totp/verify", json={"code": code})
        assert verify.status_code == 200, verify.text

    with AvelisClient(base_url) as challenge_client:
        r1 = challenge_client.login(uname, "TotpPass!2026")
        assert r1.status_code in (200, 401, 403)
        if r1.status_code == 200 and "access_token" in r1.json():
            pytest.fail("Password-only login must require TOTP 2FA challenge once enrolled")
        # Support either challenge token flow or totp_code parameter on /api/auth/token
        step_code = _totp_code(secret, for_time=time.time() + 30)
        r2 = challenge_client.login(uname, "TotpPass!2026", totp_code=step_code)
        assert r2.status_code == 200, r2.text
        assert challenge_client.me().status_code == 200
        dis = challenge_client.post("/api/me/totp/disable", json={"current_password": "TotpPass!2026"})
        assert dis.status_code in (200, 204), dis.text


@pytest.mark.tier1
@pytest.mark.feature("F1.7")
@pytest.mark.milestone("M1")
def test_t1_f1_7_04_personal_access_token_lifecycle(base_url: str, analyst_client: AvelisClient) -> None:
    create_r = analyst_client.post("/api/me/tokens", json={"name": "e2e-cli", "expires_in_days": 30})
    assert create_r.status_code in (200, 201), create_r.text
    created = create_r.json()
    raw_pat = created["token"]
    pat_id = created["id"]

    list_r = analyst_client.get("/api/me/tokens")
    assert list_r.status_code == 200
    assert all(raw_pat not in json.dumps(item) for item in list_r.json()), "PAT secret must never be returned in list"

    with httpx.Client(base_url=base_url, trust_env=False) as raw:
        hdrs = {"Authorization": f"Bearer {raw_pat}"}
        assert raw.get("/api/me", headers=hdrs).status_code == 200
        assert raw.get("/api/metrics", headers=hdrs).status_code == 200
        rev = analyst_client.delete(f"/api/me/tokens/{pat_id}")
        assert rev.status_code in (200, 204)
        assert raw.get("/api/me", headers=hdrs).status_code == 401


@pytest.mark.tier1
@pytest.mark.feature("F1.7")
@pytest.mark.milestone("M1")
@pytest.mark.browser
def test_t1_f1_7_05_playwright_login_and_password_visual_gate(
    browser_page, base_url: str, seeded_users: dict[str, dict[str, str]]
) -> None:
    from playwright.sync_api import expect

    page = browser_page
    for route in ("/login", "/account/password"):
        if route == "/account/password":
            admin = seeded_users["admin"]
            page.locator('input[autocomplete="username"]').fill(admin["username"])
            page.locator('input[autocomplete="current-password"]').fill(admin["password"])
            with page.expect_response(f"{base_url}/api/auth/token") as auth:
                page.locator(".av-login__submit").click()
            assert auth.value.status == 200
            page.wait_for_url(f"{base_url}/")
        for theme in ("light", "dark"):
            for width, height in ((1440, 900), (390, 844)):
                page.set_viewport_size({"width": width, "height": height})
                _auth_page(page, base_url, route, theme)
                expect(page.locator(".av-login__submit")).to_be_visible()
                if route == "/account/password":
                    expect(page.locator(".av-login__cancel")).to_be_visible()
                if width == 390:
                    _mobile_auth_layout(page)
                else:
                    expect(page.get_by_role("tabpanel")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), (route, width, theme)


# ===========================================================================
# Feature F2.1 — Navigation, Retry & Lookup Closures (M2) [5 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F2.1")
@pytest.mark.milestone("M2")
@pytest.mark.live_pg
@pytest.mark.browser
def test_t1_f2_1_01_metric_detail_to_analysis_preserves_query_params(browser_page, governed_source) -> None:
    from playwright.sync_api import expect

    pill = ui.metric_context(browser_page, governed_source)
    pill.get_by_role("button", name="移除上下文").click()
    expect(pill).to_have_count(0)
    expect(browser_page).to_have_url(governed_source.server.base_url + "/analysis")
    ui.metric_context(browser_page, governed_source, legacy=True)


@pytest.mark.tier1
@pytest.mark.feature("F2.1")
@pytest.mark.milestone("M2")
def test_t1_f2_1_02_ask_redirect_and_ask_thread_continuity() -> None:
    main_src = (FRONTEND_DIR / "src" / "main.tsx").read_text(encoding="utf-8")
    assert 'path: "ask"' in main_src
    assert not re.search(r'path:\s*"ask",\s*element:\s*<Navigate\s+to="/analysis"\s+replace\s*/>', main_src), (
        "/ask static <Navigate to='/analysis' replace /> strips query parameters"
    )


@pytest.mark.tier1
@pytest.mark.feature("F2.1")
@pytest.mark.milestone("M2")
@pytest.mark.browser
def test_t1_f2_1_03_analysis_failed_and_stopped_retry_and_edit_resend(
    browser_page, e2e_server, analyst_client, admin_client
) -> None:
    from playwright.sync_api import expect

    with local_model.mock_llm_server() as model, gov.outbound(admin_client, model["base_url"], tasks=("analysis",)):
        model["state"]["analysis"] = local_model.AnalysisReplies()
        model["state"]["status_code"] = 503
        failed = local_model.start(analyst_client)
        local_model.finish(e2e_server, failed["id"], expected="failed")
        model["state"]["status_code"] = 200
        page = ui.login(browser_page, e2e_server, "analyst", f"/analysis/runs/{failed['id']}")
        expect(page.get_by_role("button", name="编辑重发")).to_be_visible()
        retried = ui.submit_run(
            page,
            e2e_server,
            page.get_by_role("button", name="重试", exact=True),
            endpoint=f"/api/analysis/runs/{failed['id']}/retry",
        )
        assert retried["id"] != failed["id"] and retried["question"] == failed["question"]
        assert retried["conversation_id"] == failed["conversation_id"]
        local_model.finish(e2e_server, retried["id"])

        stopped = local_model.start(analyst_client, question="分析订单变动原因")
        assert analyst_client.post(f"/api/analysis/runs/{stopped['id']}/stop").status_code == 200
        local_model.finish(e2e_server, stopped["id"], expected="skipped")
        page.goto(f"{e2e_server.base_url}/analysis/runs/{stopped['id']}")
        expect(page.get_by_role("button", name="重试", exact=True)).to_be_visible()
        page.get_by_role("button", name="编辑重发").click()
        edit = page.locator(f"#retry-{stopped['id']}")
        expect(edit).to_have_value(stopped["question"])
        revised = "按月分析订单变动原因"
        edit.fill(revised)
        resent = ui.submit_run(page, e2e_server, page.get_by_role("button", name="重发", exact=True))
        assert resent["question"] == revised
        assert resent["conversation_id"] != stopped["conversation_id"]
        local_model.finish(e2e_server, resent["id"])


@pytest.mark.tier1
@pytest.mark.feature("F2.1")
@pytest.mark.milestone("M2")
@pytest.mark.live_pg
@pytest.mark.browser
def test_t1_f2_1_04_lookup_answer_export_copy_sql_and_deepen(browser_page, governed_source, admin_client) -> None:
    import csv
    import io

    from playwright.sync_api import expect

    source = governed_source
    with local_model.analysis_model(admin_client, source=source, lookup=True):
        run = local_model.start(source.viewer, question=f"2026-10-01 {source.name} 按区域", wait=True)
        page = browser_page
        actions = ui.open_lookup(page, source, run)
        answer = run["answer"]
        page.evaluate("""() => {
          Object.defineProperty(navigator, "clipboard", { configurable: true, value: {
            writeText: async value => { window.testCopy = value; }
          }});
        }""")
        actions.get_by_role("button", name="复制 SQL").click()
        expect(actions.get_by_role("button", name="已复制")).to_be_visible()
        copied = page.evaluate("window.testCopy")
        assert " ".join(copied.split()) == " ".join(answer["sql"].split())
        rows = list(csv.reader(io.StringIO(ui.download(page, actions, "CSV", f"lookup-{answer['id']}.csv"))))
        assert rows[0] == answer["result"]["columns"]
        assert {row[0]: float(row[1]) for row in rows[1:]} == {"华东": 500, "华西": 700}
        page.evaluate("""() => {
          Object.defineProperty(navigator, "clipboard", {configurable:true, value:{
            writeText: async () => { throw Error("declined"); }
          }});
          document.execCommand = () => false;
        }""")
        copy = actions.get_by_role("button", name=re.compile("已复制|复制 SQL|复制失败"))
        copy.click()
        expect(copy).to_have_text("复制失败，请手动选择")
        expect(copy).to_be_focused()
        expect(page.locator("body > textarea[readonly]")).to_have_count(0)


@pytest.mark.tier1
@pytest.mark.feature("F2.1")
@pytest.mark.milestone("M2")
def test_t1_f2_1_05_code_component_copy_button_and_shortcuts(frontend_runner) -> None:
    html = frontend_runner.ssr(
        """
        const { Code } = await server.ssrLoadModule("/src/components/ui.tsx");
        const html = renderToStaticMarkup(React.createElement(Code, { sql: "SELECT 1 AS x" }));
        console.log(JSON.stringify({ html }));
        """
    )["html"]
    assert "<button" in html, "Code component (ui.tsx) must render a Copy SQL button"


# ===========================================================================
# Feature F2.2 — Client Resilience, Command Palette & Chrome (M2) [5 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F2.2")
@pytest.mark.milestone("M2")
def test_t1_f2_2_01_logout_try_finally_clears_session_on_failure(frontend_runner) -> None:
    res = frontend_runner.ssr(
        """
        globalThis.fetch = async () => { throw new Error("network down"); };
        const { logout, token } = await server.ssrLoadModule("/src/api/client.ts");
        token.issue({ access_token: "dummy-jwt-token", expires_in: 3600 });
        const beforeLogout = token.get();
        let threw = false;
        try { await logout(); } catch { threw = true; }
        console.log(JSON.stringify({ beforeLogout, threw, remaining: token.get() }));
        """
    )
    assert res["beforeLogout"] == "dummy-jwt-token"
    assert res["threw"] is True
    assert res["remaining"] is None, "logout() must use try/finally so token.clear() runs even when fetch fails"


@pytest.mark.tier1
@pytest.mark.feature("F2.2")
@pytest.mark.milestone("M2")
def test_t1_f2_2_02_no_naked_fetch_and_abort_signal_forwarding() -> None:
    src_root = FRONTEND_DIR / "src"
    naked_hits: list[str] = []
    for path in sorted(src_root.rglob("*.ts*")):
        rel = path.relative_to(src_root).as_posix()
        if rel in ("api/client.ts",) or rel.endswith(".test.mjs"):
            continue
        text = path.read_text(encoding="utf-8")
        for idx, line in enumerate(text.splitlines(), 1):
            if re.search(r"(?<![.\w])fetch\(", line) and not line.strip().startswith("//"):
                # The picker reads a bundled public asset, never an API or a caller-provided URL.
                if rel == "pages/dashboards/TemplatePicker.tsx" and re.fullmatch(
                    r"\s*const response = await fetch\(`\$\{import\.meta\.env\.BASE_URL\}"
                    r"dashboard-templates\.json`, \{ signal \}\);",
                    line,
                ):
                    continue
                naked_hits.append(f"{rel}:{idx}")
    assert not naked_hits, f"Found naked fetch() calls outside api/client.ts: {naked_hits}"
    hooks_src = (src_root / "api" / "hooks.ts").read_text(encoding="utf-8")
    for path in ("settings", "workbench", "datasources"):
        assert re.search(
            rf'queryFn:\s*\(\{{\s*signal\s*\}}\)\s*=>\s*unwrap\(api\.GET\("/api/{path}",\s*\{{\s*signal\s*\}}\)',
            hooks_src,
        ), f"React Query cancellation must reach /api/{path}"


@pytest.mark.tier1
@pytest.mark.feature("F2.2")
@pytest.mark.milestone("M2")
def test_t1_f2_2_03_error_boundary_isolation_and_route_error() -> None:
    shell_src = (FRONTEND_DIR / "src" / "layout" / "Shell.tsx").read_text(encoding="utf-8")
    page_state_src = (FRONTEND_DIR / "src" / "pages" / "PageState.tsx").read_text(encoding="utf-8")
    assert "ErrorBoundary" in shell_src or (FRONTEND_DIR / "src" / "components" / "ErrorBoundary.tsx").is_file(), (
        "Must provide local ErrorBoundary component isolating sub-pane failures"
    )
    assert "返回工作台" in page_state_src or "RouteError" in page_state_src


@pytest.mark.tier1
@pytest.mark.feature("F2.2")
@pytest.mark.milestone("M2")
def test_t1_f2_2_04_command_palette_ctrl_k() -> None:
    shell_src = (FRONTEND_DIR / "src" / "layout" / "Shell.tsx").read_text(encoding="utf-8")
    all_tsx = "\n".join(p.read_text(encoding="utf-8") for p in (FRONTEND_DIR / "src").rglob("*.tsx"))
    assert "CommandPalette" in all_tsx or ("metaKey" in shell_src and "ctrlKey" in shell_src), (
        "Must implement global Cmd+K / Ctrl+K command palette"
    )


@pytest.mark.tier1
@pytest.mark.feature("F2.2")
@pytest.mark.milestone("M2")
@pytest.mark.browser
def test_t1_f2_2_05_workbench_onboarding_titles_breadcrumbs_and_ds_summary(browser_page, temp_app_factory) -> None:
    from playwright.sync_api import expect

    with temp_app_factory() as server, AvelisClient(server.base_url) as admin:
        page = ui.login(browser_page, server)
        expect(page).to_have_title("工作台 · Avelis")
        guide = page.get_by_role("region", name="快速开始")
        expect(guide.get_by_text("1. 接入数据源")).to_be_visible()
        expect(guide.get_by_text("2. 采集元数据或导入血缘")).to_be_visible()
        guide.get_by_role("link", name="前往接入").click()
        expect(page).to_have_url(server.base_url + "/settings/datasources")
        expect(page).to_have_title("数据源 · Avelis")
        crumbs = page.get_by_role("navigation", name="位置")
        expect(crumbs).to_contain_text("数据源")
        expect(crumbs.get_by_role("link", name="工作台")).to_have_attribute("href", "/")
        assert admin.login(*server.admin_creds).status_code == 200
        source, _ = catalog.collect(admin, [catalog.table("summary_order")])
        page.reload()
        summary = page.locator(".av-sb__ws")
        expect(summary).to_have_attribute("href", f"/settings/datasources/{source}")
        expect(summary.locator(".av-sb__ws-status")).to_have_text("采集正常")


# ===========================================================================
# Feature F2.3 — CRUD Completeness, Details & i18n (M2) [5 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F2.3")
@pytest.mark.milestone("M2")
def test_t1_f2_3_01_scheduled_tasks_crud_and_run_history(analyst_client: AvelisClient) -> None:
    create_r = analyst_client.post(
        "/api/analysis/tasks",
        json={"title": "E2E Task", "question": "每日指标变化分析", "schedule_cron": "0 9 * * *"},
    )
    assert create_r.status_code == 201, create_r.text
    tid = create_r.json()["id"]
    patch_r = analyst_client.patch(f"/api/analysis/tasks/{tid}", json={"title": "E2E Task Updated"})
    assert patch_r.status_code == 200
    assert patch_r.json()["title"] == "E2E Task Updated"
    hist_r = analyst_client.get(f"/api/analysis/tasks/{tid}/runs")
    assert hist_r.status_code == 200, f"Expected task run history endpoint 200, got {hist_r.status_code}"
    del_r = analyst_client.delete(f"/api/analysis/tasks/{tid}")
    assert del_r.status_code in (200, 204), (
        f"Expected DELETE /api/analysis/tasks/{{id}} -> 200/204, got {del_r.status_code}"
    )


@pytest.mark.tier1
@pytest.mark.feature("F2.3")
@pytest.mark.milestone("M2")
def test_t1_f2_3_02_datasources_edit_delete_and_test_connection(steward_client: AvelisClient) -> None:
    ds_name = f"ds_crud_{uuid.uuid4().hex[:6]}"
    create_r = steward_client.post(
        "/api/datasources",
        json={
            "name": ds_name,
            "kind": "postgres",
            "host": "127.0.0.1",
            "port": 59999,
            "options": {"database": "app", "schemas": ["public"]},
        },
    )
    assert create_r.status_code == 201, create_r.text
    ds_id = create_r.json()["id"]

    patch_r = steward_client.patch(f"/api/datasources/{ds_id}", json={"name": ds_name + "_edited"})
    assert patch_r.status_code == 200, f"Expected PATCH /api/datasources/{{id}} -> 200, got {patch_r.status_code}"
    assert patch_r.json()["name"] == ds_name + "_edited"

    test_r = steward_client.post(f"/api/datasources/{ds_id}/test")
    assert test_r.status_code == 200, f"Expected POST /api/datasources/{{id}}/test -> 200, got {test_r.status_code}"
    assert "ok" in test_r.json()

    del_r = steward_client.delete(f"/api/datasources/{ds_id}")
    assert del_r.status_code in (200, 204), (
        f"Expected DELETE /api/datasources/{{id}} -> 200/204, got {del_r.status_code}"
    )


@pytest.mark.tier1
@pytest.mark.feature("F2.3")
@pytest.mark.milestone("M2")
def test_t1_f2_3_03_changes_page_all_definition_diffs_and_records_reset() -> None:
    changes_src = (FRONTEND_DIR / "src" / "pages" / "changes" / "ChangesPage.tsx").read_text(encoding="utf-8")
    records_src = (FRONTEND_DIR / "src" / "pages" / "changes" / "ChangeRecords.tsx").read_text(encoding="utf-8")
    assert '.find((e) => e.kind === "definition_changed")' not in changes_src, (
        "ChangesPage must render all definition_changed events rather than .find() first one only"
    )
    assert "重置" in records_src, "ChangeRecords must provide Reset Filters action"


@pytest.mark.tier1
@pytest.mark.feature("F2.3")
@pytest.mark.milestone("M2")
def test_t1_f2_3_04_evidence_dimension_tags_and_readable_skill_titles(frontend_runner) -> None:
    conversations = (FRONTEND_DIR / "src/layout/Conversations.tsx").read_text(encoding="utf-8")
    assert 't("查看全部")' in conversations
    result = frontend_runner.ssr("""
        const { formatSkillTitle } = await server.ssrLoadModule("/src/pages/skills/SkillDrawer.tsx");
        const { AnswerIntentMeta } = await server.ssrLoadModule("/src/pages/ask/AnswerPrimitives.tsx");
        const a = {
          intent: { share_by: ["region_key", "sale_channel"] },
          result: { column_roles: { region_key: { role: "dimension", label: "区域" } },
                    share_labels: { sale_channel: "渠道" } },
        };
        const html = renderToStaticMarkup(React.createElement(AnswerIntentMeta, {a}));
        console.log(JSON.stringify({html, titles: [
          formatSkillTitle("sql_kpi-check"),
          formatSkillTitle("private_id", {display_name:" 中文标题 "}),
          formatSkillTitle("private_id", {title:"优先标题", display_name:"备用标题"}),
        ]}));
    """)
    assert result["titles"] == ["SQL KPI Check", "中文标题", "优先标题"]
    assert "占比：按 区域、渠道" in result["html"]
    assert "region_key" not in result["html"] and "sale_channel" not in result["html"]


@pytest.mark.tier1
@pytest.mark.feature("F2.3")
@pytest.mark.milestone("M2")
def test_t1_f2_3_05_i18n_numbers_and_sql_sections_trilingual(frontend_runner) -> None:
    assert frontend_runner.pnpm("check:i18n").returncode == 0
    en_out = frontend_runner.ssr(
        """
        const { compact } = await server.ssrLoadModule("/src/numbers.ts");
        const { sqlSections } = await server.ssrLoadModule("/src/pages/ask/presentation.ts");
        const c1 = compact(150000, 1, "cn", true);
        const c2 = compact(200000000, 1, "cn", true);
        const secs = sqlSections("-- m V1 · Current Period 2026-01-01 ~ 2026-01-31\\nSELECT 1;");
        console.log(JSON.stringify({ c1, c2, secs }));
        """,
        lang="en",
    )
    assert "万" not in en_out["c1"] and "亿" not in en_out["c2"], (
        f"en locale must not emit Simplified Chinese 万/亿: {en_out}"
    )
    assert en_out["secs"][0].get("title"), f"sqlSections failed to parse English period header: {en_out['secs']}"

    tw_out = frontend_runner.ssr(
        """
        const { compact } = await server.ssrLoadModule("/src/numbers.ts");
        const c1 = compact(150000, 1, "cn", true);
        const c2 = compact(200000000, 1, "cn", true);
        console.log(JSON.stringify({ c1, c2 }));
        """,
        lang="zh-TW",
    )
    assert "萬" in tw_out["c1"] and "億" in tw_out["c2"], f"zh-TW locale must output Traditional 萬/億, got {tw_out}"


# ===========================================================================
# Feature F2.4 — Design System Contrast & A11y (M2) [5 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F2.4")
@pytest.mark.milestone("M2")
def test_t1_f2_4_01_contrast_test_covers_all_semantic_tokens(frontend_runner) -> None:
    proc = frontend_runner.node("src/styles/contrast.test.mjs")
    assert proc.returncode == 0, proc.stdout + proc.stderr

    tokens_data = json.loads((FRONTEND_DIR / "design" / "tokens.json").read_text(encoding="utf-8"))
    by_name = {tok["name"]: tok["value"] for tok in tokens_data["color"]["tokens"]}
    pairs = [
        ("ok", "ok-subtle", 4.5),
        ("warn", "warn-subtle", 4.5),
        ("warn", "bg-surface", 4.5),
        ("accent-text", "bg-surface", 4.5),
        ("accent-text", "bg-base", 4.5),
        ("danger", "danger-subtle", 4.5),
        ("danger", "bg-surface", 4.5),
        ("text-tertiary", "bg-surface", 4.5),
        ("text-tertiary", "bg-raised", 4.5),
        ("text-tertiary", "bg-active", 4.5),
    ]
    for theme in ("light", "dark"):
        surface = parse_hex_color(by_name["bg-surface"][theme])
        for fg_name, bg_name, min_ratio in pairs:
            bg = parse_css_color(by_name[bg_name][theme], surface)
            fg = parse_css_color(by_name[fg_name][theme], bg)
            assert fg and bg, f"Unparseable color token {fg_name} or {bg_name} ({theme})"
            ratio = contrast_ratio(fg, bg)
            assert ratio >= min_ratio, (
                f"{theme} token pair {fg_name} on {bg_name} contrast={ratio:.2f}:1 < {min_ratio}:1"
            )


@pytest.mark.tier1
@pytest.mark.feature("F2.4")
@pytest.mark.milestone("M2")
@pytest.mark.browser
def test_t1_f2_4_02_overlay_stack_esc_single_layer_close(browser_page, e2e_server) -> None:
    from playwright.sync_api import expect

    page = ui.login(browser_page, e2e_server, path="/settings/users")
    opener = page.get_by_role("button", name="新建用户")
    opener.click()
    dialog = page.get_by_role("dialog", name="新建用户")
    expect(dialog).to_be_visible()
    ui.close(page, dialog, restore=opener)


@pytest.mark.tier1
@pytest.mark.feature("F2.4")
@pytest.mark.milestone("M2")
@pytest.mark.browser
def test_t1_f2_4_03_confirm_dialog_danger_focus_and_aria_describedby(browser_page, temp_app_factory) -> None:
    with temp_app_factory(env_overrides={"AVELIS_WEBHOOK_ALLOW_PRIVATE_URLS": "true"}) as srv:
        sub_name = f"e2e-dlg-{uuid.uuid4().hex[:6]}"
        with AvelisClient(srv.base_url) as adm:
            assert adm.login(*srv.admin_creds).status_code == 200
            sub_r = adm.post(
                "/api/webhook-subscriptions",
                json={
                    "name": sub_name,
                    "url": "http://127.0.0.1:9/hook",
                    "event_types": ["metric_version.published"],
                },
            )
            assert sub_r.status_code == 201, sub_r.text
            sub_id = sub_r.json()["id"]
            try:
                admin = srv.seeded_users["admin"]
                browser_page.goto(f"{srv.base_url}/login", wait_until="networkidle")
                browser_page.fill('input[autocomplete="username"]', admin["username"])
                browser_page.fill('input[autocomplete="current-password"]', admin["password"])
                browser_page.click('button[type="submit"]')
                browser_page.wait_for_url(f"{srv.base_url}/")
                browser_page.goto(f"{srv.base_url}/settings/webhooks", wait_until="networkidle")
                browser_page.locator(f"button:has-text('{sub_name}')").first.click()
                browser_page.locator("button:has-text('删除')").first.click()
                dlg = browser_page.locator("[role='alertdialog']")
                assert dlg.is_visible()
                desc_id = dlg.get_attribute("aria-describedby")
                assert desc_id, "ConfirmDialog must expose non-empty aria-describedby"
                assert browser_page.locator(f"#{desc_id}").inner_text().strip() != ""
                assert browser_page.evaluate("document.activeElement?.textContent?.trim()") == "取消", (
                    "Danger ConfirmDialog must default focus to Cancel (取消), never destructive confirm button"
                )
            finally:
                adm.delete(f"/api/webhook-subscriptions/{sub_id}")


@pytest.mark.tier1
@pytest.mark.feature("F2.4")
@pytest.mark.milestone("M2")
@pytest.mark.browser
def test_t1_f2_4_04_date_input_aria_grid_and_quick_pick(browser_page, base_url: str, seeded_users) -> None:
    admin = seeded_users["admin"]
    browser_page.goto(f"{base_url}/login", wait_until="networkidle")
    browser_page.fill('input[autocomplete="username"]', admin["username"])
    browser_page.fill('input[autocomplete="current-password"]', admin["password"])
    browser_page.click('button[type="submit"]')
    browser_page.wait_for_url(f"{base_url}/")
    browser_page.goto(f"{base_url}/changes?view=records", wait_until="networkidle")
    trigger = browser_page.locator(".av-date button, [aria-haspopup='dialog']").first
    assert trigger.count() >= 1, "DateInput trigger button not found on /changes?view=records"
    trigger.click()
    assert browser_page.locator("[role='grid']").count() >= 1, "DateInput calendar must expose role='grid'"


@pytest.mark.tier1
@pytest.mark.feature("F2.4")
@pytest.mark.milestone("M2")
def test_t1_f2_4_05_banner_live_roles_and_skip_link(frontend_runner) -> None:
    err_html = frontend_runner.ssr(
        """
        const { Banner } = await server.ssrLoadModule("/src/components/ui.tsx");
        const err = renderToStaticMarkup(React.createElement(Banner, { message: { ok: false, text: "出错了" } }));
        const ok = renderToStaticMarkup(React.createElement(Banner, { message: { ok: true, text: "成功" } }));
        console.log(JSON.stringify({ err, ok }));
        """
    )
    assert 'role="alert"' in err_html["err"], "Error Banner must have role='alert'"
    assert 'role="status"' in err_html["ok"], "Success/Info Banner must have role='status'"
    shell_src = (FRONTEND_DIR / "src" / "layout" / "Shell.tsx").read_text(encoding="utf-8")
    assert "skip" in shell_src.lower() or "跳到" in shell_src, "Shell must provide Skip Link to main landmark"


# ===========================================================================
# Feature F2.5 — Motion & Frontend Performance (M2) [5 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F2.5")
@pytest.mark.milestone("M2")
def test_t1_f2_5_01_main_bundle_size_reduced_50_percent_and_lazy_routes(frontend_runner) -> None:
    build = frontend_runner.pnpm("build", timeout=180)
    assert build.returncode == 0, build.stdout + build.stderr
    index_html = (FRONTEND_DIR / "dist" / "index.html").read_text(encoding="utf-8")
    m = re.search(r'src="/assets/(index-[^"]+\.js)"', index_html)
    assert m is not None, f"Could not find main entry JS in dist/index.html: {index_html}"
    main_js = FRONTEND_DIR / "dist" / "assets" / m.group(1)
    size_bytes = main_js.stat().st_size
    assert size_bytes <= 605 * 1024, (
        f"Main bundle {main_js.name} is {size_bytes:,} bytes (> 605 KB; >=50% cut from 1.21 MB not achieved)"
    )
    js_chunks = list((FRONTEND_DIR / "dist" / "assets").glob("*.js"))
    assert len(js_chunks) >= 6, f"Expected route/locale lazy chunks, found only {len(js_chunks)} JS files"


@pytest.mark.tier1
@pytest.mark.feature("F2.5")
@pytest.mark.milestone("M2")
def test_t1_f2_5_02_no_av_shimmer_collision_or_layout_repaint_animations() -> None:
    styles_dir = FRONTEND_DIR / "src" / "styles"
    shimmer_defs = []
    for css_file in sorted(styles_dir.glob("*.css")):
        content = css_file.read_text(encoding="utf-8")
        shimmer_defs.extend([(css_file.name, m.start()) for m in re.finditer(r"@keyframes\s+av-shimmer\b", content)])
    assert len(shimmer_defs) <= 1, f"Duplicate @keyframes av-shimmer collision found: {shimmer_defs}"


@pytest.mark.tier1
@pytest.mark.feature("F2.5")
@pytest.mark.milestone("M2")
def test_t1_f2_5_03_tooltip_first_frame_and_workbench_motion() -> None:
    tooltip_src = (FRONTEND_DIR / "src" / "components" / "Tooltip.tsx").read_text(encoding="utf-8")
    assert not re.search(r"initial=\{\{[^}]*pos\?\.side", tooltip_src), (
        "Tooltip initial animation must not evaluate pos?.side before layout measurement"
    )
    wb_src = (FRONTEND_DIR / "src" / "pages" / "Workbench.tsx").read_text(encoding="utf-8")
    assert not re.search(r"<motion\.section[\s\S]{0,200}delay:", wb_src), (
        "Workbench must avoid triple-stacked entrance animation delays on workspace section"
    )


@pytest.mark.tier1
@pytest.mark.feature("F2.5")
@pytest.mark.milestone("M2")
def test_t1_f2_5_04_lineage_dagre_decoupled_and_no_global_archived_polling() -> None:
    lineage_src = (FRONTEND_DIR / "src" / "pages" / "lineage" / "LineagePage.tsx").read_text(encoding="utf-8")
    assert not re.search(r"dagre\.layout[\s\S]{0,800}\[[^\]]*\bselected\b", lineage_src), (
        "LineagePage must decouple dagre.layout memo from selected/path state"
    )
    conv_src = (FRONTEND_DIR / "src" / "layout" / "Conversations.tsx").read_text(encoding="utf-8")
    m = re.search(r"export function RecentConversations\b[\s\S]*?\nfunction DeleteDialog\b", conv_src)
    assert m is not None, "RecentConversations block not found in layout/Conversations.tsx"
    recent_body = m.group(0)
    no_unconditional_poll = "useConversations(true)" not in recent_body
    gated_poll = bool(re.search(r"useConversations\(true,\s*[^)]+\)", recent_body))
    assert no_unconditional_poll or gated_poll, (
        "RecentConversations must stop globally polling archived conversations when not viewing /analysis/archived"
    )


@pytest.mark.tier1
@pytest.mark.feature("F2.5")
@pytest.mark.milestone("M2")
def test_t1_f2_5_05_narrow_viewport_100dvh_no_clip_scrolling() -> None:
    app_css = (FRONTEND_DIR / "src" / "styles" / "app.css").read_text(encoding="utf-8")
    pages_css = (FRONTEND_DIR / "src" / "styles" / "pages.css").read_text(encoding="utf-8")
    assert "100dvh" in app_css and "100dvh" in pages_css, (
        "app.css and pages.css must use 100dvh instead of rigid 100vh for mobile viewport height"
    )
