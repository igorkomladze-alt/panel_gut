from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import AgentSettings
from app.docker_ctl import DockerController
from app.drivers import AmneziaWGDriver, WarpDriver, XrayDriver
from app.main import create_agent_app
from app.state import AgentState, ClientRecord
from app.tools import create_backup_tar_gz, restore_backup_tar_gz


def test_stage2_drivers_amneziawg_and_per_client_warp(tmp_path: Path) -> None:
    docker = DockerController("nonexistent-docker")
    state = AgentState(
        clients=[
            ClientRecord(name="alice-warp", use_warp=True),
            ClientRecord(name="bob-direct", use_warp=False),
        ]
    )
    state.stack.amneziawg.enabled = True
    state.stack.warp.enabled = True

    awg = AmneziaWGDriver(tmp_path, docker)
    awg_files = awg.render_configs(state)
    assert "Jc = 4" in awg_files["awg0.conf"]
    assert "HeaderProtectionKey =" in awg_files["awg0.conf"]
    assert "ContentPaddingAddition = 10-50" in awg_files["awg0.conf"]
    assert "S3 =" in awg_files["awg0.conf"]
    assert "S4 =" in awg_files["awg0.conf"]
    assert "# alice-warp" in awg_files["awg0.conf"]
    assert state.stack.amneziawg.listen_port != 51820
    client_conf = awg.render_client_conf(state, state.clients[0], "vpn.example.com")
    assert f"Endpoint = vpn.example.com:{state.stack.amneziawg.listen_port}" in client_conf
    assert f"HeaderProtectionKey = {state.stack.amneziawg.header_protection_key}" in client_conf
    assert "H1 = 1" in client_conf

    warp = WarpDriver(tmp_path, docker)
    assert "WARP_SLEEP" in warp.render_configs(state)["warp.env"]

    xr = XrayDriver(tmp_path, docker)
    xr_cfg = json.loads(xr.render_configs(state)["config.json"])
    assert any(o["tag"] == "warp" for o in xr_cfg["outbounds"])
    warp_rules = [r for r in xr_cfg["routing"]["rules"] if r.get("outboundTag") == "warp"]
    assert len(warp_rules) == 1
    assert warp_rules[0]["user"] == ["alice-warp@vpspanel.local"]


def test_backup_archive_and_restore_roundtrip(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    dst_dir = tmp_path / "dst"
    src_dir.mkdir()
    (src_dir / "state.json").write_text('{"ok": true}\n', encoding="utf-8")
    (src_dir / "nested").mkdir()
    (src_dir / "nested" / "cfg.txt").write_text("hello", encoding="utf-8")

    raw = create_backup_tar_gz(src_dir)
    assert len(raw) > 20
    restored = restore_backup_tar_gz(dst_dir, raw)
    assert restored == 2
    assert (dst_dir / "nested" / "cfg.txt").read_text(encoding="utf-8") == "hello"


def test_stage2_agent_endpoints(tmp_path: Path) -> None:
    app = create_agent_app(
        AgentSettings(data_dir=tmp_path / "data", docker_binary="none", allow_unauthenticated=True)
    )
    with TestClient(app) as client:
        cli = client.post("/api/clients", json={"name": "keenetic-home"}).json()

        awg = client.get(f"/api/clients/{cli['id']}/amneziawg", params={"endpoint": "vpn.example.com"})
        assert awg.status_code == 200
        assert "[Interface]" in awg.json()["conf"]

        bbr = client.get("/api/tools/bbr")
        assert bbr.status_code == 200
        assert "enabled" in bbr.json()

        bk = client.get("/api/backup/archive")
        assert bk.status_code == 200
        assert len(bk.content) > 20


def test_decoy_site_renders_realistic_assets_without_vpn_mentions() -> None:
    from app.drivers.decoy_site import render_decoy_site

    files = render_decoy_site("minimal-blog", domain="app.example.com")
    assert set(files.keys()) == {"index.html", "robots.txt", "favicon.svg"}
    html_low = files["index.html"].lower()
    assert "example" in html_low
    assert "<svg" in files["favicon.svg"]
    assert "/sub/" not in files["robots.txt"].lower()
    assert "allow: /" in files["robots.txt"].lower()
    for forbidden in ("vpn", "xray", "vless", "hysteria", "vpspanel", "proxy"):
        assert forbidden not in html_low


def test_xray_https_proxy_and_gateway_hwid_limit(tmp_path: Path) -> None:
    import json
    from app.docker_ctl import DockerController
    from app.drivers import GatewayDriver, XrayDriver
    from app.state import AgentState, ClientRecord

    state = AgentState()
    state.stack.xray.enable_https_proxy = True
    state.stack.xray.https_proxy_port = 18443
    state.clients.append(ClientRecord(name="alice", hysteria2_password="pw123"))

    docker = DockerController()
    xr = XrayDriver(tmp_path, docker)
    cfg = json.loads(xr.render_configs(state)["config.json"])
    proxy_in = next(i for i in cfg["inbounds"] if i["tag"] == "https-proxy-in")
    assert proxy_in["port"] == 18443
    assert proxy_in["protocol"] == "http"
    assert proxy_in["settings"]["accounts"] == [{"user": "alice", "pass": "pw123"}]
    assert proxy_in["streamSettings"]["security"] == "tls"

    gw = GatewayDriver(tmp_path, docker)
    gw.publish_subscription("tok12345678", "YWJj", max_devices=3)
    snippet = (tmp_path / "gateway" / "subs" / "nginx_snippets" / "tok12345678.conf").read_text(
        encoding="utf-8"
    )
    assert 'add_header hwid-limit "3" always;' in snippet
    assert "access_log off;" in snippet


def test_self_steal_eliminates_foreign_sni_when_letsencrypt_present(tmp_path: Path) -> None:
    import json
    from app.docker_ctl import DockerController
    from app.drivers import GatewayDriver, XrayDriver
    from app.state import AgentState

    # Simulate issued Let's Encrypt cert for own domain
    live = tmp_path / "letsencrypt" / "live" / "my.example.test"
    live.mkdir(parents=True)
    (live / "fullchain.pem").write_text("CERT", encoding="utf-8")
    (live / "privkey.pem").write_text("KEY", encoding="utf-8")

    state = AgentState()
    state.stack.gateway.domain = "my.example.test"
    state.stack.gateway.self_steal = True

    docker = DockerController()
    gw_out = GatewayDriver(tmp_path, docker).render_configs(state)
    assert "microsoft.com" not in gw_out["haproxy.cfg"]
    assert "apple.com" not in gw_out["haproxy.cfg"]
    assert state.stack.xray.path.startswith("/api/v2/sync-")
    assert f"location ^~ {state.stack.xray.path}" in gw_out["nginx.conf"]
    assert "grpc_pass grpc://127.0.0.1:10444;" in gw_out["nginx.conf"]
    assert "grpc_buffering" not in gw_out["nginx.conf"]
    assert "proxy_buffering" not in gw_out["nginx.conf"]
    assert "client_max_body_size 0;" in gw_out["nginx.conf"]
    assert "return 301 https://my.example.test$request_uri;" in gw_out["nginx.conf"]
    assert "$host$request_uri" not in gw_out["nginx.conf"]
    assert "Strict-Transport-Security" in gw_out["nginx.conf"]

    xr_cfg = json.loads(XrayDriver(tmp_path, docker).render_configs(state)["config.json"])
    vision = next(i for i in xr_cfg["inbounds"] if i["tag"] == "vless-vision-in")
    xhttp = next(i for i in xr_cfg["inbounds"] if i["tag"] == "vless-xhttp-in")
    assert vision["streamSettings"]["realitySettings"]["dest"] == "127.0.0.1:18080"
    assert vision["streamSettings"]["realitySettings"]["serverNames"] == ["my.example.test"]
    assert vision["streamSettings"]["realitySettings"]["maxTimeDiff"] == 60000
    assert xhttp["streamSettings"]["security"] == "none"
    assert xhttp["streamSettings"]["xhttpSettings"]["mode"] == "auto"
    assert xhttp["streamSettings"]["xhttpSettings"]["scMaxEachPostBytes"] == 1000000
    assert xhttp["streamSettings"]["xhttpSettings"]["scMaxBufferedPosts"] == 30
    assert "extra" not in xhttp["streamSettings"]["xhttpSettings"]

    # Security: loopback/private IP and BitTorrent blocked on egress
    rules = xr_cfg["routing"]["rules"]
    assert any(
        r.get("outboundTag") == "block" and "127.0.0.0/8" in r.get("ip", [])
        for r in rules
    )
    assert any(
        r.get("outboundTag") == "block" and "bittorrent" in r.get("protocol", [])
        for r in rules
    )

    # Hysteria2 modes separated cleanly:
    # - salamander_hopping has obfs=salamander and no misleading HTTP/3 masquerade
    # - http3_masquerade has masquerade to local decoy and no salamander
    import yaml
    from app.drivers import AmneziaWGDriver, Hysteria2Driver
    from app.state import ClientRecord

    hy2_sal = yaml.safe_load(Hysteria2Driver(tmp_path, docker).render_configs(state)["config.yaml"])
    assert "reject(127.0.0.0/8)" in hy2_sal["acl"]["inline"]
    assert hy2_sal["obfs"]["type"] == "salamander"
    assert "masquerade" not in hy2_sal

    state.stack.hysteria2.mode = "http3_masquerade"
    hy2_h3 = yaml.safe_load(Hysteria2Driver(tmp_path, docker).render_configs(state)["config.yaml"])
    assert "obfs" not in hy2_h3
    assert hy2_h3["masquerade"]["proxy"]["url"] == "http://127.0.0.1:80"
    gw_h3 = GatewayDriver(tmp_path, docker).render_configs(state)
    assert "Alt-Svc" in gw_h3["nginx.conf"]

    # AmneziaWG 3.1 HeaderProtectionKey & S1..S4 >= 12 matched between server and client
    c = ClientRecord(name="bob")
    state.clients.append(c)
    awg_drv = AmneziaWGDriver(tmp_path, docker)
    awg_srv = awg_drv.render_configs(state)["awg0.conf"]
    awg_conf = awg_drv.render_client_conf(state, c, "my.example.test")
    assert f"HeaderProtectionKey = {state.stack.amneziawg.header_protection_key}" in awg_srv
    assert f"HeaderProtectionKey = {state.stack.amneziawg.header_protection_key}" in awg_conf
    assert "RandomTrailers = 1" in awg_conf
    assert state.stack.amneziawg.s1 >= 12 and state.stack.amneziawg.s4 >= 12

    # Legacy 1.5 mode omits HeaderProtectionKey and keeps classic H1..H4
    state.stack.amneziawg.protocol_version = "1.5"
    awg_legacy = awg_drv.render_client_conf(state, c, "my.example.test")
    assert "HeaderProtectionKey" not in awg_legacy
    assert f"H1 = {state.stack.amneziawg.h1}" in awg_legacy


def test_adguard_driver_and_dns_wiring(tmp_path: Path) -> None:
    import json
    import yaml
    from app.docker_ctl import DockerController
    from app.drivers import AdGuardDriver, Hysteria2Driver, XrayDriver
    from app.runtime import render_docker_compose
    from app.state import AgentState

    docker = DockerController("/nonexistent-docker-bin")
    state = AgentState()
    state.stack.adguard.enabled = True

    ag_out = AdGuardDriver(tmp_path, docker).render_configs(state)
    ag_cfg = yaml.safe_load(ag_out["AdGuardHome.yaml"])
    assert ag_cfg["http"]["address"] == "127.0.0.1:3000"
    assert ag_cfg["dns"]["bind_hosts"] == ["127.0.0.1"]
    assert ag_cfg["dns"]["port"] == 5353

    xr_cfg = json.loads(XrayDriver(tmp_path, docker).render_configs(state)["config.json"])
    assert xr_cfg["dns"]["tag"] == "dns-internal"
    assert xr_cfg["dns"]["servers"][0]["address"] == "127.0.0.1"
    assert xr_cfg["dns"]["servers"][0]["port"] == 5353
    rules = xr_cfg["routing"]["rules"]
    dns_idx = next(i for i, r in enumerate(rules) if r.get("inboundTag") == ["dns-internal"])
    block_idx = next(i for i, r in enumerate(rules) if r.get("outboundTag") == "block")
    assert dns_idx < block_idx

    hy2_cfg = yaml.safe_load(Hysteria2Driver(tmp_path, docker).render_configs(state)["config.yaml"])
    assert hy2_cfg["resolver"]["udp"]["addr"] == "127.0.0.1:5353"

    compose = yaml.safe_load(render_docker_compose(state, tmp_path, tmp_path).read_text())
    assert "adguard" in compose["services"]


def test_letsencrypt_cert_expiry_detection(tmp_path: Path) -> None:
    import subprocess
    from app.runtime import get_letsencrypt_cert_expiry_days, has_letsencrypt_cert

    live = tmp_path / "letsencrypt" / "live" / "valid.example.test"
    live.mkdir(parents=True)
    cert = live / "fullchain.pem"
    key = live / "privkey.pem"

    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-days",
            "30",
            "-nodes",
            "-subj",
            "/CN=valid.example.test",
        ],
        check=True,
        capture_output=True,
    )
    days = get_letsencrypt_cert_expiry_days(tmp_path, "valid.example.test")
    assert days is not None and 25 <= days <= 30
    assert has_letsencrypt_cert(tmp_path, "valid.example.test") is True


def test_five_decoy_presets_random_and_custom_html_and_cascade_api(tmp_path: Path) -> None:
    import json
    from app.drivers import DECOY_PRESETS, render_decoy_site

    built_in = [p for p in DECOY_PRESETS if p["id"] not in {"random", "custom"}]
    assert len(built_in) == 5
    titles = set()
    for p in built_in:
        files = render_decoy_site(p["id"], domain="node.example.test")
        html = files["index.html"]
        assert "<!doctype html>" in html.lower()
        for forbidden in ("xray", "vless", "hysteria", "vpspanel"):
            assert forbidden not in html.lower()
        titles.add(html[:300])
    assert len(titles) == 5

    # Agent API endpoints for decoy & cascade
    cfg = AgentSettings(
        data_dir=tmp_path,
        host_data_dir=tmp_path,
        docker_binary="/nonexistent-docker-bin",
        allow_unauthenticated=True,
    )
    client = TestClient(create_agent_app(cfg))

    presets_resp = client.get("/api/decoy/presets")
    assert presets_resp.status_code == 200
    assert len(presets_resp.json()["presets"]) == 7

    custom_resp = client.post(
        "/api/decoy/apply",
        json={"template": "custom", "custom_html": "<!doctype html><html><body>Custom Page</body></html>"},
    )
    assert custom_resp.status_code == 200
    assert "Custom Page" in (tmp_path / "gateway" / "html" / "index.html").read_text(encoding="utf-8")

    # Apply live cascade to Xray
    casc_resp = client.post(
        "/api/cascade/apply",
        json={
            "enabled": True,
            "cascade_id": "c1",
            "cascade_name": "NL -> FI",
            "outbounds": [
                {"tag": "cascade-exit-primary", "protocol": "vless", "settings": {"vnext": []}},
            ],
            "routing_rules": [
                {"type": "field", "domain": ["domain:openai.com"], "outboundTag": "cascade-exit-primary"},
            ],
        },
    )
    assert casc_resp.status_code == 200
    xr_cfg = json.loads((tmp_path / "xray" / "config.json").read_text(encoding="utf-8"))
    assert any(o["tag"] == "cascade-exit-primary" for o in xr_cfg["outbounds"])
    assert any(r.get("outboundTag") == "cascade-exit-primary" for r in xr_cfg["routing"]["rules"])

    clear_resp = client.post("/api/cascade/clear")
    assert clear_resp.status_code == 200
    xr_cfg_after = json.loads((tmp_path / "xray" / "config.json").read_text(encoding="utf-8"))
    assert not any(o["tag"] == "cascade-exit-primary" for o in xr_cfg_after["outbounds"])


def test_sync_clients_preserves_amneziawg_keys_and_matches_server_conf(tmp_path: Path) -> None:
    cfg = AgentSettings(
        data_dir=tmp_path,
        host_data_dir=tmp_path,
        docker_binary="/nonexistent-docker-bin",
        allow_unauthenticated=True,
    )
    client = TestClient(create_agent_app(cfg))

    # First sync generates AWG keys and renders awg0.conf
    sync1 = client.post(
        "/api/clients/sync",
        json={
            "clients": [{"id": "c1", "name": "alice", "enabled": True}],
            "restart_services": False,
        },
    )
    assert sync1.status_code == 200
    awg1 = client.get("/api/clients/c1/amneziawg", params={"endpoint": "node.example.test"}).json()
    awg0_text = (tmp_path / "amneziawg" / "awg0.conf").read_text(encoding="utf-8")
    assert "iptables -I FORWARD 1" in awg0_text

    # Second sync without awg_* fields MUST preserve client's existing AWG keys!
    sync2 = client.post(
        "/api/clients/sync",
        json={
            "clients": [{"id": "c1", "name": "alice", "enabled": True}],
            "restart_services": False,
        },
    )
    assert sync2.status_code == 200
    awg2 = client.get("/api/clients/c1/amneziawg", params={"endpoint": "node.example.test"}).json()
    assert awg1["conf"] == awg2["conf"]
    # Verify client's public key in state.json is present in awg0.conf
    import json
    st = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    pub = st["clients"][0]["awg_public_key"]
    assert pub and pub in (tmp_path / "amneziawg" / "awg0.conf").read_text(encoding="utf-8")
