from __future__ import annotations

import json
from pathlib import Path

import yaml

from app.docker_ctl import DockerController
from app.drivers import GatewayDriver, Hysteria2Driver, XrayDriver
from app.runtime import parse_x25519_output, render_docker_compose
from app.state import AgentState, ClientRecord


def test_parse_x25519_both_formats() -> None:
    legacy = "Private key: PRIV_OLD\nPublic key: PUB_OLD\n"
    assert parse_x25519_output(legacy) == ("PRIV_OLD", "PUB_OLD")

    modern = "PrivateKey: PRIV_NEW\nPassword: PUB_NEW\nHash32: HASH_VAL\n"
    assert parse_x25519_output(modern) == ("PRIV_NEW", "PUB_NEW")

    xray26 = "PrivateKey: PRIV_26\nPassword (PublicKey): PUB_26\nHash32: HASH_VAL\n"
    assert parse_x25519_output(xray26) == ("PRIV_26", "PUB_26")


def test_drivers_render_valid_configs_and_enforce_limits(tmp_path: Path) -> None:
    docker = DockerController("nonexistent-docker")
    state = AgentState(
        clients=[
            ClientRecord(
                name="alice",
                vless_uuid="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                hysteria2_password="hy2-alice-password",
                traffic_limit_bytes=10_000,
                traffic_down_bytes=1_000,
            ),
            ClientRecord(
                name="expired-bob",
                vless_uuid="bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee",
                hysteria2_password="hy2-bob-password",
                expires_at="2020-01-01T00:00:00+00:00",
            ),
            ClientRecord(
                name="quota-eve",
                vless_uuid="cccccccc-bbbb-cccc-dddd-eeeeeeeeeeee",
                hysteria2_password="hy2-eve-password",
                traffic_limit_bytes=100,
                traffic_down_bytes=150,
            ),
        ]
    )
    state.stack.gateway.domain = "lab.example.org"
    state.stack.xray.path = "/cdn"
    state.stack.xray.enable_https_proxy = True

    gw = GatewayDriver(tmp_path, docker)
    gw_files = gw.render_configs(state)
    assert "acl is_decoy_domain req_ssl_sni -i lab.example.org" in gw_files["haproxy.cfg"]
    assert "include /var/www/vpspanel-subs/nginx_snippets/*.conf;" in gw_files["nginx.conf"]

    sub_path = gw.publish_subscription(
        sub_token="tok_valid_123456",
        base64_payload="dmxlc3M6Ly90ZXN0",
        userinfo_header="upload=0; download=1000; total=10000; expire=1900000000",
    )
    assert sub_path.is_file()
    snippet = (tmp_path / "gateway" / "subs" / "nginx_snippets" / "tok_valid_123456.conf").read_text(
        encoding="utf-8"
    )
    assert "Subscription-Userinfo" in snippet

    xr = XrayDriver(tmp_path, docker)
    xr_files = xr.render_configs(state)
    parsed_xray = json.loads(xr_files["config.json"])
    assert parsed_xray["api"]["services"] == ["StatsService"]
    vision_in = parsed_xray["inbounds"][0]
    xhttp_in = parsed_xray["inbounds"][1]
    assert vision_in["tag"] == "vless-vision-in"
    assert vision_in["settings"]["clients"][0]["flow"] == "xtls-rprx-vision"
    assert xhttp_in["tag"] == "vless-xhttp-in"
    assert xhttp_in["streamSettings"]["network"] == "xhttp"
    assert xhttp_in["streamSettings"]["xhttpSettings"]["path"] == "/cdn"
    assert [c["id"] for c in xhttp_in["settings"]["clients"]] == [
        "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    ]

    hy2 = Hysteria2Driver(tmp_path, docker)
    hy2_files = hy2.render_configs(state)
    parsed_hy2 = yaml.safe_load(hy2_files["config.yaml"])
    assert parsed_hy2["obfs"]["type"] == "salamander"
    assert parsed_hy2["trafficStats"]["listen"] == "127.0.0.1:9999"
    assert list(parsed_hy2["auth"]["userpass"].keys()) == ["alice"]

    compose_file = render_docker_compose(state, tmp_path, Path("/opt/vpspanel/data"))
    compose_data = yaml.safe_load(compose_file.read_text(encoding="utf-8"))
    assert set(compose_data["services"].keys()) == {
        "haproxy",
        "nginx",
        "xray",
        "hysteria2",
        "amneziawg",
    }
    assert "/opt/vpspanel/data/xray/config.json:/etc/xray/config.json:ro" in compose_data["services"]["xray"]["volumes"]
    assert compose_data["services"]["nginx"]["volumes"][0] == (
        "/opt/vpspanel/data/gateway/nginx.d:/etc/nginx/conf.d:ro"
    )
    assert compose_data["services"]["haproxy"]["volumes"] == [
        "/opt/vpspanel/data/gateway/haproxy.d:/usr/local/etc/haproxy:ro"
    ]
    rendered = (tmp_path / "gateway" / "nginx.d" / "default.conf").read_text(encoding="utf-8")
    assert rendered == (tmp_path / "gateway" / "nginx.conf").read_text(encoding="utf-8")
    assert (tmp_path / "gateway" / "haproxy.d" / "haproxy.cfg").read_text(encoding="utf-8") == (
        tmp_path / "gateway" / "haproxy.cfg"
    ).read_text(encoding="utf-8")
