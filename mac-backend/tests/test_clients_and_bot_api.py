from __future__ import annotations

import json
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _make_client(tmp_path: Path, bot_token: str = "") -> TestClient:
    settings = Settings(
        db_path=tmp_path / "test.db",
        ssh_config_path=tmp_path / "ssh_config",
        bot_api_token=bot_token,
        stats_poll_interval_seconds=0,
    )
    return TestClient(create_app(settings), base_url="http://127.0.0.1:8797")


def test_clients_lifecycle_manual_renewal_and_bot_api(tmp_path: Path) -> None:
    with _make_client(tmp_path, bot_token="secret-bot-token") as client:
        # Create server with domain for sub_url generation
        srv_resp = client.post(
            "/api/servers",
            json={
                "name": "Test Lab",
                "ssh_alias": "lab-1",
                "host": "198.51.100.10",
                "domain": "sub.lab.example.org",
            },
        )
        assert srv_resp.status_code == 201
        srv_id = srv_resp.json()["id"]

        # Create client with 30 days & 100 GB limit
        created = client.post(
            "/api/clients",
            json={
                "name": "igor-keenetic",
                "tg_id": "123456789",
                "duration_days": 30,
                "traffic_limit_gb": 100,
                "payment_note": "Оплачено руками",
            },
        )
        assert created.status_code == 201
        rec = created.json()
        client_id = rec["id"]
        sub_token = rec["sub_token"]
        assert rec["status"] == "active"
        assert rec["traffic_limit_bytes"] == 100 * (1024**3)

        # Manual renewal +60 days keeps sub_token stable
        renewed = client.post(
            f"/api/clients/{client_id}/renew",
            json={"add_days": 60, "payment_note": "Продление +60д"},
        )
        assert renewed.status_code == 200
        assert renewed.json()["sub_token"] == sub_token
        assert renewed.json()["days_left"] >= 88

        logs = client.get(f"/api/clients/{client_id}/renewals")
        assert logs.status_code == 200
        assert len(logs.json()) == 1
        assert logs.json()[0]["delta_days"] == 60

        # Export includes Happ/Hiddify + Keenetic XKeen 04_outbounds + 05_routing + Mihomo YAML
        exp = client.get(f"/api/clients/{client_id}/export", params={"server_id": srv_id})
        assert exp.status_code == 200
        bundle = exp.json()
        assert bundle["sub_url"] == f"https://sub.lab.example.org/sub/{sub_token}"
        assert "upload=0; download=0;" in bundle["subscription_userinfo_header"]
        parsed_out = json.loads(bundle["xkeen_04_outbounds_json"])
        assert parsed_out["outbounds"][0]["tag"] == "proxy"
        parsed_route = json.loads(bundle["xkeen_05_routing_json"])
        assert parsed_route["routing"]["rules"][-1]["outboundTag"] == "direct"
        parsed_mihomo = yaml.safe_load(bundle["mihomo_yaml"])
        assert parsed_mihomo["proxy-providers"]["vpspanel"]["url"] == bundle["sub_url"]

        # Bot API requires Bearer token when configured
        unauth = client.get("/api/bot/v1/users/by-tg/123456789")
        assert unauth.status_code == 401

        bot_user = client.get(
            "/api/bot/v1/users/by-tg/123456789",
            headers={"Authorization": "Bearer secret-bot-token"},
        )
        assert bot_user.status_code == 200
        assert bot_user.json()["client"]["id"] == client_id
        assert bot_user.json()["sub_url"] == bundle["sub_url"]


def test_routing_modes_switch_xkeen_rules(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        cats = client.get("/api/routing/categories")
        assert cats.status_code == 200
        assert any(c["id"] == "ru-blocked" for c in cats.json())

        # Mode A: only_selected_via_vpn
        p1 = client.put(
            "/api/routing/profile",
            json={
                "mode": "only_selected_via_vpn",
                "categories": ["youtube", "ai"],
                "custom_vpn_domains": ["example-blocked.org"],
                "custom_direct_domains": ["mybank.ru"],
            },
        )
        assert p1.status_code == 200
        preview1 = client.get("/api/routing/preview").json()
        r1 = json.loads(preview1["xkeen_05_routing_json"])
        assert r1["routing"]["rules"][-1]["outboundTag"] == "direct"
        assert "domain:example-blocked.org" in preview1["xkeen_05_routing_json"]
        assert "domain:mybank.ru" in preview1["xkeen_05_routing_json"]

        # Mode B: all_except_direct
        p2 = client.put(
            "/api/routing/profile",
            json={
                "mode": "all_except_direct",
                "categories": ["ru-direct"],
                "custom_vpn_domains": ["force-vpn.ru"],
                "custom_direct_domains": ["local.lan"],
            },
        )
        assert p2.status_code == 200
        preview2 = client.get("/api/routing/preview").json()
        r2 = json.loads(preview2["xkeen_05_routing_json"])
        assert r2["routing"]["rules"][-1]["outboundTag"] == "proxy"
        assert "geoip:ru" in preview2["xkeen_05_routing_json"]
        assert preview2["happ_routing_deeplink"].startswith("happ://routing/onadd/")
        happ_cfg = json.loads(preview2["happ_routing_json"])
        assert happ_cfg["GlobalProxy"] == "true"
        assert "geoip:ru" in happ_cfg["DirectIp"]
