from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_export_names_the_node_while_publication_is_pending(tmp_path: Path) -> None:
    app = create_app(
        Settings(
            db_path=tmp_path / "panel.db",
            ssh_config_path=tmp_path / "ssh_config",
            backups_dir=tmp_path / "backups",
            stats_poll_interval_seconds=0.0,
        )
    )
    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        srv = http.post("/api/servers", json={"name": "Узел А", "ssh_alias": "node-a"}).json()
        created = http.post("/api/clients", json={"name": "alice", "duration_days": 30}).json()
        pending = http.get(f"/api/clients/{created['id']}/export", params={"server_id": srv["id"]})
        assert pending.status_code == 200, pending.text
        assert pending.json()["pending_publication"] == ["Узел А"]

        app.state.clients_repo.mark_server_synced(srv["id"])
        ready = http.get(f"/api/clients/{created['id']}/export", params={"server_id": srv["id"]})
        assert ready.json()["pending_publication"] == []
