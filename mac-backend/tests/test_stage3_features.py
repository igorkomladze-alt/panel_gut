from __future__ import annotations

import base64
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.db.models import SubscriptionRequest
from app.main import create_app
from app.subscriptions import build_multi_server_subscription_bundle


def _make_client(tmp_path: Path) -> TestClient:
    cfg = Settings(
        db_path=tmp_path / "stage3.db",
        stats_poll_interval_seconds=0,
    )
    return TestClient(create_app(cfg), base_url="http://127.0.0.1:8797")


def test_multi_server_subscription_aggregates_all_servers() -> None:
    req1 = SubscriptionRequest(
        client_name="igor",
        server_host="nl.example.test",
        server_label="NL Amsterdam",
        sub_url="https://nl.example.test/sub/tok12345",
        vless_uuid="11111111-1111-1111-1111-111111111111",
        reality_public_key="pubkeyNL",
        reality_short_id="abcd",
        hysteria2_password="pass1",
    )
    req2 = SubscriptionRequest(
        client_name="igor",
        server_host="de.example.test",
        server_label="DE Frankfurt",
        vless_uuid="11111111-1111-1111-1111-111111111111",
        reality_public_key="pubkeyDE",
        reality_short_id="ef01",
        hysteria2_password="pass1",
    )

    bundle = build_multi_server_subscription_bundle([req1, req2])
    assert bundle.included_servers == ["NL Amsterdam", "DE Frankfurt"]
    assert len(bundle.uris) == 6  # 3 protocols x 2 servers
    decoded = base64.b64decode(bundle.subscription_base64).decode("utf-8")
    assert "nl.example.test" in decoded
    assert "de.example.test" in decoded
    assert "NL%20Amsterdam" in decoded
    assert "DE%20Frankfurt" in decoded


def test_keenetic_profile_validation_and_persistence(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # Default profile loads cleanly
    r0 = client.get("/api/keenetic/profile")
    assert r0.status_code == 200
    assert r0.json()["port"] == 222

    # Reject unsafe ssh target or path traversal
    bad_target = client.put(
        "/api/keenetic/profile",
        json={
            "ssh_target": "root@192.168.1.1; rm -rf /",
            "port": 222,
            "configs_dir": "/opt/etc/xray/configs",
            "restart_command": "xkeen -restart",
            "auto_backup": True,
        },
    )
    assert bad_target.status_code == 422

    bad_dir = client.put(
        "/api/keenetic/profile",
        json={
            "ssh_target": "root@192.168.1.1",
            "port": 222,
            "configs_dir": "/opt/etc/../root",
            "restart_command": "xkeen -restart",
            "auto_backup": True,
        },
    )
    assert bad_dir.status_code == 422

    # Save valid profile
    ok = client.put(
        "/api/keenetic/profile",
        json={
            "ssh_target": "keenetic-home",
            "port": 222,
            "configs_dir": "/opt/etc/xray/configs",
            "restart_command": "/opt/etc/init.d/S99xkeen restart",
            "auto_backup": True,
        },
    )
    assert ok.status_code == 200
    assert client.get("/api/keenetic/profile").json()["ssh_target"] == "keenetic-home"


def test_bot_integration_token_rotation_and_auth_enforcement(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # Initially fail-closed until a Bot API token is configured
    h0 = client.get("/api/bot/v1/health")
    assert h0.status_code == 503

    # Rotate token
    rot = client.post("/api/integrations/bot/rotate-token")
    assert rot.status_code == 200
    token = rot.json()["token"]
    assert token.startswith("vps_")

    # Status masks token
    st = client.get("/api/integrations/bot").json()
    assert st["token_configured"] is True
    assert st["token_source"] == "db"
    assert token not in st["token_preview"]

    # Bot endpoint now rejects missing/wrong token and accepts valid Bearer token
    assert client.get("/api/bot/v1/health").status_code == 401
    assert (
        client.get("/api/bot/v1/health", headers={"Authorization": "Bearer wrong"}).status_code
        == 401
    )
    assert (
        client.get(
            "/api/bot/v1/health", headers={"Authorization": f"Bearer {token}"}
        ).status_code
        == 200
    )

    # Disable token -> fail-closed again
    dis = client.post("/api/integrations/bot/disable-token")
    assert dis.status_code == 200
    assert client.get("/api/bot/v1/health").status_code == 503


def test_sync_all_reports_offline_servers_and_ssh_port_validation(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    srv = client.post(
        "/api/servers",
        json={"name": "Offline VPS", "ssh_alias": "offline-test", "host": "198.51.100.5"},
    ).json()

    sync = client.post("/api/servers/sync-all")
    assert sync.status_code == 200
    data = sync.json()
    assert data["synced_count"] == 0
    assert "Offline VPS" in data["skipped_offline"]

    # Reject reserved SSH port 7777
    bad_port = client.post(
        f"/api/servers/{srv['id']}/security/ssh-port",
        json={"new_port": 7777, "keep_old_port": True},
    )
    assert bad_port.status_code == 400


def test_pack_vps_agent_archive_includes_install_and_excludes_venv() -> None:
    import io
    import tarfile
    from app.ssh import pack_vps_agent_tar_gz

    agent_dir = Path(__file__).resolve().parent.parent.parent / "vps-agent"
    raw = pack_vps_agent_tar_gz(agent_dir)
    assert len(raw) > 5000
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
        names = tf.getnames()
    assert "install.sh" in names
    assert "Dockerfile" in names
    assert "app/drivers/decoy_site.py" in names
    assert not any(n.startswith(".venv") or "/.venv" in n for n in names)
    assert not any(n.startswith("data/") or n == "data" for n in names)


def test_max_devices_https_proxy_uri_and_mihomo_auto_urltest(tmp_path: Path) -> None:
    import yaml
    from app.subscriptions import build_subscription_bundle

    client = _make_client(tmp_path)
    created = client.post(
        "/api/clients",
        json={"name": "devlimit", "duration_days": 30, "max_devices": 3},
    )
    assert created.status_code == 201
    assert created.json()["max_devices"] == 3

    updated = client.patch(f"/api/clients/{created.json()['id']}", json={"max_devices": 5})
    assert updated.status_code == 200
    assert updated.json()["max_devices"] == 5

    req = SubscriptionRequest(
        client_name="devlimit",
        server_host="node.example.test",
        vless_uuid="22222222-2222-2222-2222-222222222222",
        reality_public_key="pubKey123",
        hysteria2_password="secretpass",
        https_proxy_enabled=True,
        https_proxy_port=18443,
    )
    bundle = build_subscription_bundle(req)
    assert bundle.https_proxy_uri == "https://devlimit:secretpass@node.example.test:18443"

    mihomo = yaml.safe_load(bundle.mihomo_yaml)
    groups = {g["name"]: g for g in mihomo["proxy-groups"]}
    assert "AUTO (Автовыбор)" in groups
    assert groups["AUTO (Автовыбор)"]["type"] == "url-test"
    assert groups["PROXY"]["type"] == "select"
    assert groups["PROXY"]["proxies"][0] == "AUTO (Автовыбор)"


def test_self_steal_subscription_uses_own_domain_only() -> None:
    from app.subscriptions import build_subscription_bundle

    req = SubscriptionRequest(
        client_name="igor",
        server_host="ru.example.test",
        vless_uuid="33333333-3333-3333-3333-333333333333",
        reality_public_key="pubSelfSteal",
        reality_short_id="abcd1234",
        reality_sni="ru.example.test",
        xhttp_sni="ru.example.test",
        self_steal_active=True,
        hysteria2_password="pw",
    )
    bundle = build_subscription_bundle(req)
    assert bundle.vless_vision_uri is not None
    assert "security=reality" in bundle.vless_vision_uri
    assert "sni=ru.example.test" in bundle.vless_vision_uri
    assert "microsoft.com" not in bundle.vless_vision_uri
    assert bundle.vless_uri is not None
    assert "security=tls" in bundle.vless_uri
    assert "type=xhttp" in bundle.vless_uri
    assert "sni=ru.example.test" in bundle.vless_uri
    assert "xPaddingBytes" in bundle.vless_uri
    assert "apple.com" not in bundle.vless_uri


def test_live_cascade_payload_with_service_routes_for_three_servers(tmp_path: Path) -> None:
    from app.routing import LiveExitSpec, build_live_cascade_payload

    client = _make_client(tmp_path)
    s1 = client.post("/api/servers", json={"name": "RU Entry", "ssh_alias": "ru-e", "host": "198.51.100.1"}).json()
    s2 = client.post("/api/servers", json={"name": "NL Exit", "ssh_alias": "nl-x", "host": "198.51.100.2", "domain": "nl.example.test"}).json()
    s3 = client.post("/api/servers", json={"name": "FI Backup", "ssh_alias": "fi-b", "host": "198.51.100.3", "domain": "fi.example.test"}).json()

    created = client.post(
        "/api/cascades",
        json={
            "name": "3-Node Smart Chain",
            "entry_server_id": s1["id"],
            "exit_server_id": s2["id"],
            "backup_exit_server_id": s3["id"],
            "transport": "vless_reality",
            "routing_mode": "all_except_ru",
            "failover_enabled": True,
            "failover_timeout_sec": 15,
            "service_routes": {"ai": s3["id"], "youtube": s2["id"]},
        },
    )
    assert created.status_code == 201
    casc_data = created.json()
    assert casc_data["service_routes"] == {"ai": s3["id"], "youtube": s2["id"]}

    from app.db.models import CascadeRead

    casc = CascadeRead(**casc_data)
    specs = {
        s2["id"]: LiveExitSpec(
            server_id=s2["id"],
            server_name="NL Exit",
            host="nl.example.test",
            vless_uuid="11111111-1111-1111-1111-111111111111",
            reality_public_key="pubNL",
            reality_short_id="aa11",
            reality_sni="nl.example.test",
            utls_fingerprint="firefox",
        ),
        s3["id"]: LiveExitSpec(
            server_id=s3["id"],
            server_name="FI Backup",
            host="fi.example.test",
            vless_uuid="11111111-1111-1111-1111-111111111111",
            reality_public_key="pubFI",
            reality_short_id="bb22",
            reality_sni="fi.example.test",
            utls_fingerprint="chrome",
        ),
    }
    payload = build_live_cascade_payload(casc, specs)
    assert len(payload["outbounds"]) == 2
    assert payload["observatory"]["subjectSelector"] == ["cascade-exit-primary", "cascade-exit-backup"]
    assert payload["balancers"][0]["tag"] == "cascade-failover"
    # AI explicitly routed to FI backup outbound
    assert any(
        r.get("outboundTag") == "cascade-exit-backup"
        and any("openai" in d for d in r.get("domain", []))
        for r in payload["routing_rules"]
    )
    # YouTube explicitly routed to NL primary outbound
    assert any(
        r.get("outboundTag") == "cascade-exit-primary"
        and any("youtube" in d for d in r.get("domain", []))
        for r in payload["routing_rules"]
    )


def test_watchdog_settings_masking_and_transition_alerts(tmp_path: Path) -> None:
    import asyncio
    from app.fleet import FleetHealthReport, FleetIssue, FleetServerHealth, FleetSummary, MacProbeResult
    from app.ssh import sync_ufw_port_via_ssh

    client = _make_client(tmp_path)
    st = client.get("/api/watchdog/status")
    assert st.status_code == 200
    assert st.json()["settings"]["auto_connect_on_startup"] is True
    assert st.json()["settings"]["telegram_token_configured"] is False

    upd = client.put(
        "/api/watchdog/settings",
        json={
            "telegram_enabled": True,
            "telegram_bot_token": "123456:ABCDEF_SECRET_TOKEN_XYZ",
            "telegram_chat_id": "999888777",
            "check_interval_seconds": 45,
        },
    )
    assert upd.status_code == 200
    body = upd.json()
    assert body["telegram_token_configured"] is True
    assert "SECRET" not in body["telegram_token_preview"]
    assert body["telegram_chat_id"] == "999888777"
    assert body["check_interval_seconds"] == 45

    # Updating other fields without token preserves existing token
    upd2 = client.put("/api/watchdog/settings", json={"alerts_enabled": False})
    assert upd2.status_code == 200
    assert upd2.json()["telegram_token_configured"] is True

    # Test state transition ok -> fail -> ok on WatchdogService directly (alerts disabled so no external calls)
    wd = client.app.state.watchdog

    def _report(overall: str) -> FleetHealthReport:
        issues = (
            [FleetIssue(id="rf_probe_443", severity="fail", title="Порт 443 не отвечает", description="timeout")]
            if overall == "fail"
            else []
        )
        return FleetHealthReport(
            checked_at="2026-12-08T18:00:00+00:00",
            summary=FleetSummary(total=1, ok=1 if overall == "ok" else 0, warn=0, fail=1 if overall == "fail" else 0, offline=0),
            servers=[
                FleetServerHealth(
                    server_id="s1",
                    name="Node 1",
                    ssh_alias="n1",
                    host="198.51.100.1",
                    domain="n1.example.test",
                    tunnel_state="connected",
                    overall=overall,  # type: ignore[arg-type]
                    summary_text="ok" if overall == "ok" else "fail",
                    from_mac=MacProbeResult(tcp_443_ok=(overall == "ok")),
                    issues=issues,
                )
            ],
        )

    assert asyncio.run(wd.evaluate_health_report(_report("ok"))) == []
    ev_fail = asyncio.run(wd.evaluate_health_report(_report("fail")))
    assert len(ev_fail) == 1 and ev_fail[0].level == "fail"
    # Repeated fail should not spam duplicate alert
    assert asyncio.run(wd.evaluate_health_report(_report("fail"))) == []
    ev_rec = asyncio.run(wd.evaluate_health_report(_report("ok")))
    assert len(ev_rec) == 1 and ev_rec[0].level == "recovered"

    # UFW port validation
    import pytest
    with pytest.raises(ValueError):
        asyncio.run(sync_ufw_port_via_ssh("n1", port=22, allow=True))
