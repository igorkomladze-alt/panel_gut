from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import AgentSettings
from app.main import create_agent_app


def _client(name: str) -> dict[str, str | bool]:
    return {
        "id": f"id-{name}",
        "name": name,
        "sub_token": f"tok_{name}_123456",
        "enabled": True,
    }


def _app(tmp_path: Path) -> TestClient:
    cfg = AgentSettings(
        data_dir=tmp_path,
        host_data_dir=tmp_path,
        docker_binary="__nonexistent_docker__",
        allow_unauthenticated=True,
    )
    return TestClient(create_agent_app(cfg))


def test_older_client_revision_does_not_replace_a_newer_snapshot(tmp_path: Path) -> None:
    with _app(tmp_path) as client:
        newer = client.post(
            "/api/clients/sync",
            json={"clients": [_client("newer")], "restart_services": False, "revision": 2},
        )
        assert newer.status_code == 200, newer.text
        assert newer.json()["applied"] is True
        assert newer.json()["applied_revision"] == 2

        older = client.post(
            "/api/clients/sync",
            json={"clients": [_client("older")], "restart_services": False, "revision": 1},
        )
        assert older.status_code == 200, older.text
        body = older.json()
        assert body["stale"] is True
        assert body["saved"] is False
        assert body["applied_revision"] == 2
        assert [item["name"] for item in client.get("/api/clients").json()] == ["newer"]

    with _app(tmp_path) as restarted:
        assert [item["name"] for item in restarted.get("/api/clients").json()] == ["newer"]
        again = restarted.post(
            "/api/clients/sync",
            json={"clients": [_client("older")], "restart_services": False, "revision": 1},
        )
        assert again.json()["stale"] is True
        assert [item["name"] for item in restarted.get("/api/clients").json()] == ["newer"]


def test_failed_apply_does_not_advance_applied_revision(tmp_path: Path) -> None:
    with _app(tmp_path) as client:
        failed = client.post(
            "/api/clients/sync",
            json={"clients": [_client("held")], "restart_services": True, "revision": 4},
        )
        assert failed.status_code == 200, failed.text
        body = failed.json()
        assert body["applied"] is False
        assert body["accepted_revision"] == 4
        assert body["applied_revision"] == 0

        late = client.post(
            "/api/clients/sync",
            json={"clients": [_client("late")], "restart_services": False, "revision": 3},
        )
        assert late.json()["stale"] is True
        assert [item["name"] for item in client.get("/api/clients").json()] == ["held"]

        recovered = client.post(
            "/api/clients/sync",
            json={"clients": [_client("held")], "restart_services": False, "revision": 4},
        )
        assert recovered.json()["applied"] is True
        assert recovered.json()["applied_revision"] == 4
