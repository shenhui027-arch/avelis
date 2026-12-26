"""Opaque-box HTTP, Cookie/Bearer, and SSE client wrapper built on httpx."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import httpx


class AvelisClient:
    """Opaque-box HTTP client supporting Cookie jar, Bearer token, and SSE streaming."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 15.0,
        cookie_only: bool = False,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.cookie_only = cookie_only
        self.access_token: str | None = None
        self.client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            trust_env=False,
            follow_redirects=False,
            headers=headers or {},
        )

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> AvelisClient:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def _auth_headers(self, *, auth: bool, headers: dict[str, str] | None = None) -> dict[str, str]:
        merged = dict(headers or {})
        if auth and self.access_token and not self.cookie_only and "Authorization" not in merged:
            merged["Authorization"] = f"Bearer {self.access_token}"
        return merged

    def login(
        self,
        username: str,
        password: str,
        *,
        remember_me: bool | None = None,
        totp_code: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        form: dict[str, Any] = {"username": username, "password": password}
        if remember_me is not None:
            form["remember_me"] = "true" if remember_me else "false"
        if totp_code is not None:
            form["totp_code"] = totp_code
        resp = self.client.post("/api/auth/token", data=form, headers=headers)
        if resp.status_code == 200:
            payload = resp.json()
            if "access_token" in payload:
                self.access_token = payload["access_token"]
        return resp

    def logout(self) -> httpx.Response:
        resp = self.post("/api/auth/logout")
        self.access_token = None
        return resp

    def me(self, **kwargs: Any) -> httpx.Response:
        return self.get("/api/me", **kwargs)

    def request(
        self,
        method: str,
        path: str,
        *,
        auth: bool = True,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        return self.client.request(method, path, headers=self._auth_headers(auth=auth, headers=headers), **kwargs)

    def get(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.request("POST", path, **kwargs)

    def put(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.request("PUT", path, **kwargs)

    def patch(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.request("PATCH", path, **kwargs)

    def delete(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.request("DELETE", path, **kwargs)

    def options(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.request("OPTIONS", path, **kwargs)

    def stream_sse(
        self,
        method: str,
        path: str,
        *,
        auth: bool = True,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> Iterator[dict[str, Any]]:
        hdrs = self._auth_headers(auth=auth, headers=headers)
        hdrs.setdefault("Accept", "text/event-stream")
        with self.client.stream(method, path, headers=hdrs, **kwargs) as resp:
            resp.raise_for_status()
            event_name = "message"
            data_lines: list[str] = []
            event_id: str | None = None
            for raw_line in resp.iter_lines():
                if raw_line == "":
                    if data_lines:
                        raw_data = "\n".join(data_lines)
                        try:
                            parsed = json.loads(raw_data)
                        except json.JSONDecodeError:
                            parsed = raw_data
                        yield {"event": event_name, "data": parsed, "id": event_id}
                    event_name = "message"
                    data_lines = []
                    event_id = None
                    continue
                if raw_line.startswith(":"):
                    continue
                if raw_line.startswith("event:"):
                    event_name = raw_line[6:].strip()
                elif raw_line.startswith("data:"):
                    data_lines.append(raw_line[5:].lstrip())
                elif raw_line.startswith("id:"):
                    event_id = raw_line[3:].strip()
