from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _make_client(tmp_path: Path) -> TestClient:
    cfg = Settings(
        db_path=tmp_path / "test.db",
        stats_poll_interval_seconds=0,
    )
    app = create_app(cfg)
    return TestClient(app, base_url="http://127.0.0.1:8797")


def _add_server(client: TestClient, name: str, alias: str, host: str, domain: str = "") -> str:
    resp = client.post(
        "/api/servers",
        json={
            "name": name,
            "ssh_alias": alias,
            "host": host,
            "domain": domain,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def test_cascade_crud_validation_and_preview(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    s1 = _add_server(client, "RU Bridge", "ru-bridge", "198.51.100.10", "bridge.example.test")
    s2 = _add_server(client, "NL Exit", "nl-exit", "203.0.113.20", "exit.example.test")
    s3 = _add_server(client, "DE Backup", "de-backup", "203.0.113.30", "backup.example.test")

    # Reject identical entry and exit
    bad_same = client.post(
        "/api/cascades",
        json={
            "name": "Invalid Same",
            "entry_server_id": s1,
            "exit_server_id": s1,
        },
    )
    assert bad_same.status_code == 400

    # Reject backup equal to exit
    bad_backup = client.post(
        "/api/cascades",
        json={
            "name": "Invalid Backup",
            "entry_server_id": s1,
            "exit_server_id": s2,
            "backup_exit_server_id": s2,
        },
    )
    assert bad_backup.status_code == 400

    # Reject nonexistent server
    bad_missing = client.post(
        "/api/cascades",
        json={
            "name": "Missing",
            "entry_server_id": "nonexistent",
            "exit_server_id": s2,
        },
    )
    assert bad_missing.status_code == 404

    # Create valid cascade with backup failover
    created_resp = client.post(
        "/api/cascades",
        json={
            "name": "RU -> NL (+DE)",
            "entry_server_id": s1,
            "exit_server_id": s2,
            "backup_exit_server_id": s3,
            "transport": "vless_reality",
            "mtu": 1280,
            "failover_enabled": True,
            "failover_timeout_sec": 12,
            "routing_mode": "all_except_ru",
            "custom_cascade_domains": ["openai.com"],
            "custom_direct_domains": ["gosuslugi.ru"],
        },
    )
    assert created_resp.status_code == 201, created_resp.text
    created = created_resp.json()
    cid = created["id"]
    assert created["entry_server_name"] == "RU Bridge"
    assert created["exit_server_name"] == "NL Exit"
    assert created["backup_exit_server_name"] == "DE Backup"
    assert created["status"] == "ready"

    # List returns it
    listed = client.get("/api/cascades")
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    # Preview renders observatory + leastPing balancer + direct RU rules
    prev_resp = client.get(f"/api/cascades/{cid}/preview")
    assert prev_resp.status_code == 200, prev_resp.text
    cfg_doc = json.loads(prev_resp.json()["entry_xray_config_json"])
    assert cfg_doc["meta"]["entry_server"] == "RU Bridge"
    assert cfg_doc["meta"]["exit_server"] == "NL Exit"
    assert cfg_doc["meta"]["backup_exit_server"] == "DE Backup"
    assert "observatory" in cfg_doc
    assert cfg_doc["observatory"]["probeInterval"] == "12s"
    assert cfg_doc["routing"]["balancers"][0]["tag"] == "cascade-failover"
    assert any(
        r.get("outboundTag") == "direct" and "domain:gosuslugi.ru" in r.get("domain", [])
        for r in cfg_doc["routing"]["rules"]
    )
    assert any(
        r.get("balancerTag") == "cascade-failover" and "domain:openai.com" in r.get("domain", [])
        for r in cfg_doc["routing"]["rules"]
    )

    # Update to only_selected_via_cascade and remove backup exit
    upd_resp = client.patch(
        f"/api/cascades/{cid}",
        json={
            "backup_exit_server_id": "",
            "routing_mode": "only_selected_via_cascade",
            "routing_categories": ["youtube", "ai"],
            "enabled": False,
        },
    )
    assert upd_resp.status_code == 200, upd_resp.text
    updated = upd_resp.json()
    assert updated["backup_exit_server_id"] is None
    assert updated["enabled"] is False

    prev_resp_2 = client.get(f"/api/cascades/{cid}/preview")
    cfg_doc_2 = json.loads(prev_resp_2.json()["entry_xray_config_json"])
    assert "observatory" not in cfg_doc_2
    assert "balancers" not in cfg_doc_2["routing"]
    assert any(
        r.get("outboundTag") == "cascade-exit-primary"
        and "geosite:youtube" in r.get("domain", [])
        for r in cfg_doc_2["routing"]["rules"]
    )

    # Delete
    del_resp = client.delete(f"/api/cascades/{cid}")
    assert del_resp.status_code == 200
    assert client.get("/api/cascades").json() == []
