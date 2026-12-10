from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.config import Settings
from app.db import CascadeRepository, RemoteCleanupRepository
from app.db.models import TunnelStatus
from app.main import create_app


def _make_app(tmp_path: Path):
    return create_app(
        Settings(
            db_path=tmp_path / "panel.db",
            ssh_config_path=tmp_path / "ssh_config",
            backups_dir=tmp_path / "backups",
            stats_poll_interval_seconds=0.0,
        )
    )


def test_unreachable_exit_is_cleaned_after_it_reconnects(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    calls: list[tuple[int, str, str]] = []
    ports: dict[str, int] = {}

    async def fake_request(local_port: int, method: str, path: str, json_body: Any = None, **kwargs: Any):
        calls.append((local_port, method, path))
        if path == "api/clients/stats":
            return []
        return {"ok": True}

    async def refuse_connect(server_id: str, alias: str, remote_port: int = 7777) -> TunnelStatus:
        return TunnelStatus(server_id=server_id, state="error", last_error="ssh timed out")

    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        entry = http.post("/api/servers", json={"name": "Entry", "ssh_alias": "lab-entry"}).json()
        exit_ = http.post("/api/servers", json={"name": "Exit", "ssh_alias": "lab-exit"}).json()
        created = http.post(
            "/api/cascades",
            json={"name": "RU-EU", "entry_server_id": entry["id"], "exit_server_id": exit_["id"]},
        )
        assert created.status_code == 201, created.text
        cascade = created.json()
        assert CascadeRepository(app.state.repo.db).set_status(cascade["id"], "active") is not None
        ports[entry["id"]] = 17701

        listed = http.get(f"/api/servers/{entry['id']}/cascade-dependencies")
        assert listed.status_code == 200
        assert listed.json()[0]["role"] == "entry"

        with (
            patch.object(app.state.tunnels, "get_local_port", side_effect=lambda sid: ports.get(sid)),
            patch.object(app.state.tunnels, "connect", side_effect=refuse_connect),
            patch.object(app.state.proxy, "request", side_effect=fake_request),
        ):
            deleted = http.delete(f"/api/cascades/{cascade['id']}")
            assert deleted.status_code == 200, deleted.text
            queued = RemoteCleanupRepository(app.state.repo.db).list_pending()
            assert [(job["server_id"], job["action"]) for job in queued] == [
                (exit_["id"], "clear_cascade_exit")
            ]
            assert not any(path == "api/stack/config" and port == 17702 for port, _method, path in calls)

            ports[exit_["id"]] = 17702
            calls.clear()
            polled = http.post(f"/api/servers/{exit_['id']}/poll-stats")
            assert polled.status_code == 200, polled.text

        remaining = RemoteCleanupRepository(app.state.repo.db).list_pending()
        assert remaining == []
        assert (17702, "PUT", "api/stack/config") in calls
        assert (17702, "POST", "api/services/xray/action") in calls


def test_deleting_an_entry_server_queues_cleanup_of_an_offline_exit(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    ports: dict[str, int] = {}

    async def fake_request(local_port: int, method: str, path: str, json_body: Any = None, **kwargs: Any):
        if path == "api/clients/stats":
            return []
        return {"ok": True}

    async def refuse_connect(server_id: str, alias: str = "", remote_port: int = 7777, **kwargs: Any) -> TunnelStatus:
        return TunnelStatus(server_id=server_id, state="error", last_error="ssh timed out")

    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        entry = http.post("/api/servers", json={"name": "Entry", "ssh_alias": "lab-entry"}).json()
        exit_ = http.post("/api/servers", json={"name": "Exit", "ssh_alias": "lab-exit"}).json()
        created = http.post(
            "/api/cascades",
            json={"name": "RU-EU", "entry_server_id": entry["id"], "exit_server_id": exit_["id"]},
        )
        cascade = created.json()
        assert CascadeRepository(app.state.repo.db).set_status(cascade["id"], "active") is not None

        with (
            patch.object(app.state.tunnels, "get_local_port", side_effect=lambda sid: ports.get(sid)),
            patch.object(app.state.tunnels, "connect", side_effect=refuse_connect),
            patch.object(app.state.tunnels, "disconnect", side_effect=refuse_connect),
            patch.object(app.state.proxy, "request", side_effect=fake_request),
        ):
            removed = http.delete(f"/api/servers/{entry['id']}")

        assert removed.status_code == 200, removed.text
        body = removed.json()
        assert body["cascade_dependencies"][0]["role"] == "entry"
        assert body["queued_cleanups"] == [
            {"server_id": exit_["id"], "action": "clear_cascade_exit"}
        ]
        assert http.get("/api/cascades").json() == []
        assert http.get(f"/api/servers/{exit_['id']}").status_code == 200
