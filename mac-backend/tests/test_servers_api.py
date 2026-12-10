from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _make_client(tmp_path: Path) -> TestClient:
    ssh_cfg = tmp_path / "ssh_config"
    ssh_cfg.write_text(
        "Host test-vps\n  HostName 203.0.113.10\n  User root\n  Port 22\n",
        encoding="utf-8",
    )
    settings = Settings(
        db_path=tmp_path / "test.db",
        ssh_config_path=ssh_cfg,
    )
    app = create_app(settings)
    return TestClient(app, base_url="http://127.0.0.1:8797")


def test_health_and_ssh_aliases(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"

        aliases = client.get("/api/ssh/aliases")
        assert aliases.status_code == 200
        assert aliases.json() == [
            {
                "alias": "test-vps",
                "hostname": "203.0.113.10",
                "user": "root",
                "port": 22,
                "blocked": False,
                "blocked_reason": "",
            }
        ]


def test_servers_crud_and_validation(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        # Invalid alias rejected
        bad = client.post(
            "/api/servers",
            json={"name": "Bad", "ssh_alias": "-oProxyCommand=bad"},
        )
        assert bad.status_code == 422

        created = client.post(
            "/api/servers",
            json={
                "name": "Test NL",
                "ssh_alias": "test-vps",
                "host": "203.0.113.10",
                "domain": "test.example.org",
                "tags": ["test", "mvp"],
            },
        )
        assert created.status_code == 201
        srv = created.json()
        server_id = srv["id"]
        assert srv["ssh_alias"] == "test-vps"
        assert srv["tunnel"]["state"] == "disconnected"

        # Duplicate ssh_alias -> 409
        dup = client.post(
            "/api/servers",
            json={"name": "Dup", "ssh_alias": "test-vps"},
        )
        assert dup.status_code == 409

        # List & update
        listed = client.get("/api/servers")
        assert listed.status_code == 200
        assert len(listed.json()) == 1
        assert listed.json()[0]["client_sync"]["needs_sync"] is True
        assert listed.json()[0]["client_sync"]["last_synced_at"] is None

        patched = client.patch(
            f"/api/servers/{server_id}",
            json={"name": "Test VPS Updated", "tags": ["stage1"]},
        )
        assert patched.status_code == 200
        assert patched.json()["name"] == "Test VPS Updated"
        assert patched.json()["tags"] == ["stage1"]

        # Proxy while disconnected -> 503
        proxied = client.get(f"/api/servers/{server_id}/agent/health")
        assert proxied.status_code == 503

        # Delete (preserves local backups by default)
        deleted = client.delete(f"/api/servers/{server_id}")
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True
        assert deleted.json()["backups_deleted"] is False
        assert client.get(f"/api/servers/{server_id}").status_code == 404
