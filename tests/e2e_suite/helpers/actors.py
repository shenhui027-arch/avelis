"""Provision local test users via the public, mandatory first-login flow."""

from __future__ import annotations

import secrets
from typing import Any

from helpers.client import AvelisClient


def create_user(
    admin_client: AvelisClient,
    username: str,
    password: str,
    roles: list[str],
    *,
    must_change: bool = False,
) -> dict[str, Any]:
    """Return the new user, ready for login unless a test exercises first login itself."""
    temporary = password if must_change else secrets.token_hex(24)
    created = admin_client.post(
        "/api/users",
        json={
            "username": username,
            "display_name": f"User {username}",
            "password": temporary,
            "roles": roles,
            # Old clients could send false. It must never opt a new account out.
            "must_change_password": must_change,
        },
    )
    assert created.status_code == 201, created.status_code
    row = created.json()
    assert row["must_change_password"] is True
    if must_change:
        return row
    with AvelisClient(admin_client.base_url) as actor:
        first = actor.login(username, temporary)
        assert first.status_code == 200 and first.json()["must_change_password"] is True
        completion = actor.post("/api/me/password", json={"current_password": temporary, "new_password": password})
        assert completion.status_code == 200 and completion.json()["must_change_password"] is False
    ready = next(user for user in admin_client.get("/api/users").json() if user["id"] == row["id"])
    assert ready["must_change_password"] is False
    return ready
