from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.config import Settings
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


def test_agent_proxy_forwards_only_listed_operations(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    calls: list[tuple[str, str]] = []

    async def fake_request(local_port: int, method: str, path: str, json_body: Any = None, **kwargs: Any):
        calls.append((method, path))
        return {"ok": True, "message": "restarted"}

    with TestClient(app, base_url="http://127.0.0.1:8797") as http:
        srv = http.post("/api/servers", json={"name": "Node", "ssh_alias": "node-a"}).json()
        blocked = http.get(f"/api/servers/{srv['id']}/agent/backup/archive")
        assert blocked.status_code == 404
        assert blocked.json()["detail"] == "Операция агента не входит в список панели"

        offline = http.get(f"/api/servers/{srv['id']}/agent/health")
        assert offline.status_code == 503

        with (
            patch.object(app.state.tunnels, "get_local_port", return_value=18111),
            patch.object(app.state.proxy, "request", side_effect=fake_request),
        ):
            allowed = http.post(
                f"/api/servers/{srv['id']}/agent/services/xray/action",
                json={"action": "restart"},
            )
            assert allowed.status_code == 200, allowed.text
            unknown_action = http.post(
                f"/api/servers/{srv['id']}/agent/services/xray/action",
                json={"action": "exec"},
            )
            assert unknown_action.status_code == 404
            deploy = http.post(f"/api/servers/{srv['id']}/agent/stack/deploy")
            assert deploy.status_code == 404

    assert calls == [("POST", "api/services/xray/action")]
