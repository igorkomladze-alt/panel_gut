from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import AgentSettings
from app.drivers.subpage import render_subscription_page
from app.main import create_agent_app


def _make_agent(tmp_path: Path) -> TestClient:
    data_dir = tmp_path / "data"
    cert_dir = data_dir / "letsencrypt" / "live" / "bridge.example.org"
    cert_dir.mkdir(parents=True, exist_ok=True)
    (cert_dir / "fullchain.pem").write_text("CERT", encoding="utf-8")
    (cert_dir / "privkey.pem").write_text("KEY", encoding="utf-8")

    cfg = AgentSettings(
        data_dir=data_dir,
        host_data_dir=data_dir,
        docker_binary="nonexistent-docker-for-unit-test",
        api_token="test-token-multi",
    )
    app = create_agent_app(cfg)
    headers = {"X-Agent-Token": "test-token-multi"}
    tc = TestClient(app)
    tc.headers.update(headers)
    r = tc.put(
        "/api/stack/config",
        json={
            "gateway": {"domain": "bridge.example.org", "self_steal": True},
            "xray": {
                "reality_private_key": "priv",
                "reality_public_key": "pub",
                "reality_short_id": "abcd",
                "path": "/xhttp",
            },
        },
    )
    assert r.status_code == 200, r.text
    r_sync = tc.post(
        "/api/clients/sync",
        json={
            "restart_services": False,
            "clients": [
                {
                    "id": "u1",
                    "name": "alice",
                    "sub_token": "tok1",
                    "vless_uuid": "11111111-1111-1111-1111-111111111111",
                    "hysteria2_password": "pw1",
                    "enabled_protocols": ["vless_xhttp", "vless_vision"],
                    "enabled": True,
                }
            ],
        },
    )
    assert r_sync.status_code == 200, r_sync.text
    return tc


def test_two_isolated_cascades_coexist_and_clear_independently(tmp_path: Path) -> None:
    tc = _make_agent(tmp_path)
    data_dir = tmp_path / "data"

    c1 = {
        "enabled": True,
        "cascade_id": "c11111111111",
        "cascade_name": "Bridge -> Exit 1",
        "inbound_tag": "cascade-in-c11111111111",
        "inbound_path": "/xh-c11111111111",
        "outbounds": [
            {"tag": "c-c1111111-exit-primary", "protocol": "vless", "settings": {}},
        ],
        "routing_rules": [
            {
                "type": "field",
                "inboundTag": ["cascade-in-c11111111111"],
                "network": "tcp,udp",
                "outboundTag": "c-c1111111-exit-primary",
            }
        ],
        "balancers": [],
        "observatory": {"subjectSelector": ["c-c1111111-exit-"], "probeInterval": "15s"},
    }
    c2 = {
        "enabled": True,
        "cascade_id": "c22222222222",
        "cascade_name": "Bridge -> Exit 2",
        "inbound_tag": "cascade-in-c22222222222",
        "inbound_path": "/xh-c22222222222",
        "outbounds": [
            {"tag": "c-c2222222-exit-primary", "protocol": "vless", "settings": {}},
        ],
        "routing_rules": [
            {
                "type": "field",
                "inboundTag": ["cascade-in-c22222222222"],
                "network": "tcp,udp",
                "outboundTag": "c-c2222222-exit-primary",
            }
        ],
        "balancers": [],
        "observatory": {"subjectSelector": ["c-c2222222-exit-"], "probeInterval": "15s"},
    }

    r1 = tc.post("/api/cascade/apply", json=c1)
    assert r1.status_code == 200, r1.text
    r2 = tc.post("/api/cascade/apply", json=c2)
    assert r2.status_code == 200, r2.text
    assert r2.json()["active_cascades_count"] == 2

    xray_cfg = json.loads((data_dir / "xray" / "config.json").read_text(encoding="utf-8"))
    inbound_by_tag = {inb["tag"]: inb for inb in xray_cfg["inbounds"]}
    assert "vless-vision-in" in inbound_by_tag
    assert "vless-xhttp-in" in inbound_by_tag
    assert "cascade-in-c11111111111" in inbound_by_tag
    assert "cascade-in-c22222222222" in inbound_by_tag
    p1 = inbound_by_tag["cascade-in-c11111111111"]["port"]
    p2 = inbound_by_tag["cascade-in-c22222222222"]["port"]
    assert p1 != p2
    assert p1 >= 10500 and p2 >= 10500

    obs = xray_cfg["observatory"]
    assert "c-c1111111-exit-" in obs["subjectSelector"]
    assert "c-c2222222-exit-" in obs["subjectSelector"]

    nginx_conf = (data_dir / "gateway" / "nginx.conf").read_text(encoding="utf-8")
    assert "location ^~ /xh-c11111111111" in nginx_conf
    assert f"grpc_pass grpc://127.0.0.1:{p1};" in nginx_conf
    assert "location ^~ /xh-c22222222222" in nginx_conf
    assert f"grpc_pass grpc://127.0.0.1:{p2};" in nginx_conf

    rc = tc.post("/api/cascade/clear?cascade_id=c11111111111")
    assert rc.status_code == 200, rc.text
    assert rc.json()["active_cascades_count"] == 1

    xray_cfg_after = json.loads((data_dir / "xray" / "config.json").read_text(encoding="utf-8"))
    tags_after = {inb["tag"] for inb in xray_cfg_after["inbounds"]}
    assert "cascade-in-c11111111111" not in tags_after
    assert "cascade-in-c22222222222" in tags_after
    assert "vless-vision-in" in tags_after
    assert "vless-xhttp-in" in tags_after

    nginx_after = (data_dir / "gateway" / "nginx.conf").read_text(encoding="utf-8")
    assert "/xh-c11111111111" not in nginx_after
    assert "/xh-c22222222222" in nginx_after


def test_subpage_contains_cascade_and_failover_badges() -> None:
    html = render_subscription_page()
    assert ".proto-pill.cascade" in html
    assert ".proto-pill.failover" in html
    assert 'path.startsWith("/xh-")' in html
    assert 'cBadge.textContent = "Каскад"' in html
    assert 'fBadge.textContent = "Резерв"' in html
