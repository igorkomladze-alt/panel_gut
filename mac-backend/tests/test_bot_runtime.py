from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _make_client(tmp_path: Path) -> TestClient:
    cfg = Settings(
        db_path=tmp_path / "test.db",
        ssh_config_path=tmp_path / "ssh_config",
        stats_poll_interval_seconds=0,
    )
    return TestClient(create_app(cfg), base_url="http://127.0.0.1:8797")


def test_bot_runtime_config_masks_token_and_validates_vps(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        # Initial status
        r = client.get("/api/integrations/bot/runtime")
        assert r.status_code == 200
        body = r.json()
        assert body["state"] == "stopped"
        assert body["deployment_mode"] == "local"
        assert body["bot_token_configured"] is False

        # Save local config with token
        r = client.put(
            "/api/integrations/bot/config",
            json={
                "deployment_mode": "local",
                "bot_token": "1234567890:AAHsecretTokenValue9999",
                "admin_tg_ids": "424242",
                "brand_name": "MyVPN",
                "support_contact": "@helpdesk",
            },
        )
        assert r.status_code == 200
        saved = r.json()
        assert saved["bot_token_configured"] is True
        assert "AAHsecretTokenValue9999" not in str(saved)
        assert saved["bot_token_preview"].startswith("123456")
        assert saved["admin_tg_ids"] == "424242"
        assert saved["brand_name"] == "MyVPN"

        # Invalid VPS server_id rejected
        r = client.put(
            "/api/integrations/bot/config",
            json={
                "deployment_mode": "vps",
                "server_id": "non-existent-server",
                "admin_tg_ids": "424242",
                "brand_name": "MyVPN",
                "support_contact": "",
            },
        )
        assert r.status_code == 400


def test_bot_api_list_users_and_unified_domain(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        rot = client.post("/api/integrations/bot/rotate-token").json()
        token = rot["token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Set unified subscription domain
        u = client.put(
            "/api/settings/subscription",
            json={"unified_domain": "sub.myvpn.example"},
        )
        assert u.status_code == 200

        # Create user via Bot API
        cr = client.post(
            "/api/bot/v1/users",
            headers=headers,
            json={"name": "alice-bot", "tg_id": "777001", "duration_days": 30},
        )
        assert cr.status_code == 201
        created = cr.json()
        assert created["sub_url"].startswith("https://sub.myvpn.example/sub/")

        # List users via Bot API with filter
        ls = client.get("/api/bot/v1/users?q=alice", headers=headers)
        assert ls.status_code == 200
        items = ls.json()
        assert len(items) == 1
        assert items[0]["client"]["name"] == "alice-bot"

        # Add server and verify per-user server status endpoint
        srv = client.post(
            "/api/servers",
            json={
                "name": "NL Test",
                "ssh_alias": "nl-test",
                "host": "198.51.100.20",
                "domain": "nl.myvpn.example",
            },
        )
        assert srv.status_code == 201

        srvs = client.get("/api/bot/v1/users/by-tg/777001/servers", headers=headers)
        assert srvs.status_code == 200
        srv_list = srvs.json()
        assert len(srv_list) == 1
        assert srv_list[0]["name"] == "NL Test"
        assert srv_list[0]["state"] == "disconnected"
        assert srv_list[0]["online"] is False
