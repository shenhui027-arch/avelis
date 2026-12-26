"""Public collection lifecycle and stable evidence for incremental writes."""

from __future__ import annotations

from uuid import uuid4


def table(name, **params):
    return {
        "catalog": "default_catalog",
        "db": "scope_db",
        "name": name,
        "kind": "table",
        "columns": [{"name": "n", "data_type": "INT"}],
        **params,
    }


def collect(client, assets, *, source=None):
    options = {"databases": ["scope_db"], "assets": assets}
    if source is None:
        response = client.post(
            "/api/datasources",
            json={
                "name": "scope_" + uuid4().hex[:8],
                "kind": "fake",
                "host": "127.0.0.1",
                "port": 9030,
                "options": options,
            },
            timeout=60,
        )
        assert response.status_code == 201, response.status_code
        source = response.json()["id"]
    else:
        response = client.patch(f"/api/datasources/{source}", json={"options": options}, timeout=60)
        assert response.status_code == 200, response.status_code
    run = client.post(f"/api/datasources/{source}/collect?wait=true", timeout=360)
    assert run.status_code == 200, run.text[:300]
    assert run.json()["status"] == "succeeded", run.json()["status"]
    return source, run.json()


def inventory(client, source, *, include_deleted=False):
    response = client.get("/api/assets", params={"datasource_id": source, "include_deleted": include_deleted})
    assert response.status_code == 200
    return {a["qualified"].split(".")[-1]: a for a in response.json()}


def fingerprints(server):
    from avelis.collect import service

    with server.db_handle.factory() as session:
        return {k: (fp.id, fp.fingerprint) for k, fp in service.current_fingerprints(session).items()}
