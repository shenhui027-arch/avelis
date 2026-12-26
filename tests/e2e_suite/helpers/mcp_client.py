"""Public OAuth consent and MCP requests against the isolated application."""

from __future__ import annotations

import base64
import hashlib
import os
import urllib.parse
import uuid

import httpx
from mcp_types import CLIENT_CAPABILITIES_META_KEY, CLIENT_INFO_META_KEY, PROTOCOL_VERSION_META_KEY

from helpers.client import AvelisClient

VERSION = "2026-07-28"


def authorize(base_url: str, user_client: AvelisClient, scope: str) -> str:
    """Register an OAuth 2.1 public client and execute Auth Code + PKCE + consent approval."""
    state = uuid.uuid4().hex
    redirect_uri = "http://127.0.0.1:19999/callback"
    reg = httpx.post(
        f"{base_url}/oauth/register",
        json={
            "client_name": f"e2e-mcp-{uuid.uuid4().hex[:6]}",
            "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "scope": scope,
        },
        trust_env=False,
        timeout=10.0,
    )
    assert reg.status_code in (200, 201)
    client_id = reg.json()["client_id"]

    verifier = base64.urlsafe_b64encode(os.urandom(32)).rstrip(b"=").decode("ascii")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    resource = f"{base_url}/mcp"

    auth_resp = httpx.get(
        f"{base_url}/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": scope,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": resource,
        },
        follow_redirects=False,
        trust_env=False,
        timeout=10.0,
    )
    assert auth_resp.status_code == 302
    loc_qs = urllib.parse.parse_qs(urllib.parse.urlparse(auth_resp.headers["location"]).query)
    ticket = loc_qs["ticket"][0]

    approve = user_client.post(f"/api/oauth/consent/{ticket}/approve")
    assert approve.status_code == 200
    redirect_to = approve.json()["redirect_to"]
    callback = urllib.parse.urlsplit(redirect_to)
    assert callback._replace(query="").geturl() == redirect_uri
    params = urllib.parse.parse_qs(callback.query)
    assert params["state"] == [state]
    code = params["code"][0]

    tok_resp = httpx.post(
        f"{base_url}/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier,
            "resource": resource,
        },
        trust_env=False,
        timeout=10.0,
    )
    assert tok_resp.status_code == 200
    return tok_resp.json()["access_token"]


def initialize(base_url: str, token: str, requested: str) -> str:
    """Check the legacy handshake, including clients offering a stateless version."""
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"}
    # The modern protocol has no initialize method. Legacy clients may still advertise it in the body.
    if requested != VERSION:
        headers["Mcp-Protocol-Version"] = requested
    response = httpx.post(
        f"{base_url}/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": requested,
                "capabilities": {},
                "clientInfo": {"name": "e2e-mcp", "version": "1.0"},
            },
        },
        trust_env=False,
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == 1 and payload["jsonrpc"] == "2.0" and "error" not in payload
    assert "Mcp-Session-Id" not in response.headers
    negotiated = payload["result"]["protocolVersion"]
    assert response.headers["Mcp-Protocol-Version"] == negotiated
    return negotiated


def modern_request(base_url: str, token: str, *, ask: dict | None = None) -> httpx.Response:
    """Send a stateless tools/list or ask_metric request with consistent headers and metadata."""
    method = "tools/list" if ask is None else "tools/call"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
        "Accept-Language": "zh-CN",
        "Mcp-Protocol-Version": VERSION,
        "Mcp-Method": method,
    }
    params = {
        "_meta": {
            PROTOCOL_VERSION_META_KEY: VERSION,
            CLIENT_CAPABILITIES_META_KEY: {},
            CLIENT_INFO_META_KEY: {"name": "e2e-mcp", "version": "1"},
        }
    }
    if ask is not None:
        headers["Mcp-Name"] = "ask_metric"
        params.update(name="ask_metric", arguments=ask)
    response = httpx.post(
        f"{base_url}/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 2, "method": method, "params": params},
        trust_env=False,
    )
    assert response.headers["Mcp-Protocol-Version"] == VERSION
    assert "Mcp-Session-Id" not in response.headers
    return response


def result(response: httpx.Response) -> dict:
    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == 2 and payload["jsonrpc"] == "2.0" and "error" not in payload
    return payload["result"]
