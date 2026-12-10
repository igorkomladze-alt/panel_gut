from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.db.models import SubscriptionRequest
from app.main import create_app
from app.subscriptions.generator import build_subscription_bundle


def test_c15_pending_placeholders_never_leak_into_uris() -> None:
    req = SubscriptionRequest(
        client_name="alice",
        server_host="lab.example.test",
        vless_uuid="11111111-1111-1111-1111-111111111111",
        reality_public_key="PENDING_AGENT_X25519_PUBLIC_KEY",
        hysteria2_password="pw",
        hysteria2_obfs_enabled=True,
        hysteria2_obfs_password="PENDING_AGENT_SALAMANDER",
        hysteria2_insecure=False,
    )
    bundle = build_subscription_bundle(req)
    assert bundle.uris == []
    assert bundle.vless_uri is None
    assert bundle.hysteria2_uri is None


def test_c10_hardening_requires_open_tunnel(tmp_path: Path) -> None:
    cfg = Settings(
        db_path=tmp_path / "test.db",
        ssh_config_path=tmp_path / "ssh_config",
        stats_poll_interval_seconds=0,
        enable_watchdog=False,
    )
    with TestClient(create_app(cfg), base_url="http://127.0.0.1:8797") as client:
        srv = client.post(
            "/api/servers",
            json={"name": "Lab", "ssh_alias": "safe-lab", "host": "198.51.100.10"},
        ).json()
        r = client.post(f"/api/servers/{srv['id']}/security/harden")
        assert r.status_code == 409


def test_bot_api_patch_duplicate_name_returns_409(tmp_path: Path) -> None:
    cfg = Settings(
        db_path=tmp_path / "test.db",
        ssh_config_path=tmp_path / "ssh_config",
        stats_poll_interval_seconds=0,
        enable_watchdog=False,
    )
    with TestClient(create_app(cfg), base_url="http://127.0.0.1:8797") as client:
        token = client.post("/api/integrations/bot/rotate-token").json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        c1 = client.post(
            "/api/bot/v1/users",
            headers=headers,
            json={"name": "user-one", "duration_days": 30},
        ).json()["client"]
        c2 = client.post(
            "/api/bot/v1/users",
            headers=headers,
            json={"name": "user-two", "duration_days": 30},
        ).json()["client"]

        r_dup = client.patch(
            f"/api/bot/v1/users/{c2['id']}",
            headers=headers,
            json={"name": c1["name"]},
        )
        assert r_dup.status_code == 409
