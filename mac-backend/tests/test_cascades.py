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


def test_multi_cascade_subscription_export_and_entry_failover(tmp_path: Path) -> None:
    import asyncio
    from urllib.parse import unquote
    import yaml

    from app.db import CascadeRepository, ClientRepository, Database, ServerRepository, SettingsRepository
    from app.monitor import build_agent_clients_payload
    from app.watchdog import WatchdogService

    cfg = Settings(db_path=tmp_path / "multi_cascade.db", stats_poll_interval_seconds=0)
    app = create_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8797")

    s_bridge = client.post(
        "/api/servers",
        json={"name": "Bridge", "ssh_alias": "bridge-node", "host": "203.0.113.10", "domain": "bridge.example.org"},
    ).json()
    s_exit_a = client.post(
        "/api/servers",
        json={"name": "Exit A", "ssh_alias": "exit-a", "host": "198.51.100.10", "domain": "exit-a.example.org"},
    ).json()
    s_exit_b = client.post(
        "/api/servers",
        json={"name": "Exit B", "ssh_alias": "exit-b", "host": "198.51.100.20", "domain": "exit-b.example.org"},
    ).json()

    db = Database(cfg.db_path)
    settings_repo = SettingsRepository(db)
    for srv, dom in [
        (s_bridge, "bridge.example.org"),
        (s_exit_a, "exit-a.example.org"),
        (s_exit_b, "exit-b.example.org"),
    ]:
        settings_repo.set_json(
            f"stack_cache:{srv['id']}",
            {
                "gateway": {"domain": dom, "self_steal": True, "self_steal_active": True},
                "xray": {
                    "reality_public_key": f"pbk-{srv['id']}",
                    "reality_short_id": "a1b2c3d4",
                    "reality_sni": dom,
                    "xhttp_sni": dom,
                    "transport": "xhttp",
                    "path": "/xhttp",
                    "xhttp_mode": "auto",
                    "utls_fingerprint": "firefox",
                },
                "hysteria2": {"listen_port": 443, "insecure": False, "sni": dom},
            },
        )
    settings_repo.set_json("multi_subscription_servers", {"server_ids": [s_exit_a["id"], s_exit_b["id"]]})

    user = client.post(
        "/api/clients",
        json={
            "name": "alice",
            "multi_server_enabled": True,
            "enabled_protocols": ["vless_xhttp", "vless_vision"],
            "server_protocols": {
                s_exit_a["id"]: ["vless_xhttp", "vless_vision"],
                s_exit_b["id"]: ["vless_xhttp"],
            },
        },
    ).json()

    c_a = client.post(
        "/api/cascades",
        json={
            "name": "Bridge → Exit A",
            "entry_server_id": s_bridge["id"],
            "exit_server_id": s_exit_a["id"],
            "routing_mode": "all_except_ru",
            "publish_in_subscription": True,
            "subscription_label": "Exit A · Каскад",
            "entry_failover_enabled": True,
        },
    ).json()
    c_b = client.post(
        "/api/cascades",
        json={
            "name": "Bridge → Exit B",
            "entry_server_id": s_bridge["id"],
            "exit_server_id": s_exit_b["id"],
            "routing_mode": "all_except_ru",
            "publish_in_subscription": True,
            "subscription_label": "Exit B · Каскад",
            "entry_failover_enabled": True,
        },
    ).json()

    cascades_repo = CascadeRepository(db)
    cascades_repo.set_status(c_a["id"], "active")
    cascades_repo.set_status(c_b["id"], "active")

    listed = {c["id"]: c for c in client.get("/api/cascades").json()}
    assert listed[c_a["id"]]["status"] == "active"
    assert listed[c_b["id"]]["status"] == "active"

    clients_repo = ClientRepository(db)
    bridge_payload = build_agent_clients_payload(clients_repo, server_id=s_bridge["id"])
    assert len(bridge_payload) == 1
    assert "vless_xhttp" in bridge_payload[0]["enabled_protocols"]

    exp = client.get(f"/api/clients/{user['id']}/export?server_id={s_exit_b['id']}")
    assert exp.status_code == 200, exp.text
    bundle = exp.json()
    uris = bundle["uris"]
    decoded_labels = [unquote(u.split("#", 1)[1]) for u in uris]
    assert any("bridge.example.org:443" in u and f"path=%2Fxh-{c_a['id']}" in u for u in uris)
    assert any("bridge.example.org:443" in u and f"path=%2Fxh-{c_b['id']}" in u for u in uris)
    assert any("Exit A · Каскад" in lbl for lbl in decoded_labels)
    assert any("Exit B · Каскад" in lbl for lbl in decoded_labels)
    assert not any("bridge.example.org:443" in u and "path=%2Fxhttp" in u for u in uris)

    prev_a = json.loads(client.get(f"/api/cascades/{c_a['id']}/preview").json()["entry_xray_config_json"])
    assert any(
        r.get("outboundTag") == "direct" and "geosite:yandex" in r.get("domain", [])
        for r in prev_a["routing"]["rules"]
    )

    upd_u = client.patch(
        f"/api/clients/{user['id']}",
        json={
            "server_protocols": {
                s_exit_a["id"]: ["vless_xhttp", "vless_vision"],
                s_exit_b["id"]: ["vless_xhttp"],
                f"cascade:{c_a['id']}": ["vless_xhttp"],
                f"cascade:{c_b['id']}": [],
            }
        },
    )
    assert upd_u.status_code == 200, upd_u.text
    exp_partial = client.get(f"/api/clients/{user['id']}/export?server_id={s_exit_b['id']}").json()
    assert any(f"path=%2Fxh-{c_a['id']}" in u for u in exp_partial["uris"])
    assert not any(f"path=%2Fxh-{c_b['id']}" in u for u in exp_partial["uris"])

    client.patch(
        f"/api/clients/{user['id']}",
        json={
            "server_protocols": {
                s_exit_a["id"]: ["vless_xhttp", "vless_vision"],
                s_exit_b["id"]: ["vless_xhttp"],
                f"cascade:{c_a['id']}": ["vless_xhttp"],
                f"cascade:{c_b['id']}": ["vless_xhttp"],
            }
        },
    )

    mihomo_doc = yaml.safe_load(bundle["mihomo_yaml"])
    groups = {g["name"]: g for g in mihomo_doc["proxy-groups"]}
    assert "FAILOVER (Авто-резерв)" in groups
    fb = groups["FAILOVER (Авто-резерв)"]
    assert fb["type"] == "fallback"
    assert "Каскад" in fb["proxies"][0]

    f_on = client.post(f"/api/cascades/{c_a['id']}/failover", json={"active": True})
    assert f_on.status_code == 200, f_on.text
    assert f_on.json()["cascade"]["entry_failover_active"] is True

    exp_fb = client.get(f"/api/clients/{user['id']}/export?server_id={s_exit_b['id']}").json()
    assert not any(f"path=%2Fxh-{c_a['id']}" in u for u in exp_fb["uris"])
    assert any("exit-a.example.org:443" in u and "Резерв" in unquote(u.split("#", 1)[1]) for u in exp_fb["uris"])

    f_off = client.post(f"/api/cascades/{c_a['id']}/failover", json={"active": False})
    assert f_off.status_code == 200
    assert f_off.json()["cascade"]["entry_failover_active"] is False

    republish_calls = 0
    probe_state = {"ok": False}

    async def fake_probe(host: str, port: int, timeout: float) -> bool:
        return probe_state["ok"]

    async def fake_republish() -> tuple[int, int]:
        nonlocal republish_calls
        republish_calls += 1
        return 1, 1

    wd = WatchdogService(
        servers_repo=ServerRepository(db),
        settings_repo=settings_repo,
        tunnels=app.state.tunnels,
        proxy=app.state.proxy,
        cascades_repo=cascades_repo,
        on_cascade_failover_change=fake_republish,
        probe_tcp_fn=fake_probe,
    )
    asyncio.run(wd.check_cascade_entry_failover())
    asyncio.run(wd.check_cascade_entry_failover())
    assert cascades_repo.get_cascade(c_a["id"]).entry_failover_active is False
    assert republish_calls == 0

    asyncio.run(wd.check_cascade_entry_failover())
    assert cascades_repo.get_cascade(c_a["id"]).entry_failover_active is True
    assert cascades_repo.get_cascade(c_b["id"]).entry_failover_active is True
    assert republish_calls == 1

    probe_state["ok"] = True
    asyncio.run(wd.check_cascade_entry_failover())
    assert cascades_repo.get_cascade(c_a["id"]).entry_failover_active is True
    assert republish_calls == 1

    asyncio.run(wd.check_cascade_entry_failover())
    assert cascades_repo.get_cascade(c_a["id"]).entry_failover_active is False
    assert cascades_repo.get_cascade(c_b["id"]).entry_failover_active is False
    assert republish_calls == 2


def test_bulk_access_selective_and_all_for_servers_and_cascades(tmp_path: Path) -> None:
    cfg = Settings(db_path=tmp_path / "bulk_access.db", stats_poll_interval_seconds=0)
    app = create_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8797")

    s_entry = client.post(
        "/api/servers",
        json={"name": "Entry", "ssh_alias": "entry-b", "host": "203.0.113.10", "domain": "entry.example.org"},
    ).json()
    s_nl = client.post(
        "/api/servers",
        json={"name": "NL", "ssh_alias": "nl-b", "host": "198.51.100.10", "domain": "nl.example.org"},
    ).json()
    s_fi = client.post(
        "/api/servers",
        json={"name": "FI", "ssh_alias": "fi-b", "host": "198.51.100.20", "domain": "fi.example.org"},
    ).json()

    u1 = client.post("/api/clients", json={"name": "alice"}).json()
    u2 = client.post("/api/clients", json={"name": "bob"}).json()

    casc = client.post(
        "/api/cascades",
        json={
            "name": "Entry -> NL",
            "entry_server_id": s_entry["id"],
            "exit_server_id": s_nl["id"],
            "publish_in_subscription": True,
            "subscription_label": "NL · Каскад",
        },
    ).json()

    # 1. Selectively disable FI for alice only -> bob keeps FI, FI stays enabled globally
    r1 = client.post(
        "/api/clients/bulk-access",
        json={
            "target_type": "server",
            "target_id": s_fi["id"],
            "action": "disable",
            "scope": "selected",
            "client_ids": [u1["id"]],
        },
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["affected_clients"] == 1
    alice_1 = client.get(f"/api/clients/{u1['id']}").json()
    bob_1 = client.get(f"/api/clients/{u2['id']}").json()
    assert alice_1["server_protocols"][s_fi["id"]] == []
    assert len(alice_1["server_protocols"][s_nl["id"]]) > 0
    assert bob_1["server_protocols"] == {}

    # 2. Disable FI for ALL -> removed from multi_server_ids
    r2 = client.post(
        "/api/clients/bulk-access",
        json={
            "target_type": "server",
            "target_id": s_fi["id"],
            "action": "disable",
            "scope": "all",
        },
    )
    assert r2.status_code == 200, r2.text
    assert s_fi["id"] not in (r2.json()["multi_server_ids"] or [])

    # 3. Selectively enable FI for bob only -> FI back in multi_server_ids, bob enabled, alice stays off
    r3 = client.post(
        "/api/clients/bulk-access",
        json={
            "target_type": "server",
            "target_id": s_fi["id"],
            "action": "enable",
            "scope": "selected",
            "client_ids": [u2["id"]],
        },
    )
    assert r3.status_code == 200, r3.text
    assert s_fi["id"] in (r3.json()["multi_server_ids"] or [])
    alice_3 = client.get(f"/api/clients/{u1['id']}").json()
    bob_3 = client.get(f"/api/clients/{u2['id']}").json()
    assert alice_3["server_protocols"][s_fi["id"]] == []
    assert len(bob_3["server_protocols"].get(s_fi["id"], []) or bob_3["enabled_protocols"]) > 0

    # 4. Selectively disable cascade for alice only -> cascade stays published, alice has cascade:id = []
    r4 = client.post(
        "/api/clients/bulk-access",
        json={
            "target_type": "cascade",
            "target_id": casc["id"],
            "action": "disable",
            "scope": "selected",
            "client_ids": [u1["id"]],
        },
    )
    assert r4.status_code == 200, r4.text
    assert r4.json()["cascade"]["publish_in_subscription"] is True
    alice_4 = client.get(f"/api/clients/{u1['id']}").json()
    assert alice_4["server_protocols"][f"cascade:{casc['id']}"] == []

    # 5. Enable cascade for ALL -> alice gets vless_xhttp on cascade:id
    r5 = client.post(
        "/api/clients/bulk-access",
        json={
            "target_type": "cascade",
            "target_id": casc["id"],
            "action": "enable",
            "scope": "all",
        },
    )
    assert r5.status_code == 200, r5.text
    alice_5 = client.get(f"/api/clients/{u1['id']}").json()
    assert alice_5["server_protocols"][f"cascade:{casc['id']}"] == ["vless_xhttp"]
