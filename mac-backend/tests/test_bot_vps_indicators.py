from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.bot_api.manager import BotRuntimeManager
from app.config import Settings
from app.main import create_app


def _make_client(tmp_path: Path) -> TestClient:
    cfg = Settings(
        db_path=tmp_path / "test.db",
        ssh_config_path=tmp_path / "ssh_config",
        stats_poll_interval_seconds=0,
    )
    return TestClient(create_app(cfg), base_url="http://127.0.0.1:8797")


def test_vps_runtime_reports_container_tunnel_and_bot_api_separately(tmp_path: Path) -> None:
    calls: list[str] = []

    async def fake_ssh(self, alias: str, remote_cmd: str, **kwargs):
        calls.append(remote_cmd)
        return 0, "true", ""

    with patch.object(BotRuntimeManager, "_run_ssh", fake_ssh):
        with _make_client(tmp_path) as client:
            local = client.get("/api/integrations/bot/runtime")
            assert local.status_code == 200
            assert local.json()["deployment_mode"] == "local"
            assert calls == []

            srv = client.post(
                "/api/servers", json={"name": "Bot host", "ssh_alias": "bot-node"}
            ).json()
            saved = client.put(
                "/api/integrations/bot/config",
                json={
                    "deployment_mode": "vps",
                    "server_id": srv["id"],
                    "admin_tg_ids": "1",
                    "brand_name": "GutVPN",
                    "support_contact": "",
                },
            )
            assert saved.status_code == 200, saved.text

            runtime = client.get("/api/integrations/bot/runtime")
            assert runtime.status_code == 200, runtime.text
            body = runtime.json()
            assert body["container_running"] is True
            assert body["reverse_tunnel_active"] is False
            assert body["bot_api_ready"] is False
            assert len(calls) == 1
            assert "docker inspect" in calls[0]
            assert "gutpanel-vpn-bot" in calls[0]

            again = client.get("/api/integrations/bot/runtime")
            assert again.json()["container_running"] is True
            assert len(calls) == 1
