from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import AgentSettings
from app.main import create_agent_app
from app.state import Hysteria2Config, XrayConfig


def test_agent_token_auth_blocks_unauthenticated_and_allows_health(tmp_path: Path) -> None:
    token_file = tmp_path / ".agent_token"
    token_file.write_text("super-secret-agent-token\n", encoding="utf-8")

    cfg = AgentSettings(
        data_dir=tmp_path,
        host_data_dir=tmp_path,
        docker_binary="__nonexistent_docker__",
        api_token_file=token_file,
    )
    client = TestClient(create_agent_app(cfg))

    # Healthcheck stays accessible for install.sh / preflight
    assert client.get("/api/health").status_code == 200
    # Readiness names docker and services and stays behind the token.
    assert client.get("/api/ready").status_code == 401

    # Protected endpoints reject missing/invalid token
    assert client.get("/api/clients").status_code == 401
    assert client.get("/api/stack/config").status_code == 401
    assert (
        client.get("/api/clients", headers={"Authorization": "Bearer wrong"}).status_code == 401
    )

    # Valid Bearer token succeeds
    headers = {"Authorization": "Bearer super-secret-agent-token"}
    assert client.get("/api/clients", headers=headers).status_code == 200
    assert client.get("/api/stack/config", headers=headers).status_code == 200
    ready = client.get("/api/ready", headers=headers)
    assert ready.status_code == 200
    body = ready.json()
    assert body["docker_available"] is False
    assert body["status"] == "not_ready"
    assert isinstance(body["services"], list)
    assert {item["name"] for item in body["services"]}


def test_sync_prunes_revoked_and_deleted_subscriptions(tmp_path: Path) -> None:
    cfg = AgentSettings(
        data_dir=tmp_path,
        host_data_dir=tmp_path,
        docker_binary="__nonexistent_docker__",
        allow_unauthenticated=True,
    )
    client = TestClient(create_agent_app(cfg))

    # Publish two subscriptions
    for tok in ("tok_active_1234", "tok_disabled_1234", "tok_deleted_1234"):
        r = client.post(
            "/api/subscriptions/publish",
            json={"sub_token": tok, "base64_payload": "dmxlc3M6Ly90ZXN0"},
        )
        assert r.status_code == 200

    subs_dir = tmp_path / "gateway" / "subs"
    snippets_dir = subs_dir / "nginx_snippets"
    assert (subs_dir / "tok_disabled_1234").is_file()
    assert (subs_dir / "tok_deleted_1234").is_file()

    # Sync: keep tok_active_1234 enabled, tok_disabled_1234 disabled, omit tok_deleted_1234
    sync_resp = client.post(
        "/api/clients/sync",
        json={
            "clients": [
                {"id": "c1", "name": "alice", "sub_token": "tok_active_1234", "enabled": True},
                {"id": "c2", "name": "bob", "sub_token": "tok_disabled_1234", "enabled": False},
            ],
            "restart_services": False,
        },
    )
    assert sync_resp.status_code == 200
    pruned = set(sync_resp.json()["pruned_subscriptions"])
    assert pruned == {"tok_disabled_1234", "tok_deleted_1234"}

    assert (subs_dir / "tok_active_1234").is_file()
    assert (snippets_dir / "tok_active_1234.conf").is_file()
    assert not (subs_dir / "tok_disabled_1234").exists()
    assert not (snippets_dir / "tok_disabled_1234.conf").exists()
    assert not (subs_dir / "tok_deleted_1234").exists()
    assert not (snippets_dir / "tok_deleted_1234.conf").exists()


def test_sync_respects_traffic_reset_epoch(tmp_path: Path) -> None:
    cfg = AgentSettings(
        data_dir=tmp_path,
        host_data_dir=tmp_path,
        docker_binary="__nonexistent_docker__",
        allow_unauthenticated=True,
    )
    client = TestClient(create_agent_app(cfg))

    # Seed client with accumulated traffic at epoch 0
    r1 = client.post(
        "/api/clients/sync",
        json={
            "clients": [
                {
                    "id": "c1",
                    "name": "alice",
                    "sub_token": "tok_alice_1234",
                    "traffic_up_bytes": 5000,
                    "traffic_down_bytes": 8000,
                    "traffic_reset_epoch": 0,
                }
            ],
            "restart_services": False,
        },
    )
    assert r1.status_code == 200

    # Same epoch with lower counters keeps max(prev, incoming)
    client.post(
        "/api/clients/sync",
        json={
            "clients": [
                {
                    "id": "c1",
                    "name": "alice",
                    "sub_token": "tok_alice_1234",
                    "traffic_up_bytes": 0,
                    "traffic_down_bytes": 0,
                    "traffic_reset_epoch": 0,
                }
            ],
            "restart_services": False,
        },
    )
    c_same = client.get("/api/clients").json()[0]
    assert c_same["traffic_up_bytes"] == 5000
    assert c_same["traffic_down_bytes"] == 8000

    # Incremented traffic_reset_epoch resets counters to 0
    client.post(
        "/api/clients/sync",
        json={
            "clients": [
                {
                    "id": "c1",
                    "name": "alice",
                    "sub_token": "tok_alice_1234",
                    "traffic_up_bytes": 0,
                    "traffic_down_bytes": 0,
                    "traffic_reset_epoch": 1,
                }
            ],
            "restart_services": False,
        },
    )
    c_reset = client.get("/api/clients").json()[0]
    assert c_reset["traffic_up_bytes"] == 0
    assert c_reset["traffic_down_bytes"] == 0
    assert c_reset["traffic_reset_epoch"] == 1


def test_xhttp_path_rejects_nginx_injection() -> None:
    assert XrayConfig(path="/api/v2/sync-abcd").path == "/api/v2/sync-abcd"
    with pytest.raises(ValidationError):
        XrayConfig(path="/xhttp {\n  return 200;\n}")
    with pytest.raises(ValidationError):
        XrayConfig(path="/xhttp; evil")


def test_hysteria2_port_hopping_validation() -> None:
    assert Hysteria2Config(port_hopping="").port_hopping == ""
    assert Hysteria2Config(port_hopping="20000-20999").port_hopping == "20000-20999"
    with pytest.raises(ValidationError):
        Hysteria2Config(port_hopping="20999-20000")
    with pytest.raises(ValidationError):
        Hysteria2Config(port_hopping="80-443")
    with pytest.raises(ValidationError):
        Hysteria2Config(port_hopping="invalid")
